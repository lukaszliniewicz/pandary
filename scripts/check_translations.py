"""Checks every translation of the server and its apps against its English text.

A translation has to use the same values and the same markup, and to have every plural form its
language needs. Texts without a translation are counted, not refused: people see them in English.

    uv run python scripts/check_translations.py
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import polib

ROOT = Path(__file__).resolve().parents[1]
CATALOGUES = (
    "apps/web/src/locales",
    "apps/android/translations",
    "services/api/src/pandary/locales",
)
PLURAL_FORMS = {"pl": {"one", "few", "many", "other"}}

PLURAL = re.compile(r"(\w+),\s*(?:plural|select),\s*(.*)", re.S)
FORM = re.compile(r"\s*([\w=]+)\s*\{")
TAG = re.compile(r"</?\w+>")


def _arguments(text: str) -> Iterator[str]:
    """The contents of every top-level {…} in a message."""
    depth = start = 0
    for index, char in enumerate(text):
        if char == "{":
            depth += 1
            if depth == 1:
                start = index + 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                break
            if depth == 0:
                yield text[start:index]
    if depth:
        raise ValueError("a brace is missing")


def _forms(text: str) -> dict[str, str]:
    forms = {}
    position = 0
    while match := FORM.match(text, position):
        body = next(_arguments(text[match.end() - 1 :]))
        forms[match[1]] = body
        position = match.end() + len(body) + 1
    if text[position:].strip():
        raise ValueError(f"plural forms end in “{text[position:].strip()}”")
    return forms


def _parts(text: str, plural_forms: set[str] | None) -> tuple[set[str], Counter[str]]:
    """The values a message uses, and the most tags of each kind one reading of it can have."""
    values: set[str] = set()
    plain = text
    tags: Counter[str] = Counter()
    for argument in _arguments(text):
        plain = plain.replace(f"{{{argument}}}", "", 1)
        plural = PLURAL.fullmatch(argument)
        if plural is None:
            values.add(re.sub(r"\s+", " ", argument.strip()))
            continue
        values.add(f"{plural[1]}, plural")
        forms = _forms(plural[2])
        named = {form for form in forms if not form.startswith("=")}
        if plural_forms is not None and named != plural_forms:
            raise ValueError(f"needs the plural forms {', '.join(sorted(plural_forms))}")
        inside: Counter[str] = Counter()
        for form in forms.values():
            form_values, form_tags = _parts(form, plural_forms)
            values |= form_values
            inside |= form_tags
        tags += inside
    return values, tags + Counter(TAG.findall(plain))


def problem(message: str, translation: str, plural_forms: set[str]) -> str | None:
    """What is wrong with a translation, in a few words."""
    try:
        values, tags = _parts(translation, plural_forms)
    except ValueError as error:
        return str(error)
    english_values, english_tags = _parts(message, None)
    if values != english_values:
        return f"uses {sorted(values)} where the English has {sorted(english_values)}"
    if tags != english_tags:
        return f"has the tags {sorted(tags)} where the English has {sorted(english_tags)}"
    if translation != translation.strip():
        return "starts or ends with a space"
    return None


def main() -> int:
    failed = False
    for path in sorted(file for folder in CATALOGUES for file in (ROOT / folder).glob("*.po")):
        catalogue = polib.pofile(str(path), wrapwidth=0)
        forms = PLURAL_FORMS[path.stem]
        missing = 0
        for entry in catalogue:
            if not entry.msgstr:
                missing += 1
            elif found := problem(entry.msgid, entry.msgstr, forms):
                failed = True
                print(f"{path.relative_to(ROOT)}:{entry.linenum}: {found}", file=sys.stderr)
        print(f"{path.relative_to(ROOT)}: {len(catalogue)} texts, {missing} not translated")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
