// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import IntegrationTokens from "./IntegrationTokens.svelte";
import type { IntegrationCredential } from "$lib/integrations";

const { apiMock } = vi.hoisted(() => ({ apiMock: vi.fn() }));
vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/stores/auth", async () => {
  const { readable } = await import("svelte/store");
  return {
    authState: readable({
      status: "authenticated",
      session: {
        account_id: "account",
        workspace_id: "workspace",
        session_id: "browser",
        workspace: { name: "Home", slug: "home" },
      },
    }),
  };
});

const credential: IntegrationCredential = {
  id: "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
  name: "Codex on Fedora",
  workspace_id: "workspace",
  workspace_slug: "home",
  scopes: ["catalogue:read"],
  created_at: "2026-01-01T00:00:00Z",
  last_used_at: null,
  expires_at: "2099-01-01T00:00:00Z",
  revoked_at: null,
};
const syntheticToken = "pdy_it_test_fixture_never_a_real_credential";

beforeEach(() => {
  apiMock.mockReset();
  apiMock.mockResolvedValue([]);
});
afterEach(cleanup);

describe("integration passwords", () => {
  it("provides a remote server URL that can be copied without creating a credential", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    const originalClipboard = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText },
    });
    try {
      render(IntegrationTokens);
      const expectedUrl = `${location.origin}/api/v1/mcp`;
      expect(
        (screen.getByLabelText("MCP server URL") as HTMLInputElement).value,
      ).toBe(expectedUrl);
      await fireEvent.click(
        screen.getByRole("button", { name: "Copy server URL" }),
      );
      await screen.findByText("Server URL copied.");
      expect(writeText).toHaveBeenCalledWith(expectedUrl);
      expect(
        apiMock.mock.calls.every(([, options]) => options?.method !== "POST"),
      ).toBe(true);
    } finally {
      if (originalClipboard)
        Object.defineProperty(navigator, "clipboard", originalClipboard);
      else Reflect.deleteProperty(navigator, "clipboard");
    }
  });

  it("creates a read-only credential bound to the visible workspace and hides its secret", async () => {
    apiMock.mockImplementation(
      async (_path: string, options?: { method?: string }) =>
        options?.method === "POST"
          ? { credential, access_token: syntheticToken }
          : [],
    );
    render(IntegrationTokens);
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Create app password" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    await fireEvent.input(screen.getByLabelText("Client name"), {
      target: { value: credential.name },
    });
    await fireEvent.submit(
      screen.getByRole("form", { name: "Create an app password" }),
    );
    await screen.findByLabelText("App password");
    const write = apiMock.mock.calls.find(
      ([, options]) => options?.method === "POST",
    );
    expect(write?.[1]).toMatchObject({
      headers: { "X-Pandary-Workspace-Id": "workspace" },
      json: {
        name: credential.name,
        scopes: ["catalogue:read"],
        expires_in_days: 365,
      },
    });
    expect(write?.[1].json.id).toMatch(/^[0-9a-f-]{36}$/);
    expect(screen.getByLabelText("App password").getAttribute("type")).toBe(
      "password",
    );
    await fireEvent.click(screen.getByRole("button", { name: "Reveal" }));
    expect(screen.getByLabelText("App password").getAttribute("type")).toBe(
      "text",
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Dismiss the new app password" }),
    );
    expect(screen.queryByLabelText("App password")).toBeNull();
  });

  it("offers processing without review and revokes only the selected credential", async () => {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (options?.method === "POST" && path === "/integrations")
          return { credential, access_token: syntheticToken };
        if (options?.method === "POST") return undefined;
        return [credential];
      },
    );
    render(IntegrationTokens);
    await screen.findByRole("button", { name: `Revoke ${credential.name}` });
    await fireEvent.input(screen.getByLabelText("Client name"), {
      target: { value: "Processor" },
    });
    await fireEvent.change(screen.getByLabelText("Access"), {
      target: { value: "processing" },
    });
    await fireEvent.click(
      screen.getByLabelText("Allow accepting, editing and rejecting proposals"),
    );
    await fireEvent.submit(
      screen.getByRole("form", { name: "Create an app password" }),
    );
    await screen.findByLabelText("App password");
    expect(
      apiMock.mock.calls.find(
        ([path, options]) =>
          path === "/integrations" && options?.method === "POST",
      )?.[1].json.scopes,
    ).toEqual(["catalogue:read", "processing:run"]);
    await fireEvent.click(
      screen.getByRole("button", { name: `Revoke ${credential.name}` }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        `/integrations/${credential.id}/revoke`,
        {
          method: "POST",
          headers: { "X-Pandary-Workspace-Id": "workspace" },
        },
      ),
    );
    expect(screen.queryByLabelText("App password")).toBeNull();
  });

  it("adds the organising permission and shows it on existing credentials", async () => {
    const organiser: IntegrationCredential = {
      ...credential,
      name: "Organising assistant",
      scopes: ["catalogue:read", "catalogue:write"],
    };
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) =>
        options?.method === "POST" && path === "/integrations"
          ? { credential: organiser, access_token: syntheticToken }
          : [organiser],
    );
    render(IntegrationTokens);
    await screen.findByRole("button", { name: `Revoke ${organiser.name}` });
    expect(screen.getByText("Organise catalogue")).toBeTruthy();
    const organise = screen.getByLabelText("Organise and edit the catalogue");
    expect(organise.getAttribute("aria-describedby")).toBe(
      "organise-permission-help",
    );
    expect(
      document.getElementById("organise-permission-help")?.textContent,
    ).toBe(
      "Rename and move records and places, set codes, categories and tags, archive and delete.",
    );
    await fireEvent.input(screen.getByLabelText("Client name"), {
      target: { value: organiser.name },
    });
    await fireEvent.click(organise);
    await fireEvent.submit(
      screen.getByRole("form", { name: "Create an app password" }),
    );
    await screen.findByLabelText("App password");
    expect(
      apiMock.mock.calls.find(
        ([path, options]) =>
          path === "/integrations" && options?.method === "POST",
      )?.[1].json.scopes,
    ).toEqual(["catalogue:read", "catalogue:write"]);
  });

  it("reconciles an ambiguous creation without inventing a new operation ID", async () => {
    let postedId = "";
    apiMock.mockImplementation(
      async (
        _path: string,
        options?: { method?: string; json?: { id: string } },
      ) => {
        if (options?.method === "POST") {
          postedId ||= options.json!.id;
          throw new Error("Connection interrupted");
        }
        return postedId ? [{ ...credential, id: postedId }] : [];
      },
    );
    render(IntegrationTokens);
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Create app password" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    await fireEvent.input(screen.getByLabelText("Client name"), {
      target: { value: credential.name },
    });
    const form = screen.getByRole("form", { name: "Create an app password" });
    await fireEvent.submit(form);
    await screen.findByRole("alert");
    await waitFor(() =>
      expect(
        screen
          .getByRole("button", { name: "Create app password" })
          .hasAttribute("disabled"),
      ).toBe(false),
    );
    await fireEvent.submit(form);
    await waitFor(() =>
      expect(
        apiMock.mock.calls.filter(([, options]) => options?.method === "POST")
          .length,
      ).toBe(2),
    );
    const ids = apiMock.mock.calls
      .filter(([, options]) => options?.method === "POST")
      .map(([, options]) => options.json.id);
    expect(new Set(ids).size).toBe(1);
    expect(screen.queryByLabelText("App password")).toBeNull();
  });

  it("ignores a load completed after the component has been removed", async () => {
    let finish!: (value: IntegrationCredential[]) => void;
    apiMock.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const rendered = render(IntegrationTokens);
    rendered.unmount();
    finish([credential]);
    await Promise.resolve();
    expect(screen.queryByText(credential.name)).toBeNull();
  });
});
