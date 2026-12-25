// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { CategoryPack, CategoryPackChangeEntry } from "$lib/api/types";
import { ApiError } from "$lib/api/client";
import CategoryPackChange from "./CategoryPackChange.svelte";

const { apiMock, notifyMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  notifyMock: vi.fn(),
}));
vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class extends Error {
    constructor(
      message: string,
      readonly status: number,
    ) {
      super(message);
    }
  },
}));
vi.mock("$lib/browserCrypto", () => ({ newUuid: () => "operation-1" }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

const pack = { key: "tools", display_name: "Tools" } as CategoryPack;
const entry = (
  name: string,
  reason: string | null = null,
  count: number | null = null,
): CategoryPackChangeEntry => ({
  stable_key: `pack-tools-${name}`,
  display_name: name,
  category_id: name,
  parent_stable_key: null,
  parent_id: null,
  path: ["Tools", name],
  reason,
  count,
});

function show(change: "update" | "remove") {
  const props = { pack, change, onclose: vi.fn(), onchanged: vi.fn() };
  render(CategoryPackChange, props);
  return props;
}

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
});
afterEach(cleanup);

describe("changing an installed category pack", () => {
  it("shows what a removal keeps and why before it runs", async () => {
    apiMock.mockResolvedValue({
      plan_digest: "shown",
      archived: [entry("Saws", "unused", 0)],
      kept: [
        entry("Drills", "in_use", 3),
        entry("Hand tools", "active_subcategory", 1),
      ],
    });
    const props = show("remove");
    await screen.findByText("Tools / Saws");
    expect(screen.getByText("3 records use it")).toBeTruthy();
    expect(screen.getByText("It has a subcategory that stays")).toBeTruthy();
    expect(props.onchanged).not.toHaveBeenCalled();

    await fireEvent.click(screen.getByRole("button", { name: "Remove pack" }));
    await waitFor(() => expect(props.onchanged).toHaveBeenCalledOnce());
    expect(
      apiMock.mock.calls.map(([path, request]) => [path, request.json]),
    ).toEqual([
      [
        "/metadata/category-packs/tools/remove",
        { operation_id: "operation-1", dry_run: true },
      ],
      [
        "/metadata/category-packs/tools/remove",
        {
          operation_id: "operation-1",
          dry_run: false,
          plan_digest: "shown",
        },
      ],
    ]);
  });

  it("lists only what an update adds or cannot add", async () => {
    apiMock.mockResolvedValue({
      added: [entry("Routers")],
      left_alone: [
        entry("Saws", "already_present"),
        entry("Drills", "archived_stable_key"),
      ],
    });
    show("update");
    await screen.findByText("Tools / Routers");
    expect(screen.queryByText("Tools / Saws")).toBeNull();
    expect(screen.getByText("Archived already")).toBeTruthy();
  });

  it("shows the new list when something changed after the preview", async () => {
    apiMock
      .mockResolvedValueOnce({ archived: [entry("Saws")], kept: [] })
      .mockRejectedValueOnce(
        new ApiError("The Categories changed.", 409, undefined),
      )
      .mockResolvedValueOnce({
        archived: [],
        kept: [entry("Saws", "in_saved_view", 1)],
      });
    const props = show("remove");
    await fireEvent.click(
      await screen.findByRole("button", { name: "Remove pack" }),
    );
    await screen.findByText("A saved view uses it");
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The Categories changed.",
    );
    expect(props.onchanged).not.toHaveBeenCalled();
  });

  it("can be tried again when the answer is lost", async () => {
    apiMock
      .mockResolvedValueOnce({ added: [entry("Routers")], left_alone: [] })
      .mockRejectedValueOnce(new Error("Network down"))
      .mockResolvedValueOnce({ added: [entry("Routers")], left_alone: [] });
    const props = show("update");
    const button = await screen.findByRole("button", { name: "Update pack" });
    await fireEvent.click(button);
    await screen.findByText(
      "Could not confirm the change. Trying again is safe.",
    );
    await fireEvent.click(button);
    await waitFor(() => expect(props.onchanged).toHaveBeenCalledOnce());
  });
});
