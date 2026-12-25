// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LocationNode } from "$lib/api/types";
import {
  endRecordDrag,
  RECORD_DRAG_TYPE,
  startRecordDrag,
} from "$lib/recordDrag.svelte";
import PlaceTreeSidebar from "./PlaceTreeSidebar.svelte";

const kind = {
  id: "kind-box",
  key: "box",
  display_name: "Box",
  icon: null,
  suggests_children: true,
  label_by_default: false,
  usually_portable: true,
  is_structural: false,
};

function place(id: string, name: string, parent: string | null): LocationNode {
  return {
    id,
    parent_id: parent,
    name,
    kind,
    record_state: "ready",
    version: 1,
    direct_child_count: 0,
    is_container: true,
  };
}

const nodes = [
  place("home", "Home", null),
  place("study", "Study", "home"),
  place("garage", "Garage", "home"),
  place("box", "Blue box", "garage"),
];

function dataTransfer(): DataTransfer {
  const data = new Map<string, string>();
  return {
    get types() {
      return [...data.keys()];
    },
    setData: (type: string, value: string) => void data.set(type, value),
    getData: (type: string) => data.get(type) ?? "",
    effectAllowed: "all",
    dropEffect: "none",
  } as unknown as DataTransfer;
}

function rowOf(name: string): HTMLElement {
  return screen.getByRole("button", { name }).closest(".tree-row")!;
}

afterEach(() => {
  endRecordDrag();
  cleanup();
});

function renderTree(
  ondrop = vi.fn(),
  onselect = vi.fn(),
  treeNodes: LocationNode[] = nodes,
) {
  render(PlaceTreeSidebar, {
    nodes: treeNodes,
    roots: ["home"],
    loading: false,
    collapsed: false,
    activeId: null,
    looseActive: false,
    oncollapse: vi.fn(),
    onselect,
    onselectloose: vi.fn(),
    ondrop,
  });
  return { ondrop, onselect };
}

describe("place tree sidebar", () => {
  it("filters the catalogue by the chosen place", async () => {
    const { onselect } = renderTree();
    await fireEvent.click(screen.getByRole("button", { name: "Study" }));
    expect(onselect).toHaveBeenCalledWith("study");
  });

  it("moves a dragged place into another place, never into itself", async () => {
    const { ondrop } = renderTree();
    const transfer = dataTransfer();
    await fireEvent.dragStart(rowOf("Garage"), { dataTransfer: transfer });
    expect(transfer.types).toContain(RECORD_DRAG_TYPE);

    const into = await fireEvent.dragOver(rowOf("Blue box"), {
      dataTransfer: transfer,
    });
    // An accepted dragover is cancelled; a refused one is left alone.
    expect(into).toBe(true);
    const onto = await fireEvent.dragOver(rowOf("Study"), {
      dataTransfer: transfer,
    });
    expect(onto).toBe(false);
    expect(rowOf("Study").classList.contains("drop-target")).toBe(true);

    await fireEvent.drop(rowOf("Study"), { dataTransfer: transfer });
    expect(ondrop).toHaveBeenCalledWith(
      [{ id: "garage", title: "Garage", parentId: "home" }],
      "study",
    );
  });

  it("clears the drop highlight when a drag ends elsewhere", async () => {
    renderTree();
    const transfer = dataTransfer();
    await fireEvent.dragStart(rowOf("Garage"), { dataTransfer: transfer });
    await fireEvent.dragOver(rowOf("Study"), { dataTransfer: transfer });
    expect(rowOf("Study").classList.contains("drop-target")).toBe(true);
    // Escape or a drop outside the tree ends the drag on its source only.
    await fireEvent.dragEnd(rowOf("Garage"), { dataTransfer: transfer });
    expect(rowOf("Study").classList.contains("drop-target")).toBe(false);
  });

  it("keeps a demoted record that still holds things, without taking drops", async () => {
    const shelf = {
      ...place("shelf", "Old shelf", "study"),
      is_container: false,
      direct_child_count: 1,
    };
    const { ondrop } = renderTree(vi.fn(), vi.fn(), [
      ...nodes,
      shelf,
      place("tin", "Tin", "shelf"),
    ]);
    await fireEvent.click(
      screen.getByRole("button", { name: "Expand Old shelf" }),
    );
    expect(screen.getByRole("button", { name: "Tin" })).toBeTruthy();

    const transfer = dataTransfer();
    await fireEvent.dragStart(rowOf("Blue box"), { dataTransfer: transfer });
    const onto = await fireEvent.dragOver(rowOf("Old shelf"), {
      dataTransfer: transfer,
    });
    expect(onto).toBe(true);
    await fireEvent.drop(rowOf("Old shelf"), { dataTransfer: transfer });
    expect(ondrop).not.toHaveBeenCalled();
  });

  it("takes a drag of several records only where all of them fit", async () => {
    const { ondrop } = renderTree();
    const transfer = dataTransfer();
    const records = [
      { id: "lamp", title: "Lamp", parentId: "study" },
      { id: "garage", title: "Garage", parentId: "home" },
    ];
    startRecordDrag({ dataTransfer: transfer } as DragEvent, records);
    await vi.waitFor(() =>
      expect(
        screen.getByText("Drop 2 records on a place or box."),
      ).toBeTruthy(),
    );
    // Inside one of them: refused for the lot.
    expect(
      await fireEvent.dragOver(rowOf("Blue box"), { dataTransfer: transfer }),
    ).toBe(true);
    expect(
      await fireEvent.dragOver(rowOf("Study"), { dataTransfer: transfer }),
    ).toBe(false);
    await fireEvent.drop(rowOf("Study"), { dataTransfer: transfer });
    expect(ondrop).toHaveBeenCalledWith(records, "study");
  });
});
