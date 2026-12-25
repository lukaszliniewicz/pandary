import { describe, expect, it } from "vitest";
import type { AttributeDefinition } from "$lib/api/types";
import {
  offeredFilterDefinitions,
  parsePropertyFilters,
  propertyFilterValues,
} from "./catalogueFilters";
import {
  buildCatalogueSearchParams,
  catalogueSearchUrl,
} from "./catalogueSearch";

function definition(
  key: string,
  value_type: AttributeDefinition["value_type"],
  overrides: Partial<AttributeDefinition> = {},
): AttributeDefinition {
  return {
    id: key,
    key,
    revision: 1,
    display_name: key,
    value_type,
    value_schema: {},
    facetable: true,
    searchable: true,
    display_priority: 0,
    search_weight: 1,
    applicable_kind_keys: ["item"],
    is_system: false,
    retired_at: null,
    mutation_pin_supported: true,
    ...overrides,
  };
}

describe("catalogue filter links", () => {
  it("retains an explicit capacity unit and fills the default only when omitted", () => {
    const capacity = definition("storage_capacity", "number", {
      value_schema: { units: ["GB", "TB"], default_unit: "GB" },
    });
    const filter = {
      key: "storage_capacity",
      operator: "gte",
      value: 1,
      unit: "TB",
    };
    expect(
      propertyFilterValues(parsePropertyFilters(JSON.stringify([filter])), [
        capacity,
      ]),
    ).toEqual([filter]);
    const { unit: omitted, ...withoutUnit } = filter;
    expect(omitted).toBe("TB");
    expect(
      propertyFilterValues(
        parsePropertyFilters(JSON.stringify([withoutUnit])),
        [capacity],
      ),
    ).toEqual([{ ...withoutUnit, unit: "GB" }]);
    expect(() =>
      parsePropertyFilters(JSON.stringify([{ ...filter, unit: 1 }])),
    ).toThrow();
  });
  it("preserves number and boolean values through a complete saved search link", () => {
    const filters = [
      { key: "quantity", operator: "gte", value: 0 },
      { key: "quantity", operator: "lte", value: 10 },
      { key: "signed", operator: "eq", value: false },
      { key: "colour", operator: "contains", value: "red" },
    ];
    const params = buildCatalogueSearchParams({
      offset: 0,
      mode: "hybrid",
      sources: ["image"],
      query: " stamps ",
      kind: "item",
      recordState: "archived",
      locationId: "drawer",
      collectionId: "stamps",
      categoryId: "collectibles",
      categoryState: "",
      material: "",
      colour: "",
      condition: "",
      looseOnly: true,
      includeArchived: false,
      scope: "everything",
      propertyFilters: filters as Parameters<
        typeof buildCatalogueSearchParams
      >[0]["propertyFilters"],
      tag: " Grandpa ",
    });
    const url = catalogueSearchUrl(
      new URL(
        "http://localhost/catalogue?colour=old&focus=1&offset=48&unrelated=yes",
      ),
      params,
    );
    expect(url.searchParams.get("include_archived")).toBe("true");
    expect(url.searchParams.get("state")).toBe("archived");
    expect(url.searchParams.get("tag")).toBe("Grandpa");
    expect(url.searchParams.get("location_id")).toBe("drawer");
    expect(url.searchParams.get("unrelated")).toBe("yes");
    expect(url.searchParams.has("colour")).toBe(false);
    expect(url.searchParams.has("offset")).toBe(false);
    const definitions = [
      definition("quantity", "number"),
      definition("signed", "boolean"),
      definition("colour", "text"),
    ];
    expect(
      propertyFilterValues(
        parsePropertyFilters(url.searchParams.get("property_filters")),
        definitions,
      ),
    ).toEqual(filters);
  });

  it("rejects broken or duplicate filter links instead of silently broadening a saved search", () => {
    for (const input of [
      "{bad",
      "{}",
      '[{"key":"colour","operator":"eq","value":null}]',
      '[{"key":"colour","operator":"eq","value":"red","extra":1}]',
      JSON.stringify(
        Array.from({ length: 2 }, () => ({
          key: "quantity",
          operator: "gte",
          value: 1,
        })),
      ),
    ])
      expect(() => parsePropertyFilters(input)).toThrow();
  });

  it("uses active configuration and kind applicability rather than a hard-coded property list", () => {
    const definitions = [
      definition("custom", "date"),
      definition("colour", "text", { revision: 1, retired_at: "2026-10-01" }),
      definition("colour", "text", { revision: 2, facetable: false }),
      definition("dimensions", "measurement"),
      definition("book_only", "identifier", { applicable_kind_keys: ["book"] }),
    ];
    expect(
      offeredFilterDefinitions(definitions, "item").map((row) => row.key),
    ).toEqual(["custom"]);
    expect(
      offeredFilterDefinitions(definitions, "book").map((row) => row.key),
    ).toEqual(["book_only"]);
  });
});
