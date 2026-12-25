// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import DeleteAccount from "./DeleteAccount.svelte";

const { apiMock, refreshAuthMock, notifyMock, FakeApiError } = vi.hoisted(
  () => ({
    apiMock: vi.fn(),
    refreshAuthMock: vi.fn(),
    notifyMock: vi.fn(),
    FakeApiError: class ApiError extends Error {
      constructor(
        message: string,
        readonly status: number,
        readonly detail: unknown,
      ) {
        super(message);
      }
    },
  }),
);

vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: FakeApiError }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({ refreshAuth: refreshAuthMock }));

const PREVIEW = {
  owned_workspaces: [],
  workspaces: ["Home", "Studio"],
  app_passwords: 1,
  devices: 2,
};

beforeEach(() => {
  apiMock.mockReset();
  refreshAuthMock.mockReset();
  notifyMock.mockReset();
});

afterEach(() => cleanup());

async function open(): Promise<void> {
  render(DeleteAccount, { account: "ann@example.test" });
  await fireEvent.click(screen.getByRole("button", { name: "Delete account" }));
}

describe("deleting an account", () => {
  it("sends an owner to hand the workspace over first", async () => {
    apiMock.mockResolvedValue({
      ...PREVIEW,
      owned_workspaces: [{ id: "w1", name: "Home", administrators: 0 }],
    });
    await open();
    const note = await screen.findByRole("status");
    expect(note.textContent).toContain("You own Home");
    expect(note.textContent).toContain("has to be an administrator");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("deletes after the address, the password and a code", async () => {
    apiMock.mockImplementation(
      (_path: string, options?: { json: Record<string, unknown> }) => {
        if (!options) return Promise.resolve(PREVIEW);
        return options.json.code
          ? Promise.resolve(undefined)
          : Promise.reject(
              new FakeApiError("Code needed", 403, {
                detail: { code: "second_factor_code_required" },
              }),
            );
      },
    );
    await open();
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("2 devices and 1 app password");
    expect(dialog.textContent).toContain("Home and Studio");
    const confirm = screen.getByRole<HTMLButtonElement>("button", {
      name: "Delete my account",
    });
    expect(confirm.disabled).toBe(true);
    await fireEvent.input(screen.getByLabelText(/^Type ann@example.test/), {
      target: { value: "Ann@Example.test" },
    });
    await fireEvent.input(screen.getByLabelText("Your password"), {
      target: { value: "correct horse" },
    });
    expect(confirm.disabled).toBe(false);
    await fireEvent.click(confirm);
    await fireEvent.input(await screen.findByLabelText(/^Code from/), {
      target: { value: "123 456" },
    });
    expect(screen.queryByRole("alert")).toBeNull();
    await fireEvent.click(confirm);
    await waitFor(() => expect(refreshAuthMock).toHaveBeenCalled());
    expect(apiMock).toHaveBeenLastCalledWith("/auth/delete-account", {
      method: "POST",
      json: {
        current_password: "correct horse",
        code: "123 456",
        confirm_email: "ann@example.test",
      },
    });
  });

  it("stays open and says why when the password is wrong", async () => {
    apiMock.mockImplementation((_path: string, options?: object) =>
      options
        ? Promise.reject(
            new FakeApiError("The password is not correct.", 401, {
              detail: "The password is not correct.",
            }),
          )
        : Promise.resolve(PREVIEW),
    );
    await open();
    await fireEvent.input(await screen.findByLabelText(/^Type ann/), {
      target: { value: "ann@example.test" },
    });
    await fireEvent.input(screen.getByLabelText("Your password"), {
      target: { value: "wrong" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Delete my account" }),
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "password",
    );
    expect(refreshAuthMock).not.toHaveBeenCalled();
  });
});
