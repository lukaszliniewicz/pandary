// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen } from "@testing-library/svelte";
import { tick } from "svelte";
import { afterEach, describe, expect, it, vi } from "vitest";

import DialogHarness from "../../test/DialogHarness.svelte";

afterEach(() => cleanup());

async function openEditor(): Promise<HTMLElement> {
  const opener = screen.getByRole("button", { name: "Open editor" });
  opener.focus();
  await fireEvent.click(opener);
  await tick();
  await tick();
  return opener;
}

describe("Dialog", () => {
  it("is a named modal dialog that moves focus to its first field", async () => {
    render(DialogHarness);
    await openEditor();

    const dialog = screen.getByRole("dialog", { name: "Edit place" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(document.activeElement).toBe(screen.getByLabelText("Name"));
  });

  it("focuses the dialog itself when it has no field", async () => {
    render(DialogHarness, { props: { withField: false } });
    await openEditor();

    expect(document.activeElement).toBe(
      screen.getByRole("dialog", { name: "Edit place" }),
    );
  });

  it("keeps Tab inside the dialog in both directions", async () => {
    render(DialogHarness);
    await openEditor();
    const field = screen.getByLabelText("Name");
    const cancel = screen.getByRole("button", { name: "Cancel" });

    cancel.focus();
    await fireEvent.keyDown(cancel, { key: "Tab" });
    expect(document.activeElement).toBe(field);

    await fireEvent.keyDown(field, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(cancel);
  });

  it("asks to close on Escape and returns focus to the opener", async () => {
    const onclosed = vi.fn();
    render(DialogHarness, { props: { onclosed } });
    const opener = await openEditor();

    await fireEvent.keyDown(screen.getByLabelText("Name"), { key: "Escape" });
    await tick();

    expect(onclosed).toHaveBeenCalledWith("escape");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });

  it("returns focus to an opener that was disabled as the dialog opened", async () => {
    render(DialogHarness);
    const opener = screen.getByRole<HTMLButtonElement>("button", {
      name: "Open editor",
    });
    opener.focus();
    // Some browsers take the focus from a control the moment it is disabled.
    opener.blur();
    opener.disabled = true;
    await fireEvent.click(screen.getByTestId("open-elsewhere"));
    await tick();
    opener.disabled = false;

    await fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await tick();

    expect(document.activeElement).toBe(opener);
  });

  it("ignores Escape and the backdrop while busy", async () => {
    const onclosed = vi.fn();
    render(DialogHarness, { props: { busy: true, onclosed } });
    await openEditor();
    const backdrop = screen.getByRole("presentation");

    await fireEvent.keyDown(screen.getByLabelText("Name"), { key: "Escape" });
    await fireEvent.pointerDown(backdrop);
    await fireEvent.click(backdrop);

    expect(onclosed).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("closes on a backdrop click but not on a drag that ends there", async () => {
    const onclosed = vi.fn();
    render(DialogHarness, { props: { onclosed } });
    await openEditor();
    const backdrop = screen.getByRole("presentation");

    // Selecting text in the card and releasing over the backdrop.
    await fireEvent.pointerDown(screen.getByTestId("card"));
    await fireEvent.click(backdrop);
    expect(onclosed).not.toHaveBeenCalled();

    await fireEvent.click(screen.getByTestId("card"));
    expect(onclosed).not.toHaveBeenCalled();

    await fireEvent.pointerDown(backdrop);
    await fireEvent.click(backdrop);
    expect(onclosed).toHaveBeenCalledWith("backdrop");
  });

  it("locks page scroll while open and restores it after", async () => {
    document.body.style.overflow = "auto";
    render(DialogHarness);
    await openEditor();
    expect(document.body.style.overflow).toBe("hidden");

    await fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await tick();
    expect(document.body.style.overflow).toBe("auto");
  });

  it("keeps keys typed inside from reaching page shortcuts", async () => {
    const onshortcut = vi.fn();
    render(DialogHarness, { props: { onshortcut } });
    await openEditor();

    await fireEvent.keyDown(screen.getByLabelText("Name"), {
      key: "ArrowRight",
    });
    expect(onshortcut).not.toHaveBeenCalled();
  });

  it("owns keys pressed while focus has fallen to the page", async () => {
    const onclosed = vi.fn();
    const onshortcut = vi.fn();
    render(DialogHarness, { props: { onclosed, onshortcut } });
    await openEditor();
    (document.activeElement as HTMLElement).blur();
    expect(document.activeElement).toBe(document.body);

    await fireEvent.keyDown(document.body, { key: "ArrowRight" });
    expect(onshortcut).not.toHaveBeenCalled();

    await fireEvent.keyDown(document.body, { key: "Escape" });
    expect(onshortcut).not.toHaveBeenCalled();
    expect(onclosed).toHaveBeenCalledWith("escape");
  });

  it("returns focus to the control the user was on when something outside takes it", async () => {
    render(DialogHarness);
    const opener = await openEditor();
    const cancel = screen.getByRole("button", { name: "Cancel" });
    cancel.focus();

    opener.focus();

    expect(document.activeElement).toBe(cancel);
  });

  it("leaves Escape to an input method that is composing text", async () => {
    const onclosed = vi.fn();
    render(DialogHarness, { props: { onclosed } });
    await openEditor();

    await fireEvent.keyDown(screen.getByLabelText("Name"), {
      key: "Escape",
      isComposing: true,
    });

    expect(onclosed).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("closes only the innermost of nested dialogs on Escape", async () => {
    const onclosed = vi.fn();
    render(DialogHarness, { props: { nested: true, onclosed } });
    await openEditor();
    await fireEvent.click(screen.getByRole("button", { name: "More" }));
    await tick();
    await tick();
    const keep = screen.getByRole("button", { name: "Keep editing" });
    keep.focus();

    await fireEvent.keyDown(keep, { key: "Escape" });
    await tick();

    expect(onclosed).toHaveBeenCalledTimes(1);
    expect(onclosed).toHaveBeenCalledWith("inner:escape");
    expect(screen.getByRole("dialog", { name: "Edit place" })).toBeTruthy();
    expect(
      screen.queryByRole("dialog", { name: "Discard changes?" }),
    ).toBeNull();
  });
});
