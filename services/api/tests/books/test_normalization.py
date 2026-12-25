from pandary.books.normalization import title_match_score


def test_title_match_score_keeps_non_latin_scripts() -> None:
    for title in ("Война и мир", "Οδύσσεια", "日本語の本", "دفتر", "हिन्दी पुस्तक"):
        assert title_match_score(title, title) == 0.9


def test_title_match_score_normalises_unicode_compatibility_and_casefold() -> None:
    assert title_match_score("\uff23\uff41\uff46\uff45\u0301", "CAFÉ") == 0.9
    assert title_match_score("Straße", "STRASSE") == 0.9
    assert title_match_score("The Left Hand of Darkness", "The Left Hand of Darkness") == 0.9
