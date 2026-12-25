// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "$lib/api/client";
import { runCatalogueCommands } from "$lib/api/catalogueCommands";
import type {
  AttributeDefinition,
  CatalogueCommandReceipt,
  CatalogueCommandResult,
  Category,
} from "$lib/api/types";
import BulkEditDialog from "./BulkEditDialog.svelte";

vi.mock("$lib/api/catalogueCommands", () => ({
  runCatalogueCommands: vi.fn(),
}));
const run = vi.mocked(runCatalogueCommands);

type Command = { op: string; node: string; only_if_empty?: boolean };

const records = ["Lamp", "Drill", "Kettle"].map((title) => ({
  id: title.toLowerCase(),
  title,
  parentId: null,
  kindKey: "item",
  tags: title === "Lamp" ? ["bright"] : [],
  categories: title === "Drill" ? [{ id: "tools", path: "Tools" }] : [],
}));
const categories = [
  { id: "tools", full_path: ["Tools"] },
  { id: "books", full_path: ["Media", "Books"] },
] as Category[];
const colour = {
  id: "colour",
  key: "colour",
  revision: 1,
  display_name: "Colour",
  value_type: "text",
  value_schema: {},
  display_priority: 0,
  applicable_kind_keys: ["item"],
  retired_at: null,
} as unknown as AttributeDefinition;

function receipt(
  commands: readonly Command[],
  outcome: (command: Command) => Partial<CatalogueCommandResult>,
): CatalogueCommandReceipt {
  return {
    operation_id: "op",
    dry_run: false,
    applied: true,
    results: commands.map((command, index) => ({
      index,
      op: command.op,
      node_id: command.node,
      changed: true,
      summary: "",
      ...outcome(command),
    })),
    nodes: commands.map(({ node }) => ({
      id: node,
      version: 5,
      previous_version: 4,
    })),
  } as unknown as CatalogueCommandReceipt;
}

function answer(
  outcome: (command: Command) => Partial<CatalogueCommandResult>,
): void {
  run.mockImplementation(async (commands) =>
    receipt(commands as unknown as Command[], outcome),
  );
}

function open(overrides: Record<string, unknown> = {}) {
  const props = {
    records,
    categories,
    collections: [],
    definitions: [colour],
    onclose: vi.fn(),
    onapplied: vi.fn(),
    onstale: vi.fn(async () => {}),
    ...overrides,
  };
  const { rerender } = render(BulkEditDialog, props);
  return { ...props, rerender };
}

const select = (name: string, value: string) =>
  fireEvent.change(screen.getByRole("combobox", { name }), {
    target: { value },
  });
const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const effect = () => document.querySelector(".bulk-effect")!.textContent!;

beforeEach(() => {
  run.mockReset();
});
afterEach(() => cleanup());

describe("bulk edit dialog", () => {
  it("saves nothing before the preview is confirmed", async () => {
    answer(({ node }) => ({ changed: node !== "drill" }));
    const { onapplied } = open();
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Preview" })
        .disabled,
    ).toBe(true);
    await select("Category", "tools");
    await press("Preview");
    await screen.findByRole("button", { name: "Change 2 records" });
    expect(run.mock.calls.map(([, options]) => options?.dryRun)).toEqual([
      true,
    ]);
    expect(effect()).toContain("There is no Undo for this.");

    await press("Change 2 records");
    await waitFor(() => expect(onapplied).toHaveBeenCalled());
    expect(run.mock.calls[1]![0].map((c) => (c as Command).node)).toEqual([
      "lamp",
      "kettle",
    ]);
    expect(onapplied).toHaveBeenCalledWith({ changed: 2, undo: null });
  });

  it("forgets the preview when the change is edited", async () => {
    answer(() => ({}));
    open();
    await select("Category", "tools");
    await press("Preview");
    await screen.findByRole("button", { name: "Change 3 records" });
    await select("Category", "books");
    expect(screen.queryByRole("button", { name: /^Change / })).toBeNull();
    expect(screen.getByRole("button", { name: "Preview" })).toBeTruthy();
  });

  it("ignores the second click of a double-click on Preview", async () => {
    answer(() => ({}));
    open();
    await select("Category", "tools");
    await press("Preview");
    const confirm = await screen.findByRole("button", {
      name: "Change 3 records",
    });
    await fireEvent.click(confirm, { detail: 2 });
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("keeps confirmed values until asked to replace them, and names what is lost", async () => {
    answer((command) =>
      command.node !== "kettle"
        ? {}
        : command.only_if_empty
          ? { changed: false, kept_confirmed: true }
          : { replaced_confirmed: true },
    );
    open();
    await press("Property");
    await select("Property", "colour");
    await fireEvent.input(screen.getByRole("textbox", { name: "Colour" }), {
      target: { value: "red" },
    });
    await press("Preview");
    await screen.findByRole("button", { name: "Change 2 records" });
    expect(effect()).toContain("keeps another confirmed value");
    expect(effect()).toContain("“Kettle”");

    await fireEvent.click(
      screen.getByRole("checkbox", { name: "Replace confirmed values too" }),
    );
    await screen.findByRole("button", { name: "Change 3 records" });
    expect(effect()).toMatch(/1 of them\s+loses a confirmed value:\s+“Kettle”/);
    expect(run.mock.calls.every(([, options]) => options?.dryRun)).toBe(true);
  });

  it("offers only what the selected records have when taking away", async () => {
    open();
    await select("Change", "remove");
    const options = () =>
      [...document.querySelectorAll(".bulk-change .field:last-child option")]
        .map((option) => option.textContent)
        .slice(1);
    expect(options()).toEqual(["Tools (1)"]);
    await press("Tag");
    await select("Change", "remove");
    expect(options()).toEqual(["bright (1)"]);
  });

  it("checks again instead of saving when a record changed after the preview", async () => {
    const { onapplied } = open();
    answer(() => ({}));
    await select("Category", "tools");
    await press("Preview");
    await screen.findByRole("button", { name: "Change 3 records" });
    answer(({ node }) => ({ changed: node === "lamp" }));
    run.mockImplementationOnce(async () => {
      throw new ApiError(
        "Command 0 (add_category) failed: version conflict on x: expected 4, current 5",
        409,
        null,
      );
    });
    await press("Change 3 records");
    await screen.findByRole("button", { name: "Change 1 record" });
    expect(effect()).toContain("changed in the meantime");
    expect(onapplied).not.toHaveBeenCalled();
  });

  it("repeats an unanswered change under the same operation", async () => {
    answer(() => ({}));
    const { onapplied } = open();
    await select("Category", "tools");
    await press("Preview");
    await screen.findByRole("button", { name: "Change 3 records" });
    run.mockImplementationOnce(async () => {
      throw new Error("Pandary did not answer in time.");
    });
    await press("Change 3 records");
    expect((await screen.findByRole("alert")).textContent).toContain(
      "did not answer in time. The change may have been saved.",
    );
    await press("Change 3 records");
    await waitFor(() => expect(onapplied).toHaveBeenCalled());
    const [, first, second] = run.mock.calls.map(([, options]) => options);
    expect(first!.operationId).toBeTruthy();
    expect(second!.operationId).toBe(first!.operationId);
  });

  it("says on closing that an unanswered change may have been saved", async () => {
    answer(() => ({}));
    const { onclose } = open();
    await select("Category", "tools");
    await press("Preview");
    await screen.findByRole("button", { name: "Change 3 records" });
    run.mockImplementationOnce(async () => {
      throw new ApiError("Bad gateway", 502, null);
    });
    await press("Change 3 records");
    await screen.findByRole("alert");
    await press("Cancel");
    expect(onclose).toHaveBeenCalledWith(true);
  });

  it("asks to check the value again when the property was revised", async () => {
    const width = {
      ...colour,
      key: "width",
      display_name: "Width",
      value_type: "number",
    } as AttributeDefinition;
    let refresh = async () => {};
    const { rerender } = open({
      definitions: [width],
      onstale: () => refresh(),
    });
    refresh = () =>
      rerender({
        definitions: [
          {
            ...width,
            revision: 2,
            value_schema: { units: ["cm", "in"], default_unit: "cm" },
          },
        ],
      });
    await press("Property");
    await select("Property", "width");
    await fireEvent.input(screen.getByLabelText("Width"), {
      target: { value: "30" },
    });
    run.mockImplementationOnce(async () => {
      throw new ApiError(
        "Command 0 (set_property) failed: Property width revision 2 differs from the expected 1",
        409,
        null,
      );
    });
    await press("Preview");
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Check the value and its unit",
    );
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Preview" })).toHaveProperty(
        "disabled",
        false,
      ),
    );
    answer(() => ({}));
    await press("Preview");
    await screen.findByRole("button", { name: "Change 3 records" });
    expect(run.mock.lastCall![0][0]).toEqual(
      expect.objectContaining({
        value: 30,
        unit: "cm",
        expected_definition_revision: 2,
      }),
    );
  });

  it("lists every record that would change", async () => {
    answer(({ node }) => ({ changed: node !== "drill" }));
    open();
    await select("Category", "tools");
    await press("Preview");
    await screen.findByRole("button", { name: "Change 2 records" });
    expect(
      [...document.querySelectorAll(".bulk-names li")].map((item) =>
        item.textContent!.trim(),
      ),
    ).toEqual(["Lamp", "Kettle"]);
  });

  it("names the record that refuses the change", async () => {
    run.mockImplementation(async () => {
      throw new ApiError(
        "Command 1 (add_category) failed: The record is deleted",
        422,
        null,
      );
    });
    open();
    await select("Category", "tools");
    await press("Preview");
    expect((await screen.findByRole("alert")).textContent).toBe(
      "“Drill”: The record is deleted",
    );
    expect(screen.queryByRole("button", { name: /^Change / })).toBeNull();
  });
});
