from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.focus_review import _node_title, _title_is_suggestion
from pandary.db.models import Node, NodeKind
from pandary.domain.display_titles import DisplayTitle, resolve_display_titles

_KIND = cast(NodeKind, SimpleNamespace(display_name="Item"))


def test_focus_titles_fall_back_to_an_unclassified_label() -> None:
    assert _node_title(None, _KIND) == "Unclassified item"
    assert _node_title(DisplayTitle("  "), _KIND) == "Unclassified item"
    assert _node_title(DisplayTitle("Blue bag"), _KIND) == "Blue bag"


def test_only_a_named_proposal_is_flagged_as_a_suggestion() -> None:
    assert _title_is_suggestion(DisplayTitle("Bit set", suggested=True))
    assert not _title_is_suggestion(DisplayTitle("Bit set"))
    assert not _title_is_suggestion(DisplayTitle(" ", suggested=True))
    assert not _title_is_suggestion(None)


async def test_display_titles_prefer_the_current_field_and_mark_proposals() -> None:
    workspace_id = uuid.uuid7()
    proposed, accepted, plain, book, named_book = (
        cast(Node, SimpleNamespace(id=uuid.uuid7(), provisional_name=name))
        for name in ("Photo 1", "Old name", "Kitchen", None, "Dune")
    )
    session = AsyncMock(spec=AsyncSession)
    session.execute.side_effect = [
        [
            (accepted.id, "Projected title", None),
            (book.id, "The Left Hand of Darkness", "proposed"),
            (named_book.id, "Dune", "proposed"),
        ],
        [
            (proposed.id, "Screwdriver bit set", "proposed"),
            (accepted.id, "Red toolbox", "accepted"),
        ],
    ]

    titles = await resolve_display_titles(
        cast(AsyncSession, session),
        workspace_id,
        [proposed, accepted, plain, book, named_book],
    )

    assert titles[proposed.id] == DisplayTitle("Screwdriver bit set", suggested=True)
    assert titles[accepted.id] == DisplayTitle("Red toolbox")
    assert titles[plain.id] == DisplayTitle("Kitchen")
    # A proposed book names the record as a suggestion, unless it is the
    # record's own name already.
    assert titles[book.id] == DisplayTitle("The Left Hand of Darkness", suggested=True)
    assert titles[named_book.id] == DisplayTitle("Dune")
