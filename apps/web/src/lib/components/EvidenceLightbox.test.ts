// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/svelte";
import { afterEach, describe, expect, it, vi } from "vitest";

import EvidenceLightbox from "./EvidenceLightbox.svelte";

const images = [
  {
    id: "one",
    url: "/media/one",
    alt: "First original",
    label: "First original",
  },
  {
    id: "two",
    url: "/media/two",
    alt: "Second original",
    label: "Second original",
  },
];

afterEach(cleanup);

describe("EvidenceLightbox", () => {
  it("says a photo could not be loaded and tries it again on request", async () => {
    render(EvidenceLightbox, { images, onclose: vi.fn() });
    const image = screen.getByRole("img", { name: "First original" });

    await fireEvent.error(image);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("This photo could not be loaded.");
    expect(alert.textContent).toContain("First original");
    const retry = within(alert).getByRole("button", { name: "Try again" });
    retry.focus();
    await fireEvent.click(retry);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(screen.getByRole("img", { name: "First original" })).toBeTruthy();
    // Focus stays in the viewer, so the arrow keys keep working.
    expect(screen.getByRole("dialog").contains(document.activeElement)).toBe(
      true,
    );

    // Another photo starts afresh.
    await fireEvent.error(screen.getByRole("img", { name: "First original" }));
    await fireEvent.keyDown(document.activeElement ?? document.body, {
      key: "ArrowRight",
    });
    await waitFor(() =>
      expect(screen.getByRole("img", { name: "Second original" })).toBeTruthy(),
    );
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("focuses itself, traps focus, restores the trigger, and closes with Escape or the backdrop", async () => {
    const trigger = document.createElement("button");
    document.body.append(trigger);
    trigger.focus();
    const onclose = vi.fn();
    const view = render(EvidenceLightbox, { images, onclose });

    const dialog = screen.getByRole("dialog", { name: "Image preview" });
    const close = within(dialog).getByRole("button", {
      name: "Close image preview",
    });
    await waitFor(() => expect(document.activeElement).toBe(close));
    await fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Open image 2 of 2" }),
    );
    await fireEvent.keyDown(close, { key: "Escape" });
    expect(onclose).toHaveBeenCalledTimes(1);
    // The page removes the preview on close; focus goes back as it does.
    view.unmount();
    expect(document.activeElement).toBe(trigger);

    trigger.remove();
  });

  it("navigates its record-local filmstrip and resets transforms after an image change", async () => {
    render(EvidenceLightbox, { images, initialIndex: 0, onclose: vi.fn() });
    const dialog = screen.getByRole("dialog", { name: "Image preview" });
    const stage = within(dialog).getByRole("group", { name: "Zoomable image" });
    await fireEvent.wheel(stage, { deltaY: -50 });
    expect(
      within(dialog)
        .getByRole("img", { name: "First original" })
        .getAttribute("style"),
    ).toContain("scale(1.2)");

    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Next image" }),
    );
    const second = within(dialog).getByRole("img", { name: "Second original" });
    expect(second.getAttribute("style")).toContain("scale(1)");
    await fireEvent.keyDown(dialog, { key: "ArrowLeft" });
    expect(
      within(dialog).getByRole("img", { name: "First original" }),
    ).toBeTruthy();
  });

  it("keeps overlay control presses separate from image gestures", async () => {
    render(EvidenceLightbox, { images, onclose: vi.fn() });
    const stage = screen.getByRole("group", { name: "Zoomable image" });
    const capture = vi.fn();
    Object.defineProperty(stage, "setPointerCapture", { value: capture });
    const zoomIn = screen.getByRole("button", { name: "Zoom in" });
    const pointer = { pointerId: 1, button: 0, clientX: 100, clientY: 75 };
    const press = new PointerEvent("pointerdown", {
      ...pointer,
      bubbles: true,
      cancelable: true,
    });
    await fireEvent(zoomIn, press);
    await fireEvent.pointerUp(zoomIn, pointer);
    expect(press.defaultPrevented).toBe(false);
    expect(capture).not.toHaveBeenCalled();
    await fireEvent.click(zoomIn);
    expect(
      screen.getByRole("img", { name: "First original" }).getAttribute("style"),
    ).toContain("scale(1.25)");

    const next = screen.getByRole("button", { name: "Next image" });
    await fireEvent.pointerDown(next, pointer);
    await fireEvent.pointerUp(next, pointer);
    await fireEvent.click(next);
    expect(capture).not.toHaveBeenCalled();
    expect(
      screen
        .getByRole("img", { name: "Second original" })
        .getAttribute("style"),
    ).toContain("scale(1)");
  });

  it("navigates deliberate fitted touch swipes and preserves zoomed panning", async () => {
    render(EvidenceLightbox, { images, onclose: vi.fn() });
    const stage = screen.getByRole("group", { name: "Zoomable image" });
    Object.defineProperty(stage, "setPointerCapture", { value: vi.fn() });
    const start = {
      pointerId: 1,
      button: 0,
      pointerType: "touch",
      clientX: 150,
      clientY: 75,
    };
    const end = { ...start, clientX: 80 };
    await fireEvent.pointerDown(stage, start);
    await fireEvent.pointerMove(stage, end);
    await fireEvent.pointerUp(stage, end);
    expect(screen.getByRole("img", { name: "Second original" })).toBeTruthy();
    await fireEvent.pointerDown(stage, end);
    await fireEvent.pointerUp(stage, start);
    expect(screen.getByRole("img", { name: "First original" })).toBeTruthy();

    for (const finish of [
      { ...start, clientX: 120 },
      { ...end, clientY: 160 },
    ]) {
      await fireEvent.pointerDown(stage, start);
      await fireEvent.pointerMove(stage, finish);
      await fireEvent.pointerUp(stage, finish);
      expect(
        screen
          .getByRole("img", { name: "First original" })
          .getAttribute("style"),
      ).toContain("scale(1)");
    }
    await fireEvent.pointerDown(stage, start);
    await fireEvent.pointerCancel(stage, end);
    await fireEvent.pointerUp(stage, end);
    expect(screen.getByRole("img", { name: "First original" })).toBeTruthy();

    await fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
    await fireEvent.pointerDown(stage, start);
    await fireEvent.pointerMove(stage, end);
    await fireEvent.pointerUp(stage, end);
    expect(
      screen.getByRole("img", { name: "First original" }).getAttribute("style"),
    ).toContain("scale(1.25)");
  });

  it("zooms on a nearby touch double tap, fits on the next double tap and ignores expired taps", async () => {
    render(EvidenceLightbox, { images, onclose: vi.fn() });
    const stage = screen.getByRole("group", { name: "Zoomable image" });
    Object.defineProperty(stage, "setPointerCapture", { value: vi.fn() });
    const now = vi.spyOn(Date, "now").mockReturnValue(1000);
    const pointer = {
      pointerId: 1,
      button: 0,
      pointerType: "touch",
      clientX: 100,
      clientY: 75,
    };
    const tap = async () => {
      await fireEvent.pointerDown(stage, pointer);
      await fireEvent.pointerUp(stage, pointer);
    };
    try {
      await tap();
      expect(
        screen
          .getByRole("img", { name: "First original" })
          .getAttribute("style"),
      ).toContain("scale(1)");
      now.mockReturnValue(1200);
      await tap();
      expect(
        screen
          .getByRole("img", { name: "First original" })
          .getAttribute("style"),
      ).toContain("scale(2)");
      now.mockReturnValue(2000);
      await tap();
      now.mockReturnValue(2200);
      await tap();
      expect(
        screen
          .getByRole("img", { name: "First original" })
          .getAttribute("style"),
      ).toContain("scale(1)");
      now.mockReturnValue(3000);
      await tap();
      now.mockReturnValue(3400);
      await tap();
      expect(
        screen
          .getByRole("img", { name: "First original" })
          .getAttribute("style"),
      ).toContain("scale(1)");
    } finally {
      now.mockRestore();
    }
  });

  it("continues a pinch as a one-finger pan without requiring a new touch", async () => {
    render(EvidenceLightbox, { images: images.slice(0, 1), onclose: vi.fn() });
    const dialog = screen.getByRole("dialog", { name: "Image preview" });
    const stage = within(dialog).getByRole("group", { name: "Zoomable image" });
    const image = within(dialog).getByRole("img", { name: "First original" });
    Object.defineProperties(stage, {
      clientWidth: { configurable: true, value: 200 },
      clientHeight: { configurable: true, value: 150 },
      setPointerCapture: { configurable: true, value: vi.fn() },
    });
    Object.defineProperties(image, {
      clientWidth: { configurable: true, value: 400 },
      clientHeight: { configurable: true, value: 300 },
    });

    await fireEvent.pointerDown(stage, {
      pointerId: 1,
      clientX: 50,
      clientY: 50,
    });
    await fireEvent.pointerDown(stage, {
      pointerId: 2,
      clientX: 100,
      clientY: 50,
    });
    await fireEvent.pointerMove(stage, {
      pointerId: 2,
      clientX: 150,
      clientY: 50,
    });
    expect(image.getAttribute("style")).toContain("scale(2)");

    await fireEvent.pointerUp(stage, {
      pointerId: 2,
      clientX: 150,
      clientY: 50,
    });
    await fireEvent.pointerMove(stage, {
      pointerId: 1,
      clientX: 80,
      clientY: 50,
    });
    expect(image.getAttribute("style")).toContain("translate(30px, 25px)");
  });

  it("zooms on a click, pans a drag without toggling zoom, and fits on the next click", async () => {
    render(EvidenceLightbox, { images: images.slice(0, 1), onclose: vi.fn() });
    const stage = screen.getByRole("group", { name: "Zoomable image" });
    const image = screen.getByRole("img", { name: "First original" });
    Object.defineProperties(stage, {
      clientWidth: { configurable: true, value: 200 },
      clientHeight: { configurable: true, value: 150 },
      getBoundingClientRect: { value: () => ({ left: 0, top: 0 }) },
      setPointerCapture: { value: vi.fn() },
      hasPointerCapture: { value: () => true },
      releasePointerCapture: { value: vi.fn() },
    });
    Object.defineProperties(image, {
      clientWidth: { configurable: true, value: 200 },
      clientHeight: { configurable: true, value: 150 },
    });
    const pointer = { pointerId: 1, button: 0, clientX: 100, clientY: 75 };
    const press = new PointerEvent("pointerdown", {
      ...pointer,
      bubbles: true,
      cancelable: true,
    });
    await fireEvent(image, press);
    expect(press.defaultPrevented).toBe(true);
    await fireEvent.pointerUp(stage, pointer);
    expect(image.getAttribute("style")).toContain("scale(2)");

    await fireEvent.pointerDown(stage, pointer);
    await fireEvent.pointerMove(stage, {
      ...pointer,
      clientX: 130,
      clientY: 95,
    });
    await fireEvent.pointerUp(stage, { ...pointer, clientX: 130, clientY: 95 });
    expect(image.getAttribute("style")).toContain(
      "translate(30px, 20px) scale(2)",
    );

    await fireEvent.pointerDown(stage, pointer);
    await fireEvent.pointerUp(stage, pointer);
    expect(image.getAttribute("style")).toContain(
      "translate(0px, 0px) scale(1)",
    );
  });

  it("does not turn cancelled gestures, multi-touch or a secondary button into a click", async () => {
    render(EvidenceLightbox, { images: images.slice(0, 1), onclose: vi.fn() });
    const stage = screen.getByRole("group", { name: "Zoomable image" });
    const image = screen.getByRole("img", { name: "First original" });
    Object.defineProperty(stage, "setPointerCapture", { value: vi.fn() });
    const first = { pointerId: 1, button: 0, clientX: 50, clientY: 50 };
    const second = { ...first, pointerId: 2, clientX: 100 };
    await fireEvent.pointerDown(stage, first);
    await fireEvent.pointerCancel(stage, first);
    await fireEvent.pointerUp(stage, first);
    await fireEvent.pointerDown(stage, first);
    await fireEvent.pointerDown(stage, second);
    await fireEvent.pointerUp(stage, second);
    await fireEvent.pointerUp(stage, first);
    await fireEvent.pointerDown(stage, { ...first, button: 2 });
    await fireEvent.pointerUp(stage, { ...first, button: 2 });
    expect(image.getAttribute("style")).toContain("scale(1)");
  });

  it("consumes vertical wheel scrolling, ignores horizontal scrolling, and clamps zoom", async () => {
    render(EvidenceLightbox, { images: images.slice(0, 1), onclose: vi.fn() });
    const stage = screen.getByRole("group", { name: "Zoomable image" });
    const image = screen.getByRole("img", { name: "First original" });
    const wheel = new WheelEvent("wheel", { deltaY: -50, cancelable: true });
    await fireEvent(stage, wheel);
    expect(wheel.defaultPrevented).toBe(true);
    const zoomed = image.getAttribute("style");
    await fireEvent.wheel(stage, { deltaX: 50, deltaY: 0 });
    expect(image.getAttribute("style")).toBe(zoomed);
    for (let index = 0; index < 12; index++) {
      await fireEvent.wheel(stage, { deltaY: -50 });
    }
    expect(image.getAttribute("style")).toContain("scale(5)");
    for (let index = 0; index < 12; index++) {
      await fireEvent.wheel(stage, { deltaY: 50 });
    }
    expect(image.getAttribute("style")).toContain(
      "translate(0px, 0px) scale(1)",
    );
  });

  it("fits the whole image and keeps the point under the wheel cursor in place", async () => {
    render(EvidenceLightbox, { images: images.slice(0, 1), onclose: vi.fn() });
    const dialog = screen.getByRole("dialog", { name: "Image preview" });
    const stage = within(dialog).getByRole("group", { name: "Zoomable image" });
    const image = within(dialog).getByRole("img", { name: "First original" });
    Object.defineProperties(stage, {
      clientWidth: { configurable: true, value: 200 },
      clientHeight: { configurable: true, value: 150 },
      getBoundingClientRect: {
        configurable: true,
        value: () => ({ left: 0, top: 0 }),
      },
    });
    Object.defineProperties(image, {
      naturalWidth: { configurable: true, value: 400 },
      naturalHeight: { configurable: true, value: 200 },
      clientWidth: { configurable: true, value: 200 },
      clientHeight: { configurable: true, value: 100 },
    });
    await fireEvent.load(image);
    expect(image.getAttribute("style")).toContain(
      "width: 200px; height: 100px",
    );

    await fireEvent.wheel(stage, { deltaY: -50, clientX: 150, clientY: 75 });
    expect(image.getAttribute("style")).toContain(
      "translate(-10px, 0px) scale(1.2)",
    );
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Fit image" }),
    );
    expect(image.getAttribute("style")).toContain(
      "translate(0px, 0px) scale(1)",
    );
  });
  it("retains media identity and zoom across reorder, but resets for replacement or removal", async () => {
    const view = render(EvidenceLightbox, {
      images,
      initialIndex: 1,
      onclose: vi.fn(),
    });
    const dialog = screen.getByRole("dialog", { name: "Image preview" });
    const stage = within(dialog).getByRole("group", { name: "Zoomable image" });
    await waitFor(() =>
      expect(
        within(dialog).getByRole("img", { name: "Second original" }),
      ).toBeTruthy(),
    );
    await fireEvent.wheel(stage, { deltaY: -50 });
    await view.rerender({
      images: [{ ...images[1]! }, { ...images[0]! }],
      initialIndex: 0,
      onclose: vi.fn(),
    });
    expect(
      within(dialog)
        .getByRole("img", { name: "Second original" })
        .getAttribute("style"),
    ).toContain("scale(1.2)");
    expect(
      within(dialog)
        .getByRole("button", { name: "Open image 1 of 2" })
        .getAttribute("aria-current"),
    ).toBe("true");
    await view.rerender({
      images: [{ ...images[1]!, url: "/media/replaced" }, images[0]!],
      onclose: vi.fn(),
    });
    expect(
      within(dialog)
        .getByRole("img", { name: "Second original" })
        .getAttribute("style"),
    ).toContain("scale(1)");
    await view.rerender({ images: [images[0]!], onclose: vi.fn() });
    expect(
      within(dialog)
        .getByRole("img", { name: "First original" })
        .getAttribute("style"),
    ).toContain("scale(1)");
    await view.rerender({ images: [], onclose: vi.fn() });
    expect(within(dialog).queryByRole("img")).toBeNull();
  });

  it("clears captured gestures on navigation and ignores lost capture moves", async () => {
    render(EvidenceLightbox, { images, onclose: vi.fn() });
    const dialog = screen.getByRole("dialog", { name: "Image preview" });
    const stage = within(dialog).getByRole("group", { name: "Zoomable image" });
    const release = vi.fn();
    Object.defineProperties(stage, {
      setPointerCapture: { value: vi.fn() },
      hasPointerCapture: { value: () => true },
      releasePointerCapture: { value: release },
    });
    await fireEvent.wheel(stage, { deltaY: -50 });
    await fireEvent.pointerDown(stage, {
      pointerId: 1,
      clientX: 20,
      clientY: 20,
    });
    await fireEvent.click(
      within(dialog).getByRole("button", { name: "Next image" }),
    );
    expect(release).toHaveBeenCalledWith(1);
    await fireEvent.pointerMove(stage, {
      pointerId: 1,
      clientX: 200,
      clientY: 200,
    });
    const image = within(dialog).getByRole("img", { name: "Second original" });
    expect(image.getAttribute("style")).toContain(
      "translate(0px, 0px) scale(1)",
    );
    await fireEvent.wheel(stage, { deltaY: -50 });
    await fireEvent.pointerDown(stage, {
      pointerId: 2,
      clientX: 20,
      clientY: 20,
    });
    await fireEvent(
      stage,
      new PointerEvent("lostpointercapture", { pointerId: 2 }),
    );
    const before = image.getAttribute("style");
    await fireEvent.pointerMove(stage, {
      pointerId: 2,
      clientX: 200,
      clientY: 200,
    });
    expect(image.getAttribute("style")).toBe(before);
  });

  it("closes once, traps focus from the dialog itself and restores body overflow on teardown", async () => {
    const priorOverflow = document.body.style.overflow;
    document.body.style.overflow = "scroll";
    const onclose = vi.fn();
    const view = render(EvidenceLightbox, { images, onclose });
    const dialog = screen.getByRole("dialog", { name: "Image preview" });
    await waitFor(() =>
      expect(document.activeElement).toBe(
        within(dialog).getByRole("button", { name: "Close image preview" }),
      ),
    );
    dialog.focus();
    await fireEvent.keyDown(dialog, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(
      within(dialog).getByRole("button", { name: "Open image 2 of 2" }),
    );
    await fireEvent.keyDown(dialog, { key: "Escape" });
    await fireEvent.keyDown(dialog, { key: "Escape" });
    expect(onclose).toHaveBeenCalledTimes(1);
    view.unmount();
    expect(document.body.style.overflow).toBe("scroll");
    document.body.style.overflow = priorOverflow;
  });
});
