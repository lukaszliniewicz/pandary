from __future__ import annotations

import pytest

from pandary.documents.content import CONTENT_RECIPE, normalize_content


def test_normalize_content_keeps_semantics_and_unicode_text() -> None:
    content = normalize_content(
        "<h2>Crème brûlée</h2><p>Καλημέρα <strong>世界</strong> &amp; café.</p>"
        "<ol><li>uno</li><li>二</li></ol><pre><code>x = 1</code></pre>"
    )

    assert content.html.startswith("<h2>Crème brûlée</h2>")
    assert "## Crème brûlée" in content.markdown
    assert "**世界**" in content.markdown
    assert "x = 1" in content.markdown
    assert "Καλημέρα 世界 & café." in content.plain_text
    assert "uno" in content.plain_text
    assert "二" in content.plain_text
    assert "Crème brûlée" in content.plain_text
    assert CONTENT_RECIPE == "pandary.document-html.v1"


def test_normalize_content_removes_unsafe_markup_and_contents() -> None:
    content = normalize_content(
        '<p id="kept-no" class="no" style="color:red" onclick="evil()">safe '
        '<a href="javascript:evil()" rel="nofollow">linked</a></p>'
        "<script>script-secret</script><style>style-secret</style>"
        '<iframe src="https://example.invalid">frame-secret</iframe>'
        '<form action="https://example.invalid"><button>form-secret</button></form>'
        '<img src="https://example.invalid/image.png" onerror="evil()">'
        "<svg><text>svg-secret</text></svg>"
    )

    assert "id=" not in content.html
    assert "class=" not in content.html
    assert "style=" not in content.html
    assert "onclick=" not in content.html
    assert "href=" not in content.html
    assert "src=" not in content.html
    assert "action=" not in content.html
    assert "onerror=" not in content.html
    assert "safe linked" in content.plain_text
    for removed in ("script-secret", "style-secret", "frame-secret", "form-secret", "svg-secret"):
        assert removed not in content.html
        assert removed not in content.markdown
        assert removed not in content.plain_text


def test_normalize_content_keeps_only_bounded_positive_table_spans() -> None:
    content = normalize_content(
        '<table><tr><th colspan="2">wide</th><td rowspan="3">tall</td>'
        '<td colspan="0">zero</td><td rowspan="101">large</td>'
        '<td colspan="-1">negative</td><td colspan="1x">invalid</td></tr></table>'
    )

    assert '<th colspan="2">wide</th>' in content.html
    assert '<td rowspan="3">tall</td>' in content.html
    assert 'colspan="0"' not in content.html
    assert 'rowspan="101"' not in content.html
    assert 'colspan="-1"' not in content.html
    assert 'colspan="1x"' not in content.html
    assert 'colspan="2"' in content.markdown
    assert 'rowspan="3"' in content.markdown
    assert all(
        word in content.plain_text
        for word in ("wide", "tall", "zero", "large", "negative", "invalid")
    )


def test_merged_tables_remain_safe_raw_html_in_markdown() -> None:
    content = normalize_content(
        "<table><tr><td>alpha</td><td>beta</td></tr></table>"
        '<p>before</p><table onclick="evil()"><tr><td colspan="2" id="bad">merged</td>'
        '<td><a href="https://example.invalid">safe text</a></td></tr></table><p>after</p>'
    )

    assert "<table>" in content.markdown
    assert '<td colspan="2">merged</td>' in content.markdown
    assert "| alpha | beta |" in content.markdown
    assert "href=" not in content.markdown
    assert "onclick=" not in content.markdown
    assert "id=" not in content.markdown
    assert "before" in content.markdown
    assert "after" in content.markdown
    assert "merged" in content.plain_text
    assert "safe text" in content.plain_text


@pytest.mark.parametrize(
    "html", ["", " \n\t ", "<script>only dangerous content</script>", "<p> \n </p>"]
)
def test_normalize_content_rejects_blank_content(html: str) -> None:
    with pytest.raises(ValueError):
        normalize_content(html)


def test_normalize_content_rejects_oversized_html() -> None:
    with pytest.raises(ValueError, match="character limit"):
        normalize_content("x" * 200_001)
