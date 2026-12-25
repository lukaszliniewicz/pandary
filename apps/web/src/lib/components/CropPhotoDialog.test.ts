// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CropPhotoDialog from "./CropPhotoDialog.svelte";

const { apiMock, ApiErrorMock } = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
    ) {
      super(message);
    }
  }
  return { apiMock: vi.fn(), ApiErrorMock };
});

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: ApiErrorMock,
  mediaUrl: (id: string, variant = "original") => `/media/${id}/${variant}`,
}));
vi.mock("$lib/browserCrypto", () => ({ newUuid: () => "operation-1" }));

function renderDialog(
  media: { id: string; width: number | null; height: number | null } = {
    id: "photo-1",
    width: 4000,
    height: 3000,
  },
) {
  const onclose = vi.fn();
  const oncropped = vi.fn();
  render(CropPhotoDialog, {
    nodeId: "record-1",
    nodeVersion: 7,
    media,
    onclose,
    oncropped,
  });
  return { onclose, oncropped };
}

beforeEach(() => {
  apiMock.mockReset();
});

afterEach(() => {
  cleanup();
  document.body.style.overflow = "";
});

describe("CropPhotoDialog", () => {
  it("restores an emptied number and does not hold a typed one through a drag", async () => {
    renderDialog();
    const save = screen.getByRole<HTMLButtonElement>("button", {
      name: "Save crop",
    });
    const width = screen.getByLabelText<HTMLInputElement>(
      "Width crop percentage value",
    );
    width.focus();
    await fireEvent.input(width, { target: { value: "" } });
    await fireEvent.change(width, { target: { value: "" } });
    expect(width.value).toBe("100.0");
    expect(save.disabled).toBe(true);

    await fireEvent.input(width, { target: { value: "30" } });
    const surface = document.querySelector<HTMLElement>(".crop-image-surface")!;
    surface.setPointerCapture = vi.fn();
    await fireEvent.pointerDown(
      surface.querySelector<HTMLElement>(".crop-rectangle")!,
    );
    expect(document.activeElement).not.toBe(width);
    expect(width.value).toBe("100.0");
  });

  it("saves a changed crop for the record and leaves the original alone", async () => {
    apiMock.mockResolvedValue({ id: "record-1", version: 8 });
    const { onclose, oncropped } = renderDialog();

    const dialog = screen.getByRole("dialog", { name: "Crop this photo" });
    expect(dialog.textContent?.replace(/\s+/g, " ")).toContain(
      "The original photo stays as it is.",
    );
    expect(document.body.style.overflow).toBe("hidden");
    const save = screen.getByRole<HTMLButtonElement>("button", {
      name: "Save crop",
    });
    expect(save.disabled).toBe(true);

    const width = screen.getByLabelText<HTMLInputElement>(
      "Width crop percentage value",
    );
    await fireEvent.focus(width);
    // What is typed stays as typed until it is committed.
    await fireEvent.input(width, { target: { value: "6" } });
    expect(width.value).toBe("6");
    expect(save.disabled).toBe(true);
    await fireEvent.input(width, { target: { value: "60" } });
    await fireEvent.change(width, { target: { value: "60" } });
    expect(save.disabled).toBe(false);
    await fireEvent.click(save);

    await waitFor(() => expect(oncropped).toHaveBeenCalled());
    expect(apiMock).toHaveBeenCalledWith("/nodes/record-1/crop", {
      method: "POST",
      headers: { "Idempotency-Key": "operation-1" },
      json: {
        operation_id: "operation-1",
        expected_version: 7,
        crop: {
          source_media_id: "photo-1",
          rect: { x: 0, y: 0, width: 0.6, height: 1 },
          coordinate_space: "normalized_orientation_v1",
        },
      },
    });
    expect(oncropped).toHaveBeenCalledWith({ id: "record-1", version: 8 });
    expect(onclose).toHaveBeenCalled();
  });

  it("measures a photo without trusted dimensions before showing the crop", async () => {
    apiMock.mockResolvedValue({ id: "photo-1", width: 1200, height: 900 });
    renderDialog({ id: "photo-1", width: null, height: null });

    expect(screen.getByText("Measuring the photo…")).toBeTruthy();
    expect(
      await screen.findByRole("group", { name: "Crop area" }),
    ).toBeTruthy();
    expect(apiMock).toHaveBeenCalledWith(
      "/media/assets/photo-1/verify-crop-source",
      { method: "POST" },
    );
  });

  it("catches up after a conflict and saves against the latest version", async () => {
    apiMock
      .mockRejectedValueOnce(new ApiErrorMock("Version conflict", 409))
      .mockResolvedValueOnce({ id: "record-1", version: 9 })
      .mockResolvedValueOnce({ id: "record-1", version: 10 });
    const onrefreshed = vi.fn();
    const onclose = vi.fn();
    const oncropped = vi.fn();
    render(CropPhotoDialog, {
      nodeId: "record-1",
      nodeVersion: 7,
      media: { id: "photo-1", width: 4000, height: 3000 },
      onclose,
      oncropped,
      onrefreshed,
    });

    await fireEvent.change(
      screen.getByLabelText("Height crop percentage value"),
      { target: { value: "50" } },
    );
    const save = screen.getByRole("button", { name: "Save crop" });
    await fireEvent.click(save);

    expect((await screen.findByRole("alert")).textContent).toContain(
      "save again to apply your crop",
    );
    expect(apiMock).toHaveBeenNthCalledWith(2, "/nodes/record-1");
    expect(onrefreshed).toHaveBeenCalledWith({ id: "record-1", version: 9 });
    expect(oncropped).not.toHaveBeenCalled();
    expect(onclose).not.toHaveBeenCalled();

    await fireEvent.click(save);
    await waitFor(() => expect(oncropped).toHaveBeenCalled());
    const retry = apiMock.mock.calls[2] as [
      string,
      { json: { expected_version: number } },
    ];
    expect(retry[0]).toBe("/nodes/record-1/crop");
    expect(retry[1].json.expected_version).toBe(9);
    expect(onclose).toHaveBeenCalled();
  });

  it("closes on Escape without letting the key reach the page", async () => {
    const pageKeys = vi.fn();
    window.addEventListener("keydown", pageKeys);
    const { onclose } = renderDialog();

    await fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });

    expect(onclose).toHaveBeenCalled();
    expect(pageKeys).not.toHaveBeenCalled();
    window.removeEventListener("keydown", pageKeys);
  });
});
