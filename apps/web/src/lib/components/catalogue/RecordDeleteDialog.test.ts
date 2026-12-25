// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import RecordDeleteDialog from "./RecordDeleteDialog.svelte";

afterEach(() => cleanup());

const lamp = { id: "lamp", title: "Lamp", parentId: "study" };
const box = { id: "box", title: "Box", parentId: "study" };

describe("record delete dialog", () => {
  it("asks once, starting on Cancel", async () => {
    const onconfirm = vi.fn();
    const onclose = vi.fn();
    render(RecordDeleteDialog, { records: [lamp], onconfirm, onclose });
    expect(
      screen.getByRole("heading", { name: "Move “Lamp” to Trash?" }),
    ).toBeTruthy();
    expect(document.activeElement?.textContent?.trim()).toBe("Cancel");
    await fireEvent.click(
      screen.getByRole("button", { name: /Move to Trash/ }),
    );
    expect(onconfirm).toHaveBeenCalled();
    await fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(onclose).toHaveBeenCalled();
  });

  it("lists several records and shows why it could not delete them", () => {
    render(RecordDeleteDialog, {
      records: [lamp, box],
      error: "“Box” still holds things.",
      onconfirm: vi.fn(),
      onclose: vi.fn(),
    });
    expect(
      screen.getByRole("heading", { name: "Move 2 records to Trash?" }),
    ).toBeTruthy();
    expect(screen.getByText("Lamp")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("still holds");
    // Focus returns to Cancel after a failed attempt, so Escape still works.
    expect(document.activeElement?.textContent?.trim()).toBe("Cancel");
  });

  it("stays open while busy", async () => {
    const onclose = vi.fn();
    render(RecordDeleteDialog, {
      records: [lamp],
      busy: true,
      onconfirm: vi.fn(),
      onclose,
    });
    await fireEvent.keyDown(window, { key: "Escape" });
    expect(onclose).not.toHaveBeenCalled();
  });
});
