"""Validate Pandary's local documentation structure without network access."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
LINK_PATTERN = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
HEADING_PATTERN = re.compile(r"^#{1,6}\s+(?P<label>.+?)\s*#*\s*$")
ADR_FILE_PATTERN = re.compile(r"(?P<identifier>\d{4})-[a-z0-9-]+\.md")
# A home folder in a document is somebody's own machine.
PERSONAL_PATH = re.compile(r"/home/(?!(?:you|user|pandary)\b)[a-z]\w*|C:\\Users\\\w+")
PRIVATE_FOLDERS = ("docs/private/", "docs/benchmarks/", ".artifacts/", "graphify-out/")


def publishable_files() -> set[Path]:
    completed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        cwd=REPOSITORY_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return {REPOSITORY_ROOT / name for name in completed.stdout.split("\0") if name}


def tracked_markdown() -> list[Path]:
    completed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", "*.md"],
        cwd=REPOSITORY_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return [
        path
        for value in completed.stdout.splitlines()
        if value and (path := REPOSITORY_ROOT / value).exists()
    ]


def link_target(raw_target: str) -> str:
    target = raw_target.strip()
    if target.startswith("<") and ">" in target:
        return target[1 : target.index(">")]
    return target.split(maxsplit=1)[0]


def has_exact_case(path: Path) -> bool:
    try:
        relative = path.relative_to(REPOSITORY_ROOT)
    except ValueError:
        return False
    current = REPOSITORY_ROOT
    for part in relative.parts:
        try:
            names = {child.name for child in current.iterdir()}
        except OSError:
            return False
        if part not in names:
            return False
        current /= part
    return True


def github_slug(label: str) -> str:
    without_links = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", label)
    without_markup = re.sub(r"<[^>]+>|[`*_~]", "", without_links).lower()
    safe = "".join(
        character for character in without_markup if character.isalnum() or character in " _-"
    )
    return re.sub(r"\s", "-", safe)


def markdown_fragments(path: Path) -> set[str]:
    fragments: set[str] = set()
    occurrences: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if match := HEADING_PATTERN.match(line):
            base = github_slug(match.group("label"))
            occurrence = occurrences.get(base, 0)
            fragment = base if occurrence == 0 else f"{base}-{occurrence}"
            occurrences[base] = occurrence + 1
            fragments.add(fragment)
    return fragments


def validate_links(files: list[Path]) -> list[str]:
    errors: list[str] = []
    published = publishable_files()
    for path in files:
        text = path.read_text(encoding="utf-8")
        for line_number, line in enumerate(text.splitlines(), start=1):
            for match in LINK_PATTERN.finditer(line):
                target = link_target(match.group(1))
                if not target:
                    continue
                parsed = urlsplit(target)
                if parsed.scheme or parsed.netloc:
                    continue
                local_part = unquote(parsed.path)
                resolved = path if not local_part else (path.parent / local_part).resolve()
                try:
                    resolved.relative_to(REPOSITORY_ROOT)
                except ValueError:
                    source = path.relative_to(REPOSITORY_ROOT)
                    errors.append(f"{source}:{line_number}: link escapes repository: {target}")
                    continue
                if not resolved.exists():
                    source = path.relative_to(REPOSITORY_ROOT)
                    errors.append(f"{source}:{line_number}: missing link target: {target}")
                elif (resolved.is_file() and resolved not in published) or (
                    resolved.is_dir()
                    and not any(path.is_relative_to(resolved) for path in published)
                ):
                    source = path.relative_to(REPOSITORY_ROOT)
                    errors.append(
                        f"{source}:{line_number}: link target is private/untracked: {target}"
                    )
                elif not has_exact_case(resolved):
                    source = path.relative_to(REPOSITORY_ROOT)
                    errors.append(f"{source}:{line_number}: link has incorrect path case: {target}")
                elif parsed.fragment and resolved.suffix.lower() == ".md":
                    fragment = unquote(parsed.fragment).lower()
                    if fragment not in markdown_fragments(resolved):
                        source = path.relative_to(REPOSITORY_ROOT)
                        errors.append(
                            f"{source}:{line_number}: missing Markdown fragment: {target}"
                        )
    return errors


def validate_adrs() -> list[str]:
    errors: list[str] = []
    adr_directory = REPOSITORY_ROOT / "docs" / "adr"
    adr_files = sorted(path for path in adr_directory.glob("*.md") if path.name != "README.md")
    identifiers: dict[str, Path] = {}
    index = (adr_directory / "README.md").read_text(encoding="utf-8")
    for path in adr_files:
        match = ADR_FILE_PATTERN.fullmatch(path.name)
        if match is None:
            errors.append(
                f"docs/adr/{path.name}: ADR filename must begin with a unique four-digit ID"
            )
            continue
        identifier = match.group("identifier")
        if previous := identifiers.get(identifier):
            old_path = previous.relative_to(REPOSITORY_ROOT)
            new_path = path.relative_to(REPOSITORY_ROOT)
            errors.append(f"duplicate ADR {identifier}: {old_path} and {new_path}")
        identifiers[identifier] = path
        if f"({path.name})" not in index:
            errors.append(f"docs/adr/{path.name}: missing from docs/adr/README.md")
        heading = path.read_text(encoding="utf-8").splitlines()[0]
        if f"ADR {identifier}:" not in heading:
            errors.append(f"docs/adr/{path.name}: heading does not match filename ID")
    return errors


def validate_authority(files: list[Path]) -> list[str]:
    errors: list[str] = []
    tracked = {str(path.relative_to(REPOSITORY_ROOT)).replace("\\", "/") for path in files}
    for private in sorted(name for name in tracked if name.startswith(PRIVATE_FOLDERS)):
        errors.append(f"private maintainer document is tracked: {private}")

    for path in sorted(files):
        text = path.read_text(encoding="utf-8")
        for personal_path in PERSONAL_PATH.findall(text):
            source = path.relative_to(REPOSITORY_ROOT)
            errors.append(f"{source}: contains personal absolute path {personal_path!r}")

    index = (REPOSITORY_ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    docs_root = REPOSITORY_ROOT / "docs"
    for path in sorted(path for path in files if path.is_relative_to(docs_root)):
        if path == docs_root / "README.md" or path.parent == docs_root / "adr":
            continue
        relative = path.relative_to(docs_root).as_posix()
        if f"({relative})" not in index:
            errors.append(f"docs/{relative}: missing from docs/README.md")
    return errors


def main() -> None:
    files = tracked_markdown()
    errors = validate_links(files) + validate_adrs() + validate_authority(files)
    if errors:
        rendered = "\n".join(f"- {error}" for error in errors)
        raise SystemExit(f"Documentation validation failed:\n{rendered}")
    print(f"Documentation validation passed for {len(files)} documentation files.")


if __name__ == "__main__":
    main()
