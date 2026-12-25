// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  CustomPrinterMedia,
  LabelTemplateRevision,
  PrinterProfile,
  PrintingPolicy,
} from "$lib/api/types";
import { confirmation } from "$lib/confirm.svelte";
import StockAndTemplates from "./StockAndTemplates.svelte";

const { apiMock, notifyMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  notifyMock: vi.fn(),
}));
vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

const stock = (id: string, archived = false) =>
  ({
    id,
    display_name: `Roll ${id}`,
    width_mm: 40,
    height_mm: null,
    archived_at: archived ? "2026-12-01T00:00:00Z" : null,
  }) as unknown as CustomPrinterMedia;
const template = (key: string, revision: number, state = "active") =>
  ({
    id: `${key}-${revision}`,
    stable_key: key,
    revision,
    display_name: `Template ${key}`,
    lifecycle_state: state,
  }) as unknown as LabelTemplateRevision;
const printer = {
  id: "printer",
  display_name: "Desk printer",
  lifecycle_state: "active",
  media_profile_id: "a",
  default_template_key: "small",
} as unknown as PrinterProfile;

function show(printers: PrinterProfile[] = [printer]) {
  const props = {
    stock: [stock("a"), stock("b"), stock("c", true)],
    templates: [
      template("standard", 1, "retired"),
      template("standard", 2),
      template("small", 1),
      template("wide", 1),
      template("old", 1, "retired"),
      template("old", 2, "retired"),
    ],
    printers,
    policy: { default_template_key: "standard" } as PrintingPolicy,
    onaddstock: vi.fn(),
    oneditstock: vi.fn(),
    onedittemplate: vi.fn(),
    onchanged: vi.fn(async () => undefined),
  };
  render(StockAndTemplates, props);
  return props;
}

beforeEach(() => {
  apiMock.mockReset().mockResolvedValue({});
  notifyMock.mockReset();
});
afterEach(cleanup);

describe("label stock and templates", () => {
  it("offers retiring only for what nothing uses, and says who uses the rest", () => {
    show();
    const disabled = (name: string) =>
      (screen.getByRole("button", { name }) as HTMLButtonElement).disabled;
    expect(disabled("Retire Roll a")).toBe(true);
    expect(disabled("Retire Roll b")).toBe(false);
    expect(disabled("Retire Template standard")).toBe(true);
    expect(disabled("Retire Template small")).toBe(true);
    expect(disabled("Retire Template wide")).toBe(false);
    expect(screen.getAllByText("Used by Desk printer")).toHaveLength(2);
    expect(screen.getByText("Used by new labels")).toBeTruthy();
    expect(screen.getByText("standard, revision 2")).toBeTruthy();
  });

  it("does not count a retired printer as a user", () => {
    show([{ ...printer, lifecycle_state: "retired" }]);
    expect(screen.queryByText("Used by Desk printer")).toBeNull();
  });

  it("asks before retiring, and restores with one press", async () => {
    const props = show();
    await fireEvent.click(
      screen.getByRole("button", { name: "Retire Template wide" }),
    );
    await waitFor(() => expect(confirmation.current).not.toBeNull());
    expect(apiMock).not.toHaveBeenCalled();
    confirmation.current?.resolve(true);
    confirmation.current = null;
    await waitFor(() => expect(props.onchanged).toHaveBeenCalledTimes(1));
    await fireEvent.click(
      screen.getByRole("button", { name: "Restore Roll c" }),
    );
    await waitFor(() => expect(props.onchanged).toHaveBeenCalledTimes(2));
    await fireEvent.click(
      screen.getByRole("button", { name: "Restore Template old" }),
    );
    await waitFor(() => expect(props.onchanged).toHaveBeenCalledTimes(3));
    expect(apiMock.mock.calls.map(([path]) => path)).toEqual([
      "/label-templates/wide/retire",
      "/printer-media/c/restore",
      "/label-templates/old/restore",
    ]);
  });

  it("shows the server's reason when it refuses", async () => {
    apiMock.mockRejectedValue(new Error("Restore the label stock first."));
    const props = show();
    await fireEvent.click(
      screen.getByRole("button", { name: "Restore Roll c" }),
    );
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Restore the label stock first.",
        "danger",
      ),
    );
    // The list may be what is out of date.
    await waitFor(() => expect(props.onchanged).toHaveBeenCalledOnce());
  });
});
