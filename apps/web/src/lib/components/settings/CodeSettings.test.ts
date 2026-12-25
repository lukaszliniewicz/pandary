// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RecordCodeSettings } from "$lib/api/types";
import CodeSettings from "./CodeSettings.svelte";

const { apiMock, notifyMock, authStateMock, ApiErrorMock } = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly detail: unknown = null,
    ) {
      super(message);
    }
  }
  return {
    apiMock: vi.fn(),
    notifyMock: vi.fn(),
    authStateMock: {
      status: "authenticated",
      session: { role: "admin" as "owner" | "admin" | "member" },
    },
    ApiErrorMock,
  };
});

vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: ApiErrorMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({
  authState: {
    subscribe: (subscriber: (value: unknown) => void) => {
      subscriber(authStateMock);
      return () => undefined;
    },
  },
}));

const defaults: RecordCodeSettings = {
  default_style: "number",
  auto_assign_containers: true,
  version: 1,
};

beforeEach(() => {
  apiMock.mockReset();
  notifyMock.mockReset();
  authStateMock.session.role = "admin";
});
afterEach(() => cleanup());

function putCalls() {
  return apiMock.mock.calls.filter(
    ([path, request]) =>
      path === "/catalogue/code-settings" && request?.method === "PUT",
  );
}

describe("record code settings", () => {
  it("saves the style and automatic codes against the version it read", async () => {
    apiMock.mockImplementation(
      async (_path: string, request?: { method?: string; json?: unknown }) =>
        request?.method === "PUT"
          ? {
              default_style: "prefixed",
              auto_assign_containers: false,
              version: 2,
            }
          : defaults,
    );
    render(CodeSettings);
    const numbers = (await screen.findByLabelText(
      "Numbers: 1, 2, 3",
    )) as HTMLInputElement;
    expect(numbers.checked).toBe(true);
    const save = screen.getByRole("button", { name: "Save code settings" });
    expect(save).toHaveProperty("disabled", true);
    await fireEvent.click(
      screen.getByLabelText("Type and number: box_1, shelf_1, container_1"),
    );
    await fireEvent.click(
      screen.getByLabelText("Give new containers a code automatically"),
    );
    await fireEvent.click(save);
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Code settings saved.",
        "positive",
      ),
    );
    const [, request] = putCalls()[0]!;
    expect(request.json).toMatchObject({
      expected_version: 1,
      default_style: "prefixed",
      auto_assign_containers: false,
    });
    expect(request.json.operation_id).toMatch(/^[0-9a-f-]{36}$/);
    expect(save).toHaveProperty("disabled", true);
  });

  it("keeps the draft and loads the newer version after a conflict", async () => {
    let reads = 0;
    apiMock.mockImplementation(
      async (_path: string, request?: { method?: string }) => {
        if (request?.method === "PUT")
          throw new ApiErrorMock("Version conflict", 409);
        reads += 1;
        return reads === 1 ? defaults : { ...defaults, version: 3 };
      },
    );
    render(CodeSettings);
    await fireEvent.click(
      await screen.findByLabelText(
        "Type and number: box_1, shelf_1, container_1",
      ),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Save code settings" }),
    );
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        expect.stringContaining("changed elsewhere"),
        "warning",
      ),
    );
    expect(
      (
        screen.getByLabelText(
          "Type and number: box_1, shelf_1, container_1",
        ) as HTMLInputElement
      ).checked,
    ).toBe(true);
    await fireEvent.click(
      screen.getByRole("button", { name: "Save code settings" }),
    );
    await waitFor(() => expect(putCalls()).toHaveLength(2));
    expect(putCalls()[1]![1].json.expected_version).toBe(3);
  });

  it("shows members the settings read-only", async () => {
    authStateMock.session.role = "member";
    apiMock.mockResolvedValue(defaults);
    render(CodeSettings);
    const numbers = await screen.findByLabelText("Numbers: 1, 2, 3");
    expect(numbers).toHaveProperty("disabled", true);
    expect(
      screen.getByLabelText("Give new containers a code automatically"),
    ).toHaveProperty("disabled", true);
    expect(
      screen.getByRole("status").textContent?.replace(/\s+/g, " "),
    ).toContain("only workspace owners and admins can change them");
    expect(
      screen.queryByRole("button", { name: "Save code settings" }),
    ).toBeNull();
  });
});
