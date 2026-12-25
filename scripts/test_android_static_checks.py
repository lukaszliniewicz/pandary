from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from scripts import android_static_checks as checks

ROOT_PACKAGE = "io.github.lukaszliniewicz.pandary"
SOURCE_RELATIVE = "apps/android/app/src/main/java/io/github/lukaszliniewicz/pandary/data/Thing.kt"
SOURCE_TEXT = f"package {ROOT_PACKAGE}.data\nclass Thing\n"
RULE_SOURCE = "io.gitlab.arturbosch.detekt.rules.style.MagicNumber"


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _make_root(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path
    (root / "config").mkdir(parents=True)
    (root / "apps/android/app/src/main/java/io/github/lukaszliniewicz/pandary/data").mkdir(
        parents=True
    )
    source = root / SOURCE_RELATIVE
    source.write_text(SOURCE_TEXT, encoding="utf-8")

    ktlint_bytes = b"synthetic-ktlint"
    detekt_bytes = b"synthetic-detekt"
    ktlint_path = root / ".artifacts/test-tools/ktlint"
    detekt_path = root / ".artifacts/test-tools/detekt.jar"
    ktlint_path.parent.mkdir(parents=True)
    ktlint_path.write_bytes(ktlint_bytes)
    ktlint_path.chmod(0o755)
    detekt_path.write_bytes(detekt_bytes)
    config = {
        "schemaVersion": 1,
        "timeoutSeconds": 30,
        "tools": {
            "ktlint": {
                "version": "fixture-ktlint",
                "downloadAsset": "ktlint",
                "filename": ktlint_path.name,
                "url": "https://github.com/example/ktlint",
                "sha256": _sha256(ktlint_bytes),
            },
            "detekt": {
                "version": "fixture-detekt",
                "downloadAsset": "detekt.jar",
                "filename": detekt_path.name,
                "url": "https://github.com/example/detekt.jar",
                "sha256": _sha256(detekt_bytes),
            },
        },
    }
    (root / checks.TOOLS_CONFIG_PATH).write_text(json.dumps(config), encoding="utf-8")
    (root / checks.DETEKT_CONFIG_PATH).write_text(
        "naming:\n  FunctionNaming:\n    ignoreAnnotated:\n      - Composable\n",
        encoding="utf-8",
    )
    (root / checks.EDITORCONFIG_PATH).write_text(
        "[*]\nend_of_line = lf\n[*.{kt,kts}]\nindent_size = 4\n",
        encoding="utf-8",
    )
    return root, source, ktlint_path


def _diagnostic(rule: str = "standard:some-rule") -> dict[str, Any]:
    return {"line": 1, "column": 1, "rule": rule, "message": "synthetic finding"}


def _ktlint_report(relative: str, count: int = 1) -> bytes:
    report = [{"file": relative, "errors": [_diagnostic() for _ in range(count)]}]
    return json.dumps(report).encode()


def _detekt_report(relative: str, count: int = 1, *, line: int = 2) -> bytes:
    errors = "".join(
        f'<error line="{line}" column="1" severity="warning" '
        f'message="synthetic finding" source="{RULE_SOURCE}" />'
        for _ in range(count)
    )
    return f'<checkstyle><file name="{relative}">{errors}</file></checkstyle>'.encode()


def _runner(
    *,
    ktlint_stdout: bytes = b"[]",
    ktlint_exit: int = 0,
    detekt_xml: bytes | None = b"<checkstyle />",
    detekt_exit: int = 0,
) -> checks.CommandRunner:
    def invoke(command: Sequence[str], cwd: Path, timeout: int):
        del timeout
        if "--reporter=json" in command:
            return subprocess.CompletedProcess(
                list(command), ktlint_exit, stdout=ktlint_stdout, stderr=b""
            )
        report_arg = command[command.index("--report") + 1]
        report_path = Path(report_arg.split(":", maxsplit=1)[1])
        if not report_path.is_absolute():
            report_path = cwd / report_path
        if detekt_xml is not None:
            report_path.write_bytes(detekt_xml)
        return subprocess.CompletedProcess(list(command), detekt_exit, stdout=b"", stderr=b"")

    return invoke


def _execute(
    root: Path,
    runner: checks.CommandRunner,
    run_id: str,
    **kwargs: Any,
) -> tuple[dict[str, Any], int]:
    return checks.execute(
        root,
        tools_dir=Path(".artifacts/test-tools"),
        command_runner=runner,
        java_executable="java-fixture",
        now=lambda: run_id,
        **kwargs,
    )


def _baseline_bytes(root: Path) -> bytes:
    return (root / checks.BASELINE_PATH).read_bytes()


def test_accept_normal_and_prune_ratchet_relocated_replaced_duplicate_findings(
    tmp_path: Path,
) -> None:
    root, source, _ = _make_root(tmp_path)
    initial_ktlint = _ktlint_report(SOURCE_RELATIVE, count=2)
    initial_detekt = _detekt_report(SOURCE_RELATIVE, count=2)

    summary, code = _execute(
        root,
        _runner(
            ktlint_stdout=initial_ktlint,
            ktlint_exit=1,
            detekt_xml=initial_detekt,
            detekt_exit=2,
        ),
        "accept-initial",
        accept_reason="record reviewed fixture findings",
    )
    assert code == 0
    assert summary["baseline"] == "accepted"
    assert summary["status"] == "retained"
    accepted = json.loads(_baseline_bytes(root))
    assert accepted["findings"]["ktlint"][0]["count"] == 2
    assert accepted["findings"]["detekt"][0]["count"] == 2
    baseline_after_accept = _baseline_bytes(root)

    summary, code = _execute(
        root,
        _runner(ktlint_stdout=initial_ktlint, detekt_xml=initial_detekt),
        "normal-retained",
    )
    assert code == 0
    assert summary["counts"]["retained"] == 4
    assert _baseline_bytes(root) == baseline_after_accept
    baseline_before_replacement = _baseline_bytes(root)

    relocated_relative = SOURCE_RELATIVE.replace("Thing.kt", "Replacement.kt")
    relocated = root / relocated_relative
    relocated.parent.mkdir(parents=True, exist_ok=True)
    source.rename(relocated)
    relocated.write_text(f"package {ROOT_PACKAGE}.data\nclass Replacement\n", encoding="utf-8")
    replacement_ktlint = _ktlint_report(relocated_relative, count=2)
    replacement_detekt = _detekt_report(relocated_relative, count=2)
    summary, code = _execute(
        root,
        _runner(ktlint_stdout=replacement_ktlint, detekt_xml=replacement_detekt),
        "normal-replaced",
    )
    assert code == 1
    assert summary["counts"]["new"] == 4
    assert summary["counts"]["resolved"] == 4
    assert _baseline_bytes(root) == baseline_before_replacement

    summary, code = _execute(
        root,
        _runner(ktlint_stdout=replacement_ktlint, detekt_xml=replacement_detekt),
        "accept-replacement",
        accept_reason="accept reviewed replacement identity",
    )
    assert code == 0
    accepted = json.loads(_baseline_bytes(root))
    assert len(accepted["findings"]["ktlint"]) == 2
    assert len(accepted["findings"]["detekt"]) == 2
    assert all(record["count"] == 2 for group in accepted["findings"].values() for record in group)

    summary, code = _execute(root, _runner(), "prune-all", prune_reason="remove fixed debt")
    assert code == 0
    pruned = json.loads(_baseline_bytes(root))
    assert pruned["findings"] == {"ktlint": [], "detekt": []}
    clean_baseline = _baseline_bytes(root)

    summary, code = _execute(
        root,
        _runner(ktlint_stdout=_ktlint_report(relocated_relative, count=1)),
        "prune-grow",
        prune_reason="must reject new debt",
    )
    assert code == 1
    assert any("prune rejected" in error for error in summary["errors"])
    assert _baseline_bytes(root) == clean_baseline


@pytest.mark.parametrize(
    ("label", "report", "exit_code"),
    [
        ("empty", b"", 0),
        ("malformed", b"{", 0),
        ("wrong-root", b"{}", 0),
        ("traversal", b'[{"file":"../../escape.kt","errors":[]}]', 0),
        ("outside", b'[{"file":"/etc/passwd","errors":[]}]', 0),
        ("unknown", b'[{"file":"apps/android/unknown.kt","errors":[]}]', 0),
        (
            "duplicate-file-entry",
            json.dumps(
                [
                    {"file": SOURCE_RELATIVE, "errors": []},
                    {"file": SOURCE_RELATIVE, "errors": []},
                ]
            ).encode(),
            0,
        ),
        ("nonzero-empty-diagnostics", b"[]", 1),
    ],
)
def test_bad_ktlint_reports_never_accept_baseline(
    tmp_path: Path, label: str, report: bytes, exit_code: int
) -> None:
    root, _, _ = _make_root(tmp_path)
    summary, code = _execute(
        root,
        _runner(ktlint_stdout=report, ktlint_exit=exit_code),
        f"bad-ktlint-{label}",
        accept_reason="should fail before accepting",
    )
    assert code == 1
    assert summary["status"] == "failed"
    assert not (root / checks.BASELINE_PATH).exists()


@pytest.mark.parametrize(
    ("label", "report", "exit_code"),
    [
        ("missing", None, 0),
        ("empty", b"", 0),
        ("malformed", b"<checkstyle>", 0),
        ("wrong-root", b"<report />", 0),
        ("traversal", b'<checkstyle><file name="../../escape.kt" /></checkstyle>', 0),
        ("outside", b'<checkstyle><file name="/etc/passwd" /></checkstyle>', 0),
        (
            "unknown",
            b'<checkstyle><file name="apps/android/unknown.kt" /></checkstyle>',
            0,
        ),
        ("finding-code-empty-diagnostics", b"<checkstyle />", 2),
    ],
)
def test_bad_detekt_reports_never_accept_baseline(
    tmp_path: Path, label: str, report: bytes | None, exit_code: int
) -> None:
    root, _, _ = _make_root(tmp_path)
    summary, code = _execute(
        root,
        _runner(detekt_xml=report, detekt_exit=exit_code),
        f"bad-detekt-{label}",
        accept_reason="should fail before accepting",
    )
    assert code == 1
    assert summary["status"] == "failed"
    assert not (root / checks.BASELINE_PATH).exists()


def test_invalid_tool_exit_and_diagnostic_shape_are_fatal(tmp_path: Path) -> None:
    root, _, _ = _make_root(tmp_path)
    valid_report = _ktlint_report(SOURCE_RELATIVE)
    summary, code = _execute(
        root,
        _runner(ktlint_stdout=valid_report, ktlint_exit=2),
        "ktlint-exit-two",
        accept_reason="must not accept tool error",
    )
    assert code == 1
    assert any("code 2" in error for error in summary["errors"])
    assert not (root / checks.BASELINE_PATH).exists()

    invalid_diagnostic = json.dumps(
        [{"file": SOURCE_RELATIVE, "errors": [{"line": 1, "rule": "x"}]}]
    ).encode()
    summary, code = _execute(
        root,
        _runner(ktlint_stdout=invalid_diagnostic),
        "ktlint-invalid-diagnostic",
        accept_reason="must not accept incomplete diagnostics",
    )
    assert code == 1
    assert any("omits required fields" in error for error in summary["errors"])
    assert not (root / checks.BASELINE_PATH).exists()


@pytest.mark.parametrize(
    ("label", "exit_code", "report"),
    [
        ("usage-code-with-report", 1, _detekt_report(SOURCE_RELATIVE)),
        ("internal-code-with-report", 3, _detekt_report(SOURCE_RELATIVE)),
        ("finding-code-without-findings", 2, b"<checkstyle />"),
    ],
)
def test_detekt_non_finding_exit_codes_and_empty_finding_exit_never_accept(
    tmp_path: Path, label: str, exit_code: int, report: bytes
) -> None:
    root, _, _ = _make_root(tmp_path)
    summary, code = _execute(
        root,
        _runner(detekt_xml=report, detekt_exit=exit_code),
        f"detekt-{label}",
        accept_reason="only the verified findings exit is accepted",
    )
    assert code == 1
    assert summary["status"] == "failed"
    assert not (root / checks.BASELINE_PATH).exists()
    if exit_code == 2:
        assert any("without report diagnostics" in error for error in summary["errors"])
    else:
        assert any(f"unexpected code {exit_code}" in error for error in summary["errors"])


def test_missing_and_bad_cache_tools_are_fatal(tmp_path: Path) -> None:
    root, _, ktlint_path = _make_root(tmp_path)
    ktlint_path.unlink()
    summary, code = _execute(root, _runner(), "missing-tools")
    assert code == 1
    assert any("missing pinned tool" in error for error in summary["errors"])

    root, _, ktlint_path = _make_root(tmp_path / "bad-cache")
    ktlint_path.write_bytes(b"altered cache")
    summary, code = _execute(
        root,
        _runner(),
        "bad-cache-digest",
        accept_reason="bad tools must not produce allowance",
    )
    assert code == 1
    assert any("checksum mismatch" in error for error in summary["errors"])
    assert not (root / checks.BASELINE_PATH).exists()


def test_bad_download_digest_is_removed_without_installing_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _, _ = _make_root(tmp_path)
    config = checks.load_tool_config(root)
    tools_dir = root / ".artifacts/download-test"

    def wrong_download(url: str, timeout: int):
        del url, timeout
        return io.BytesIO(b"wrong digest")

    monkeypatch.setattr(checks.urllib.request, "urlopen", wrong_download)
    with pytest.raises(checks.StaticCheckError, match="failed SHA-256 verification"):
        checks.verify_tools(root, config, tools_dir, download_missing=True)
    assert list(tools_dir.iterdir()) == []


def test_baseline_policy_drift_and_failed_prune_preserve_bytes(tmp_path: Path) -> None:
    root, _, _ = _make_root(tmp_path)
    summary, code = _execute(root, _runner(), "accept-clean", accept_reason="clean start")
    assert code == 0
    baseline_before = _baseline_bytes(root)

    (root / checks.DETEKT_CONFIG_PATH).write_text("style:\n  MagicNumber:\n    active: false\n")
    summary, code = _execute(root, _runner(), "normal-config-drift")
    assert code == 1
    assert any("policy drift" in error for error in summary["errors"])
    assert _baseline_bytes(root) == baseline_before

    summary, code = _execute(
        root,
        _runner(),
        "prune-config-drift",
        prune_reason="cannot prune under changed policy",
    )
    assert code == 1
    assert _baseline_bytes(root) == baseline_before


def test_artifact_path_escape_is_rejected(tmp_path: Path) -> None:
    root, _, _ = _make_root(tmp_path)
    summary, code = checks.execute(
        root,
        tools_dir=root.parent / "outside-tools",
        command_runner=_runner(),
        java_executable="java-fixture",
        now=lambda: "outside-tools",
    )
    assert code == 1
    assert any("path escapes repository root" in error for error in summary["errors"])


def test_source_manifest_covers_android_kotlin_and_gradle_but_detekt_main_only(
    tmp_path: Path,
) -> None:
    root, _, _ = _make_root(tmp_path)
    extra = {
        "apps/android/build.gradle.kts": "plugins {}\n",
        "apps/android/app/src/test/java/UnitTest.kt": "class UnitTest\n",
        "apps/android/app/src/androidTest/java/DeviceTest.kt": "class DeviceTest\n",
        "apps/android/app/src/main/java/Extra.kt": "class Extra\n",
        "apps/android/app/src/main/generated/Generated.kt": "class Generated\n",
        "apps/android/app/build/generated/Generated.kt": "class Built\n",
        "apps/android/.gradle/cache/Generated.kt": "class Cached\n",
        "apps/android/app/build/outputs/Generated.kt": "class Output\n",
        "apps/android/app/src/main/intermediates/Generated.kt": "class Intermediate\n",
    }
    for relative, text in extra.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    manifest = checks._source_manifest(root)
    ktlint_paths = {item.relative for item in manifest.ktlint_files}
    main_paths = {item.relative for item in manifest.main_files}
    assert "apps/android/build.gradle.kts" in ktlint_paths
    assert "apps/android/app/src/test/java/UnitTest.kt" in ktlint_paths
    assert "apps/android/app/src/androidTest/java/DeviceTest.kt" in ktlint_paths
    assert "apps/android/app/src/main/generated/Generated.kt" not in ktlint_paths
    assert "apps/android/app/build/generated/Generated.kt" not in ktlint_paths
    assert "apps/android/.gradle/cache/Generated.kt" not in ktlint_paths
    assert "apps/android/app/src/test/java/UnitTest.kt" not in main_paths
    assert "apps/android/app/src/main/java/Extra.kt" in main_paths
    assert all(path.startswith("apps/android/app/src/main/") for path in main_paths)


def test_detekt_multifile_input_uses_platform_separator_and_allows_commas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _, ktlint_path = _make_root(tmp_path)
    for relative in (
        "apps/android/app/src/main/java/io/github/lukaszliniewicz/pandary/domain/Model.kt",
        "apps/android/app/src/main/java/io/github/lukaszliniewicz/pandary/media/Comma,Name.kt",
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("class Synthetic\n", encoding="utf-8")

    manifest = checks._source_manifest(root)
    tool_paths = {"ktlint": ktlint_path, "detekt": ktlint_path}
    commands = checks._tool_command(
        root, root / ".artifacts/run", tool_paths, manifest, "java-fixture"
    )
    # stdout carries ktlint's JSON report, so its own logging must stay off stdout.
    assert commands["ktlint"][1:3] == ["--log-level=error", "--reporter=json"]
    input_arg = commands["detekt"][commands["detekt"].index("--input") + 1]
    expected_paths = [item.relative for item in manifest.main_files]
    assert input_arg == os.pathsep.join(expected_paths)
    assert len(expected_paths) == 3
    assert any(",Name.kt" in path for path in expected_paths)

    # Exercise the Windows CLI separator contract without running on Windows.
    monkeypatch.setattr(checks.os, "pathsep", ";")
    commands = checks._tool_command(
        root, root / ".artifacts/run-windows", tool_paths, manifest, "java-fixture"
    )
    input_arg = commands["detekt"][commands["detekt"].index("--input") + 1]
    assert input_arg == ";".join(expected_paths)

    invalid = (
        root
        / "apps/android/app/src/main/java/io/github/lukaszliniewicz/pandary/domain/Semi;Colon.kt"
    )
    invalid.write_text("class InvalidName\n", encoding="utf-8")
    manifest = checks._source_manifest(root)
    with pytest.raises(checks.StaticCheckError, match="platform separator"):
        checks._tool_command(
            root, root / ".artifacts/run-invalid", tool_paths, manifest, "java-fixture"
        )


def test_lower_package_ui_import_is_fatal_and_root_import_and_scc_are_advisory(
    tmp_path: Path,
) -> None:
    root, data_source, _ = _make_root(tmp_path)
    data_source.write_text(
        f"package {ROOT_PACKAGE}.data\n"
        f"import {ROOT_PACKAGE}.ui.screens.Screen\n"
        f"import {ROOT_PACKAGE}.PandaryApplication\n"
        f"import {ROOT_PACKAGE}.domain.Model\n"
        "class Thing\n",
        encoding="utf-8",
    )
    domain_source = (
        root / "apps/android/app/src/main/java/io/github/lukaszliniewicz/pandary/domain/Model.kt"
    )
    domain_source.parent.mkdir(parents=True)
    domain_source.write_text(
        f"package {ROOT_PACKAGE}.domain\nimport {ROOT_PACKAGE}.data.Thing\nclass Model\n",
        encoding="utf-8",
    )

    report = checks.package_boundary_report(checks._source_manifest(root))
    assert report["violations"] == [
        {
            "file": SOURCE_RELATIVE,
            "package": f"{ROOT_PACKAGE}.data",
            "import": f"{ROOT_PACKAGE}.ui.screens.Screen",
        }
    ]
    assert report["applicationRootAdvisories"] == [
        {
            "file": SOURCE_RELATIVE,
            "package": f"{ROOT_PACKAGE}.data",
            "import": f"{ROOT_PACKAGE}.PandaryApplication",
        }
    ]
    assert report["importCyclesAdvisory"] == [[f"{ROOT_PACKAGE}.data", f"{ROOT_PACKAGE}.domain"]]

    summary, code = _execute(root, _runner(), "boundary-failure", accept_reason="must fail")
    assert code == 1
    assert any("package boundary gate" in error for error in summary["errors"])
    assert not (root / checks.BASELINE_PATH).exists()


def test_successful_baseline_and_machine_reports_are_atomic_json(tmp_path: Path) -> None:
    root, _, _ = _make_root(tmp_path)
    _summary, code = _execute(root, _runner(), "atomic-success", accept_reason="fixture clean")
    assert code == 0
    run_dir = root / checks.ARTIFACT_ROOT / "atomic-success"
    summary_bytes = (run_dir / "summary.json").read_bytes()
    latest_bytes = (root / checks.ARTIFACT_ROOT / "latest.json").read_bytes()
    assert summary_bytes == latest_bytes
    assert json.loads(summary_bytes)["baseline"] == "accepted"
    assert json.loads(_baseline_bytes(root))["lastAcceptedReason"] == "fixture clean"
    assert not list((root / checks.BASELINE_PATH.parent).glob(".android-static-baseline.json.*"))
    assert not list((root / checks.ARTIFACT_ROOT).rglob(".summary.json.*"))
    assert not list((root / checks.ARTIFACT_ROOT).glob(".latest.json.*"))


def test_failed_atomic_baseline_replace_keeps_previous_bytes_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _, _ = _make_root(tmp_path)
    _, code = _execute(root, _runner(), "atomic-first", accept_reason="first")
    assert code == 0
    baseline_path = root / checks.BASELINE_PATH
    original = baseline_path.read_bytes()
    real_replace = os.replace

    def fail_baseline_replace(source: str | os.PathLike[str], destination: str | os.PathLike[str]):
        if Path(destination) == baseline_path:
            raise OSError("synthetic replace failure")
        real_replace(source, destination)

    monkeypatch.setattr(checks.os, "replace", fail_baseline_replace)
    summary, code = _execute(root, _runner(), "atomic-failure", accept_reason="second")
    assert code == 1
    assert _baseline_bytes(root) == original
    assert any("synthetic replace failure" in error for error in summary["errors"])
    assert not list(baseline_path.parent.glob(".android-static-baseline.json.*"))


def test_imports_within_one_package_are_not_an_architectural_cycle(tmp_path: Path) -> None:
    root, source, _ = _make_root(tmp_path)
    source.write_text(
        f"package {ROOT_PACKAGE}.data\nimport {ROOT_PACKAGE}.data.Other\nclass Thing\n"
    )
    report = checks.package_boundary_report(checks._source_manifest(root))
    assert report["importCyclesAdvisory"] == []
