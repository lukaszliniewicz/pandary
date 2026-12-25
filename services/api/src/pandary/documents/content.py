"""Canonicalize document HTML and derive safe Markdown and plain text."""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser

import html_to_markdown
import nh3

CONTENT_RECIPE = "pandary.document-html.v1"
MAX_CONTENT_HTML_CHARS = 200_000

_ALLOWED_TAGS = frozenset(
    {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "br",
        "hr",
        "div",
        "span",
        "blockquote",
        "ul",
        "ol",
        "li",
        "strong",
        "em",
        "b",
        "i",
        "u",
        "s",
        "pre",
        "code",
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "th",
        "td",
        "caption",
        "colgroup",
        "col",
        "dl",
        "dt",
        "dd",
        "sup",
        "sub",
    }
)
_CELL_ATTRIBUTES = {"td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan"}}
_REMOVE_CONTENT_TAGS = frozenset(
    {
        "applet",
        "embed",
        "form",
        "frame",
        "frameset",
        "iframe",
        "math",
        "noscript",
        "object",
        "script",
        "style",
        "svg",
        "template",
    }
)
_BLOCK_TAGS = frozenset(
    {
        "blockquote",
        "caption",
        "dd",
        "div",
        "dl",
        "dt",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "ol",
        "p",
        "pre",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)
_CELL_TAGS = frozenset({"td", "th"})
_SPAN_VALUE = re.compile(r"^[0-9]{1,3}$")


@dataclass(frozen=True, slots=True)
class DocumentContent:
    """Sanitized HTML and deterministic text representations of one document page."""

    html: str
    markdown: str
    plain_text: str


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag in {"br", "hr", "tr"}:
            self.parts.append("\n")
        elif tag in _CELL_TAGS:
            self.parts.append(" ")
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"br", "hr", "tr"} or tag in _BLOCK_TAGS:
            self.parts.append("\n")
        elif tag in _CELL_TAGS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


class _MergedTableFinder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._source = ""
        self._line_offsets = [0]
        self._stack: list[tuple[int, bool]] = []
        self.ranges: list[tuple[int, int, bool]] = []

    def find(self, source: str) -> list[tuple[int, int, bool]]:
        self._source = source
        self._line_offsets = [0]
        for line in source.splitlines(keepends=True):
            self._line_offsets.append(self._line_offsets[-1] + len(line))
        self.feed(source)
        self.close()
        return self.ranges

    def _offset(self) -> int:
        line, column = self.getpos()
        return self._line_offsets[line - 1] + column

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._stack.append((self._offset(), False))
        elif tag in _CELL_TAGS and self._stack:
            has_merged_cells = any(
                name in {"colspan", "rowspan"} and value not in {None, "1"} for name, value in attrs
            )
            if has_merged_cells:
                start, _ = self._stack[-1]
                self._stack[-1] = (start, True)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag == "table":
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag != "table" or not self._stack:
            return
        start, has_merged_cells = self._stack.pop()
        end_start = self._offset()
        end = self._source.find(">", end_start)
        if end >= 0:
            self.ranges.append((start, end + 1, has_merged_cells))


def _filter_attribute(tag: str, attribute: str, value: str) -> str | None:
    if tag not in _CELL_ATTRIBUTES or attribute not in _CELL_ATTRIBUTES[tag]:
        return None
    if not _SPAN_VALUE.fullmatch(value):
        return None
    span = int(value)
    if not 1 <= span <= 100:
        return None
    return str(span)


def _extract_plain_text(safe_html: str) -> str:
    extractor = _TextExtractor()
    extractor.feed(safe_html)
    extractor.close()
    text = "".join(extractor.parts).replace("\xa0", " ")
    lines = [re.sub(r"[\t\f\v ]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _convert_markdown(safe_html: str) -> str:
    ranges = _MergedTableFinder().find(safe_html)
    merged_ranges = sorted(
        ((start, end) for start, end, is_merged in ranges if is_merged),
        key=lambda span: span[0],
    )
    selected_ranges: list[tuple[int, int]] = []
    for start, end in merged_ranges:
        if any(
            parent_start <= start and end <= parent_end
            for parent_start, parent_end in selected_ranges
        ):
            continue
        selected_ranges.append((start, end))
    if not selected_ranges:
        result = html_to_markdown.convert(safe_html)
        return result.content or ""

    chunks: list[str] = []
    replacements: list[tuple[str, str]] = []
    position = 0
    for index, (start, end) in enumerate(selected_ranges):
        token = f"PandaryDocumentTable{index:04d}Marker"
        while token in safe_html:
            token += "X"
        chunks.extend((safe_html[position:start], token))
        replacements.append((token, safe_html[start:end]))
        position = end
    chunks.append(safe_html[position:])
    result = html_to_markdown.convert("".join(chunks))
    markdown = result.content or ""
    for token, table_html in replacements:
        markdown = markdown.replace(token, table_html, 1)
    return markdown


def normalize_content(html: str) -> DocumentContent:
    """Sanitize one page of semantic HTML and derive its text representations."""

    if not isinstance(html, str):
        raise TypeError("Document HTML must be a string.")
    if len(html) > MAX_CONTENT_HTML_CHARS:
        raise ValueError("Document HTML exceeds the per-page character limit.")
    if not html.strip():
        raise ValueError("Document HTML must not be blank.")

    safe_html = nh3.clean(
        html,
        tags=_ALLOWED_TAGS,
        clean_content_tags=_REMOVE_CONTENT_TAGS,
        attributes=_CELL_ATTRIBUTES,
        attribute_filter=_filter_attribute,
        strip_comments=True,
        link_rel=None,
        url_schemes=set(),
    )
    if not safe_html.strip():
        raise ValueError("Document HTML must contain usable content.")

    markdown = _convert_markdown(safe_html)
    plain_text = _extract_plain_text(safe_html)
    if not plain_text:
        raise ValueError("Document HTML must contain text.")

    return DocumentContent(html=safe_html, markdown=markdown, plain_text=plain_text)
