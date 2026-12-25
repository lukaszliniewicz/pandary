"""Fail-closed contracts for the private local-key development distributor."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
PRODUCTION = ROOT / "deploy" / "production"
DEVELOPMENT = ROOT / "deploy" / "development"
DEVCTL = DEVELOPMENT / "pandary-devctl"
BUILD = ROOT / "scripts" / "build-development-distribution.sh"
RELEASE_WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"


def _write_tool_shims(directory: Path, log: Path) -> None:
    docker = directory / "docker"
    docker.write_text(
        '#!/bin/sh\nif [ "$1" = compose ] && [ "$2" = version ]; then exit 0; fi\nexit 0\n',
        encoding="utf-8",
    )
    docker.chmod(0o755)
    cosign = directory / "cosign"
    cosign.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = version ]; then printf \'%s\\n\' \'{"gitVersion":"v3.1.3"}\'; exit 0; fi\n'
        'if [ "$1" = verify ] && [ -n "${PANDARY_TEST_MUTATE_ARCHIVE:-}" ] '
        '&& [ ! -e "${PANDARY_TEST_MUTATE_ARCHIVE_MARKER:?}" ]; then\n'
        "  printf '%s\\n' 'caller archive replaced after verification' > "
        '"$PANDARY_TEST_MUTATE_ARCHIVE"\n'
        '  : > "$PANDARY_TEST_MUTATE_ARCHIVE_MARKER"\n'
        "fi\n"
        f"printf '%s\\n' \"$*\" >> {log}\n"
        "exit 0\n",
        encoding="utf-8",
    )
    cosign.chmod(0o755)


def _development_manifest(commit: str) -> dict[str, object]:
    digest = "a" * 64
    return {
        "schemaVersion": 1,
        "distributionMode": "development",
        "releaseVersion": f"v0.0.0-dev.{commit}",
        "platforms": ["linux/amd64"],
        "provenance": {"repository": "lukaszliniewicz/pandary"},
        "source": {"commit": commit},
        "images": {
            "api": f"registry.test/pandary-development-api@sha256:{digest}",
            "web": f"registry.test/pandary-development-web@sha256:{digest}",
            "postgres": f"registry.test/pandary-development-postgres@sha256:{digest}",
            "caddy": f"caddy:2.10.2-alpine@sha256:{digest}",
            "valkey": f"valkey/valkey:8.1.1-alpine@sha256:{digest}",
        },
    }


def _write_verified_distribution(tmp_path: Path, commit: str) -> tuple[Path, Path, Path, str]:
    output = tmp_path / "artifacts"
    output.mkdir()
    archive_root = tmp_path / f"pandary-development-{commit}"
    production = archive_root / "deploy" / "production"
    development = archive_root / "deploy" / "development"
    (production / "templates").mkdir(parents=True)
    development.mkdir(parents=True)
    shutil.copy2(PRODUCTION / "compose.yaml", production / "compose.yaml")
    shutil.copy2(PRODUCTION / "pandaryctl", production / "pandaryctl")
    for template in (PRODUCTION / "templates").glob("*.template"):
        shutil.copy2(template, production / "templates" / template.name)
    shutil.copy2(DEVCTL, development / "pandary-devctl")
    archive = output / f"pandary-development-{commit}.tar.gz"
    with tarfile.open(archive, "w:gz") as destination:
        destination.add(archive_root, arcname=archive_root.name, recursive=True)

    manifest = output / f"pandary-development-{commit}.manifest.json"
    manifest.write_text(
        json.dumps(_development_manifest(commit), sort_keys=True) + "\n", encoding="utf-8"
    )
    manifest_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    checksums = output / f"pandary-development-{commit}.SHA256SUMS"
    checksums.write_text(
        f"{manifest_digest}  {manifest.name}\n"
        f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n",
        encoding="ascii",
    )
    (output / f"{manifest.name}.bundle").write_text("test bundle\n", encoding="utf-8")
    (output / f"{checksums.name}.bundle").write_text("test bundle\n", encoding="utf-8")
    public_key = output / "cosign.pub"
    public_key.write_text("public test key\n", encoding="utf-8")
    public_key.chmod(0o644)
    return manifest, archive, public_key, manifest_digest


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_signed_dry_run_binds_local_key_commit_platform_and_digests(
    tmp_path: Path,
) -> None:
    commit = "b" * 40
    manifest, archive, public_key, manifest_digest = _write_verified_distribution(tmp_path, commit)
    shims = tmp_path / "bin"
    shims.mkdir()
    cosign_log = tmp_path / "cosign.log"
    _write_tool_shims(shims, cosign_log)
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    data_root = tmp_path / "data"
    backup_root = tmp_path / "backups"
    environment = {
        **os.environ,
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(install_root),
        "PANDARY_CONFIG_DIR": str(config_root),
        "PANDARY_DATA_DIR": str(data_root),
        "PANDARY_BACKUP_ROOT": str(backup_root),
        "PANDARYCTL_LOCK_FILE": "/dev/null",
        "PANDARY_DEVELOPMENT_CONTROL_LINK": str(tmp_path / "pandary-devctl-link"),
    }
    extracted_devctl = (
        tmp_path / f"pandary-development-{commit}" / "deploy" / "development" / "pandary-devctl"
    )
    completed = subprocess.run(
        [
            "bash",
            str(extracted_devctl),
            "install",
            "--dry-run",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            manifest_digest,
            "--cosign-public-key",
            str(public_key),
            "--distribution-archive",
            str(archive),
        ],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert "stage root-owned development trust metadata" in completed.stdout
    assert "PANDARY_DISTRIBUTION_MODE=development" not in completed.stdout
    assert not install_root.exists()
    assert not config_root.exists()
    assert not data_root.exists()
    assert not backup_root.exists()
    calls = cosign_log.read_text(encoding="utf-8")
    assert calls.count("verify-blob --key") == 2
    assert calls.count("verify --key") == 3
    assert str(public_key) not in calls
    assert "/cosign.pub" in calls


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_packaged_development_controller_preflights_a_fresh_external_host(
    tmp_path: Path,
) -> None:
    shims = tmp_path / "bin"
    shims.mkdir()
    _write_tool_shims(shims, tmp_path / "cosign.log")
    (shims / "ss").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (shims / "getent").write_text(
        "#!/bin/sh\nprintf '%s\\n' '203.0.113.8 STREAM pandary.example.test'\n",
        encoding="utf-8",
    )
    (shims / "curl").write_text("#!/bin/sh\nprintf 502\n", encoding="utf-8")
    for shim in shims.iterdir():
        shim.chmod(0o755)

    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    data_root = tmp_path / "data"
    backup_root = tmp_path / "backups"
    completed = subprocess.run(
        [
            "bash",
            str(DEVCTL),
            "preflight",
            "--tls-mode",
            "external",
            "--public-origin",
            "https://pandary.example.test",
        ],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{shims}:{os.environ['PATH']}",
            "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
            "PANDARY_DATA_DIR": str(data_root),
            "PANDARY_BACKUP_ROOT": str(backup_root),
            "PANDARYCTL_LOCK_FILE": "/dev/null",
            "PANDARY_DEVELOPMENT_CONTROL_LINK": str(tmp_path / "pandary-devctl-link"),
        },
    )
    assert "preflight passed" in completed.stdout
    assert "active development bundle is unavailable" not in completed.stderr
    assert not install_root.exists()
    assert not config_root.exists()
    assert not data_root.exists()
    assert not backup_root.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_extracts_only_the_verified_private_artifact_snapshot(tmp_path: Path) -> None:
    commit = "f" * 40
    manifest, archive, public_key, manifest_digest = _write_verified_distribution(tmp_path, commit)
    shims = tmp_path / "bin"
    shims.mkdir()
    cosign_log = tmp_path / "cosign.log"
    _write_tool_shims(shims, cosign_log)
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    data_root = tmp_path / "data"
    backup_root = tmp_path / "backups"
    mutation_marker = tmp_path / "archive-mutated"
    completed = subprocess.run(
        [
            "bash",
            str(DEVCTL),
            "install",
            "--dry-run",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            manifest_digest,
            "--cosign-public-key",
            str(public_key),
            "--distribution-archive",
            str(archive),
        ],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{shims}:{os.environ['PATH']}",
            "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
            "PANDARY_DATA_DIR": str(data_root),
            "PANDARY_BACKUP_ROOT": str(backup_root),
            "PANDARYCTL_LOCK_FILE": "/dev/null",
            "PANDARY_DEVELOPMENT_CONTROL_LINK": str(tmp_path / "pandary-devctl-link"),
            "PANDARY_TEST_MUTATE_ARCHIVE": str(archive),
            "PANDARY_TEST_MUTATE_ARCHIVE_MARKER": str(mutation_marker),
        },
    )
    assert "stage root-owned development trust metadata" in completed.stdout
    assert mutation_marker.exists()
    assert archive.read_text(encoding="utf-8") == "caller archive replaced after verification\n"
    assert not install_root.exists()
    assert not config_root.exists()
    assert not data_root.exists()
    assert not backup_root.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_rejects_an_adjacent_lifecycle_core_that_differs_from_archive(
    tmp_path: Path,
) -> None:
    commit = "1" * 40
    manifest, archive, public_key, manifest_digest = _write_verified_distribution(tmp_path, commit)
    running_root = tmp_path / f"pandary-development-{commit}"
    running_core = running_root / "deploy" / "production" / "pandaryctl"
    running_core.write_text(
        running_core.read_text(encoding="utf-8") + "\n# local lifecycle mismatch\n",
        encoding="utf-8",
    )
    shims = tmp_path / "bin"
    shims.mkdir()
    _write_tool_shims(shims, tmp_path / "cosign.log")
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    data_root = tmp_path / "data"
    backup_root = tmp_path / "backups"
    completed = subprocess.run(
        [
            "bash",
            str(running_root / "deploy" / "development" / "pandary-devctl"),
            "install",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            manifest_digest,
            "--cosign-public-key",
            str(public_key),
            "--distribution-archive",
            str(archive),
        ],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{shims}:{os.environ['PATH']}",
            "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
            "PANDARY_DATA_DIR": str(data_root),
            "PANDARY_BACKUP_ROOT": str(backup_root),
            "PANDARYCTL_LOCK_FILE": "/dev/null",
            "PANDARY_DEVELOPMENT_CONTROL_LINK": str(tmp_path / "pandary-devctl-link"),
        },
    )
    assert completed.returncode != 0
    assert (
        "running development lifecycle core does not match the signed distribution"
        in completed.stderr
    )
    assert not install_root.exists()
    assert not config_root.exists()
    assert not data_root.exists()
    assert not backup_root.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_tamper_rejection_happens_before_persistent_state(tmp_path: Path) -> None:
    shims = tmp_path / "bin"
    shims.mkdir()
    _write_tool_shims(shims, tmp_path / "cosign.log")
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    data_root = tmp_path / "data"
    backup_root = tmp_path / "backups"
    environment = {
        **os.environ,
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(install_root),
        "PANDARY_CONFIG_DIR": str(config_root),
        "PANDARY_DATA_DIR": str(data_root),
        "PANDARY_BACKUP_ROOT": str(backup_root),
        "PANDARYCTL_LOCK_FILE": "/dev/null",
        "PANDARY_DEVELOPMENT_CONTROL_LINK": str(tmp_path / "pandary-devctl-link"),
    }
    completed = subprocess.run(
        [
            "bash",
            str(DEVCTL),
            "install",
            "--manifest",
            str(tmp_path / "missing.manifest.json"),
            "--manifest-sha256",
            "0" * 64,
            "--cosign-public-key",
            str(tmp_path / "missing.pub"),
            "--distribution-archive",
            str(tmp_path / "missing.tar.gz"),
        ],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode != 0
    assert "development manifest is missing or unsafe" in completed.stderr
    assert not install_root.exists()
    assert not config_root.exists()
    assert not data_root.exists()
    assert not backup_root.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("platforms", ["linux/arm64"]),
        ("provenance", {"repository": "attacker/pandary"}),
        ("source", {"commit": "d" * 40}),
        ("images.api", "registry.test/pandary-development-api:mutable"),
    ],
)
def test_development_binding_tampering_fails_before_state(
    tmp_path: Path,
    field: str,
    value: object,
) -> None:
    commit = "e" * 40
    manifest, archive, public_key, _ = _write_verified_distribution(tmp_path, commit)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    if field == "images.api":
        document["images"]["api"] = value
    else:
        document[field] = value
    manifest.write_text(json.dumps(document, sort_keys=True) + "\n", encoding="utf-8")
    manifest_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    checksums = manifest.with_name(f"pandary-development-{commit}.SHA256SUMS")
    checksums.write_text(
        f"{manifest_digest}  {manifest.name}\n"
        f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n",
        encoding="ascii",
    )
    shims = tmp_path / "bin"
    shims.mkdir()
    _write_tool_shims(shims, tmp_path / "cosign.log")
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    data_root = tmp_path / "data"
    backup_root = tmp_path / "backups"
    extracted_devctl = (
        tmp_path / f"pandary-development-{commit}" / "deploy" / "development" / "pandary-devctl"
    )
    completed = subprocess.run(
        [
            "bash",
            str(extracted_devctl),
            "install",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            manifest_digest,
            "--cosign-public-key",
            str(public_key),
            "--distribution-archive",
            str(archive),
        ],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{shims}:{os.environ['PATH']}",
            "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
            "PANDARY_DATA_DIR": str(data_root),
            "PANDARY_BACKUP_ROOT": str(backup_root),
            "PANDARYCTL_LOCK_FILE": "/dev/null",
            "PANDARY_DEVELOPMENT_CONTROL_LINK": str(tmp_path / "pandary-devctl-link"),
        },
    )
    assert completed.returncode != 0
    assert "development manifest is invalid" in completed.stderr
    assert not install_root.exists()
    assert not config_root.exists()
    assert not data_root.exists()
    assert not backup_root.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_install_stages_versioned_trust_before_runtime_selection(
    tmp_path: Path,
) -> None:
    commit = "c" * 40
    manifest, _, public_key, _ = _write_verified_distribution(tmp_path, commit)
    checksums = manifest.with_name(f"pandary-development-{commit}.SHA256SUMS")
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    version = f"v0.0.0-dev.{commit}"
    (install_root / "releases" / version).mkdir(parents=True)
    config_root.mkdir()
    completed = subprocess.run(
        [
            "bash",
            "-c",
            (
                'source "$1"; DEV_MANIFEST=$2; DEV_MANIFEST_BUNDLE=$3; DEV_CHECKSUMS=$4; '
                'DEV_CHECKSUMS_BUNDLE=$5; DEV_PUBLIC_KEY=$6; dev_stage_trust_state "$7"; '
                'dev_stage_trust_state "$7"'
            ),
            "bash",
            str(DEVCTL),
            str(manifest),
            str(manifest) + ".bundle",
            str(checksums),
            str(checksums) + ".bundle",
            str(public_key),
            version,
        ],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
        },
    )
    assert completed.returncode == 0, completed.stderr
    metadata = json.loads(
        (config_root / "development-trust" / f"{version}.json").read_text(encoding="utf-8")
    )
    assert metadata == {
        "distributionMode": "development",
        "manifestSha256": hashlib.sha256(manifest.read_bytes()).hexdigest(),
        "platform": "linux/amd64",
        "publicKeySha256": hashlib.sha256(public_key.read_bytes()).hexdigest(),
        "releaseVersion": version,
        "repository": "lukaszliniewicz/pandary",
        "schemaVersion": 1,
        "sourceCommit": commit,
    }
    assert not (config_root / "runtime.env").exists()
    trust_dir = install_root / "releases" / version / "development-trust"
    assert {path.name for path in trust_dir.iterdir()} == {
        "manifest.json",
        "manifest.json.bundle",
        "SHA256SUMS",
        "SHA256SUMS.bundle",
        "cosign.pub",
    }
    assert (trust_dir / "cosign.pub").read_bytes() == public_key.read_bytes()
    assert (config_root / "development-cosign.pub").read_bytes() == public_key.read_bytes()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_runtime_selects_only_fully_staged_versioned_trust(tmp_path: Path) -> None:
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    first_commit = "2" * 40
    second_commit = "3" * 40
    first_manifest, _, first_public_key, _ = _write_verified_distribution(first_root, first_commit)
    second_manifest, _, second_public_key, _ = _write_verified_distribution(
        second_root, second_commit
    )
    first_checksums = first_manifest.with_name(f"pandary-development-{first_commit}.SHA256SUMS")
    second_checksums = second_manifest.with_name(f"pandary-development-{second_commit}.SHA256SUMS")
    first_version = f"v0.0.0-dev.{first_commit}"
    second_version = f"v0.0.0-dev.{second_commit}"
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    config_root.mkdir()
    completed = subprocess.run(
        [
            "bash",
            "-c",
            (
                'source "$1"; COMPOSE_PROJECT=pandary; PUBLIC_ORIGIN=https://pandary.example.test; '
                "TLS_MODE=internal; HTTP_BIND=0.0.0.0:80; HTTPS_BIND=0.0.0.0:443; "
                "DEV_MANIFEST=$2; DEV_MANIFEST_BUNDLE=$3; DEV_CHECKSUMS=$4; "
                'DEV_CHECKSUMS_BUNDLE=$5; DEV_PUBLIC_KEY=$6; dev_stage_trust_state "$7"; '
                'test ! -e "$(runtime_file)"; test -f "$(dev_metadata_path "$7")"; '
                'runtime_env_from_manifest "$DEV_MANIFEST"; '
                'grep -qx "PANDARY_DISTRIBUTION_MODE=development" "$(runtime_file)"; '
                'grep -qx "PANDARY_DEVELOPMENT_TRUST_FILE=$(dev_metadata_path "$7")" '
                '"$(runtime_file)"; DEV_MANIFEST=$8; DEV_MANIFEST_BUNDLE=$9; '
                "DEV_CHECKSUMS=${10}; DEV_CHECKSUMS_BUNDLE=${11}; DEV_PUBLIC_KEY=${12}; "
                'dev_stage_trust_state "${13}"; '
                'grep -qx "PANDARY_RELEASE_VERSION=$7" "$(runtime_file)"; '
                'test -f "$(dev_metadata_path "${13}")"; '
                'runtime_env_from_manifest "$DEV_MANIFEST"; '
                'grep -qx "PANDARY_RELEASE_VERSION=${13}" "$(runtime_file)"; '
                'grep -qx "PANDARY_DISTRIBUTION_MODE=development" "$(runtime_file)"; '
                'grep -qx "PANDARY_DEVELOPMENT_TRUST_FILE=$(dev_metadata_path "${13}")" '
                '"$(runtime_file)"'
            ),
            "bash",
            str(DEVCTL),
            str(first_manifest),
            str(first_manifest) + ".bundle",
            str(first_checksums),
            str(first_checksums) + ".bundle",
            str(first_public_key),
            first_version,
            str(second_manifest),
            str(second_manifest) + ".bundle",
            str(second_checksums),
            str(second_checksums) + ".bundle",
            str(second_public_key),
            second_version,
        ],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
            "PANDARY_DATA_DIR": str(tmp_path / "data"),
        },
    )
    assert completed.stderr == ""
    runtime = (config_root / "runtime.env").read_text(encoding="utf-8")
    assert f"PANDARY_RELEASE_VERSION={second_version}" in runtime
    assert "PANDARY_DISTRIBUTION_MODE=development" in runtime
    assert (
        f"PANDARY_DEVELOPMENT_TRUST_FILE={config_root}/development-trust/{second_version}.json"
        in runtime
    )
    assert (config_root / "development-trust" / f"{first_version}.json").is_file()
    assert (config_root / "development-trust" / f"{second_version}.json").is_file()
    assert (install_root / "releases" / first_version / "development-trust").is_dir()
    assert (install_root / "releases" / second_version / "development-trust").is_dir()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_upgrade_refuses_an_unpersisted_public_key_rotation(tmp_path: Path) -> None:
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    first_commit = "4" * 40
    second_commit = "5" * 40
    first_manifest, _, first_public_key, _ = _write_verified_distribution(first_root, first_commit)
    second_manifest, _, second_public_key, _ = _write_verified_distribution(
        second_root, second_commit
    )
    second_public_key.write_text("different public test key\n", encoding="utf-8")
    first_checksums = first_manifest.with_name(f"pandary-development-{first_commit}.SHA256SUMS")
    second_checksums = second_manifest.with_name(f"pandary-development-{second_commit}.SHA256SUMS")
    first_version = f"v0.0.0-dev.{first_commit}"
    second_version = f"v0.0.0-dev.{second_commit}"
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    config_root.mkdir()
    completed = subprocess.run(
        [
            "bash",
            "-c",
            (
                'source "$1"; DEV_MANIFEST=$2; DEV_MANIFEST_BUNDLE=$3; DEV_CHECKSUMS=$4; '
                'DEV_CHECKSUMS_BUNDLE=$5; DEV_PUBLIC_KEY=$6; dev_stage_trust_state "$7"; '
                "DEV_MANIFEST=$8; DEV_MANIFEST_BUNDLE=$9; DEV_CHECKSUMS=${10}; "
                "DEV_CHECKSUMS_BUNDLE=${11}; DEV_PUBLIC_KEY=${12}; "
                'dev_stage_trust_state "${13}"'
            ),
            "bash",
            str(DEVCTL),
            str(first_manifest),
            str(first_manifest) + ".bundle",
            str(first_checksums),
            str(first_checksums) + ".bundle",
            str(first_public_key),
            first_version,
            str(second_manifest),
            str(second_manifest) + ".bundle",
            str(second_checksums),
            str(second_checksums) + ".bundle",
            str(second_public_key),
            second_version,
        ],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
        },
    )
    assert completed.returncode != 0
    assert "development key rotation is not supported" in completed.stderr
    assert (config_root / "development-trust" / f"{first_version}.json").is_file()
    assert not (config_root / "development-trust" / f"{second_version}.json").exists()
    assert not (install_root / "releases" / second_version / "development-trust").exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_legacy_development_trust_without_a_versioned_key_remains_stageable(tmp_path: Path) -> None:
    commit = "8" * 40
    manifest, _, public_key, _ = _write_verified_distribution(tmp_path, commit)
    checksums = manifest.with_name(f"pandary-development-{commit}.SHA256SUMS")
    version = f"v0.0.0-dev.{commit}"
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    trust_dir = install_root / "releases" / version / "development-trust"
    trust_dir.mkdir(parents=True)
    for source, destination in (
        (manifest, "manifest.json"),
        (Path(f"{manifest}.bundle"), "manifest.json.bundle"),
        (checksums, "SHA256SUMS"),
        (Path(f"{checksums}.bundle"), "SHA256SUMS.bundle"),
    ):
        shutil.copy2(source, trust_dir / destination)
    config_root.mkdir()
    completed = subprocess.run(
        [
            "bash",
            "-c",
            (
                'source "$1"; DEV_MANIFEST=$2; DEV_MANIFEST_BUNDLE=$3; DEV_CHECKSUMS=$4; '
                'DEV_CHECKSUMS_BUNDLE=$5; DEV_PUBLIC_KEY=$6; dev_stage_trust_state "$7"'
            ),
            "bash",
            str(DEVCTL),
            str(manifest),
            str(manifest) + ".bundle",
            str(checksums),
            str(checksums) + ".bundle",
            str(public_key),
            version,
        ],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
        },
    )
    assert completed.returncode == 0, completed.stderr
    assert not (trust_dir / "cosign.pub").exists()
    assert (config_root / "development-cosign.pub").read_bytes() == public_key.read_bytes()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_production_controller_rejects_markerless_canonical_development_runtime_before_compose(
    tmp_path: Path,
) -> None:
    version = f"v0.0.0-dev.{'6' * 40}"
    install_root = tmp_path / "opt"
    config_root = tmp_path / "etc"
    data_root = tmp_path / "data"
    secrets = config_root / "secrets"
    (install_root / "current").mkdir(parents=True)
    (install_root / "current" / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    secrets.mkdir(parents=True)
    for name in (
        "db_password",
        "legacy_secret",
        "vault_keyring.json",
        "auth_keyring.json",
        "bootstrap_token",
    ):
        path = secrets / name
        path.write_text("test\n", encoding="utf-8")
        path.chmod(0o600)
    digest = "a" * 64
    runtime = {
        "PANDARY_RELEASE_VERSION": version,
        "PANDARY_COMPOSE_PROJECT": "pandary",
        "PANDARY_API_IMAGE": f"registry.test/api@sha256:{digest}",
        "PANDARY_WEB_IMAGE": f"registry.test/web@sha256:{digest}",
        "PANDARY_POSTGRES_IMAGE": f"registry.test/postgres@sha256:{digest}",
        "PANDARY_CADDY_IMAGE": f"caddy@sha256:{digest}",
        "PANDARY_VALKEY_IMAGE": f"valkey@sha256:{digest}",
        "PANDARY_CONFIG_DIR": str(config_root),
        "PANDARY_SECRETS_DIR": str(secrets),
        "PANDARY_MEDIA_DATA_DIR": str(data_root / "media"),
        "PANDARY_POSTGRES_DATA_DIR": str(data_root / "postgres"),
        "PANDARY_VALKEY_DATA_DIR": str(data_root / "valkey"),
        "PANDARY_CADDY_DATA_DIR": str(data_root / "caddy-data"),
        "PANDARY_CADDY_CONFIG_DIR": str(data_root / "caddy-config"),
        "PANDARY_DB_NAME": "pandary",
        "PANDARY_DB_USER": "pandary",
        "PANDARY_VAULT_ACTIVE_KEY_ID": "vault-v1",
        "PANDARY_AUTH_ACTIVE_KEY_ID": "auth-v1",
        "PANDARY_PUBLIC_ORIGIN": "https://pandary.example.test",
        "PANDARY_TLS_MODE": "internal",
        "PANDARY_HTTP_BIND": "0.0.0.0:80",
        "PANDARY_HTTPS_BIND": "0.0.0.0:443",
        "PANDARY_ALLOW_INSECURE_LAN": "false",
        "PANDARY_DISCOVERY_ENABLED": "true",
        "PANDARY_DISCOVERY_SCHEME": "https",
        "PANDARY_DISCOVERY_PORT": "443",
        "PANDARY_DISCOVERY_ORIGIN": "https://pandary.example.test",
    }
    config_root.mkdir(exist_ok=True)
    runtime_path = config_root / "runtime.env"
    runtime_path.write_text(
        "\n".join(f"{key}={value}" for key, value in runtime.items()) + "\n",
        encoding="utf-8",
    )
    runtime_path.chmod(0o600)
    shims = tmp_path / "bin"
    shims.mkdir()
    docker_log = tmp_path / "docker.log"
    (shims / "docker").write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {docker_log}\n",
        encoding="utf-8",
    )
    (shims / "stat").write_text(
        """#!/bin/sh
if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then
  printf '0:600\\n'
else
  exec /usr/bin/stat "$@"
fi
""",
        encoding="utf-8",
    )
    for shim in shims.iterdir():
        shim.chmod(0o755)
    completed = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "status"],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{shims}:{os.environ['PATH']}",
            "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_CONFIG_DIR": str(config_root),
            "PANDARY_DATA_DIR": str(data_root),
            "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        },
    )
    assert completed.returncode != 0
    assert "production controller rejects development release versions" in completed.stderr
    assert not docker_log.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_restore_rebases_the_selected_versioned_trust_path(tmp_path: Path) -> None:
    version = f"v0.0.0-dev.{'7' * 40}"
    source_config = "/source/etc/pandary"
    source_data = "/source/var/lib/pandary"
    live_config = "/target/etc/pandary"
    live_data = "/target/var/lib/pandary"
    runtime = tmp_path / "runtime.env"
    runtime.write_text(
        "\n".join(
            [
                f"PANDARY_RELEASE_VERSION={version}",
                f"PANDARY_CONFIG_DIR={source_config}",
                f"PANDARY_SECRETS_DIR={source_config}/secrets",
                f"PANDARY_MEDIA_DATA_DIR={source_data}/media",
                f"PANDARY_POSTGRES_DATA_DIR={source_data}/postgres",
                f"PANDARY_VALKEY_DATA_DIR={source_data}/valkey",
                f"PANDARY_CADDY_DATA_DIR={source_data}/caddy-data",
                f"PANDARY_CADDY_CONFIG_DIR={source_data}/caddy-config",
                "PANDARY_DISTRIBUTION_MODE=development",
                f"PANDARY_DEVELOPMENT_TRUST_FILE={source_config}/development-trust/{version}.json",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; rebase_staged_runtime_paths "$2" "$3" "$4"',
            "bash",
            str(PRODUCTION / "pandaryctl"),
            str(runtime),
            live_config,
            live_data,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    rebased = runtime.read_text(encoding="utf-8")
    assert f"PANDARY_CONFIG_DIR={live_config}" in rebased
    assert f"PANDARY_MEDIA_DATA_DIR={live_data}/media" in rebased
    assert (
        f"PANDARY_DEVELOPMENT_TRUST_FILE={live_config}/development-trust/{version}.json" in rebased
    )


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_installed_development_entrypoint_sources_active_core_not_a_production_cli(
    tmp_path: Path,
) -> None:
    install_root = tmp_path / "opt"
    current = install_root / "current"
    development = install_root / "development"
    current.mkdir(parents=True)
    development.mkdir()
    shutil.copy2(PRODUCTION / "pandaryctl", current / "pandaryctl")
    shutil.copy2(DEVCTL, development / "pandary-devctl")
    completed = subprocess.run(
        ["bash", str(development / "pandary-devctl"), "--help"],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, "PANDARY_INSTALL_ROOT": str(install_root)},
    )
    assert "private development infrastructure" in completed.stdout
    assert "pandaryctl preflight" not in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_lifecycle_resolves_the_active_bundle_symlink(tmp_path: Path) -> None:
    install_root = tmp_path / "opt"
    version = f"v0.0.0-dev.{'a' * 40}"
    bundle = install_root / "releases" / version / "bundle"
    bundle.mkdir(parents=True)
    (install_root / "current").symlink_to(f"releases/{version}/bundle")
    completed = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; dev_set_installed_bundle; printf "%s\\n" "$PANDARYCTL_BUNDLE_DIR"',
            "bash",
            str(DEVCTL),
        ],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
        },
    )
    assert completed.stdout.strip() == str(bundle)


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_purge_dry_run_preserves_the_control_link(tmp_path: Path) -> None:
    install_root = tmp_path / "opt"
    destination = install_root / "development" / "pandary-devctl"
    destination.parent.mkdir(parents=True)
    destination.write_text("test controller\n", encoding="utf-8")
    control_link = tmp_path / "pandary-devctl-link"
    control_link.symlink_to(destination)

    completed = subprocess.run(
        [
            "bash",
            "-c",
            """
source "$1"
dev_assert_no_unresolved_recovery_journal() { :; }
dev_set_installed_bundle() { :; }
require_tools() { :; }
cmd_uninstall() { :; }
DEV_ACTION=uninstall
DRY_RUN=1
PURGE=1
dev_delegate_lifecycle
test -L "$PANDARY_DEVELOPMENT_CONTROL_LINK"
""",
            "bash",
            str(DEVCTL),
        ],
        check=True,
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
            "PANDARY_INSTALL_ROOT": str(install_root),
            "PANDARY_DEVELOPMENT_CONTROL_LINK": str(control_link),
        },
    )
    assert completed.returncode == 0
    assert control_link.is_symlink()


def test_production_and_development_distribution_surfaces_stay_isolated() -> None:
    production = (PRODUCTION / "pandaryctl").read_text(encoding="utf-8")
    development = DEVCTL.read_text(encoding="utf-8")
    workflow = RELEASE_WORKFLOW.read_text(encoding="utf-8")

    assert "pandaryctl_enable_development_mode" in production
    assert 'if [[ "${BASH_SOURCE[0]}" == "$0" ]]' in production
    assert "--cosign-public-key" not in production
    assert "--distribution-archive" not in production
    assert "certificate-identity" in production
    assert "certificate-oidc-issuer https://token.actions.githubusercontent.com" in production
    assert "pandary-devctl" in development
    assert "pandaryctl_validate_development_trust" in development
    assert "cosign verify-blob --key" in development
    assert "cosign verify --key" in development
    assert "PANDARY_DISTRIBUTION_MODE=development" in development
    assert "PANDARY_DEVELOPMENT_TRUST_FILE" in development
    assert 'cp -a deploy/production "pandary-server-v$VERSION/deploy/production"' in workflow
    assert "deploy/development" not in workflow
    assert "build-development-distribution.sh" not in workflow
    assert "development-distribution.md" not in workflow
    assert "PANDARY_DISTRIBUTION_MODE" not in (PRODUCTION / "compose.yaml").read_text(
        encoding="utf-8"
    )


def test_development_builder_never_packages_a_private_key_or_mutable_install_reference() -> None:
    builder = BUILD.read_text(encoding="utf-8")
    development = DEVCTL.read_text(encoding="utf-8")

    assert "git diff --quiet" in builder
    assert "git diff --cached --quiet" in builder
    assert "git tag --points-at" in builder
    assert "--platform linux/amd64" in builder
    assert 'cosign sign --yes --key "$COSIGN_KEY"' in builder
    assert 'cosign sign-blob --yes --key "$COSIGN_KEY"' in builder
    assert "Cosign 3.1.3 or newer is required" in builder
    assert "@sha256:" in development
    assert "latest" not in builder
    assert 'install -m 0644 "$DEV_PUBLIC_KEY" "$CONFIG_DIR/development-cosign.pub"' in development
    assert "COSIGN_KEY" not in development


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux builder path")
def test_development_builder_stops_after_the_first_failed_image_build(tmp_path: Path) -> None:
    shims = tmp_path / "bin"
    shims.mkdir()
    root = tmp_path / "repo"
    root.mkdir()
    docker_log = tmp_path / "docker.log"
    (shims / "docker").write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {docker_log}\n"
        'if [ "$1" = buildx ] && [ "$2" = version ]; then exit 0; fi\n'
        'if [ "$1" = buildx ] && [ "$2" = build ]; then exit 73; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (shims / "cosign").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = version ]; then printf \'%s\\n\' \'{"gitVersion":"v3.1.3"}\'; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    (shims / "git").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = rev-parse ] && [ "$2" = --show-toplevel ]; then\n'
        f'  printf "%s\\n" "{root}"\n'
        "  exit 0\n"
        "fi\n"
        'if [ "$1" = symbolic-ref ]; then printf "codex/test\\n"; exit 0; fi\n'
        'if [ "$1" = rev-parse ] && [ "$2" = HEAD ]; then printf "%040d\\n" 0; exit 0; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    for shim in shims.iterdir():
        shim.chmod(0o755)
    key = tmp_path / "cosign.key"
    key.write_text("encrypted test key\n", encoding="utf-8")
    key.chmod(0o600)

    completed = subprocess.run(
        [
            "bash",
            str(BUILD),
            "--registry",
            "registry.test/pandary",
            "--cosign-key",
            str(key),
            "--output",
            str(tmp_path / "output"),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"},
    )

    assert completed.returncode == 1
    assert "api image build failed" in completed.stderr
    assert docker_log.read_text(encoding="utf-8").count("buildx build") == 1


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_development_signing_key_recovery_parser_requires_precise_upgrade_confirmations(
    tmp_path: Path,
) -> None:
    key = tmp_path / "candidate.pub"
    key.write_text("public candidate key\n", encoding="utf-8")
    digest = hashlib.sha256(key.read_bytes()).hexdigest()
    common = [
        "bash",
        "-c",
        'source "$1"; shift; dev_parse_args "$@"; printf ok',
        "bash",
        str(DEVCTL),
    ]
    incomplete = subprocess.run(
        [
            *common,
            "upgrade",
            "--recover-development-signing-key",
            "--manifest",
            "manifest",
            "--manifest-sha256",
            "a" * 64,
            "--cosign-public-key",
            str(key),
            "--distribution-archive",
            "archive",
        ],
        capture_output=True,
        text=True,
    )
    assert incomplete.returncode != 0
    assert "signing-key recovery requires" in incomplete.stderr

    misuse = subprocess.run(
        [
            *common,
            "status",
            "--recover-development-signing-key",
            "--confirm-instance-id",
            "123e4567-e89b-12d3-a456-426614174000",
            "--confirm-old-public-key-sha256",
            digest,
            "--confirm-new-public-key-sha256",
            "b" * 64,
        ],
        capture_output=True,
        text=True,
    )
    assert misuse.returncode != 0
    assert "valid only for upgrade" in misuse.stderr

    same_hashes = subprocess.run(
        [
            *common,
            "upgrade",
            "--recover-development-signing-key",
            "--confirm-instance-id",
            "123e4567-e89b-12d3-a456-426614174000",
            "--confirm-old-public-key-sha256",
            digest,
            "--confirm-new-public-key-sha256",
            digest,
            "--manifest",
            "manifest",
            "--manifest-sha256",
            "a" * 64,
            "--cosign-public-key",
            str(key),
            "--distribution-archive",
            "archive",
        ],
        capture_output=True,
        text=True,
    )
    assert same_hashes.returncode != 0
    assert "different old and new" in same_hashes.stderr

    restore_only = subprocess.run(
        [
            *common,
            "upgrade",
            "--recover-development-signing-key",
            "--confirm-instance-id",
            "123e4567-e89b-12d3-a456-426614174000",
            "--confirm-old-public-key-sha256",
            "a" * 64,
            "--confirm-new-public-key-sha256",
            "b" * 64,
        ],
        capture_output=True,
        text=True,
    )
    assert restore_only.returncode == 0, restore_only.stderr
    assert restore_only.stdout == "ok"


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_unresolved_signing_key_recovery_journal_blocks_lifecycle_and_confirmed_reentry_restores(
    tmp_path: Path,
) -> None:
    config_root = tmp_path / "etc"
    backup_root = tmp_path / "backups"
    config_root.mkdir()
    backup_root.mkdir()
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "stat").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then\n'
        '  printf "0:600\\n"\n'
        "else\n"
        '  exec /usr/bin/stat "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    (shims / "stat").chmod(0o755)
    backup_name = "20260821T045959-123456789Z"
    (backup_root / backup_name).mkdir()
    instance = "123e4567-e89b-12d3-a456-426614174000"
    old_hash = "a" * 64
    new_hash = "b" * 64
    old_release = f"v0.0.0-dev.{'1' * 40}"
    new_release = f"v0.0.0-dev.{'2' * 40}"
    script = r"""
source "$1"
CONFIG_DIR="$2"
BACKUP_ROOT="$3"
CONFIRM_INSTANCE_ID="$4"
DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256="$5"
DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256="$6"
dev_write_recovery_journal "$BACKUP_ROOT/$7" "$8" "$9"
dev_delegate_lifecycle
"""
    blocked = subprocess.run(
        [
            "bash",
            "-c",
            script,
            "bash",
            str(DEVCTL),
            str(config_root),
            str(backup_root),
            instance,
            old_hash,
            new_hash,
            backup_name,
            old_release,
            new_release,
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "DEV_ACTION": "status", "PATH": f"{shims}:{os.environ['PATH']}"},
    )
    assert blocked.returncode != 0
    assert "unresolved development signing-key recovery journal" in blocked.stderr
    journal = config_root / "development-signing-key-recovery.json"
    assert journal.is_file()
    assert oct(journal.stat().st_mode & 0o777) == "0o600"
    assert json.loads(journal.read_text(encoding="ascii")) == {
        "backupBasename": backup_name,
        "instanceId": instance,
        "newPublicKeySha256": new_hash,
        "newReleaseVersion": new_release,
        "oldPublicKeySha256": old_hash,
        "oldReleaseVersion": old_release,
        "phase": "rollback",
        "schemaVersion": 1,
    }

    restore_script = r"""
source "$1"
CONFIG_DIR="$2"
BACKUP_ROOT="$3"
CONFIRM_INSTANCE_ID="$4"
DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256="$5"
DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256="$6"
EXPECTED_OLD_RELEASE="$8"
ORDER_LOG="${10}"
dev_restore_with_verified_context() {
  printf restore >"$ORDER_LOG"
  printf 'PANDARY_RELEASE_VERSION=%s\n' "$EXPECTED_OLD_RELEASE" >"$CONFIG_DIR/runtime.env"
}
dev_set_installed_bundle() { :; }
validate_runtime_files() { :; }
load_runtime_context() { INSTALLATION_ID="$CONFIRM_INSTANCE_ID"; }
dev_public_key_sha256() { printf '%s\n' "$DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256"; }
remove_failed_release() { printf '\nremove:%s' "$1" >>"$ORDER_LOG"; }
require_root() { :; }
ensure_conventional_paths() { :; }
take_lock() { :; }
require_tools() { :; }
dev_recover_development_signing_key
test ! -e "$(dev_recovery_journal_path)"
"""
    recovered = subprocess.run(
        [
            "bash",
            "-c",
            restore_script,
            "bash",
            str(DEVCTL),
            str(config_root),
            str(backup_root),
            instance,
            old_hash,
            new_hash,
            backup_name,
            old_release,
            new_release,
            str(tmp_path / "recovery-order.log"),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"},
    )
    assert recovered.returncode == 0, recovered.stderr
    assert (tmp_path / "recovery-order.log").read_text(encoding="utf-8") == (
        f"restore\nremove:{new_release}"
    )
    assert not journal.exists()


def test_development_signing_key_recovery_orders_backup_journal_then_trust_mutation() -> None:
    development = DEVCTL.read_text(encoding="utf-8")
    recovery = development[
        development.index("dev_recover_development_signing_key() {") : development.index(
            "dev_upgrade() {", development.index("dev_recover_development_signing_key() {")
        )
    ]
    assert recovery.index("dev_validate_candidate_recovery_key") < recovery.index(
        "dev_validate_installed_recovery_state"
    )
    assert recovery.index("take_lock") < recovery.index("dev_validate_installed_recovery_state")
    assert recovery.index("dev_prepare_candidate") < recovery.index("prepull_manifest_images")
    assert recovery.index("prepull_manifest_images") < recovery.index("backup_impl false")
    assert recovery.index("backup_impl false") < recovery.index("dev_write_recovery_journal")
    assert recovery.index("dev_write_recovery_journal") < recovery.index("stage_bundle")
    assert recovery.index("stage_bundle") < recovery.index("dev_install_candidate_public_key")
    assert recovery.index("dev_install_candidate_public_key") < recovery.index(
        "dev_stage_trust_state"
    )
    assert recovery.index("dev_stage_trust_state") < recovery.index(
        "dev_recovery_upgrade_after_backup"
    )
    assert 'dev_restore_with_verified_context "$backup_dir"' in development
    unresolved = development[
        development.index("dev_restore_unresolved_signing_key_recovery() {") : development.index(
            "dev_recovery_exit_guard() {",
            development.index("dev_restore_unresolved_signing_key_recovery() {"),
        )
    ]
    assert unresolved.index("dev_clear_recovery_journal") < unresolved.index(
        "remove_failed_release"
    )
    assert "dev_install_recovery_capable_controller" in recovery
    assert recovery.index("dev_install_recovery_capable_controller") < recovery.index(
        "backup_impl false"
    )
    assert "dev_arm_recovery_exit_guard" in recovery
    assert "dev_mark_recovery_committed" in development
    assert development.index("dev_mark_recovery_committed") < development.index(
        "start_application_services", development.index("dev_recovery_upgrade_after_backup")
    )
    assert 'dev_prepare_verified_restore_context "$source"' in development
    assert "DEV_RESTORE_SAFE_COMPOSE=1" in development
    assert 'dev_fsync_directory "$(dirname "$journal")"' in development


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux recovery EXIT guard")
@pytest.mark.parametrize(
    "failure_point",
    (
        "stage_bundle",
        "dev_install_candidate_public_key",
        "dev_stage_trust_state",
        "dev_recovery_upgrade_after_backup",
        "post_validation",
    ),
)
def test_rollback_phase_recovery_guard_restores_for_every_post_journal_failure(
    tmp_path: Path, failure_point: str
) -> None:
    config_root = tmp_path / "etc"
    backup_root = tmp_path / "backups"
    config_root.mkdir()
    backup_root.mkdir()
    backup_name = "20260821T050000-123456789Z"
    (backup_root / backup_name).mkdir()
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "stat").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then\n'
        '  printf "0:600\\n"\n'
        "else\n"
        '  exec /usr/bin/stat "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    (shims / "stat").chmod(0o755)
    instance = "123e4567-e89b-12d3-a456-426614174000"
    old_hash = "a" * 64
    new_hash = "b" * 64
    old_release = f"v0.0.0-dev.{'1' * 40}"
    new_release = f"v0.0.0-dev.{'2' * 40}"
    script = r"""
source "$1"
CONFIG_DIR="$2"
BACKUP_ROOT="$3"
CONFIRM_INSTANCE_ID="$4"
DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256="$5"
DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256="$6"
OLD_RELEASE="$8"
ORDER_LOG="${11}"
dev_write_recovery_journal "$BACKUP_ROOT/$7" "$8" "$9"
dev_restore_with_verified_context() {
  printf restore >"$ORDER_LOG"
  printf 'PANDARY_RELEASE_VERSION=%s\n' "$OLD_RELEASE" >"$CONFIG_DIR/runtime.env"
}
dev_set_installed_bundle() { :; }
validate_runtime_files() { :; }
load_runtime_context() { INSTALLATION_ID="$CONFIRM_INSTANCE_ID"; }
dev_public_key_sha256() { printf '%s\n' "$DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256"; }
remove_failed_release() { printf '\nremove:%s' "$1" >>"$ORDER_LOG"; }
stage_bundle() { false; }
dev_install_candidate_public_key() { false; }
dev_stage_trust_state() { false; }
dev_recovery_upgrade_after_backup() { false; }
post_validation() { false; }
dev_arm_recovery_exit_guard
"${10}"
"""
    completed = subprocess.run(
        [
            "bash",
            "-c",
            script,
            "bash",
            str(DEVCTL),
            str(config_root),
            str(backup_root),
            instance,
            old_hash,
            new_hash,
            backup_name,
            old_release,
            new_release,
            failure_point,
            str(tmp_path / "order.log"),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"},
    )
    assert completed.returncode != 0
    assert (tmp_path / "order.log").read_text(encoding="utf-8") == (
        f"restore\nremove:{new_release}"
    )
    assert not (config_root / "development-signing-key-recovery.json").exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise committed recovery resume")
def test_committed_recovery_guard_resumes_new_state_without_restoring_old_backup(
    tmp_path: Path,
) -> None:
    config_root = tmp_path / "etc"
    backup_root = tmp_path / "backups"
    config_root.mkdir()
    backup_root.mkdir()
    backup_name = "20260821T050001-123456789Z"
    (backup_root / backup_name).mkdir()
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "stat").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then\n'
        '  printf "0:600\\n"\n'
        "else\n"
        '  exec /usr/bin/stat "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    (shims / "stat").chmod(0o755)
    instance = "123e4567-e89b-12d3-a456-426614174000"
    old_hash = "a" * 64
    new_hash = "b" * 64
    old_release = f"v0.0.0-dev.{'1' * 40}"
    new_release = f"v0.0.0-dev.{'2' * 40}"
    script = r"""
source "$1"
CONFIG_DIR="$2"
BACKUP_ROOT="$3"
CONFIRM_INSTANCE_ID="$4"
DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256="$5"
DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256="$6"
NEW_RELEASE="$9"
ORDER_LOG="${10}"
dev_write_recovery_journal "$BACKUP_ROOT/$7" "$8" "$9"
dev_mark_recovery_committed
printf 'PANDARY_RELEASE_VERSION=%s\n' "$NEW_RELEASE" >"$CONFIG_DIR/runtime.env"
dev_set_installed_bundle() { :; }
validate_runtime_files() { :; }
load_runtime_context() { INSTALLATION_ID="$CONFIRM_INSTANCE_ID"; }
dev_public_key_sha256() { printf '%s\n' "$DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256"; }
dev_resume_committed_recovery_tail() { printf resume >"$ORDER_LOG"; }
dev_arm_recovery_exit_guard
false
"""
    completed = subprocess.run(
        [
            "bash",
            "-c",
            script,
            "bash",
            str(DEVCTL),
            str(config_root),
            str(backup_root),
            instance,
            old_hash,
            new_hash,
            backup_name,
            old_release,
            new_release,
            str(tmp_path / "order.log"),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"},
    )
    assert completed.returncode != 0
    assert (tmp_path / "order.log").read_text(encoding="utf-8") == "resume"
    assert not (config_root / "development-signing-key-recovery.json").exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise committed onboarding reconciliation retry")
@pytest.mark.parametrize(
    "persistent_failure",
    (False, True),
    ids=("succeeds-on-guard-retry", "remains-journaled-on-persistent-failure"),
)
def test_committed_recovery_guard_retries_onboarding_reconciliation_before_journal_clear(
    tmp_path: Path,
    persistent_failure: bool,
) -> None:
    config_root = tmp_path / "etc"
    backup_root = tmp_path / "backups"
    config_root.mkdir()
    backup_root.mkdir()
    backup_name = "20260821T050002-123456789Z"
    (backup_root / backup_name).mkdir()
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "stat").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then\n'
        '  printf "0:600\\n"\n'
        "else\n"
        '  exec /usr/bin/stat "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    (shims / "stat").chmod(0o755)
    instance = "123e4567-e89b-12d3-a456-426614174000"
    old_hash = "a" * 64
    new_hash = "b" * 64
    old_release = f"v0.0.0-dev.{'1' * 40}"
    new_release = f"v0.0.0-dev.{'2' * 40}"
    script = r"""
source "$1"
CONFIG_DIR="$2"
BACKUP_ROOT="$3"
CONFIRM_INSTANCE_ID="$4"
DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256="$5"
DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256="$6"
NEW_RELEASE="$9"
ORDER_LOG="${10}"
ATTEMPT_FILE="$CONFIG_DIR/onboarding-attempt"
dev_write_recovery_journal "$BACKUP_ROOT/$7" "$8" "$9"
dev_mark_recovery_committed
printf 'PANDARY_RELEASE_VERSION=%s\n' "$NEW_RELEASE" >"$CONFIG_DIR/runtime.env"
dev_set_installed_bundle() { :; }
validate_runtime_files() { :; }
load_runtime_context() { INSTALLATION_ID="$CONFIRM_INSTANCE_ID"; }
dev_public_key_sha256() { printf '%s\n' "$DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256"; }
start_application_services() { printf start >>"$ORDER_LOG"; }
bootstrap_material_is_legacy() { return 1; }
recreate_api_and_reconcile_onboarding_receipt() {
  if [ "${PANDARY_TEST_PERSISTENT_FAILURE:-}" = 1 ] || [ ! -e "$ATTEMPT_FILE" ]; then
    : >"$ATTEMPT_FILE"
    printf ':fail' >>"$ORDER_LOG"
    return 1
  fi
  printf ':reconciled' >>"$ORDER_LOG"
}
verify_external_edge() { printf ':verified' >>"$ORDER_LOG"; }
dev_arm_recovery_exit_guard
dev_resume_committed_recovery_tail
"""
    completed = subprocess.run(
        [
            "bash",
            "-c",
            script,
            "bash",
            str(DEVCTL),
            str(config_root),
            str(backup_root),
            instance,
            old_hash,
            new_hash,
            backup_name,
            old_release,
            new_release,
            str(tmp_path / "order.log"),
        ],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{shims}:{os.environ['PATH']}",
            "PANDARY_TEST_PERSISTENT_FAILURE": "1" if persistent_failure else "0",
        },
    )
    assert completed.returncode != 0
    journal = config_root / "development-signing-key-recovery.json"
    if persistent_failure:
        assert (tmp_path / "order.log").read_text(encoding="utf-8") == "start:failstart:fail"
        assert json.loads(journal.read_text(encoding="ascii"))["phase"] == "committed"
    else:
        assert (tmp_path / "order.log").read_text(encoding="utf-8") == (
            "start:failstart:reconciled:verified"
        )
        assert not journal.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise journal fsync failure handling")
@pytest.mark.parametrize("restore_succeeds", (True, False))
def test_post_rename_journal_fsync_failure_never_resumes_writable_old_services(
    tmp_path: Path, restore_succeeds: bool
) -> None:
    config_root = tmp_path / "etc"
    backup_root = tmp_path / "backups"
    config_root.mkdir()
    backup_root.mkdir()
    backup_name = "20260821T050003-123456789Z"
    (backup_root / backup_name).mkdir()
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "stat").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then\n'
        '  printf "0:600\\n"\n'
        "else\n"
        '  exec /usr/bin/stat "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    (shims / "stat").chmod(0o755)
    instance = "123e4567-e89b-12d3-a456-426614174000"
    old_hash = "a" * 64
    new_hash = "b" * 64
    old_release = f"v0.0.0-dev.{'1' * 40}"
    new_release = f"v0.0.0-dev.{'2' * 40}"
    script = r"""
source "$1"
CONFIG_DIR="$2"
BACKUP_ROOT="$3"
CONFIRM_INSTANCE_ID="$4"
DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256="$5"
DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256="$6"
ORDER_LOG="${10}"
dev_fsync_directory() { return 1; }
if dev_write_recovery_journal "$BACKUP_ROOT/$7" "$8" "$9"; then
  exit 99
fi
test -f "$(dev_recovery_journal_path)"
dev_fsync_directory() { :; }
dev_arm_recovery_exit_guard() { :; }
dev_restore_unresolved_signing_key_recovery() {
  printf restore >>"$ORDER_LOG"
  [ "${PANDARY_TEST_RESTORE_SUCCEEDS}" = 1 ]
}
start_restored_release() { printf start >>"$ORDER_LOG"; }
if dev_handle_recovery_journal_write_failure; then
  exit 98
fi
test "$(cat "$ORDER_LOG")" = restore
"""
    completed = subprocess.run(
        [
            "bash",
            "-c",
            script,
            "bash",
            str(DEVCTL),
            str(config_root),
            str(backup_root),
            instance,
            old_hash,
            new_hash,
            backup_name,
            old_release,
            new_release,
            str(tmp_path / "order.log"),
        ],
        capture_output=True,
        text=True,
        env={
            **os.environ,
            "PATH": f"{shims}:{os.environ['PATH']}",
            "PANDARY_TEST_RESTORE_SUCCEEDS": "1" if restore_succeeds else "0",
        },
    )
    assert completed.returncode == 0, completed.stderr
    assert (tmp_path / "order.log").read_text(encoding="utf-8") == "restore"
    journal = config_root / "development-signing-key-recovery.json"
    assert journal.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise restored-phase re-entry")
def test_restored_phase_clear_failure_reentry_never_replays_the_old_data_restore(
    tmp_path: Path,
) -> None:
    config_root = tmp_path / "etc"
    backup_root = tmp_path / "backups"
    config_root.mkdir()
    backup_root.mkdir()
    backup_name = "20260821T050004-123456789Z"
    (backup_root / backup_name).mkdir()
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "stat").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then\n'
        '  printf "0:600\\n"\n'
        "else\n"
        '  exec /usr/bin/stat "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    (shims / "stat").chmod(0o755)
    instance = "123e4567-e89b-12d3-a456-426614174000"
    old_hash = "a" * 64
    new_hash = "b" * 64
    old_release = f"v0.0.0-dev.{'1' * 40}"
    new_release = f"v0.0.0-dev.{'2' * 40}"
    script = r"""
source "$1"
CONFIG_DIR="$2"
BACKUP_ROOT="$3"
CONFIRM_INSTANCE_ID="$4"
DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256="$5"
DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256="$6"
OLD_RELEASE="$8"
ORDER_LOG="${10}"
dev_write_recovery_journal "$BACKUP_ROOT/$7" "$8" "$9"
dev_mark_recovery_restored
printf 'PANDARY_RELEASE_VERSION=%s\n' "$OLD_RELEASE" >"$CONFIG_DIR/runtime.env"
dev_set_installed_bundle() { :; }
validate_runtime_files() { :; }
load_runtime_context() { INSTALLATION_ID="$CONFIRM_INSTANCE_ID"; }
dev_public_key_sha256() { printf '%s\n' "$DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256"; }
dev_restore_with_verified_context() { printf restore >>"$ORDER_LOG"; }
start_restored_release() { printf resume >>"$ORDER_LOG"; }
verify_external_edge() { :; }
clear_definition="$(declare -f dev_clear_recovery_journal)"
clear_definition="${clear_definition/dev_clear_recovery_journal/original_clear}"
eval "$clear_definition"
dev_clear_recovery_journal() { return 1; }
if dev_restore_unresolved_signing_key_recovery; then
  exit 99
fi
test -f "$(dev_recovery_journal_path)"
dev_clear_recovery_journal() { original_clear "$@"; }
dev_restore_unresolved_signing_key_recovery
test ! -e "$(dev_recovery_journal_path)"
"""
    completed = subprocess.run(
        [
            "bash",
            "-c",
            script,
            "bash",
            str(DEVCTL),
            str(config_root),
            str(backup_root),
            instance,
            old_hash,
            new_hash,
            backup_name,
            old_release,
            new_release,
            str(tmp_path / "order.log"),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"},
    )
    assert completed.returncode == 0, completed.stderr
    assert (tmp_path / "order.log").read_text(encoding="utf-8") == "resumeresume"


@pytest.mark.skipif(os.name == "nt", reason="exercise committed clear failure re-entry")
def test_committed_phase_clear_failure_remains_committed_and_resumable(tmp_path: Path) -> None:
    config_root = tmp_path / "etc"
    backup_root = tmp_path / "backups"
    config_root.mkdir()
    backup_root.mkdir()
    backup_name = "20260821T050005-123456789Z"
    (backup_root / backup_name).mkdir()
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "stat").write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then\n'
        '  printf "0:600\\n"\n'
        "else\n"
        '  exec /usr/bin/stat "$@"\n'
        "fi\n",
        encoding="utf-8",
    )
    (shims / "stat").chmod(0o755)
    instance = "123e4567-e89b-12d3-a456-426614174000"
    old_hash = "a" * 64
    new_hash = "b" * 64
    old_release = f"v0.0.0-dev.{'1' * 40}"
    new_release = f"v0.0.0-dev.{'2' * 40}"
    script = r"""
source "$1"
CONFIG_DIR="$2"
BACKUP_ROOT="$3"
CONFIRM_INSTANCE_ID="$4"
DEV_CONFIRM_OLD_PUBLIC_KEY_SHA256="$5"
DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256="$6"
NEW_RELEASE="$9"
ORDER_LOG="${10}"
dev_write_recovery_journal "$BACKUP_ROOT/$7" "$8" "$9"
dev_mark_recovery_committed
printf 'PANDARY_RELEASE_VERSION=%s\n' "$NEW_RELEASE" >"$CONFIG_DIR/runtime.env"
dev_set_installed_bundle() { :; }
validate_runtime_files() { :; }
load_runtime_context() { INSTALLATION_ID="$CONFIRM_INSTANCE_ID"; }
dev_public_key_sha256() { printf '%s\n' "$DEV_CONFIRM_NEW_PUBLIC_KEY_SHA256"; }
dev_resume_committed_recovery_tail() { printf resume >>"$ORDER_LOG"; }
clear_definition="$(declare -f dev_clear_recovery_journal)"
clear_definition="${clear_definition/dev_clear_recovery_journal/original_clear}"
eval "$clear_definition"
dev_clear_recovery_journal() { return 1; }
if dev_restore_unresolved_signing_key_recovery; then
  exit 99
fi
grep -q '"phase":"committed"' "$(dev_recovery_journal_path)"
dev_clear_recovery_journal() { original_clear "$@"; }
dev_restore_unresolved_signing_key_recovery
test ! -e "$(dev_recovery_journal_path)"
"""
    completed = subprocess.run(
        [
            "bash",
            "-c",
            script,
            "bash",
            str(DEVCTL),
            str(config_root),
            str(backup_root),
            instance,
            old_hash,
            new_hash,
            backup_name,
            old_release,
            new_release,
            str(tmp_path / "order.log"),
        ],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"},
    )
    assert completed.returncode == 0, completed.stderr
    assert (tmp_path / "order.log").read_text(encoding="utf-8") == "resumeresume"


# --- Backup retention -------------------------------------------------------

_BACKUP_NAMES = [
    "20261130T010000-100000000Z",
    "20261201T010000-100000000Z",
    "20261202T010000-100000000Z",
    "20261203T024758-903584490Z",
]


def _make_backup_root(tmp_path: Path, names: list[str]) -> Path:
    root = tmp_path / "backups"
    root.mkdir()
    for name in names:
        (root / name).mkdir()
        (root / name / "pandary.dump").write_bytes(b"x" * 2048)
    return root


def _run_prune(
    root: Path, *, retention: str, current: str = "", dry_run: bool = False
) -> subprocess.CompletedProcess[str]:
    script = r"""
source "$1"
BACKUP_ROOT="$2"
DEV_BACKUP_RETENTION="$3"
DRY_RUN="$4"
dev_prune_backups "$5"
"""
    return subprocess.run(
        [
            "bash",
            "-c",
            script,
            "bash",
            str(DEVCTL),
            str(root),
            retention,
            str(int(dry_run)),
            current,
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def _remaining(root: Path) -> list[str]:
    return sorted(entry.name for entry in root.iterdir())


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_backup_retention_keeps_the_newest_and_logs_every_removed_path(tmp_path: Path) -> None:
    root = _make_backup_root(tmp_path, _BACKUP_NAMES)
    completed = _run_prune(root, retention="2", current=_BACKUP_NAMES[-1])
    assert completed.returncode == 0, completed.stderr
    assert _remaining(root) == _BACKUP_NAMES[-2:]
    for removed in _BACKUP_NAMES[:2]:
        assert f"removed old backup {root / removed} (" in completed.stdout
    for kept in _BACKUP_NAMES[-2:]:
        assert f"kept backup {root / kept}" in completed.stdout
    assert "backup retention (keep 2): kept 2, removed 2" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_backup_retention_only_ever_touches_backup_named_directories(tmp_path: Path) -> None:
    root = _make_backup_root(tmp_path, _BACKUP_NAMES)
    bystanders = [
        "notes",
        "20261129T010000Z",  # no nanosecond part
        "20261129T010000-100000000Z.keep",
        ".restore-globals.abc123",
        "x20261129T010000-100000000Z",
    ]
    for name in bystanders:
        (root / name).mkdir()
        (root / name / "data").write_text("keep me", encoding="utf-8")
    (root / "loose-file.tar.gz").write_text("keep me", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious").write_text("keep me", encoding="utf-8")
    # A symlink wearing a backup name must be neither followed nor removed.
    (root / "20261101T000000-000000001Z").symlink_to(outside)

    completed = _run_prune(root, retention="1", current=_BACKUP_NAMES[-1])
    assert completed.returncode == 0, completed.stderr
    assert (outside / "precious").read_text(encoding="utf-8") == "keep me"
    assert _remaining(root) == sorted(
        [_BACKUP_NAMES[-1], *bystanders, "loose-file.tar.gz", "20261101T000000-000000001Z"]
    )
    for name in bystanders:
        assert (root / name / "data").read_text(encoding="utf-8") == "keep me"


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_backup_retention_always_keeps_the_new_backup_even_if_it_does_not_sort_last(
    tmp_path: Path,
) -> None:
    root = _make_backup_root(tmp_path, _BACKUP_NAMES)
    # A clock step backwards: the backup just taken sorts oldest.
    completed = _run_prune(root, retention="2", current=_BACKUP_NAMES[0])
    assert completed.returncode == 0, completed.stderr
    assert _remaining(root) == sorted([_BACKUP_NAMES[0], _BACKUP_NAMES[-1]])


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_backup_retention_refuses_to_prune_when_the_new_backup_is_missing(tmp_path: Path) -> None:
    root = _make_backup_root(tmp_path, _BACKUP_NAMES)
    completed = _run_prune(root, retention="1", current="20261204T000000-000000000Z")
    assert completed.returncode == 0, completed.stderr
    assert _remaining(root) == _BACKUP_NAMES
    assert "backup retention skipped" in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_backup_retention_off_and_dry_run_remove_nothing(tmp_path: Path) -> None:
    root = _make_backup_root(tmp_path, _BACKUP_NAMES)
    disabled = _run_prune(root, retention="off", current=_BACKUP_NAMES[-1])
    assert disabled.returncode == 0, disabled.stderr
    assert "retention is off" in disabled.stdout
    assert _remaining(root) == _BACKUP_NAMES

    report = _run_prune(root, retention="2", dry_run=True)
    assert report.returncode == 0, report.stderr
    assert _remaining(root) == _BACKUP_NAMES
    for would_remove in _BACKUP_NAMES[:2]:
        assert f"+ would remove old backup {root / would_remove}" in report.stdout
    assert "would remove 2" in report.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_backup_retention_reports_a_failed_removal_without_failing(tmp_path: Path) -> None:
    root = _make_backup_root(tmp_path, _BACKUP_NAMES)
    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "rm").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (shims / "rm").chmod(0o755)
    script = r"""
source "$1"
BACKUP_ROOT="$2"
DEV_BACKUP_RETENTION=2
DRY_RUN=0
dev_prune_backups "$3"
"""
    completed = subprocess.run(
        ["bash", "-c", script, "bash", str(DEVCTL), str(root), _BACKUP_NAMES[-1]],
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": f"{shims}:{os.environ['PATH']}"},
    )
    assert completed.returncode == 0, completed.stderr
    assert "could not remove old backup" in completed.stdout
    assert "failed 2" in completed.stdout
    assert _remaining(root) == _BACKUP_NAMES


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
@pytest.mark.parametrize(
    ("arguments", "environment", "message"),
    [
        (["upgrade", "--keep-backups", "0"], {}, "positive integer or off"),
        (["upgrade", "--keep-backups", "-1"], {}, "positive integer or off"),
        (["prune-backups", "--keep-backups", "two"], {}, "positive integer or off"),
        (
            ["prune-backups"],
            {"PANDARY_DEVELOPMENT_BACKUP_RETENTION": "0"},
            "positive integer or off",
        ),
        (["status", "--keep-backups", "2"], {}, "valid only for upgrade and prune-backups"),
        (
            [
                "upgrade",
                "--recover-development-signing-key",
                "--keep-backups",
                "2",
                "--confirm-instance-id",
                "123e4567-e89b-12d3-a456-426614174000",
                "--confirm-old-public-key-sha256",
                "a" * 64,
                "--confirm-new-public-key-sha256",
                "b" * 64,
            ],
            {},
            "does not apply to signing-key recovery",
        ),
    ],
)
def test_backup_retention_options_are_validated_before_anything_runs(
    arguments: list[str], environment: dict[str, str], message: str
) -> None:
    completed = subprocess.run(
        [
            "bash",
            "-c",
            'source "$1"; shift; dev_parse_args "$@"; printf ok',
            "bash",
            str(DEVCTL),
            *arguments,
        ],
        capture_output=True,
        text=True,
        env={**os.environ, **environment},
    )
    assert completed.returncode != 0
    assert message in completed.stderr
    assert "ok" not in completed.stdout


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_backup_retention_defaults_to_two_and_accepts_off_or_a_count() -> None:
    def parsed(arguments: list[str], environment: dict[str, str] | None = None) -> str:
        return subprocess.run(
            [
                "bash",
                "-c",
                'source "$1"; shift; dev_parse_args "$@"; printf %s "$DEV_BACKUP_RETENTION"',
                "bash",
                str(DEVCTL),
                *arguments,
            ],
            capture_output=True,
            text=True,
            check=True,
            env={
                **{
                    k: v
                    for k, v in os.environ.items()
                    if k != "PANDARY_DEVELOPMENT_BACKUP_RETENTION"
                },
                **(environment or {}),
            },
        ).stdout

    assert parsed(["prune-backups"]) == "2"
    assert parsed(["prune-backups"], {"PANDARY_DEVELOPMENT_BACKUP_RETENTION": "3"}) == "3"
    assert parsed(["prune-backups", "--keep-backups", "5", "--dry-run"]) == "5"
    assert parsed(["prune-backups", "--keep-backups", "off"]) == "off"
    usage = subprocess.run(
        ["bash", "-c", 'source "$1"; dev_usage', "bash", str(DEVCTL)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "(default 2," in usage
    assert "prune-backups" in usage
    assert "mail test ADDRESS" in usage


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (
            ["users", "disable", "--email", "a b@example.test"],
            "users|disable|--email|a b@example.test",
        ),
        (["workspaces", "transfer-ownership", "home", "x"], "workspaces|transfer-ownership|home|x"),
        (["mail", "test", "me@example.test"], "mail|test|me@example.test"),
    ],
)
def test_api_commands_reach_the_shared_controller(arguments: list[str], expected: str) -> None:
    script = """
source "$1"
shift
dev_assert_no_unresolved_recovery_journal() { :; }
dev_set_installed_bundle() { :; }
require_tools() { :; }
show() { local IFS='|'; printf '%s' "$*"; }
cmd_users() { show users "$@"; }
cmd_workspaces() { show workspaces "$@"; }
cmd_mail() { show mail "$@"; }
dev_parse_args "$@"
dev_delegate_lifecycle
"""
    completed = subprocess.run(
        ["bash", "-c", script, "bash", str(DEVCTL), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == expected


def test_repair_ledger_belongs_to_restore() -> None:
    script = """
source "$1"
shift
dev_parse_args "$@"
printf '%s' "$REPAIR_LEDGER"
"""

    def parse(action: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-c", script, "bash", str(DEVCTL), action, "--repair-ledger"],
            capture_output=True,
            text=True,
            check=False,
        )

    assert parse("restore").stdout == "1"
    refused = parse("repair")
    assert refused.returncode != 0
    assert "--repair-ledger is valid only for restore" in refused.stderr


_UPGRADE_HARNESS = r"""
source "$1"
BACKUP_ROOT="$2"
UPGRADE_OUTCOME="$3"
DEV_BACKUP_RETENTION=2
DEV_MANIFEST=/nonexistent
require_root() { :; }
ensure_conventional_paths() { :; }
dev_assert_no_unresolved_recovery_journal() { :; }
dev_set_installed_bundle() { :; }
require_tools() { :; }
validate_runtime_files() { :; }
dev_prepare_candidate() { :; }
dev_assert_installed_public_key_matches_candidate() { :; }
dev_cleanup_verified_distribution() { :; }
take_lock() { :; }
load_runtime_context() { :; }
manifest_value() { printf 'v0.0.0-dev.test\n'; }
prepull_manifest_images() { :; }
stage_bundle() { :; }
start_restored_release() { :; }
remove_failed_release() { :; }
backup_impl() {
  LAST_BACKUP_DIR="$BACKUP_ROOT/20261204T000000-000000000Z"
  mkdir "$LAST_BACKUP_DIR"
  mkdir "$LAST_BACKUP_DIR/media"
  printf '123e4567-e89b-12d3-a456-426614174000\n' >"$LAST_BACKUP_DIR/media/.pandary-instance-id"
  tar -C "$LAST_BACKUP_DIR" -czf "$LAST_BACKUP_DIR/media.tar.gz" media
}
dev_upgrade_after_backup() { [[ "$UPGRADE_OUTCOME" == success ]]; }
restore_impl() { printf 'restore:%s\n' "$1"; }
dev_upgrade
"""


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
@pytest.mark.parametrize("outcome", ("success", "failure"))
def test_upgrade_prunes_only_after_it_succeeds(tmp_path: Path, outcome: str) -> None:
    root = _make_backup_root(tmp_path, _BACKUP_NAMES[:3])
    completed = subprocess.run(
        ["bash", "-c", _UPGRADE_HARNESS, "bash", str(DEVCTL), str(root), outcome],
        capture_output=True,
        text=True,
        check=False,
    )
    new = "20261204T000000-000000000Z"
    if outcome == "success":
        assert completed.returncode == 0, completed.stderr
        assert _remaining(root) == [_BACKUP_NAMES[2], new]
        assert f"removed old backup {root / _BACKUP_NAMES[0]}" in completed.stdout
        assert f"removed old backup {root / _BACKUP_NAMES[1]}" in completed.stdout
        assert completed.stdout.index("backup retention (keep 2)") < completed.stdout.index(
            "Pandary development upgraded"
        )
    else:
        # A failed upgrade restores its paired backup; every older set stays.
        assert completed.returncode != 0
        assert f"restore:{root / new}" in completed.stdout
        assert _remaining(root) == [*_BACKUP_NAMES[:3], new]
        assert "removed old backup" not in completed.stdout


def test_upgrade_retention_runs_after_the_restore_tested_backup_and_not_in_key_recovery() -> None:
    development = DEVCTL.read_text(encoding="utf-8")
    upgrade = development[
        development.index("dev_upgrade() {") : development.index("dev_refresh_control_link() {")
    ]
    assert upgrade.index("backup_impl false") < upgrade.index("dev_upgrade_after_backup")
    assert upgrade.index("dev_upgrade_after_backup") < upgrade.index("dev_prune_backups")
    recovery = development[
        development.index("dev_recover_development_signing_key() {") : development.index(
            "dev_upgrade() {"
        )
    ]
    assert "dev_prune_backups" not in recovery
    # The standalone command takes the lifecycle lock and refuses to run while a
    # recovery journal pins a paired backup.
    command = development[
        development.index("dev_prune_backups_command() {") : development.index(
            "dev_require_regular_file() {"
        )
    ]
    assert command.index("take_lock") < command.index("\n  dev_prune_backups\n")
    assert "validate_backup" in command
    delegate = development[
        development.index("dev_delegate_lifecycle() {") : development.index(
            "dev_require_candidate_artifact_options() {"
        )
    ]
    assert delegate.index("dev_assert_no_unresolved_recovery_journal") < delegate.index(
        "prune-backups) dev_prune_backups_command"
    )


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller path")
def test_prune_backups_command_validates_the_newest_set_before_removing_anything(
    tmp_path: Path,
) -> None:
    root = _make_backup_root(tmp_path, _BACKUP_NAMES)
    script = r"""
source "$1"
BACKUP_ROOT="$2"
DEV_BACKUP_RETENTION=2
DRY_RUN="$3"
require_root() { :; }
ensure_conventional_paths() { :; }
validate_state_roots() { :; }
take_lock() { :; }
validate_backup() { printf 'validated:%s\n' "$1"; [[ -z "$FAIL_VALIDATION" ]]; }
dev_prune_backups_command
"""

    def run(dry_run: int, fail: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-c", script, "bash", str(DEVCTL), str(root), str(dry_run)],
            capture_output=True,
            text=True,
            env={**os.environ, "FAIL_VALIDATION": fail},
        )

    broken = run(0, "1")
    assert broken.returncode != 0
    assert f"validated:{root / _BACKUP_NAMES[-1]}" in broken.stdout
    assert _remaining(root) == _BACKUP_NAMES

    reported = run(1, "1")
    assert reported.returncode == 0, reported.stderr
    assert "validated:" not in reported.stdout
    assert _remaining(root) == _BACKUP_NAMES

    pruned = run(0, "")
    assert pruned.returncode == 0, pruned.stderr
    assert _remaining(root) == _BACKUP_NAMES[-2:]
