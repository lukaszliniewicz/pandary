import { describe, expect, it } from "vitest";
import { flattenCaptureLocations } from "./capture";
import type { LocationNode } from "$lib/api/types";

const node = (id: string, parent_id: string | null): LocationNode =>
  ({
    id,
    parent_id,
    name: id,
    kind: { key: "box", display_name: "Box" },
  }) as LocationNode;

describe("capture locations", () => {
  it("preserves sibling order/depth and orphan roots without changing inputs", () => {
    const input = [
      node("child", "root"),
      node("root", null),
      node("sibling", "root"),
      node("orphan", "missing"),
    ];
    const output = flattenCaptureLocations(input);
    expect(output.map(({ id, depth }) => [id, depth])).toEqual([
      ["root", 0],
      ["child", 1],
      ["sibling", 1],
      ["orphan", 0],
    ]);
    expect(input[0]).not.toHaveProperty("depth");
  });
  it("visits duplicate IDs, self loops and disconnected cycles once", () => {
    expect(
      flattenCaptureLocations([
        node("a", "b"),
        node("b", "a"),
        node("a", null),
        node("self", "self"),
      ]).map(({ id }) => id),
    ).toEqual(["a", "b", "self"]);
    expect(flattenCaptureLocations([])).toEqual([]);
  });
  it("walks deep trees iteratively", () => {
    const input = Array.from({ length: 12000 }, (_, i) =>
      node(String(i), i ? String(i - 1) : null),
    );
    const output = flattenCaptureLocations(input);
    expect(output).toHaveLength(12000);
    expect(output.at(-1)?.depth).toBe(11999);
  });
});
