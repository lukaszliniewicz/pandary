import { describe, expect, it } from "vitest";
import type { Category } from "$lib/api/types";
import {
  categoryTreeOrder,
  categoryTreeRows,
  reconcileCategoryExpansion,
  selectableCategoryParents,
} from "./categoryTree";
function category(
  id: string,
  parent_id: string | null = null,
  extra: Partial<Category> = {},
): Category {
  return {
    id,
    parent_id,
    stable_key: id,
    display_name: id,
    full_path: [id],
    revision: 1,
    sort_order: 0,
    archived_at: null,
    origin: "user",
    governance_state: "governed",
    ...extra,
  };
}
describe("Category tree calculations", () => {
  it("sorts siblings without mutating server order and keeps orphan roots visible", () => {
    const values = [
      category("z"),
      category("child", "a"),
      category("orphan", "missing"),
      category("a"),
    ];
    const original = [...values];
    expect(categoryTreeOrder(values).map((item) => item.id)).toEqual([
      "a",
      "child",
      "orphan",
      "z",
    ]);
    expect(
      categoryTreeRows(values, new Set()).map((row) => [
        row.category.id,
        row.depth,
        row.hasChildren,
      ]),
    ).toEqual([
      ["a", 0, true],
      ["orphan", 0, false],
      ["z", 0, false],
    ]);
    expect(
      categoryTreeRows(values, new Set(["a"])).map((row) => [
        row.category.id,
        row.depth,
      ]),
    ).toEqual([
      ["a", 0],
      ["child", 1],
      ["orphan", 0],
      ["z", 0],
    ]);
    expect(values).toEqual(original);
  });
  it("initializes only once, drops removed IDs and reveals all ancestors", () => {
    const values = [
      category("root"),
      category("branch", "root"),
      category("leaf", "branch"),
    ];
    expect(reconcileCategoryExpansion(values, ["removed"], true)).toEqual([
      "root",
    ]);
    expect(reconcileCategoryExpansion(values, [], false)).toEqual([]);
    expect(
      reconcileCategoryExpansion(values, ["removed"], false, "leaf"),
    ).toEqual(["branch", "root"]);
  });
  it("excludes self, descendants, archived and ungoverned parents, even with cycles", () => {
    const values = [
      category("self", "child"),
      category("child", "self"),
      category("grandchild", "child"),
      category("valid"),
      category("archived", null, { archived_at: "2026-10-01" }),
      category("provisional", null, { governance_state: "provisional" }),
    ];
    expect(
      selectableCategoryParents(values, "self").map((item) => item.id),
    ).toEqual(["valid"]);
    expect(reconcileCategoryExpansion(values, [], false, "grandchild")).toEqual(
      ["child", "self"],
    );
    expect(categoryTreeOrder(values).map((item) => item.id)).toEqual([
      "archived",
      "provisional",
      "valid",
    ]);
  });
});
