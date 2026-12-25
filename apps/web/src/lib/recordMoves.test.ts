import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LocationNode, NodeKind } from "$lib/api/types";

const runCatalogueCommands = vi.fn();
vi.mock("$lib/api/catalogueCommands", () => ({ runCatalogueCommands }));
vi.mock("$lib/api/client", () => ({ ApiError: class extends Error {} }));

const {
  batchErrorMessage,
  canMoveAllInto,
  canMoveInto,
  deleteRecords,
  innermostFirst,
  isContainerNode,
  moveErrorMessage,
  moveRecord,
  moveRecords,
  placePath,
  restoreRecords,
  returnRecords,
  subtreeIds,
  topmostRecords,
} = await import("./recordMoves");

function kind(overrides: Partial<NodeKind> = {}): NodeKind {
  return {
    id: "kind",
    key: "box",
    display_name: "Box",
    icon: null,
    suggests_children: true,
    label_by_default: false,
    usually_portable: true,
    is_structural: false,
    ...overrides,
  };
}

function node(
  id: string,
  parent: string | null,
  overrides: Partial<LocationNode> = {},
): LocationNode {
  return {
    id,
    parent_id: parent,
    name: id[0]!.toUpperCase() + id.slice(1),
    kind: kind(),
    record_state: "ready",
    version: 1,
    direct_child_count: 0,
    is_container: true,
    ...overrides,
  };
}

const nodes = [
  node("home", null, { kind: kind({ is_structural: true }) }),
  node("study", "home"),
  node("box", "study"),
  node("bag", "box", { kind: kind({ suggests_children: false }) }),
  node("lamp", "study", { is_container: false }),
];

describe("record moves", () => {
  beforeEach(() => runCatalogueCommands.mockReset());

  it("names places by their path from the top", () => {
    expect(placePath(nodes, "bag")).toBe("Home › Study › Box › Bag");
    expect(placePath(nodes, null)).toBe("Loose / unassigned");
    expect(placePath(nodes, "missing")).toBe("Unlisted place");
  });

  it("collects a record and everything inside it", () => {
    expect([...subtreeIds(nodes, "study")].sort()).toEqual([
      "bag",
      "box",
      "lamp",
      "study",
    ]);
  });

  it("accepts only containers outside the record, other than where it is", () => {
    const box = { id: "box", title: "Box", parentId: "study" };
    expect(canMoveInto(nodes, box, "home")).toBe(true);
    expect(canMoveInto(nodes, box, null)).toBe(true);
    expect(canMoveInto(nodes, box, "study")).toBe(false);
    expect(canMoveInto(nodes, box, "box")).toBe(false);
    expect(canMoveInto(nodes, box, "bag")).toBe(false);
    expect(canMoveInto(nodes, box, "lamp")).toBe(false);
    const loose = { id: "cable", title: "Cable", parentId: null };
    expect(canMoveInto(nodes, loose, null)).toBe(false);
    // A bag promoted to hold things is a destination like any box.
    expect(canMoveInto(nodes, loose, "bag")).toBe(true);
  });

  it("reads a promoted record as a container when the server omits the flag", () => {
    const bag = kind({ suggests_children: false });
    expect(
      isContainerNode(
        node("bag", null, {
          kind: bag,
          is_container: undefined,
          holds_items: true,
        }),
      ),
    ).toBe(true);
    expect(
      isContainerNode(
        node("bag", null, {
          kind: bag,
          is_container: undefined,
          holds_items: false,
        }),
      ),
    ).toBe(false);
  });

  it("moves through one strict batch command without a version guard", async () => {
    runCatalogueCommands.mockResolvedValue({
      results: [{ changed: true, summary: "Moved into Box" }],
      nodes: [{ id: "cable", parent_id: "box", version: 4 }],
    });
    const outcome = await moveRecord(
      { id: "cable", title: "Cable", parentId: null },
      "box",
    );
    expect(runCatalogueCommands).toHaveBeenCalledWith([
      {
        op: "move",
        node: "cable",
        to: "box",
        reason: "Moved in the web catalogue",
      },
    ]);
    expect(outcome).toEqual({
      changed: true,
      summary: "Moved into Box",
      parentId: "box",
      version: 4,
    });
  });

  it("guards Undo with the version the move left", async () => {
    runCatalogueCommands.mockResolvedValue({
      results: [{ changed: true, summary: "Moved out of Box" }],
      nodes: [{ id: "cable", parent_id: null, version: 5 }],
    });
    const outcome = await moveRecord(
      { id: "cable", title: "Cable", parentId: "box" },
      null,
      4,
    );
    expect(runCatalogueCommands).toHaveBeenCalledWith([
      expect.objectContaining({ op: "move", to: null, expected_version: 4 }),
    ]);
    expect(outcome.parentId).toBeNull();
  });

  it("reports the reason a batch move failed", () => {
    expect(
      moveErrorMessage(
        new Error(
          "Command 0 (move) failed: the move would put a record inside itself",
        ),
      ),
    ).toBe("the move would put a record inside itself");
    expect(moveErrorMessage("nope")).toBe("The record could not be moved.");
  });

  const box = { id: "box", title: "Box", parentId: "study" };
  const bag = { id: "bag", title: "Bag", parentId: "box" };
  const cable = { id: "cable", title: "Cable", parentId: "bag" };
  const lamp = { id: "lamp", title: "Lamp", parentId: "study" };

  it("moves several records only where all of them may go", () => {
    expect(canMoveAllInto(nodes, [box, lamp], "home")).toBe(true);
    // Into one of the records being moved: refused for all of them.
    expect(canMoveAllInto(nodes, [lamp, box], "bag")).toBe(false);
    // Already where every one of them is.
    expect(canMoveAllInto(nodes, [box, lamp], "study")).toBe(false);
    // Already where some are: the rest still move.
    expect(canMoveAllInto(nodes, [box, cable], "study")).toBe(true);
    expect(canMoveAllInto(nodes, [], null)).toBe(false);
  });

  it("moves only the outermost of nested records", () => {
    expect(topmostRecords(nodes, [cable, box, lamp])).toEqual([box, lamp]);
  });

  it("orders deletions innermost first", () => {
    expect(innermostFirst(nodes, [box, cable, lamp, bag])).toEqual([
      cable,
      bag,
      box,
      lamp,
    ]);
  });

  it("names the record a batch stopped at", () => {
    const records = [lamp, box];
    expect(
      batchErrorMessage(
        new Error(
          "Command 1 (delete) failed: Only a record without live children can be deleted",
        ),
        records,
        "fallback",
      ),
    ).toBe("“Box” still holds things. Move or delete what is inside it first.");
    expect(
      batchErrorMessage(
        new Error("Command 0 (move) failed: the destination is archived"),
        records,
        "fallback",
      ),
    ).toBe("“Lamp”: the destination is archived");
    expect(batchErrorMessage("nope", records, "fallback")).toBe("fallback");
  });

  it("moves several records in one batch and reports each", async () => {
    runCatalogueCommands.mockResolvedValue({
      results: [{ changed: true }, { changed: false }],
      nodes: [
        { id: "box", parent_id: "home", version: 3 },
        { id: "lamp", parent_id: "home", version: 8 },
      ],
    });
    const moved = await moveRecords([box, lamp], "home");
    expect(runCatalogueCommands).toHaveBeenCalledWith([
      expect.objectContaining({ op: "move", node: "box", to: "home" }),
      expect.objectContaining({ op: "move", node: "lamp", to: "home" }),
    ]);
    expect(
      moved.map((entry) => [entry.record.id, entry.changed, entry.version]),
    ).toEqual([
      ["box", true, 3],
      ["lamp", false, 8],
    ]);
  });

  it("guards a group Undo with each record's version", async () => {
    runCatalogueCommands.mockResolvedValue({ results: [], nodes: [] });
    await returnRecords([{ record: box, from: "study", version: 3 }]);
    expect(runCatalogueCommands).toHaveBeenCalledWith([
      expect.objectContaining({
        op: "move",
        node: "box",
        to: "study",
        expected_version: 3,
      }),
    ]);
  });

  it("deletes innermost first and restores outermost first", async () => {
    runCatalogueCommands.mockResolvedValue({
      results: [{ changed: true }, { changed: true }],
      nodes: [
        { id: "bag", parent_id: "box", version: 6 },
        { id: "box", parent_id: "study", version: 4 },
      ],
    });
    const deleted = await deleteRecords(nodes, [box, bag]);
    expect(runCatalogueCommands).toHaveBeenLastCalledWith([
      { op: "delete", node: "bag" },
      { op: "delete", node: "box" },
    ]);
    await restoreRecords(deleted);
    expect(runCatalogueCommands).toHaveBeenLastCalledWith([
      { op: "restore_deleted", node: "box", expected_version: 4 },
      { op: "restore_deleted", node: "bag", expected_version: 6 },
    ]);
  });
});
