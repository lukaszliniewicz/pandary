"""Run Pandary's canonical Python and web static checks with a debt ratchet."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CONFIG_FILES = (
    "apps/web/eslint.config.js",
    "knip.json",
    "apps/web/.prettierrc.json",
)
DEBT_KINDS = {"web-eslint", "web-knip", "web-prettier"}
CHECK_NAMES = {
    "python-format",
    "python-ruff",
    "python-mypy",
    "python-basedpyright",
    "python-schema",
    "python-docs",
    "web-check",
    *DEBT_KINDS,
}
KNIP_CATEGORIES = (
    "binaries",
    "catalog",
    "catalogReferences",
    "dependencies",
    "devDependencies",
    "duplicates",
    "enumMembers",
    "exports",
    "files",
    "namespaceMembers",
    "optionalPeerDependencies",
    "types",
    "unlisted",
    "unresolved",
)


def build_specs(root: Path, group: str) -> list[dict[str, Any]]:
    python = [
        ("python-format", [sys.executable, "-m", "ruff", "format", "--check", "."]),
        ("python-ruff", [sys.executable, "-m", "ruff", "check", "."]),
        ("python-mypy", [sys.executable, "-m", "mypy"]),
        ("python-basedpyright", [sys.executable, "-m", "basedpyright"]),
        (
            "python-schema",
            [sys.executable, "-m", "pytest", "services/api/tests/test_database_revision.py"],
        ),
        ("python-docs", [sys.executable, "scripts/check_docs.py"]),
        ("texts", [sys.executable, "scripts/collect_texts.py", "--check"]),
        ("translations", [sys.executable, "scripts/check_translations.py"]),
    ]
    web = [
        ("web-check", ["--silent", "--dir", "apps/web", "check"], "hard"),
        (
            "web-contract-types",
            [
                "--silent",
                "--dir",
                "apps/web",
                "exec",
                "node",
                "scripts/generate-api-types.mjs",
                "--check",
            ],
            "hard",
        ),
        ("web-texts", ["--silent", "--dir", "apps/web", "i18n:check"], "hard"),
        (
            "web-eslint",
            ["--silent", "--dir", "apps/web", "exec", "eslint", ".", "--format", "json"],
            "eslint",
        ),
        ("web-knip", ["--silent", "exec", "knip", "--reporter", "json"], "knip"),
        (
            "web-prettier",
            [
                "--silent",
                "--dir",
                "apps/web",
                "exec",
                "prettier",
                "--list-different",
                "src",
                "e2e",
                "*.{js,ts,json}",
            ],
            "prettier",
        ),
    ]
    specs: list[dict[str, Any]] = []
    if group in {"all", "python"}:
        specs.extend(
            {"name": name, "argv": argv, "cwd": root, "kind": "hard"} for name, argv in python
        )
    if group in {"all", "web"}:
        pnpm = shutil.which("pnpm")
        specs.extend(
            {
                "name": name,
                "argv": [pnpm, *args] if pnpm else None,
                "cwd": root,
                "report_cwd": root / "apps/web" if kind in {"eslint", "prettier"} else root,
                "kind": kind,
            }
            for name, args, kind in web
        )
    return specs


def run_one(spec: dict[str, Any]) -> dict[str, Any]:
    result = {
        **spec,
        "exit_code": None,
        "stdout": "",
        "stderr": "",
        "error": None,
        "hard_failure": False,
        "counts": {},
        "details": {},
        "new_keys": {},
        "known": 0,
        "new": 0,
        "resolved": 0,
        "duration_seconds": 0.0,
    }
    argv = spec["argv"]
    if argv is None:
        result["error"] = "pnpm executable was not found on PATH"
        return result
    started = time.monotonic()
    try:
        completed = subprocess.run(
            argv,
            cwd=spec["cwd"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            shell=False,
            check=False,
        )
    except FileNotFoundError as error:
        result["error"] = f"executable not found: {error.filename or argv[0]}"
        return result
    except subprocess.TimeoutExpired as error:
        result["stdout"] = _decode(error.stdout)
        result["stderr"] = _decode(error.stderr)
        result["error"] = "timed out after 180 seconds"
        result["timed_out"] = True
        result["duration_seconds"] = time.monotonic() - started
        return result
    except OSError as error:
        result["error"] = f"could not start command: {error}"
        return result
    result.update(
        exit_code=completed.returncode,
        stdout=completed.stdout,
        stderr=completed.stderr,
        duration_seconds=time.monotonic() - started,
    )
    if completed.stderr.lstrip().startswith("ERROR"):
        result["error"] = "stderr begins with ERROR"
    allowed = {"hard": {0}, "eslint": {0, 1}, "knip": {0, 1}, "prettier": {0, 1}}
    if completed.returncode not in allowed[spec["kind"]]:
        result["error"] = result["error"] or f"unsupported exit code {completed.returncode}"
    if spec["kind"] == "hard" and completed.returncode != 0:
        result["hard_failure"] = True
    return result


def _run_parallel(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not specs:
        return []
    output: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=min(3, len(specs))) as pool:
        futures = {pool.submit(run_one, spec): spec for spec in specs}
        for future in as_completed(futures):
            spec = futures[future]
            try:
                output[spec["name"]] = future.result()
            except Exception as error:  # Fail closed if the runner itself raises.
                output[spec["name"]] = {
                    **spec,
                    "exit_code": None,
                    "stdout": "",
                    "stderr": "",
                    "duration_seconds": 0.0,
                    "error": f"runner failed: {error}",
                    "hard_failure": False,
                    "counts": {},
                    "details": {},
                    "new_keys": {},
                    "known": 0,
                    "new": 0,
                    "resolved": 0,
                }
    return [output[spec["name"]] for spec in specs]


def run_checks(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Finish web check/sync before starting its dependent reports."""
    initial = [spec for spec in specs if spec["kind"] == "hard"]
    debt = [spec for spec in specs if spec["kind"] != "hard"]
    results = _run_parallel(initial) + _run_parallel(debt)
    by_name = {result["name"]: result for result in results}
    return [by_name[spec["name"]] for spec in specs]


def _decode(value: str | bytes | None) -> str:
    if value is None:
        return ""
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def config_hashes(root: Path) -> dict[str, str]:
    return {name: sha256((root / name).read_bytes()) for name in CONFIG_FILES}


def load_baseline(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    expected = {"schema", "reason", "date", "config_hashes", "eslint", "knip", "prettier"}
    if not isinstance(data, dict) or set(data) != expected or data["schema"] != 1:
        raise ValueError("baseline must match schema 1")
    if not isinstance(data["reason"], str) or not data["reason"].strip():
        raise ValueError("baseline reason is empty")
    if not isinstance(data["config_hashes"], dict) or set(data["config_hashes"]) != set(
        CONFIG_FILES
    ):
        raise ValueError("baseline config_hashes must cover all three web configs")
    for name in ("eslint", "knip", "prettier"):
        if not isinstance(data[name], dict):
            raise ValueError(f"baseline {name} entries must be an object")
    if not isinstance(data["date"], str) or not data["date"].endswith("Z"):
        raise ValueError("baseline date must be ISO-8601 UTC")
    if any(
        not isinstance(value, str) or len(value) != 64 for value in data["config_hashes"].values()
    ):
        raise ValueError("baseline config hashes must be SHA-256 values")
    for name in ("eslint", "knip"):
        if any(
            not isinstance(count, int) or isinstance(count, bool) or count < 1
            for count in data[name].values()
        ):
            raise ValueError(f"baseline {name} counts must be positive integers")
    if any(not isinstance(value, str) or len(value) != 64 for value in data["prettier"].values()):
        raise ValueError("baseline Prettier values must be SHA-256 hashes")
    return data


def validate_config_hashes(old: dict[str, str], current: dict[str, str]) -> None:
    changed = [name for name in CONFIG_FILES if old.get(name) != current.get(name)]
    if changed:
        raise ValueError(
            "configuration changed; review and use --accept-baseline all: " + ", ".join(changed)
        )


def _relative(value: str, root: Path, cwd: Path) -> str:
    candidate = Path(value)
    resolved = candidate.resolve() if candidate.is_absolute() else (cwd / candidate).resolve()
    try:
        result = resolved.relative_to(root.resolve()).as_posix()
    except ValueError as error:
        raise ValueError(f"reported path escapes repository: {value}") from error
    if result in {"", "."}:
        raise ValueError("report path must identify a file")
    return result


def _source_line(root: Path, relative: str, line: int) -> str:
    if line < 1:
        raise ValueError(f"invalid diagnostic line in {relative}")
    try:
        with (root / relative).open(encoding="utf-8", errors="replace") as stream:
            for number, value in enumerate(stream, start=1):
                if number == line:
                    return value.strip()
    except OSError as error:
        raise ValueError(f"cannot read diagnostic source line from {relative}: {error}") from error
    raise ValueError(f"diagnostic source line {line} is missing from {relative}")


def parse_eslint(output: str, root: Path, cwd: Path) -> tuple[dict[str, int], dict[str, Any]]:
    report = json.loads(output)
    if not isinstance(report, list):
        raise ValueError("ESLint JSON report must be an array")
    counts: Counter[str] = Counter()
    details: dict[str, Any] = {}
    for entry in report:
        if not isinstance(entry, dict):
            raise ValueError("ESLint report entries must be objects")
        if entry.get("error"):
            raise ValueError("ESLint report contains a tool error")
        relative = _relative(entry["filePath"], root, cwd)
        if entry.get("fatalErrorCount", 0):
            raise ValueError(f"ESLint parser/fatal error in {relative}")
        if not isinstance(entry.get("messages"), list):
            raise ValueError("ESLint entry messages must be an array")
        for message in entry["messages"]:
            if not isinstance(message, dict):
                raise ValueError("ESLint messages must be objects")
            rule, text = message.get("ruleId"), message.get("message")
            if message.get("fatal") or not isinstance(rule, str) or not isinstance(text, str):
                raise ValueError(f"ESLint parser/fatal message in {relative}")
            source = message.get("source")
            if source is None:
                line = message.get("line", 0)
                if not isinstance(line, int):
                    raise ValueError(f"invalid ESLint source line in {relative}")
                source = _source_line(root, relative, line)
            if not isinstance(source, str):
                raise ValueError(f"invalid ESLint source line in {relative}")
            fingerprint = sha256("\0".join((relative, rule, text, source.strip())).encode())
            key = f"{relative}|{rule}|{fingerprint}"
            counts[key] += 1
            details.setdefault(key, {"file": relative, "rule": rule, "message": text})
    return dict(counts), details


def _knip_symbol(value: Any, category: str) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for field in ("name", "symbol", "file"):
            if isinstance(value.get(field), str):
                return value[field]
        if category == "files":
            return "<file>"
    raise ValueError(f"unsupported Knip {category} entry")


def parse_knip(output: str, root: Path, cwd: Path) -> tuple[dict[str, int], dict[str, Any]]:
    report = json.loads(output)
    if not isinstance(report, dict) or not isinstance(report.get("issues"), list):
        raise ValueError("Knip report must contain an issues array")
    if set(report) - {"issues", "files", "unlisted", "unresolved", "version", "time"}:
        raise ValueError("Knip report contains unknown top-level fields")
    if not isinstance(report.get("files", []), list):
        raise ValueError("Knip top-level files must be an array")
    counts: Counter[str] = Counter()
    details: dict[str, Any] = {}

    def add(path: str, category: str, symbol: str) -> None:
        key = json.dumps([path, category, symbol], ensure_ascii=False, separators=(",", ":"))
        counts[key] += 1
        details.setdefault(key, {"file": path, "category": category, "symbol": symbol})

    for category in ("binaries", "unlisted", "unresolved"):
        value = report.get(category, [])
        if not isinstance(value, list):
            raise ValueError(f"Knip {category} findings must be an array")
        if value:
            raise ValueError(f"Knip {category} findings cannot be baselined")
    for value in report.get("files", []):
        if not isinstance(value, str):
            raise ValueError("Knip top-level files must be paths")
        add(_relative(value, root, cwd), "files", "<file>")
    for issue in report["issues"]:
        if not isinstance(issue, dict):
            raise ValueError("Knip issue rows must be objects")
        unknown = set(issue) - {"file", "files", *KNIP_CATEGORIES}
        if unknown:
            raise ValueError("Knip issue row contains unknown finding categories")
        target, files = issue.get("file"), issue.get("files")
        if isinstance(target, str):
            targets, files_are_targets = [target], False
        elif isinstance(files, list) and files and all(isinstance(value, str) for value in files):
            targets, files_are_targets = files, True
        else:
            raise ValueError("Knip issue row must contain file or files paths")
        for category in KNIP_CATEGORIES:
            if category == "files" and files_are_targets:
                continue
            values = issue.get(category, [])
            if not isinstance(values, list):
                raise ValueError(f"Knip {category} findings must be arrays")
            if category in {"binaries", "unlisted", "unresolved"} and values:
                raise ValueError(f"Knip {category} findings cannot be baselined")
            for value in values:
                symbol = _knip_symbol(value, category)
                for target_path in targets:
                    add(_relative(target_path, root, cwd), category, symbol)
    return dict(counts), details


def parse_prettier(output: str, root: Path, cwd: Path) -> tuple[dict[str, int], dict[str, Any]]:
    counts: dict[str, int] = {}
    details: dict[str, Any] = {}
    for line in output.splitlines():
        value = line.strip()
        if not value:
            continue
        if value.startswith(("[", "Code style issues found")):
            raise ValueError(f"unsupported Prettier output: {value}")
        relative = _relative(value, root, cwd)
        fingerprint = sha256((root / relative).read_bytes())
        key = f"{relative}|{fingerprint}"
        if key in counts:
            raise ValueError(f"duplicate Prettier path: {relative}")
        counts[key] = 1
        details[key] = {"file": relative, "sha256": fingerprint}
    return counts, details


def parse_debt(results: list[dict[str, Any]], root: Path) -> None:
    parsers = {"eslint": parse_eslint, "knip": parse_knip, "prettier": parse_prettier}
    for result in results:
        if result["kind"] not in {"eslint", "knip", "prettier"} or result["error"]:
            continue
        try:
            result["counts"], result["details"] = parsers[result["kind"]](
                result["stdout"], root, result["report_cwd"]
            )
            if result["exit_code"] == 1 and not result["counts"] and result["kind"] != "prettier":
                raise ValueError("tool exited 1 without normalized findings")
            if result["kind"] == "prettier" and result["exit_code"] == 1 and not result["counts"]:
                raise ValueError("Prettier exited 1 without a changed-file list")
        except (ValueError, KeyError, OSError, json.JSONDecodeError) as error:
            result["error"] = f"invalid {result['kind']} report: {error}"


def _baseline_counts(baseline: dict[str, Any] | None, result: dict[str, Any]) -> dict[str, int]:
    if baseline is None:
        return {}
    if result["kind"] in {"eslint", "knip"}:
        name = result["kind"]
        return baseline[name]
    return {f"{path}|{digest}": 1 for path, digest in baseline["prettier"].items()}


def compare_results(results: list[dict[str, Any]], baseline: dict[str, Any] | None) -> None:
    for result in results:
        if result["name"] not in DEBT_KINDS:
            continue
        allowed, current = Counter(_baseline_counts(baseline, result)), Counter(result["counts"])
        result["known"] = sum((allowed & current).values())
        result["new"] = sum((current - allowed).values())
        result["resolved"] = sum((allowed - current).values())
        result["new_keys"] = dict(current - allowed)


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as stream:
            temp = Path(stream.name)
            json.dump(data, stream, indent=2, ensure_ascii=False, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    except OSError:
        if temp is not None:
            temp.unlink(missing_ok=True)
        raise


def _accept(
    path: Path,
    reason: str,
    hashes: dict[str, str],
    results: list[dict[str, Any]],
    group: str,
    log_errors: list[str],
) -> dict[str, Any]:
    by_name = {result["name"]: result for result in results}
    blockers = [f"check did not run: {name}" for name in sorted(CHECK_NAMES - set(by_name))]
    if group != "all":
        blockers.append("--accept-baseline requires --group all")
    blockers.extend(
        f"{name}: {result['error']}" for name, result in by_name.items() if result["error"]
    )
    blockers.extend(
        f"{name}: hard check failed" for name, result in by_name.items() if result["hard_failure"]
    )
    blockers.extend(log_errors)
    if blockers:
        raise ValueError("baseline acceptance blocked: " + "; ".join(blockers))
    prettier = {
        key.rsplit("|", 1)[0]: key.rsplit("|", 1)[1] for key in by_name["web-prettier"]["counts"]
    }
    baseline = {
        "schema": 1,
        "reason": reason.strip(),
        "date": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "config_hashes": hashes,
        "eslint": by_name["web-eslint"]["counts"],
        "knip": by_name["web-knip"]["counts"],
        "prettier": prettier,
    }
    _atomic_json(path, baseline)
    return baseline


def _pruned(baseline: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    by_name = {result["name"]: result for result in results}
    updated = json.loads(json.dumps(baseline))
    for kind in ("eslint", "knip"):
        current = by_name[f"web-{kind}"]["counts"]
        updated[kind] = {
            key: min(count, current.get(key, 0))
            for key, count in updated[kind].items()
            if min(count, current.get(key, 0)) > 0
        }
    current = by_name["web-prettier"]["counts"]
    updated["prettier"] = {
        path: digest
        for path, digest in updated["prettier"].items()
        if current.get(f"{path}|{digest}", 0) > 0
    }
    updated["date"] = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return updated


def _logs(results: list[dict[str, Any]], directory: Path) -> list[str]:
    errors: list[str] = []
    for result in results:
        for suffix in ("stdout", "stderr"):
            try:
                directory.mkdir(parents=True, exist_ok=True)
                (directory / f"{result['name']}.{suffix}.txt").write_text(
                    result[suffix], encoding="utf-8"
                )
            except OSError as error:
                errors.append(f"cannot write {result['name']}.{suffix}.txt: {error}")
    return errors


def _display(kind: str, key: str) -> str:
    if kind == "web-eslint":
        path, rule, digest = key.rsplit("|", 2)
        return f"{path} [{rule}] sha256:{digest[:12]}"
    if kind == "web-knip":
        path, category, symbol = json.loads(key)
        return f"{path} [{category}] {symbol}"
    path, digest = key.rsplit("|", 1)
    return f"{path} sha256:{digest}"


def _summary(
    group: str,
    hashes: dict[str, str] | None,
    results: list[dict[str, Any]],
    baseline_error: str | None,
    operation_error: str | None,
    artifact_errors: list[str],
    accepted: bool,
    pruned: bool,
) -> dict[str, Any]:
    checks = {
        result["name"]: {
            "exit_code": result["exit_code"],
            "duration_seconds": round(result["duration_seconds"], 3),
            "raw_count": sum(result["counts"].values()),
            "known": result["known"],
            "new": result["new"],
            "resolved": result["resolved"],
            "error": result["error"],
            "hard_failure": result["hard_failure"],
            "passed": (
                not result["error"]
                and not result["hard_failure"]
                and result["new"] == 0
                and not (result["kind"] == "hard" and result["exit_code"] not in (0, None))
            ),
        }
        for result in results
    }
    failed = bool(baseline_error or operation_error or artifact_errors) or any(
        not check["passed"] for check in checks.values()
    )
    return {
        "schema": 1,
        "timestamp": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "group": group,
        "config_hashes": hashes,
        "baseline_error": baseline_error,
        "operation_error": operation_error,
        "accepted": accepted,
        "pruned": pruned,
        "checks": checks,
        "artifact_errors": artifact_errors,
        "passed": not failed,
    }


def run(args: argparse.Namespace, root: Path = ROOT) -> int:
    baseline_path = root / "config" / "static-baseline.json"
    artifacts = root / ".artifacts" / "static-checks" / "latest"
    specs = build_specs(root, args.group)
    hashes, baseline, baseline_error = None, None, None
    try:
        hashes = config_hashes(root)
    except OSError as error:
        baseline_error = f"cannot hash static-check config: {error}"
    if args.accept_baseline is None:
        try:
            baseline = load_baseline(baseline_path)
            if hashes is not None:
                validate_config_hashes(baseline["config_hashes"], hashes)
        except (OSError, ValueError, json.JSONDecodeError) as error:
            baseline_error = str(error)
    results = run_checks(specs)
    parse_debt(results, root)
    compare_results(results, baseline)
    log_errors = _logs(results, artifacts)
    accepted = pruned = False
    operation_error = None
    if args.accept_baseline is not None:
        if hashes is None:
            operation_error = "configuration hashes could not be computed"
        else:
            try:
                baseline = _accept(
                    baseline_path, args.accept_baseline, hashes, results, args.group, log_errors
                )
                compare_results(results, baseline)
                accepted = True
            except (OSError, ValueError) as error:
                operation_error = str(error)
    elif args.prune_baseline:
        if baseline is None or baseline_error:
            operation_error = "pruning requires a valid baseline and unchanged config hashes"
        elif log_errors:
            operation_error = "pruning blocked by static-check artifact write failure"
        elif any(
            result["error"]
            or result["hard_failure"]
            or result["new"] > 0
            or (result["kind"] == "hard" and result["exit_code"] not in (0, None))
            for result in results
        ):
            operation_error = "pruning blocked: a selected check failed or reported new debt"
        else:
            try:
                baseline = _pruned(baseline, results)
                _atomic_json(baseline_path, baseline)
                compare_results(results, baseline)
                pruned = True
            except OSError as error:
                operation_error = f"could not prune baseline: {error}"
    summary = _summary(
        args.group,
        hashes,
        results,
        baseline_error,
        operation_error,
        log_errors,
        accepted,
        pruned,
    )
    try:
        _atomic_json(artifacts / "summary.json", summary)
    except OSError as error:
        summary["passed"] = False
        print(f"FAIL summary write: {error}")
    for result in results:
        status = "PASS" if summary["checks"][result["name"]]["passed"] else "FAIL"
        print(
            f"{status} {result['name']}: exit={result['exit_code']}, "
            f"raw={sum(result['counts'].values())}, known={result['known']}, "
            f"new={result['new']}, resolved={result['resolved']}"
        )
        if result["error"]:
            print(f"  error: {result['error']}")
            print(f"  details: .artifacts/static-checks/latest/{result['name']}.stdout.txt")
        for key, count in sorted(result["new_keys"].items()):
            print(f"  new {result['name']}: {_display(result['name'], key)} x{count}")
            if result["name"] == "web-eslint":
                print(f"    {result['details'][key]['message']}")
    if baseline_error:
        print(f"FAIL baseline: {baseline_error}")
    if operation_error:
        print(f"FAIL baseline write: {operation_error}")
    for error in log_errors:
        print(f"FAIL artifacts: {error}")
    print("Overall: " + ("PASS" if summary["passed"] else "FAIL"))
    return 0 if summary["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", choices=("all", "python", "web"), default="all")
    parser.add_argument("--accept-baseline", metavar="REASON")
    parser.add_argument("--prune-baseline", action="store_true")
    args = parser.parse_args(argv)
    if args.accept_baseline is not None and (
        not args.accept_baseline.strip() or args.group != "all"
    ):
        parser.error("--accept-baseline needs a reason and requires --group all")
    if args.prune_baseline and args.group == "python":
        parser.error("--prune-baseline requires --group web or all")
    if args.accept_baseline is not None and args.prune_baseline:
        parser.error("--accept-baseline and --prune-baseline cannot be combined")
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
