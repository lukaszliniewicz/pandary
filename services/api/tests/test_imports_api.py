from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from pandary.api.imports import ImportOptions, _options_from_form, _sample_values


def test_tag_all_length_error_is_plain_and_specific() -> None:
    with pytest.raises(HTTPException) as captured:
        _options_from_form(json.dumps({"tag_all": "x" * 161}), ImportOptions)
    assert captured.value.status_code == 422
    assert captured.value.detail == "The tag for every new record can have at most 160 characters."


def test_non_unicode_samples_prefer_cells_with_non_ascii_letters() -> None:
    assert _sample_values(["Alpha", "Beta", "Gamma", "Żółw", "Delta"], "windows-1250") == [
        "Żółw",
        "Alpha",
        "Beta",
    ]
    assert _sample_values(["Alpha", "Żółw"], "utf-8") == ["Alpha", "Żółw"]
