// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import SettingsPage from "./+page.svelte";

const { apiMock, gotoMock, notifyMock, setThemeMock, pageStore } = vi.hoisted(
  () => ({
    apiMock: vi.fn(),
    gotoMock: vi.fn(),
    notifyMock: vi.fn(),
    setThemeMock: vi.fn(),
    pageStore: { current: null as null | { set(url: URL): void } },
  }),
);

function visit(path: string): void {
  pageStore.current!.set(new URL(path, "https://pandary.test"));
}

function currentTab(): string | null {
  const [path] = gotoMock.mock.lastCall ?? [];
  return new URL(String(path), "https://pandary.test").searchParams.get("tab");
}

const scrollIntoViewMock = vi.fn();
const scrollIntoViewDescriptor = Object.getOwnPropertyDescriptor(
  HTMLElement.prototype,
  "scrollIntoView",
);

vi.mock("$app/navigation", () => ({ goto: gotoMock }));
vi.mock("$app/paths", () => ({ resolve: (path: string) => path }));
vi.mock("$app/state", async () => {
  const { fromStore, writable } = await import("svelte/store");
  const url = writable(new URL("https://pandary.test/settings"));
  pageStore.current = url;
  const tracked = fromStore(url);
  return {
    page: {
      get url() {
        return tracked.current;
      },
    },
  };
});
vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", async () => {
  const { readable } = await import("svelte/store");
  return {
    authState: readable({ status: "anonymous" }),
    logout: vi.fn(),
  };
});
vi.mock("$lib/theme", async () => {
  const { readable } = await import("svelte/store");
  return {
    setTheme: setThemeMock,
    themePreference: readable("system"),
  };
});

beforeEach(() => {
  visit("/settings");
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", {
    configurable: true,
    value: scrollIntoViewMock,
  });
  scrollIntoViewMock.mockReset();
  apiMock.mockReset();
  gotoMock.mockReset();
  // Navigating moves the page's address, as the router would.
  gotoMock.mockImplementation(async (path: string) => visit(path));
  notifyMock.mockReset();
  setThemeMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (
      ["/providers", "/models", "/capabilities", "/models/presets"].includes(
        path,
      )
    )
      return [];
    if (path === "/meta") return null;
    if (path === "/ready") return null;
    if (path === "/metadata/categories?include_archived=true") return [];
    throw new Error(`Unexpected API request: ${path}`);
  });
});

afterEach(() => {
  cleanup();
  if (scrollIntoViewDescriptor)
    Object.defineProperty(
      HTMLElement.prototype,
      "scrollIntoView",
      scrollIntoViewDescriptor,
    );
  else
    delete (HTMLElement.prototype as { scrollIntoView?: unknown })
      .scrollIntoView;
});

describe("settings tabs", () => {
  function renderTabs() {
    const view = render(SettingsPage);

    const tabs = screen.getByRole("navigation", {
      name: "Settings sections",
    });
    Object.defineProperty(tabs, "scrollLeft", {
      configurable: true,
      value: 40,
      writable: true,
    });
    let capturedPointerId: number | null = null;
    const setPointerCapture = vi.fn((pointerId: number) => {
      capturedPointerId = pointerId;
    });
    const hasPointerCapture = vi.fn(
      (pointerId: number) => capturedPointerId === pointerId,
    );
    const releasePointerCapture = vi.fn((pointerId: number) => {
      if (capturedPointerId === pointerId) capturedPointerId = null;
    });
    Object.defineProperties(tabs, {
      setPointerCapture: { configurable: true, value: setPointerCapture },
      hasPointerCapture: { configurable: true, value: hasPointerCapture },
      releasePointerCapture: {
        configurable: true,
        value: releasePointerCapture,
      },
    });

    return {
      view,
      hasPointerCapture,
      releasePointerCapture,
      setPointerCapture,
      tabs,
    };
  }

  async function ordinaryPointerClick(
    button: HTMLElement,
    tabs: HTMLElement,
    pointerId: number,
    pointerType: "mouse" | "pen" = "mouse",
  ) {
    await fireEvent.pointerDown(button, {
      button: 0,
      clientX: 180,
      pointerId,
      pointerType,
    });
    await fireEvent.pointerUp(tabs, {
      button: 0,
      clientX: 180,
      pointerId,
      pointerType,
    });
    await fireEvent.click(button, { detail: 1 });
  }

  it("keeps ordinary clicks active and preserves native horizontal touch panning", async () => {
    const { tabs } = renderTabs();
    const appearance = screen.getByRole("button", { name: "Appearance" });

    expect(tabs.getAttribute("style")).toContain("touch-action: pan-x");
    await fireEvent.pointerDown(appearance, {
      button: 0,
      clientX: 180,
      pointerId: 1,
      pointerType: "touch",
    });
    await fireEvent.click(appearance, { detail: 1 });

    expect(screen.getByText("Colour theme")).toBeTruthy();
  });

  it("keeps pointer and keyboard tab activation synchronized with the URL", async () => {
    const { tabs } = renderTabs();
    const appearance = screen.getByRole("button", { name: "Appearance" });
    const models = screen.getByRole("button", { name: "Models" });

    await fireEvent.click(appearance, { detail: 1 });
    expect(currentTab()).toBe("Appearance");

    await fireEvent.click(models, { detail: 0 });
    expect(currentTab()).toBe("Models");
    expect(tabs.tagName).toBe("NAV");
    expect(models.tagName).toBe("BUTTON");
  });

  it("follows an in-app link to another tab while the page stays open", async () => {
    renderTabs();
    expect(
      screen
        .getByRole("button", { name: "Models" })
        .getAttribute("aria-current"),
    ).toBe("page");

    // "Open model settings" and Back/Forward change only the query string.
    visit("/settings?tab=Appearance");

    await waitFor(() => expect(screen.getByText("Colour theme")).toBeTruthy());
    expect(
      screen
        .getByRole("button", { name: "Appearance" })
        .getAttribute("aria-current"),
    ).toBe("page");
  });

  it("uses active navigation semantics and reveals the URL-selected tab", async () => {
    visit("/settings?tab=Appearance");
    renderTabs();

    const appearance = screen.getByRole("button", { name: "Appearance" });
    await waitFor(() => {
      expect(appearance.getAttribute("aria-current")).toBe("page");
    });
    expect(
      screen
        .getByRole("button", { name: "Models" })
        .getAttribute("aria-current"),
    ).toBeNull();
    expect(scrollIntoViewMock).toHaveBeenCalledWith({
      block: "nearest",
      inline: "nearest",
    });
    expect(scrollIntoViewMock.mock.instances.at(-1)).toBe(appearance);
  });

  it("only begins mouse dragging after the movement threshold", async () => {
    const { setPointerCapture, tabs } = renderTabs();
    const appearance = screen.getByRole("button", { name: "Appearance" });

    await fireEvent.pointerDown(appearance, {
      button: 0,
      clientX: 180,
      pointerId: 5,
      pointerType: "mouse",
    });
    expect(
      await fireEvent.pointerMove(tabs, {
        clientX: 176,
        pointerId: 5,
        pointerType: "mouse",
      }),
    ).toBe(true);

    expect(tabs.scrollLeft).toBe(40);
    expect(setPointerCapture).not.toHaveBeenCalled();

    await fireEvent.pointerUp(tabs, {
      clientX: 176,
      pointerId: 5,
      pointerType: "mouse",
    });
    await fireEvent.click(appearance, { detail: 1 });
    expect(screen.getByText("Colour theme")).toBeTruthy();
  });

  it.each(["mouse", "pen"] as const)(
    "scrolls with %s drag, consumes that click, and allows the next click immediately",
    async (pointerType) => {
      const { releasePointerCapture, setPointerCapture, tabs } = renderTabs();
      const appearance = screen.getByRole("button", { name: "Appearance" });

      await fireEvent.pointerDown(appearance, {
        button: 0,
        clientX: 180,
        pointerId: 1,
        pointerType,
      });
      expect(
        await fireEvent.pointerMove(tabs, {
          clientX: 100,
          pointerId: 1,
          pointerType,
        }),
      ).toBe(false);
      expect(tabs.scrollLeft).toBe(120);
      await fireEvent.pointerUp(tabs, {
        clientX: 100,
        pointerId: 1,
        pointerType,
      });
      expect(setPointerCapture).toHaveBeenCalledWith(1);
      expect(releasePointerCapture).toHaveBeenCalledWith(1);

      await fireEvent.click(appearance, { detail: 1 });
      expect(screen.queryByText("Colour theme")).toBeNull();

      await ordinaryPointerClick(appearance, tabs, 2, pointerType);
      expect(screen.getByText("Colour theme")).toBeTruthy();
    },
  );

  it("resets a cancelled drag so its later click activates normally", async () => {
    const { releasePointerCapture, tabs } = renderTabs();
    const appearance = screen.getByRole("button", { name: "Appearance" });

    await fireEvent.pointerDown(appearance, {
      button: 0,
      clientX: 180,
      pointerId: 3,
      pointerType: "mouse",
    });
    await fireEvent.pointerMove(tabs, {
      clientX: 100,
      pointerId: 3,
      pointerType: "mouse",
    });
    await fireEvent.pointerCancel(tabs, {
      pointerId: 3,
      pointerType: "mouse",
    });
    expect(releasePointerCapture).toHaveBeenCalledWith(3);

    await fireEvent.click(appearance, { detail: 1 });
    expect(screen.getByText("Colour theme")).toBeTruthy();
  });

  it("resets when pointer capture is lost so ordinary clicks remain available", async () => {
    const { tabs } = renderTabs();
    const appearance = screen.getByRole("button", { name: "Appearance" });

    await fireEvent.pointerDown(appearance, {
      button: 0,
      clientX: 180,
      pointerId: 4,
      pointerType: "mouse",
    });
    const lostCapture = new Event("lostpointercapture", { bubbles: true });
    Object.defineProperty(lostCapture, "pointerId", { value: 4 });
    await fireEvent(tabs, lostCapture);

    await fireEvent.click(appearance, { detail: 1 });
    expect(screen.getByText("Colour theme")).toBeTruthy();
  });

  it("fades only the edge that hides more tabs", async () => {
    const { tabs } = renderTabs();
    Object.defineProperties(tabs, {
      clientWidth: { configurable: true, value: 100 },
      scrollWidth: { configurable: true, value: 300 },
    });
    tabs.scrollLeft = 0;
    await fireEvent.scroll(tabs);

    const shell = tabs.closest(".settings-tabs-shell")!;
    expect(shell.classList.contains("fade-left")).toBe(false);
    expect(shell.classList.contains("fade-right")).toBe(true);

    tabs.scrollLeft = 200;
    await fireEvent.scroll(tabs);
    expect(shell.classList.contains("fade-left")).toBe(true);
    expect(shell.classList.contains("fade-right")).toBe(false);
  });
  it("releases an active captured drag on teardown", async () => {
    const { view, tabs, releasePointerCapture } = renderTabs();
    await fireEvent.pointerDown(tabs, {
      button: 0,
      clientX: 180,
      pointerId: 7,
      pointerType: "mouse",
    });
    await fireEvent.pointerMove(tabs, {
      clientX: 100,
      pointerId: 7,
      pointerType: "mouse",
    });
    view.unmount();
    expect(releasePointerCapture).toHaveBeenCalledWith(7);
  });
});
