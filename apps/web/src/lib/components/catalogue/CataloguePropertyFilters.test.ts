// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, expect, it } from "vitest";
import type { AttributeDefinition } from "$lib/api/types";
import type { PropertyFilterDraft } from "$lib/catalogueFilters";
import CataloguePropertyFilters from "./CataloguePropertyFilters.svelte";

afterEach(() => cleanup());

function definition(key: string): AttributeDefinition {
  return {
    id: key,
    key,
    revision: 1,
    display_name: key,
    value_type: "text",
    value_schema: {},
    facetable: true,
    searchable: true,
    display_priority: 0,
    search_weight: 1,
    applicable_kind_keys: ["item"],
    is_system: false,
    retired_at: null,
    mutation_pin_supported: true,
  };
}

function mountFilters(drafts: PropertyFilterDraft[]) {
  return render(CataloguePropertyFilters, {
    props: {
      drafts,
      definitions: [definition("colour"), definition("brand")],
      kind: "item",
      contextFor: () => "",
      loading: false,
      error: "",
      retry: () => {},
    },
  });
}

function addFilter(key: string) {
  return fireEvent.change(screen.getByLabelText("Add property filter"), {
    target: { value: key },
  });
}

it("keeps new filter ids unique after the panel is closed and reopened", async () => {
  // The first panel adds a filter; the page keeps that draft while the panel
  // is closed, then hands it to the reopened panel.
  const first = mountFilters([]);
  await addFilter("colour");
  first.unmount();
  const kept: PropertyFilterDraft[] = [
    { id: "new-1", key: "colour", operator: "eq", value: "" },
  ];

  mountFilters(kept);
  await addFilter("brand");

  expect(
    screen.getAllByRole("button", { name: /Remove .* filter/ }),
  ).toHaveLength(2);
});
