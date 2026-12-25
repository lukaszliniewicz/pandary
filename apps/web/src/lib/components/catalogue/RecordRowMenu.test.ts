// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import RecordRowMenu from "./RecordRowMenu.svelte";

afterEach(() => cleanup());

function renderMenu(count = 1, selected = false) {
  const handlers = {
    onmove: vi.fn(),
    ondelete: vi.fn(),
    ontoggleselect: vi.fn(),
    onclose: vi.fn(),
  };
  render(RecordRowMenu, {
    x: 10,
    y: 10,
    title: "Lamp",
    recordId: "lamp",
    count,
    selected,
    ...handlers,
  });
  return handlers;
}

describe("record row menu", () => {
  it("acts on one record: move, select and delete", async () => {
    const { onmove, ondelete, ontoggleselect, onclose } = renderMenu();
    const items = screen
      .getAllByRole("menuitem")
      .map((item) => item.textContent?.trim());
    expect(items).toEqual([
      "Move to…",
      "Select",
      "Open",
      "Open in a new tab",
      "Delete…",
    ]);
    await fireEvent.click(screen.getByRole("menuitem", { name: "Select" }));
    expect(ontoggleselect).toHaveBeenCalled();
    await fireEvent.click(screen.getByRole("menuitem", { name: "Delete…" }));
    expect(ondelete).toHaveBeenCalled();
    expect(onclose).toHaveBeenCalled();
    expect(onmove).not.toHaveBeenCalled();
  });

  it("speaks for the whole selection when the row is part of it", () => {
    renderMenu(3, true);
    expect(
      screen.getByRole("menuitem", { name: "Move 3 selected to…" }),
    ).toBeTruthy();
    expect(screen.getByRole("menuitem", { name: "Deselect" })).toBeTruthy();
    expect(
      screen.getByRole("menuitem", { name: "Delete 3 selected…" }),
    ).toBeTruthy();
  });
});
