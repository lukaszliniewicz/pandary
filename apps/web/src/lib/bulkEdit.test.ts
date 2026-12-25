import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  AttributeDefinition,
  CatalogueCommand,
  CatalogueCommandReceipt,
  CatalogueCommandResult,
} from "$lib/api/types";
import { runCatalogueCommands } from "$lib/api/catalogueCommands";
import {
  applyBulkEdit,
  bulkCommand,
  bulkProperties,
  previewBulkEdit,
  undoBulkEdit,
  type BulkChange,
} from "./bulkEdit";

vi.mock("$lib/api/catalogueCommands", () => ({
  runCatalogueCommands: vi.fn(),
}));
const run = vi.mocked(runCatalogueCommands);

const records = ["a", "b", "c", "d"].map((id) => ({
  id,
  title: id.toUpperCase(),
  parentId: null,
}));

const define = (
  key: string,
  kinds: string[],
  extra: Partial<AttributeDefinition> = {},
) =>
  ({
    id: `${key}-${extra.revision ?? 1}`,
    key,
    display_name: key,
    revision: 1,
    value_type: "text",
    value_schema: {},
    display_priority: 0,
    applicable_kind_keys: kinds,
    retired_at: null,
    ...extra,
  }) as AttributeDefinition;

/** Answers a batch, with each record's outcome and version 7 before it. */
function answer(outcomes: Record<string, Partial<CatalogueCommandResult>>) {
  run.mockImplementation(async (commands) => {
    const nodes = commands.map((command) => (command as { node: string }).node);
    return {
      operation_id: "op",
      dry_run: false,
      applied: true,
      results: nodes.map((node, index) => ({
        index,
        op: commands[index]!.op,
        node_id: node,
        changed: false,
        summary: "",
        ...outcomes[node],
      })),
      nodes: nodes.map((id) => ({
        id,
        version: outcomes[id]?.changed ? 8 : 7,
        previous_version: 7,
      })),
    } as unknown as CatalogueCommandReceipt;
  });
}
const sent = (call: number) => run.mock.calls[call]![0] as CatalogueCommand[];

beforeEach(() => {
  run.mockReset();
});

describe("bulk edit", () => {
  it("fills only the gaps of a property unless told to replace", () => {
    const change: BulkChange = {
      kind: "property",
      action: "set",
      key: "colour",
      revision: 2,
      value: "red",
      unit: null,
      replaceConfirmed: false,
    };
    expect(bulkCommand(change, "a")).toEqual({
      op: "set_property",
      node: "a",
      key: "colour",
      value: "red",
      unit: null,
      expected_definition_revision: 2,
      only_if_empty: true,
    });
    expect(bulkCommand({ ...change, replaceConfirmed: true }, "a", 3)).toEqual(
      expect.objectContaining({ only_if_empty: false, expected_version: 3 }),
    );
  });

  it("replaces every category, or removes them all", () => {
    expect(
      bulkCommand(
        { kind: "category", action: "replace", categoryId: "books" },
        "a",
      ),
    ).toEqual({ op: "set_categories", node: "a", categories: ["books"] });
    expect(
      bulkCommand(
        { kind: "category", action: "replace", categoryId: null },
        "a",
      ),
    ).toEqual({ op: "set_categories", node: "a", categories: [] });
  });

  it("previews without saving, then changes only those records as they were", async () => {
    answer({
      a: { changed: true },
      b: { changed: true, replaced_suggestion: true },
      c: { changed: false },
      d: { changed: false, kept_confirmed: true },
    });
    const change: BulkChange = {
      kind: "property",
      action: "set",
      key: "colour",
      revision: 2,
      value: "red",
      unit: null,
      replaceConfirmed: false,
    };
    const preview = await previewBulkEdit(change, records);
    expect(run.mock.calls[0]![1]).toEqual({ dryRun: true });
    expect(preview.changing.map(({ record }) => record.id)).toEqual(["a", "b"]);
    expect(preview.unchanged.map(({ id }) => id)).toEqual(["c"]);
    expect(preview.kept.map(({ id }) => id)).toEqual(["d"]);
    expect(preview.suggestions.map(({ id }) => id)).toEqual(["b"]);

    const outcome = await applyBulkEdit(preview, "operation-1");
    expect(run.mock.calls[1]![1]).toEqual({ operationId: "operation-1" });
    expect(sent(1)).toEqual([
      expect.objectContaining({ node: "a", expected_version: 7 }),
      expect.objectContaining({ node: "b", expected_version: 7 }),
    ]);
    // A property has no Undo.
    expect(outcome).toEqual({ changed: 2, undo: null });
  });

  it("undoes a tag only where it was added, guarded by the new version", async () => {
    answer({ a: { changed: true }, b: { changed: false } });
    const preview = await previewBulkEdit(
      { kind: "tag", action: "add", tag: "kitchen" },
      records.slice(0, 2),
    );
    const { undo } = await applyBulkEdit(preview);
    await undoBulkEdit(undo!);
    expect(sent(2)).toEqual([
      { op: "remove_tags", node: "a", tags: ["kitchen"], expected_version: 8 },
    ]);
    // A second try after a lost answer is the same operation, not a new one.
    await undoBulkEdit(undo!);
    const [, , first, second] = run.mock.calls.map(([, options]) => options);
    expect(first!.operationId).toBeTruthy();
    expect(second!.operationId).toBe(first!.operationId);
  });

  it("offers no Undo once a suggested tag was confirmed or removed", async () => {
    answer({
      a: { changed: true },
      b: { changed: true, replaced_suggestion: true },
    });
    const preview = await previewBulkEdit(
      { kind: "tag", action: "remove", tag: "kitchen" },
      records.slice(0, 2),
    );
    expect((await applyBulkEdit(preview)).undo).toBeNull();
  });

  it("offers only properties that every kind can have, in their newest form", () => {
    const offered = bulkProperties(
      [
        define("colour", ["item", "book"]),
        define("colour", ["item", "book"], { revision: 2 }),
        define("pages", ["book"]),
        define("old", ["item", "book"], { retired_at: "2026-01-01" }),
        define("internal", ["item", "book"], { value_type: "json" }),
      ],
      ["item", "book"],
    );
    expect(offered.map(({ id }) => id)).toEqual(["colour-2"]);
  });

  it("leaves who has a record to lending", () => {
    const offered = bulkProperties(
      [
        define("lent_to", ["item"], { value_type: "text" }),
        define("lent_on", ["item"], { value_type: "date" }),
        define("due_back", ["item"], { value_type: "date" }),
      ],
      ["item"],
    );
    expect(offered.map(({ key }) => key)).toEqual(["due_back"]);
  });
});
