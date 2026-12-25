// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AttributeDefinition, Category } from "$lib/api/types";
import CategoryFieldSettings from "./CategoryFieldSettings.svelte";

const { apiMock, auth, changeRole, resetAuth } = vi.hoisted(() => {
  const listeners = new Set<(value: unknown) => void>();
  let role = "admin";
  const state = () => ({
    status: "authenticated",
    session: {
      account_id: "account",
      workspace_id: "workspace",
      session_id: "session",
      role,
    },
  });
  return {
    apiMock: vi.fn(),
    auth: {
      subscribe(listener: (value: unknown) => void) {
        listeners.add(listener);
        listener(state());
        return () => listeners.delete(listener);
      },
    },
    changeRole(value: string) {
      role = value;
      for (const listener of listeners) listener(state());
    },
    resetAuth() {
      listeners.clear();
      role = "admin";
    },
  };
});
vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class extends Error {
    status = 503;
  },
}));
vi.mock("$lib/stores/auth", () => ({ authState: auth }));

const category: Category = {
  id: "electronics",
  parent_id: null,
  stable_key: "electronics",
  display_name: "Electronics",
  full_path: ["Electronics"],
  revision: 4,
  sort_order: 0,
  archived_at: null,
  origin: "seed",
  governance_state: "governed",
};
const definitions: AttributeDefinition[] = [
  "Manufacturer",
  "Storage capacity",
].map((name, index) => ({
  id: `definition-${index}`,
  key: `field_${index}`,
  revision: 1,
  display_name: name,
  value_type: "text",
  value_schema: {},
  facetable: true,
  searchable: true,
  display_priority: 0,
  search_weight: 1,
  applicable_kind_keys: ["item"],
  is_system: true,
  retired_at: null,
  mutation_pin_supported: true,
}));
const fields = {
  category_id: category.id,
  category_revision: 4,
  properties: definitions.map((definition) => ({
    definition_id: definition.id,
    key: definition.key,
    display_name: definition.display_name,
    importance: 10,
    inherited: true,
    from_category_id: category.id,
  })),
};
type Write = {
  method: string;
  json: {
    operation_id: string;
    expected_revision: number;
    properties: unknown[];
  };
};

beforeEach(() => {
  resetAuth();
  apiMock.mockReset();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function installWrites(write: (options: Write) => Promise<unknown>): void {
  apiMock.mockImplementation(async (path: string, options?: Write) => {
    if (options) return write(options);
    if (path === "/metadata/attribute-definitions") return definitions;
    return fields;
  });
}

describe("category suggestion save ownership", () => {
  it("replays the identical ordered request after a lost response", async () => {
    const writes: Write["json"][] = [];
    installWrites(async ({ json }) => {
      writes.push(json);
      if (writes.length === 1) throw new Error("Connection lost");
      return { ...fields, category_revision: 5 };
    });
    const onchanged = vi.fn(),
      onclose = vi.fn();
    render(CategoryFieldSettings, { category, onchanged, onclose });
    await screen.findByText("Manufacturer", { selector: "strong" });
    await fireEvent.click(
      screen.getByRole("button", { name: "Move Storage capacity up" }),
    );
    await fireEvent.click(screen.getAllByRole("checkbox")[0]!);
    await fireEvent.click(
      screen.getByRole("button", { name: "Save suggestions" }),
    );
    await screen.findByRole("alert");
    expect(
      screen.getByRole("button", { name: "Move Manufacturer up" }),
    ).toHaveProperty("disabled", true);
    await fireEvent.click(screen.getByRole("button", { name: "Retry save" }));
    await waitFor(() => expect(onclose).toHaveBeenCalledOnce());
    expect(onchanged).toHaveBeenCalledOnce();
    expect(writes).toHaveLength(2);
    expect(writes[1]).toEqual(writes[0]);
    expect(writes[0]?.expected_revision).toBe(4);
    expect(writes[0]?.properties).toEqual([
      { definition_id: "definition-1", importance: 1000, inherited: false },
      { definition_id: "definition-0", importance: 999, inherited: true },
    ]);
  });

  it.each(["unmount", "role change"])(
    "ignores a save completion after %s",
    async (change) => {
      let complete!: (value: unknown) => void;
      installWrites(
        () =>
          new Promise((resolve) => {
            complete = resolve;
          }),
      );
      const onchanged = vi.fn(),
        onclose = vi.fn();
      const view = render(CategoryFieldSettings, {
        category,
        onchanged,
        onclose,
      });
      await screen.findByText("Manufacturer", { selector: "strong" });
      await fireEvent.click(
        screen.getByRole("button", { name: "Save suggestions" }),
      );
      await waitFor(() => expect(complete).toBeTypeOf("function"));
      if (change === "unmount") view.unmount();
      else changeRole("viewer");
      complete(fields);
      await Promise.resolve();
      await Promise.resolve();
      expect(onchanged).not.toHaveBeenCalled();
      expect(onclose).not.toHaveBeenCalled();
    },
  );
});
