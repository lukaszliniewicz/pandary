import { describe, expect, it } from "vitest";

import {
  missingText,
  sameSearch,
  savedViewParams,
  savedViewQuery,
} from "./savedViews";

const address =
  "limit=48&offset=96&search_mode=hybrid&semantic_sources=description&semantic_sources=image&q=lamp&loose_only=true&scope=items&property_filters=" +
  encodeURIComponent(
    JSON.stringify([{ key: "signed", operator: "eq", value: false }]),
  );

describe("saved views", () => {
  it("stores a search without its paging and opens it unchanged", () => {
    const query = savedViewQuery(new URLSearchParams(address));
    expect(query).toEqual({
      search_mode: "hybrid",
      semantic_sources: ["description", "image"],
      q: "lamp",
      loose_only: true,
      scope: "items",
      property_filters: [{ key: "signed", operator: "eq", value: false }],
    });
    expect(savedViewQuery(savedViewParams(query))).toEqual(query);
  });

  it("recognises the same search whatever the order or empty fields", () => {
    expect(
      sameSearch(
        { scope: "items", q: "lamp", loose_only: false, tag: "" },
        { q: "lamp", scope: "items" },
      ),
    ).toBe(true);
    expect(sameSearch({ q: "lamp" }, { q: "lamps" })).toBe(false);
  });

  it("tells a filter for No from a filter for Yes", () => {
    const signed = (value: boolean) => ({
      property_filters: [{ key: "signed", operator: "eq" as const, value }],
    });
    expect(sameSearch(signed(true), signed(false))).toBe(false);
  });

  it("names what is gone, as far as anybody still knows", () => {
    expect(
      missingText([
        { field: "category_id", key: null, label: "Books" },
        { field: "location_id", key: null, label: null },
        { field: "property_filters", key: "colour", label: null },
      ]),
    ).toBe("The category “Books”, a place and the property “colour”");
  });
});
