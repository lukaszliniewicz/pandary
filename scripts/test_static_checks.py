"""Focused tests for the static-check debt ratchet."""

from __future__ import annotations

import argparse
import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from scripts import static_checks as checks


def test_ratchet_detects_replacement_and_duplicate_growth() -> None:
    previous = "apps/web/src/a.ts|unused-rule|" + "a" * 64
    replacement = "apps/web/src/a.ts|unused-rule|" + "b" * 64
    result: dict[str, Any] = {
        "name": "web-eslint",
        "kind": "eslint",
        "counts": {replacement: 2},
        "known": 0,
        "new": 0,
        "resolved": 0,
        "new_keys": {},
    }
    checks.compare_results([result], {"eslint": {previous: 2}, "knip": {}, "prettier": {}})
    assert (result["known"], result["new"], result["resolved"]) == (0, 2, 2)

    result["counts"] = {previous: 3}
    checks.compare_results([result], {"eslint": {previous: 2}, "knip": {}, "prettier": {}})
    assert (result["known"], result["new"], result["resolved"]) == (2, 1, 0)


def test_eslint_identity_survives_moving_an_unchanged_line(tmp_path: Path) -> None:
    root = tmp_path
    source = root / "apps/web/src/example.ts"
    source.parent.mkdir(parents=True)
    source.write_text("const unused = 1;\n", encoding="utf-8")
    report = [
        {
            "filePath": str(source),
            "messages": [{"ruleId": "no-unused-vars", "message": "unused", "line": 1}],
        }
    ]
    first, _ = checks.parse_eslint(json.dumps(report), root, root / "apps/web")
    source.write_text("\nconst unused = 1;\n", encoding="utf-8")
    report[0]["messages"][0]["line"] = 2
    moved, _ = checks.parse_eslint(json.dumps(report), root, root / "apps/web")
    assert first == moved


def test_prettier_identity_changes_when_file_bytes_change(tmp_path: Path) -> None:
    root = tmp_path
    source = root / "apps/web/src/example.ts"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"const answer=42\n")
    old, _ = checks.parse_prettier("src/example.ts\n", root, root / "apps/web")
    source.write_bytes(b"const answer = 42;\n")
    current, _ = checks.parse_prettier("src/example.ts\n", root, root / "apps/web")
    old_hash = hashlib.sha256(b"const answer=42\n").hexdigest()
    baseline = {"eslint": {}, "knip": {}, "prettier": {"apps/web/src/example.ts": old_hash}}
    result: dict[str, Any] = {
        "name": "web-prettier",
        "kind": "prettier",
        "counts": current,
        "known": 0,
        "new": 0,
        "resolved": 0,
        "new_keys": {},
    }
    checks.compare_results([result], baseline)
    assert list(old) != list(current)
    assert (result["known"], result["new"], result["resolved"]) == (0, 1, 1)


def _acceptance_results(failed: str | None = None) -> list[dict[str, Any]]:
    results = []
    kinds = {"web-eslint": "eslint", "web-knip": "knip", "web-prettier": "prettier"}
    for name in sorted(checks.CHECK_NAMES):
        kind = kinds.get(name, "hard")
        results.append(
            {
                "name": name,
                "kind": kind,
                "exit_code": 0,
                "error": None,
                "hard_failure": False,
                "counts": {},
                "details": {},
                "new_keys": {},
                "known": 0,
                "new": 0,
                "resolved": 0,
            }
        )
    if failed:
        target = next(result for result in results if result["name"] == failed)
        target["error"] = "invalid report or tool failure"
    return results


@pytest.mark.parametrize("failed", ["web-eslint", "python-mypy"])
def test_report_or_tool_failure_cannot_write_baseline(tmp_path: Path, failed: str) -> None:
    path = tmp_path / "static-baseline.json"
    path.write_text("existing baseline\n", encoding="utf-8")
    before = path.read_bytes()
    hashes: dict[str, str] = dict.fromkeys(checks.CONFIG_FILES, "a" * 64)
    with pytest.raises(ValueError, match="baseline acceptance blocked"):
        checks._accept(path, "reviewed debt", hashes, _acceptance_results(failed), "all", [])
    assert path.read_bytes() == before


def test_pruning_only_removes_or_reduces_allowances() -> None:
    old = "apps/web/src/a.ts|rule|" + "a" * 64
    unseen = "apps/web/src/b.ts|rule|" + "b" * 64
    baseline = {
        "schema": 1,
        "reason": "reviewed debt",
        "date": "2026-10-05T00:00:00Z",
        "config_hashes": dict.fromkeys(checks.CONFIG_FILES, "c" * 64),
        "eslint": {old: 2},
        "knip": {json.dumps(["apps/web/src/a.ts", "exports", "old"]): 2},
        "prettier": {"apps/web/src/a.ts": "d" * 64},
    }
    results = _acceptance_results()
    by_name = {result["name"]: result for result in results}
    by_name["web-eslint"]["counts"] = {old: 1, unseen: 3}
    knip_old = next(iter(baseline["knip"]))
    by_name["web-knip"]["counts"] = {knip_old: 1, '["new.ts","exports","x"]': 1}
    by_name["web-prettier"]["counts"] = {"apps/web/src/a.ts|" + "d" * 64: 1}

    pruned = checks._pruned(baseline, results)
    assert pruned["eslint"] == {old: 1}
    assert pruned["knip"] == {knip_old: 1}
    assert pruned["prettier"] == {"apps/web/src/a.ts": "d" * 64}


def _run_result(
    name: str,
    kind: str,
    counts: dict[str, int] | None = None,
    *,
    exit_code: int = 0,
    hard_failure: bool = False,
) -> dict[str, Any]:
    current_counts = counts or {}
    return {
        "name": name,
        "kind": kind,
        "exit_code": exit_code,
        "stdout": "",
        "stderr": "",
        "error": None,
        "hard_failure": hard_failure,
        "counts": current_counts,
        "details": {key: {"message": "synthetic diagnostic"} for key in current_counts}
        if name == "web-eslint"
        else {},
        "new_keys": {},
        "known": 0,
        "new": 0,
        "resolved": 0,
        "duration_seconds": 0.0,
    }


def _prepare_prune_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    new_debt: bool = False,
    hard_exit: int = 0,
) -> Path:
    root = tmp_path
    for name in checks.CONFIG_FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"config: {name}\n", encoding="utf-8")
    old_lint = "apps/web/src/a.ts|rule|" + "a" * 64
    new_lint = "apps/web/src/a.ts|rule|" + "b" * 64
    knip_key = json.dumps(["apps/web/src/a.ts", "exports", "old"])
    baseline = {
        "schema": 1,
        "reason": "reviewed debt",
        "date": "2026-10-05T00:00:00Z",
        "config_hashes": checks.config_hashes(root),
        "eslint": {old_lint: 2},
        "knip": {knip_key: 2},
        "prettier": {"apps/web/src/a.ts": "d" * 64},
    }
    baseline_path = root / "config/static-baseline.json"
    baseline_path.parent.mkdir(parents=True)
    baseline_path.write_text(json.dumps(baseline), encoding="utf-8")
    lint_counts = {new_lint: 1} if new_debt else {old_lint: 1}
    results = [
        _run_result("web-check", "hard", exit_code=hard_exit),
        _run_result("web-eslint", "eslint", lint_counts, exit_code=1),
        _run_result("web-knip", "knip", {knip_key: 1}, exit_code=1),
        _run_result("web-prettier", "prettier"),
    ]
    monkeypatch.setattr(checks, "run_checks", lambda _specs: results)
    monkeypatch.setattr(checks, "parse_debt", lambda _results, _root: None)
    monkeypatch.setattr(checks, "_logs", lambda _results, _directory: [])
    return baseline_path


@pytest.mark.parametrize("failure", ["new-debt", "hard-exit"])
def test_run_refuses_failed_prune_without_changing_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    baseline_path = _prepare_prune_run(
        tmp_path,
        monkeypatch,
        new_debt=failure == "new-debt",
        hard_exit=1 if failure == "hard-exit" else 0,
    )
    before = baseline_path.read_bytes()
    args = argparse.Namespace(group="web", accept_baseline=None, prune_baseline=True)

    assert checks.run(args, tmp_path) == 1
    assert baseline_path.read_bytes() == before
    if failure == "hard-exit":
        summary = json.loads(
            (tmp_path / ".artifacts/static-checks/latest/summary.json").read_text()
        )
        assert summary["checks"]["web-check"]["passed"] is False


def test_run_successfully_prunes_resolved_allowances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline_path = _prepare_prune_run(tmp_path, monkeypatch)
    args = argparse.Namespace(group="web", accept_baseline=None, prune_baseline=True)

    assert checks.run(args, tmp_path) == 0
    pruned = checks.load_baseline(baseline_path)
    assert next(iter(pruned["eslint"].values())) == 1
    assert next(iter(pruned["knip"].values())) == 1
    assert pruned["prettier"] == {}


def test_summary_fails_on_hard_exit_even_without_failure_flag() -> None:
    results = [_run_result("web-check", "hard", exit_code=1)]
    summary = checks._summary("web", None, results, None, None, [], False, False)
    assert summary["checks"]["web-check"]["passed"] is False
    assert summary["passed"] is False


def test_configuration_drift_blocks_normal_baseline_use() -> None:
    old: dict[str, str] = dict.fromkeys(checks.CONFIG_FILES, "a" * 64)
    current = {**old, "knip.json": "b" * 64}
    with pytest.raises(ValueError, match="configuration changed"):
        checks.validate_config_hashes(old, current)


def test_web_reports_resolve_paths_from_the_package_directory(tmp_path: Path) -> None:
    specs = checks.build_specs(tmp_path, "web")
    by_name = {spec["name"]: spec for spec in specs}
    assert by_name["web-eslint"]["report_cwd"] == tmp_path / "apps/web"
    assert by_name["web-prettier"]["report_cwd"] == tmp_path / "apps/web"


def test_knip_unresolved_unlisted_and_undeclared_binaries_are_fatal() -> None:
    for key in ("unresolved", "unlisted", "binaries"):
        report = {"issues": [{"file": "package.json", key: [{"name": "missing"}]}]}
        with pytest.raises(ValueError, match="cannot be baselined"):
            checks.parse_knip(json.dumps(report), Path("/repo"), Path("/repo"))


def test_knip_normalizes_top_level_and_row_file_arrays() -> None:
    root = Path("/repo")
    report = {
        "files": ["apps/web/src/unused.ts"],
        "issues": [{"files": ["apps/web/src/module.ts"], "exports": [{"name": "unused"}]}],
    }
    counts, details = checks.parse_knip(json.dumps(report), root, root)
    assert len(counts) == 2
    assert {item["file"] for item in details.values()} == {
        "apps/web/src/unused.ts",
        "apps/web/src/module.ts",
    }


@pytest.mark.parametrize(
    ("name", "kind", "stdout"),
    [
        ("web-eslint", "eslint", "[]"),
        ("web-knip", "knip", '{"issues":[]}'),
    ],
)
def test_exit_one_without_normalized_findings_is_fatal(
    tmp_path: Path, name: str, kind: str, stdout: str
) -> None:
    result: dict[str, Any] = {
        "name": name,
        "kind": kind,
        "exit_code": 1,
        "stdout": stdout,
        "report_cwd": tmp_path,
        "error": None,
        "counts": {},
        "details": {},
    }
    checks.parse_debt([result], tmp_path)
    assert "without normalized findings" in result["error"]


def test_run_checks_waits_for_web_sync_before_web_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    specs = checks.build_specs(Path("/repo"), "all")
    completed = threading.Event()

    def fake_run(spec: dict[str, Any]) -> dict[str, Any]:
        if spec["kind"] != "hard":
            assert completed.is_set()
        if spec["name"] == "web-check":
            completed.set()
        return {
            **spec,
            "exit_code": 0,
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
        }

    monkeypatch.setattr(checks, "run_one", fake_run)
    checks.run_checks(specs)
