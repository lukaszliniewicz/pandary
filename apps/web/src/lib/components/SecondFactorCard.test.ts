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
import SecondFactorCard from "./SecondFactorCard.svelte";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));

vi.mock("$lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("$lib/api/client")>()),
  api: apiMock,
}));
vi.mock("$lib/stores/toasts", () => ({ notify: vi.fn() }));

const off = { enabled: false, confirmed_at: null, recovery_codes_left: 0 };
const on = {
  enabled: true,
  confirmed_at: "2026-12-23T10:00:00Z",
  recovery_codes_left: 2,
};
const codes = ["AAAAA-BBBBB-CCCCC-DDDDD", "EEEEE-FFFFF-GGGGG-HHHHH"];

function refuse(status: number, code: string): ApiError {
  return new ApiError("Refused.", status, {
    detail: { code, message: "Refused." },
  });
}

async function type(label: string, value: string): Promise<void> {
  await fireEvent.input(await screen.findByLabelText(label), {
    target: { value },
  });
}

async function press(name: string): Promise<void> {
  await fireEvent.click(await screen.findByRole("button", { name }));
}

function requests(path: string): unknown[] {
  return apiMock.mock.calls
    .filter(([called]) => called === `/auth/second-factor${path}`)
    .map(([, options]) => (options as { json?: unknown } | undefined)?.json);
}

describe("SecondFactorCard", () => {
  beforeEach(() => {
    apiMock.mockReset();
  });
  afterEach(cleanup);

  it("turns codes on and keeps the recovery codes until they are saved", async () => {
    let status: object = off;
    apiMock.mockImplementation((path: string) => {
      if (path.endsWith("/setup"))
        return Promise.resolve({
          secret: "ABCDEFGHIJKL",
          otpauth_uri: "otpauth://totp/Pandary:pat?secret=ABCDEFGHIJKL",
        });
      if (path.endsWith("/confirm")) {
        status = on;
        return Promise.resolve({ recovery_codes: codes });
      }
      return Promise.resolve(status);
    });
    render(SecondFactorCard, { account: "pat@example.test" });

    await waitFor(() =>
      expect(
        screen.getByRole<HTMLButtonElement>("button", { name: "Turn on" })
          .disabled,
      ).toBe(false),
    );
    await press("Turn on");
    await type("Current password", "correct horse");
    await press("Continue");

    expect(await screen.findByRole("img", { name: /QR code/ })).toBeTruthy();
    expect(screen.getByText("ABCD EFGH IJKL")).toBeTruthy();
    await type("Code that the app shows now", "123456");
    await fireEvent.submit(
      screen.getByLabelText("Code that the app shows now").closest("form")!,
    );

    expect(await screen.findByText(codes[1]!)).toBeTruthy();
    expect(requests("/setup")).toEqual([{ current_password: "correct horse" }]);
    expect(requests("/confirm")).toEqual([{ code: "123456" }]);

    await waitFor(() =>
      expect(document.activeElement?.textContent).toContain("Download"),
    );
    await fireEvent.keyDown(document.activeElement ?? document.body, {
      key: "Escape",
    });
    expect((await screen.findByRole("alert")).textContent).toContain(
      "not shown again",
    );
    await press("Done");
    expect(await screen.findByText("2 recovery codes are left.")).toBeTruthy();
    expect(screen.queryByText(codes[1]!)).toBeNull();
  });

  it("asks for the password and a code to turn it off", async () => {
    let refused = false;
    apiMock.mockImplementation((path: string) => {
      if (!path.endsWith("/disable")) return Promise.resolve(on);
      if (refused) return Promise.resolve(undefined);
      refused = true;
      return Promise.reject(refuse(401, "invalid_password"));
    });
    render(SecondFactorCard, { account: "pat@example.test" });

    await press("Turn off");
    await type("Current password", "wrong");
    await type("Code from the app, or a recovery code", "123456");
    await fireEvent.submit(
      screen.getByLabelText("Current password").closest("form")!,
    );
    expect((await screen.findByRole("alert")).textContent).toContain(
      "not your current password",
    );

    await type("Current password", "correct horse");
    await type("Code from the app, or a recovery code", "654321");
    await fireEvent.submit(
      screen.getByLabelText("Current password").closest("form")!,
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(requests("/disable")[1]).toEqual({
      current_password: "correct horse",
      code: "654321",
    });
  });

  it("offers another try when the state could not be read", async () => {
    apiMock.mockRejectedValueOnce(new Error("offline"));
    apiMock.mockResolvedValue(off);
    render(SecondFactorCard, { account: "pat@example.test" });

    await press("Try again");
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Try again" })).toBeNull(),
    );
    expect(screen.getByRole("button", { name: "Turn on" })).toBeTruthy();
  });
});
