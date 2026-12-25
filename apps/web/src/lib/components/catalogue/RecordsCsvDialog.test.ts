// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AttributeDefinition } from "$lib/api/types";
import RecordsCsvDialog from "./RecordsCsvDialog.svelte";

function definition(
  key: string,
  overrides: Partial<AttributeDefinition> = {},
): AttributeDefinition {
  return {
    id: `${key}-${overrides.revision ?? 1}`,
    key,
    revision: 1,
    display_name: key,
    display_priority: 0,
    retired_at: null,
    ...overrides,
  } as AttributeDefinition;
}

function open(search: string, definitions: AttributeDefinition[] = []) {
  const onstart = vi.fn();
  render(RecordsCsvDialog, {
    params: new URLSearchParams(search),
    filtered: false,
    definitions,
    onclose: vi.fn(),
    onstart,
  });
  return onstart;
}

const link = () =>
  screen.getByRole("link", { name: "Download CSV" }) as HTMLAnchorElement;

afterEach(cleanup);

describe("RecordsCsvDialog", () => {
  it("exports every property in use unless told otherwise", () => {
    open("limit=48&offset=0&search_mode=lexical&kind=book&scope=items");
    expect(link().getAttribute("href")).toBe(
      "/api/v1/export/records.csv?kind=book&scope=items",
    );
    expect(screen.queryByRole("note")).toBeNull();
  });

  it("asks for the chosen properties in the order they are listed", async () => {
    open("search_mode=lexical", [
      definition("colour", { display_name: "Colour", display_priority: 1 }),
      definition("price", { display_name: "Price", display_priority: 9 }),
      definition("price", { display_name: "Old", retired_at: "2026-01-01" }),
      definition("gone", { display_name: "Gone", retired_at: "2026-01-01" }),
    ]);
    await fireEvent.click(
      screen.getByRole("radio", { name: "Only the ones I choose" }),
    );
    expect(screen.queryByRole("link", { name: "Download CSV" })).toBeNull();
    expect(
      screen
        .getAllByRole("checkbox")
        .map((box) => box.closest("label")!)
        .map((label) => label.textContent!.trim()),
    ).toEqual(["Price", "Colour"]);
    await fireEvent.click(screen.getByRole("checkbox", { name: "Colour" }));
    await fireEvent.click(screen.getByRole("checkbox", { name: "Price" }));
    expect(link().getAttribute("href")).toBe(
      "/api/v1/export/records.csv?properties=price&properties=colour",
    );
  });

  it("says that a smart search is exported by its words", () => {
    open("search_mode=hybrid&semantic_sources=image&q=lamp");
    expect(screen.getByRole("note").textContent).toContain("“lamp”");
    expect(link().getAttribute("href")).toBe(
      "/api/v1/export/records.csv?q=lamp",
    );
  });
});
