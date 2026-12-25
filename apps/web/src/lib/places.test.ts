import { describe, expect, it } from "vitest";
import type { LocationNode, NodeKind } from "$lib/api/types";
import {
  emptyTypeDraft,
  flattenPlaces,
  moveDestinations,
  typeDetail,
  typeDraftFor,
  typePayload,
  type ManagedNodeKind,
} from "./places";
const kind: NodeKind = {
  id: "kind-1",
  key: "room",
  display_name: "Room",
  icon: null,
  is_structural: true,
  suggests_children: true,
  usually_portable: false,
  label_by_default: false,
};
const node = (id: string, parent_id: string | null = null): LocationNode => ({
  id,
  parent_id,
  name: id,
  kind,
  record_state: "ready",
  version: 1,
  direct_child_count: 0,
});
describe("place calculations", () => {
  it("preserves root and sibling order, retaining orphaned and cyclic records once", () => {
    const nodes = [
      node("second"),
      node("child", "first"),
      node("first"),
      node("orphan", "missing"),
      node("cycle1", "cycle2"),
      node("cycle2", "cycle1"),
    ];
    expect(
      flattenPlaces({
        roots: ["absent", "first", "second", "first"],
        nodes,
      }).map(({ id, depth }) => [id, depth]),
    ).toEqual([
      ["first", 0],
      ["child", 1],
      ["second", 0],
      ["orphan", 0],
      ["cycle1", 0],
      ["cycle2", 1],
    ]);
    expect(nodes[1]).not.toHaveProperty("depth");
  });
  it("traverses deep hierarchies without consuming the call stack", () => {
    const nodes = Array.from({ length: 12000 }, (_, index) =>
      node(String(index), index ? String(index - 1) : null),
    );
    expect(flattenPlaces({ roots: ["0"], nodes }).at(-1)?.depth).toBe(11999);
  });
  it("maps all draft flags and preserves an unknown icon without changing a stable key", () => {
    const managed: ManagedNodeKind = {
      ...kind,
      version: 3,
      is_system: false,
      archived_at: null,
      icon: "future-icon",
    };
    const draft = typeDraftFor(managed);
    draft.displayName = "  Work room  ";
    expect(typePayload(draft)).toEqual({
      display_name: "Work room",
      icon: "future-icon",
      is_structural: true,
      suggests_children: true,
      usually_portable: false,
      label_by_default: false,
    });
    expect(typePayload(emptyTypeDraft()).icon).toBeNull();
    expect(managed.display_name).toBe("Room");
    expect(draft.stableKey).toBe("room");
  });
  it("describes flags in their original order and keeps the flexible fallback", () => {
    expect(
      typeDetail({ ...kind, usually_portable: true, label_by_default: true }),
    ).toBe(
      "acts as a place · can contain things · usually portable · label by default",
    );
    expect(
      typeDetail({ ...kind, is_structural: false, suggests_children: false }),
    ).toBe("a flexible record type");
  });
  it("offers containers as move destinations, never the record or anything inside it", () => {
    const item = (
      id: string,
      parent: string | null,
      is_container: boolean,
    ) => ({
      ...node(id, parent),
      is_container,
    });
    const nodes = [
      item("home", null, true),
      item("record", "home", true),
      item("inner", "record", true),
      item("deeper", "inner", true),
      item("legacy-parent", "home", false),
      item("loose-item-with-child", "home", false),
      item("shelf", "home", true),
      { ...node("old-server-shelf", "home") },
    ];
    expect(
      moveDestinations(nodes, "record", "legacy-parent").map(({ id }) => id),
    ).toEqual(["home", "legacy-parent", "shelf", "old-server-shelf"]);
    expect(
      moveDestinations(nodes, "inner", "record").map(({ id }) => id),
    ).toEqual(["home", "record", "shelf", "old-server-shelf"]);
  });
});
