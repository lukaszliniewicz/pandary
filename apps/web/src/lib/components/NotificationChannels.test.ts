// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { NotificationChannel } from "$lib/notificationChannels";
import NotificationChannels from "./NotificationChannels.svelte";

const { apiMock, confirmMock, notifyMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  confirmMock: vi.fn(),
  notifyMock: vi.fn(),
}));

vi.mock("$lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("$lib/api/client")>()),
  api: apiMock,
}));
vi.mock("$lib/confirm.svelte", () => ({ confirmAction: confirmMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

const kitchen: NotificationChannel = {
  id: "channel-1",
  kind: "webhook",
  format: "gotify",
  display_name: "Kitchen tablet",
  endpoint: "https://gotify.example.test",
  credential_present: true,
  events: ["print_failed", "due"],
  enabled: true,
  send_hour: 7,
  time_zone: "Europe/Warsaw",
  version: 3,
  last_success_at: null,
  last_error: null,
  last_error_at: null,
};

let stored: NotificationChannel[] = [];
let emailAvailable = false;

function sent(method: string): { path: string; json: unknown }[] {
  return apiMock.mock.calls
    .filter(([, options]) => options?.method === method)
    .map(([path, options]) => ({ path, json: options.json }));
}

describe("NotificationChannels", () => {
  beforeEach(() => {
    stored = [];
    emailAvailable = false;
    apiMock.mockReset();
    notifyMock.mockReset();
    apiMock.mockImplementation((path: string, options?: { json?: object }) => {
      if (path.endsWith("/options"))
        return Promise.resolve({
          email_available: emailAvailable,
          email_address: "ann@example.test",
        });
      if (path.endsWith("/test"))
        return Promise.resolve({
          success: false,
          detail: "The service answered with 401.",
          status_code: 401,
        });
      return Promise.resolve(
        options?.json ? { ...kitchen, ...options.json } : stored,
      );
    });
  });
  afterEach(cleanup);

  it("adds an ntfy topic with everything chosen", async () => {
    render(NotificationChannels);
    await screen.findByText(/Nothing is set up/);
    await fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await fireEvent.input(screen.getByLabelText(/Address of the topic/), {
      target: { value: " https://ntfy.example.test/things " },
    });
    await fireEvent.click(screen.getByLabelText(/Suggestions wait/));
    await fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sent("POST")).toEqual([
      {
        path: "/notification-channels",
        json: {
          format: "ntfy",
          display_name: "ntfy",
          endpoint: "https://ntfy.example.test/things",
          events: ["due", "low_stock", "processing_failed", "print_failed"],
          enabled: true,
          send_hour: 8,
          time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        },
      },
    ]);
  });

  it("offers email first, to the account's own address, and only once", async () => {
    emailAvailable = true;
    render(NotificationChannels);
    await screen.findByText(/Nothing is set up/);
    await fireEvent.click(screen.getByRole("button", { name: "Add" }));
    let dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByText(/ann@example.test/)).toBeTruthy();
    expect(dialog.queryByLabelText(/Address of/)).toBeNull();
    stored = [{ ...kitchen, kind: "email", format: null, endpoint: null }];
    await fireEvent.click(dialog.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Email to ann@example.test")).toBeTruthy();
    expect(sent("POST")).toEqual([
      {
        path: "/notification-channels",
        json: {
          kind: "email",
          display_name: "Email",
          events: [
            "due",
            "low_stock",
            "review",
            "processing_failed",
            "print_failed",
          ],
          enabled: true,
          send_hour: 8,
          time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        },
      },
    ]);

    await fireEvent.click(screen.getByRole("button", { name: "Add" }));
    dialog = within(screen.getByRole("dialog"));
    expect(dialog.queryByRole("option", { name: "Email" })).toBeNull();
    await fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));

    await fireEvent.click(
      screen.getByRole("button", { name: "Change Kitchen tablet" }),
    );
    dialog = within(screen.getByRole("dialog"));
    expect(dialog.queryByLabelText("Send with")).toBeNull();
    await fireEvent.click(dialog.getByLabelText(/Send notifications/));
    await fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent("PATCH")).toHaveLength(1));
    expect(sent("PATCH")[0]?.json).toEqual({
      expected_version: 3,
      display_name: "Kitchen tablet",
      events: ["print_failed", "due"],
      enabled: false,
      send_hour: 7,
      time_zone: "Europe/Warsaw",
    });
  });

  it("keeps the saved token unless the address changes", async () => {
    stored = [kitchen];
    render(NotificationChannels);
    expect(
      await screen.findByText("Due dates at 07:00 and failed labels"),
    ).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Change Kitchen tablet" }),
    );
    const dialog = within(screen.getByRole("dialog"));
    const token = dialog.getByLabelText<HTMLInputElement>("Application token");
    expect(token.required).toBe(false);
    expect(dialog.getByText(/Leave this empty to keep it/)).toBeTruthy();

    await fireEvent.input(dialog.getByLabelText(/Address of the server/), {
      target: { value: "https://gotify.example.test/" },
    });
    expect(token.required).toBe(false);
    await fireEvent.input(dialog.getByLabelText(/Address of the server/), {
      target: { value: "https://other.example.test" },
    });
    expect(token.required).toBe(true);
    await fireEvent.input(token, { target: { value: "new-token" } });
    await fireEvent.click(dialog.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(sent("PATCH")).toHaveLength(1));
    expect(sent("PATCH")[0]).toMatchObject({
      path: "/notification-channels/channel-1",
      json: {
        expected_version: 3,
        endpoint: "https://other.example.test",
        token: "new-token",
        time_zone: "Europe/Warsaw",
      },
    });
  });

  it("removes the saved token with the service it was for", async () => {
    stored = [kitchen];
    render(NotificationChannels);
    await fireEvent.click(
      await screen.findByRole("button", { name: "Change Kitchen tablet" }),
    );
    const dialog = within(screen.getByRole("dialog"));
    await fireEvent.change(dialog.getByLabelText("Send with"), {
      target: { value: "json" },
    });
    expect(dialog.getByText(/the saved one is removed/)).toBeTruthy();
    await fireEvent.click(dialog.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(sent("PATCH")).toHaveLength(1));
    expect(sent("PATCH")[0]).toMatchObject({
      json: { format: "json", token: null },
    });
  });

  it("says why a test was not delivered", async () => {
    stored = [
      {
        ...kitchen,
        last_error: "The service answered with 401.",
        last_error_at: "2026-12-23T08:00:00Z",
      },
    ];
    render(NotificationChannels);
    expect(await screen.findByText(/Not delivered, .*401/)).toBeTruthy();
    await fireEvent.click(screen.getByRole("button", { name: "Send a test" }));
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "The test was not delivered. The service answered with 401.",
        "danger",
      ),
    );
  });

  it("deletes only after a yes, and shows a failed load as such", async () => {
    stored = [kitchen];
    confirmMock.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    render(NotificationChannels);
    const remove = await screen.findByRole("button", {
      name: "Delete Kitchen tablet",
    });
    await fireEvent.click(remove);
    expect(sent("DELETE")).toEqual([]);
    apiMock.mockImplementation((_path: string, options?: object) =>
      options ? Promise.resolve() : Promise.reject(new Error("offline")),
    );
    await fireEvent.click(remove);
    await waitFor(() => expect(sent("DELETE")).toHaveLength(1));
    expect(await screen.findByText(/offline/)).toBeTruthy();
  });
});
