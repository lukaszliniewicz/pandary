// @vitest-environment jsdom

import { createRawSnippet, tick } from "svelte";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AppShell from "./AppShell.svelte";

const {
  apiMock,
  gotoMock,
  pageStore,
  authStore,
  captureQueueStore,
  themeStore,
  redirectMock,
  notifyMock,
  afterNavigateMock,
  beforeNavigateMock,
  queueStartMock,
} = vi.hoisted(() => {
  type Subscriber<T> = (value: T) => void;
  const readableStore = <T>(initial: T) => {
    let value = initial;
    const subscribers = new Set<Subscriber<T>>();
    return {
      subscribe(subscriber: Subscriber<T>) {
        subscribers.add(subscriber);
        subscriber(value);
        return () => subscribers.delete(subscriber);
      },
      set(next: T) {
        value = next;
        subscribers.forEach((subscriber) => subscriber(value));
      },
    };
  };
  return {
    apiMock: vi.fn(),
    gotoMock: vi.fn(),
    redirectMock: vi.fn<() => string | null>(),
    notifyMock: vi.fn(),
    afterNavigateMock: vi.fn(),
    beforeNavigateMock: vi.fn(),
    queueStartMock: vi.fn(),
    pageStore: readableStore({
      url: new URL("http://localhost/catalogue"),
      state: {},
    }),
    authStore: readableStore({
      status: "authenticated",
      session: {
        account_id: "account-1",
        session_id: "session-1",
        device_id: "device-1",
        workspace_id: "workspace-1",
        role: "owner",
        account: {
          email: "owner@example.test",
          display_name: "Owner",
          must_change_password: false,
        },
        workspace: { name: "Home" },
      },
    }),
    captureQueueStore: readableStore({ draining: false, queued: 0 }),
    themeStore: readableStore("dark"),
  };
});

vi.mock("$app/navigation", () => ({
  afterNavigate: afterNavigateMock,
  beforeNavigate: beforeNavigateMock,
  disableScrollHandling: vi.fn(),
  goto: gotoMock,
}));
vi.mock("$app/state", async () => {
  const { fromStore } = await import("svelte/store");
  const tracked = fromStore(pageStore);
  return {
    page: {
      get url() {
        return tracked.current.url;
      },
      get state() {
        return tracked.current.state;
      },
    },
  };
});
vi.mock("$app/environment", () => ({ browser: true }));
vi.mock("$app/paths", () => ({ resolve: (path: string) => path }));
vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/authNavigation", () => ({
  authenticationRedirect: redirectMock,
  HELP_PATH: "/help",
  RESET_PASSWORD_PATH: "/reset-password",
  SHARED_PATH: "/shared",
  isAuthenticationPath: () => false,
  returnLocation: (url: URL) => `${url.pathname}${url.search}${url.hash}`,
}));
vi.mock("$lib/offline/captureQueue", () => ({
  captureQueueState: captureQueueStore,
  initializeCaptureQueue: queueStartMock,
  retryCaptureQueue: vi.fn(),
}));
vi.mock("$lib/stores/auth", () => ({
  authState: authStore,
  initializeAuth: vi.fn(),
  logout: vi.fn(),
  switchWorkspace: vi.fn(),
}));
vi.mock("$lib/stores/toasts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("$lib/stores/toasts")>()),
  notify: notifyMock,
}));
vi.mock("$lib/theme", () => ({
  cycleTheme: vi.fn(),
  themePreference: themeStore,
}));

function searchInputSnippet() {
  return createRawSnippet(() => ({
    render: () =>
      '<input id="catalogue-search-input" aria-label="Search catalogue" />',
  }));
}

function renderShell(pathname = "/catalogue") {
  window.history.replaceState({}, "", pathname);
  pageStore.set({ url: new URL(`http://localhost${pathname}`), state: {} });
  return render(AppShell, { props: { children: searchInputSnippet() } });
}

function shellAuth(session = "session-1", role = "owner") {
  return {
    status: "authenticated",
    session: {
      account_id: "account-1",
      workspace_id: "workspace-1",
      session_id: session,
      device_id: "device-1",
      role,
      account: {
        email: "owner@example.test",
        display_name: "Owner",
        must_change_password: false,
      },
      workspace: { name: "Home" },
    },
  };
}
function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (error: unknown) => void;
  const promise = new Promise<T>((ok, no) => {
    resolve = ok;
    reject = no;
  });
  return { promise, resolve, reject };
}
async function settle() {
  for (let i = 0; i < 5; i++) {
    await Promise.resolve();
    await tick();
  }
}
function healthReads() {
  return apiMock.mock.calls.filter(([path]) => path === "/health");
}
beforeEach(() => {
  authStore.set(shellAuth());
  redirectMock.mockReset().mockReturnValue(null);
  notifyMock.mockReset();
  afterNavigateMock.mockReset();
  queueStartMock.mockReset().mockImplementation(() => () => undefined);
  gotoMock.mockReset().mockResolvedValue(undefined);
  apiMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/health") return { status: "ok" };
    if (path === "/review?limit=1") {
      return {
        affected_record_count: 1,
        proposals: [
          { id: "proposal-1", node_id: "node-1" },
          { id: "proposal-2", node_id: "node-1" },
        ],
      };
    }
    if (path === "/identity/workspaces") {
      return [
        {
          id: "workspace-1",
          name: "Home",
          slug: "home",
          role: "owner",
          membership_id: "membership-1",
          membership_version: 1,
          current: true,
        },
      ];
    }
    throw new Error(`Unexpected API request: ${path}`);
  });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("AppShell catalogue command", () => {
  it("renders the Pandary logo as the home brand mark", () => {
    renderShell();
    const home = screen.getByRole("link", { name: "Pandary Home home" });
    const logo = home.querySelector<HTMLImageElement>(
      'img[src="/brand/pandary-logo-96.png"]',
    );

    expect(logo).not.toBeNull();
    expect(logo?.alt).toBe("");
  });

  it("leads the account quick link to phones, MCP and sessions", () => {
    renderShell();

    const link = screen.getByRole("link", { name: /account & access/i });
    expect(link.getAttribute("href")).toBe("/account");
    expect(link.textContent).toContain("Phones, MCP and sessions");
  });

  it("leaves searching to Find's own box there, and offers it everywhere else", () => {
    renderShell();
    expect(
      screen.queryByRole("button", { name: "Search your things" }),
    ).toBeNull();
    for (const path of ["/catalogue/record-1", "/catalogue/deleted", "/"]) {
      cleanup();
      renderShell(path);
      expect(
        screen.getByRole("button", { name: "Search your things" }).tagName,
      ).toBe("BUTTON");
    }
  });

  it("uses the slash shortcut to focus in catalogue and routes there from elsewhere", async () => {
    renderShell();
    await fireEvent.keyDown(window, { key: "/" });
    await waitFor(() =>
      expect(document.activeElement).toBe(
        screen.getByRole("textbox", { name: "Search catalogue" }),
      ),
    );
    expect(gotoMock).not.toHaveBeenCalled();

    cleanup();
    renderShell("/activity");
    await fireEvent.click(
      screen.getByRole("button", { name: "Search your things" }),
    );
    expect(gotoMock).toHaveBeenCalledWith("/catalogue?focus=1");
  });

  it("shows the server's distinct affected-record count, not proposal rows", async () => {
    renderShell();
    await waitFor(() =>
      expect(screen.getByText("1", { selector: ".nav-badge" })).toBeTruthy(),
    );
    expect(apiMock).toHaveBeenCalledWith("/review?limit=1");
  });

  it("removes application chrome only for the URL-owned Focus viewport mode", async () => {
    renderShell("/review?queue=captures&focus=1");
    const child = screen.getByRole("textbox", { name: "Search catalogue" });
    await fireEvent.input(child, { target: { value: "Unsaved Focus draft" } });

    // Match shallow replaceState: browser URL and page.state change; page.url stays put.
    window.history.replaceState(
      {},
      "",
      "/review?queue=captures&focus=1&focus_viewport=1",
    );
    pageStore.set({
      url: new URL("http://localhost/review?queue=captures&focus=1"),
      state: {},
    });

    await waitFor(() =>
      expect(screen.queryByLabelText("Primary navigation")).toBeNull(),
    );
    expect(screen.queryByRole("banner")).toBeNull();
    expect(screen.getByRole("textbox", { name: "Search catalogue" })).toBe(
      child,
    );
    expect(child).toHaveProperty("value", "Unsaved Focus draft");
    window.history.replaceState({}, "", "/review?queue=captures&focus=1");
    pageStore.set({
      url: new URL("http://localhost/review?queue=captures&focus=1"),
      state: {},
    });
    await waitFor(() =>
      expect(screen.getByLabelText("Primary navigation")).toBeTruthy(),
    );
    expect(screen.getByRole("textbox", { name: "Search catalogue" })).toBe(
      child,
    );
    expect(child).toHaveProperty("value", "Unsaved Focus draft");
  });

  it("keeps application chrome for an incomplete Focus viewport deep link", () => {
    renderShell("/review?focus=1&focus_viewport=1");

    expect(screen.getByLabelText("Primary navigation")).toBeTruthy();
    expect(screen.getByRole("banner")).toBeTruthy();
  });
});

describe("AppShell request ownership", () => {
  it("stops polling in a hidden tab and catches up when it is shown", async () => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(
      () => visibility,
    );
    const view = renderShell();
    await settle();
    expect(healthReads()).toHaveLength(1);
    visibility = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    await vi.advanceTimersByTimeAsync(15_000);
    await settle();
    // The poll that was already scheduled runs, then nothing more while hidden.
    expect(healthReads()).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(120_000);
    await settle();
    expect(healthReads()).toHaveLength(2);
    visibility = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    await settle();
    expect(healthReads()).toHaveLength(3);
    view.unmount();
    vi.restoreAllMocks();
  });

  it("waits for health and inbox settlement before scheduling another poll", async () => {
    vi.useFakeTimers();
    const health = deferred<unknown>(),
      inbox = deferred<unknown>();
    apiMock.mockImplementation((path: string) =>
      path === "/health"
        ? health.promise
        : path === "/review?limit=1"
          ? inbox.promise
          : Promise.resolve([]),
    );
    const view = renderShell();
    await settle();
    await vi.advanceTimersByTimeAsync(45_000);
    expect(healthReads()).toHaveLength(1);
    health.resolve({ status: "ok" });
    await settle();
    await vi.advanceTimersByTimeAsync(45_000);
    expect(healthReads()).toHaveLength(1);
    inbox.resolve({ affected_record_count: 3 });
    await settle();
    await vi.advanceTimersByTimeAsync(14_999);
    expect(healthReads()).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    await settle();
    expect(healthReads()).toHaveLength(2);
    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
  for (const stage of ["health", "inbox"] as const)
    for (const rejects of [false, true]) {
      it(`ignores old ${stage} ${rejects ? "failure" : "success"} after same-workspace session/role change`, async () => {
        const old = deferred<unknown>();
        let reads = 0;
        apiMock.mockImplementation((path: string) => {
          if (path === "/health") {
            reads++;
            return stage === "health" && reads === 1
              ? old.promise
              : Promise.resolve({ status: "ok" });
          }
          if (path === "/review?limit=1")
            return stage === "inbox" && reads === 1
              ? old.promise
              : Promise.resolve({ affected_record_count: 5 });
          return Promise.resolve([]);
        });
        renderShell();
        await settle();
        authStore.set(shellAuth("session-2", "member"));
        await settle();
        await waitFor(() =>
          expect(
            screen.getByText("5", { selector: ".nav-badge" }),
          ).toBeTruthy(),
        );
        if (rejects) old.reject(new Error("old failure"));
        else
          old.resolve(
            stage === "health"
              ? { status: "ok" }
              : { affected_record_count: 99 },
          );
        await settle();
        expect(screen.queryByText("99", { selector: ".nav-badge" })).toBeNull();
        expect(screen.getByText("5", { selector: ".nav-badge" })).toBeTruthy();
        expect(screen.getByText("Online")).toBeTruthy();
        expect(notifyMock).not.toHaveBeenCalled();
        expect(
          apiMock.mock.calls.filter(([path]) => path === "/review?limit=1"),
        ).toHaveLength(stage === "health" ? 1 : 2);
      });
      it(`ignores unmounted ${stage} ${rejects ? "failure" : "success"} and rescheduling`, async () => {
        vi.useFakeTimers();
        const old = deferred<unknown>();
        apiMock.mockImplementation((path: string) =>
          path === (stage === "health" ? "/health" : "/review?limit=1")
            ? old.promise
            : Promise.resolve(path === "/health" ? { status: "ok" } : []),
        );
        const view = renderShell();
        await settle();
        view.unmount();
        if (rejects) old.reject(new Error("old failure"));
        else
          old.resolve(
            stage === "health"
              ? { status: "ok" }
              : { affected_record_count: 99 },
          );
        await settle();
        await vi.advanceTimersByTimeAsync(60_000);
        expect(healthReads()).toHaveLength(1);
        expect(vi.getTimerCount()).toBe(0);
        expect(notifyMock).not.toHaveBeenCalled();
      });
    }
  it("keeps newer redirect ownership when an earlier navigation settles", async () => {
    const old = deferred<void>(),
      fresh = deferred<void>();
    redirectMock.mockReturnValue("/login?returnTo=%2Factivity");
    gotoMock
      .mockReturnValueOnce(old.promise)
      .mockReturnValueOnce(fresh.promise);
    renderShell("/activity");
    await settle();
    authStore.set(shellAuth("session-2"));
    await settle();
    old.resolve();
    await settle();
    expect(screen.getByLabelText("Opening Pandary")).toBeTruthy();
    fresh.reject(new Error("Current navigation failed"));
    await settle();
    expect(screen.queryByLabelText("Opening Pandary")).toBeNull();
    expect(notifyMock).toHaveBeenCalledWith(
      "Current navigation failed",
      "danger",
    );
    expect(gotoMock).toHaveBeenCalledWith("/login?returnTo=%2Factivity", {
      replaceState: true,
    });
  });
  it("does not publish stale navigation errors after unmount", async () => {
    const navigation = deferred<void>();
    redirectMock.mockReturnValue("/login");
    gotoMock.mockReturnValue(navigation.promise);
    const view = renderShell();
    await settle();
    view.unmount();
    navigation.reject(new Error("old nav"));
    await settle();
    expect(notifyMock).not.toHaveBeenCalled();
  });
  it("does not focus after synchronous session replacement", async () => {
    renderShell();
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "/" }));
    authStore.set(shellAuth("session-2"));
    await settle();
    expect(document.activeElement).not.toBe(
      screen.getByRole("textbox", { name: "Search catalogue" }),
    );
  });
  it("ignores a stale scroll callback after navigation or unmount", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    const callbacks: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callbacks.push(callback);
      return callbacks.length;
    });
    const view = renderShell();
    await settle();
    const column = document.querySelector<HTMLElement>(".app-column");
    expect(column).not.toBeNull();
    const scroll = vi.fn();
    Object.defineProperty(column, "scrollTo", { value: scroll });
    afterNavigateMock.mock.calls[0][0]({
      to: { url: new URL("http://localhost/catalogue") },
      type: "popstate",
    });
    authStore.set(shellAuth("session-2"));
    callbacks.pop()?.(0);
    expect(scroll).not.toHaveBeenCalled();
    afterNavigateMock.mock.calls[0][0]({
      to: { url: new URL("http://localhost/catalogue") },
      type: "popstate",
    });
    view.unmount();
    callbacks.pop()?.(0);
    expect(scroll).not.toHaveBeenCalled();
  });
  it("starts a new page at the top at once and keeps the old position until then", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    const callbacks: FrameRequestCallback[] = [];
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      callbacks.push(callback);
      return callbacks.length;
    });
    renderShell();
    await settle();
    const column = document.querySelector<HTMLElement>(".app-column");
    expect(column).not.toBeNull();
    const scroll = vi.fn();
    Object.defineProperty(column, "scrollTo", { value: scroll });
    beforeNavigateMock.mock.calls[0][0]({
      from: { url: new URL("http://localhost/catalogue") },
      to: { url: new URL("http://localhost/catalogue/record") },
      type: "link",
    });
    // A page snapshot taken after this still sees where it was scrolled.
    expect(scroll).not.toHaveBeenCalled();
    afterNavigateMock.mock.calls[0][0]({
      to: { url: new URL("http://localhost/catalogue/record") },
      type: "link",
    });
    expect(scroll).toHaveBeenCalledWith({
      top: 0,
      left: 0,
      behavior: "instant",
    });
    expect(callbacks).toHaveLength(0);
  });
});

describe("AppShell navigation drawer", () => {
  it("acts as a modal on a narrow screen and hands focus back when it closes", async () => {
    vi.stubGlobal("matchMedia", () => ({
      matches: true,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    renderShell();
    await settle();
    const menu = screen.getByRole("button", { name: "Open navigation" });
    const column = document.querySelector<HTMLElement>(".app-column")!;
    expect(menu.getAttribute("aria-expanded")).toBe("false");
    expect(column.inert).toBe(false);

    menu.focus();
    await fireEvent.click(menu);
    await settle();
    expect(menu.getAttribute("aria-expanded")).toBe("true");
    expect(column.inert).toBe(true);
    const close = document.querySelector<HTMLButtonElement>(".mobile-close")!;
    expect(document.activeElement).toBe(close);

    await fireEvent.keyDown(window, { key: "Escape" });
    await settle();
    expect(menu.getAttribute("aria-expanded")).toBe("false");
    expect(column.inert).toBe(false);
    expect(document.activeElement).toBe(menu);
  });

  it("closes with any navigation and before the search shortcut", async () => {
    vi.stubGlobal("matchMedia", () => ({
      matches: true,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    renderShell();
    await settle();
    const menu = screen.getByRole("button", { name: "Open navigation" });
    const column = document.querySelector<HTMLElement>(".app-column")!;

    await fireEvent.click(menu);
    await settle();
    expect(column.inert).toBe(true);
    afterNavigateMock.mock.calls[0][0]({
      to: { url: new URL("http://localhost/review?focus=1&focus_viewport=1") },
      type: "popstate",
    });
    await settle();
    expect(column.inert).toBe(false);

    await fireEvent.click(menu);
    await settle();
    expect(column.inert).toBe(true);
    await fireEvent.keyDown(window, { key: "/" });
    await settle();
    expect(column.inert).toBe(false);
  });

  it("stays out of the way on a wide screen", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: false }));
    renderShell();
    await settle();
    await fireEvent.click(
      screen.getByRole("button", { name: "Open navigation" }),
    );
    await settle();
    expect(document.querySelector<HTMLElement>(".app-column")!.inert).toBe(
      false,
    );
  });
});
