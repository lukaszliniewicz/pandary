"""Collects the texts of the server and the Android app for translation.

The English texts stand in the code and are the keys of their translations. This writes them to
the gettext files, keeping every translation whose English is unchanged:

    uv run python scripts/collect_texts.py            # after changing texts
    uv run python scripts/collect_texts.py --check    # fails when a file is out of date

The web app has its own command for this: pnpm --dir apps/web i18n:extract.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

import polib

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "services/api/src/pandary"
ANDROID = ROOT / "apps/android"
KOTLIN = ANDROID / "app/src/main/java/io/github/lukaszliniewicz/pandary"

Texts = dict[str, set[str]]


def _name(node: ast.expr) -> str:
    return node.id if isinstance(node, ast.Name) else getattr(node, "attr", "")


def _reported(tree: ast.AST) -> Iterator[str]:
    """Exceptions whose own message becomes the answer: ``except X as e: … detail=str(e)``."""
    for handler in ast.walk(tree):
        if not isinstance(handler, ast.ExceptHandler) or handler.type is None or not handler.name:
            continue
        answers = [
            node
            for node in ast.walk(handler)
            if isinstance(node, ast.Call) and _name(node.func) == "HTTPException"
        ]
        if any(
            isinstance(part, ast.Name) and part.id == handler.name
            for answer in answers
            for part in ast.walk(answer)
        ):
            caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
            yield from (_name(kind) for kind in caught)


def _messages(call: ast.Call) -> Iterator[ast.expr]:
    """The arguments of a call, and in place of an object its ``message``."""
    for part in (*call.args, *(word.value for word in call.keywords)):
        if isinstance(part, ast.Dict):
            for key, value in zip(part.keys, part.values, strict=True):
                if isinstance(key, ast.Constant) and key.value == "message":
                    yield value
        else:
            yield part


def _passing_on(tree: ast.AST, makers: set[str]) -> Iterator[str]:
    """Functions that put one of their own arguments into an error: ``def _conflict(detail)``."""
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        own = {
            argument.arg
            for argument in (*function.args.args, *function.args.kwonlyargs)
            if argument.arg not in {"code", "status_code"}
        }
        if any(
            isinstance(part, ast.Name) and part.id in own
            for call in ast.walk(function)
            if isinstance(call, ast.Call) and _name(call.func) in makers
            for part in _messages(call)
        ):
            yield function.name


def collect_server(sources: Path) -> Texts:
    """Messages of HTTP errors, of the exceptions they report, and of phrase()."""
    trees = {
        path.relative_to(sources).as_posix(): ast.parse(path.read_text(encoding="utf-8"))
        for path in sorted(sources.rglob("*.py"))
    }
    makers = {"HTTPException", "phrase", "error_answer"}
    makers |= {name for tree in trees.values() for name in _reported(tree)} - {"ValueError"}
    while found := {name for tree in trees.values() for name in _passing_on(tree, makers)} - makers:
        makers |= found
    texts: Texts = {}
    for file, tree in trees.items():
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or _name(call.func) not in makers:
                continue
            for part in _messages(call):
                # A sentence, not a code such as "not_found".
                if (
                    isinstance(part, ast.Constant)
                    and isinstance(part.value, str)
                    and " " in part.value
                ):
                    texts.setdefault(part.value, set()).add(file)
    return texts


STRING = r'"(?:[^"\\]|\\.)*"'
CALL = re.compile(r"(?<![\w.`])(tc?)\(")
LITERAL = re.compile(rf"\s*({STRING}(?:\s*\+\s*{STRING})*)\s*(,|\))")
VARIABLE = re.compile(r"(?<!\\)\$[\w{]")
ESCAPES = {"n": "\n", "t": "\t"}


class TextError(Exception):
    """A text that cannot be collected as it is written."""


def _literal(source: str, start: int, where: str) -> tuple[str, int]:
    match = LITERAL.match(source, start)
    if match is None or VARIABLE.search(match[1]):
        raise TextError(f"{where}: write the text out, with {{name}} for what changes")
    text = "".join(part[1:-1] for part in re.findall(STRING, match[1]))
    return re.sub(r"\\(.)", lambda escape: ESCAPES.get(escape[1], escape[1]), text), match.end()


def collect_android(sources: Path) -> Texts:
    """Every text in t("…") and tc("context", "…")."""
    texts: Texts = {}
    for path in sorted(sources.rglob("*.kt")):
        name = path.relative_to(sources).as_posix()
        if name == "text/Translations.kt":
            continue
        source = path.read_text(encoding="utf-8")
        for call in CALL.finditer(source):
            line = source[source.rfind("\n", 0, call.start()) + 1 : call.start()]
            if line.lstrip().startswith(("//", "*", "/*")):
                continue
            where = f"{name}:{source.count(chr(10), 0, call.start()) + 1}"
            key, end = _literal(source, call.end(), where)
            if call[1] == "tc":
                message, _ = _literal(source, end, where)
                key = f"{key}|{message}"
            texts.setdefault(key, set()).add(name)
    return texts


def update(catalogue: polib.POFile, texts: Texts) -> None:
    translated = {entry.msgid: entry for entry in catalogue}
    catalogue.clear()
    for key, files in sorted(texts.items(), key=lambda item: (min(item[1]), item[0])):
        old = translated.get(key)
        catalogue.append(
            polib.POEntry(
                msgid=key,
                msgstr=old.msgstr if old else "",
                tcomment=old.tcomment if old else "",
                occurrences=[(file, "") for file in sorted(files)],
            )
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="change nothing, only compare")
    check = parser.parse_args().check
    try:
        collected = (
            (SERVER / "locales", collect_server(SERVER)),
            (ANDROID / "translations", collect_android(KOTLIN)),
        )
    except TextError as error:
        print(error, file=sys.stderr)
        return 1
    stale = []
    for folder, texts in collected:
        for path in sorted(folder.glob("*.po")):
            catalogue = polib.pofile(str(path), wrapwidth=0)
            update(catalogue, texts)
            content = f"{catalogue}\n"
            print(f"{path.relative_to(ROOT)}: {len(catalogue)} texts")
            if content != path.read_text(encoding="utf-8"):
                stale.append(str(path.relative_to(ROOT)))
                if not check:
                    path.write_text(content, encoding="utf-8")
    if check and stale:
        print(f"Run scripts/collect_texts.py: {', '.join(stale)} is out of date", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
