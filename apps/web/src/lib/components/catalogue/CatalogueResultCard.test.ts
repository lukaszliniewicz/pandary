// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CatalogueResult } from "$lib/api/types";
import { endRecordDrag, recordDrag } from "$lib/recordDrag.svelte";
import CatalogueResultCard from "./CatalogueResultCard.svelte";

vi.mock("$lib/api/client", () => ({
  mediaUrl: (mediaId: string) => `/media/${mediaId}`,
}));

const result: CatalogueResult = {
  id: "box-12",
  parent_id: "shelf",
  kind: {
    id: "kind-box",
    key: "box",
    display_name: "Box",
    icon: "package",
    suggests_children: true,
    label_by_default: true,
    usually_portable: true,
    is_structural: false,
  },
  title: "Cables",
  description: null,
  record_state: "ready",
  version: 3,
  breadcrumb: [
    { id: "home", name: "Home", kind_key: "place", code: null },
    { id: "shelf", name: "Shelf", kind_key: "shelf", code: "shelf_1" },
  ],
  representative_media_id: null,
  matched_media_id: null,
  taxonomy_paths: [],
  attributes: {},
  tags: [],
  bibliographic: {},
  score: 1,
  match_reasons: [],
  code: "12",
  is_container: true,
  matched_former_code: null,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
};

afterEach(() => {
  endRecordDrag();
  cleanup();
});

describe("catalogue result codes", () => {
  it.each(["list", "grid"] as const)(
    "shows the code beside the title and coded places in the %s view",
    (view) => {
      render(CatalogueResultCard, { result, view });
      const code = screen.getByText("#12");
      expect(code.closest(".result-title")?.textContent).toContain("Cables");
      expect(screen.getByText("Home / Shelf #shelf_1")).toBeTruthy();
      expect(screen.queryByText(/Former code/)).toBeNull();
    },
  );

  it("notes when the search matched a former code", () => {
    render(CatalogueResultCard, {
      result: { ...result, matched_former_code: "7" },
      view: "list",
    });
    expect(screen.getByText("Former code 7")).toBeTruthy();
  });

  it("shows no chip for a record without a code", () => {
    render(CatalogueResultCard, {
      result: { ...result, code: null, breadcrumb: [] },
      view: "grid",
    });
    expect(screen.queryByText(/^#/)).toBeNull();
    expect(screen.getByText("Loose / unassigned")).toBeTruthy();
  });
});

describe("catalogue result actions", () => {
  it("opens actions from a right-click or the actions button", async () => {
    const onmenu = vi.fn();
    render(CatalogueResultCard, { result, view: "list", onmenu });
    const link = screen.getByRole("link");
    expect(link.getAttribute("draggable")).toBe("true");
    await fireEvent.contextMenu(link, { clientX: 40, clientY: 60 });
    expect(onmenu).toHaveBeenLastCalledWith(40, 60);
    await fireEvent.click(
      screen.getByRole("button", { name: "Actions for Cables" }),
    );
    expect(onmenu).toHaveBeenCalledTimes(2);
  });

  it("stays a plain link where no actions are offered", () => {
    render(CatalogueResultCard, { result, view: "list" });
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByRole("link").getAttribute("draggable")).toBeNull();
  });
});

describe("catalogue result selection", () => {
  function renderSelectable(selecting = false, selected = false) {
    const onselect = vi.fn();
    render(CatalogueResultCard, {
      result,
      view: "list",
      onmenu: vi.fn(),
      onselect,
      selecting,
      selected,
    });
    return { onselect, link: screen.getByRole("link") };
  }

  it("ticks with Ctrl or ⌘ and extends with Shift, without opening", async () => {
    const { onselect, link } = renderSelectable();
    expect(await fireEvent.click(link, { ctrlKey: true })).toBe(false);
    expect(onselect).toHaveBeenLastCalledWith("toggle");
    expect(await fireEvent.click(link, { metaKey: true })).toBe(false);
    expect(await fireEvent.click(link, { shiftKey: true })).toBe(false);
    expect(onselect).toHaveBeenLastCalledWith("range");
  });

  it("opens on a plain click until something is selected", async () => {
    const { onselect, link } = renderSelectable();
    expect(await fireEvent.click(link)).toBe(true);
    expect(onselect).not.toHaveBeenCalled();
    cleanup();
    const selecting = renderSelectable(true);
    expect(await fireEvent.click(selecting.link)).toBe(false);
    expect(selecting.onselect).toHaveBeenCalledWith("toggle");
  });

  it("offers a tick box that reflects the selection", async () => {
    const { onselect } = renderSelectable(true, true);
    const box = screen.getByRole("checkbox", { name: "Select Cables" });
    expect((box as HTMLInputElement).checked).toBe(true);
    await fireEvent.click(box);
    expect(onselect).toHaveBeenCalledWith("toggle");
  });

  it("drags the whole selection when given one", async () => {
    const selection = [
      { id: "box-12", title: "Cables", parentId: "shelf" },
      { id: "lamp", title: "Lamp", parentId: "shelf" },
    ];
    render(CatalogueResultCard, {
      result,
      view: "list",
      onmenu: vi.fn(),
      dragSet: () => selection,
    });
    await fireEvent.dragStart(screen.getByRole("link"), {
      dataTransfer: { setData: vi.fn(), effectAllowed: "all" },
    });
    expect(recordDrag.records.map((record) => record.id)).toEqual([
      "box-12",
      "lamp",
    ]);
  });
});

it.each(["list", "grid"] as const)(
  "says who has the thing in the %s view, and not a second time as a property",
  (view) => {
    render(CatalogueResultCard, {
      result: {
        ...result,
        attributes: { lent_to: "Anna", lent_on: "2026-12-01", colour: "red" },
      },
      view,
    });
    expect(screen.getAllByText(/Anna/)).toHaveLength(1);
    expect(screen.getByText("Lent to Anna")).toBeTruthy();
    expect(screen.queryByText("Lent on")).toBeNull();
  },
);
