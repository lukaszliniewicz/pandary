"""Fail when a release-facing Pandary version drifts from the root VERSION file."""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(
    r"(?P<base>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<phase>alpha|beta|rc)\.(?P<number>0|[1-9]\d*))?\Z"
)


def canonical_version() -> tuple[str, str]:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    match = SEMVER.fullmatch(version)
    if match is None:
        raise ValueError("VERSION must be X.Y.Z or X.Y.Z-(alpha|beta|rc).N")
    base = f"{match['base']}.{match['minor']}.{match['patch']}"
    phase = match["phase"]
    if phase is None:
        return version, base
    pep_phase = {"alpha": "a", "beta": "b", "rc": "rc"}[phase]
    return version, f"{base}{pep_phase}{match['number']}"


def json_version(path: str) -> str:
    payload = json.loads((ROOT / path).read_text(encoding="utf-8"))
    value = payload.get("version")
    if not isinstance(value, str):
        raise ValueError(f"{path} has no string version")
    return value


def toml_version(path: str) -> str:
    with (ROOT / path).open("rb") as handle:
        payload = tomllib.load(handle)
    value = payload.get("project", {}).get("version")
    if not isinstance(value, str):
        raise ValueError(f"{path} has no project.version")
    return value


def extracted_version(path: str, pattern: str) -> str:
    source = (ROOT / path).read_text(encoding="utf-8")
    match = re.search(pattern, source)
    if match is None:
        raise ValueError(f"{path} has no release version declaration")
    return match.group(1)


def compose_version(path: str) -> str:
    source = (ROOT / path).read_text(encoding="utf-8")
    versions = set(re.findall(r"\$\{PANDARY_VERSION:-([^}]+)\}", source))
    if len(versions) != 1:
        raise ValueError(f"{path} must name one release, found {sorted(versions)}")
    return versions.pop()


def main() -> int:
    canonical, pep440 = canonical_version()
    actual = {
        "pyproject.toml": toml_version("pyproject.toml"),
        "services/api/pyproject.toml": toml_version("services/api/pyproject.toml"),
        "package.json": json_version("package.json"),
        "apps/web/package.json": json_version("apps/web/package.json"),
        "packages/contracts/package.json": json_version("packages/contracts/package.json"),
        "services/api/src/pandary/__init__.py": extracted_version(
            "services/api/src/pandary/__init__.py", r'__version__\s*=\s*"([^"]+)"'
        ),
        "apps/android/app/build.gradle.kts": extracted_version(
            "apps/android/app/build.gradle.kts", r'versionName\s*=\s*"([^"]+)"'
        ),
        "deploy/compose/compose.yaml": compose_version("deploy/compose/compose.yaml"),
        "packages/contracts/openapi.json": json.loads(
            (ROOT / "packages/contracts/openapi.json").read_text(encoding="utf-8")
        )["info"]["version"],
    }
    expected = dict.fromkeys(actual, canonical)
    expected["pyproject.toml"] = pep440
    expected["services/api/pyproject.toml"] = pep440
    failures = [
        f"{path}: expected {expected[path]!r}, found {value!r}"
        for path, value in actual.items()
        if value != expected[path]
    ]
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    if f"## {canonical}" not in changelog:
        failures.append(
            f"CHANGELOG.md: no section for {canonical}, the release takes its notes there"
        )
    if failures:
        print("Pandary release versions are inconsistent:", file=sys.stderr)
        for failure in failures:
            print(f"- {failure}", file=sys.stderr)
        return 1
    print(f"Pandary release versions agree on {canonical} ({pep440} for Python metadata).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
