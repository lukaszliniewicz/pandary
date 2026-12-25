// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { get } from "svelte/store";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ToastRegion from "./ToastRegion.svelte";
import { notify, toasts } from "$lib/stores/toasts";

let height = 0;
let resize: () => void;
const disconnect = vi.fn();
const observe = vi.fn();
const railHeight = () =>
  document.documentElement.style.getPropertyValue("--notification-rail-height");

beforeEach(() => {
  height = 0;
  disconnect.mockClear();
  observe.mockClear();
  toasts.set([]);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(
    () => ({ height }) as DOMRect,
  );
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        resize = callback;
      }
      observe = observe;
      disconnect = disconnect;
    },
  );
});

afterEach(() => {
  cleanup();
  document.querySelector("[data-toast-rail-fixture]")?.remove();
  toasts.set([]);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("notification rail", () => {
  it("reserves measured space, follows wrapped stack height, and clears it on dismissal/disposal without stealing focus", async () => {
    const trigger = document.createElement("button");
    document.body.append(trigger);
    trigger.focus();
    const view = render(ToastRegion);
    expect(railHeight()).toBe("");
    height = 64;
    toasts.set([
      {
        id: "failure",
        message: "Save failed; edited fields are retained.",
        tone: "danger",
      },
    ]);
    await waitFor(() => expect(railHeight()).toBe("64px"));
    expect(document.activeElement).toBe(trigger);
    expect(observe).toHaveBeenCalledWith(
      screen.getByLabelText("Notifications"),
    );
    height = 112;
    resize();
    expect(railHeight()).toBe("112px");
    height = 0;
    await fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));
    await waitFor(() => expect(railHeight()).toBe(""));
    expect(get(toasts)).toEqual([]);
    height = 80;
    toasts.set([
      { id: "next", message: "Another notification", tone: "neutral" },
    ]);
    await waitFor(() => expect(railHeight()).toBe("80px"));
    view.unmount();
    expect(disconnect).toHaveBeenCalledOnce();
    expect(railHeight()).toBe("");
    trigger.remove();
  });

  it.each([
    ["is the dialog", false],
    ["is the shared Dialog's card", true],
  ])(
    "keeps a visible modal control inside its own scroll viewport as space is reserved, when the viewport %s",
    async (_, wrapped) => {
      const modal = document.createElement("div");
      modal.setAttribute("data-toast-rail-fixture", "");
      modal.setAttribute("role", "dialog");
      modal.setAttribute("aria-modal", "true");
      // The shared Dialog wraps the caller's card, which is what scrolls.
      const dialog = wrapped ? document.createElement("div") : modal;
      if (wrapped) {
        modal.setAttribute("data-dialog-box", "");
        modal.append(dialog);
      }
      const control = document.createElement("button");
      dialog.append(control);
      document.body.append(modal);
      control.focus();
      Object.defineProperty(dialog, "getBoundingClientRect", {
        value: () =>
          ({
            top: 0,
            bottom: railHeight() ? 552 : 600,
            height: railHeight() ? 552 : 600,
          }) as DOMRect,
      });
      Object.defineProperty(control, "getBoundingClientRect", {
        value: () =>
          ({
            top: 558 - dialog.scrollTop,
            bottom: 590 - dialog.scrollTop,
            height: 32,
          }) as DOMRect,
      });
      render(ToastRegion);
      height = 48;
      toasts.set([{ id: "error", message: "Save failed", tone: "danger" }]);
      await waitFor(() => expect(railHeight()).toBe("48px"));
      expect(control.getBoundingClientRect().bottom).toBeLessThanOrEqual(
        dialog.getBoundingClientRect().bottom,
      );
      expect(dialog.scrollTop).toBeGreaterThan(0);
      expect(document.activeElement).toBe(control);
      modal.remove();
    },
  );

  it("keeps the real store timeout and manual dismissal independent for stacked notifications", () => {
    vi.useFakeTimers();
    notify("First", "danger");
    vi.advanceTimersByTime(1000);
    notify("Second", "positive");
    expect(get(toasts).map((t) => t.message)).toEqual(["First", "Second"]);
    vi.advanceTimersByTime(3499);
    expect(get(toasts)).toHaveLength(2);
    vi.advanceTimersByTime(1);
    expect(get(toasts).map((t) => t.message)).toEqual(["Second"]);
    vi.advanceTimersByTime(1000);
    expect(get(toasts)).toEqual([]);
  });
});

describe("toast actions", () => {
  it("runs the action once and dismisses the toast", async () => {
    const run = vi.fn();
    render(ToastRegion);
    notify("Moved “Lamp” to Garage.", "positive", 8000, { label: "Undo", run });
    await fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
    expect(run).toHaveBeenCalledOnce();
    expect(get(toasts)).toEqual([]);
  });

  it("waits while pointed at or focused, then gives a moment to read", async () => {
    vi.useFakeTimers();
    render(ToastRegion);
    notify("Moved “Lamp” to Garage.", "positive", 8000, {
      label: "Undo",
      run: vi.fn(),
    });
    await vi.advanceTimersByTimeAsync(0);
    const toast = screen.getByRole("group", { name: "Notification" });
    await vi.advanceTimersByTimeAsync(7000);
    await fireEvent.mouseEnter(toast);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(get(toasts)).toHaveLength(1);
    await fireEvent.mouseLeave(toast);
    await vi.advanceTimersByTimeAsync(2499);
    expect(get(toasts)).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(get(toasts)).toEqual([]);
  });
});
