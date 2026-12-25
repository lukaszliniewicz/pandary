from __future__ import annotations

import json
import uuid
from dataclasses import replace

import pytest

from pandary.domain.valuations import valuation_property_value_schema
from pandary.imports.csv_file import CsvRow, ParsedCsv
from pandary.imports.mapping import parse_target
from pandary.imports.plan import PlanOptions, build_plan
from pandary.imports.workspace import (
    CategoryInfo,
    CodeSettingsInfo,
    CollectionInfo,
    KindInfo,
    NodeInfo,
    PropertyInfo,
    TagInfo,
    WorkspaceSnapshot,
)

WORKSPACE_ID = uuid.UUID("11111111-1111-7111-8111-111111111111")


def _kind(key: str, display: str, *, suggests: bool = False, structural: bool = False) -> KindInfo:
    return KindInfo(
        id=uuid.uuid5(WORKSPACE_ID, f"kind:{key}"),
        stable_key=key,
        display_name=display,
        archived=False,
        suggests_children=suggests,
        is_structural=structural,
    )


KINDS = (
    _kind("place", "Place", suggests=True, structural=True),
    _kind("box", "Box", suggests=True),
    _kind("item", "Item"),
)


def _node(
    name: str,
    *,
    kind_key: str = "item",
    parent_id: uuid.UUID | None = None,
    container: bool = False,
    archived: bool = False,
    deleted: bool = False,
) -> NodeInfo:
    kind = next(item for item in KINDS if item.stable_key == kind_key)
    return NodeInfo(
        id=uuid.uuid5(WORKSPACE_ID, f"node:{name}:{uuid.uuid4()}"),
        parent_id=parent_id,
        kind_id=kind.id,
        display_title=name,
        provisional_name=name,
        deleted=deleted,
        archived=archived,
        holds_items=container,
        is_container=container or kind.suggests_children or kind.is_structural,
    )


def _snapshot(
    *,
    nodes: list[NodeInfo] | None = None,
    categories: list[CategoryInfo] | None = None,
    collections: list[CollectionInfo] | None = None,
    tags: list[TagInfo] | None = None,
    properties: list[PropertyInfo] | None = None,
    default_style: str = "number",
    auto_assign: bool = True,
    counters: dict[str, int] | None = None,
    code_keys: set[str] | None = None,
) -> WorkspaceSnapshot:
    return WorkspaceSnapshot(
        workspace_id=WORKSPACE_ID,
        kinds=KINDS,
        nodes={node.id: node for node in (nodes or [])},
        categories=tuple(categories or []),
        collections=tuple(collections or []),
        tags=tuple(tags or []),
        properties=tuple(properties or []),
        code_settings=CodeSettingsInfo(
            default_style=default_style, auto_assign_containers=auto_assign
        ),
        counters=dict(counters or {}),
        code_keys=frozenset(code_keys or set()),
    )


def _property(
    key: str,
    display_name: str,
    value_type: str,
    schema: dict[str, object] | None = None,
    kind_keys: tuple[str, ...] = ("item", "box", "place"),
) -> PropertyInfo:
    kind_ids = frozenset(kind.id for kind in KINDS if kind.stable_key in kind_keys)
    return PropertyInfo(
        id=uuid.uuid5(WORKSPACE_ID, f"property:{key}"),
        stable_key=key,
        revision=1,
        display_name=display_name,
        value_type=value_type,
        value_schema=dict(schema or {}),
        applicable_kind_ids=kind_ids,
    )


def _parsed(headings: list[str], rows: list[list[str]]) -> ParsedCsv:
    return ParsedCsv(
        encoding="utf-8",
        delimiter=",",
        decimal_comma=False,
        headings=tuple(headings),
        rows=tuple(
            CsvRow(row_number=index + 2, cells=tuple(cells)) for index, cells in enumerate(rows)
        ),
    )


def _options(
    mapping: dict[int, str],
    *,
    decimal_comma: bool = False,
    create_places: bool = True,
    create_categories: bool = False,
    create_collections: bool = False,
    tag_all: str | None = None,
) -> PlanOptions:
    return PlanOptions(
        decimal_comma=decimal_comma,
        columns={index: parse_target(target) for index, target in mapping.items()},
        create_places=create_places,
        create_categories=create_categories,
        create_collections=create_collections,
        tag_all=tag_all,
    )


def _by_name(plan: object) -> dict[str, object]:
    return {
        node.name: node
        for level in plan.node_levels  # type: ignore[attr-defined]
        for node in level
    }


def test_places_resolve_rows_in_any_order_and_create_missing_levels() -> None:
    parsed = _parsed(
        ["Name", "Place"],
        [
            ["Book", "Home > Shelf"],
            ["Shelf", "Home"],
            ["Box", "New > Space"],
            ["Lamp", "Home > Shelf"],
        ],
    )
    plan = build_plan(
        _snapshot(),
        parsed,
        _options({0: "name", 1: "place"}),
        dry_run=True,
    )
    assert not plan.has_errors
    assert plan.report.created == 4
    assert plan.report.failed == 0
    assert plan.report.new_places == ["Home", "New", "New > Space"]
    nodes = _by_name(plan)
    assert nodes["Book"].parent_id == nodes["Shelf"].id
    assert nodes["Lamp"].parent_id == nodes["Shelf"].id
    assert nodes["Shelf"].holds_items is True
    assert nodes["Shelf"].parent_id == nodes["Home"].id
    assert nodes["Home"].is_place is True
    assert nodes["Space"].parent_id == nodes["New"].id
    assert nodes["New"].is_place is True
    assert nodes["Box"].parent_id == nodes["Space"].id
    levels = plan.node_levels
    position = {node.id: index for index, level in enumerate(levels) for node in level}
    assert position[nodes["New"].id] < position[nodes["Space"].id] < position[nodes["Box"].id]
    assert position[nodes["Home"].id] < position[nodes["Shelf"].id] < position[nodes["Book"].id]


def test_existing_place_matches_without_case_and_file_row_wins() -> None:
    home = _node("Home", kind_key="place")
    shelf = _node("Shelf", kind_key="place", parent_id=home.id)
    snapshot = _snapshot(nodes=[home, shelf])
    parsed = _parsed(
        ["Name", "Place"],
        [
            ["Bolt", "home > shelf"],
            ["Shelf", "Home"],
            ["Nut", "Home > Shelf"],
        ],
    )
    plan = build_plan(
        snapshot,
        parsed,
        _options({0: "name", 1: "place"}),
        dry_run=True,
    )
    assert not plan.has_errors
    nodes = _by_name(plan)
    assert nodes["Bolt"].parent_id == nodes["Shelf"].id
    assert nodes["Shelf"].parent_id == home.id
    assert nodes["Nut"].parent_id == nodes["Shelf"].id
    assert plan.report.new_places == []


def test_missing_places_can_be_refused_and_places_for_skipped_rows_are_not_created() -> None:
    existing = _node("Existing")
    deleted = _node("Gone", deleted=True)
    snapshot = _snapshot(nodes=[existing, deleted])
    parsed = _parsed(
        ["ID", "Name", "Place"],
        [
            [str(existing.id), "Existing", "Ghost"],
            [str(deleted.id), "Gone", "Ghost deleted"],
            ["", "", "Ghost invalid"],
            ["", "New", "Ghost real"],
        ],
    )
    plan = build_plan(
        snapshot,
        parsed,
        _options({0: "id", 1: "name", 2: "place"}),
        dry_run=True,
    )
    assert plan.report.existing == 1
    assert plan.report.deleted == 1
    assert plan.report.failed == 1
    assert plan.report.created == 1
    assert plan.report.new_places == ["Ghost real"]
    assert any(
        issue.level == "error" and "A name is required." in issue.message
        for issue in plan.report.issues
    )
    refused = build_plan(
        snapshot,
        _parsed(["Name", "Place"], [["New", "Ghost real"]]),
        _options({0: "name", 1: "place"}, create_places=False),
        dry_run=True,
    )
    assert refused.has_errors
    assert refused.report.created == 0
    assert any("does not exist" in issue.message for issue in refused.report.issues)


def test_place_ambiguity_and_holding_nothing_are_errors() -> None:
    shared_one = _node("Shared", kind_key="place")
    shared_two = _node("Shared", kind_key="place")
    item = _node("Shelf", container=False)
    snapshot = _snapshot(nodes=[shared_one, shared_two, item])
    ambiguous = build_plan(
        snapshot,
        _parsed(["Name", "Place"], [["Lamp", "Shared"]]),
        _options({0: "name", 1: "place"}),
        dry_run=True,
    )
    assert ambiguous.has_errors
    assert ambiguous.report.failed == 1
    assert any("Shared" in issue.message for issue in ambiguous.report.issues)
    not_container = build_plan(
        snapshot,
        _parsed(["Name", "Place"], [["Lamp", "Shelf"]]),
        _options({0: "name", 1: "place"}),
        dry_run=True,
    )
    assert not_container.has_errors
    assert any("holds nothing" in issue.message for issue in not_container.report.issues)


def test_identities_are_stable_and_duplicate_ids_are_errors() -> None:
    snapshot = _snapshot()
    parsed = _parsed(["Name"], [["Lamp"], ["Lamp"], ["Lamp"]])
    options = _options({0: "name"})
    plan = build_plan(snapshot, parsed, options, dry_run=True)
    first_nodes = plan.new_nodes
    assert len({node.id for node in first_nodes}) == 3
    canonical = json.dumps(
        {"name": "Lamp"}, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )
    expected = {uuid.uuid5(WORKSPACE_ID, f"csv-row:{number}:{canonical}") for number in (1, 2, 3)}
    assert {node.id for node in first_nodes} == expected
    with_tags = build_plan(snapshot, parsed, _options({0: "name"}, tag_all="batch"), dry_run=True)
    assert {node.id for node in with_tags.new_nodes} == expected
    rerun_snapshot = _snapshot(
        nodes=[
            NodeInfo(
                id=node_id,
                parent_id=None,
                kind_id=KINDS[2].id,
                display_title="Lamp",
                provisional_name="Lamp",
                deleted=False,
                archived=False,
                holds_items=False,
                is_container=False,
            )
            for node_id in expected
        ]
    )
    rerun = build_plan(rerun_snapshot, parsed, options, dry_run=True)
    assert rerun.report.existing == 3
    assert rerun.report.created == 0

    duplicate = build_plan(
        snapshot,
        _parsed(["ID", "Name"], [["abc", "One"], ["abc", "Two"]]),
        _options({0: "id", 1: "name"}),
        dry_run=True,
    )
    assert duplicate.report.failed == 2
    assert duplicate.report.created == 0
    assert all(issue.level == "error" for issue in duplicate.report.issues)
    id_plan = build_plan(
        snapshot,
        _parsed(["ID", "Name"], [["known", "One"]]),
        _options({0: "id", 1: "name"}),
        dry_run=True,
    )
    assert id_plan.new_nodes[0].id == uuid.uuid5(WORKSPACE_ID, "csv-id:known")


def test_categories_tags_collections_creation_and_pruning() -> None:
    existing_category = CategoryInfo(
        id=uuid.uuid5(WORKSPACE_ID, "cat:yard"),
        parent_id=None,
        stable_key="yard",
        display_name="Yard",
        normalized_name="yard",
        archived=False,
        governed=True,
    )
    archived_collection = CollectionInfo(
        id=uuid.uuid5(WORKSPACE_ID, "collection:old"),
        display_name="Old",
        normalized_name="old",
        archived=True,
    )
    snapshot = _snapshot(
        categories=[existing_category],
        collections=[archived_collection],
    )
    parsed = _parsed(
        ["Name", "Category", "Tags", "Collections"],
        [
            ["Lamp", "Garden > Seeds", "new; Red", "Shelf"],
            ["Chair", "Garden", "red", "Shelf"],
            ["Bad", "Missing > Thing", "red", "Old"],
        ],
    )
    plan = build_plan(
        snapshot,
        parsed,
        _options(
            {0: "name", 1: "category", 2: "tags", 3: "collections"},
            create_categories=True,
            create_collections=True,
            tag_all="batch",
        ),
        dry_run=True,
    )
    assert plan.report.failed == 1
    assert plan.report.created == 2
    assert plan.report.new_categories == ["Garden", "Garden > Seeds"]
    assert plan.report.new_collections == ["Shelf"]
    assert sorted(plan.report.new_tags, key=str.casefold) == ["batch", "new", "Red"]
    keys = {category.stable_key for category in plan.new_categories}
    assert keys == {"garden", "seeds"}
    create_off = build_plan(
        snapshot,
        _parsed(["Name", "Category"], [["Lamp", "Garden"]]),
        _options({0: "name", 1: "category"}, create_categories=False),
        dry_run=True,
    )
    assert create_off.has_errors
    assert any("Unknown category" in issue.message for issue in create_off.report.issues)
    archived_collection_plan = build_plan(
        snapshot,
        _parsed(["Name", "Collections"], [["Lamp", "Old"]]),
        _options({0: "name", 1: "collections"}, create_collections=True),
        dry_run=True,
    )
    assert archived_collection_plan.has_errors
    assert any("archived" in issue.message for issue in archived_collection_plan.report.issues)


def test_category_key_is_derived_from_the_name_and_made_unique() -> None:
    existing = CategoryInfo(
        id=uuid.uuid5(WORKSPACE_ID, "cat:taken"),
        parent_id=None,
        stable_key="tool-box",
        display_name="Yard",
        normalized_name="yard",
        archived=False,
        governed=True,
    )
    plan = build_plan(
        _snapshot(categories=[existing]),
        _parsed(["Name", "Category"], [["Lamp", "Tool Box!"]]),
        _options({0: "name", 1: "category"}, create_categories=True),
        dry_run=True,
    )
    assert not plan.has_errors
    assert plan.new_categories[0].stable_key == "tool-box-2"


def test_codes_validate_and_allocate_for_containers() -> None:
    snapshot = _snapshot(counters={"": 5}, code_keys={"taken"})
    parsed = _parsed(
        ["Name", "Kind", "Code"],
        [
            ["First", "Box", "ABC"],
            ["Second", "Box", ""],
            ["Third", "Item", ""],
        ],
    )
    plan = build_plan(
        snapshot,
        parsed,
        _options({0: "name", 1: "kind", 2: "code"}),
        dry_run=True,
    )
    assert not plan.has_errors
    nodes = _by_name(plan)
    codes = {code.node_id: code for code in plan.codes}
    assert codes[nodes["First"].id].code == "ABC"
    assert codes[nodes["Second"].id].code == "5"
    assert nodes["Third"].id not in codes
    assert plan.counter_updates == {"": 6}

    invalid = build_plan(
        snapshot,
        _parsed(["Name", "Code"], [["Lamp", "bad code!"], ["Other", "Taken"]]),
        _options({0: "name", 1: "code"}),
        dry_run=True,
    )
    assert invalid.report.failed == 2
    assert any("not a valid code" in issue.message for issue in invalid.report.issues)
    assert any("already in use" in issue.message for issue in invalid.report.issues)
    assert invalid.codes == []

    duplicate = build_plan(
        snapshot,
        _parsed(["Name", "Code"], [["One", "Same"], ["Two", "same"]]),
        _options({0: "name", 1: "code"}),
        dry_run=True,
    )
    assert duplicate.report.failed == 2
    assert any("more than one row" in issue.message for issue in duplicate.report.issues)

    prefixed = build_plan(
        _snapshot(default_style="prefixed", code_keys={"box_1"}),
        _parsed(["Name", "Kind"], [["Box", "Box"]]),
        _options({0: "name", 1: "kind"}),
        dry_run=True,
    )
    assert prefixed.codes[0].code == "box_2"
    assert prefixed.counter_updates == {"box": 3}

    disabled = build_plan(
        _snapshot(auto_assign=False),
        _parsed(["Name", "Kind"], [["Box", "Box"]]),
        _options({0: "name", 1: "kind"}),
        dry_run=True,
    )
    assert disabled.codes == []


def test_properties_report_column_errors_once_and_row_errors_together() -> None:
    price = _property(
        "purchase_price",
        "Purchase price",
        "json",
        valuation_property_value_schema("purchase_price"),
    )
    colour = _property("colour", "Colour", "text")
    number = _property("quantity", "Quantity", "number", {"integer": True})
    unsupported = _property("dimensions", "Dimensions", "json")
    snapshot = _snapshot(properties=[price, colour, number, unsupported])
    parsed = _parsed(
        [
            "Name",
            "Kind",
            "Colour",
            "Quantity",
            "Purchase price",
            "Purchase price currency",
            "Dimensions",
        ],
        [
            ["", "Item", "", "", "", "", "1x2"],
            ["Lamp", "Item", "red", "many", "12", "", "3x4"],
        ],
    )
    plan = build_plan(
        snapshot,
        parsed,
        _options(
            {
                0: "name",
                1: "kind",
                2: "property:colour",
                3: "property:quantity",
                4: "property:purchase_price",
                5: "unit:purchase_price",
                6: "property:dimensions",
            }
        ),
        dry_run=True,
    )
    assert plan.has_errors
    assert plan.report.failed == 2
    unsupported_issues = [issue for issue in plan.report.issues if issue.column == "Dimensions"]
    assert len(unsupported_issues) == 1
    assert unsupported_issues[0].row == 1
    row_two = [issue for issue in plan.report.issues if issue.row == 3]
    assert {issue.level for issue in row_two} == {"error"}
    assert any("not a number" in issue.message for issue in row_two)
    assert any("needs a currency" in issue.message for issue in row_two)
    assert any(issue.level == "error" and "name" in issue.message for issue in plan.report.issues)


def test_warning_for_new_row_matching_existing_name_and_place() -> None:
    existing = _node("Lamp")
    plan = build_plan(
        _snapshot(nodes=[existing]),
        _parsed(["Name"], [["Lamp"], ["Chair"]]),
        _options({0: "name"}),
        dry_run=True,
    )
    assert not plan.has_errors
    assert plan.report.created == 2
    assert plan.report.warnings == 1
    warnings = [issue for issue in plan.report.issues if issue.level == "warning"]
    assert len(warnings) == 1
    assert "Lamp" in warnings[0].message


def test_uuid_id_cells_use_the_same_normalised_key_for_identity() -> None:
    target = uuid.UUID("12345678-1234-7234-8234-123456789abc")
    braced_upper = "{" + str(target).upper() + "}"
    first = build_plan(
        _snapshot(),
        _parsed(["ID", "Name"], [[braced_upper, "Lamp"]]),
        _options({0: "id", 1: "name"}),
        dry_run=True,
    )
    expected_id = uuid.uuid5(WORKSPACE_ID, f"csv-id:{target}")
    assert first.new_nodes[0].id == expected_id
    existing = NodeInfo(
        id=expected_id,
        parent_id=None,
        kind_id=KINDS[2].id,
        display_title="Lamp",
        provisional_name="Lamp",
        deleted=False,
        archived=False,
        holds_items=False,
        is_container=False,
    )
    no_hyphens_lower = str(target).replace("-", "")
    second = build_plan(
        _snapshot(nodes=[existing]),
        _parsed(["ID", "Name"], [[no_hyphens_lower, "Lamp"]]),
        _options({0: "id", 1: "name"}),
        dry_run=True,
    )
    assert second.report.existing == 1
    assert second.report.created == 0


def test_unit_column_without_its_property_column_is_an_error() -> None:
    quantity = _property("quantity", "Quantity", "number")
    plan = build_plan(
        _snapshot(properties=[quantity]),
        _parsed(["Name", "Quantity unit"], [["Lamp", "GB"]]),
        _options({0: "name", 1: "unit:quantity"}),
        dry_run=True,
    )
    assert plan.has_errors
    assert plan.report.failed == 1
    issues = [issue for issue in plan.report.issues if issue.column == "Quantity unit"]
    assert len(issues) == 1
    assert issues[0].row == 1
    assert "Quantity" in issues[0].message
    assert "value column" in issues[0].message
    assert "leave the unit column out" in issues[0].message


def test_place_levels_must_sit_under_the_parent_resolved_so_far() -> None:
    archived_house = replace(_node("House", kind_key="place"), archived=True)
    live_shelf = replace(_node("Shelf", kind_key="box"), parent_id=archived_house.id)
    plan = build_plan(
        _snapshot(nodes=[archived_house, live_shelf]),
        _parsed(["Name", "Place"], [["Lamp", "House > Shelf"]]),
        _options({0: "name", 1: "place"}, create_places=True),
        dry_run=True,
    )
    assert not plan.has_errors
    assert plan.report.new_places == ["House", "House > Shelf"]
    by_name = _by_name(plan)
    assert by_name["House"].parent_id is None
    assert by_name["Shelf"].parent_id == by_name["House"].id
    assert by_name["Lamp"].parent_id == by_name["Shelf"].id
    assert by_name["Lamp"].parent_id != live_shelf.id

    garage = _node("Garage", kind_key="place")
    old_shelf = replace(_node("Shelf 1", kind_key="box"), parent_id=garage.id)
    second = build_plan(
        _snapshot(nodes=[garage, old_shelf]),
        _parsed(["Name", "Place"], [["Garage", ""], ["Item", "Garage > Shelf 1"]]),
        _options({0: "name", 1: "place"}, create_places=True),
        dry_run=True,
    )
    assert not second.has_errors
    assert second.report.new_places == ["Garage > Shelf 1"]
    nodes = _by_name(second)
    assert nodes["Shelf 1"].parent_id == nodes["Garage"].id
    assert nodes["Shelf 1"].id != old_shelf.id
    assert nodes["Item"].parent_id == nodes["Shelf 1"].id


def test_existing_rows_count_as_file_places() -> None:
    renamed = replace(_node("Renamed", kind_key="box"), holds_items=True, is_container=True)
    live_plan = build_plan(
        _snapshot(nodes=[renamed]),
        _parsed(
            ["ID", "Name", "Place"],
            [[str(renamed.id), "Old Place", ""], ["", "Lamp", "Old Place"]],
        ),
        _options({0: "id", 1: "name", 2: "place"}),
        dry_run=True,
    )
    assert not live_plan.has_errors
    assert live_plan.report.existing == 1
    assert live_plan.report.created == 1
    assert live_plan.report.new_places == []
    lamp = next(node for node in live_plan.new_nodes if node.name == "Lamp")
    assert lamp.parent_id == renamed.id

    archived = replace(renamed, archived=True)
    archived_plan = build_plan(
        _snapshot(nodes=[archived]),
        _parsed(
            ["ID", "Name", "Place"],
            [[str(archived.id), "Old Place", ""], ["", "Lamp", "Old Place"]],
        ),
        _options({0: "id", 1: "name", 2: "place"}),
        dry_run=True,
    )
    assert archived_plan.has_errors
    assert any(
        issue.row == 3 and "archived" in issue.message for issue in archived_plan.report.issues
    )

    item = _node("Renamed item", kind_key="item")
    item_plan = build_plan(
        _snapshot(nodes=[item]),
        _parsed(
            ["ID", "Name", "Place"],
            [[str(item.id), "Holds Nothing", ""], ["", "Lamp", "Holds Nothing"]],
        ),
        _options({0: "id", 1: "name", 2: "place"}),
        dry_run=True,
    )
    assert item_plan.has_errors
    assert any(
        issue.row == 3 and "holds nothing" in issue.message for issue in item_plan.report.issues
    )

    deleted = replace(renamed, deleted=True)
    deleted_plan = build_plan(
        _snapshot(nodes=[deleted]),
        _parsed(
            ["ID", "Name", "Place"],
            [[str(deleted.id), "Deleted Place", ""], ["", "Lamp", "Deleted Place"]],
        ),
        _options({0: "id", 1: "name", 2: "place"}),
        dry_run=True,
    )
    assert not deleted_plan.has_errors
    assert deleted_plan.report.deleted == 1
    assert deleted_plan.report.new_places == ["Deleted Place"]


def test_levels_inside_a_moved_and_renamed_row_are_found_again() -> None:
    attic = _node("Attic", kind_key="place")
    box = replace(_node("Blue box", kind_key="box", parent_id=attic.id), provisional_name=None)
    drawer = _node("Drawer", kind_key="box", parent_id=box.id)
    plan = build_plan(
        _snapshot(nodes=[attic, box, drawer]),
        _parsed(
            ["ID", "Name", "Place"],
            [
                [str(box.id), "Box", "House"],
                ["", "Screw", "House > Box > Drawer"],
                ["", "Nut", "House > Box > Tray"],
                ["", "Bolt", "Attic > Blue box > Tray"],
            ],
        ),
        _options({0: "id", 1: "name", 2: "place"}),
        dry_run=True,
    )
    assert not plan.has_errors
    parents = {node.name: node.parent_id for node in plan.new_nodes}
    assert parents["Screw"] == drawer.id
    # The same new place by its old and its present path is one place.
    assert parents["Nut"] == parents["Bolt"]
    assert parents["Tray"] == box.id
    # Rows that go into a record of another name say so.
    notes = [(issue.row, issue.message) for issue in plan.report.issues if issue.column == "Place"]
    assert notes == [
        (row, "“Box” in this list is “Blue box” here, so this row goes there.") for row in (3, 4)
    ]


def test_a_plain_category_name_does_not_depend_on_the_order_of_the_rows() -> None:
    rows = [["Drill", "Equipment > Tools"], ["Fork", "Tools"]]
    for ordered in (rows, rows[::-1]):
        plan = build_plan(
            _snapshot(),
            _parsed(["Name", "Category"], ordered),
            _options({0: "name", 1: "category"}, create_categories=True),
            dry_run=True,
        )
        assert plan.report.new_categories == ["Equipment", "Equipment > Tools", "Tools"]
        by_id = {category.id: category for category in plan.new_categories}
        fork = next(node for node in plan.new_nodes if node.name == "Fork")
        assert by_id[fork.category_ids[0]].parent_id is None


def test_names_are_compared_and_measured_as_they_are_stored() -> None:
    decomposed = "Cafe\u0301 lists"
    collection = CollectionInfo(
        id=uuid.uuid5(WORKSPACE_ID, "collection:cafe"),
        display_name=decomposed,
        normalized_name=decomposed.casefold(),
        archived=False,
    )
    options = _options(
        {0: "name", 1: "collections", 2: "category"},
        create_categories=True,
        create_collections=True,
    )
    found = build_plan(
        _snapshot(collections=[collection]),
        _parsed(["Name", "Collections", "Category"], [["Cup", "Café lists", ""]]),
        options,
        dry_run=True,
    )
    assert found.new_nodes[0].collection_ids == [collection.id]

    # In lower case each ß becomes two letters, which no longer fit the column.
    too_long = build_plan(
        _snapshot(),
        _parsed(["Name", "Collections", "Category"], [["Cup", "ß" * 240, "ß" * 240]]),
        options,
        dry_run=True,
    )
    assert [issue.level for issue in too_long.report.issues] == ["error", "error"]


def test_a_file_cannot_create_more_than_two_thousand_places() -> None:
    plan = build_plan(
        _snapshot(),
        _parsed(
            ["Name", "Place"],
            [["Lamp", " > ".join(f"{row}-{level}" for level in range(30))] for row in range(67)],
        ),
        _options({0: "name", 1: "place"}),
        dry_run=True,
    )
    assert plan.has_errors
    assert plan.report.issues[0].message == (
        "This file would create 2,010 new places; the limit is 2,000."
    )


def test_categories_do_not_match_by_key_and_top_level_wins() -> None:
    created = build_plan(
        _snapshot(),
        _parsed(
            ["Name", "Category"],
            [["One", "C++"], ["Two", "C"], ["Three", "Łódź"], ["Four", "Lodz"]],
        ),
        _options({0: "name", 1: "category"}, create_categories=True),
        dry_run=True,
    )
    assert not created.has_errors
    assert created.report.new_categories == ["C", "C++", "Lodz", "Łódź"]
    assert len({category.stable_key for category in created.new_categories}) == 4

    renamed_key = CategoryInfo(
        id=uuid.uuid5(WORKSPACE_ID, "cat:old-tools"),
        parent_id=None,
        stable_key="tools",
        display_name="Garden tools",
        normalized_name="garden tools",
        archived=False,
        governed=True,
    )
    newer_tools = CategoryInfo(
        id=uuid.uuid5(WORKSPACE_ID, "cat:new-tools"),
        parent_id=None,
        stable_key="tools-2",
        display_name="Tools",
        normalized_name="tools",
        archived=False,
        governed=True,
    )
    key_plan = build_plan(
        _snapshot(categories=[renamed_key, newer_tools]),
        _parsed(["Name", "Category"], [["Lamp", "Tools"]]),
        _options({0: "name", 1: "category"}),
        dry_run=True,
    )
    assert key_plan.new_nodes[0].category_ids == [newer_tools.id]

    equipment = CategoryInfo(
        id=uuid.uuid5(WORKSPACE_ID, "cat:equipment"),
        parent_id=None,
        stable_key="equipment",
        display_name="Equipment",
        normalized_name="equipment",
        archived=False,
        governed=True,
    )
    child_tools = CategoryInfo(
        id=uuid.uuid5(WORKSPACE_ID, "cat:child-tools"),
        parent_id=equipment.id,
        stable_key="tools-child",
        display_name="Tools",
        normalized_name="tools",
        archived=False,
        governed=True,
    )
    top_tools = CategoryInfo(
        id=uuid.uuid5(WORKSPACE_ID, "cat:top-tools"),
        parent_id=None,
        stable_key="tools-top",
        display_name="Tools",
        normalized_name="tools",
        archived=False,
        governed=True,
    )
    top_plan = build_plan(
        _snapshot(categories=[equipment, child_tools, top_tools]),
        _parsed(["Name", "Category"], [["Lamp", "Tools"]]),
        _options({0: "name", 1: "category"}),
        dry_run=True,
    )
    assert top_plan.new_nodes[0].category_ids == [top_tools.id]


def test_kind_matches_display_name_before_key() -> None:
    display_kind = KindInfo(
        id=uuid.uuid5(WORKSPACE_ID, "kind:display"),
        stable_key="alpha",
        display_name="Box",
        archived=False,
        suggests_children=False,
        is_structural=False,
    )
    key_kind = KindInfo(
        id=uuid.uuid5(WORKSPACE_ID, "kind:key"),
        stable_key="box",
        display_name="Container",
        archived=False,
        suggests_children=True,
        is_structural=False,
    )
    item_kind = KINDS[2]
    snapshot = replace(_snapshot(), kinds=(display_kind, key_kind, item_kind))
    plan = build_plan(
        snapshot,
        _parsed(["Name", "Kind"], [["Lamp", "Box"], ["Chair", "box"]]),
        _options({0: "name", 1: "kind"}),
        dry_run=True,
    )
    assert not plan.has_errors
    assert {node.kind_id for node in plan.new_nodes} == {display_kind.id}


def test_name_key_normalises_workspace_place_titles() -> None:
    place = replace(
        _node("Cafe\u0301", kind_key="place"),
        display_title="Cafe\u0301",
        provisional_name="Cafe\u0301",
    )
    plan = build_plan(
        _snapshot(nodes=[place]),
        _parsed(["Name", "Place"], [["Lamp", "Caf\u00e9"]]),
        _options({0: "name", 1: "place"}),
        dry_run=True,
    )
    assert not plan.has_errors
    assert plan.report.new_places == []
    assert plan.new_nodes[0].parent_id == place.id


def test_empty_cells_do_not_change_row_identity_hash() -> None:
    with_empty_column = build_plan(
        _snapshot(),
        _parsed(["Name", "Description"], [["Lamp", ""]]),
        _options({0: "name", 1: "description"}),
        dry_run=True,
    )
    without_column = build_plan(
        _snapshot(),
        _parsed(["Name"], [["Lamp"]]),
        _options({0: "name"}),
        dry_run=True,
    )
    assert with_empty_column.new_nodes[0].id == without_column.new_nodes[0].id


def test_id_row_with_a_different_name_warns_about_the_existing_record() -> None:
    hammer = _node("Hammer")
    same_name = _node("Saw")
    plan = build_plan(
        _snapshot(nodes=[hammer, same_name]),
        _parsed(
            ["ID", "Name"],
            [[str(hammer.id), "Mallet"], [str(same_name.id), " saw "]],
        ),
        _options({0: "id", 1: "name"}),
        dry_run=True,
    )
    assert not plan.has_errors
    assert plan.report.existing == 2
    assert plan.report.warnings == 1
    warning = next(issue for issue in plan.report.issues if issue.level == "warning")
    assert warning.row == 2
    assert warning.message == (
        "This row's ID belongs to “Hammer”, which is already here, so the row was left out. "
        "If this is a different list, give its rows other IDs or leave the ID column out."
    )
    assert any(
        issue.row == 3 and issue.level == "info" and "already exists" in issue.message
        for issue in plan.report.issues
    )


def test_more_than_one_thousand_new_tags_is_an_error() -> None:
    tags = ";".join(f"tag{index}" for index in range(1001))
    plan = build_plan(
        _snapshot(),
        _parsed(["Name", "Tags"], [["Lamp", tags]]),
        _options({0: "name", 1: "tags"}),
        dry_run=True,
    )
    assert plan.has_errors
    issues = [issue for issue in plan.report.issues if issue.level == "error"]
    assert any(
        issue.row == 1
        and issue.column == "Tags"
        and "1,001" in issue.message
        and "1,000" in issue.message
        for issue in issues
    )


def test_place_and_category_paths_are_limited_to_thirty_levels() -> None:
    place_path = " > ".join(f"P{index}" for index in range(31))
    category_path = " > ".join(f"C{index}" for index in range(31))
    plan = build_plan(
        _snapshot(),
        _parsed(
            ["Name", "Place", "Category"],
            [["Lamp", place_path, category_path]],
        ),
        _options(
            {0: "name", 1: "place", 2: "category"},
            create_categories=True,
        ),
        dry_run=True,
    )
    assert plan.has_errors
    place_issue = next(issue for issue in plan.report.issues if issue.column == "Place")
    category_issue = next(issue for issue in plan.report.issues if issue.column == "Category")
    assert place_issue.row == 2 and "30 levels" in place_issue.message
    assert category_issue.row == 2 and "30 levels" in category_issue.message


def test_validation_definition_and_validator_are_built_once_per_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pandary.imports.values as values_module
    import pandary.processing.attribute_contracts as contracts

    orm_calls = 0
    validator_calls = 0
    real_orm = values_module._orm_definition
    real_validator = contracts.Draft202012Validator

    def counted_orm(definition: PropertyInfo):  # type: ignore[no-untyped-def]
        nonlocal orm_calls
        orm_calls += 1
        return real_orm(definition)

    def counted_validator(*args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        nonlocal validator_calls
        validator_calls += 1
        return real_validator(*args, **kwargs)

    monkeypatch.setattr(values_module, "_orm_definition", counted_orm)
    monkeypatch.setattr(contracts, "Draft202012Validator", counted_validator)
    quantity = _property("quantity", "Quantity", "number")
    rows = [[f"Item {index}", str(index + 1)] for index in range(5)]
    plan = build_plan(
        _snapshot(properties=[quantity]),
        _parsed(["Name", "Quantity"], rows),
        _options({0: "name", 1: "property:quantity"}),
        dry_run=True,
    )
    assert not plan.has_errors
    assert plan.report.created == 5
    assert orm_calls == 1
    assert validator_calls == 1
