"""Static, container-free checks for the production distribution contract."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tarfile
import termios
import time
from contextlib import suppress
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
PRODUCTION = ROOT / "deploy" / "production"


def _normalise_compose_volume(volume: object) -> tuple[str, str, frozenset[str]]:
    if isinstance(volume, str):
        match = re.fullmatch(r"(.+):(/[^:]+)(?::([^:]+))?", volume)
        assert match is not None, volume
        source, target, options = match.groups()
        return source, target, frozenset((options or "").split(","))

    assert isinstance(volume, dict), volume
    assert volume.get("type") == "bind", volume
    source = volume.get("source")
    target = volume.get("target")
    assert isinstance(source, str) and isinstance(target, str), volume
    options: set[str] = set()
    if volume.get("read_only") is True:
        options.add("ro")
    bind = volume.get("bind", {})
    assert isinstance(bind, dict), volume
    selinux = bind.get("selinux")
    if selinux is not None:
        assert isinstance(selinux, str), volume
        options.add(selinux)
    return source, target, frozenset(options)


def _environment_names(environment: object) -> set[str]:
    if environment is None:
        return set()
    if isinstance(environment, dict):
        return {str(name) for name in environment}
    assert isinstance(environment, list), environment
    names: set[str] = set()
    for item in environment:
        assert isinstance(item, str), item
        names.add(item.partition("=")[0])
    return names


def _assert_production_secret_mounts(document: dict[str, Any]) -> None:
    services = document["services"]

    def mount(filename: str, target: str) -> tuple[str, str, frozenset[str]]:
        return (
            f"${{PANDARY_SECRETS_DIR:?Set by pandaryctl}}/{filename}",
            f"/run/secrets/{target}",
            frozenset({"ro", "z"}),
        )

    required_files = {
        "postgres": {("db_password", "db_password")},
        "migrate": {("db_password", "db_password")},
        "api": {
            ("db_password", "db_password"),
            ("legacy_secret", "legacy_secret"),
            ("vault_keyring.json", "vault_keyring"),
            ("auth_keyring.json", "auth_keyring"),
            ("google_books_api_key", "google_books_api_key"),
            ("jina_api_key", "jina_api_key"),
            ("bootstrap_token", "bootstrap_token"),
            ("human_verification.json", "human_verification"),
            ("mail.json", "mail"),
        },
        "worker": {
            ("db_password", "db_password"),
            ("legacy_secret", "legacy_secret"),
            ("vault_keyring.json", "vault_keyring"),
            ("auth_keyring.json", "auth_keyring"),
            ("google_books_api_key", "google_books_api_key"),
            ("jina_api_key", "jina_api_key"),
            ("mail.json", "mail"),
        },
        "dispatcher": {("db_password", "db_password")},
        "maintenance": {("db_password", "db_password")},
    }
    expected_secret_mounts = {
        service: {mount(filename, target) for filename, target in files}
        for service, files in required_files.items()
    }
    secret_environment_names = {
        "PANDARY_DATABASE_URL",
        "PANDARY_SECRET_KEY",
        "PANDARY_GOOGLE_BOOKS_API_KEY",
        "PANDARY_JINA_API_KEY",
        "POSTGRES_PASSWORD",
    }
    config_source = re.compile(
        r"(?:\$PANDARY_CONFIG_DIR|\$\{PANDARY_CONFIG_DIR(?::[^}]*)?\})(?:/.*)?"
    )
    expected_config_mounts = {
        "edge": {
            (
                "${PANDARY_CONFIG_DIR:?Set by pandaryctl}/Caddyfile",
                "/etc/caddy/Caddyfile",
                frozenset({"ro", "Z"}),
            ),
            (
                "${PANDARY_CONFIG_DIR:?Set by pandaryctl}/public",
                "/srv/pandary-public",
                frozenset({"ro", "Z"}),
            ),
        }
    }

    assert "secrets" not in document
    for name, service in services.items():
        assert "secrets" not in service, name
        assert not secret_environment_names.intersection(
            _environment_names(service.get("environment"))
        ), name
        volumes = service.get("volumes", [])
        assert isinstance(volumes, list), name
        normalised = {_normalise_compose_volume(volume) for volume in volumes}
        secret_volumes = {
            volume
            for volume in normalised
            if "PANDARY_SECRETS_DIR" in volume[0]
            or volume[1] == "/run/secrets"
            or volume[1].startswith("/run/secrets/")
        }
        assert secret_volumes == expected_secret_mounts.get(name, set()), name
        config_volumes = {
            volume for volume in normalised if config_source.fullmatch(volume[0]) is not None
        }
        assert config_volumes == expected_config_mounts.get(name, set()), name
        assert all(target.rstrip("/") != "/etc/pandary" for _, target, _ in normalised), name

    edge_volumes = {_normalise_compose_volume(volume) for volume in services["edge"]["volumes"]}
    assert all("PANDARY_SECRETS_DIR" not in source for source, _, _ in edge_volumes)
    assert all(not target.startswith("/run/secrets") for _, target, _ in edge_volumes)
    assert {
        volume for volume in edge_volumes if config_source.fullmatch(volume[0]) is not None
    } == expected_config_mounts["edge"]
    assert all(target.rstrip("/") != "/etc/pandary" for _, target, _ in edge_volumes)


def test_pandaryctl_has_valid_bash_syntax_and_help() -> None:
    bash = (
        Path(r"C:\Program Files\Git\bin\bash.exe")
        if Path(r"C:\Program Files\Git\bin\bash.exe").exists()
        else Path("bash")
    )
    subprocess.run([str(bash), "-n", str(PRODUCTION / "pandaryctl")], check=True)
    completed = subprocess.run(
        [str(bash), str(PRODUCTION / "pandaryctl"), "--help"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--manifest-sha256" in completed.stdout
    assert "--confirm-instance-id" in completed.stdout
    assert "bootstrap-status" in completed.stdout
    assert "bootstrap-reissue" in completed.stdout
    assert "bootstrap-revoke" in completed.stdout
    assert "[--public-origin <https://name>]" in completed.stdout
    assert "public|internal|external|http" in completed.stdout
    assert "Omit only for the default internal TLS mode" in completed.stdout
    assert "mail test ADDRESS" in completed.stdout


def test_production_compose_is_pull_only_and_digest_driven() -> None:
    compose = (PRODUCTION / "compose.yaml").read_text(encoding="utf-8")
    assert "build:" not in compose
    assert ":latest" not in compose
    assert "PANDARY_API_IMAGE" in compose
    assert "PANDARY_WEB_IMAGE" in compose
    assert "PANDARY_POSTGRES_IMAGE" in compose
    assert "PANDARY_CADDY_IMAGE" in compose
    assert "PANDARY_VALKEY_IMAGE" in compose
    assert "PANDARY_SECRET_KEY:" not in compose
    assert "PANDARY_AUTH_KEYRING_FILE" in compose
    assert "PANDARY_VAULT_KEYRING_FILE" in compose
    assert "PANDARY_BOOTSTRAP_TOKEN_FILE" in compose
    assert (
        "PANDARY_HUMAN_VERIFICATION_FILE: /run/pandary-runtime-secrets/human_verification"
        in compose
    )
    assert "PANDARY_MAIL_FILE: /run/pandary-runtime-secrets/mail" in compose
    assert "export PANDARY_MAIL_FILE=/run/pandary-runtime-secrets/mail" in compose
    assert "PANDARY_DISCOVERY_ORIGIN" in compose
    assert '"${PANDARY_HTTP_BIND:-0.0.0.0:80}:80"' in compose
    assert '"${PANDARY_HTTPS_BIND:-0.0.0.0:443}:443"' in compose
    assert 'user: "0:0"' in compose
    assert "cap_add: [CHOWN, SETUID, SETGID, SETPCAP]" in compose
    assert compose.count("pandary-container-entrypoint") == 2
    assert compose.count("pandary-drop-privileges") == 3
    assert "/run/pandary-runtime-secrets" in compose
    assert "/var/lib/postgresql/data:Z" in compose
    assert "/data:Z" in compose
    assert "/var/lib/pandary/media:z" in compose
    assert "/var/lib/pandary/media:ro,z" in compose
    document = yaml.safe_load(compose)
    edge_volumes = document["services"]["edge"]["volumes"]
    assert (
        "${PANDARY_CONFIG_DIR:?Set by pandaryctl}/public:/srv/pandary-public:ro,Z" in edge_volumes
    )
    assert all(":/etc/pandary" not in volume for volume in edge_volumes)
    for service in ("migrate", "api", "worker", "dispatcher", "maintenance"):
        command = document["services"][service]["command"]
        assert isinstance(command, list) and len(command) == 1
        assert command[0].startswith("export PANDARY_DATABASE_URL=")


def test_uvicorn_gets_a_short_graceful_shutdown() -> None:
    for relative_path in (
        "deploy/production/compose.yaml",
        "deploy/systemd/pandary-api.service",
        "infra/docker/api.Dockerfile",
    ):
        content = (ROOT / relative_path).read_text(encoding="utf-8")
        assert (
            "--timeout-graceful-shutdown 20" in content
            or '"--timeout-graceful-shutdown", "20"' in content
        ), relative_path


def test_production_postgres_readiness_checks_over_tcp() -> None:
    document = yaml.safe_load((PRODUCTION / "compose.yaml").read_text(encoding="utf-8"))
    healthcheck = document["services"]["postgres"]["healthcheck"]
    test = healthcheck["test"]
    assert test[0] == "CMD-SHELL"
    assert "pg_isready -h 127.0.0.1 " in test[1]


def test_upload_staging_maintenance_compose_contract() -> None:
    development = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    development_service = development["services"]["maintenance"]
    assert development_service["command"] == ["python", "-m", "pandary.upload_staging_maintenance"]
    assert development_service["restart"] == "unless-stopped"
    assert development_service["stop_grace_period"] == "2m"
    assert development_service["depends_on"] == {"postgres": {"condition": "service_healthy"}}
    assert development_service["volumes"] == ["media-data:/var/lib/pandary/media"]
    assert set(development_service["environment"]) == {
        "PANDARY_ENVIRONMENT",
        "PANDARY_DATABASE_URL",
        "PANDARY_MEDIA_ROOT",
    }
    assert "PANDARY_BROKER_URL" not in development_service["environment"]

    production = yaml.safe_load((PRODUCTION / "compose.yaml").read_text(encoding="utf-8"))
    production_service = production["services"]["maintenance"]
    database_export = (
        'export PANDARY_DATABASE_URL="postgresql+psycopg://'
        "${PANDARY_DB_USER:-pandary}:$$(cat /run/secrets/db_password)"
        '@postgres:5432/${PANDARY_DB_NAME:-pandary}"\n'
    )
    assert production_service["command"] == [
        database_export
        + "exec pandary-drop-privileges python -m pandary.upload_staging_maintenance\n"
    ]
    assert production_service["restart"] == "unless-stopped"
    assert production_service["stop_grace_period"] == "2m"
    assert production_service["user"] == "0:0"
    assert production_service["entrypoint"] == ["/bin/sh", "-ec"]
    assert production_service["depends_on"] == {"postgres": {"condition": "service_healthy"}}
    assert set(production_service["environment"]) == {
        "PANDARY_ENVIRONMENT",
        "PANDARY_LOG_LEVEL",
        "PANDARY_MEDIA_ROOT",
    }
    assert "PANDARY_BROKER_URL" not in production_service["environment"]
    assert {_normalise_compose_volume(volume) for volume in production_service["volumes"]} == {
        (
            "${PANDARY_MEDIA_DATA_DIR:?Set by pandaryctl}",
            "/var/lib/pandary/media",
            frozenset({"z"}),
        ),
        (
            "${PANDARY_SECRETS_DIR:?Set by pandaryctl}/db_password",
            "/run/secrets/db_password",
            frozenset({"ro", "z"}),
        ),
    }


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_controller_filters_maintenance_for_an_older_active_compose_manifest(
    tmp_path: Path,
) -> None:
    """A new controller must keep an old bundle operational during transition."""

    state = tmp_path / "state"
    state.mkdir()
    (state / "runtime.env").write_text("PANDARY_DISCOVERY_ENABLED=true\n", encoding="utf-8")
    log = tmp_path / "controller.log"
    script = r"""
source "$1"
HTTP_BIND=127.0.0.1:80
HTTPS_BIND=127.0.0.1:443
DRY_RUN=0
DISABLE_DISCOVERY=0
TLS_MODE=self-signed
PURGE=0
BACKUP_ROOT="$2/backups"
PANDARY_TEST_CONTROLLER_STATE="$2"
mkdir -p "$BACKUP_ROOT"

compose() {
  if [[ "$1" == --profile && "$2" == "*" && "$3" == config && "$4" == --services ]]; then
    printf '%s\n' config >>"$PANDARY_TEST_CONTROLLER_LOG"
    # This represents an older manifest whose discovery service is profile-only.
    printf '%s\n' postgres valkey migrate api worker dispatcher web edge discovery
    return
  fi
  printf 'unexpected direct compose call: %s\n' "$*" >&2
  return 1
}
run_compose() {
  {
    printf '%s' "$1"
    shift
    for argument in "$@"; do printf ' %s' "$argument"; done
    printf '\n'
  } >>"$PANDARY_TEST_CONTROLLER_LOG"
}
require_root() { :; }
ensure_conventional_paths() { :; }
validate_runtime_files() { :; }
take_lock() { :; }
load_runtime_context() { HTTP_BIND=127.0.0.1:80; HTTPS_BIND=127.0.0.1:443; }
runtime_file() { printf '%s/runtime.env' "$PANDARY_TEST_CONTROLLER_STATE"; }
initialize_key_lifecycle() { :; }
ensure_public_pairing_directory() { :; }
ensure_optional_secret_files() { :; }
generate_pairing_artifact() { :; }
activate_bundle() { :; }
runtime_env_from_manifest() { :; }
render_caddyfile() { :; }
bootstrap_material_is_legacy() { return 1; }
recreate_api_and_reconcile_onboarding_receipt() { :; }
verify_external_edge() { :; }

start_release
start_restored_release
start_application_services
stop_application_services
cmd_status
LOG_SERVICES=()
cmd_logs
LOG_SERVICES=(maintenance)
cmd_logs
upgrade_after_backup ignored ignored
cmd_uninstall
"""
    completed = subprocess.run(
        ["bash", "-c", script, "bash", str(PRODUCTION / "pandaryctl"), str(state)],
        capture_output=True,
        text=True,
        env=os.environ | {"PANDARY_TEST_CONTROLLER_LOG": str(log)},
    )

    assert "none of the requested services exist" in completed.stdout
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines.count("config") >= 8
    service_lines = [
        line for line in lines if line.startswith(("pull ", "up ", "stop ", "ps ", "logs "))
    ]
    assert service_lines
    assert all(" maintenance" not in f" {line}" for line in service_lines)
    assert any(
        line.startswith("pull postgres valkey api worker dispatcher web edge discovery")
        for line in service_lines
    )
    assert any(
        line.startswith("up -d --no-build --wait worker dispatcher web edge")
        for line in service_lines
    )
    assert any(line.startswith("up -d --no-build --wait discovery") for line in service_lines)
    assert any(
        line.startswith("stop -t 120 discovery edge web api dispatcher worker")
        for line in service_lines
    )
    assert any(
        line.startswith("ps --all postgres valkey api worker dispatcher web edge discovery")
        for line in service_lines
    )


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
@pytest.mark.parametrize("command", ["cmd_preflight", "cmd_install"])
def test_controller_names_an_unsupported_host_python_first(tmp_path: Path, command: str) -> None:
    old_python = tmp_path / "python3"
    old_python.write_text(
        '#!/bin/sh\nif [ "$1" = --version ]; then echo "Python 3.10.12"; exit 0; fi\nexit 1\n',
        encoding="utf-8",
    )
    old_python.chmod(0o755)
    script = r"""
source "$1"
require_root() { :; }
ensure_conventional_paths() { :; }
TLS_MODE=external
PUBLIC_ORIGIN=https://pandary.example.test
PATH="$2:$PATH"
"$3"
"""
    completed = subprocess.run(
        ["bash", "-c", script, "bash", str(PRODUCTION / "pandaryctl"), str(tmp_path), command],
        capture_output=True,
        text=True,
    )

    assert completed.returncode != 0
    assert "Python 3.11 or newer is required as python3 (found Python 3.10.12)" in completed.stderr


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_controller_rejects_an_empty_active_compose_inventory(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    script = r"""
source "$1"
DRY_RUN=0
compose() {
  [[ "$1" == --profile && "$2" == "*" && "$3" == config && "$4" == --services ]]
}
filter_active_compose_services maintenance
"""
    completed = subprocess.run(
        ["bash", "-c", script, "bash", str(PRODUCTION / "pandaryctl")],
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 1
    assert "did not enumerate any services" in completed.stderr


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_controller_dry_run_uses_the_active_manifest_inventory(tmp_path: Path) -> None:
    script = r"""
source "$1"
INSTALL_ROOT="$2"
CONFIG_DIR="$2"
mkdir -p "$INSTALL_ROOT/current"
: >"$(compose_file)"
: >"$(runtime_file)"
DRY_RUN=1
HTTP_BIND=127.0.0.1:80
HTTPS_BIND=127.0.0.1:443
DISABLE_DISCOVERY=0
TLS_MODE=self-signed
compose() {
  if [[ "$1" == --profile && "$2" == "*" && "$3" == config && "$4" == --services ]]; then
    # An older bundle has profile-only discovery but no newer maintenance service.
    printf '%s\n' postgres valkey migrate api worker dispatcher web edge discovery
    return
  fi
  return 1
}
start_application_services
"""
    completed = subprocess.run(
        ["bash", "-c", script, "bash", str(PRODUCTION / "pandaryctl"), str(tmp_path)],
        check=True,
        capture_output=True,
        text=True,
    )

    assert "maintenance" not in completed.stdout
    assert "up -d --no-build --wait api" in completed.stdout
    assert "up -d --no-build --wait worker dispatcher web edge" in completed.stdout
    assert "up -d --no-build --wait discovery" in completed.stdout


def test_production_compose_mounts_exact_selinux_relabelled_secret_files() -> None:
    document = yaml.safe_load((PRODUCTION / "compose.yaml").read_text(encoding="utf-8"))
    _assert_production_secret_mounts(document)


def test_production_secret_mount_contract_rejects_config_secret_directory() -> None:
    document = yaml.safe_load((PRODUCTION / "compose.yaml").read_text(encoding="utf-8"))
    unsafe_volumes: tuple[object, ...] = (
        "${PANDARY_CONFIG_DIR:?Set by pandaryctl}/secrets:/run/secrets-all:ro,Z",
        {
            "type": "bind",
            "source": "${PANDARY_CONFIG_DIR:?Set by pandaryctl}/secrets",
            "target": "/run/secrets-all",
            "read_only": True,
            "bind": {"selinux": "Z"},
        },
    )
    for unsafe_volume in unsafe_volumes:
        unsafe = deepcopy(document)
        unsafe["services"]["edge"]["volumes"].append(unsafe_volume)
        with pytest.raises(AssertionError):
            _assert_production_secret_mounts(unsafe)


def test_pairing_and_tls_templates_are_part_of_the_bundle() -> None:
    control = (PRODUCTION / "pandaryctl").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert "pairing.json" in control
    assert "pandary-pairing.txt" in control
    assert "public_pairing_dir" in control
    assert 'rm -f -- "$pairing" "$pairing_text" "$public_pairing_text"' in control
    assert "certificateAuthority" in control
    assert "/var/backups/pandary" in control
    assert "cosign verify --certificate-identity" in control
    assert "verify-blob" in control
    assert "--confirm-instance-id" in control
    assert "caddy-state.tar.gz" in control
    assert "prepull_manifest_images" in control
    assert "load_runtime_context" in control
    assert '[[ -z "$health" || "$health" == "healthy" ]]' in control
    assert "PANDARY_COMPOSE_PROJECT=$COMPOSE_PROJECT" in control
    assert '--project-name "$COMPOSE_PROJECT"' in control
    assert "com.docker.compose.project=$COMPOSE_PROJECT" in control
    assert "cmd_rotate_vault" in control
    assert "smoke_exec" in control
    assert "tty_args=(-T)" in control
    assert "--entrypoint /bin/sh api" in control
    assert "cmd_rotate_auth" in control
    assert "cmd_retire_vault_key" in control
    assert "cmd_retire_auth_key" in control
    assert "trap upgrade_recover EXIT" not in control
    assert "trap rotation_recover EXIT" not in control
    assert "trap retirement_recover EXIT" not in control
    assert "trap restore_recover EXIT" not in control
    assert 'upgrade_after_backup "$temporary" "$version"' in control
    assert 'restore_impl "$RESTORE_SOURCE" "$restore_staging"' in control
    assert 'mktemp "$staging/.restore-globals.XXXXXX"' in control
    assert "$BACKUP_ROOT/restore-globals.log" not in control
    assert "remove_failed_release" in control
    assert "remove_project_default_networks" in control
    assert "label=com.docker.compose.network=default" in control
    assert "refusing to remove a Pandary network that still has attached containers" in control
    assert ".key-lifecycle-v2-initialized" in control
    assert "legacy-pandary-secret-v1" in control
    assert "backup checksum manifest does not cover the exact recovery set" in control
    assert "/usr/local/sbin/pandaryctl" in control
    assert "cosign version --json" in control
    assert "ghcr.io/sigstore/cosign/cosign:v3.1.3@sha256:" in control
    assert control.count("--max-filesize 8192") >= 3
    assert "rollback requires --to VERSION" not in control
    assert "cosign-release: v3.1.3" in workflow
    assert workflow.count("cosign sign --yes") == 3
    assert "cosign verify-attestation" not in workflow
    assert "{{.Manifest.Digest}}" in workflow
    assert "--raw | sha256sum" not in workflow
    assert "cp README.md" in workflow
    assert "cp docs/server-installation.md" in workflow
    assert "cp docs/server-operations.md" in workflow
    # `releases/latest/download/…` in the guide skips releases that are marked as prereleases.
    assert "--prerelease" not in workflow
    published = workflow[workflow.index('gh release create "v$VERSION"') :]
    for asset in ("install.sh", "compose.yaml", "backup.sh"):
        assert f"release-assets/{asset}" in published
    assert "sha256sum install.sh compose.yaml backup.sh" in workflow
    assert 'mkdir -p "pandary-server-v$VERSION/deploy/nginx"' in workflow
    assert (
        "cp deploy/nginx/pandary-cloudpanel.conf.example "
        '"pandary-server-v$VERSION/deploy/nginx/pandary-cloudpanel.conf.example"'
    ) in workflow
    for mode in ("http", "internal", "public", "external"):
        assert (PRODUCTION / "templates" / f"Caddyfile.{mode}.template").is_file()
    internal_template = (PRODUCTION / "templates" / "Caddyfile.internal.template").read_text(
        encoding="utf-8"
    )
    assert internal_template.count("{{TLS_SERVER_NAME}}") == 1
    assert "default_sni {{TLS_SERVER_NAME}}" in internal_template
    external_template = (PRODUCTION / "templates" / "Caddyfile.external.template").read_text(
        encoding="utf-8"
    )
    # Host nginx is the only peer of the loopback-bound external edge, so the edge
    # keeps the client address nginx forwards instead of replacing it.
    global_options, _, external_site = external_template.partition("\n\n")
    assert "trusted_proxies static private_ranges" in global_options
    assert external_site.startswith("http://{{SITE_ADDRESS}} {")
    for mode in ("http", "internal", "public"):
        assert "trusted_proxies" not in (
            PRODUCTION / "templates" / f"Caddyfile.{mode}.template"
        ).read_text(encoding="utf-8")
    assert "reverse_proxy web:80" in external_template
    assert "tls" not in external_template.lower()
    assert "acme" not in external_template.lower()
    cloudpanel = (ROOT / "deploy" / "nginx" / "pandary-cloudpanel.conf.example").read_text(
        encoding="utf-8"
    )
    assert "proxy_pass http://127.0.0.1:18095;" in cloudpanel
    assert ":8000" not in cloudpanel
    for directive in (
        "proxy_set_header Host $server_name;",
        "proxy_set_header X-Forwarded-For $remote_addr;",
        "proxy_set_header X-Forwarded-Host $server_name;",
        "proxy_set_header X-Forwarded-Proto https;",
        "proxy_set_header X-Forwarded-Port 443;",
        "proxy_set_header Upgrade $http_upgrade;",
        'proxy_set_header Connection "upgrade";',
        "proxy_read_timeout 120s;",
        "proxy_send_timeout 120s;",
    ):
        assert directive in cloudpanel
    assert "$proxy_add_x_forwarded_for" not in cloudpanel
    assert "limit_req_zone $pandary_sign_in_client zone=pandary_sign_in:10m" in cloudpanel
    assert "limit_req zone=pandary_sign_in burst=20 nodelay;" in cloudpanel
    assert "pairing-grants/redeem|password-reset" in cloudpanel
    assert "proxy_set_header Host $host;" not in cloudpanel
    assert "proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;" not in cloudpanel
    assert "handle /pandary-local-ca.pem" in internal_template
    assert "root * /data/caddy/pki/authorities/local" in internal_template
    assert "rewrite * /root.crt" in internal_template
    assert 'Content-Type "application/x-pem-file"' in internal_template
    assert 'Content-Disposition "attachment; filename=pandary-local-ca.pem"' in internal_template
    assert 'Cache-Control "no-store"' in internal_template
    assert 'X-Content-Type-Options "nosniff"' in internal_template
    assert "handle /pandary-pairing.txt" in internal_template
    assert "root * /srv/pandary-public" in internal_template
    assert 'Content-Type "text/plain; charset=utf-8"' in internal_template
    assert "file_server" in internal_template
    assert "browse" not in internal_template
    assert "handle {\n\t\treverse_proxy web:80\n\t}" in internal_template
    for mode in ("public", "http"):
        assert "pandary-pairing.txt" not in (
            PRODUCTION / "templates" / f"Caddyfile.{mode}.template"
        ).read_text(encoding="utf-8")
    dropper = ROOT / "infra" / "docker" / "pandary-drop-privileges"
    entrypoint = ROOT / "infra" / "docker" / "pandary-container-entrypoint"
    assert dropper.is_file()
    assert entrypoint.is_file()
    assert "--bounding-set=-all" in dropper.read_text(encoding="utf-8")
    assert "pandary-drop-privileges" in entrypoint.read_text(encoding="utf-8")


def test_web_caddy_revalidates_the_shell_and_keeps_hashed_assets() -> None:
    web = (ROOT / "infra" / "caddy" / "Caddyfile").read_text(encoding="utf-8")
    assets, _, rest = web.partition("handle /_app/immutable/* {")[2].partition("\n\t}")
    assert "@present file" in assets
    assert 'header @present Cache-Control "public, max-age=31536000, immutable"' in assets
    assert "try_files" not in assets
    shell = rest.partition("\thandle {")[2].partition("\n\t}")[0]
    assert 'header Cache-Control "no-cache"' in shell
    assert "try_files {path} /index.html" in shell


def test_web_caddy_extends_forwarding_only_behind_the_production_edge() -> None:
    web = (ROOT / "infra" / "caddy" / "Caddyfile").read_text(encoding="utf-8")
    assert "trusted_proxies static {$PANDARY_WEB_TRUSTED_PROXIES:127.0.0.1/32}" in web
    production = yaml.safe_load((PRODUCTION / "compose.yaml").read_text(encoding="utf-8"))
    production_web = production["services"]["web"]
    assert production_web["environment"]["PANDARY_WEB_TRUSTED_PROXIES"] == "private_ranges"
    assert "ports" not in production_web
    # The development stack publishes web itself, so it must trust no client.
    development = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    assert "PANDARY_WEB_TRUSTED_PROXIES" not in development["services"]["web"]["environment"]


def test_entrypoint_stages_only_configured_optional_secret_files() -> None:
    entrypoint = (ROOT / "infra" / "docker" / "pandary-container-entrypoint").read_text(
        encoding="utf-8"
    )
    assert "for name in human_verification mail; do" in entrypoint
    assert '[ -s "/run/secrets/$name" ]' in entrypoint
    assert 'chown 10001:10001 "$runtime_dir/$name"' in entrypoint
    control = (PRODUCTION / "pandaryctl").read_text(encoding="utf-8")
    assert (
        "for name in google_books_api_key jina_api_key human_verification.json mail.json; do"
        in control
    )
    start = control.partition("start_application_services() {")[2]
    assert start.lstrip().startswith("ensure_optional_secret_files || return")


def test_docker_base_images_and_release_upstream_trust_are_pinned() -> None:
    expected_from_references = {
        "infra/docker/api.Dockerfile": [
            "ghcr.io/astral-sh/uv:0.11.29@sha256:eb2843a1e56fd9e30c7276ce1a52cba86e64c7b385f5e3279a0e08e02dd058fc",
            "python:3.14-slim@sha256:a7fb1e634c4a578f9e0bd6327f11a3cde11b7a9395f48e24360c0988bcc5c2bc",
        ],
        "infra/docker/web.Dockerfile": [
            "node:24-alpine@sha256:d32cdf619f63fe0471182d08996dd516c6275bb5fd31ae06e55a570bd9e1ad43",
            "caddy:2.10.2-alpine@sha256:4c6e91c6ed0e2fa03efd5b44747b625fec79bc9cd06ac5235a779726618e530d",
        ],
        "infra/docker/postgres.Dockerfile": [
            "pgvector/pgvector:pg17@sha256:7ae6051efd0e60444282c27c7e141af07f322ce033300e727a49c3dd11075e38",
        ],
    }
    pinned_reference = re.compile(r".+:[^@]+@sha256:[0-9a-f]{64}$")

    for relative_path, expected_references in expected_from_references.items():
        dockerfile = (ROOT / relative_path).read_text(encoding="utf-8")
        from_references = [
            line.split()[1] for line in dockerfile.splitlines() if line.startswith("FROM ")
        ]
        assert from_references == expected_references
        assert all(pinned_reference.fullmatch(reference) for reference in from_references)

    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    caddy_reference = (
        "caddy:2.10.2-alpine@sha256:"
        "4c6e91c6ed0e2fa03efd5b44747b625fec79bc9cd06ac5235a779726618e530d"
    )
    valkey_reference = (
        "valkey/valkey:8.1.1-alpine@sha256:"
        "6a57d58c0a37cf7acc3045ac0fd6dd91be339774106ab4d9ca088013a096a99f"
    )
    uv_reference = (
        "ghcr.io/astral-sh/uv:0.11.29@sha256:"
        "eb2843a1e56fd9e30c7276ce1a52cba86e64c7b385f5e3279a0e08e02dd058fc"
    )
    assert uv_reference in workflow
    assert 'gh attestation verify "oci://$UV_IMAGE" --owner astral-sh' in workflow
    assert caddy_reference in workflow
    assert valkey_reference in workflow
    assert "verify_tag_still_points_to_digest" in workflow
    assert "verify_pinned_reference" in workflow
    upstream_gate = workflow.index("- name: Fail closed if reviewed upstream tags were retagged")
    uv_gate = workflow.index("- name: Verify pinned uv build-image provenance")
    for trust_boundary in (
        "- name: Build and publish API image",
        "push: true",
        "cosign sign --yes",
        "cosign sign-blob --yes",
        'gh release create "v$VERSION"',
    ):
        boundary = workflow.index(trust_boundary)
        assert uv_gate < boundary
        assert upstream_gate < boundary
    assert "steps.upstream.outputs" not in workflow
    assert "CADDY_DIGEST" not in workflow
    assert "VALKEY_DIGEST" not in workflow


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
def test_dry_run_internal_install_derives_an_origin_without_writing(tmp_path: Path) -> None:
    manifest = tmp_path / "pandary-release-v0.2.0-alpha.1.manifest.json"
    payload = {
        "schemaVersion": 1,
        "releaseVersion": "v0.2.0-alpha.1",
        "platforms": ["linux/amd64"],
        "provenance": {"repository": "lukaszliniewicz/pandary"},
        # Valid lower-case digest references. Fake Cosign shims make this a
        # pure control-flow test, without network/container access.
        "images": {
            name: f"example.invalid/pandary-{name}@sha256:{index * 64}"
            for index, name in zip(
                "abcde", ("api", "web", "postgres", "caddy", "valkey"), strict=True
            )
        },
    }
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    checksums = tmp_path / "pandary-release-v0.2.0-alpha.1.SHA256SUMS"
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    checksums.write_text(f"{digest}  {manifest.name}\n", encoding="utf-8")
    (tmp_path / f"{manifest.name}.bundle").write_text("fake", encoding="utf-8")
    (tmp_path / f"{checksums.name}.bundle").write_text("fake", encoding="utf-8")
    shims = tmp_path / "bin"
    shims.mkdir()
    for name in ("docker", "cosign", "ss"):
        shim = shims / name
        output = "printf '%s\\n' '{\"gitVersion\":\"v3.1.3\"}'\n" if name == "cosign" else ""
        shim.write_text(f"#!/bin/sh\n{output}exit 0\n", encoding="utf-8")
        shim.chmod(0o755)
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(tmp_path / "opt"),
        "PANDARY_CONFIG_DIR": str(tmp_path / "etc"),
        "PANDARY_DATA_DIR": str(tmp_path / "data"),
        "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        "PANDARYCTL_LOCK_FILE": "/dev/null",
        "PANDARY_COMPOSE_PROJECT": "pandary-unit",
    }
    completed = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--dry-run",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            digest,
        ],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert "stage production Compose bundle" in completed.stdout
    assert "--project-name pandary-unit" in completed.stdout
    assert "env -u PANDARY_HTTP_BIND -u PANDARY_HTTPS_BIND" in completed.stdout
    assert "PANDARY_HTTP_BIND=0.0.0.0:80" in completed.stdout
    assert "PANDARY_HTTPS_BIND=0.0.0.0:443" in completed.stdout
    assert "maintenance" in completed.stdout
    assert "verify externally reachable edge readiness" in completed.stdout
    assert re.search(r"https://pandary-[0-9a-f]{32}\.local", completed.stdout)
    assert not (tmp_path / "opt").exists()
    assert not (tmp_path / "etc").exists()
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / "backups").exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
def test_internal_install_persists_identity_origin_and_pairing(tmp_path: Path) -> None:
    manifest = tmp_path / "pandary-release-v0.2.0-alpha.1.manifest.json"
    payload = {
        "schemaVersion": 1,
        "releaseVersion": "v0.2.0-alpha.1",
        "platforms": ["linux/amd64"],
        "provenance": {"repository": "lukaszliniewicz/pandary"},
        "images": {
            name: f"example.invalid/pandary-{name}@sha256:{index * 64}"
            for index, name in zip(
                "abcde", ("api", "web", "postgres", "caddy", "valkey"), strict=True
            )
        },
    }
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    checksums = tmp_path / "pandary-release-v0.2.0-alpha.1.SHA256SUMS"
    checksums.write_text(f"{digest}  {manifest.name}\n", encoding="utf-8")
    (tmp_path / f"{manifest.name}.bundle").write_text("fake", encoding="utf-8")
    (tmp_path / f"{checksums.name}.bundle").write_text("fake", encoding="utf-8")

    ca_certificate = tmp_path / "test-root.crt"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(tmp_path / "test-root.key"),
            "-out",
            str(ca_certificate),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=Pandary distribution test CA",
        ],
        check=True,
        capture_output=True,
    )

    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "cosign").write_text(
        "#!/bin/sh\nprintf '%s\\n' '{\"gitVersion\":\"v3.1.3\"}'\n",
        encoding="utf-8",
    )
    (shims / "docker").write_text(
        """#!/bin/sh
if [ -n "${PANDARY_TEST_DOCKER_LOG:-}" ]; then
  printf 'https=<%s> http=<%s> %s\\n' \\
    "${PANDARY_HTTPS_BIND-}" "${PANDARY_HTTP_BIND-}" "$*" >>"$PANDARY_TEST_DOCKER_LOG"
fi
case " $* " in
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
  *" ps --status running -q api "*)
    printf '%s\\n' api-unit
    ;;
  *" exec "*)
    cat "$PANDARY_TEST_AUTH_STATUS"
    ;;
  *" cp edge:/data/caddy/pki/authorities/local/root.crt "*)
    target=""
    for argument do target="$argument"; done
    cp "$PANDARY_TEST_CA" "$target"
    ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    (shims / "curl").write_text(
        """#!/bin/sh
count=0
if [ -f "$PANDARY_TEST_CURL_COUNT" ]; then count="$(cat "$PANDARY_TEST_CURL_COUNT")"; fi
count=$((count + 1))
printf '%s\n' "$count" >"$PANDARY_TEST_CURL_COUNT"
[ "$count" -ge 3 ]
""",
        encoding="utf-8",
    )
    (shims / "ss").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (shims / "stat").write_text(
        """#!/bin/sh
if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then
  mode="$(/usr/bin/stat -c %a "$3")"
  printf '0:%s\n' "$mode"
elif [ "$1" = "-c" ] && [ "$2" = "%u" ]; then
  printf '0\n'
else
  exec /usr/bin/stat "$@"
fi
""",
        encoding="utf-8",
    )
    for shim in shims.iterdir():
        shim.chmod(0o755)

    install_root = tmp_path / "opt"
    config_dir = tmp_path / "etc"
    data_dir = tmp_path / "data"
    docker_log = tmp_path / "docker-lifecycle.log"
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(install_root),
        "PANDARY_CONFIG_DIR": str(config_dir),
        "PANDARY_DATA_DIR": str(data_dir),
        "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        "PANDARY_CONTROL_LINK": str(tmp_path / "pandaryctl-link"),
        "PANDARYCTL_LOCK_FILE": str(tmp_path / "pandaryctl.lock"),
        "PANDARY_COMPOSE_PROJECT": "pandary-unit",
        "PANDARY_TEST_CA": str(ca_certificate),
        "PANDARY_TEST_CURL_COUNT": str(tmp_path / "curl-count"),
        "PANDARY_TEST_DOCKER_LOG": str(docker_log),
    }
    completed = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            digest,
        ],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )

    identity_path = data_dir / "media" / ".pandary-instance-id"
    identity = identity_path.read_text(encoding="ascii").strip()
    assert re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", identity)
    assert identity_path.stat().st_mode & 0o777 == 0o644
    origin = f"https://pandary-{identity.replace('-', '')}.local"
    runtime = (config_dir / "runtime.env").read_text(encoding="utf-8")
    assert f"PANDARY_PUBLIC_ORIGIN={origin}" in runtime
    assert f"PANDARY_DISCOVERY_ORIGIN={origin}" in runtime
    assert "PANDARY_HTTP_BIND=0.0.0.0:80" in runtime
    assert "PANDARY_HTTPS_BIND=0.0.0.0:443" in runtime
    assert origin in completed.stdout
    assert (tmp_path / "curl-count").read_text(encoding="ascii").strip() == "3"
    descriptor_path = config_dir / "secrets" / "bootstrap_token"
    descriptor_bytes = descriptor_path.read_bytes()
    descriptor = json.loads(descriptor_bytes)
    assert set(descriptor) == {
        "schemaVersion",
        "token",
        "issuedAt",
        "expiresAt",
        "installationId",
        "canonicalOrigin",
        "revokedAt",
    }
    assert descriptor["schemaVersion"] == 1
    assert re.fullmatch(r"[0-9a-f]{64}", descriptor["token"])
    assert descriptor["issuedAt"].endswith("Z")
    assert descriptor["expiresAt"].endswith("Z")
    issued_at = datetime.fromisoformat(descriptor["issuedAt"].replace("Z", "+00:00"))
    expires_at = datetime.fromisoformat(descriptor["expiresAt"].replace("Z", "+00:00"))
    assert expires_at - issued_at == timedelta(hours=24)
    assert descriptor["installationId"] == identity
    assert descriptor["canonicalOrigin"] == origin
    assert descriptor["revokedAt"] is None
    assert descriptor_path.stat().st_mode & 0o777 == 0o600
    receipt_path = config_dir / "onboarding-receipt"
    receipt = receipt_path.read_text(encoding="utf-8")
    assert receipt_path.stat().st_mode & 0o777 == 0o600
    assert f"Server: {origin}" in receipt
    assert f"Installation ID: {identity}" in receipt
    assert f"Expires at: {descriptor['expiresAt']}" in receipt
    assert f"Setup code: {descriptor['token']}" in receipt
    assert descriptor["token"] not in completed.stdout
    assert descriptor["token"] not in runtime
    initial_status_path = tmp_path / "initial-auth-status.json"
    initial_status_path.write_text(
        json.dumps(
            {
                "bootstrapped": False,
                "bootstrap_token_required": True,
                "bootstrap_available": True,
                "bootstrap_state": "available",
                "expires_at": descriptor["expiresAt"],
                "installation_id": identity,
                "canonical_origin": origin,
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    environment["PANDARY_TEST_AUTH_STATUS"] = str(initial_status_path)
    pairing = json.loads((config_dir / "pairing.json").read_text(encoding="utf-8"))
    assert pairing["origin"] == origin
    assert pairing["instanceId"] == identity
    assert re.fullmatch(r"[0-9a-f]{64}", pairing["certificateAuthority"]["sha256"])
    local_pairing_text = (config_dir / "pandary-pairing.txt").read_text(encoding="utf-8")
    public_pairing_text = (config_dir / "public" / "pandary-pairing.txt").read_text(
        encoding="utf-8"
    )
    assert local_pairing_text.startswith("pandary://pair/")
    assert public_pairing_text == local_pairing_text
    assert descriptor["token"] not in local_pairing_text
    assert descriptor["token"] not in public_pairing_text
    assert descriptor["token"] not in json.dumps(pairing)
    assert sorted(path.name for path in (config_dir / "public").iterdir()) == [
        "pandary-pairing.txt"
    ]
    assert f"{origin}/setup" in completed.stdout
    assert f"{origin}/help" in completed.stdout
    caddyfile = (config_dir / "Caddyfile").read_text(encoding="utf-8")
    assert f"pandary-{identity.replace('-', '')}.local" in caddyfile
    assert "{{SITE_ADDRESS}}" not in caddyfile

    # Pre-R1 backups have no public pairing directory. The current controller
    # must migrate that absence before starting edge, including during repair or
    # the automatic restore path after a failed upgrade.
    shutil.rmtree(config_dir / "public")
    receipt_path.unlink()
    # Bind keys appeared after the first production runtime files. Repair must
    # safely migrate that exact legacy form to the historical all-interface
    # 80/443 bindings before it invokes Compose.
    legacy_runtime_without_binds = (
        "\n".join(
            line
            for line in runtime.splitlines()
            if not line.startswith("PANDARY_HTTP_BIND=")
            and not line.startswith("PANDARY_HTTPS_BIND=")
        )
        + "\n"
    )
    (config_dir / "runtime.env").write_text(legacy_runtime_without_binds, encoding="utf-8")
    (config_dir / "runtime.env").chmod(0o600)
    docker_log.write_text("", encoding="utf-8")
    missing_bind_status = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "status"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert missing_bind_status.stderr == ""
    missing_bind_calls = docker_log.read_text(encoding="utf-8")
    assert "https=<0.0.0.0:443> http=<0.0.0.0:80>" in missing_bind_calls
    assert "PANDARY_HTTP_BIND=" not in (config_dir / "runtime.env").read_text(encoding="utf-8")

    legacy_runtime_with_bare_binds = runtime.replace(
        "PANDARY_HTTP_BIND=0.0.0.0:80", "PANDARY_HTTP_BIND=0.0.0.0"
    ).replace("PANDARY_HTTPS_BIND=0.0.0.0:443", "PANDARY_HTTPS_BIND=0.0.0.0")
    (config_dir / "runtime.env").write_text(legacy_runtime_with_bare_binds, encoding="utf-8")
    (config_dir / "runtime.env").chmod(0o600)
    docker_log.write_text("", encoding="utf-8")
    bare_bind_status = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "status"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert bare_bind_status.stderr == ""
    assert "https=<0.0.0.0:443> http=<0.0.0.0:80>" in docker_log.read_text(encoding="utf-8")

    docker_log.write_text("", encoding="utf-8")
    repaired = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "repair"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert "repair completed" in repaired.stdout
    migrated_runtime = (config_dir / "runtime.env").read_text(encoding="utf-8")
    assert "PANDARY_HTTP_BIND=0.0.0.0:80" in migrated_runtime
    assert "PANDARY_HTTPS_BIND=0.0.0.0:443" in migrated_runtime
    assert descriptor_path.read_bytes() == descriptor_bytes
    assert receipt_path.read_text(encoding="utf-8") == receipt
    repair_force_recreates = [
        line
        for line in docker_log.read_text(encoding="utf-8").splitlines()
        if "--force-recreate" in line
    ]
    assert repair_force_recreates and all(line.endswith("api") for line in repair_force_recreates)
    restored_public_pairing = config_dir / "public" / "pandary-pairing.txt"
    assert restored_public_pairing.read_text(encoding="utf-8") == local_pairing_text
    assert (config_dir / "public").stat().st_mode & 0o777 == 0o755

    # The lifecycle commands must use only the local API process.  This Docker
    # shim models the non-secret status response from that exact container and
    # records every Compose invocation without starting any real service.
    (shims / "docker").write_text(
        """#!/bin/sh
printf 'https=<%s> http=<%s> %s\\n' \\
  "${PANDARY_HTTPS_BIND-}" "${PANDARY_HTTP_BIND-}" "$*" >>"$PANDARY_TEST_DOCKER_LOG"
case " $* " in
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
  *" ps --status running -q api "*)
    if [ -f "$PANDARY_TEST_API_RUNNING" ] && [ "$(cat "$PANDARY_TEST_API_RUNNING")" = "1" ]; then
      printf '%s\\n' api-unit
    fi
    ;;
  *" stop -t 120 api "*)
    printf '0\\n' >"$PANDARY_TEST_API_RUNNING"
    ;;
  *" up -d --no-build --no-deps --force-recreate --wait api "*)
    [ "${PANDARY_TEST_RECREATE_FAIL:-0}" = "0" ] || exit 1
    cp "$PANDARY_TEST_DESCRIPTOR" "$PANDARY_TEST_API_MATERIAL"
    printf '1\\n' >"$PANDARY_TEST_API_RUNNING"
    ;;
  *" up -d --no-build --wait api "*)
    cp "$PANDARY_TEST_DESCRIPTOR" "$PANDARY_TEST_API_MATERIAL"
    printf '1\\n' >"$PANDARY_TEST_API_RUNNING"
    ;;
  *" exec "*)
    [ "$(cat "$PANDARY_TEST_API_RUNNING")" = "1" ] || exit 1
    python3 - "$PANDARY_TEST_API_MATERIAL" "$PANDARY_TEST_IDENTITY" \\
      "$PANDARY_TEST_ORIGIN" "${PANDARY_TEST_BOOTSTRAPPED:-0}" \\
      "${PANDARY_TEST_LEGACY_STATE:-available}" <<'PY'
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

path, fallback_identity, fallback_origin, bootstrapped, legacy_state = sys.argv[1:]
try:
    descriptor = json.loads(Path(path).read_text(encoding="utf-8"))
except Exception:
    descriptor = None
if descriptor is None:
    expires_at = (
        (datetime.now(UTC) + timedelta(hours=24))
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    installation_id = fallback_identity
    origin = fallback_origin
    state = legacy_state
else:
    expires_at = descriptor["expiresAt"]
    installation_id = descriptor["installationId"]
    origin = descriptor["canonicalOrigin"]
    if descriptor["revokedAt"] is not None:
        state = "revoked"
    else:
        state = "available"
if bootstrapped == "1":
    state = "bootstrapped"
    expires_at = None
payload = {
    "bootstrapped": state == "bootstrapped",
    "bootstrap_token_required": state != "bootstrapped",
    "bootstrap_available": state == "available",
    "bootstrap_state": state,
    "expires_at": expires_at,
    "installation_id": installation_id,
    "canonical_origin": origin,
}
print(json.dumps(payload, separators=(",", ":")))
PY
    ;;
  *" cp edge:/data/caddy/pki/authorities/local/root.crt "*)
    target=""
    for argument do target="$argument"; done
    cp "$PANDARY_TEST_CA" "$target"
    ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    (shims / "docker").chmod(0o755)
    api_material = tmp_path / "api-loaded-bootstrap-material"
    api_running = tmp_path / "api-running"
    api_material.write_bytes(descriptor_path.read_bytes())
    api_running.write_text("1\n", encoding="ascii")
    environment |= {
        "PANDARY_TEST_DOCKER_LOG": str(docker_log),
        "PANDARY_TEST_DESCRIPTOR": str(descriptor_path),
        "PANDARY_TEST_API_MATERIAL": str(api_material),
        "PANDARY_TEST_API_RUNNING": str(api_running),
        "PANDARY_TEST_IDENTITY": identity,
        "PANDARY_TEST_ORIGIN": origin,
        "PANDARY_TEST_BOOTSTRAPPED": "0",
        "PANDARY_TEST_LEGACY_STATE": "available",
    }

    def assert_api_stop_precedes_force_recreate() -> None:
        lines = docker_log.read_text(encoding="utf-8").splitlines()
        stops = [index for index, line in enumerate(lines) if "stop -t 120 api" in line]
        recreates = [
            index
            for index, line in enumerate(lines)
            if "--no-deps --force-recreate --wait api" in line
        ]
        lifecycle_lines = [
            line for line in lines if "stop -t 120" in line or "--force-recreate" in line
        ]
        assert stops and recreates and min(stops) < min(recreates)
        assert lifecycle_lines and all(line.endswith("api") for line in lifecycle_lines)

    docker_log.write_text("", encoding="utf-8")
    bootstrap_status = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-status"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert "state=available" in bootstrap_status.stdout
    assert descriptor["token"] not in bootstrap_status.stdout
    assert descriptor["token"] not in bootstrap_status.stderr

    reissue_before = descriptor_path.read_bytes()
    docker_log.write_text("", encoding="utf-8")
    reissued = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-reissue"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    reissued_descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    assert descriptor_path.read_bytes() != reissue_before
    assert reissued_descriptor["token"] != descriptor["token"]
    assert reissued_descriptor["revokedAt"] is None
    assert reissued_descriptor["token"] not in reissued.stdout
    assert reissued_descriptor["token"] not in reissued.stderr
    reissue_log = docker_log.read_text(encoding="utf-8")
    assert "up -d --no-build --no-deps --force-recreate --wait api" in reissue_log
    assert "worker" not in reissue_log
    assert_api_stop_precedes_force_recreate()

    interrupted_before = descriptor_path.read_bytes()
    interrupted_loaded = api_material.read_bytes()
    environment["PANDARY_TEST_RECREATE_FAIL"] = "1"
    docker_log.write_text("", encoding="utf-8")
    interrupted_reissue = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-reissue"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert interrupted_reissue.returncode != 0
    assert descriptor_path.read_bytes() != interrupted_before
    assert api_material.read_bytes() == interrupted_loaded
    assert api_running.read_text(encoding="ascii").strip() == "0"
    assert_api_stop_precedes_force_recreate()
    unavailable_after_interruption = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-status"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert unavailable_after_interruption.returncode != 0
    assert reissued_descriptor["token"] not in (
        interrupted_reissue.stdout
        + interrupted_reissue.stderr
        + unavailable_after_interruption.stdout
        + unavailable_after_interruption.stderr
    )
    environment["PANDARY_TEST_RECREATE_FAIL"] = "0"
    docker_log.write_text("", encoding="utf-8")
    recovered_after_interruption = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "repair"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    reissued_descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    assert api_material.read_bytes() == descriptor_path.read_bytes()
    assert api_running.read_text(encoding="ascii").strip() == "1"
    assert f"Setup code: {reissued_descriptor['token']}" in receipt_path.read_text(encoding="utf-8")
    assert reissued_descriptor["token"] not in (
        recovered_after_interruption.stdout + recovered_after_interruption.stderr
    )

    environment["PANDARY_TEST_BOOTSTRAPPED"] = "1"
    bootstrapped_status = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-status"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert "state=bootstrapped expires_at=none" in bootstrapped_status.stdout
    assert reissued_descriptor["token"] not in bootstrapped_status.stdout
    dry_refusal_host = descriptor_path.read_bytes()
    dry_refusal_loaded = api_material.read_bytes()
    docker_log.write_text("", encoding="utf-8")
    dry_refused = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-reissue", "--dry-run"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert dry_refused.returncode != 0
    assert descriptor_path.read_bytes() == dry_refusal_host
    assert api_material.read_bytes() == dry_refusal_loaded
    assert api_running.read_text(encoding="ascii").strip() == "1"
    assert "stop -t 120 api" not in docker_log.read_text(encoding="utf-8")
    assert "force-recreate" not in docker_log.read_text(encoding="utf-8")
    assert reissued_descriptor["token"] not in dry_refused.stdout + dry_refused.stderr
    docker_log.write_text("", encoding="utf-8")
    refused = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-reissue"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert refused.returncode != 0
    assert (
        descriptor_path.read_text(encoding="utf-8")
        == json.dumps(reissued_descriptor, separators=(",", ":")) + "\n"
    )
    assert reissued_descriptor["token"] not in refused.stdout + refused.stderr
    assert "force-recreate" not in docker_log.read_text(encoding="utf-8")

    docker_log.write_text("", encoding="utf-8")
    revoked = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-revoke"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    revoked_bytes = descriptor_path.read_bytes()
    revoked_descriptor = json.loads(revoked_bytes)
    assert revoked_descriptor["revokedAt"] is not None
    assert not receipt_path.exists()
    assert revoked_descriptor["token"] not in revoked.stdout + revoked.stderr
    assert "up -d --no-build --no-deps --force-recreate --wait api" in docker_log.read_text(
        encoding="utf-8"
    )
    assert_api_stop_precedes_force_recreate()

    environment["PANDARY_TEST_BOOTSTRAPPED"] = "0"
    docker_log.write_text("", encoding="utf-8")
    subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-revoke"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert descriptor_path.read_bytes() == revoked_bytes
    assert not receipt_path.exists()
    assert "up -d --no-build --no-deps --force-recreate --wait api" in docker_log.read_text(
        encoding="utf-8"
    )
    assert_api_stop_precedes_force_recreate()

    malformed = "{not valid JSON\n"
    descriptor_path.write_text(malformed, encoding="utf-8")
    malformed_result = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-status"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert malformed_result.returncode != 0
    assert revoked_descriptor["token"] not in malformed_result.stdout + malformed_result.stderr

    binding_failure = dict(revoked_descriptor)
    binding_failure["canonicalOrigin"] = "https://wrong.example.test"
    descriptor_path.write_text(
        json.dumps(binding_failure, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    binding_result = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-status"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert binding_result.returncode != 0
    assert revoked_descriptor["token"] not in binding_result.stdout + binding_result.stderr

    descriptor_path.write_bytes(revoked_bytes)
    before_dry_run = descriptor_path.read_bytes()
    dry_reissue = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-reissue", "--dry-run"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert descriptor_path.read_bytes() == before_dry_run
    assert not receipt_path.exists()
    assert revoked_descriptor["token"] not in dry_reissue.stdout + dry_reissue.stderr

    legacy_token = "a" * 64
    descriptor_path.write_text(legacy_token + "\n", encoding="ascii")
    docker_log.write_text("", encoding="utf-8")
    migrated = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "repair"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    migrated_descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    assert migrated_descriptor["token"] != legacy_token
    assert re.fullmatch(r"[0-9a-f]{64}", migrated_descriptor["token"])
    assert migrated_descriptor["revokedAt"] is None
    assert f"Setup code: {migrated_descriptor['token']}" in receipt_path.read_text(encoding="utf-8")
    migration_force_recreates = [
        line
        for line in docker_log.read_text(encoding="utf-8").splitlines()
        if "--force-recreate" in line
    ]
    assert migration_force_recreates and all(
        line.endswith("api") for line in migration_force_recreates
    )
    assert_api_stop_precedes_force_recreate()
    assert migrated_descriptor["token"] not in migrated.stdout + migrated.stderr

    legacy_bootstrapped_token = "b" * 64
    descriptor_path.write_text(legacy_bootstrapped_token + "\n", encoding="ascii")
    environment["PANDARY_TEST_BOOTSTRAPPED"] = "1"
    docker_log.write_text("", encoding="utf-8")
    bootstrapped_migration = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "repair"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    bootstrapped_descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
    assert bootstrapped_descriptor["token"] != legacy_bootstrapped_token
    assert bootstrapped_descriptor["revokedAt"] is not None
    assert not receipt_path.exists()
    bootstrapped_force_recreates = [
        line
        for line in docker_log.read_text(encoding="utf-8").splitlines()
        if "--force-recreate" in line
    ]
    assert bootstrapped_force_recreates and all(
        line.endswith("api") for line in bootstrapped_force_recreates
    )
    assert_api_stop_precedes_force_recreate()
    assert bootstrapped_descriptor["token"] not in (
        bootstrapped_migration.stdout + bootstrapped_migration.stderr
    )

    environment["PANDARY_TEST_BOOTSTRAPPED"] = "0"
    for legacy_state, legacy_token in (("expired", "c" * 64), ("revoked", "d" * 64)):
        environment["PANDARY_TEST_LEGACY_STATE"] = legacy_state
        descriptor_path.write_text(legacy_token + "\n", encoding="ascii")
        receipt_path.write_text("stale protected receipt\n", encoding="utf-8")
        receipt_path.chmod(0o600)
        docker_log.write_text("", encoding="utf-8")
        terminal_migration = subprocess.run(
            ["bash", str(PRODUCTION / "pandaryctl"), "repair"],
            check=True,
            capture_output=True,
            text=True,
            env=environment,
        )
        terminal_descriptor = json.loads(descriptor_path.read_text(encoding="utf-8"))
        assert terminal_descriptor["token"] != legacy_token
        assert terminal_descriptor["revokedAt"] is not None
        assert not receipt_path.exists()
        terminal_force_recreates = [
            line
            for line in docker_log.read_text(encoding="utf-8").splitlines()
            if "--force-recreate" in line
        ]
        assert terminal_force_recreates and all(
            line.endswith("api") for line in terminal_force_recreates
        )
        assert_api_stop_precedes_force_recreate()
        terminal_status = subprocess.run(
            ["bash", str(PRODUCTION / "pandaryctl"), "bootstrap-status"],
            check=True,
            capture_output=True,
            text=True,
            env=environment,
        )
        assert "state=revoked" in terminal_status.stdout
        assert terminal_descriptor["token"] not in (
            terminal_migration.stdout
            + terminal_migration.stderr
            + terminal_status.stdout
            + terminal_status.stderr
        )
    environment["PANDARY_TEST_LEGACY_STATE"] = "available"


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
@pytest.mark.parametrize(
    ("mode", "origin"),
    (("public", "https://pandary.example.test"), ("http", "http://pandary.example.test")),
)
def test_noninternal_install_persists_identity_and_bound_bootstrap_descriptor(
    tmp_path: Path, mode: str, origin: str
) -> None:
    manifest = tmp_path / "pandary-release-v0.2.0-alpha.1.manifest.json"
    payload = {
        "schemaVersion": 1,
        "releaseVersion": "v0.2.0-alpha.1",
        "platforms": ["linux/amd64"],
        "provenance": {"repository": "lukaszliniewicz/pandary"},
        "images": {
            name: f"example.invalid/pandary-{name}@sha256:{index * 64}"
            for index, name in zip(
                "abcde", ("api", "web", "postgres", "caddy", "valkey"), strict=True
            )
        },
    }
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    checksums = tmp_path / "pandary-release-v0.2.0-alpha.1.SHA256SUMS"
    checksums.write_text(f"{digest}  {manifest.name}\n", encoding="utf-8")
    (tmp_path / f"{manifest.name}.bundle").write_text("fake", encoding="utf-8")
    (tmp_path / f"{checksums.name}.bundle").write_text("fake", encoding="utf-8")

    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "cosign").write_text(
        "#!/bin/sh\nprintf '%s\\n' '{\"gitVersion\":\"v3.1.3\"}'\n",
        encoding="utf-8",
    )
    (shims / "docker").write_text(
        """#!/bin/sh
case " $* " in
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    for name in ("curl", "ss"):
        (shims / name).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (shims / "stat").write_text(
        """#!/bin/sh
if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then
  mode="$(/usr/bin/stat -c %a "$3")"
  printf '0:%s\\n' "$mode"
else
  exec /usr/bin/stat "$@"
fi
""",
        encoding="utf-8",
    )
    for shim in shims.iterdir():
        shim.chmod(0o755)

    config_dir = tmp_path / "etc"
    data_dir = tmp_path / "data"
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(tmp_path / "opt"),
        "PANDARY_CONFIG_DIR": str(config_dir),
        "PANDARY_DATA_DIR": str(data_dir),
        "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        "PANDARY_CONTROL_LINK": str(tmp_path / "pandaryctl-link"),
        "PANDARYCTL_LOCK_FILE": str(tmp_path / "pandaryctl.lock"),
        "PANDARY_COMPOSE_PROJECT": "pandary-unit",
    }
    subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            digest,
            "--tls-mode",
            mode,
            "--public-origin",
            origin,
        ],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )

    identity = (data_dir / "media" / ".pandary-instance-id").read_text(encoding="ascii").strip()
    descriptor = json.loads(
        (config_dir / "secrets" / "bootstrap_token").read_text(encoding="utf-8")
    )
    assert re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", identity)
    assert descriptor["installationId"] == identity
    assert descriptor["canonicalOrigin"] == origin
    assert (config_dir / "onboarding-receipt").stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
@pytest.mark.parametrize(
    (
        "mode",
        "origin",
        "requested_https_bind",
        "requested_http_bind",
        "expected_https_bind",
        "expected_http_bind",
        "expected_probe_address",
    ),
    (
        (
            "internal",
            "https://pandary.example.test:18493",
            "127.0.0.1:18493",
            "127.0.0.1:18080",
            "127.0.0.1:18493",
            "127.0.0.1:18080",
            "127.0.0.1",
        ),
        (
            "http",
            "http://pandary.example.test:18080",
            "127.0.0.1:18443",
            "127.0.0.1:18080",
            "127.0.0.1:18443",
            "127.0.0.1:18080",
            "127.0.0.1",
        ),
        (
            "internal",
            "https://pandary.example.test:18493",
            None,
            "127.0.0.1:18080",
            "0.0.0.0:18493",
            "127.0.0.1:18080",
            "127.0.0.1",
        ),
        (
            "internal",
            "https://pandary.example.test:18493",
            "[::1]:18493",
            "127.0.0.1:18080",
            "[::1]:18493",
            "127.0.0.1:18080",
            "[::1]",
        ),
    ),
)
def test_nondefault_origin_port_persists_exact_bindings_and_ignores_later_ambient_overrides(
    tmp_path: Path,
    mode: str,
    origin: str,
    requested_https_bind: str | None,
    requested_http_bind: str | None,
    expected_https_bind: str,
    expected_http_bind: str,
    expected_probe_address: str,
) -> None:
    """Exercise high-port host publishing without a real Docker daemon."""

    manifest = tmp_path / "pandary-release-v0.2.0-alpha.1.manifest.json"
    payload = {
        "schemaVersion": 1,
        "releaseVersion": "v0.2.0-alpha.1",
        "platforms": ["linux/amd64"],
        "provenance": {"repository": "lukaszliniewicz/pandary"},
        "images": {
            name: f"example.invalid/pandary-{name}@sha256:{index * 64}"
            for index, name in zip(
                "abcde", ("api", "web", "postgres", "caddy", "valkey"), strict=True
            )
        },
    }
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    checksums = tmp_path / "pandary-release-v0.2.0-alpha.1.SHA256SUMS"
    checksums.write_text(f"{digest}  {manifest.name}\n", encoding="utf-8")
    (tmp_path / f"{manifest.name}.bundle").write_text("fake", encoding="utf-8")
    (tmp_path / f"{checksums.name}.bundle").write_text("fake", encoding="utf-8")

    ca_certificate = tmp_path / "test-root.crt"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(tmp_path / "test-root.key"),
            "-out",
            str(ca_certificate),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=Pandary high-port distribution test CA",
        ],
        check=True,
        capture_output=True,
    )

    shims = tmp_path / "bin"
    shims.mkdir()
    (shims / "cosign").write_text(
        '#!/bin/sh\nif [ "$1" = version ]; then printf \'%s\\n\' \'{"gitVersion":"v3.1.3"}\'; fi\n',
        encoding="utf-8",
    )
    (shims / "docker").write_text(
        """#!/bin/sh
if [ -n "${PANDARY_TEST_DOCKER_LOG:-}" ]; then
  printf 'https=<%s> http=<%s> %s\\n' \\
    "${PANDARY_HTTPS_BIND-}" "${PANDARY_HTTP_BIND-}" "$*" >>"$PANDARY_TEST_DOCKER_LOG"
fi
case " $* " in
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
  *" ps --status running -q api "*)
    printf '%s\\n' api-unit
    ;;
  *" exec "*)
    cat "$PANDARY_TEST_AUTH_STATUS"
    ;;
  *" cp edge:/data/caddy/pki/authorities/local/root.crt "*)
    target=""
    for argument do target="$argument"; done
    cp "$PANDARY_TEST_CA" "$target"
    ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    (shims / "curl").write_text(
        '#!/bin/sh\nprintf \'%s\\n\' "$*" >>"$PANDARY_TEST_CURL_LOG"\nexit 0\n',
        encoding="utf-8",
    )
    (shims / "ss").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (shims / "stat").write_text(
        """#!/bin/sh
if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then
  mode="$(/usr/bin/stat -c %a "$3")"
  printf '0:%s\\n' "$mode"
else
  exec /usr/bin/stat "$@"
fi
""",
        encoding="utf-8",
    )
    for shim in shims.iterdir():
        shim.chmod(0o755)

    config_dir = tmp_path / "etc"
    data_dir = tmp_path / "data"
    docker_log = tmp_path / "docker.log"
    curl_log = tmp_path / "curl.log"
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(tmp_path / "opt"),
        "PANDARY_CONFIG_DIR": str(config_dir),
        "PANDARY_DATA_DIR": str(data_dir),
        "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        "PANDARY_CONTROL_LINK": str(tmp_path / "pandaryctl-link"),
        "PANDARYCTL_LOCK_FILE": str(tmp_path / "pandaryctl.lock"),
        "PANDARY_COMPOSE_PROJECT": "pandary-unit",
        "PANDARY_TEST_CA": str(ca_certificate),
        "PANDARY_TEST_DOCKER_LOG": str(docker_log),
        "PANDARY_TEST_CURL_LOG": str(curl_log),
    }
    if requested_https_bind is not None:
        environment["PANDARY_HTTPS_BIND"] = requested_https_bind
    if requested_http_bind is not None:
        environment["PANDARY_HTTP_BIND"] = requested_http_bind
    installed = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            digest,
            "--tls-mode",
            mode,
            "--public-origin",
            origin,
            "--disable-discovery",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )

    runtime_values = dict(
        line.split("=", 1)
        for line in (config_dir / "runtime.env").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    )
    descriptor = json.loads(
        (config_dir / "secrets" / "bootstrap_token").read_text(encoding="utf-8")
    )
    assert runtime_values["PANDARY_PUBLIC_ORIGIN"] == origin
    assert runtime_values["PANDARY_DISCOVERY_ORIGIN"] == origin
    assert runtime_values["PANDARY_DISCOVERY_PORT"] == origin.rsplit(":", 1)[1]
    assert runtime_values["PANDARY_DISCOVERY_SCHEME"] == origin.split(":", 1)[0]
    assert runtime_values["PANDARY_HTTPS_BIND"] == expected_https_bind
    assert runtime_values["PANDARY_HTTP_BIND"] == expected_http_bind
    assert descriptor["canonicalOrigin"] == origin
    assert descriptor["token"] not in installed.stdout + installed.stderr

    caddyfile = (config_dir / "Caddyfile").read_text(encoding="utf-8")
    assert "pandary.example.test" in caddyfile
    assert origin not in caddyfile
    assert ":18493" not in caddyfile
    assert ":18080" not in caddyfile
    assert (
        f"--resolve pandary.example.test:{origin.rsplit(':', 1)[1]}:{expected_probe_address}"
        in curl_log.read_text(encoding="utf-8")
    )
    if mode == "internal":
        pairing = json.loads((config_dir / "pairing.json").read_text(encoding="utf-8"))
        assert pairing["origin"] == origin

    runtime_path = config_dir / "runtime.env"
    pristine_runtime = runtime_path.read_text(encoding="utf-8")
    for key, tampered_value, message in (
        (
            "PANDARY_DISCOVERY_PORT",
            "9",
            "runtime discovery port does not match the canonical origin",
        ),
        (
            "PANDARY_DISCOVERY_SCHEME",
            "https" if mode == "http" else "http",
            "runtime discovery scheme does not match the canonical origin",
        ),
    ):
        runtime_path.write_text(
            pristine_runtime.replace(f"{key}={runtime_values[key]}", f"{key}={tampered_value}"),
            encoding="utf-8",
        )
        runtime_path.chmod(0o600)
        docker_log.write_text("", encoding="utf-8")
        rejected = subprocess.run(
            ["bash", str(PRODUCTION / "pandaryctl"), "status"],
            capture_output=True,
            text=True,
            env=environment,
        )
        assert rejected.returncode != 0
        assert message in rejected.stderr
        assert docker_log.read_text(encoding="utf-8") == ""
    runtime_path.write_text(pristine_runtime, encoding="utf-8")
    runtime_path.chmod(0o600)

    status_path = tmp_path / "auth-status.json"
    status_path.write_text(
        json.dumps(
            {
                "bootstrapped": False,
                "bootstrap_token_required": True,
                "bootstrap_available": True,
                "bootstrap_state": "available",
                "expires_at": descriptor["expiresAt"],
                "installation_id": descriptor["installationId"],
                "canonical_origin": origin,
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    docker_log.write_text("", encoding="utf-8")
    repaired_environment = environment | {
        "PANDARY_HTTPS_BIND": "0.0.0.0:19999",
        "PANDARY_HTTP_BIND": "0.0.0.0:19998",
        "PANDARY_TEST_AUTH_STATUS": str(status_path),
    }
    repaired = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "repair", "--disable-discovery"],
        check=True,
        capture_output=True,
        text=True,
        env=repaired_environment,
    )
    repaired_runtime = (config_dir / "runtime.env").read_text(encoding="utf-8")
    assert f"PANDARY_HTTPS_BIND={expected_https_bind}" in repaired_runtime
    assert f"PANDARY_HTTP_BIND={expected_http_bind}" in repaired_runtime
    compose_calls = docker_log.read_text(encoding="utf-8")
    assert f"--env-file {config_dir / 'runtime.env'}" in compose_calls
    assert f"https=<{expected_https_bind}> http=<{expected_http_bind}>" in compose_calls
    assert descriptor["token"] not in repaired.stdout + repaired.stderr + compose_calls


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
@pytest.mark.parametrize(
    ("mode", "origin", "https_bind", "message"),
    (
        (
            "public",
            "https://pandary.example.test:18493",
            None,
            "custom public-origin ports are not supported for public ACME TLS",
        ),
        (
            "internal",
            "https://pandary.example.test:18493",
            "127.0.0.1:443",
            "active edge host binding must publish the exact public-origin port",
        ),
        (
            "internal",
            "https://pandary.example.test:18493",
            "127.0.0.1:${UNSAFE}",
            "edge host binding must be IP-address[:port] syntax",
        ),
    ),
)
def test_nondefault_origin_port_rejects_unsupported_or_unsafe_edge_configuration_before_writes(
    tmp_path: Path, mode: str, origin: str, https_bind: str | None, message: str
) -> None:
    environment = os.environ | {
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(tmp_path / "opt"),
        "PANDARY_CONFIG_DIR": str(tmp_path / "etc"),
        "PANDARY_DATA_DIR": str(tmp_path / "data"),
        "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        "PANDARY_CONTROL_LINK": str(tmp_path / "pandaryctl-link"),
        "PANDARYCTL_LOCK_FILE": str(tmp_path / "pandaryctl.lock"),
    }
    if https_bind is not None:
        environment["PANDARY_HTTPS_BIND"] = https_bind
    completed = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--tls-mode",
            mode,
            "--public-origin",
            origin,
        ],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode != 0
    assert message in completed.stderr
    assert not (tmp_path / "opt").exists()
    assert not (tmp_path / "etc").exists()
    assert not (tmp_path / "data").exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
@pytest.mark.parametrize("mode", ("public", "http"))
def test_install_requires_explicit_origin_outside_internal_mode(tmp_path: Path, mode: str) -> None:
    shims = tmp_path / "bin"
    shims.mkdir()
    for name in ("docker", "cosign"):
        shim = shims / name
        output = "printf '%s\\n' '{\"gitVersion\":\"v3.1.3\"}'\\n" if name == "cosign" else ""
        shim.write_text(f"#!/bin/sh\\n{output}exit 0\\n", encoding="utf-8")
        shim.chmod(0o755)
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(tmp_path / "opt"),
        "PANDARY_CONFIG_DIR": str(tmp_path / "etc"),
        "PANDARY_DATA_DIR": str(tmp_path / "data"),
        "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        "PANDARYCTL_LOCK_FILE": "/dev/null",
        "PANDARY_COMPOSE_PROJECT": "pandary-unit",
    }
    completed = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "install", "--tls-mode", mode],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode != 0
    assert "--public-origin is required when --tls-mode is public or http" in completed.stderr
    assert not (tmp_path / "opt").exists()
    assert not (tmp_path / "etc").exists()
    assert not (tmp_path / "data").exists()


def _write_external_test_manifest(tmp_path: Path) -> tuple[Path, str]:
    manifest = tmp_path / "pandary-release-v0.2.0-alpha.1.manifest.json"
    payload = {
        "schemaVersion": 1,
        "releaseVersion": "v0.2.0-alpha.1",
        "platforms": ["linux/amd64"],
        "provenance": {"repository": "lukaszliniewicz/pandary"},
        "images": {
            name: f"example.invalid/pandary-{name}@sha256:{index * 64}"
            for index, name in zip(
                "abcde", ("api", "web", "postgres", "caddy", "valkey"), strict=True
            )
        },
    }
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    checksums = tmp_path / "pandary-release-v0.2.0-alpha.1.SHA256SUMS"
    checksums.write_text(f"{digest}  {manifest.name}\n", encoding="utf-8")
    (tmp_path / f"{manifest.name}.bundle").write_text("fake", encoding="utf-8")
    (tmp_path / f"{checksums.name}.bundle").write_text("fake", encoding="utf-8")
    return manifest, digest


def _external_test_environment(tmp_path: Path, shims: Path) -> dict[str, str]:
    return os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(tmp_path / "opt"),
        "PANDARY_CONFIG_DIR": str(tmp_path / "etc"),
        "PANDARY_DATA_DIR": str(tmp_path / "data"),
        "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        "PANDARY_CONTROL_LINK": str(tmp_path / "pandaryctl-link"),
        "PANDARYCTL_LOCK_FILE": str(tmp_path / "pandaryctl.lock"),
        "PANDARY_COMPOSE_PROJECT": "pandary-external-unit",
    }


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
@pytest.mark.parametrize(
    ("origin", "http_bind", "https_bind", "message"),
    (
        ("http://pandary.example.test", None, None, "invalid public origin"),
        ("https://127.0.0.1", None, None, "invalid public origin"),
        ("https://pandary.example.test:8443", None, None, "invalid public origin"),
        ("https://pandary.example.test/", None, None, "invalid public origin"),
        ("https://pandary.example.test?setup=1", None, None, "invalid public origin"),
        (
            "https://pandary.example.test",
            "0.0.0.0:18095",
            None,
            "invalid external edge host binding",
        ),
        ("https://pandary.example.test", "127.0.0.1", None, "invalid external edge host binding"),
        (
            "https://pandary.example.test",
            "127.0.0.1:18495",
            None,
            "invalid external edge host binding",
        ),
    ),
)
def test_external_mode_rejects_unsafe_origin_or_bind_before_writes_or_docker(
    tmp_path: Path, origin: str, http_bind: str | None, https_bind: str | None, message: str
) -> None:
    shims = tmp_path / "bin"
    shims.mkdir()
    docker_log = tmp_path / "docker.log"
    (shims / "docker").write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >>"$PANDARY_TEST_DOCKER_LOG"\nexit 97\n',
        encoding="utf-8",
    )
    (shims / "cosign").write_text("#!/bin/sh\nexit 97\n", encoding="utf-8")
    for shim in shims.iterdir():
        shim.chmod(0o755)
    environment = _external_test_environment(tmp_path, shims) | {
        "PANDARY_TEST_DOCKER_LOG": str(docker_log),
    }
    if http_bind is not None:
        environment["PANDARY_HTTP_BIND"] = http_bind
    if https_bind is not None:
        environment["PANDARY_HTTPS_BIND"] = https_bind

    rejected = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--tls-mode",
            "external",
            "--public-origin",
            origin,
        ],
        capture_output=True,
        text=True,
        env=environment,
    )

    assert rejected.returncode != 0
    assert message in rejected.stderr
    assert not docker_log.exists() or docker_log.read_text(encoding="utf-8") == ""
    assert not (tmp_path / "opt").exists()
    assert not (tmp_path / "etc").exists()
    assert not (tmp_path / "data").exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
@pytest.mark.parametrize(
    ("http_bind", "https_bind"),
    (
        ("127.0.0.1:18095", "127.0.0.1:18495"),
        ("127.0.0.1:18195", "127.0.0.1:18595"),
        ("[::1]:18195", "[::1]:18595"),
    ),
)
def test_external_mode_persists_loopback_state_and_uses_split_probes(
    tmp_path: Path, http_bind: str, https_bind: str
) -> None:
    manifest, digest = _write_external_test_manifest(tmp_path)
    shims = tmp_path / "bin"
    shims.mkdir()
    docker_log = tmp_path / "docker.log"
    curl_log = tmp_path / "curl.log"
    (shims / "cosign").write_text(
        "#!/bin/sh\nprintf '%s\\n' '{\"gitVersion\":\"v3.1.3\"}'\n",
        encoding="utf-8",
    )
    docker_script = "\n".join(
        (
            "#!/bin/sh",
            "printf 'https=<%s> http=<%s> %s\\n' \\",
            '  "${PANDARY_HTTPS_BIND-}" "${PANDARY_HTTP_BIND-}" "$*" >>"$PANDARY_TEST_DOCKER_LOG"',
            'case " $* " in',
            (
                '  *" --profile * config --services "*) '
                'printf "%s\\n" postgres valkey migrate api worker dispatcher '
                "maintenance web edge discovery ;;"
            ),
            '  *" ps --status running -q "*) printf "%s\\n" api-unit ;;',
            (
                '  *" exec "*) if [ -n "${PANDARY_TEST_AUTH_STATUS:-}" ]; then '
                'cat "$PANDARY_TEST_AUTH_STATUS"; fi ;;'
            ),
            '  *" inspect --format {{.State.Status}} "*) printf "%s\\n" running ;;',
            (
                '  *" inspect --format {{if .State.Health}}'
                '{{.State.Health.Status}}{{end}} "*) printf "%s\\n" healthy ;;'
            ),
            "esac",
            "exit 0",
            "",
        )
    )
    (shims / "docker").write_text(docker_script, encoding="utf-8")
    ready_response = json.dumps(
        {
            "status": "ready",
            "checks": {
                "database": "ok",
                "migration": "ok",
                "media": "ok",
                "security": "ok",
            },
        },
        separators=(",", ":"),
    )
    curl_script = "\n".join(
        (
            "#!/bin/sh",
            'printf \'%s\\n\' "$*" >>"$PANDARY_TEST_CURL_LOG"',
            'case " $* " in',
            '  *" --fail "*)',
            '    case " $* " in',
            '      *" --resolve "*) printf "%s" "$PANDARY_TEST_PROXY_READY_BODY" ;;',
            '      *) printf "%s" "$PANDARY_TEST_BACKEND_READY_BODY" ;;',
            "    esac",
            '    printf "200" ;;',
            '  *" --write-out "*)',
            '    if [ "${PANDARY_TEST_PROXY_STATUS:-502}" = "200" ]; then',
            '      printf "%s" "$PANDARY_TEST_PROXY_READY_BODY"',
            "    fi",
            '    printf "%s" "${PANDARY_TEST_PROXY_STATUS:-502}" ;;',
            "esac",
            "exit 0",
            "",
        )
    )
    (shims / "curl").write_text(curl_script, encoding="utf-8")
    (shims / "ss").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (shims / "getent").write_text(
        "#!/bin/sh\nprintf '%s\\n' '127.0.0.1 STREAM pandary.example.test'\n", encoding="utf-8"
    )
    (shims / "sleep").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    stat_script = "\n".join(
        (
            "#!/bin/sh",
            'if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then',
            '  mode="$(/usr/bin/stat -c %a "$3")"',
            "  printf '0:%s\\n' \"$mode\"",
            "else",
            '  exec /usr/bin/stat "$@"',
            "fi",
            "",
        )
    )
    (shims / "stat").write_text(stat_script, encoding="utf-8")
    for shim in shims.iterdir():
        shim.chmod(0o755)

    config_dir = tmp_path / "etc"
    environment = _external_test_environment(tmp_path, shims) | {
        "PANDARY_HTTP_BIND": http_bind,
        "PANDARY_HTTPS_BIND": https_bind,
        "PANDARY_TEST_DOCKER_LOG": str(docker_log),
        "PANDARY_TEST_CURL_LOG": str(curl_log),
        "PANDARY_TEST_BACKEND_READY_BODY": ready_response,
        "PANDARY_TEST_PROXY_READY_BODY": ready_response,
    }
    preflight = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "preflight",
            "--tls-mode",
            "external",
            "--public-origin",
            "https://pandary.example.test",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert "preflight passed" in preflight.stdout
    assert "--write-out %{http_code}" in curl_log.read_text(encoding="utf-8")
    assert "--fail" not in curl_log.read_text(encoding="utf-8")
    docker_log.write_text("", encoding="utf-8")
    curl_log.write_text("", encoding="utf-8")

    installed = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            digest,
            "--tls-mode",
            "external",
            "--public-origin",
            "https://pandary.example.test",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )

    runtime_path = config_dir / "runtime.env"
    runtime = runtime_path.read_text(encoding="utf-8")
    runtime_values = dict(
        line.split("=", 1) for line in runtime.splitlines() if line and not line.startswith("#")
    )
    assert runtime_values["PANDARY_TLS_MODE"] == "external"
    assert runtime_values["PANDARY_PUBLIC_ORIGIN"] == "https://pandary.example.test"
    assert runtime_values["PANDARY_HTTP_BIND"] == http_bind
    assert runtime_values["PANDARY_HTTPS_BIND"] == https_bind
    assert runtime_values["PANDARY_ALLOW_INSECURE_LAN"] == "false"
    assert runtime_values["PANDARY_DISCOVERY_ENABLED"] == "false"
    assert runtime_values["PANDARY_DISCOVERY_SCHEME"] == "https"
    assert runtime_values["PANDARY_DISCOVERY_PORT"] == "443"
    assert runtime_values["PANDARY_DISCOVERY_ORIGIN"] == "https://pandary.example.test"
    caddyfile = (config_dir / "Caddyfile").read_text(encoding="utf-8")
    global_options, _, site = caddyfile.partition("\n\n")
    assert "trusted_proxies static private_ranges" in global_options
    assert site.startswith("http://pandary.example.test {")
    assert "tls" not in caddyfile.lower()
    assert "acme" not in caddyfile.lower()
    assert not (config_dir / "pairing.json").exists()
    assert not (config_dir / "pandary-pairing.txt").exists()
    assert not (config_dir / "caddy-root-ca.pem").exists()
    assert not any((config_dir / "public").iterdir())
    assert "Pandary is available at https://pandary.example.test" in installed.stdout

    curl_calls = curl_log.read_text(encoding="utf-8")
    assert "--write-out %{http_code}" in curl_calls
    expected_backend_probe = f"--header Host: pandary.example.test --write-out %{{http_code}} http://{http_bind}/api/v1/ready"
    assert expected_backend_probe in curl_calls or (
        "--header Host: pandary.example.test --write-out %{http_code} "
        "http://[::1]:18195/api/v1/ready" in curl_calls
    )
    assert "--fail" in curl_calls
    assert (
        "--resolve pandary.example.test:443:127.0.0.1 --write-out %{http_code} "
        "https://pandary.example.test/api/v1/ready" in curl_calls
    )
    compose_calls = docker_log.read_text(encoding="utf-8")
    assert f"https=<{https_bind}> http=<{http_bind}>" in compose_calls
    assert not any(
        "up -d --no-build --wait discovery" in line for line in compose_calls.splitlines()
    )

    installed_preflight = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "preflight",
            "--tls-mode",
            "external",
            "--public-origin",
            "https://pandary.example.test",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_PROXY_STATUS": "200"},
    )
    assert "preflight passed" in installed_preflight.stdout

    descriptor = json.loads(
        (config_dir / "secrets" / "bootstrap_token").read_text(encoding="utf-8")
    )
    status_path = tmp_path / "auth-status.json"
    status_path.write_text(
        json.dumps(
            {
                "bootstrapped": False,
                "bootstrap_token_required": True,
                "bootstrap_available": True,
                "bootstrap_state": "available",
                "expires_at": descriptor["expiresAt"],
                "installation_id": descriptor["installationId"],
                "canonical_origin": "https://pandary.example.test",
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    docker_log.write_text("", encoding="utf-8")
    repaired = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "repair"],
        check=True,
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_AUTH_STATUS": str(status_path)},
    )
    assert "repair completed" in repaired.stdout
    assert runtime_path.read_text(encoding="utf-8") == runtime
    assert not any(
        "up -d --no-build --wait discovery" in line
        for line in docker_log.read_text(encoding="utf-8").splitlines()
    )

    doctor = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "doctor"],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    assert "doctor completed" in doctor.stdout

    bad_backend = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "doctor"],
        capture_output=True,
        text=True,
        env=environment
        | {"PANDARY_TEST_BACKEND_READY_BODY": '{"status":"ready","checks":{"database":"ok"}}'},
    )
    assert bad_backend.returncode != 0

    bad_proxy = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "doctor"],
        capture_output=True,
        text=True,
        env=environment
        | {"PANDARY_TEST_PROXY_READY_BODY": '{"status":"ready","checks":{"database":"ok"}}'},
    )
    assert bad_proxy.returncode != 0

    for key, message in (
        ("PANDARY_DISCOVERY_ENABLED", "external TLS must keep discovery disabled"),
        ("PANDARY_ALLOW_INSECURE_LAN", "external TLS must not allow insecure LAN access"),
    ):
        runtime_path.write_text(runtime.replace(f"{key}=false", f"{key}=true"), encoding="utf-8")
        runtime_path.chmod(0o600)
        docker_log.write_text("", encoding="utf-8")
        rejected = subprocess.run(
            ["bash", str(PRODUCTION / "pandaryctl"), "status"],
            capture_output=True,
            text=True,
            env=environment,
        )
        assert rejected.returncode != 0
        assert message in rejected.stderr
        assert docker_log.read_text(encoding="utf-8") == ""
    runtime_path.write_text(runtime, encoding="utf-8")
    runtime_path.chmod(0o600)


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
def test_external_preflight_checks_loopback_ports_and_requires_dns_before_install_writes(
    tmp_path: Path,
) -> None:
    shims = tmp_path / "bin"
    shims.mkdir()
    ss_log = tmp_path / "ss.log"
    curl_log = tmp_path / "curl.log"
    (shims / "cosign").write_text(
        "#!/bin/sh\nprintf '%s\\n' '{\"gitVersion\":\"v3.1.3\"}'\n",
        encoding="utf-8",
    )
    (shims / "docker").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (shims / "curl").write_text(
        "\n".join(
            (
                "#!/bin/sh",
                '[ -z "${PANDARY_TEST_CURL_LOG:-}" ] ||',
                '  printf \'%s\\n\' "$*" >>"$PANDARY_TEST_CURL_LOG"',
                "printf '%s' \"${PANDARY_TEST_PROXY_STATUS:-502}\"",
                "",
            )
        ),
        encoding="utf-8",
    )
    getent_script = "\n".join(
        (
            "#!/bin/sh",
            'if [ "${PANDARY_TEST_DNS_STATUS:-ok}" = "missing" ]; then exit 2; fi',
            "printf '%s\\n' '127.0.0.1 STREAM pandary.example.test'",
            "",
        )
    )
    (shims / "getent").write_text(getent_script, encoding="utf-8")
    ss_script = "\n".join(
        (
            "#!/bin/sh",
            'printf "%s\\n" "$*" >>"$PANDARY_TEST_SS_LOG"',
            'case " $* " in',
            '  *":80"*|*":443"*) printf "%s\\n" nginx-public-listener ;;',
            (
                '  *":18195"*) if [ "${PANDARY_TEST_HIGH_PORT_LISTENER:-0}" = "1" ]; '
                'then printf "%s\\n" pandary-loopback-listener; fi ;;'
            ),
            "esac",
            "",
        )
    )
    (shims / "ss").write_text(ss_script, encoding="utf-8")
    for shim in shims.iterdir():
        shim.chmod(0o755)
    environment = _external_test_environment(tmp_path, shims) | {
        "PANDARY_TEST_SS_LOG": str(ss_log),
        "PANDARY_TEST_CURL_LOG": str(curl_log),
    }
    command = [
        "bash",
        str(PRODUCTION / "pandaryctl"),
        "preflight",
        "--tls-mode",
        "external",
        "--public-origin",
        "https://pandary.example.test",
    ]

    passed = subprocess.run(command, check=True, capture_output=True, text=True, env=environment)
    assert "preflight passed" in passed.stdout
    checked_ports = ss_log.read_text(encoding="utf-8")
    assert ":18095" in checked_ports
    assert ":18495" in checked_ports
    assert ":80" not in checked_ports
    assert ":443" not in checked_ports

    for status in ("200", "301", "404", "503", "504"):
        rejected_status = subprocess.run(
            command,
            capture_output=True,
            text=True,
            env=environment | {"PANDARY_TEST_PROXY_STATUS": status},
        )
        assert rejected_status.returncode != 0, status
        assert (
            "require HTTP 502 from the configured TLS vhost before install"
            in rejected_status.stderr
        )
        assert not (tmp_path / "opt").exists(), status
        assert not (tmp_path / "etc").exists(), status
        assert not (tmp_path / "data").exists(), status

    rejected_install_status = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--tls-mode",
            "external",
            "--public-origin",
            "https://pandary.example.test",
        ],
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_PROXY_STATUS": "200"},
    )
    assert rejected_install_status.returncode != 0
    assert (
        "require HTTP 502 from the configured TLS vhost before install"
        in rejected_install_status.stderr
    )
    assert not (tmp_path / "opt").exists()
    assert not (tmp_path / "etc").exists()
    assert not (tmp_path / "data").exists()

    rejected_listener = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=environment
        | {
            "PANDARY_HTTP_BIND": "127.0.0.1:18195",
            "PANDARY_HTTPS_BIND": "127.0.0.1:18595",
            "PANDARY_TEST_HIGH_PORT_LISTENER": "1",
        },
    )
    assert rejected_listener.returncode != 0
    assert "is already in use on this machine" in rejected_listener.stderr

    dns_missing = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--tls-mode",
            "external",
            "--public-origin",
            "https://pandary.example.test",
        ],
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_DNS_STATUS": "missing"},
    )
    assert dns_missing.returncode != 0
    assert "external canonical hostname does not resolve via getent ahosts" in dns_missing.stderr
    assert not (tmp_path / "opt").exists()
    assert not (tmp_path / "etc").exists()
    assert not (tmp_path / "data").exists()

    existing_runtime = tmp_path / "etc" / "runtime.env"
    existing_runtime.parent.mkdir()
    existing_runtime.write_text("PANDARY_TLS_MODE=external\n", encoding="utf-8")
    curl_log.write_text("", encoding="utf-8")
    existing_install = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "install",
            "--tls-mode",
            "external",
            "--public-origin",
            "https://pandary.example.test",
        ],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert existing_install.returncode != 0
    assert (
        "Pandary is already installed; use upgrade rather than install" in existing_install.stderr
    )
    assert curl_log.read_text(encoding="utf-8") == ""


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux backup shell path in CI")
def test_custom_root_backup_archive_is_relocatable_and_legacy_restore_remains_supported(
    tmp_path: Path,
) -> None:
    """Exercise archive layout/restore routing without a Docker daemon.

    New artifacts use `config/` and `install/` semantic roots.  Older artifacts
    use `etc/pandary/` and `opt/pandary/`; both must restore to these custom
    live roots, never to the source controller's absolute paths.
    """

    state_root = tmp_path / "arbitrary-state"
    install_root = state_root / "release-root"
    config_dir = state_root / "settings-root"
    data_dir = state_root / "data-root"
    backup_root = tmp_path / "recovery-root"
    identity = "12345678-1234-4234-9234-123456789abc"
    origin = "http://pandary.example.test:18080"
    bundle = install_root / "releases" / "v0.2.0" / "bundle"
    bundle.mkdir(parents=True)
    (bundle / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    (bundle / "release-note").write_text("before\n", encoding="utf-8")
    (install_root / "current").symlink_to("releases/v0.2.0/bundle")

    secrets_dir = config_dir / "secrets"
    secrets_dir.mkdir(parents=True)
    (config_dir / "fixture-note").write_text("before\n", encoding="utf-8")
    (config_dir / "fixture-link").symlink_to("fixture-note")
    keyrings = {
        "vault_keyring.json": {
            "keys": {
                "vault-v1": base64.urlsafe_b64encode(b"v" * 32).decode().rstrip("="),
                "vault-old": base64.urlsafe_b64encode(b"o" * 32).decode().rstrip("="),
            }
        },
        "auth_keyring.json": {
            "keys": {
                "auth-v1": base64.urlsafe_b64encode(b"a" * 32).decode().rstrip("="),
                "auth-old": base64.urlsafe_b64encode(b"p" * 32).decode().rstrip("="),
            }
        },
    }
    for name, payload in keyrings.items():
        path = secrets_dir / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        path.chmod(0o600)
    for name, value in (
        ("db_password", "fixture-database-password\n"),
        ("legacy_secret", "fixture-legacy-secret\n"),
    ):
        path = secrets_dir / name
        path.write_text(value, encoding="utf-8")
        path.chmod(0o600)
    bootstrap = {
        "schemaVersion": 1,
        "token": "a" * 64,
        "issuedAt": "2026-08-11T00:00:00Z",
        "expiresAt": "2026-08-12T00:00:00Z",
        "installationId": identity,
        "canonicalOrigin": origin,
        "revokedAt": None,
    }
    bootstrap_path = secrets_dir / "bootstrap_token"
    bootstrap_path.write_text(json.dumps(bootstrap, separators=(",", ":")) + "\n", encoding="utf-8")
    bootstrap_path.chmod(0o600)
    runtime_values = {
        "PANDARY_RELEASE_VERSION": "v0.2.0",
        "PANDARY_COMPOSE_PROJECT": "pandary-backup-unit",
        **{
            f"PANDARY_{name.upper()}_IMAGE": f"example.invalid/{name}@sha256:{digest * 64}"
            for name, digest in zip(
                ("api", "web", "postgres", "caddy", "valkey"), "abcde", strict=True
            )
        },
        "PANDARY_CONFIG_DIR": str(config_dir),
        "PANDARY_SECRETS_DIR": str(secrets_dir),
        "PANDARY_MEDIA_DATA_DIR": str(data_dir / "media"),
        "PANDARY_POSTGRES_DATA_DIR": str(data_dir / "postgres"),
        "PANDARY_VALKEY_DATA_DIR": str(data_dir / "valkey"),
        "PANDARY_CADDY_DATA_DIR": str(data_dir / "caddy-data"),
        "PANDARY_CADDY_CONFIG_DIR": str(data_dir / "caddy-config"),
        "PANDARY_DB_NAME": "pandary",
        "PANDARY_DB_USER": "pandary",
        "PANDARY_VAULT_ACTIVE_KEY_ID": "vault-v1",
        "PANDARY_AUTH_ACTIVE_KEY_ID": "auth-v1",
        "PANDARY_PUBLIC_ORIGIN": origin,
        "PANDARY_TLS_MODE": "http",
        "PANDARY_HTTP_BIND": "127.0.0.1:18080",
        "PANDARY_HTTPS_BIND": "127.0.0.1:18493",
        "PANDARY_ALLOW_INSECURE_LAN": "false",
        "PANDARY_DISCOVERY_ENABLED": "false",
        "PANDARY_DISCOVERY_SCHEME": "http",
        "PANDARY_DISCOVERY_PORT": "18080",
        "PANDARY_DISCOVERY_ORIGIN": origin,
    }
    runtime_path = config_dir / "runtime.env"
    runtime_path.write_text(
        "\n".join(f"{key}={value}" for key, value in runtime_values.items()) + "\n",
        encoding="utf-8",
    )
    runtime_path.chmod(0o600)
    for name in ("media", "postgres", "valkey", "caddy-data", "caddy-config"):
        (data_dir / name).mkdir(parents=True)
    (data_dir / "media" / ".pandary-instance-id").write_text(identity + "\n", encoding="ascii")
    (data_dir / "media" / "fixture-note").write_text("before\n", encoding="utf-8")

    def ledger_line(name: str, at: str) -> bytes:
        return (
            json.dumps(
                {
                    "v": 1,
                    "erasure_id": name,
                    "workspace_id": "00000000-0000-4000-8000-000000000001",
                    "at": at,
                    "node_ids": ["00000000-0000-4000-8000-000000000002"],
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
            + b"\n"
        )

    ledger_path = data_dir / "media" / ".erasures" / "ledger.jsonl"
    ledger_path.parent.mkdir(parents=True)
    backed_up_erasure = "00000000-0000-4000-8000-0000000000a1"
    newer_erasure = "00000000-0000-4000-8000-0000000000a2"
    ledger_path.write_bytes(ledger_line(backed_up_erasure, "2026-01-01T00:00:00+00:00"))
    (data_dir / "valkey" / "dump.rdb").write_bytes(b"before\n")
    (data_dir / "caddy-data" / "state").write_text("before\n", encoding="utf-8")
    (data_dir / "caddy-config" / "state").write_text("before\n", encoding="utf-8")
    backup_root.mkdir()

    shims = tmp_path / "bin"
    shims.mkdir()
    docker_log = tmp_path / "docker.log"
    tar_log = tmp_path / "tar.log"
    (shims / "docker").write_text(
        """#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"
case " $* " in
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
  *" pg_dumpall "*) printf 'fixture globals\\n' ;;
  *" pg_dump "*) printf 'fixture dump\\n' ;;
  *" -Atqc SELECT 1"*) printf '1\\n' ;;
  *" psql "*) cat >/dev/null ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    (shims / "curl").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (shims / "tar").write_text(
        """#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_TAR_LOG"
/usr/bin/tar "$@"
status=$?
[ "$status" -eq 0 ] || exit "$status"
case "$*" in
  *-czf*config-and-keys.tar.gz*)
    if [ -n "${PANDARY_TEST_RESTORE_EXTERNAL_SENTINEL:-}" ]; then
      rm -f -- "$PANDARY_TEST_RESTORE_CONFIG_REGULAR" "$PANDARY_TEST_RESTORE_INSTALL_REGULAR"
      ln -s -- "$PANDARY_TEST_RESTORE_EXTERNAL_SENTINEL" "$PANDARY_TEST_RESTORE_CONFIG_REGULAR"
      ln -- "$PANDARY_TEST_RESTORE_EXTERNAL_SENTINEL" "$PANDARY_TEST_RESTORE_INSTALL_REGULAR"
    fi
    ;;
esac
exit 0
""",
        encoding="utf-8",
    )
    (shims / "stat").write_text(
        """#!/bin/sh
if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then
  /usr/bin/stat -c '0:%a' "$3"
else
  exec /usr/bin/stat "$@"
fi
""",
        encoding="utf-8",
    )
    (shims / "chown").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    for shim in shims.iterdir():
        shim.chmod(0o755)
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(install_root),
        "PANDARY_CONFIG_DIR": str(config_dir),
        "PANDARY_DATA_DIR": str(data_dir),
        "PANDARY_BACKUP_ROOT": str(backup_root),
        "PANDARYCTL_LOCK_FILE": str(tmp_path / "pandaryctl.lock"),
        "PANDARY_COMPOSE_PROJECT": "pandary-backup-unit",
        "PANDARY_TEST_DOCKER_LOG": str(docker_log),
        "PANDARY_TEST_TAR_LOG": str(tar_log),
    }

    def run_controller(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(PRODUCTION / "pandaryctl"), *arguments],
            check=check,
            capture_output=True,
            text=True,
            env=environment,
        )

    def rewrite_checksums(directory: Path) -> None:
        names = (
            "pandary.dump",
            "postgres-globals.sql",
            "media.tar.gz",
            "valkey.tar.gz",
            "caddy-state.tar.gz",
            "config-and-keys.tar.gz",
            "README-SENSITIVE.txt",
            "metadata.env",
            "globals-restore-test.log",
        )
        (directory / "SHA256SUMS").write_text(
            "".join(
                f"{hashlib.sha256((directory / name).read_bytes()).hexdigest()}  {name}\n"
                for name in names
            ),
            encoding="ascii",
        )

    first_backup = run_controller("backup")
    assert "restore-tested quiesced backup written" in first_backup.stdout
    # A later erasure and a torn append happen after that backup was taken.
    with ledger_path.open("ab") as stream:
        stream.write(ledger_line(newer_erasure, "2026-02-01T00:00:00+00:00"))
        stream.write(b'{"v":1,"erasure_id":"torn')
    portable_backup = next(path for path in backup_root.iterdir() if path.is_dir())
    portable_archive = portable_backup / "config-and-keys.tar.gz"
    with tarfile.open(portable_archive, "r:gz") as archive:
        member_names = archive.getnames()
        assert "config/runtime.env" in member_names
        assert "install/current" in member_names
        assert archive.getmember("config/fixture-link").issym()
    assert all(
        str(config_dir) not in name and str(install_root) not in name for name in member_names
    )
    assert not any(name.startswith("/") or ".." in Path(name).parts for name in member_names)
    archive_invocation = next(
        line
        for line in tar_log.read_text(encoding="utf-8").splitlines()
        if "config-and-keys.tar.gz" in line
    )
    assert f"-C {portable_backup}/.config-and-keys-layout" in archive_invocation
    assert archive_invocation.endswith("config install")
    assert " -C / " not in archive_invocation

    target_state = tmp_path / "different-live-state"
    target_install = target_state / "release-root"
    target_config = target_state / "settings-root"
    target_data = target_state / "data-root"
    shutil.copytree(install_root, target_install, symlinks=True)
    shutil.copytree(config_dir, target_config, symlinks=True)
    shutil.copytree(data_dir, target_data, symlinks=True)
    target_runtime_values = runtime_values | {
        "PANDARY_CONFIG_DIR": str(target_config),
        "PANDARY_SECRETS_DIR": str(target_config / "secrets"),
        "PANDARY_MEDIA_DATA_DIR": str(target_data / "media"),
        "PANDARY_POSTGRES_DATA_DIR": str(target_data / "postgres"),
        "PANDARY_VALKEY_DATA_DIR": str(target_data / "valkey"),
        "PANDARY_CADDY_DATA_DIR": str(target_data / "caddy-data"),
        "PANDARY_CADDY_CONFIG_DIR": str(target_data / "caddy-config"),
    }
    target_runtime = target_config / "runtime.env"
    target_runtime.write_text(
        "\n".join(f"{key}={value}" for key, value in target_runtime_values.items()) + "\n",
        encoding="utf-8",
    )
    target_runtime.chmod(0o600)
    environment |= {
        "PANDARY_INSTALL_ROOT": str(target_install),
        "PANDARY_CONFIG_DIR": str(target_config),
        "PANDARY_DATA_DIR": str(target_data),
    }
    target_bundle = target_install / "releases" / "v0.2.0" / "bundle"
    (target_config / "fixture-note").write_text("portable mutation\n", encoding="utf-8")
    (target_bundle / "release-note").write_text("portable mutation\n", encoding="utf-8")
    (target_data / "media" / "fixture-note").write_text("portable mutation\n", encoding="utf-8")
    portable_restore = run_controller(
        "restore", "--from", str(portable_backup), "--confirm-instance-id", identity
    )
    assert "backup restore completed" in portable_restore.stdout
    assert (target_config / "fixture-note").read_text(encoding="utf-8") == "before\n"
    assert (target_bundle / "release-note").read_text(encoding="utf-8") == "before\n"
    assert (target_data / "media" / "fixture-note").read_text(encoding="utf-8") == "before\n"
    # The restored media brought the backup's ledger; the current one was read
    # first, so the union keeps the erasure the backup did not know about and
    # drops the torn append.
    restored_ledger = [
        json.loads(line)
        for line in (target_data / "media" / ".erasures" / "ledger.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert [entry["erasure_id"] for entry in restored_ledger] == [
        backed_up_erasure,
        newer_erasure,
    ]
    restored_runtime = (target_config / "runtime.env").read_text(encoding="utf-8")
    assert f"PANDARY_CONFIG_DIR={target_config}" in restored_runtime
    assert f"PANDARY_MEDIA_DATA_DIR={target_data / 'media'}" in restored_runtime
    assert str(config_dir) not in restored_runtime

    # Root validation is deliberately ahead of runtime/Docker work and of the
    # safety backup.  These values would otherwise make restore's host-side
    # replacement point at a process-relative directory, an alias, or another
    # Pandary state root.  The media sentinel proves rejection occurs before
    # any restore deletion is attempted.
    sentinel = target_data / "media" / "unsafe-root-sentinel"
    sentinel.write_text("must survive rejected restore\n", encoding="utf-8")
    valid_environment = environment.copy()
    data_alias = tmp_path / "data-root-alias"
    data_alias.symlink_to(target_data, target_is_directory=True)
    nested_backup_root = target_config / "nested-backups"
    nested_backup_root.mkdir()
    unsafe_roots = {
        "relative": {"PANDARY_DATA_DIR": "."},
        "dotdot": {"PANDARY_DATA_DIR": str(target_data / "..")},
        "symlink": {"PANDARY_DATA_DIR": str(data_alias)},
        "overlap": {"PANDARY_BACKUP_ROOT": str(nested_backup_root)},
    }
    for kind, overrides in unsafe_roots.items():
        environment = valid_environment | overrides
        docker_log.write_text("", encoding="utf-8")
        rejected_restore = run_controller(
            "restore",
            "--from",
            str(portable_backup),
            "--confirm-instance-id",
            identity,
            check=False,
        )
        assert rejected_restore.returncode != 0, kind
        assert "Pandary" in rejected_restore.stderr
        assert docker_log.read_text(encoding="utf-8") == "", kind
        assert sentinel.read_text(encoding="utf-8") == "must survive rejected restore\n", kind
    environment = valid_environment

    # The safety backup is made before restore writes.  The tar shim therefore
    # swaps in an external symlink and hardlink only after that archive is
    # complete, reproducing the old `cp -a ... /proc/self/fd/N/` escape without
    # making the safety backup itself invalid. The restoring source has regular
    # files at both paths and a relative config symlink that must remain a link.
    external_sentinel = tmp_path / "external-copy-sentinel"
    external_sentinel.write_text("outside Pandary\n", encoding="utf-8")
    environment |= {
        "PANDARY_TEST_RESTORE_EXTERNAL_SENTINEL": str(external_sentinel),
        "PANDARY_TEST_RESTORE_CONFIG_REGULAR": str(target_config / "fixture-note"),
        "PANDARY_TEST_RESTORE_INSTALL_REGULAR": str(target_bundle / "release-note"),
    }
    link_target_restore = run_controller(
        "restore", "--from", str(portable_backup), "--confirm-instance-id", identity
    )
    for name in (
        "PANDARY_TEST_RESTORE_EXTERNAL_SENTINEL",
        "PANDARY_TEST_RESTORE_CONFIG_REGULAR",
        "PANDARY_TEST_RESTORE_INSTALL_REGULAR",
    ):
        environment.pop(name)
    assert "backup restore completed" in link_target_restore.stdout
    assert external_sentinel.read_text(encoding="utf-8") == "outside Pandary\n"
    assert (target_config / "fixture-note").read_text(encoding="utf-8") == "before\n"
    assert (target_bundle / "release-note").read_text(encoding="utf-8") == "before\n"
    restored_link = target_config / "fixture-link"
    assert restored_link.is_symlink()
    assert os.readlink(restored_link) == "fixture-note"

    legacy_backup = tmp_path / "legacy-backup"
    shutil.copytree(portable_backup, legacy_backup)
    legacy_layout = tmp_path / "legacy-layout"
    shutil.copytree(config_dir, legacy_layout / "etc" / "pandary", symlinks=True)
    shutil.copytree(install_root, legacy_layout / "opt" / "pandary", symlinks=True)
    with tarfile.open(legacy_backup / "config-and-keys.tar.gz", "w:gz") as archive:
        archive.add(legacy_layout / "etc" / "pandary", arcname="etc/pandary", recursive=True)
        archive.add(legacy_layout / "opt" / "pandary", arcname="opt/pandary", recursive=True)
    rewrite_checksums(legacy_backup)
    with tarfile.open(legacy_backup / "config-and-keys.tar.gz", "r:gz") as archive:
        assert "etc/pandary/runtime.env" in archive.getnames()
        assert "opt/pandary/current" in archive.getnames()

    (target_config / "fixture-note").write_text("legacy mutation\n", encoding="utf-8")
    (target_bundle / "release-note").write_text("legacy mutation\n", encoding="utf-8")
    legacy_restore = run_controller(
        "restore", "--from", str(legacy_backup), "--confirm-instance-id", identity
    )
    assert "backup restore completed" in legacy_restore.stdout
    assert (target_config / "fixture-note").read_text(encoding="utf-8") == "before\n"
    assert (target_bundle / "release-note").read_text(encoding="utf-8") == "before\n"

    unsafe_backup = tmp_path / "unsafe-backup"
    shutil.copytree(legacy_backup, unsafe_backup)
    with tarfile.open(unsafe_backup / "config-and-keys.tar.gz", "w:gz") as archive:
        archive.addfile(tarfile.TarInfo("config/../../escaped"))
    rewrite_checksums(unsafe_backup)
    docker_log.write_text("", encoding="utf-8")
    unsafe_restore = run_controller(
        "restore", "--from", str(unsafe_backup), "--confirm-instance-id", identity, check=False
    )
    assert unsafe_restore.returncode != 0
    assert "unsafe member in backup archive" in unsafe_restore.stderr
    assert docker_log.read_text(encoding="utf-8") == ""

    # Damage before the last ledger line is not a torn append: the restore must
    # stop before it replaces media, leaving the live sentinel in place.
    target_ledger = target_data / "media" / ".erasures" / "ledger.jsonl"
    target_ledger.write_bytes(
        b"not json\n" + ledger_line(backed_up_erasure, "2026-01-01T00:00:00+00:00")
    )
    live_sentinel = target_data / "media" / "ledger-sentinel"
    live_sentinel.write_text("must survive", encoding="utf-8")
    rejected_ledger_restore = run_controller(
        "restore", "--from", str(portable_backup), "--confirm-instance-id", identity, check=False
    )
    assert rejected_ledger_restore.returncode != 0
    assert live_sentinel.read_text(encoding="utf-8") == "must survive"

    (shims / "tar").write_text(
        """#!/bin/sh
case "$*" in
  *config-and-keys.tar.gz*) exit 1 ;;
  *) exec /usr/bin/tar "$@" ;;
esac
""",
        encoding="utf-8",
    )
    (shims / "tar").chmod(0o755)
    prior_backups = {path.name for path in backup_root.iterdir()}
    failed_backup = run_controller("backup", check=False)
    assert failed_backup.returncode != 0
    assert "backup failed; resuming the unchanged release" in failed_backup.stdout
    assert {path.name for path in backup_root.iterdir()} == prior_backups


FIXTURE_IDENTITY = "12345678-1234-4234-9234-123456789abc"
FIXTURE_ORIGIN = "http://pandary.example.test:18080"


def _write_release_manifest(tmp_path: Path, version: str = "v0.3.0") -> tuple[Path, str]:
    manifest = tmp_path / f"pandary-release-{version}.manifest.json"
    payload = {
        "schemaVersion": 1,
        "releaseVersion": version,
        "platforms": ["linux/amd64"],
        "provenance": {"repository": "lukaszliniewicz/pandary"},
        "images": {
            name: f"example.invalid/pandary-{name}@sha256:{index * 64}"
            for index, name in zip(
                "12345", ("api", "web", "postgres", "caddy", "valkey"), strict=True
            )
        },
    }
    manifest.write_text(json.dumps(payload), encoding="utf-8")
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    checksums = tmp_path / f"pandary-release-{version}.SHA256SUMS"
    checksums.write_text(f"{digest}  {manifest.name}\n", encoding="utf-8")
    (tmp_path / f"{manifest.name}.bundle").write_text("fake", encoding="utf-8")
    (tmp_path / f"{checksums.name}.bundle").write_text("fake", encoding="utf-8")
    return manifest, digest


def _write_installed_controller_fixture(tmp_path: Path) -> dict[str, Any]:
    state = tmp_path / "installed-state"
    install_root = state / "install-root"
    config_dir = state / "config-root"
    data_dir = state / "data-root"
    backup_root = tmp_path / "backup-root"
    bundle = install_root / "releases" / "v0.2.0" / "bundle"
    bundle.mkdir(parents=True)
    (bundle / "compose.yaml").write_text("services: {}\n", encoding="utf-8")
    (bundle / "pandaryctl").write_text("#!/bin/sh\n", encoding="utf-8")
    shutil.copytree(PRODUCTION / "templates", bundle / "templates")
    (install_root / "releases" / "v0.2.0" / "manifest.json").write_text(
        '{"releaseVersion":"v0.2.0"}\n', encoding="utf-8"
    )
    (install_root / "releases" / "v0.2.0" / "runtime.env").write_text(
        "PANDARY_RELEASE_VERSION=v0.2.0\n", encoding="utf-8"
    )
    (install_root / "current").symlink_to("releases/v0.2.0/bundle")

    secrets_dir = config_dir / "secrets"
    secrets_dir.mkdir(parents=True)
    config_dir.chmod(0o700)
    secrets_dir.chmod(0o700)
    keyrings = {
        "vault_keyring.json": {
            "keys": {
                "vault-v1": base64.urlsafe_b64encode(b"v" * 32).decode().rstrip("="),
                "vault-old": base64.urlsafe_b64encode(b"x" * 32).decode().rstrip("="),
            }
        },
        "auth_keyring.json": {
            "keys": {
                "auth-v1": base64.urlsafe_b64encode(b"a" * 32).decode().rstrip("="),
                "auth-old": base64.urlsafe_b64encode(b"y" * 32).decode().rstrip("="),
            }
        },
    }
    for name, payload in keyrings.items():
        path = secrets_dir / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        path.chmod(0o600)
    for name, value in (
        ("db_password", "fixture-database-password\n"),
        ("legacy_secret", "fixture-legacy-secret\n"),
    ):
        path = secrets_dir / name
        path.write_text(value, encoding="utf-8")
        path.chmod(0o600)
    now = datetime.now(UTC).replace(microsecond=0)
    issued_at = (now - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    expires_at = (now + timedelta(hours=23)).isoformat().replace("+00:00", "Z")
    bootstrap = {
        "schemaVersion": 1,
        "token": "a" * 64,
        "issuedAt": issued_at,
        "expiresAt": expires_at,
        "installationId": FIXTURE_IDENTITY,
        "canonicalOrigin": FIXTURE_ORIGIN,
        "revokedAt": None,
    }
    bootstrap_path = secrets_dir / "bootstrap_token"
    bootstrap_path.write_text(json.dumps(bootstrap, separators=(",", ":")) + "\n", encoding="utf-8")
    bootstrap_path.chmod(0o600)
    for name in ("google_books_api_key", "jina_api_key", "human_verification.json", "mail.json"):
        path = secrets_dir / name
        path.write_text("", encoding="utf-8")
        path.chmod(0o600)
    runtime_values = {
        "PANDARY_RELEASE_VERSION": "v0.2.0",
        "PANDARY_API_IMAGE": f"example.invalid/pandary-api@sha256:{'a' * 64}",
        "PANDARY_WEB_IMAGE": f"example.invalid/pandary-web@sha256:{'b' * 64}",
        "PANDARY_POSTGRES_IMAGE": f"example.invalid/pandary-postgres@sha256:{'c' * 64}",
        "PANDARY_CADDY_IMAGE": f"example.invalid/pandary-caddy@sha256:{'d' * 64}",
        "PANDARY_VALKEY_IMAGE": f"example.invalid/pandary-valkey@sha256:{'e' * 64}",
        "PANDARY_CONFIG_DIR": str(config_dir),
        "PANDARY_SECRETS_DIR": str(secrets_dir),
        "PANDARY_MEDIA_DATA_DIR": str(data_dir / "media"),
        "PANDARY_POSTGRES_DATA_DIR": str(data_dir / "postgres"),
        "PANDARY_VALKEY_DATA_DIR": str(data_dir / "valkey"),
        "PANDARY_CADDY_DATA_DIR": str(data_dir / "caddy-data"),
        "PANDARY_CADDY_CONFIG_DIR": str(data_dir / "caddy-config"),
        "PANDARY_DB_NAME": "pandary",
        "PANDARY_DB_USER": "pandary",
        "PANDARY_VAULT_ACTIVE_KEY_ID": "vault-v1",
        "PANDARY_AUTH_ACTIVE_KEY_ID": "auth-v1",
        "PANDARY_PUBLIC_ORIGIN": FIXTURE_ORIGIN,
        "PANDARY_TLS_MODE": "http",
        "PANDARY_HTTP_BIND": "127.0.0.1:18080",
        "PANDARY_HTTPS_BIND": "127.0.0.1:18493",
        "PANDARY_ALLOW_INSECURE_LAN": "true",
        "PANDARY_DISCOVERY_ENABLED": "false",
        "PANDARY_DISCOVERY_SCHEME": "http",
        "PANDARY_DISCOVERY_PORT": "18080",
        "PANDARY_DISCOVERY_ORIGIN": FIXTURE_ORIGIN,
    }
    runtime_path = config_dir / "runtime.env"
    runtime_path.write_text(
        "\n".join(f"{key}={value}" for key, value in runtime_values.items()) + "\n",
        encoding="utf-8",
    )
    runtime_path.chmod(0o600)
    for name in ("media", "postgres", "valkey", "caddy-data", "caddy-config"):
        (data_dir / name).mkdir(parents=True)
    (data_dir / "media" / ".pandary-instance-id").write_text(
        FIXTURE_IDENTITY + "\n", encoding="ascii"
    )
    (data_dir / "media" / "fixture-note").write_text("before\n", encoding="utf-8")
    (data_dir / "valkey" / "dump.rdb").write_bytes(b"before\n")
    (data_dir / "caddy-data" / "state").write_text("before\n", encoding="utf-8")
    (data_dir / "caddy-config" / "state").write_text("before\n", encoding="utf-8")
    backup_root.mkdir()
    return {
        "install_root": install_root,
        "config_dir": config_dir,
        "data_dir": data_dir,
        "backup_root": backup_root,
        "secrets_dir": secrets_dir,
        "runtime_path": runtime_path,
        "identity": FIXTURE_IDENTITY,
        "origin": FIXTURE_ORIGIN,
        "descriptor": bootstrap,
        "expires_at": expires_at,
    }


def _write_shim(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _write_controller_shims(
    tmp_path: Path, docker_script: str, *, extra: dict[str, str] | None = None
) -> Path:
    shims = tmp_path / "shims"
    shims.mkdir(exist_ok=True)
    _write_shim(shims / "docker", docker_script)
    _write_shim(
        shims / "cosign",
        "#!/bin/sh\nprintf '%s\\n' '{\"gitVersion\":\"v3.1.3\"}'\nexit 0\n",
    )
    _write_shim(shims / "curl", "#!/bin/sh\nexit 0\n")
    _write_shim(
        shims / "stat",
        """#!/bin/sh
if [ "$1" = "-c" ] && [ "$2" = "%u:%a" ]; then
  /usr/bin/stat -c '0:%a' "$3"
elif [ "$1" = "-c" ] && [ "$2" = "%u" ]; then
  printf '0\\n'
else
  exec /usr/bin/stat "$@"
fi
""",
    )
    # Ledger files are installed for the container identity; the tests run as
    # an ordinary user, so record the request instead of changing ownership.
    _write_shim(
        shims / "chown",
        """#!/bin/sh
[ -z "${PANDARY_TEST_CHOWN_LOG:-}" ] || printf '%s\\n' "$*" >>"$PANDARY_TEST_CHOWN_LOG"
exit 0
""",
    )
    for name, content in (extra or {}).items():
        _write_shim(shims / name, content)
    return shims


def _controller_environment(
    tmp_path: Path, fixture: dict[str, Any], shims: Path, **extra: str
) -> dict[str, str]:
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(fixture["install_root"]),
        "PANDARY_CONFIG_DIR": str(fixture["config_dir"]),
        "PANDARY_DATA_DIR": str(fixture["data_dir"]),
        "PANDARY_BACKUP_ROOT": str(fixture["backup_root"]),
        "PANDARY_CONTROL_LINK": str(tmp_path / "pandaryctl-link"),
        "PANDARYCTL_LOCK_FILE": str(tmp_path / "pandaryctl.lock"),
    }
    environment.update(extra)
    return environment


def _snapshot_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    entries: dict[str, tuple[Any, ...]] = {}
    if not root.exists():
        return entries
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            entries[relative] = ("link", os.readlink(path))
        elif path.is_dir():
            entries[relative] = ("dir",)
        elif path.is_file():
            entries[relative] = (
                "file",
                hashlib.sha256(path.read_bytes()).hexdigest(),
                path.stat().st_mode & 0o777,
            )
        else:
            entries[relative] = ("other",)
    return entries


def _write_backup_fixture(fixture: dict[str, Any], destination: Path) -> Path:
    destination.mkdir(parents=True)
    (destination / "pandary.dump").write_bytes(b"fixture dump data")
    (destination / "postgres-globals.sql").write_text("-- globals\n", encoding="utf-8")
    (destination / "README-SENSITIVE.txt").write_text("sensitive\n", encoding="utf-8")
    (destination / "metadata.env").write_text("release=v0.2.0\n", encoding="utf-8")
    (destination / "globals-restore-test.log").write_text("ok\n", encoding="utf-8")

    def add_archive(name: str, members: dict[str, bytes]) -> None:
        with tarfile.open(destination / name, "w:gz") as archive:
            for member_name, content in members.items():
                info = tarfile.TarInfo(member_name)
                info.size = len(content)
                info.mode = 0o600
                archive.addfile(info, io.BytesIO(content))

    add_archive(
        "media.tar.gz",
        {
            "media/.pandary-instance-id": (fixture["identity"] + "\n").encode("ascii"),
            "media/fixture-note": b"before\n",
        },
    )
    add_archive("valkey.tar.gz", {"valkey/dump.rdb": b"before\n"})
    add_archive(
        "caddy-state.tar.gz",
        {"caddy-data/state": b"before\n", "caddy-config/state": b"before\n"},
    )
    with tarfile.open(destination / "config-and-keys.tar.gz", "w:gz") as archive:
        archive.add(fixture["config_dir"], arcname="config", recursive=True)
        archive.add(fixture["install_root"], arcname="install", recursive=True)
    names = (
        "pandary.dump",
        "postgres-globals.sql",
        "media.tar.gz",
        "valkey.tar.gz",
        "caddy-state.tar.gz",
        "config-and-keys.tar.gz",
        "README-SENSITIVE.txt",
        "metadata.env",
        "globals-restore-test.log",
    )
    (destination / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256((destination / name).read_bytes()).hexdigest()}  {name}\n"
            for name in names
        ),
        encoding="ascii",
    )
    return destination


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_controller_dry_run_covers_restore_rollback_upgrade_and_key_lifecycle(
    tmp_path: Path,
) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    manifest, manifest_digest = _write_release_manifest(tmp_path)
    backup = _write_backup_fixture(fixture, tmp_path / "manual-backup")
    docker_log = tmp_path / "docker.log"
    shims = _write_controller_shims(
        tmp_path,
        """#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"
case " $* " in
  *" compose version "*) exit 0 ;;
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
esac
exit 0
""",
    )
    environment = _controller_environment(
        tmp_path, fixture, shims, PANDARY_TEST_DOCKER_LOG=str(docker_log)
    )
    snapshots_before = {
        "install": _snapshot_tree(fixture["install_root"]),
        "config": _snapshot_tree(fixture["config_dir"]),
        "data": _snapshot_tree(fixture["data_dir"]),
        "backup": _snapshot_tree(fixture["backup_root"]),
    }
    cases = [
        (
            ["upgrade", "--manifest", str(manifest), "--manifest-sha256", manifest_digest],
            "pre-upgrade backup",
        ),
        (
            [
                "restore",
                "--from",
                str(backup),
                "--confirm-instance-id",
                fixture["identity"],
            ],
            "restore database, Valkey, media",
        ),
        (
            [
                "rollback",
                "--from",
                str(backup),
                "--confirm-instance-id",
                fixture["identity"],
            ],
            "restore database, Valkey, media",
        ),
        (
            ["rotate-vault", "--new-key-id", "vault-next"],
            "pre-rotation backup",
        ),
        (
            ["rotate-auth", "--new-key-id", "auth-next"],
            "pre-rotation backup",
        ),
        (
            ["retire-vault-key", "--key-id", "vault-old"],
            "pre-retirement backup",
        ),
        (
            ["retire-auth-key", "--key-id", "auth-old"],
            "pre-retirement backup",
        ),
    ]
    for arguments, expected in cases:
        docker_log.write_text("", encoding="utf-8")
        completed = subprocess.run(
            ["bash", str(PRODUCTION / "pandaryctl"), *arguments, "--dry-run"],
            capture_output=True,
            text=True,
            env=environment,
        )
        assert completed.returncode == 0, (arguments, completed.stdout, completed.stderr)
        assert expected in completed.stdout, arguments
        calls = docker_log.read_text(encoding="utf-8").splitlines()
        assert calls
        assert all(
            "compose version" in line or ("--profile" in line and " config --services" in line)
            for line in calls
        ), (arguments, calls)
    for arguments, message in (
        (["retire-vault-key", "--key-id", "vault-absent"], "absent"),
        (["rotate-auth", "--new-key-id", "auth-old"], "already exists"),
    ):
        docker_log.write_text("", encoding="utf-8")
        completed = subprocess.run(
            ["bash", str(PRODUCTION / "pandaryctl"), *arguments, "--dry-run"],
            capture_output=True,
            text=True,
            env=environment,
        )
        assert completed.returncode != 0, arguments
        assert message in completed.stderr, arguments
        assert docker_log.read_text(encoding="utf-8") == ""
    snapshots_after = {
        "install": _snapshot_tree(fixture["install_root"]),
        "config": _snapshot_tree(fixture["config_dir"]),
        "data": _snapshot_tree(fixture["data_dir"]),
        "backup": _snapshot_tree(fixture["backup_root"]),
    }
    assert snapshots_after == snapshots_before


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_repair_uses_local_digest_pinned_images_without_pulling(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    docker_log = tmp_path / "docker.log"
    auth_status = tmp_path / "auth-status.json"
    auth_status.write_text(
        json.dumps(
            {
                "bootstrapped": False,
                "bootstrap_token_required": True,
                "bootstrap_available": True,
                "bootstrap_state": "available",
                "expires_at": fixture["expires_at"],
                "installation_id": fixture["identity"],
                "canonical_origin": fixture["origin"],
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    shims = _write_controller_shims(
        tmp_path,
        """#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"
case " $* " in
  *" compose version "*) exit 0 ;;
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
  *" image inspect "*) exit 0 ;;
  *" pull "*) printf 'unexpected pull: %s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"; exit 0 ;;
  *" ps --status running -q api "*) printf 'api-unit\\n' ;;
  *" exec -T --user 10001:10001 api "*) cat "$PANDARY_TEST_AUTH_STATUS" ;;
esac
exit 0
""",
    )
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(docker_log),
        PANDARY_TEST_AUTH_STATUS=str(auth_status),
    )
    completed = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "repair"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "repair completed" in completed.stdout
    calls = docker_log.read_text(encoding="utf-8").splitlines()
    assert not any(" pull " in f" {call} " for call in calls)
    inspected = [call for call in calls if " image inspect " in f" {call} "]
    assert len(inspected) >= 5


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_repair_reports_missing_image_and_pulls_only_that_digest(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    docker_log = tmp_path / "docker.log"
    missing_image = f"example.invalid/pandary-valkey@sha256:{'e' * 64}"
    shims = _write_controller_shims(
        tmp_path,
        f"""#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"
case " $* " in
  *" compose version "*) exit 0 ;;
  *" image inspect "*) case "$*" in *{missing_image}*) exit 1 ;; esac; exit 0 ;;
  *" pull "*) exit 1 ;;
esac
exit 0
""",
    )
    environment = _controller_environment(
        tmp_path, fixture, shims, PANDARY_TEST_DOCKER_LOG=str(docker_log)
    )
    completed = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "repair"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode != 0
    assert missing_image in completed.stdout
    assert "not present locally" in completed.stdout
    assert "no registry is reachable" in completed.stdout
    calls = docker_log.read_text(encoding="utf-8").splitlines()
    pulls = [call for call in calls if " pull " in f" {call} "]
    assert len(pulls) == 1
    assert missing_image in pulls[0]


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_backup_failure_resume_skips_digest_pulls_and_restarts_unchanged_release(
    tmp_path: Path,
) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    docker_log = tmp_path / "docker.log"
    shims = _write_controller_shims(
        tmp_path,
        """#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"
case " $* " in
  *" compose version "*) exit 0 ;;
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
  *" image inspect "*) exit 0 ;;
  *" pull "*) printf 'unexpected pull: %s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"; exit 1 ;;
  *" pg_dump "*) exit 1 ;;
esac
exit 0
""",
    )
    environment = _controller_environment(
        tmp_path, fixture, shims, PANDARY_TEST_DOCKER_LOG=str(docker_log)
    )
    completed = subprocess.run(
        ["bash", str(PRODUCTION / "pandaryctl"), "backup"],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode != 0
    assert "backup failed; resuming the unchanged release" in completed.stdout
    calls = docker_log.read_text(encoding="utf-8").splitlines()
    assert not any(" pull " in f" {call} " for call in calls)
    assert any("up -d --no-build --wait postgres valkey" in call for call in calls)
    assert any("up -d --no-build --wait api" in call for call in calls)


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux installer shell path in CI")
def test_install_resumes_after_interruption_before_bootstrap_descriptor(
    tmp_path: Path,
) -> None:
    manifest, digest = _write_release_manifest(tmp_path, "v0.2.0")
    status_path = tmp_path / "auth-status.json"
    docker_log = tmp_path / "docker.log"
    real_python = shutil.which("python3") or "/usr/bin/python3"
    shims = _write_controller_shims(
        tmp_path,
        """#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"
case " $* " in
  *" compose version "*) exit 0 ;;
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
  *" ps --status running -q api "*) printf 'api-unit\\n' ;;
  *" exec "*) cat "$PANDARY_TEST_AUTH_STATUS" 2>/dev/null || true ;;
esac
exit 0
""",
        extra={
            "python3": f"""#!/bin/sh
if [ "${{PANDARY_TEST_FAIL_BOOTSTRAP:-0}}" = "1" ]; then
  case " $* " in
    *"/secrets/bootstrap_token"*) exit 1 ;;
  esac
fi
exec {real_python} "$@"
"""
        },
    )
    install_root = tmp_path / "opt"
    config_dir = tmp_path / "etc"
    data_dir = tmp_path / "data"
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "PANDARYCTL_TEST_ALLOW_NONROOT": "1",
        "PANDARYCTL_ALLOW_CUSTOM_PATHS": "1",
        "PANDARY_INSTALL_ROOT": str(install_root),
        "PANDARY_CONFIG_DIR": str(config_dir),
        "PANDARY_DATA_DIR": str(data_dir),
        "PANDARY_BACKUP_ROOT": str(tmp_path / "backups"),
        "PANDARY_CONTROL_LINK": str(tmp_path / "pandaryctl-link"),
        "PANDARYCTL_LOCK_FILE": str(tmp_path / "pandaryctl.lock"),
        "PANDARY_TEST_DOCKER_LOG": str(docker_log),
        "PANDARY_TEST_AUTH_STATUS": str(status_path),
    }
    command = [
        "bash",
        str(PRODUCTION / "pandaryctl"),
        "install",
        "--manifest",
        str(manifest),
        "--manifest-sha256",
        digest,
        "--tls-mode",
        "http",
        "--public-origin",
        FIXTURE_ORIGIN,
    ]
    failed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_FAIL_BOOTSTRAP": "1"},
    )
    assert failed.returncode != 0
    runtime_path = config_dir / "runtime.env"
    descriptor_path = config_dir / "secrets" / "bootstrap_token"
    assert not descriptor_path.exists()
    assert not runtime_path.exists()
    retried = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_FAIL_BOOTSTRAP": "0"},
    )
    assert retried.returncode == 0, retried.stdout + retried.stderr
    assert descriptor_path.is_file()
    assert runtime_path.is_file()
    marker_path = config_dir / ".key-lifecycle-v2-initialized"
    assert marker_path.is_file()
    original_runtime = runtime_path.read_bytes()
    marker_path.unlink()
    bad_runtime = original_runtime.replace(
        b"PANDARY_RELEASE_VERSION=v0.2.0", b"PANDARY_RELEASE_VERSION=v9.9.9"
    )
    runtime_path.write_bytes(bad_runtime)
    runtime_path.chmod(0o600)
    mismatched = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_FAIL_BOOTSTRAP": "0"},
    )
    assert mismatched.returncode != 0
    assert "repair" in mismatched.stderr
    runtime_path.write_bytes(original_runtime)
    runtime_path.chmod(0o600)
    resumed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_FAIL_BOOTSTRAP": "0"},
    )
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert "resuming an interrupted installation" in resumed.stdout
    assert descriptor_path.is_file()
    assert marker_path.is_file()
    descriptor_path.unlink()
    refused = subprocess.run(
        command,
        capture_output=True,
        text=True,
        env=environment | {"PANDARY_TEST_FAIL_BOOTSTRAP": "0"},
    )
    assert refused.returncode != 0
    assert "repair" in refused.stderr
    assert not descriptor_path.exists()


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux WSL shim path in CI")
def test_wsl_wrapper_strips_crlf_and_preserves_user_command_arguments(tmp_path: Path) -> None:
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        candidate = Path.home() / ".local/bin/pwsh"
        if candidate.exists():
            pwsh = str(candidate)
    if pwsh is None:
        pytest.skip("pwsh is required for the WSL wrapper contract test")
    bundle = tmp_path / "bundle"
    wrapper = bundle / "deploy" / "production" / "pandary-wsl.ps1"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_bytes(
        (PRODUCTION / "pandary-wsl.ps1")
        .read_bytes()
        .replace(b"\r\n", b"\n")
        .replace(b"\n", b"\r\n")
    )
    (bundle / "VERSION").write_text("0.2.0-alpha.1\n", encoding="utf-8")
    _write_shim(bundle / "deploy" / "production" / "pandaryctl", "#!/bin/sh\nexit 0\n")
    shims = tmp_path / "shims"
    shims.mkdir()
    _write_shim(
        shims / "wsl.exe",
        """#!/bin/sh
while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done
shift || true
if [ "$1" = "wslpath" ]; then
  shift
  if [ "$1" = "-a" ]; then shift; fi
  printf '%s\\n' "$1"
  exit 0
fi
if [ "$1" = "bash" ] && [ "$2" = "-lc" ] && [ -n "${PANDARY_TEST_WSL_SCRIPT:-}" ]; then
  printf '%s' "$3" >"$PANDARY_TEST_WSL_SCRIPT"
fi
exec "$@"
""",
    )
    _write_shim(
        shims / "sudo",
        """#!/bin/sh
printf '%s\\n' "$@" >"$PANDARY_TEST_SUDO_ARGS"
exit 0
""",
    )
    _write_shim(shims / "docker", "#!/bin/sh\nexit 0\n")
    sudo_args = tmp_path / "sudo.args"
    script_log = tmp_path / "wsl-script"
    environment = os.environ | {
        "PATH": f"{shims}:{os.environ['PATH']}",
        "HOME": str(tmp_path / "home"),
        "PANDARY_TEST_SUDO_ARGS": str(sudo_args),
        "PANDARY_TEST_WSL_SCRIPT": str(script_log),
    }
    (tmp_path / "home").mkdir()
    completed = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-File",
            str(wrapper),
            "-Distro",
            "Ubuntu",
            "users",
            "list",
        ],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "\r" not in script_log.read_text(encoding="utf-8")
    assert script_log.read_text(encoding="utf-8").splitlines()[0].strip() == "set -euo pipefail"
    recorded = sudo_args.read_text(encoding="utf-8").splitlines()
    assert recorded[0].endswith("/deploy/production/pandaryctl")
    assert recorded[1:] == ["users", "list"]
    completed_status = subprocess.run(
        [
            pwsh,
            "-NoProfile",
            "-File",
            str(wrapper),
            "-Distro",
            "Ubuntu",
            "status",
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        env=environment,
    )
    assert completed_status.returncode == 0, completed_status.stdout + completed_status.stderr
    recorded_status = sudo_args.read_text(encoding="utf-8").splitlines()
    assert recorded_status[1:] == ["status", "--dry-run", "--disable-discovery"]


def _lifecycle_docker_script() -> str:
    return """#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"
if [ -n "${PANDARY_TEST_HANG_MARKER:-}" ] && [ ! -e "$PANDARY_TEST_HANG_MARKER" ] &&
  printf '%s' "$*" | grep -Fq -- "$PANDARY_TEST_HANG_TEXT"; then
  printf '%s\\n' "$$" >"$PANDARY_TEST_HANG_MARKER"
  exec /bin/sleep 300
fi
case " $* " in
  *" compose version "*) exit 0 ;;
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    exit 0
    ;;
  *" image inspect "*) exit 0 ;;
  *" pg_dump "*) printf '%s\\n' 'fixture dump'; exit 0 ;;
  *" pg_dumpall "*) printf '%s\\n' '-- globals'; exit 0 ;;
  *" -Atqc SELECT 1"*) printf '1\\n'; exit 0 ;;
  *" psql "*|*" pg_restore "*) cat >/dev/null 2>&1 || true; exit 0 ;;
esac
exit 0
"""


def _wait_for_marker(marker: Path, process: subprocess.Popen[str]) -> None:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if marker.exists():
            return
        if process.poll() is not None:
            break
        time.sleep(0.05)
    raise AssertionError("the interrupted lifecycle phase did not reach its hang marker")


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
@pytest.mark.parametrize(
    ("signal_number", "signal_name", "expected_exit"),
    (
        (signal.SIGTERM, "TERM", 143),
        (signal.SIGINT, "INT", 130),
        (signal.SIGHUP, "HUP", 129),
    ),
)
def test_interrupted_upgrade_restores_paired_backup(
    tmp_path: Path, signal_number: int, signal_name: str, expected_exit: int
) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    original_runtime = fixture["runtime_path"].read_bytes()
    manifest, manifest_digest = _write_release_manifest(tmp_path, "v0.3.0")
    docker_log = tmp_path / "docker.log"
    marker = tmp_path / "upgrade-marker"
    shims = _write_controller_shims(tmp_path, _lifecycle_docker_script())
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(docker_log),
        PANDARY_TEST_HANG_MARKER=str(marker),
        PANDARY_TEST_HANG_TEXT="--profile maintenance run --rm --no-deps -T migrate",
    )
    process = subprocess.Popen(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "upgrade",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            manifest_digest,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    try:
        _wait_for_marker(marker, process)
        process.send_signal(signal_number)
        stdout, stderr = process.communicate(timeout=90)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == expected_exit, (stdout, stderr)
    assert f"received SIG{signal_name} during upgrade; restoring the paired backup" in stdout
    assert "the interrupted upgrade's paired backup was restored" in stdout
    assert fixture["runtime_path"].read_bytes() == original_runtime
    assert os.readlink(fixture["install_root"] / "current") == "releases/v0.2.0/bundle"
    assert not (fixture["install_root"] / "releases" / "v0.3.0").exists()
    backups = [path for path in fixture["backup_root"].iterdir() if path.is_dir()]
    assert len(backups) == 1


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_interrupted_key_rotation_restores_paired_backup(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    original_runtime = fixture["runtime_path"].read_bytes()
    keyring_path = fixture["secrets_dir"] / "vault_keyring.json"
    original_keyring = keyring_path.read_bytes()
    docker_log = tmp_path / "docker.log"
    marker = tmp_path / "rotation-marker"
    shims = _write_controller_shims(tmp_path, _lifecycle_docker_script())
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(docker_log),
        PANDARY_TEST_HANG_MARKER=str(marker),
        PANDARY_TEST_HANG_TEXT="--entrypoint /bin/sh api",
    )
    process = subprocess.Popen(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "rotate-vault",
            "--new-key-id",
            "vault-next",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    try:
        _wait_for_marker(marker, process)
        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=90)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == 143, (stdout, stderr)
    assert "received SIGTERM during vault key rotation; restoring the paired backup" in stdout
    assert "the interrupted vault key rotation's paired backup was restored" in stdout
    assert fixture["runtime_path"].read_bytes() == original_runtime
    assert keyring_path.read_bytes() == original_keyring


def _kill_test_processes(root: Path) -> None:
    needle = str(root).encode()
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        pid = int(proc.name)
        if pid == os.getpid():
            continue
        try:
            environ = (proc / "environ").read_bytes()
        except OSError:
            continue
        if needle in environ:
            with suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)


def _pty_exchange(
    argv: list[str], environment: dict[str, str], *, timeout: float, action: Any
) -> tuple[int | None, bytes]:
    bash = shutil.which("bash")
    assert bash is not None
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(bash, ["bash", *argv], environment)
    output = bytearray()
    status: int | None = None
    deadline = time.monotonic() + timeout
    try:
        action(pid, fd, output)
        while time.monotonic() < deadline:
            readable, _, _ = select.select([fd], [], [], 0.1)
            if readable:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    chunk = b""
                output.extend(chunk)
            waited, wait_status = os.waitpid(pid, os.WNOHANG)
            if waited:
                status = os.waitstatus_to_exitcode(wait_status)
                break
        return status, bytes(output)
    finally:
        if status is None:
            with suppress(ProcessLookupError):
                os.killpg(pid, signal.SIGKILL)
            with suppress(OSError):
                subprocess.run(["pkill", "-KILL", "-s", str(pid)], check=False)
            with suppress(ChildProcessError):
                os.waitpid(pid, 0)
            install_root = environment.get("PANDARY_INSTALL_ROOT")
            if install_root:
                _kill_test_processes(Path(install_root))
        os.close(fd)


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_upgrade_under_terminal_does_not_stop_on_tty_io(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    manifest, manifest_digest = _write_release_manifest(tmp_path, "v0.3.0")
    docker_script = _lifecycle_docker_script().replace(
        'case " $* " in',
        """case " $* " in
  *" run --rm "*) if [ -t 0 ]; then stty -echo; stty echo; fi; exit 0 ;;""",
        1,
    )
    auth_status = tmp_path / "auth-status.json"
    auth_status.write_text(
        json.dumps(
            {
                "bootstrapped": False,
                "bootstrap_token_required": True,
                "bootstrap_available": True,
                "bootstrap_state": "available",
                "expires_at": fixture["expires_at"],
                "installation_id": fixture["identity"],
                "canonical_origin": fixture["origin"],
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    docker_script = docker_script.replace(
        'case " $* " in',
        """case " $* " in
  *" ps --status running -q api "*) printf 'api-unit\\n' ;;
  *" exec -T --user 10001:10001 api "*) cat "$PANDARY_TEST_AUTH_STATUS" ;;""",
        1,
    )
    shims = _write_controller_shims(tmp_path, docker_script)
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_TEST_AUTH_STATUS=str(auth_status),
    )

    def no_op(_pid: int, _fd: int, _output: bytearray) -> None:
        return None

    status, output = _pty_exchange(
        [
            str(PRODUCTION / "pandaryctl"),
            "upgrade",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            manifest_digest,
        ],
        environment,
        timeout=40,
        action=no_op,
    )
    text = output.decode(errors="replace")
    assert status == 0, text
    assert "Pandary upgraded to v0.3.0" in text
    assert "PANDARY_RELEASE_VERSION=v0.3.0" in fixture["runtime_path"].read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_pty_ctrl_c_restores_upgrade_and_logs_recovery(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    original_runtime = fixture["runtime_path"].read_bytes()
    manifest, manifest_digest = _write_release_manifest(tmp_path, "v0.3.0")
    marker = tmp_path / "pty-hang-marker"
    shims = _write_controller_shims(tmp_path, _lifecycle_docker_script())
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_TEST_HANG_MARKER=str(marker),
        PANDARY_TEST_HANG_TEXT="--profile maintenance run --rm --no-deps -T migrate",
    )

    def interrupt(_pid: int, fd: int, _output: bytearray) -> None:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and not marker.exists():
            time.sleep(0.05)
        assert marker.exists(), "upgrade did not reach its migrate step"
        os.write(fd, b"\x03")

    status, output = _pty_exchange(
        [
            str(PRODUCTION / "pandaryctl"),
            "upgrade",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            manifest_digest,
        ],
        environment,
        timeout=50,
        action=interrupt,
    )
    text = output.decode(errors="replace")
    assert status == 130, text
    assert "received SIGINT during upgrade; restoring the paired backup" in text
    assert "recovery log:" in text
    assert fixture["runtime_path"].read_bytes() == original_runtime
    logs = list(fixture["backup_root"].glob("pandaryctl-recovery-*.log"))
    assert len(logs) == 1
    assert "backup restore completed" in logs[0].read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_signal_recovery_survives_closed_output_and_repeated_signal(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    original_runtime = fixture["runtime_path"].read_bytes()
    manifest, manifest_digest = _write_release_manifest(tmp_path, "v0.3.0")
    migrate_marker = tmp_path / "upgrade-marker"
    restore_marker = tmp_path / "restore-marker"
    restore_release = tmp_path / "restore-release"
    docker_script = _lifecycle_docker_script().replace(
        'case " $* " in',
        """case " $* " in
  *" psql "*"DROP DATABASE"*)
    printf '%s\\n' "$$" >"$PANDARY_TEST_RESTORE_MARKER"
    while [ ! -e "$PANDARY_TEST_RESTORE_RELEASE" ]; do /bin/sleep 0.05; done
    exit 0
    ;;
  *" pg_restore "*) cat >/dev/null 2>&1 || true; exit 0 ;;""",
        1,
    )
    shims = _write_controller_shims(tmp_path, docker_script)
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_TEST_HANG_MARKER=str(migrate_marker),
        PANDARY_TEST_HANG_TEXT="--profile maintenance run --rm --no-deps -T migrate",
        PANDARY_TEST_RESTORE_MARKER=str(restore_marker),
        PANDARY_TEST_RESTORE_RELEASE=str(restore_release),
    )
    reader, writer = os.pipe()
    process = subprocess.Popen(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "upgrade",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            manifest_digest,
        ],
        stdout=writer,
        stderr=writer,
        env=environment,
    )
    os.close(writer)
    try:
        _wait_for_marker(migrate_marker, process)
        os.close(reader)
        reader = -1
        process.send_signal(signal.SIGTERM)
        _wait_for_marker(restore_marker, process)
        process.send_signal(signal.SIGINT)
        time.sleep(0.2)
        assert process.poll() is None
        restore_release.write_text("release\n", encoding="utf-8")
        returncode = process.wait(timeout=90)
    finally:
        restore_release.write_text("release\n", encoding="utf-8")
        if reader >= 0:
            os.close(reader)
        if process.poll() is None:
            process.kill()
            process.wait()
    assert returncode == 143
    assert fixture["runtime_path"].read_bytes() == original_runtime
    assert os.readlink(fixture["install_root"] / "current") == "releases/v0.2.0/bundle"
    logs = list(fixture["backup_root"].glob("pandaryctl-recovery-*.log"))
    assert len(logs) == 1
    log_text = logs[0].read_text(encoding="utf-8")
    assert "received SIGTERM during upgrade; restoring the paired backup" in log_text
    assert "backup restore completed; there were no erasure ledger entries to replay" in log_text
    assert "the interrupted upgrade's paired backup was restored" in log_text


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_interrupted_restore_removes_staging_and_restores_safety_backup(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    original_runtime = fixture["runtime_path"].read_bytes()
    backup = _write_backup_fixture(fixture, tmp_path / "source-backup")
    restore_tmp = tmp_path / "restore-tmp"
    restore_tmp.mkdir()
    marker = tmp_path / "restore-hang-marker"
    shims = _write_controller_shims(tmp_path, _lifecycle_docker_script())
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        TMPDIR=str(restore_tmp),
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_TEST_HANG_MARKER=str(marker),
        PANDARY_TEST_HANG_TEXT="stop -t 120 postgres valkey",
    )
    process = subprocess.Popen(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "restore",
            "--from",
            str(backup),
            "--confirm-instance-id",
            fixture["identity"],
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
    )
    try:
        _wait_for_marker(marker, process)
        staged_before = list(restore_tmp.glob("pandary-restore.*"))
        assert staged_before and (staged_before[0] / "config").is_dir()
        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=90)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    assert process.returncode == 143, (stdout, stderr)
    assert list(restore_tmp.iterdir()) == []
    assert fixture["runtime_path"].read_bytes() == original_runtime
    assert "the interrupted restore's pre-restore safety backup was restored" in stdout


def test_ci_runs_for_pull_requests_with_siglip_android36_and_dependency_scans() -> None:
    ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    ci = yaml.safe_load(ci_text)
    trigger = ci.get(True) if True in ci else ci.get("on")
    assert trigger == {
        "pull_request": None,
        "push": {"branches": ["main"]},
        "workflow_dispatch": None,
    }
    # Anybody can open a pull request, so its run can only read.
    assert ci["permissions"] == {"contents": "read"}
    jobs = ci["jobs"]
    siglip = jobs["siglip-embedding-server"]
    siglip_steps = "\n".join(str(step.get("run", "")) for step in siglip["steps"])
    assert "uv sync --locked" in siglip_steps
    assert "uv run --locked pytest" in siglip_steps
    assert "docker build" in siglip_steps
    assert "tools/siglip-embedding-server" in siglip_steps
    android_matrix = jobs["android"]["strategy"]["matrix"]["include"]
    assert {entry["api-level"] for entry in android_matrix} == {30, 36}
    dependency_text = yaml.safe_dump(jobs["dependencies"])
    assert "pip-audit" in dependency_text
    assert "pnpm audit" in dependency_text
    assert "osv-scanner" in dependency_text
    assert "releaseRuntimeClasspath" in dependency_text
    assert "app/gradle.lockfile" in dependency_text


def test_release_publication_waits_for_tag_on_main_and_verification() -> None:
    release_text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    release = yaml.safe_load(release_text)
    assert release["jobs"]["publish"]["needs"] == "verify"
    verify = release["jobs"]["verify"]
    assert verify["permissions"] == {"contents": "read"}
    verify_steps = "\n".join(str(step.get("run", "")) for step in verify["steps"])
    assert "git merge-base --is-ancestor" in verify_steps
    assert "origin/main" in verify_steps
    assert "sh scripts/verify.sh" in verify_steps
    assert release_text.index("Require the release tag commit to be on main") < release_text.index(
        "Publish immutable production images and bundle"
    )


def _pty_run(
    argv: list[str],
    environment: dict[str, str],
    *,
    timeout: float,
    actions: list[tuple[Any, Any]] | None = None,
    tostop: bool = False,
) -> tuple[int | None, str]:
    bash = shutil.which("bash")
    assert bash is not None
    pid, fd = pty.fork()
    if pid == 0:
        if tostop:
            attributes = termios.tcgetattr(0)
            attributes[3] |= termios.TOSTOP
            termios.tcsetattr(0, termios.TCSANOW, attributes)
        os.execve(bash, ["bash", *argv], environment)
    output = bytearray()
    status: int | None = None
    deadline = time.monotonic() + timeout
    pending = list(actions or [])
    try:
        while time.monotonic() < deadline:
            readable, _, _ = select.select([fd], [], [], 0.05)
            if readable:
                with suppress(OSError):
                    output.extend(os.read(fd, 65536))
            if pending and pending[0][0]():
                pending.pop(0)[1](fd)
            waited, wait_status = os.waitpid(pid, os.WNOHANG)
            if waited:
                status = os.waitstatus_to_exitcode(wait_status)
                break
        return status, output.decode(errors="replace")
    finally:
        if status is None:
            with suppress(ProcessLookupError):
                os.killpg(pid, signal.SIGKILL)
            with suppress(OSError):
                subprocess.run(["pkill", "-KILL", "-s", str(pid)], check=False)
            with suppress(ChildProcessError):
                os.waitpid(pid, 0)
            install_root = environment.get("PANDARY_INSTALL_ROOT")
            if install_root:
                _kill_test_processes(Path(install_root))
        os.close(fd)


def _write_signal_aware_docker_shim(tmp_path: Path, shims: Path, docker_script: str) -> None:
    implementation = tmp_path / "docker-implementation.sh"
    _write_shim(implementation, docker_script)
    _write_shim(
        shims / "docker",
        f"""#!{sys.executable}
import os
import signal
import subprocess
import sys

cancel_log = os.environ.get("PANDARY_TEST_CANCEL_LOG")
child = None


def cancelled(signum, _frame):
    if cancel_log:
        with open(cancel_log, "a", encoding="utf-8") as handle:
            handle.write("cancelled " + str(signum) + " " + " ".join(sys.argv[1:]) + "\\n")
    if child is not None:
        try:
            child.kill()
        except OSError:
            pass
    os._exit(130)


signal.signal(signal.SIGINT, cancelled)
signal.signal(signal.SIGTERM, cancelled)
child = subprocess.Popen(["/bin/sh", {str(implementation)!r}, *sys.argv[1:]])
raise SystemExit(child.wait())
""",
    )


def _api_status_file(tmp_path: Path, fixture: dict[str, Any]) -> Path:
    status = tmp_path / "auth-status.json"
    status.write_text(
        json.dumps(
            {
                "bootstrapped": False,
                "bootstrap_token_required": True,
                "bootstrap_available": True,
                "bootstrap_state": "available",
                "expires_at": fixture["expires_at"],
                "installation_id": fixture["identity"],
                "canonical_origin": fixture["origin"],
            },
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )
    return status


_RESTORE_GATE = """  *" psql "*"DROP DATABASE"*)
    printf '%s\\n' "$$" >"$PANDARY_TEST_RESTORE_MARKER"
    while [ ! -e "$PANDARY_TEST_RESTORE_RELEASE" ]; do /bin/sleep 0.05; done
    exit 0
    ;;
"""


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_pty_double_ctrl_c_does_not_abort_signal_path_restore(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    original_runtime = fixture["runtime_path"].read_bytes()
    manifest, digest = _write_release_manifest(tmp_path, "v0.3.0")
    migrate_marker = tmp_path / "migrate-marker"
    restore_marker = tmp_path / "restore-marker"
    restore_release = tmp_path / "restore-release"
    cancel_log = tmp_path / "cancel.log"
    docker_script = _lifecycle_docker_script().replace(
        'case " $* " in',
        'case " $* " in\n' + _RESTORE_GATE,
        1,
    )
    shims = _write_controller_shims(tmp_path, docker_script)
    _write_signal_aware_docker_shim(tmp_path, shims, docker_script)
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_TEST_CANCEL_LOG=str(cancel_log),
        PANDARY_TEST_HANG_MARKER=str(migrate_marker),
        PANDARY_TEST_HANG_TEXT="--profile maintenance run --rm --no-deps -T migrate",
        PANDARY_TEST_RESTORE_MARKER=str(restore_marker),
        PANDARY_TEST_RESTORE_RELEASE=str(restore_release),
    )
    second_sent: dict[str, float] = {}

    def send_second(fd: int) -> None:
        os.write(fd, b"\x03")
        second_sent["at"] = time.monotonic()

    actions = [
        (migrate_marker.exists, lambda fd: os.write(fd, b"\x03")),
        (restore_marker.exists, send_second),
        (
            lambda: "at" in second_sent and time.monotonic() - second_sent["at"] > 0.5,
            lambda _fd: restore_release.write_text("go\n", encoding="utf-8"),
        ),
    ]
    try:
        status, text = _pty_run(
            [
                str(PRODUCTION / "pandaryctl"),
                "upgrade",
                "--manifest",
                str(manifest),
                "--manifest-sha256",
                digest,
            ],
            environment,
            timeout=60,
            actions=actions,
        )
    finally:
        restore_release.write_text("go\n", encoding="utf-8")
    assert status == 130, text
    assert "received SIGINT during upgrade; restoring the paired backup" in text
    assert "the interrupted upgrade's paired backup was restored" in text
    assert fixture["runtime_path"].read_bytes() == original_runtime
    assert os.readlink(fixture["install_root"] / "current") == "releases/v0.2.0/bundle"
    if cancel_log.exists():
        assert "DROP DATABASE" not in cancel_log.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_pty_ctrl_c_does_not_abort_failure_path_restore(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    original_runtime = fixture["runtime_path"].read_bytes()
    manifest, digest = _write_release_manifest(tmp_path, "v0.3.0")
    restore_marker = tmp_path / "restore-marker"
    restore_release = tmp_path / "restore-release"
    cancel_log = tmp_path / "cancel.log"
    extra = (
        """  *" run --rm --no-deps -T migrate "*) exit 1 ;;
"""
        + _RESTORE_GATE
    )
    docker_script = _lifecycle_docker_script().replace(
        'case " $* " in',
        'case " $* " in\n' + extra,
        1,
    )
    shims = _write_controller_shims(tmp_path, docker_script)
    _write_signal_aware_docker_shim(tmp_path, shims, docker_script)
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_TEST_CANCEL_LOG=str(cancel_log),
        PANDARY_TEST_RESTORE_MARKER=str(restore_marker),
        PANDARY_TEST_RESTORE_RELEASE=str(restore_release),
    )
    interrupted = False

    def interrupt(fd: int) -> None:
        nonlocal interrupted
        if not interrupted:
            os.write(fd, b"\x03")
            interrupted = True

    actions = [
        (restore_marker.exists, interrupt),
        (
            lambda: interrupted,
            lambda _fd: (
                time.sleep(0.4),
                restore_release.write_text("go\n", encoding="utf-8"),
            ),
        ),
    ]
    try:
        status, text = _pty_run(
            [
                str(PRODUCTION / "pandaryctl"),
                "upgrade",
                "--manifest",
                str(manifest),
                "--manifest-sha256",
                digest,
            ],
            environment,
            timeout=60,
            actions=actions,
        )
    finally:
        restore_release.write_text("go\n", encoding="utf-8")
    assert status == 1, text
    assert "the failed upgrade's paired backup was restored" in text
    assert "protected restore PGID" in text
    assert "kill -KILL -- -" in text
    assert fixture["runtime_path"].read_bytes() == original_runtime
    assert os.readlink(fixture["install_root"] / "current") == "releases/v0.2.0/bundle"
    if cancel_log.exists():
        assert "DROP DATABASE" not in cancel_log.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_pty_stty_tostop_upgrade_succeeds(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    manifest, digest = _write_release_manifest(tmp_path, "v0.3.0")
    docker_script = _lifecycle_docker_script().replace(
        'case " $* " in',
        """case " $* " in
  *" ps --status running -q api "*) printf 'api-unit\\n' ;;
  *" exec -T --user 10001:10001 api "*) cat "$PANDARY_TEST_AUTH_STATUS" ;;""",
        1,
    )
    shims = _write_controller_shims(tmp_path, docker_script)
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_TEST_AUTH_STATUS=str(_api_status_file(tmp_path, fixture)),
    )
    status, text = _pty_run(
        [
            str(PRODUCTION / "pandaryctl"),
            "upgrade",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            digest,
        ],
        environment,
        timeout=40,
        tostop=True,
    )
    assert status == 0, text
    assert "Pandary upgraded to v0.3.0" in text
    assert "PANDARY_RELEASE_VERSION=v0.3.0" in fixture["runtime_path"].read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_pty_users_create_keeps_terminal_stdin(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    docker_log = tmp_path / "docker.log"
    shims = _write_controller_shims(
        tmp_path,
        """#!/bin/sh
printf '%s\\n' "$*" >>"$PANDARY_TEST_DOCKER_LOG"
case " $* " in
  *" --profile * config --services "*)
    printf '%s\\n' postgres valkey migrate api worker dispatcher maintenance web edge discovery
    ;;
  *" run "*)
    if printf '%s' " $* " | grep -q -- " -T "; then
      printf '%s\\n' "compose run disabled the terminal" >&2
      exit 1
    fi
    if [ -t 0 ]; then
      printf '{"email":"person@example.test"}\\n'
      exit 0
    fi
    printf '%s\\n' "container stdin is not a terminal" >&2
    exit 1
    ;;
esac
exit 0
""",
    )
    environment = _controller_environment(
        tmp_path, fixture, shims, PANDARY_TEST_DOCKER_LOG=str(docker_log)
    )
    status, text = _pty_run(
        [
            str(PRODUCTION / "pandaryctl"),
            "users",
            "create",
            "person@example.test",
            "--workspace",
            "home",
        ],
        environment,
        timeout=30,
    )
    assert status == 0, text
    assert "person@example.test" in text
    assert " -T " not in f" {docker_log.read_text(encoding='utf-8').rstrip()} "


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_restore_dry_run_ignores_ambient_staging_path(tmp_path: Path) -> None:
    fixture = _write_installed_controller_fixture(tmp_path)
    backup = _write_backup_fixture(fixture, tmp_path / "source-backup")
    victim = tmp_path / "operator-staging"
    victim.mkdir()
    (victim / "keep-me").write_text("precious\n", encoding="utf-8")
    shims = _write_controller_shims(tmp_path, _lifecycle_docker_script())
    environment = _controller_environment(
        tmp_path,
        fixture,
        shims,
        TMPDIR=str(tmp_path / "restore-tmp"),
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_RESTORE_STAGING_DIR=str(victim),
    )
    (tmp_path / "restore-tmp").mkdir()
    completed = subprocess.run(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "restore",
            "--dry-run",
            "--from",
            str(backup),
            "--confirm-instance-id",
            fixture["identity"],
        ],
        capture_output=True,
        text=True,
        env=environment,
        timeout=120,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert (victim / "keep-me").read_text(encoding="utf-8") == "precious\n"
    assert "restore database, Valkey, media" in completed.stdout


def _phase_leader(root: Path) -> int | None:
    """The PID of the running phase whose environment mentions this test's root."""

    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        try:
            if str(root).encode() not in (process / "environ").read_bytes():
                continue
            fields = (process / "stat").read_text().rsplit(")", 1)[1].split()
            command = (process / "cmdline").read_bytes()
        except OSError:
            continue
        # Fields after the command name: state, parent, process group, session.
        leads_session = fields[2] == fields[3] == process.name
        if leads_session and b"pandary-phase-runner" in command:
            return int(process.name)
    return None


def _start_upgrade(
    tmp_path: Path, docker_script: str, **extra: str
) -> tuple[dict[str, Any], subprocess.Popen[str]]:
    fixture = _write_installed_controller_fixture(tmp_path)
    manifest, digest = _write_release_manifest(tmp_path, "v0.3.0")
    environment = _controller_environment(
        tmp_path,
        fixture,
        _write_controller_shims(tmp_path, docker_script),
        PANDARY_TEST_DOCKER_LOG=str(tmp_path / "docker.log"),
        PANDARY_TEST_ROOT=str(tmp_path),
        **extra,
    )
    process = subprocess.Popen(
        [
            "bash",
            str(PRODUCTION / "pandaryctl"),
            "upgrade",
            "--manifest",
            str(manifest),
            "--manifest-sha256",
            digest,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=environment,
        start_new_session=True,
    )
    return fixture, process


def _docker_script_with(*cases: str) -> str:
    return _lifecycle_docker_script().replace(
        'case " $* " in', 'case " $* " in\n' + "\n".join(cases), 1
    )


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
@pytest.mark.parametrize("signal_number", (signal.SIGTERM, signal.SIGHUP))
def test_killed_upgrade_phase_is_never_reported_as_success(
    tmp_path: Path, signal_number: int
) -> None:
    marker = tmp_path / "upgrade-marker"
    fixture, process = _start_upgrade(
        tmp_path,
        _lifecycle_docker_script(),
        PANDARY_TEST_HANG_MARKER=str(marker),
        PANDARY_TEST_HANG_TEXT="--profile maintenance run --rm --no-deps -T migrate",
    )
    try:
        _wait_for_marker(marker, process)
        leader = _phase_leader(tmp_path)
        assert leader is not None
        os.killpg(leader, signal_number)
        text, _ = process.communicate(timeout=60)
    finally:
        _kill_test_processes(tmp_path)
    assert process.returncode != 0, text
    assert "Pandary upgraded to" not in text
    assert "the failed upgrade's paired backup was restored" in text
    assert os.readlink(fixture["install_root"] / "current") == "releases/v0.2.0/bundle"


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_restore_waits_for_the_children_of_a_killed_phase(tmp_path: Path) -> None:
    marker = tmp_path / "migrating"
    fixture, process = _start_upgrade(
        tmp_path,
        _docker_script_with(
            '  *" run --rm --no-deps -T migrate "*)',
            '    : >"$PANDARY_TEST_ROOT/migrating"',
            "    trap '' TERM",
            '    while :; do date +%s.%N >"$PANDARY_TEST_ROOT/still-writing"; sleep 0.05; done ;;',
            '  *"DROP DATABASE"*)',
            '    cp "$PANDARY_TEST_ROOT/still-writing" "$PANDARY_TEST_ROOT/seen-first"; sleep 0.5',
            '    cp "$PANDARY_TEST_ROOT/still-writing" "$PANDARY_TEST_ROOT/seen-second"; exit 0 ;;',
        ),
    )
    try:
        _wait_for_marker(marker, process)
        leader = _phase_leader(tmp_path)
        assert leader is not None
        os.kill(leader, signal.SIGKILL)
        text, _ = process.communicate(timeout=90)
    finally:
        _kill_test_processes(tmp_path)
    assert process.returncode != 0, text
    assert "the failed upgrade's paired backup was restored" in text
    # Nothing from the upgrade was still writing while the database was replaced.
    assert (tmp_path / "seen-first").read_text() == (tmp_path / "seen-second").read_text()
    assert os.readlink(fixture["install_root"] / "current") == "releases/v0.2.0/bundle"


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
def test_phase_outlives_a_killed_launcher(tmp_path: Path) -> None:
    marker = tmp_path / "migrating"
    release = tmp_path / "release"
    fixture, process = _start_upgrade(
        tmp_path,
        _docker_script_with(
            '  *" run --rm --no-deps -T migrate "*)',
            '    : >"$PANDARY_TEST_ROOT/migrating"',
            '    while [ ! -e "$PANDARY_TEST_ROOT/release" ]; do sleep 0.05; done',
            '    printf "migration finished\\n" >>"$PANDARY_TEST_DOCKER_LOG"; exit 1 ;;',
        ),
    )
    try:
        _wait_for_marker(marker, process)
        leader = _phase_leader(tmp_path)
        assert leader is not None
        launcher = int(Path(f"/proc/{leader}/stat").read_text().rsplit(")", 1)[1].split()[1])
        calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
        os.kill(launcher, signal.SIGTERM)
        time.sleep(4)
        # No restore may begin while the migration is still running.
        assert (tmp_path / "docker.log").read_text(encoding="utf-8") == calls
        release.touch()
        text, _ = process.communicate(timeout=60)
    finally:
        release.touch()
        _kill_test_processes(tmp_path)
    log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert process.returncode != 0, text
    assert log.index("migration finished") < log.index("DROP DATABASE")
    assert "the failed upgrade's paired backup was restored" in text
    assert os.readlink(fixture["install_root"] / "current") == "releases/v0.2.0/bundle"


@pytest.mark.skipif(os.name == "nt", reason="exercise the Linux controller shell path in CI")
@pytest.mark.parametrize(
    ("migration_failure", "stop_failure", "expected"),
    (
        (
            'touch "$PANDARY_TEST_ROOT/failed"; exit 1',
            '[ ! -e "$PANDARY_TEST_ROOT/failed" ] || exit 1; exit 0',
            None,
        ),
        (
            'printf tampered >>"$(ls "$PANDARY_TEST_ROOT"/backup-root/*/pandary.dump)"; exit 1',
            "exit 0",
            "backup checksum verification failed: pandary.dump",
        ),
    ),
    ids=("services-cannot-stop", "backup-altered"),
)
def test_restore_that_did_not_happen_is_not_reported_as_restored(
    tmp_path: Path, migration_failure: str, stop_failure: str, expected: str | None
) -> None:
    fixture, process = _start_upgrade(
        tmp_path,
        _docker_script_with(
            f'  *" run --rm --no-deps -T migrate "*) {migration_failure} ;;',
            f'  *" stop -t 120 "*) {stop_failure} ;;',
        ),
    )
    try:
        text, _ = process.communicate(timeout=60)
    finally:
        _kill_test_processes(tmp_path)
    assert process.returncode != 0, text
    assert "automatic paired restore also failed; preserve" in text
    assert "backup was restored" not in text
    if expected is not None:
        assert expected in text
    assert "DROP DATABASE" not in (tmp_path / "docker.log").read_text(encoding="utf-8")
    # The failed release is still the active one, so its files must stay.
    assert (fixture["install_root"] / "releases" / "v0.3.0").exists()
