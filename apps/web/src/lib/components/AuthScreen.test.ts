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
import AuthScreen from "./AuthScreen.svelte";

const { loginMock, answerMock, verificationMock, renderMock } = vi.hoisted(
  () => ({
    loginMock: vi.fn(),
    answerMock: vi.fn(),
    verificationMock: vi.fn(),
    renderMock: vi.fn(),
  }),
);

vi.mock("$lib/stores/auth", () => ({
  login: loginMock,
  answerSecondFactor: answerMock,
  bootstrap: vi.fn(),
  refreshAuth: vi.fn(),
}));
vi.mock("$lib/humanVerification", async (importOriginal) => ({
  ...(await importOriginal<typeof import("$lib/humanVerification")>()),
  signInVerification: verificationMock,
  loadTurnstile: () =>
    Promise.resolve({ render: renderMock, reset: vi.fn(), remove: vi.fn() }),
}));

const turnstile = {
  provider: "turnstile",
  required: false,
  turnstile_site_key: "1x00000000000000000000AA",
  turnstile_action: "sign-in",
};

interface RenderOptions {
  sitekey: string;
  action?: string;
  callback?: (token: string) => void;
}

// Each widget Cloudflare renders answers at once with its own token.
function answerEachRender(): void {
  renderMock.mockImplementation(
    (_element: HTMLElement, options: RenderOptions) => {
      const widget = renderMock.mock.calls.length;
      queueMicrotask(() => options.callback?.(`turnstile-token-${widget}`));
      return `widget-${widget}`;
    },
  );
}

function verificationRequired(): ApiError {
  return new ApiError("Confirm that you are a person.", 403, {
    detail: {
      code: "verification_required",
      message: "Confirm that you are a person to continue signing in.",
      provider: "turnstile",
    },
  });
}

async function fillAndSubmit(): Promise<void> {
  await fireEvent.input(screen.getByLabelText("Email"), {
    target: { value: "pat@example.test" },
  });
  await fireEvent.input(screen.getByLabelText("Password"), {
    target: { value: "correct horse" },
  });
  await fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("AuthScreen sign-in", () => {
  beforeEach(() => {
    verificationMock.mockResolvedValue(turnstile);
    answerEachRender();
    loginMock.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("shows no check until the server asks, then signs in once it is passed", async () => {
    loginMock
      .mockRejectedValueOnce(verificationRequired())
      .mockResolvedValueOnce({});
    render(AuthScreen, { mode: "login" });
    await waitFor(() => expect(verificationMock).toHaveBeenCalled());
    expect(screen.queryByRole("status")).toBeNull();
    expect(renderMock).not.toHaveBeenCalled();

    await fillAndSubmit();

    await waitFor(() => expect(loginMock).toHaveBeenCalledTimes(2));
    expect(loginMock.mock.calls[0]).toEqual([
      "pat@example.test",
      "correct horse",
      "",
      null,
    ]);
    expect(loginMock.mock.calls[1]).toEqual([
      "pat@example.test",
      "correct horse",
      "",
      "turnstile-token-1",
    ]);
    expect(renderMock.mock.calls[0]?.[1]).toMatchObject({
      sitekey: "1x00000000000000000000AA",
      action: "sign-in",
    });
  });

  it("starts with the check when this network already looks suspicious", async () => {
    verificationMock.mockResolvedValue({ ...turnstile, required: true });
    loginMock.mockRejectedValueOnce(
      new ApiError("Invalid credentials", 401, {
        detail: "Invalid credentials",
      }),
    );
    render(AuthScreen, { mode: "login" });
    await waitFor(() => expect(renderMock).toHaveBeenCalledTimes(1));

    await fillAndSubmit();

    await screen.findByText(
      "That email and password do not match an account here.",
    );
    expect(loginMock).toHaveBeenCalledWith(
      "pat@example.test",
      "correct horse",
      "",
      "turnstile-token-1",
    );
    // The spent token is replaced by a fresh widget for the next attempt.
    await waitFor(() => expect(renderMock).toHaveBeenCalledTimes(2));
  });

  it("says when a blocked network may try again", async () => {
    loginMock.mockRejectedValueOnce(
      new ApiError(
        "Too many failed attempts from this network. Try again later.",
        429,
        {
          detail:
            "Too many failed attempts from this network. Try again later.",
        },
        840,
      ),
    );
    render(AuthScreen, { mode: "login" });
    await fillAndSubmit();
    await screen.findByText(
      "Too many failed attempts from this network. Try again in about 14 minutes.",
    );
  });

  describe("with a second factor", () => {
    const refusal = (status: number, code: string, extra = {}) =>
      new ApiError("Refused.", status, {
        detail: { code, message: "Refused.", ...extra },
      });

    beforeEach(() => {
      verificationMock.mockResolvedValue({ ...turnstile, provider: null });
      answerMock.mockReset();
      loginMock.mockRejectedValue(
        refusal(403, "second_factor_required", { challenge: "signed" }),
      );
    });

    it("asks for the code after the password and signs in with it", async () => {
      answerMock.mockResolvedValue({});
      render(AuthScreen, { mode: "login" });
      await fillAndSubmit();

      const code = await screen.findByLabelText("Code from the app");
      expect(screen.queryByLabelText("Password")).toBeNull();
      expect(screen.getByText(/pat@example.test/)).toBeTruthy();
      await fireEvent.input(code, { target: { value: " 123 456 " } });
      await fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

      await waitFor(() =>
        expect(answerMock).toHaveBeenCalledWith("signed", "123 456", ""),
      );
    });

    it("keeps the step open after a wrong code and takes a recovery code", async () => {
      answerMock.mockRejectedValueOnce(refusal(401, "second_factor_wrong"));
      answerMock.mockResolvedValueOnce({});
      render(AuthScreen, { mode: "login" });
      await fillAndSubmit();
      await fireEvent.input(await screen.findByLabelText("Code from the app"), {
        target: { value: "000000" },
      });
      await fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
      expect((await screen.findByRole("alert")).textContent).toContain(
        "That code does not work",
      );

      await fireEvent.click(
        screen.getByRole("button", { name: "Use a recovery code" }),
      );
      expect(screen.queryByRole("alert")).toBeNull();
      await fireEvent.input(screen.getByLabelText("Recovery code"), {
        target: { value: "ABCDE-FGHJK-MNPQR-STVWX" },
      });
      await fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
      await waitFor(() =>
        expect(answerMock).toHaveBeenLastCalledWith(
          "signed",
          "ABCDE-FGHJK-MNPQR-STVWX",
          "",
        ),
      );
    });

    it("goes back to the password when the step expired", async () => {
      answerMock.mockRejectedValue(refusal(401, "second_factor_expired"));
      render(AuthScreen, { mode: "login" });
      await fillAndSubmit();
      await fireEvent.input(await screen.findByLabelText("Code from the app"), {
        target: { value: "123456" },
      });
      await fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

      const password =
        await screen.findByLabelText<HTMLInputElement>("Password");
      expect(password.value).toBe("");
      expect(screen.getByLabelText<HTMLInputElement>("Email").value).toBe(
        "pat@example.test",
      );
      expect(screen.getByRole("alert").textContent).toContain("took too long");
    });
  });
});
