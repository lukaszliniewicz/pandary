// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LocationNode } from "$lib/api/types";

const { apiMock, decodeMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  decodeMock: vi.fn(),
}));
vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: class {} }));
vi.mock("$lib/scan", async (original) => ({
  ...(await original<typeof import("$lib/scan")>()),
  loadDecoder: async () => decodeMock,
  imageDataOf: () => ({}) as ImageData,
}));

import RecordMoveDialog from "./RecordMoveDialog.svelte";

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

function place(
  id: string,
  name: string,
  parent: string | null,
  code: string | null = null,
): LocationNode {
  return {
    id,
    parent_id: parent,
    name,
    kind,
    record_state: "ready",
    version: 1,
    direct_child_count: 0,
    is_container: true,
    code,
  };
}

const nodes = [
  place("home", "Home", null),
  place("study", "Study", "home"),
  place("garage", "Garage", "home"),
  place("box", "Blue box", "garage", "box_3"),
];

// jsdom does not lay anything out, so it has no scrollIntoView.
Element.prototype.scrollIntoView = vi.fn();

afterEach(() => cleanup());

describe("record move dialog", () => {
  it("finds a destination by name or code and moves on Enter", async () => {
    const onmove = vi.fn().mockResolvedValue(true);
    const onclose = vi.fn();
    render(RecordMoveDialog, {
      records: [{ id: "lamp", title: "Desk lamp", parentId: "study" }],
      nodes,
      onmove,
      onclose,
    });

    expect(screen.getByText("Now in Home › Study")).toBeTruthy();
    const search = screen.getByRole("combobox", { name: "Find a destination" });
    await fireEvent.input(search, { target: { value: "box_3" } });
    const options = screen.getAllByRole("option");
    expect(options).toHaveLength(1);
    expect(options[0]!.textContent).toContain("Blue box");
    expect(options[0]!.textContent).toContain("Home › Garage");
    await fireEvent.keyDown(search, { key: "Enter" });

    expect(onmove).toHaveBeenCalledWith("box");
    await vi.waitFor(() => expect(onclose).toHaveBeenCalled());
  });

  it("lists places in tree order and never moves into the current place", async () => {
    const onmove = vi.fn().mockResolvedValue(true);
    render(RecordMoveDialog, {
      records: [{ id: "lamp", title: "Desk lamp", parentId: "study" }],
      nodes,
      onmove,
      onclose: vi.fn(),
    });

    const names = screen
      .getAllByRole("option")
      .map((option) => option.querySelector("strong")?.textContent);
    expect(names).toEqual([
      "Loose / unassigned",
      "Home",
      "Garage",
      "Blue box",
      "Study",
    ]);
    const current = screen.getAllByRole("option").at(-1)!;
    expect(current.getAttribute("aria-disabled")).toBe("true");
    await fireEvent.click(current);
    expect(onmove).not.toHaveBeenCalled();
  });

  it("offers nothing inside the record being moved", () => {
    render(RecordMoveDialog, {
      records: [{ id: "garage", title: "Garage", parentId: "home" }],
      nodes,
      onmove: vi.fn(),
      onclose: vi.fn(),
    });
    const text = screen.getByRole("listbox").textContent ?? "";
    expect(text).not.toContain("Blue box");
    expect(text).toContain("Study");
  });

  it("highlights nothing until asked, so Enter alone moves nothing", async () => {
    const onmove = vi.fn().mockResolvedValue(true);
    render(RecordMoveDialog, {
      records: [{ id: "lamp", title: "Desk lamp", parentId: "study" }],
      nodes,
      onmove,
      onclose: vi.fn(),
    });
    const search = screen.getByRole("combobox", { name: "Find a destination" });
    expect(search.getAttribute("aria-activedescendant")).toBeNull();
    expect(
      (screen.getByRole("button", { name: /Move here/ }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    await fireEvent.keyDown(search, { key: "Enter" });
    expect(onmove).not.toHaveBeenCalled();

    // From no highlight, Up starts at the bottom and Down at the top.
    await fireEvent.keyDown(search, { key: "ArrowUp" });
    expect(search.getAttribute("aria-activedescendant")).toBe(
      `move-option-${screen.getAllByRole("option").length - 1}`,
    );
    await fireEvent.keyDown(search, { key: "ArrowDown" });
    expect(search.getAttribute("aria-activedescendant")).toBe("move-option-0");
  });

  it("moves several records together, away from all of their insides", () => {
    render(RecordMoveDialog, {
      records: [
        { id: "lamp", title: "Desk lamp", parentId: "study" },
        { id: "garage", title: "Garage", parentId: "home" },
      ],
      nodes,
      onmove: vi.fn(),
      onclose: vi.fn(),
    });
    expect(
      screen.getByRole("heading", { name: "Move 2 records" }),
    ).toBeTruthy();
    expect(screen.getByText("Now in 2 different places")).toBeTruthy();
    const names = screen
      .getAllByRole("option")
      .map((option) => option.querySelector("strong")?.textContent);
    // Nothing inside the garage, and no place where every record already is.
    expect(names).not.toContain("Blue box");
    expect(names).not.toContain("Garage");
    expect(
      screen
        .getAllByRole("option")
        .filter((option) => option.getAttribute("aria-disabled") === "true"),
    ).toHaveLength(0);
  });

  it("chooses the scanned box, and moves only after a press", async () => {
    vi.stubGlobal(
      "createImageBitmap",
      vi.fn().mockResolvedValue({ width: 9, height: 9, close: vi.fn() }),
    );
    const onmove = vi.fn().mockResolvedValue(true);
    render(RecordMoveDialog, {
      records: [{ id: "garage", title: "Garage", parentId: "home" }],
      nodes: [...nodes, place("shed", "Shed", null)],
      onmove,
      onclose: vi.fn(),
    });
    await fireEvent.click(screen.getByRole("button", { name: "Scan a label" }));
    const scan = async (code: string, nodeId: string | null) => {
      decodeMock.mockResolvedValue(code);
      apiMock.mockResolvedValue({ node_id: nodeId });
      await fireEvent.change(
        screen.getByLabelText("Photo of a label or barcode"),
        { target: { files: [new File(["x"], "label.jpg")] } },
      );
    };
    await scan("9780141036144", null);
    await screen.findByText(/That is not a Pandary label/);
    const code = (digit: string) => `P1:${digit.repeat(26)}`;
    await scan(code("1"), "garage");
    await screen.findByText("That label is on what you are moving.");
    await scan(code("2"), "box");
    await screen.findByText("That place is inside what you are moving.");
    await scan(code("3"), "wrench");
    await screen.findByText(/cannot hold other things/);
    await scan(code("4"), "home");
    await screen.findByText("Already in Home.");

    await scan(code("5"), "shed");
    await screen.findByRole("option", { name: /Shed/, selected: true });
    expect(screen.queryByText("Scan where it goes")).toBeNull();
    expect(onmove).not.toHaveBeenCalled();
    await fireEvent.click(screen.getByRole("button", { name: "Move here" }));
    expect(onmove).toHaveBeenCalledWith("shed");
    vi.unstubAllGlobals();
  });
});
