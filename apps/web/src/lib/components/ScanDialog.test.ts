// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { decodeMock, loadMock } = vi.hoisted(() => ({
  decodeMock: vi.fn(),
  loadMock: vi.fn(),
}));
vi.mock("$lib/scan", async (original) => ({
  ...(await original<typeof import("$lib/scan")>()),
  loadDecoder: loadMock,
  imageDataOf: () => ({}) as ImageData,
}));

import ScanDialog from "./ScanDialog.svelte";

const stop = vi.fn();
const act = vi.fn();
const getUserMedia = vi.fn();
const LABEL = "P1:01H8XGJWBWBAQ4ZZZZZZZZZZZZ";

beforeEach(() => {
  loadMock.mockReset().mockResolvedValue(decodeMock);
  decodeMock.mockReset().mockResolvedValue(null);
  getUserMedia
    .mockReset()
    .mockResolvedValue({ getTracks: () => [{ stop }] } as never);
  stop.mockReset();
  act.mockReset();
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
  vi.stubGlobal("isSecureContext", true);
  vi.stubGlobal(
    "createImageBitmap",
    vi.fn().mockResolvedValue({ width: 10, height: 10, close: vi.fn() }),
  );
  HTMLMediaElement.prototype.play = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(HTMLMediaElement.prototype, "readyState", {
    configurable: true,
    get: () => 4,
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(onscan = vi.fn().mockResolvedValue(act)) {
  const view = render(ScanDialog, {
    title: "Scan a label",
    hint: "Point the camera at it.",
    onclose: vi.fn(),
    onscan,
  });
  return { ...view, onscan };
}

describe("scan dialog", () => {
  it("reads the camera, explains a refusal once and goes on", async () => {
    const { onscan, unmount } = open(
      vi.fn().mockResolvedValueOnce("Not that one.").mockResolvedValue(act),
    );
    await screen.findByText("Point the camera at it.");
    decodeMock.mockResolvedValue("hello");
    await screen.findByText("Not that one.");
    // The same code stays in view; asking about it again would only flicker.
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(onscan).toHaveBeenCalledTimes(1);
    decodeMock.mockResolvedValue(LABEL);
    await waitFor(() =>
      expect(onscan).toHaveBeenLastCalledWith({ kind: "label", code: LABEL }),
    );
    await waitFor(() => expect(act).toHaveBeenCalled());
    unmount();
    expect(stop).toHaveBeenCalled();
  });

  it("asks again about a refused code once it has been out of view", async () => {
    const { onscan } = open(
      vi.fn().mockResolvedValueOnce("Try again.").mockResolvedValue(act),
    );
    decodeMock.mockResolvedValue(LABEL);
    await screen.findByText("Try again.");
    decodeMock.mockResolvedValue(null);
    await new Promise((resolve) => setTimeout(resolve, 1800));
    expect(onscan).toHaveBeenCalledTimes(1);
    decodeMock.mockResolvedValue(LABEL);
    await waitFor(() => expect(act).toHaveBeenCalledTimes(1));
  });

  it("does nothing with an answer that comes after closing", async () => {
    let answer: (value: unknown) => void = () => {};
    const { onscan, unmount } = open(
      vi.fn().mockReturnValue(new Promise((resolve) => (answer = resolve))),
    );
    decodeMock.mockResolvedValue(LABEL);
    await waitFor(() => expect(onscan).toHaveBeenCalled());
    unmount();
    answer(act);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(act).not.toHaveBeenCalled();
  });

  it("releases the camera when it cannot play or the page is hidden", async () => {
    HTMLMediaElement.prototype.play = vi
      .fn()
      .mockRejectedValueOnce(new Error("no"))
      .mockResolvedValue(undefined);
    open();
    await screen.findByText(/could not be started/);
    expect(stop).toHaveBeenCalledTimes(1);

    const hidden = vi.spyOn(document, "hidden", "get").mockReturnValue(false);
    await fireEvent(document, new Event("visibilitychange"));
    await screen.findByText("Point the camera at it.");
    hidden.mockReturnValue(true);
    await fireEvent(document, new Event("visibilitychange"));
    expect(stop).toHaveBeenCalledTimes(2);
    hidden.mockRestore();
  });

  it("offers a photo when the camera is refused", async () => {
    getUserMedia.mockRejectedValue(new DOMException("no", "NotAllowedError"));
    const { onscan } = open();
    await screen.findByText(/may not use the camera/);
    const input = screen.getByLabelText("Photo of a label or barcode");
    const file = new File(["x"], "label.jpg", { type: "image/jpeg" });
    await fireEvent.change(input, { target: { files: [file] } });
    await screen.findByText(/No label or barcode found in that photo/);
    decodeMock.mockResolvedValue("9780141036144");
    await fireEvent.change(input, { target: { files: [file] } });
    await waitFor(() =>
      expect(onscan).toHaveBeenCalledWith({
        kind: "isbn",
        digits: "9780141036144",
      }),
    );
  });

  it("says why there is no camera on a plain HTTP address", async () => {
    vi.stubGlobal("navigator", {});
    vi.stubGlobal("isSecureContext", false);
    open();
    await screen.findByText(/only allow the camera on a secure/);
  });

  it("releases a camera that was granted after closing", async () => {
    let grant: (value: unknown) => void = () => {};
    getUserMedia.mockReturnValue(new Promise((resolve) => (grant = resolve)));
    const { unmount } = open();
    unmount();
    grant({ getTracks: () => [{ stop }] });
    await waitFor(() => expect(stop).toHaveBeenCalled());
  });
});
