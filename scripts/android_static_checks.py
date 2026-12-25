#!/usr/bin/env python3
"""Run pinned, type-free Kotlin static checks for the Android project.

The runner deliberately keeps source identity and baseline mutation rules local
to this script. Gradle compilation, Android lint, and instrumentation remain
separate CI steps.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

BASELINE_SCHEMA_VERSION = 1
IDENTITY_POLICY_VERSION = 1
ROOT_PACKAGE = "io.github.lukaszliniewicz.pandary"
LOWER_PACKAGES = ("data", "domain", "sync", "printing", "media", "discovery")
EXCLUDED_DIRS = {
    ".gradle",
    "build",
    "generated",
    "intermediates",
    "outputs",
}
ARTIFACT_ROOT = Path(".artifacts/android-static-checks")
DEFAULT_TOOLS_DIR = Path(".artifacts/android-tools")
BASELINE_PATH = Path("config/android-static-baseline.json")
TOOLS_CONFIG_PATH = Path("config/android-static-tools.json")
DETEKT_CONFIG_PATH = Path("config/android-detekt.yml")
EDITORCONFIG_PATH = Path(".editorconfig")
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PACKAGE_RE = re.compile(r"^\s*package\s+([A-Za-z_][\w.]*)\s*;?\s*$")
IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*(?:\.\*)?)(?:\s+as\s+[A-Za-z_]\w*)?\s*;?\s*$")
WHITESPACE_RE = re.compile(r"\s+")


class StaticCheckError(RuntimeError):
    """An infrastructure, policy, or report-integrity failure."""


FindingKey = tuple[str, ...]
FindingCounts = Counter[FindingKey]
CommandRunner = Callable[[Sequence[str], Path, int], subprocess.CompletedProcess[bytes]]


@dataclass(frozen=True)
class ToolPin:
    name: str
    version: str
    download_asset: str
    filename: str
    url: str
    sha256: str


@dataclass(frozen=True)
class ToolConfig:
    timeout_seconds: int
    pins: dict[str, ToolPin]
    policy_sha256: str


@dataclass(frozen=True)
class KotlinFile:
    path: Path
    relative: str
    content: bytes
    text: str
    sha256: str


@dataclass(frozen=True)
class SourceManifest:
    ktlint_files: tuple[KotlinFile, ...]
    main_files: tuple[KotlinFile, ...]
    packages: tuple[str, ...]
    imports: tuple[tuple[str, str, str], ...]


@dataclass(frozen=True)
class ToolResult:
    name: str
    exit_code: int
    findings: FindingCounts


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
    except OSError as exc:
        raise StaticCheckError(f"cannot read pinned tool {path.name}: {exc}") from exc
    return digest.hexdigest()


def _json_object_no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise StaticCheckError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _read_json(path: Path, description: str) -> Any:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise StaticCheckError(f"cannot read {description} at {path}: {exc}") from exc
    if not raw.strip():
        raise StaticCheckError(f"{description} is empty: {path}")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StaticCheckError(f"{description} is malformed JSON: {path}: {exc}") from exc


def _require_exact_keys(value: Any, keys: set[str], description: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise StaticCheckError(f"{description} must contain exactly: {', '.join(sorted(keys))}")
    return value


def _safe_relative_path(value: str, description: str) -> str:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise StaticCheckError(f"unsafe {description}: {value!r}")
    pure = PurePosixPath(value)
    if pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise StaticCheckError(f"unsafe {description}: {value!r}")
    normalized = pure.as_posix()
    if normalized != value:
        raise StaticCheckError(f"non-canonical {description}: {value!r}")
    return normalized


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _assert_no_symlink_components(path: Path, root: Path) -> None:
    path_abs = path.absolute()
    root_abs = root.absolute()
    if not _inside(path_abs, root_abs):
        raise StaticCheckError(f"path escapes repository root: {path}")
    current = root_abs
    relative = path_abs.relative_to(root_abs)
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise StaticCheckError(f"symlinked path is not allowed: {current}")


def _validate_artifacts_directory(path: Path, root: Path, *, create: bool) -> Path:
    artifacts = root / ".artifacts"
    path = path if path.is_absolute() else root / path
    _assert_no_symlink_components(path, root)
    resolved_root = root.resolve()
    resolved_artifacts = artifacts.resolve(strict=False)
    resolved_path = path.resolve(strict=False)
    if not _inside(resolved_artifacts, resolved_root) or not _inside(
        resolved_path, resolved_artifacts
    ):
        raise StaticCheckError(f"tool/report directory must be under repository .artifacts: {path}")
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def _atomic_write(path: Path, content: bytes, root: Path) -> None:
    _assert_no_symlink_components(path.parent, root)
    if path.exists() and path.is_symlink():
        raise StaticCheckError(f"refusing to replace symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _atomic_json(path: Path, value: Any, root: Path) -> None:
    raw = (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write(path, raw, root)


def _policy_digest(root: Path, tools_raw: bytes) -> str:
    components: dict[str, str] = {
        "identityPolicyVersion": str(IDENTITY_POLICY_VERSION),
        "tools": _sha256_bytes(tools_raw),
    }
    for rel in (DETEKT_CONFIG_PATH, EDITORCONFIG_PATH):
        path = root / rel
        try:
            components[rel.as_posix()] = _sha256_bytes(path.read_bytes())
        except OSError as exc:
            raise StaticCheckError(f"cannot read policy file {rel}: {exc}") from exc
    canonical = json.dumps(components, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return _sha256_bytes(canonical)


def load_tool_config(root: Path) -> ToolConfig:
    config_path = root / TOOLS_CONFIG_PATH
    try:
        raw = config_path.read_bytes()
    except OSError as exc:
        raise StaticCheckError(f"cannot read tool pin configuration: {exc}") from exc
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StaticCheckError(f"tool pin configuration is malformed: {exc}") from exc
    data = _require_exact_keys(data, {"schemaVersion", "timeoutSeconds", "tools"}, "tool config")
    if data["schemaVersion"] != 1:
        raise StaticCheckError(f"unsupported tool config schema: {data['schemaVersion']!r}")
    timeout = data["timeoutSeconds"]
    if not isinstance(timeout, int) or isinstance(timeout, bool) or not 1 <= timeout <= 1800:
        raise StaticCheckError("tool timeoutSeconds must be an integer from 1 to 1800")
    tool_values = data["tools"]
    if not isinstance(tool_values, dict) or set(tool_values) != {"ktlint", "detekt"}:
        raise StaticCheckError("tool config must pin exactly ktlint and detekt")
    pins: dict[str, ToolPin] = {}
    required_pin_keys = {"version", "downloadAsset", "filename", "url", "sha256"}
    for name, value in tool_values.items():
        value = _require_exact_keys(value, required_pin_keys, f"{name} pin")
        strings = ("version", "downloadAsset", "filename", "url", "sha256")
        if any(not isinstance(value[key], str) or not value[key] for key in strings):
            raise StaticCheckError(f"{name} pin contains an empty or non-string value")
        if not SHA256_RE.fullmatch(value["sha256"]):
            raise StaticCheckError(f"{name} pin has an invalid SHA-256")
        if "/" in value["filename"] or value["filename"] in {".", ".."}:
            raise StaticCheckError(f"unsafe {name} cache filename")
        if not value["url"].startswith("https://github.com/"):
            raise StaticCheckError(f"{name} download URL must use official GitHub HTTPS")
        pins[name] = ToolPin(
            name=name,
            version=value["version"],
            download_asset=value["downloadAsset"],
            filename=value["filename"],
            url=value["url"],
            sha256=value["sha256"],
        )
    return ToolConfig(
        timeout_seconds=timeout,
        pins=pins,
        policy_sha256=_policy_digest(root, raw),
    )


def _tool_signature(config: ToolConfig) -> dict[str, dict[str, str]]:
    return {
        name: {"version": pin.version, "sha256": pin.sha256}
        for name, pin in sorted(config.pins.items())
    }


def _validate_baseline_findings(value: Any) -> dict[str, list[dict[str, Any]]]:
    value = _require_exact_keys(value, {"ktlint", "detekt"}, "baseline findings")
    result: dict[str, list[dict[str, Any]]] = {}
    for tool in ("ktlint", "detekt"):
        records = value[tool]
        if not isinstance(records, list):
            raise StaticCheckError(f"baseline {tool} findings must be a list")
        normalized: list[dict[str, Any]] = []
        seen: set[FindingKey] = set()
        for record in records:
            expected = (
                {"file", "fileSha256", "count"}
                if tool == "ktlint"
                else {"file", "rule", "lineSha256", "count"}
            )
            record = _require_exact_keys(record, expected, f"baseline {tool} finding")
            path = _safe_relative_path(record["file"], "baseline path")
            if not path.startswith("apps/android/"):
                raise StaticCheckError(f"baseline path is outside apps/android: {path}")
            hash_name = "fileSha256" if tool == "ktlint" else "lineSha256"
            if not isinstance(record[hash_name], str) or not SHA256_RE.fullmatch(record[hash_name]):
                raise StaticCheckError(f"baseline {tool} finding has an invalid identity hash")
            key: FindingKey
            if tool == "ktlint":
                key = (path, record[hash_name])
            else:
                if not isinstance(record["rule"], str) or not record["rule"]:
                    raise StaticCheckError("baseline Detekt finding has an invalid rule")
                key = (path, record["rule"], record[hash_name])
            count = record["count"]
            if not isinstance(count, int) or isinstance(count, bool) or count < 1:
                raise StaticCheckError(f"baseline {tool} finding count must be positive")
            if key in seen:
                raise StaticCheckError(f"duplicate baseline {tool} identity: {key}")
            seen.add(key)
            normalized.append(dict(record))
        result[tool] = normalized
    return result


def load_baseline(root: Path) -> dict[str, Any] | None:
    path = root / BASELINE_PATH
    if not path.exists():
        return None
    if path.is_symlink():
        raise StaticCheckError(f"baseline path may not be a symlink: {path}")
    data = _read_json(path, "Android static baseline")
    data = _require_exact_keys(
        data,
        {
            "schemaVersion",
            "policySha256",
            "tools",
            "findings",
            "lastAcceptedAt",
            "lastAcceptedReason",
        },
        "Android static baseline",
    )
    if data["schemaVersion"] != BASELINE_SCHEMA_VERSION:
        raise StaticCheckError(f"unsupported baseline schema: {data['schemaVersion']!r}")
    if not isinstance(data["policySha256"], str) or not SHA256_RE.fullmatch(data["policySha256"]):
        raise StaticCheckError("baseline has an invalid policy fingerprint")
    tools = _require_exact_keys(data["tools"], {"ktlint", "detekt"}, "baseline tools")
    for name in ("ktlint", "detekt"):
        tool = _require_exact_keys(tools[name], {"version", "sha256"}, f"baseline {name}")
        if not isinstance(tool["version"], str) or not tool["version"]:
            raise StaticCheckError(f"baseline {name} version is invalid")
        if not isinstance(tool["sha256"], str) or not SHA256_RE.fullmatch(tool["sha256"]):
            raise StaticCheckError(f"baseline {name} checksum is invalid")
    for key in ("lastAcceptedAt", "lastAcceptedReason"):
        if not isinstance(data[key], str):
            raise StaticCheckError(f"baseline {key} must be a string")
    data["findings"] = _validate_baseline_findings(data["findings"])
    return data


def _counter_from_records(tool: str, records: list[dict[str, Any]]) -> FindingCounts:
    result: FindingCounts = Counter()
    for record in records:
        identity: FindingKey
        if tool == "ktlint":
            identity = (record["file"], record["fileSha256"])
        else:
            identity = (record["file"], record["rule"], record["lineSha256"])
        result[identity] = record["count"]
    return result


def _records_from_counter(tool: str, counts: FindingCounts) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for identity, count in sorted(counts.items()):
        if count <= 0:
            continue
        if tool == "ktlint":
            file, file_sha = identity
            records.append({"file": file, "fileSha256": file_sha, "count": count})
        else:
            file, rule, line_sha = identity
            records.append({"file": file, "rule": rule, "lineSha256": line_sha, "count": count})
    return records


def _current_findings(baseline: dict[str, Any] | None) -> dict[str, FindingCounts]:
    if baseline is None:
        return {"ktlint": Counter(), "detekt": Counter()}
    return {
        tool: _counter_from_records(tool, baseline["findings"][tool])
        for tool in ("ktlint", "detekt")
    }


def _containment_relative(path: Path, root: Path, expected: set[str], description: str) -> str:
    candidate = path if path.is_absolute() else root / path
    try:
        resolved = candidate.resolve(strict=False)
        rel = resolved.relative_to(root.resolve()).as_posix()
    except (OSError, ValueError) as exc:
        raise StaticCheckError(f"{description} escapes repository root: {path}") from exc
    rel = _safe_relative_path(rel, description)
    if rel not in expected:
        raise StaticCheckError(f"{description} is not one of the checked Kotlin files: {rel}")
    return rel


def _read_kotlin_file(path: Path, root: Path) -> KotlinFile:
    if path.is_symlink():
        raise StaticCheckError(f"symlinked Kotlin source is not allowed: {path}")
    try:
        resolved = path.resolve(strict=True)
        relative = resolved.relative_to(root.resolve()).as_posix()
        content = path.read_bytes()
        text = content.decode("utf-8")
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise StaticCheckError(f"cannot safely read Kotlin source {path}: {exc}") from exc
    _safe_relative_path(relative, "Kotlin source path")
    return KotlinFile(
        path=path, relative=relative, content=content, text=text, sha256=_sha256_bytes(content)
    )


def _walk_kotlin_files(directory: Path, root: Path) -> tuple[KotlinFile, ...]:
    if not directory.exists() or not directory.is_dir():
        return ()
    files: list[KotlinFile] = []
    for current, dirs, names in os.walk(directory, topdown=True, followlinks=False):
        current_path = Path(current)
        retained_dirs: list[str] = []
        for name in sorted(dirs):
            child = current_path / name
            if name in EXCLUDED_DIRS:
                continue
            if child.is_symlink():
                raise StaticCheckError(
                    f"symlinked Android source directory is not allowed: {child}"
                )
            retained_dirs.append(name)
        dirs[:] = retained_dirs
        for name in sorted(names):
            if not name.endswith((".kt", ".kts")):
                continue
            files.append(_read_kotlin_file(current_path / name, root))
    return tuple(sorted(files, key=lambda item: item.relative))


def _source_manifest(root: Path) -> SourceManifest:
    android_root = root / "apps/android"
    if android_root.is_symlink():
        raise StaticCheckError("apps/android may not be a symlink")
    all_files = _walk_kotlin_files(android_root, root)
    main_files = _walk_kotlin_files(android_root / "app/src/main", root)
    if not all_files:
        raise StaticCheckError("no Android Kotlin or Kotlin Gradle source files were found")
    if not main_files:
        raise StaticCheckError("no Android main Kotlin source files were found for Detekt")
    imports: list[tuple[str, str, str]] = []
    packages: set[str] = set()
    for source in main_files:
        package: str | None = None
        source_imports: list[str] = []
        for line in source.text.splitlines():
            package_match = PACKAGE_RE.match(line)
            if package_match and package is None:
                package = package_match.group(1)
                continue
            import_match = IMPORT_RE.match(line)
            if import_match:
                source_imports.append(import_match.group(1))
        if package is not None:
            packages.add(package)
            for target in source_imports:
                imports.append((source.relative, package, target))
    return SourceManifest(
        ktlint_files=all_files,
        main_files=main_files,
        packages=tuple(sorted(packages)),
        imports=tuple(imports),
    )


def _is_lower_package(package: str) -> bool:
    prefix = f"{ROOT_PACKAGE}."
    if not package.startswith(prefix):
        return False
    first = package[len(prefix) :].split(".", maxsplit=1)[0]
    return first in LOWER_PACKAGES


def _is_forbidden_ui_import(target: str) -> bool:
    ui_root = f"{ROOT_PACKAGE}.ui"
    return target == ui_root or target.startswith(f"{ui_root}.")


def _is_application_root_import(target: str) -> bool:
    if target == f"{ROOT_PACKAGE}.*":
        return True
    prefix = f"{ROOT_PACKAGE}."
    if not target.startswith(prefix):
        return False
    suffix = target[len(prefix) :]
    if "." not in suffix and (suffix.endswith("*") or suffix[:1].isupper()):
        return True
    first = suffix.split(".", maxsplit=1)[0].lower()
    return first in {"activity", "activities", "application", "app"}


def _package_graph_cycles(
    imports: tuple[tuple[str, str, str], ...], packages: tuple[str, ...]
) -> list[list[str]]:
    package_set = set(packages)
    adjacency: dict[str, set[str]] = {package: set() for package in package_set}
    for _, source, target in imports:
        if target.endswith(".*"):
            target = target[:-2]
        candidate = target
        target_package: str | None = None
        while candidate:
            if candidate in package_set:
                target_package = candidate
                break
            if "." not in candidate:
                break
            candidate = candidate.rsplit(".", maxsplit=1)[0]
        if target_package is not None and target_package != source:
            adjacency.setdefault(source, set()).add(target_package)
    index = 0
    indexes: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []

    def visit(node: str) -> None:
        nonlocal index
        indexes[node] = index
        lowlinks[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for neighbor in sorted(adjacency.get(node, ())):
            if neighbor not in indexes:
                visit(neighbor)
                lowlinks[node] = min(lowlinks[node], lowlinks[neighbor])
            elif neighbor in on_stack:
                lowlinks[node] = min(lowlinks[node], indexes[neighbor])
        if lowlinks[node] == indexes[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1:
                components.append(sorted(component))

    for package in sorted(adjacency):
        if package not in indexes:
            visit(package)
    return sorted(components)


def package_boundary_report(manifest: SourceManifest) -> dict[str, Any]:
    forbidden: list[dict[str, str]] = []
    application_root_advisories: list[dict[str, str]] = []
    for source, package, target in manifest.imports:
        if not _is_lower_package(package):
            continue
        if _is_forbidden_ui_import(target):
            forbidden.append({"file": source, "package": package, "import": target})
        elif _is_application_root_import(target):
            application_root_advisories.append(
                {"file": source, "package": package, "import": target}
            )
    return {
        "violations": sorted(forbidden, key=lambda item: (item["file"], item["import"])),
        "applicationRootAdvisories": sorted(
            application_root_advisories, key=lambda item: (item["file"], item["import"])
        ),
        "importCyclesAdvisory": _package_graph_cycles(manifest.imports, manifest.packages),
    }


def _tool_config_from_root(root: Path) -> ToolConfig:
    return load_tool_config(root)


def _download_tool(pin: ToolPin, directory: Path) -> Path:
    target = directory / pin.filename
    if target.exists() or target.is_symlink():
        raise StaticCheckError(f"refusing to overwrite existing pinned tool: {target}")
    temporary: Path | None = None
    digest = hashlib.sha256()
    total = 0
    try:
        directory.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix=f".{pin.filename}.", dir=directory)
        temporary = Path(name)
        with (
            os.fdopen(descriptor, "wb") as output,
            urllib.request.urlopen(pin.url, timeout=30) as response,
        ):
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise StaticCheckError(f"download exceeds size limit for {pin.name}")
                digest.update(chunk)
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
    except StaticCheckError:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise
    except (OSError, TimeoutError) as exc:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise StaticCheckError(f"failed downloading {pin.name}: {exc}") from exc
    if total == 0 or digest.hexdigest() != pin.sha256:
        temporary.unlink(missing_ok=True)
        raise StaticCheckError(
            f"downloaded {pin.name} failed SHA-256 verification "
            f"(expected {pin.sha256}, got {digest.hexdigest()})"
        )
    try:
        os.chmod(temporary, 0o755 if pin.name == "ktlint" else 0o644)
        os.replace(temporary, target)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise StaticCheckError(f"cannot install verified {pin.name}: {exc}") from exc
    return target


def verify_tools(
    root: Path,
    config: ToolConfig,
    tools_dir: Path,
    *,
    download_missing: bool,
) -> dict[str, Path]:
    directory = _validate_artifacts_directory(tools_dir, root, create=download_missing)
    paths: dict[str, Path] = {}
    missing: list[str] = []
    for name, pin in config.pins.items():
        path = directory / pin.filename
        if not path.exists():
            missing.append(name)
            continue
        if path.is_symlink() or not path.is_file():
            raise StaticCheckError(f"pinned tool is not a regular file: {path}")
        actual = _sha256_file(path)
        if actual != pin.sha256:
            raise StaticCheckError(
                f"pinned tool checksum mismatch for {name}: expected {pin.sha256}, got {actual}"
            )
        paths[name] = path
    if missing and not download_missing:
        raise StaticCheckError(
            "missing pinned tool(s): "
            + ", ".join(missing)
            + "; run with --download-tools or supply --tools-dir under .artifacts"
        )
    for name in missing:
        pin = config.pins[name]
        path = _download_tool(pin, directory)
        if _sha256_file(path) != pin.sha256:
            raise StaticCheckError(f"installed {name} failed post-install checksum verification")
        paths[name] = path
    # Always verify every cached tool immediately before execution, including manually copied
    # assets. File mode is not part of the pin; the ktlint release asset must be executable.
    for name, pin in config.pins.items():
        path = paths[name]
        if path.is_symlink() or not path.is_file() or _sha256_file(path) != pin.sha256:
            raise StaticCheckError(f"pinned tool changed during preflight: {name}")
        if name == "ktlint" and not os.access(path, os.X_OK):
            raise StaticCheckError(f"verified ktlint asset is not executable: {path}")
    return paths


def _find_java() -> str:
    java = shutil.which("java")
    if java is None:
        raise StaticCheckError("Java/JDK executable `java` is missing from PATH")
    return java


def _run_command(
    command: Sequence[str], cwd: Path, timeout: int
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            list(command),
            cwd=cwd,
            check=False,
            capture_output=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StaticCheckError(f"tool command failed to launch or timed out: {exc}") from exc


def _write_tool_logs(run_dir: Path, name: str, result: subprocess.CompletedProcess[bytes]) -> None:
    (run_dir / f"{name}.stdout.log").write_bytes(result.stdout or b"")
    (run_dir / f"{name}.stderr.log").write_bytes(result.stderr or b"")


def _validate_report_exit(name: str, exit_code: int, finding_count: int) -> None:
    finding_exit_codes = {"ktlint": 1, "detekt": 2}
    if name not in finding_exit_codes:
        raise StaticCheckError(f"unknown static-check tool: {name}")
    finding_exit_code = finding_exit_codes[name]
    if exit_code not in {0, finding_exit_code}:
        raise StaticCheckError(f"{name} exited with unexpected code {exit_code}")
    if exit_code == finding_exit_code and finding_count <= 0:
        raise StaticCheckError(
            f"{name} exited with finding code {exit_code} without report diagnostics"
        )


def _parse_ktlint_report(raw: bytes, root: Path, files: tuple[KotlinFile, ...]) -> FindingCounts:
    if not raw or not raw.strip():
        raise StaticCheckError("ktlint JSON report is missing or empty")
    try:
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object_no_duplicates)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StaticCheckError(f"ktlint JSON report is malformed: {exc}") from exc
    if not isinstance(report, list):
        raise StaticCheckError("ktlint JSON report must be a list")
    expected = {item.relative for item in files}
    by_path = {item.relative: item for item in files}
    findings: FindingCounts = Counter()
    seen_files: set[str] = set()
    for item in report:
        if not isinstance(item, dict) or set(item) != {"file", "errors"}:
            raise StaticCheckError("ktlint report contains a malformed file entry")
        if not isinstance(item["file"], str) or not isinstance(item["errors"], list):
            raise StaticCheckError("ktlint report contains invalid file/errors values")
        relative = _containment_relative(Path(item["file"]), root, expected, "ktlint report path")
        if relative in seen_files:
            raise StaticCheckError(f"ktlint report repeats file entry: {relative}")
        seen_files.add(relative)
        for error in item["errors"]:
            if not isinstance(error, dict):
                raise StaticCheckError("ktlint report contains a malformed diagnostic")
            rule = error.get("rule", error.get("ruleId"))
            line = error.get("line")
            column = error.get("column")
            message = error.get("message")
            if (
                not isinstance(rule, str)
                or not rule
                or not isinstance(line, int)
                or isinstance(line, bool)
                or line < 1
                or not isinstance(column, int)
                or isinstance(column, bool)
                or column < 1
                or not isinstance(message, str)
                or not message
            ):
                raise StaticCheckError("ktlint report diagnostic omits required fields")
            findings[(relative, by_path[relative].sha256)] += 1
    return findings


def _normalized_source_line(text: str, line_number: int, path: str) -> str:
    lines = text.splitlines()
    if line_number > len(lines):
        raise StaticCheckError(
            f"Detekt report line is outside checked source: {path}:{line_number}"
        )
    return WHITESPACE_RE.sub(" ", unicodedata.normalize("NFC", lines[line_number - 1]).strip())


def _parse_detekt_report(raw: bytes, root: Path, files: tuple[KotlinFile, ...]) -> FindingCounts:
    if not raw or not raw.strip():
        raise StaticCheckError("Detekt Checkstyle report is missing or empty")
    try:
        report = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise StaticCheckError(f"Detekt Checkstyle report is malformed XML: {exc}") from exc
    if report.tag != "checkstyle":
        raise StaticCheckError("Detekt report root element must be <checkstyle>")
    expected = {item.relative for item in files}
    by_path = {item.relative: item for item in files}
    findings: FindingCounts = Counter()
    seen_files: set[str] = set()
    for file_element in report:
        if file_element.tag != "file" or set(file_element.attrib) != {"name"}:
            raise StaticCheckError("Detekt report contains a malformed file entry")
        relative = _containment_relative(
            Path(file_element.attrib["name"]), root, expected, "Detekt report path"
        )
        if relative in seen_files:
            raise StaticCheckError(f"Detekt report repeats file entry: {relative}")
        seen_files.add(relative)
        source = by_path[relative]
        for error in file_element:
            if error.tag != "error":
                raise StaticCheckError("Detekt report contains an unexpected child element")
            required = {"line", "column", "severity", "message", "source"}
            if set(error.attrib) != required:
                raise StaticCheckError("Detekt report diagnostic has missing or extra attributes")
            try:
                line = int(error.attrib["line"])
                column = int(error.attrib["column"])
            except ValueError as exc:
                raise StaticCheckError("Detekt report diagnostic has invalid line/column") from exc
            if (
                line < 1
                or column < 1
                or not error.attrib["severity"]
                or not error.attrib["message"]
            ):
                raise StaticCheckError("Detekt report diagnostic contains invalid values")
            rule_path = error.attrib["source"].replace("/", ".").replace(":", ".")
            rule = rule_path.rsplit(".", maxsplit=1)[-1]
            if not rule:
                raise StaticCheckError("Detekt report diagnostic omits its rule identity")
            source_line = _normalized_source_line(source.text, line, relative)
            if not source_line:
                raise StaticCheckError(
                    f"Detekt finding has an empty source-line identity: {relative}"
                )
            line_hash = _sha256_bytes(source_line.encode("utf-8"))
            findings[(relative, rule, line_hash)] += 1
    return findings


def _tool_command(
    root: Path,
    run_dir: Path,
    tools: dict[str, Path],
    manifest: SourceManifest,
    java: str,
) -> dict[str, list[str]]:
    # The JSON report is read from stdout, where ktlint also logs; its WARN that findings
    # are autocorrectable would otherwise turn a plain finding into a malformed report.
    ktlint = [str(tools["ktlint"]), "--log-level=error", "--reporter=json"]
    ktlint.extend(item.relative for item in manifest.ktlint_files)
    input_paths = [item.relative for item in manifest.main_files]
    path_separator = os.pathsep
    if any(path_separator in path for path in input_paths):
        raise StaticCheckError(
            f"Detekt input paths may not contain the platform separator {path_separator!r}"
        )
    inputs = path_separator.join(input_paths)
    detekt_report = run_dir / "detekt-checkstyle.xml"
    detekt = [
        java,
        "-jar",
        str(tools["detekt"]),
        "--input",
        inputs,
        "--config",
        str(root / DETEKT_CONFIG_PATH),
        "--build-upon-default-config",
        "--report",
        f"checkstyle:{detekt_report}",
    ]
    return {"ktlint": ktlint, "detekt": detekt}


def _baseline_diff(current: FindingCounts, allowed: FindingCounts) -> dict[str, FindingCounts]:
    retained: FindingCounts = Counter()
    new: FindingCounts = Counter()
    resolved: FindingCounts = Counter()
    for key in set(current) | set(allowed):
        present = current[key]
        previous = allowed[key]
        if min(present, previous):
            retained[key] = min(present, previous)
        if present > previous:
            new[key] = present - previous
        if previous > present:
            resolved[key] = previous - present
    return {"retained": retained, "new": new, "resolved": resolved}


def _total(counts: FindingCounts) -> int:
    return sum(counts.values())


def _new_baseline(
    config: ToolConfig,
    findings: dict[str, FindingCounts],
    reason: str,
    timestamp: str,
) -> dict[str, Any]:
    return {
        "schemaVersion": BASELINE_SCHEMA_VERSION,
        "policySha256": config.policy_sha256,
        "tools": _tool_signature(config),
        "findings": {
            tool: _records_from_counter(tool, findings[tool]) for tool in ("ktlint", "detekt")
        },
        "lastAcceptedAt": timestamp,
        "lastAcceptedReason": reason,
    }


def _baseline_drift(baseline: dict[str, Any], config: ToolConfig) -> list[str]:
    drift: list[str] = []
    if baseline["policySha256"] != config.policy_sha256:
        drift.append("configuration fingerprint changed")
    if baseline["tools"] != _tool_signature(config):
        drift.append("pinned tool version or checksum changed")
    return drift


def _timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")


def _make_run_directory(root: Path, run_id: str) -> Path:
    parent = root / ARTIFACT_ROOT
    _validate_artifacts_directory(parent, root, create=True)
    run_dir = parent / run_id
    try:
        run_dir.mkdir(mode=0o700, exist_ok=False)
    except OSError as exc:
        raise StaticCheckError(f"cannot create Android static report directory: {exc}") from exc
    return run_dir


def _write_summary(root: Path, run_dir: Path, summary: dict[str, Any]) -> None:
    raw = (json.dumps(summary, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write(run_dir / "summary.json", raw, root)
    _atomic_write(root / ARTIFACT_ROOT / "latest.json", raw, root)


def _prepare_summary(run_id: str) -> dict[str, Any]:
    return {
        "schemaVersion": 1,
        "runId": run_id,
        "generatedAt": datetime.now(UTC).isoformat(),
        "status": "failed",
        "baseline": "unknown",
        "errors": [],
        "tools": {},
        "boundary": {
            "violations": [],
            "applicationRootAdvisories": [],
            "importCyclesAdvisory": [],
        },
        "counts": {
            "cleanFiles": 0,
            "retained": 0,
            "new": 0,
            "resolved": 0,
        },
    }


def _create_baseline_after_accept(
    root: Path,
    config: ToolConfig,
    baseline: dict[str, Any] | None,
    current: dict[str, FindingCounts],
    reason: str,
    timestamp: str,
) -> None:
    merged = _current_findings(baseline)
    if baseline is None:
        merged = {"ktlint": Counter(), "detekt": Counter()}
    for tool in ("ktlint", "detekt"):
        for identity, count in current[tool].items():
            merged[tool][identity] = max(merged[tool][identity], count)
    updated = _new_baseline(config, merged, reason, timestamp)
    _atomic_json(root / BASELINE_PATH, updated, root)


def _prune_baseline(
    root: Path,
    config: ToolConfig,
    baseline: dict[str, Any],
    current: dict[str, FindingCounts],
    reason: str,
    timestamp: str,
    expected_bytes: bytes | None,
) -> None:
    _guard_baseline_unchanged(root, expected_bytes)
    updated = _new_baseline(config, current, reason, timestamp)
    _atomic_json(root / BASELINE_PATH, updated, root)


def _guard_baseline_unchanged(root: Path, expected_bytes: bytes | None) -> None:
    path = root / BASELINE_PATH
    if path.is_symlink():
        raise StaticCheckError("baseline became a symlink during this run")
    if expected_bytes is None:
        if path.exists():
            raise StaticCheckError("baseline appeared during this run; refusing to overwrite it")
        return
    try:
        current = path.read_bytes()
    except OSError as exc:
        raise StaticCheckError(f"cannot re-read baseline before update: {exc}") from exc
    if current != expected_bytes:
        raise StaticCheckError("baseline changed during this run; refusing to overwrite it")


def execute(
    root: Path,
    *,
    tools_dir: Path = DEFAULT_TOOLS_DIR,
    download_tools: bool = False,
    accept_reason: str | None = None,
    prune_reason: str | None = None,
    command_runner: CommandRunner | None = None,
    java_executable: str | None = None,
    now: Callable[[], str] = _timestamp,
) -> tuple[dict[str, Any], int]:
    root = root.resolve()
    run_id = now()
    summary = _prepare_summary(run_id)
    try:
        run_dir = _make_run_directory(root, run_id)
    except StaticCheckError as exc:
        summary["errors"].append(str(exc))
        return summary, 1
    baseline_bytes_before: bytes | None = None
    baseline_path = root / BASELINE_PATH
    if baseline_path.exists() and not baseline_path.is_symlink():
        try:
            baseline_bytes_before = baseline_path.read_bytes()
        except OSError:
            baseline_bytes_before = None
    exit_code = 1
    try:
        if accept_reason is not None and not accept_reason.strip():
            raise StaticCheckError("--accept-baseline requires a non-empty reason")
        if prune_reason is not None and not prune_reason.strip():
            raise StaticCheckError("--prune-baseline requires a non-empty reason")
        if accept_reason is not None and len(accept_reason.strip()) > 500:
            raise StaticCheckError("baseline reason must be at most 500 characters")
        if prune_reason is not None and len(prune_reason.strip()) > 500:
            raise StaticCheckError("baseline reason must be at most 500 characters")

        config = _tool_config_from_root(root)
        baseline = load_baseline(root)
        action = "accept" if accept_reason is not None else "prune" if prune_reason else "normal"
        if baseline is not None:
            drift = _baseline_drift(baseline, config)
            if drift and action != "accept":
                raise StaticCheckError("baseline policy drift: " + "; ".join(drift))
        if action == "prune" and baseline is None:
            raise StaticCheckError("cannot prune because the Android static baseline is missing")

        manifest = _source_manifest(root)
        boundary = package_boundary_report(manifest)
        summary["boundary"] = boundary
        tools_path = tools_dir if tools_dir.is_absolute() else root / tools_dir
        tool_paths = verify_tools(root, config, tools_path, download_missing=download_tools)
        java = java_executable or _find_java()
        invoke = command_runner or _run_command
        commands = _tool_command(root, run_dir, tool_paths, manifest, java)
        parsers = {
            "ktlint": lambda raw: _parse_ktlint_report(raw, root, manifest.ktlint_files),
        }
        tool_results: dict[str, ToolResult] = {}
        for name in ("ktlint", "detekt"):
            completed = invoke(commands[name], root, config.timeout_seconds)
            _write_tool_logs(run_dir, name, completed)
            if name == "ktlint":
                found = parsers[name](completed.stdout or b"")
            else:
                report = run_dir / "detekt-checkstyle.xml"
                if report.is_symlink() or not report.is_file():
                    raise StaticCheckError("Detekt did not create its Checkstyle report")
                if not _inside(report.resolve(), run_dir.resolve()):
                    raise StaticCheckError("Detekt report escaped the run directory")
                found = _parse_detekt_report(report.read_bytes(), root, manifest.main_files)
            _validate_report_exit(name, completed.returncode, _total(found))
            tool_results[name] = ToolResult(name, completed.returncode, found)
            summary["tools"][name] = {
                "exitCode": completed.returncode,
                "findingOccurrences": _total(found),
            }

        current = {name: result.findings for name, result in tool_results.items()}
        allowed = _current_findings(baseline)
        diffs = {
            name: _baseline_diff(current[name], allowed[name]) for name in ("ktlint", "detekt")
        }
        for name in ("ktlint", "detekt"):
            summary["tools"][name].update(
                {
                    "retained": _total(diffs[name]["retained"]),
                    "new": _total(diffs[name]["new"]),
                    "resolved": _total(diffs[name]["resolved"]),
                }
            )
        all_new = sum(_total(diffs[name]["new"]) for name in diffs)
        all_retained = sum(_total(diffs[name]["retained"]) for name in diffs)
        all_resolved = sum(_total(diffs[name]["resolved"]) for name in diffs)
        clean_files = sum(
            len(files) - len({key[0] for key in current[name]})
            for name, files in (
                ("ktlint", manifest.ktlint_files),
                ("detekt", manifest.main_files),
            )
        )
        summary["counts"] = {
            "cleanFiles": clean_files,
            "retained": all_retained,
            "new": all_new,
            "resolved": all_resolved,
        }
        summary["baseline"] = "present" if baseline is not None else "missing"
        summary["policySha256"] = config.policy_sha256
        summary["toolsPinned"] = _tool_signature(config)
        boundary_errors = len(boundary["violations"])
        if boundary_errors:
            raise StaticCheckError(f"package boundary gate found {boundary_errors} UI import(s)")
        if action == "prune" and all_new:
            raise StaticCheckError("prune rejected because current findings exceed the baseline")
        if action == "accept":
            reason = accept_reason.strip() if accept_reason else ""
            _guard_baseline_unchanged(root, baseline_bytes_before)
            _create_baseline_after_accept(root, config, baseline, current, reason, run_id)
            summary["baseline"] = "accepted"
        elif action == "prune":
            if baseline is None:
                raise StaticCheckError(
                    "cannot prune because the Android static baseline is missing"
                )
            reason = prune_reason.strip() if prune_reason else ""
            _prune_baseline(root, config, baseline, current, reason, run_id, baseline_bytes_before)
            summary["baseline"] = "pruned"
        if all_new and action != "accept":
            raise StaticCheckError(f"{all_new} finding occurrence(s) exceed the accepted baseline")
        summary["status"] = (
            "retained" if any(_total(found) for found in current.values()) else "clean"
        )
        exit_code = 0
    except (StaticCheckError, OSError) as exc:
        summary["errors"].append(str(exc))
        exit_code = 1
    finally:
        if baseline_bytes_before is not None and baseline_path.exists():
            try:
                baseline_bytes_after = baseline_path.read_bytes()
            except OSError:
                baseline_bytes_after = None
            if baseline_bytes_after != baseline_bytes_before and not (
                summary.get("baseline") == "accepted" or summary.get("baseline") == "pruned"
            ):
                summary["errors"].append("baseline changed during a rejected static-check run")
                exit_code = 1
        try:
            _write_summary(root, run_dir, summary)
        except (OSError, StaticCheckError) as exc:
            summary["errors"].append(f"cannot write machine summary: {exc}")
            exit_code = 1
    return summary, exit_code


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--download-tools",
        action="store_true",
        help="download missing pinned tools after checking their SHA-256 pins",
    )
    parser.add_argument(
        "--tools-dir",
        type=Path,
        default=DEFAULT_TOOLS_DIR,
        help="verified tool cache directory under repository .artifacts",
    )
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--accept-baseline", metavar="REASON")
    actions.add_argument("--prune-baseline", metavar="REASON")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    summary, exit_code = execute(
        root,
        tools_dir=args.tools_dir,
        download_tools=args.download_tools,
        accept_reason=args.accept_baseline,
        prune_reason=args.prune_baseline,
    )
    counts = summary["counts"]
    print(
        "Android static checks: "
        f"{summary['status']} clean={counts['cleanFiles']} retained={counts['retained']} "
        f"new={counts['new']} resolved={counts['resolved']}"
    )
    for error in summary["errors"]:
        print(f"ERROR: {error}", file=sys.stderr)
    boundary = summary.get("boundary", {})
    for item in boundary.get("violations", []):
        print(
            f"ERROR: forbidden lower-package UI import: {item['file']}: {item['import']}",
            file=sys.stderr,
        )
    if boundary.get("applicationRootAdvisories"):
        print(
            "ADVISORY: lower packages import application/composition roots: "
            f"{len(boundary['applicationRootAdvisories'])}",
            file=sys.stderr,
        )
    if boundary.get("importCyclesAdvisory"):
        print(
            "ADVISORY: package import cycles: "
            + json.dumps(boundary["importCyclesAdvisory"], sort_keys=True),
            file=sys.stderr,
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
