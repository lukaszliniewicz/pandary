// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { NodeDetail } from "$lib/api/types";
import PhotoOrderEditor from "./PhotoOrderEditor.svelte";

const { apiMock, ApiErrorMock } = vi.hoisted(() => {
  class ApiErrorMock extends Error {
    constructor(
      message: string,
      readonly status: number,
      readonly detail: unknown = null,
    ) {
      super(message);
    }
  }
  return { apiMock: vi.fn(), ApiErrorMock };
});
vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: ApiErrorMock,
  mediaUrl: (id: string) => `/media/${id}`,
}));

const source: NodeDetail = {
  id: "album",
  parent_id: null,
  kind: {
    id: "album-kind",
    key: "album",
    display_name: "Album",
    icon: null,
    suggests_children: true,
    is_structural: false,
    label_by_default: true,
    usually_portable: true,
  },
  provisional_name: "Stamp album",
  description: null,
  record_state: "ready",
  version: 7,
  properties: {},
  representative_media_id: "two",
  representative_media_source: "manual",
  crop_derivative_status: null,
  photo_order: ["three", "one", "two"],
  breadcrumb: [],
  direct_child_count: 0,
  observations: [
    {
      id: "capture",
      kind: "photo",
      raw_user_text: null,
      barcode_value: null,
      captured_at: null,
      received_at: "2026-10-07T00:00:00Z",
      media: ["one", "two", "three"].map((id, position) => ({
        id,
        mime_type: "image/jpeg",
        byte_size: 1,
        width: 100,
        height: 100,
        role: "original",
        position,
        url: `/media/${id}`,
      })),
    },
  ],
  attributes: [],
  taxons: [],
  tags: [],
  field_values: [],
  transcript_history: [],
  transcript_history_count: 0,
  transcript_history_truncated: false,
  lineage_events: [],
  labels: [],
  book: null,
  created_at: "2026-10-07T00:00:00Z",
  updated_at: "2026-10-07T00:00:00Z",
  archived_at: null,
};
const photoSources = () =>
  [
    ...screen
      .getByRole("list", { name: "Photo order" })
      .querySelectorAll("img"),
  ].map((img) => img.getAttribute("src"));
beforeEach(() => apiMock.mockReset());
afterEach(() => {
  cleanup();
  document.body.style.overflow = "";
});

describe("photo ordering", () => {
  it("moves a photo to a position and saves the displayed sequence with a version and retry identity", async () => {
    const onsaved = vi.fn(),
      onclose = vi.fn();
    apiMock.mockResolvedValue({
      ...source,
      version: 8,
      photo_order: ["two", "three", "one"],
    });
    render(PhotoOrderEditor, { source, onsaved, onclose });
    expect(photoSources()).toEqual([
      "/media/three",
      "/media/one",
      "/media/two",
    ]);
    const input = screen.getByRole("spinbutton", {
      name: "Position of photo 3",
    });
    await fireEvent.change(input, { target: { value: "1" } });
    expect(photoSources()).toEqual([
      "/media/two",
      "/media/three",
      "/media/one",
    ]);
    await fireEvent.click(screen.getByRole("button", { name: "Save order" }));
    await waitFor(() => expect(onsaved).toHaveBeenCalledTimes(1));
    const [, options] = apiMock.mock.calls[0];
    expect(options.json).toEqual({
      operation_id: expect.any(String),
      expected_version: 7,
      photo_order: ["two", "three", "one"],
    });
    expect(options.headers["Idempotency-Key"]).toBe(options.json.operation_id);
    expect(onclose).toHaveBeenCalledTimes(1);
  });

  it("cancels without a write, traps focus and restores the trigger and document scrolling", async () => {
    const trigger = document.createElement("button");
    document.body.append(trigger);
    trigger.focus();
    document.body.style.overflow = "scroll";
    const onclose = vi.fn();
    const view = render(PhotoOrderEditor, {
      source,
      onsaved: vi.fn(),
      onclose,
      returnFocus: trigger,
    });
    const close = screen.getByRole("button", { name: "Close photo order" });
    await waitFor(() => expect(document.activeElement).toBe(close));
    await fireEvent.click(
      screen.getByRole("button", { name: "Move photo 2 earlier" }),
    );
    await fireEvent.keyDown(close, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Save order" }),
    );
    await fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(onclose).toHaveBeenCalledTimes(1);
    expect(apiMock).not.toHaveBeenCalled();
    // The record page removes the editor on close; focus goes back as it does.
    view.unmount();
    expect(document.activeElement).toBe(trigger);
    expect(document.body.style.overflow).toBe("scroll");
    trigger.remove();
  });

  it("resets the draft to default order and sends an empty preference only on Save", async () => {
    apiMock.mockResolvedValue({
      ...source,
      version: 8,
      photo_order: ["one", "two", "three"],
    });
    render(PhotoOrderEditor, { source, onsaved: vi.fn(), onclose: vi.fn() });
    await fireEvent.click(screen.getByRole("button", { name: "Reset order" }));
    expect(photoSources()).toEqual([
      "/media/one",
      "/media/two",
      "/media/three",
    ]);
    expect(apiMock).not.toHaveBeenCalled();
    await fireEvent.click(screen.getByRole("button", { name: "Save order" }));
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/album/photo-order",
        expect.objectContaining({
          json: expect.objectContaining({ photo_order: [] }),
        }),
      ),
    );
  });

  it("pins an uncertain request for retry and freezes further edits until it is resolved", async () => {
    apiMock
      .mockRejectedValueOnce(new Error("Network interrupted"))
      .mockResolvedValueOnce({
        ...source,
        version: 8,
        photo_order: ["one", "three", "two"],
      });
    render(PhotoOrderEditor, { source, onsaved: vi.fn(), onclose: vi.fn() });
    await fireEvent.click(
      screen.getByRole("button", { name: "Move photo 2 earlier" }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Save order" }));
    const retry = await screen.findByRole("button", { name: "Retry save" });
    expect(
      screen
        .getByRole("button", { name: "Move photo 2 earlier" })
        .hasAttribute("disabled"),
    ).toBe(true);
    await fireEvent.click(retry);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
    expect(apiMock.mock.calls[1]).toEqual(apiMock.mock.calls[0]);
  });

  it("retains the chosen sequence across a conflict, drops removed photos and appends added ones before review", async () => {
    const latest = {
      ...source,
      version: 9,
      photo_order: ["three", "two", "four"],
      observations: [
        {
          ...source.observations[0],
          media: source.observations[0].media
            .filter((m) => m.id !== "one")
            .concat({
              ...source.observations[0].media[0],
              id: "four",
              url: "/media/four",
            }),
        },
      ],
    };
    apiMock
      .mockRejectedValueOnce(new ApiErrorMock("Record changed", 409))
      .mockResolvedValueOnce(latest)
      .mockResolvedValueOnce({
        ...latest,
        version: 10,
        photo_order: ["two", "three", "four"],
      });
    const onrefresh = vi.fn();
    render(PhotoOrderEditor, {
      source,
      onrefresh,
      onsaved: vi.fn(),
      onclose: vi.fn(),
    });
    await fireEvent.change(
      screen.getByRole("spinbutton", { name: "Position of photo 3" }),
      { target: { value: "1" } },
    );
    await fireEvent.click(screen.getByRole("button", { name: "Save order" }));
    const review = await screen.findByRole("button", {
      name: "Save reviewed order",
    });
    expect(photoSources()).toEqual([
      "/media/two",
      "/media/three",
      "/media/four",
    ]);
    expect(onrefresh).toHaveBeenCalledWith(latest);
    await fireEvent.click(review);
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(3));
    expect(apiMock.mock.calls[2][1].json).toEqual(
      expect.objectContaining({
        expected_version: 9,
        photo_order: ["two", "three", "four"],
      }),
    );
    expect(apiMock.mock.calls[2][1].json.operation_id).not.toBe(
      apiMock.mock.calls[0][1].json.operation_id,
    );
  });

  it("does not publish a late response after the editor is unmounted", async () => {
    let resolve!: (value: NodeDetail) => void;
    apiMock.mockReturnValue(
      new Promise<NodeDetail>((done) => {
        resolve = done;
      }),
    );
    const onsaved = vi.fn(),
      onclose = vi.fn();
    const view = render(PhotoOrderEditor, { source, onsaved, onclose });
    await fireEvent.click(
      screen.getByRole("button", { name: "Move photo 2 earlier" }),
    );
    await fireEvent.click(screen.getByRole("button", { name: "Save order" }));
    view.unmount();
    resolve({ ...source, version: 8 });
    await new Promise((done) => setTimeout(done, 0));
    expect(onsaved).not.toHaveBeenCalled();
    expect(onclose).not.toHaveBeenCalled();
  });
});
