from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

from pandary.compose_setup import create_secrets, setup_code
from pandary.config import Settings, load_keyring_file

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 24, 20, 0, tzinfo=UTC)


def _settings(media: Path, origin: str = "https://pandary.example") -> Settings:
    return Settings.model_validate(
        {"environment": "development", "web_origin": origin, "media_root": media}
    )


def test_secrets_are_created_once(tmp_path: Path) -> None:
    create_secrets(tmp_path)
    first = {path.name: path.read_text(encoding="utf-8") for path in tmp_path.iterdir()}
    create_secrets(tmp_path)

    assert set(first) == {"db_password", "vault_keyring", "auth_keyring"}
    assert {path.name: path.read_text(encoding="utf-8") for path in tmp_path.iterdir()} == first
    vault = load_keyring_file(tmp_path / "vault_keyring", environment="production")
    auth = load_keyring_file(tmp_path / "auth_keyring", environment="production")
    assert set(vault) == {"vault-v1"}
    assert set(auth) == {"auth-v1"}
    assert vault["vault-v1"] != auth["auth-v1"]


@pytest.mark.parametrize(
    ("later", "origin", "same"),
    [
        (timedelta(hours=23), "https://pandary.example", True),
        (timedelta(hours=25), "https://pandary.example", False),
        (timedelta(hours=1), "https://other.example", False),
    ],
)
def test_the_setup_code_lasts_a_day_and_belongs_to_one_address(
    tmp_path: Path, later: timedelta, origin: str, same: bool
) -> None:
    file = tmp_path / "bootstrap_token"
    first = setup_code(file, _settings(tmp_path / "media"), now=NOW)
    again = setup_code(file, _settings(tmp_path / "media", origin), now=NOW + later)

    assert (again == first) is same


def test_only_the_web_container_is_reachable_and_versions_agree() -> None:
    document = yaml.safe_load((ROOT / "deploy/compose/compose.yaml").read_text(encoding="utf-8"))
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    services = document["services"]

    assert [name for name, service in services.items() if "ports" in service] == ["web"]
    assert services["web"]["ports"] == ["${PANDARY_BIND:-127.0.0.1:8080}:80"]
    for name, service in services.items():
        if name != "valkey":
            assert service["image"].endswith(f":${{PANDARY_VERSION:-{version}}}"), name
