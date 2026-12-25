import { describe, expect, it } from "vitest";

import {
  matchesWords,
  buildCatalogueSearchParams,
  resolveCatalogueSearchScope,
  resolveCatalogueSearchPreferences,
} from "./catalogueSearch";

describe("catalogue search preferences", () => {
  it("lets explicit URL modality choices override browser-local defaults", () => {
    expect(
      resolveCatalogueSearchPreferences(
        "semantic",
        "hybrid",
        ["image"],
        "description,image",
      ),
    ).toEqual({ mode: "semantic", sources: ["image"] });
  });

  it("falls back to both semantic lanes when saved values are missing or invalid", () => {
    expect(
      resolveCatalogueSearchPreferences(null, "unknown", [], "not-a-lane"),
    ).toEqual({
      mode: "lexical",
      sources: ["description", "image"],
    });
  });

  it("sends only selected semantic lanes and omits them from lexical requests", () => {
    const base = {
      offset: 0,
      query: "  red wrench  ",
      kind: "",
      recordState: "",
      locationId: "",
      collectionId: "",
      categoryId: "",
      categoryState: "" as const,
      material: "",
      colour: "",
      condition: "",
      looseOnly: false,
      includeArchived: false,
      scope: "items" as const,
    };
    const semantic = buildCatalogueSearchParams({
      ...base,
      mode: "hybrid",
      sources: ["image"],
    });
    const lexical = buildCatalogueSearchParams({
      ...base,
      mode: "lexical",
      sources: ["description", "image"],
    });

    expect(semantic.get("q")).toBe("red wrench");
    expect(semantic.getAll("semantic_sources")).toEqual(["image"]);
    expect(lexical.getAll("semantic_sources")).toEqual([]);
    expect(semantic.get("scope")).toBe("items");
  });

  it("keeps catalogue results focused on things unless the URL asks otherwise", () => {
    expect(resolveCatalogueSearchScope(null)).toBe("items");
    expect(resolveCatalogueSearchScope("places")).toBe("places");
    expect(resolveCatalogueSearchScope("everything")).toBe("everything");
    expect(resolveCatalogueSearchScope("photos")).toBe("photos");
    expect(resolveCatalogueSearchScope("notes")).toBe("notes");
    expect(resolveCatalogueSearchScope("nonsense")).toBe("items");
  });

  it("does not rewrite special server-supported scopes in requests", () => {
    const params = buildCatalogueSearchParams({
      offset: 0,
      mode: "lexical",
      sources: [],
      query: "",
      kind: "",
      recordState: "",
      locationId: "",
      collectionId: "",
      categoryId: "",
      categoryState: "",
      material: "",
      colour: "",
      condition: "",
      looseOnly: false,
      includeArchived: false,
      scope: resolveCatalogueSearchScope("photos"),
    });

    expect(params.get("scope")).toBe("photos");
  });

  it("serializes a governed category filter by ID", () => {
    const params = buildCatalogueSearchParams({
      offset: 0,
      mode: "lexical",
      sources: [],
      query: "",
      kind: "",
      recordState: "",
      locationId: "",
      collectionId: "",
      categoryId: "category-tools",
      categoryState: "",
      material: "",
      colour: "",
      condition: "",
      looseOnly: false,
      includeArchived: false,
      scope: "items",
    });

    expect(params.get("category_id")).toBe("category-tools");
  });

  it("serializes a virtual collection filter by ID", () => {
    const params = buildCatalogueSearchParams({
      offset: 0,
      mode: "lexical",
      sources: [],
      query: "",
      kind: "",
      recordState: "",
      locationId: "",
      collectionId: "collection-tools",
      categoryId: "",
      categoryState: "",
      material: "",
      colour: "",
      condition: "",
      looseOnly: false,
      includeArchived: false,
      scope: "items",
    });

    expect(params.get("collection_id")).toBe("collection-tools");
  });
});

describe("matching the words typed", () => {
  const similar = (title: string | null) => ({
    title,
    match_reasons: ["fuzzy_title"],
  });

  it("tells a longer form of a word from a title that only looks like it", () => {
    expect(matchesWords(similar("Desk lamps"), "lamp")).toBe(true);
    expect(matchesWords(similar("Red Toolbox"), "toolb RED")).toBe(true);
    expect(matchesWords(similar("Ladder"), "lamp")).toBe(false);
    expect(matchesWords(similar("Clamp"), "lamp")).toBe(false);
    expect(matchesWords(similar("Red book"), "red lamp")).toBe(false);
    expect(matchesWords(similar(null), "lamp")).toBe(false);
    expect(matchesWords(similar("Lamp"), "?")).toBe(false);
  });

  it("does not stretch numbers, or guess at quotes and excluded words", () => {
    expect(matchesWords(similar("Box 12"), "box 1")).toBe(false);
    expect(matchesWords(similar("Boxes 1"), "box 1")).toBe(true);
    expect(matchesWords(similar("Desk lamps"), "lamp -desk")).toBe(false);
    expect(matchesWords(similar("Lamps, desk"), '"desk lamp"')).toBe(false);
    expect(matchesWords(similar("Table-lamps"), "table-lamp")).toBe(true);
  });

  it("trusts every other reason, and lists that no words were typed for", () => {
    expect(
      matchesWords(
        { title: "Kettle", match_reasons: ["full_text", "fuzzy_title"] },
        "lamp",
      ),
    ).toBe(true);
    expect(matchesWords({ title: "Kettle", match_reasons: [] }, "")).toBe(true);
  });
});
