import { describe, expect, it } from "vitest";
import type { AttributeDefinition } from "$lib/api/types";
import { importTargets, reportFromRefusal } from "./recordsImport";

function definition(
  key: string,
  value_type: string,
  overrides: Partial<AttributeDefinition> = {},
): AttributeDefinition {
  return {
    key,
    value_type,
    display_name: key,
    value_schema: {},
    retired_at: null,
    ...overrides,
  } as AttributeDefinition;
}

const price = {
  type: "object",
  properties: { amount: { type: "string" }, currency: { type: "string" } },
  required: ["amount", "currency", "basis"],
};

describe("importTargets", () => {
  it("offers what fits in a cell, with units and currencies apart", () => {
    const groups = importTargets([
      definition("weight", "number"),
      definition("purchase_price", "json", { value_schema: price }),
      definition("dimensions", "json"),
      definition("old", "text", { retired_at: "2026-01-01T00:00:00Z" }),
      definition("colour", "text"),
    ]);
    expect(groups.map(({ label }) => label)).toEqual([
      "Record",
      "Properties",
      "Units and currencies",
    ]);
    expect(groups[1]!.targets.map(({ value }) => value)).toEqual([
      "property:colour",
      "property:purchase_price",
      "property:weight",
    ]);
    expect(groups[2]!.targets).toEqual([
      { value: "unit:purchase_price", label: "purchase_price currency" },
      { value: "unit:weight", label: "weight unit" },
    ]);
  });
});

describe("reportFromRefusal", () => {
  it("finds the report in a refusal and nothing in other errors", () => {
    expect(reportFromRefusal({ detail: { issues: [], failed: 1 } })).toEqual({
      issues: [],
      failed: 1,
    });
    expect(reportFromRefusal({ detail: "Too large" })).toBeNull();
    expect(reportFromRefusal(null)).toBeNull();
  });
});
