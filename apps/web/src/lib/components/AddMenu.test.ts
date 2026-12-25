// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import AddMenu from "./AddMenu.svelte";

afterEach(() => cleanup());

function renderMenu() {
  const connected = vi.fn();
  const passive = vi.fn();
  render(AddMenu, {
    label: "Add processing",
    options: [
      {
        label: "Connected model",
        description: "Uses a model.",
        onselect: connected,
      },
      { label: "Passive processing", onselect: passive },
    ],
  });
  return {
    connected,
    passive,
    trigger: screen.getByRole("button", { name: "Add processing" }),
  };
}

describe("add menu", () => {
  it("opens on click and runs the chosen option", async () => {
    const { connected, trigger } = renderMenu();
    expect(screen.queryByRole("menu")).toBeNull();
    await fireEvent.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    await fireEvent.click(
      screen.getByRole("menuitem", { name: /^Connected model/ }),
    );
    expect(connected).toHaveBeenCalled();
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("works from the keyboard and returns focus on Escape", async () => {
    const { passive, trigger } = renderMenu();
    trigger.focus();
    await fireEvent.keyDown(trigger, { key: "ArrowDown" });
    await tick();
    const items = screen.getAllByRole("menuitem");
    expect(document.activeElement).toBe(items[0]);
    await fireEvent.keyDown(items[0]!, { key: "ArrowDown" });
    expect(document.activeElement).toBe(items[1]);
    await fireEvent.keyDown(items[1]!, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(trigger);
    expect(passive).not.toHaveBeenCalled();
  });
});
