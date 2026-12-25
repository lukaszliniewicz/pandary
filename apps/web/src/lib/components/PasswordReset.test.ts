// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import PasswordReset from "./PasswordReset.svelte";

const { apiMock, gotoMock, refreshAuthMock, FakeApiError } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  gotoMock: vi.fn(),
  refreshAuthMock: vi.fn(),
  FakeApiError: class ApiError extends Error {
    retryAfter = null;
    constructor(
      message: string,
      readonly status: number,
      readonly detail: unknown,
    ) {
      super(message);
    }
  },
}));

vi.mock("$lib/api/client", () => ({ api: apiMock, ApiError: FakeApiError }));
vi.mock("$app/navigation", () => ({ goto: gotoMock }));
vi.mock("$lib/stores/auth", () => ({ refreshAuth: refreshAuthMock }));

let available = true;
let answer: () => Promise<unknown>;

function sent(path: string): unknown[] {
  return apiMock.mock.calls
    .filter(([called]) => called === path)
    .map(([, options]) => (options as { json: unknown }).json);
}

beforeEach(() => {
  available = true;
  answer = () => Promise.resolve(undefined);
  apiMock.mockReset();
  apiMock.mockImplementation((path: string) => {
    if (path === "/auth/status")
      return Promise.resolve({ password_reset_available: available });
    if (path === "/auth/verification")
      return Promise.resolve({ provider: null, required: false });
    return answer();
  });
  window.history.replaceState({}, "", "/reset-password");
});

afterEach(() => cleanup());

describe("resetting a forgotten password", () => {
  it("answers the same whether or not the address has an account", async () => {
    render(PasswordReset);
    await fireEvent.input(await screen.findByLabelText("Email"), {
      target: { value: "ann@example.test" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Send the link" }),
    );
    expect((await screen.findByRole("status")).textContent).toContain(
      "If ann@example.test has an account here",
    );
    expect(sent("/auth/password-reset")).toEqual([
      { email: "ann@example.test" },
    ]);
  });

  it("points to an administrator when the server cannot send email", async () => {
    available = false;
    render(PasswordReset);
    expect(await screen.findByText(/cannot send email/)).toBeTruthy();
    expect(screen.queryByLabelText("Email")).toBeNull();
  });

  it("takes the token out of the address and sets the password", async () => {
    window.history.replaceState({}, "", "/reset-password#token=one-time");
    render(PasswordReset);
    const field = await screen.findByLabelText("New password");
    expect(window.location.href).not.toContain("one-time");
    await fireEvent.input(field, { target: { value: "a much better one" } });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save the new password" }),
    );
    await screen.findByText("Your password is changed");
    expect(sent("/auth/password-reset/confirm")).toEqual([
      { token: "one-time", new_password: "a much better one" },
    ]);
    await fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(gotoMock).toHaveBeenCalledWith("/login"));
    expect(refreshAuthMock).toHaveBeenCalled();
  });

  it("takes a link that is opened in the tab that asked for it", async () => {
    render(PasswordReset);
    await fireEvent.input(await screen.findByLabelText("Email"), {
      target: { value: "ann@example.test" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Send the link" }),
    );
    await screen.findByText("Look in your mail");
    window.history.replaceState({}, "", "/reset-password#token=same-tab");
    await fireEvent(window, new HashChangeEvent("hashchange"));
    expect(await screen.findByLabelText("New password")).toBeTruthy();
    expect(window.location.href).not.toContain("same-tab");
  });

  it("offers a new link when the old one was used", async () => {
    window.history.replaceState({}, "", "/reset-password#token=used");
    answer = () =>
      Promise.reject(
        new FakeApiError("The link is not valid.", 400, {
          detail: { code: "reset_token_invalid" },
        }),
      );
    render(PasswordReset);
    await fireEvent.input(await screen.findByLabelText("New password"), {
      target: { value: "a much better one" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save the new password" }),
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Ask for a new one",
    );
    expect(screen.getByLabelText("Email")).toBeTruthy();
  });
});
