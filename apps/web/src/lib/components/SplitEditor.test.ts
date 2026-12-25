// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { NodeDetail, NodeKind } from "$lib/api/types";
import SplitEditor from "./SplitEditor.svelte";

const { apiMock, newUuidMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  newUuidMock: vi.fn(),
}));

vi.mock("$lib/api/client", () => ({
  api: apiMock,
  ApiError: class ApiError extends Error {},
  mediaUrl: (id: string) => `/media/${id}`,
}));
vi.mock("$lib/browserCrypto", () => ({ newUuid: newUuidMock }));

const kind: NodeKind = {
  id: "kind-item",
  key: "item",
  display_name: "Item",
  icon: null,
  suggests_children: false,
  label_by_default: false,
  usually_portable: true,
  is_structural: false,
};

const source: NodeDetail = {
  id: "source",
  parent_id: null,
  kind,
  provisional_name: "Mixed drawer",
  description: null,
  record_state: "ready",
  version: 2,
  properties: {},
  representative_media_id: null,
  representative_media_source: null,
  crop_derivative_status: null,
  breadcrumb: [],
  direct_child_count: 0,
  observations: [
    {
      id: "observation-1",
      kind: "photo",
      raw_user_text: null,
      barcode_value: null,
      captured_at: null,
      received_at: "2026-08-14T00:00:00Z",
      media: [
        {
          id: "shared-image",
          mime_type: "image/jpeg",
          byte_size: 1,
          width: 4000,
          height: 3000,
          role: "original",
          position: 0,
          url: "/media/shared-image",
        },
      ],
    },
    {
      id: "observation-2",
      kind: "photo",
      raw_user_text: null,
      barcode_value: null,
      captured_at: null,
      received_at: "2026-08-14T00:00:01Z",
      media: [
        {
          id: "shared-image",
          mime_type: "image/jpeg",
          byte_size: 1,
          width: 4000,
          height: 3000,
          role: "original",
          position: 0,
          url: "/media/shared-image",
        },
      ],
    },
  ],
  attributes: [
    {
      id: "quantity-one",
      key: "quantity",
      display_name: "Quantity",
      value: 1,
      source_kind: "user",
      confidence: null,
      review_state: "accepted",
    },
  ],
  taxons: [],
  tags: [],
  field_values: [],
  transcript_history_count: 0,
  transcript_history_truncated: false,
  transcript_history: [],
  labels: [],
  book: null,
  lineage_events: [],
  created_at: "2026-08-14T00:00:00Z",
  updated_at: "2026-08-14T00:00:00Z",
  archived_at: null,
};

function sourceWithAdditionalImage(
  dimensions: { width: number | null; height: number | null } = {
    width: 4000,
    height: 3000,
  },
): NodeDetail {
  return {
    ...source,
    observations: source.observations.map((observation, index) =>
      index === 0
        ? {
            ...observation,
            media: [
              ...observation.media,
              {
                id: "unassigned-image",
                mime_type: "image/jpeg",
                byte_size: 2,
                width: dimensions.width,
                height: dimensions.height,
                role: "original",
                position: 1,
                url: "/media/unassigned-image",
              },
            ],
          }
        : observation,
    ),
  };
}

beforeEach(() => {
  apiMock.mockReset();
  let uuid = 0;
  newUuidMock.mockImplementation(() => `uuid-${++uuid}`);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SplitEditor", () => {
  it("deduplicates original image choices, freezes its draft while busy, and replays a transport-uncertain split", async () => {
    let attempts = 0;
    let preflights = 0;
    const onsuccess = vi.fn();
    let rejectFirstAttempt: ((reason?: unknown) => void) | undefined;
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/nodes/source") {
          preflights += 1;
          return source;
        }
        if (path === "/nodes/source/split" && options?.method === "POST") {
          attempts += 1;
          if (attempts === 1) {
            return new Promise((_, reject) => {
              rejectFirstAttempt = reject;
            });
          }
          return {
            event_id: "event-1",
            operation_id: "operation-1",
            event_type: "split",
            source_node_ids: ["source"],
            result_node_ids: ["result-1", "result-2"],
            target_node_id: null,
          };
        }
        throw new Error(`Unexpected request: ${path}`);
      },
    );

    render(SplitEditor, { source, activeKinds: [kind], onsuccess });
    expect(
      screen.getByRole("button", { name: "Use original photo 1 for result 1" }),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", {
        name: "Use original photo 2 for result 1",
      }),
    ).toBeNull();

    const cropSelect = screen.getAllByRole("combobox", {
      name: "Crop source photo",
    })[0]!;
    await fireEvent.change(cropSelect, { target: { value: "shared-image" } });
    const preview = document.querySelector(".crop-source-preview img");
    if (!preview) throw new Error("Crop source image did not render");
    await fireEvent.load(preview);
    await fireEvent.click(
      screen.getAllByRole("button", { name: "Crop this original" })[0]!,
    );

    const confirm = screen.getByRole("button", { name: "Confirm 2 results" });
    await fireEvent.click(confirm);
    await waitFor(() => expect(attempts).toBe(1));

    const semanticControls = [
      ...screen.getAllByRole("textbox"),
      ...screen.getAllByRole("combobox"),
      ...screen.getAllByRole("spinbutton"),
      ...screen.getAllByRole("slider"),
      screen.getByRole("checkbox"),
    ];
    for (const control of semanticControls) {
      expect((control as HTMLInputElement).disabled).toBe(true);
    }
    await fireEvent.input(
      screen.getAllByRole("textbox", { name: "Name" })[0]!,
      {
        target: { value: "Changed while busy" },
      },
    );
    await fireEvent.click(screen.getByRole("checkbox"));

    rejectFirstAttempt?.(new Error("Connection lost"));
    expect(await screen.findByText(/Connection lost/)).toBeTruthy();
    await fireEvent.click(confirm);
    await waitFor(() => expect(attempts).toBe(2));

    const calls = apiMock.mock.calls.filter(
      ([path]) => path === "/nodes/source/split",
    );
    expect(calls).toHaveLength(2);
    expect(preflights).toBe(1);
    expect(calls[0]?.[1]?.headers).toEqual(calls[1]?.[1]?.headers);
    expect(calls[0]?.[1]?.json).toEqual(calls[1]?.[1]?.json);
    expect(calls[0]?.[1]?.json).toEqual(
      expect.objectContaining({
        inherit_source_facts: false,
        parts: expect.arrayContaining([
          expect.objectContaining({
            representative_media_id: null,
            crop: expect.objectContaining({ source_media_id: "shared-image" }),
          }),
        ]),
      }),
    );
    expect(onsuccess).toHaveBeenCalledWith(
      expect.objectContaining({ result_node_ids: ["result-1", "result-2"] }),
      { croppedResultCount: 1 },
    );
  });

  it("locks a proposal to its stored result count", () => {
    render(SplitEditor, {
      source,
      activeKinds: [kind],
      proposalId: "proposal-1",
      initialParts: [
        { proposalPosition: 0, name: "First", kindKey: "retired-kind" },
        { proposalPosition: 1, name: "Second" },
        { proposalPosition: 2, name: "Third" },
      ],
    });

    expect(
      (
        screen.getAllByRole("combobox", {
          name: "Kind",
        })[0] as HTMLSelectElement
      ).value,
    ).toBe("item");
    expect(screen.queryByRole("button", { name: "Add result" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Remove result/ })).toBeNull();
  });

  it("limits proposal results to assigned original images while manual splits may use any source image", async () => {
    const twoImageSource = sourceWithAdditionalImage();
    const proposalEditor = render(SplitEditor, {
      source: twoImageSource,
      activeKinds: [kind],
      proposalId: "proposal-1",
      initialParts: [
        {
          proposalPosition: 0,
          name: "Assigned only",
          allowedImageMediaIds: ["shared-image"],
        },
        {
          proposalPosition: 1,
          name: "Other assigned only",
          allowedImageMediaIds: ["unassigned-image"],
        },
      ],
    });
    const proposalSourceSelect = screen.getAllByRole("combobox", {
      name: "Crop source photo",
    })[0] as HTMLSelectElement;
    expect(
      [...proposalSourceSelect.options].map((option) => option.value),
    ).toEqual(["", "shared-image"]);
    expect(
      screen.queryByRole("button", {
        name: "Use original photo 2 for result 1",
      }),
    ).toBeNull();
    proposalEditor.unmount();

    render(SplitEditor, { source: twoImageSource, activeKinds: [kind] });
    const manualSourceSelect = screen.getAllByRole("combobox", {
      name: "Crop source photo",
    })[0] as HTMLSelectElement;
    expect(
      [...manualSourceSelect.options].map((option) => option.value),
    ).toEqual(["", "shared-image", "unassigned-image"]);
    expect(
      screen.getByRole("button", {
        name: "Use original photo 2 for result 1",
      }),
    ).toBeTruthy();
  });

  it("verifies a legacy crop source before trusting its dimensions and keeps a saved model crop", async () => {
    const unverifiedSource = sourceWithAdditionalImage({
      width: null,
      height: null,
    });
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/media/assets/unassigned-image/verify-crop-source") {
          expect(options).toEqual({ method: "POST" });
          return {
            id: "unassigned-image",
            sha256: "sha256",
            mime_type: "image/jpeg",
            byte_size: 2,
            width: 3024,
            height: 4032,
            derivation: null,
            status: "available",
          };
        }
        if (path === "/nodes/source") return unverifiedSource;
        if (path === "/nodes/source/split" && options?.method === "POST") {
          return {
            event_id: "event-1",
            operation_id: "operation-1",
            event_type: "split",
            source_node_ids: ["source"],
            result_node_ids: ["result-1", "result-2"],
            target_node_id: null,
          };
        }
        throw new Error(`Unexpected request: ${path}`);
      },
    );
    render(SplitEditor, {
      source: unverifiedSource,
      activeKinds: [kind],
      proposalId: "proposal-1",
      initialParts: [
        {
          proposalPosition: 0,
          name: "Verified crop",
          allowedImageMediaIds: ["unassigned-image"],
          crop: {
            source_media_id: "unassigned-image",
            rect: { x: 0.1, y: 0.1, width: 0.5, height: 0.5 },
            coordinate_space: "normalized_orientation_v1",
          },
        },
        { proposalPosition: 1, name: "Other" },
      ],
    });

    expect(
      screen.getByRole("button", { name: "Verify for cropping" }),
    ).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Verify for cropping" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/media/assets/unassigned-image/verify-crop-source",
        { method: "POST" },
      ),
    );
    const preview = document.querySelector(".crop-source-preview img");
    if (!preview) throw new Error("Verified crop source did not render");
    await fireEvent.load(preview);
    expect(await screen.findByText(/Representative crop/)).toBeTruthy();
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/source/split",
        expect.objectContaining({
          json: expect.objectContaining({
            parts: expect.arrayContaining([
              expect.objectContaining({
                crop: expect.objectContaining({
                  source_media_id: "unassigned-image",
                }),
              }),
            ]),
          }),
        }),
      ),
    );
  });

  it("switches an existing crop to another original photo", async () => {
    const twoImages = sourceWithAdditionalImage();
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/nodes/source") return twoImages;
        if (path === "/nodes/source/split" && options?.method === "POST") {
          return {
            event_id: "event-1",
            operation_id: "operation-1",
            event_type: "split",
            source_node_ids: ["source"],
            result_node_ids: ["result-1", "result-2"],
            target_node_id: null,
          };
        }
        throw new Error(`Unexpected request: ${path}`);
      },
    );
    render(SplitEditor, {
      source: twoImages,
      activeKinds: [kind],
      proposalId: "proposal-1",
      initialParts: [
        {
          proposalPosition: 0,
          name: "Cropped",
          allowedImageMediaIds: ["shared-image", "unassigned-image"],
          crop: {
            source_media_id: "shared-image",
            rect: { x: 0.1, y: 0.1, width: 0.5, height: 0.5 },
            coordinate_space: "normalized_orientation_v1",
          },
        },
        { proposalPosition: 1, name: "Other" },
      ],
    });

    const cropSelect = screen.getAllByRole<HTMLSelectElement>("combobox", {
      name: "Crop source photo",
    })[0]!;
    expect(cropSelect.value).toBe("shared-image");
    await fireEvent.change(cropSelect, {
      target: { value: "unassigned-image" },
    });
    expect(cropSelect.value).toBe("unassigned-image");
    const preview = document.querySelector<HTMLImageElement>(
      ".crop-source-preview img",
    );
    expect(preview?.getAttribute("src")).toBe("/media/unassigned-image");
    await fireEvent.load(preview!);
    await fireEvent.click(
      screen.getByRole("button", { name: "Crop this original" }),
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );

    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith(
        "/nodes/source/split",
        expect.objectContaining({
          json: expect.objectContaining({
            parts: expect.arrayContaining([
              expect.objectContaining({
                crop: expect.objectContaining({
                  source_media_id: "unassigned-image",
                }),
              }),
            ]),
          }),
        }),
      ),
    );
  });

  it("fails closed when crop verification returns mismatched metadata", async () => {
    const unverifiedSource = sourceWithAdditionalImage({
      width: null,
      height: null,
    });
    apiMock.mockResolvedValue({
      id: "wrong-media-id",
      sha256: "sha256",
      mime_type: "image/jpeg",
      byte_size: 2,
      width: 3024,
      height: 4032,
      derivation: null,
      status: "available",
    });
    render(SplitEditor, {
      source: unverifiedSource,
      activeKinds: [kind],
      proposalId: "proposal-1",
      initialParts: [
        {
          proposalPosition: 0,
          name: "Unverified crop",
          allowedImageMediaIds: ["unassigned-image"],
          crop: {
            source_media_id: "unassigned-image",
            rect: { x: 0.1, y: 0.1, width: 0.5, height: 0.5 },
            coordinate_space: "normalized_orientation_v1",
          },
        },
        { proposalPosition: 1, name: "Other" },
      ],
    });

    await fireEvent.click(
      screen.getByRole("button", { name: "Verify for cropping" }),
    );
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /could not verify trusted dimensions/,
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );
    expect(apiMock).not.toHaveBeenCalledWith(
      "/nodes/source/split",
      expect.anything(),
    );
    expect(
      screen.getByText("Crop source images need trusted pixel dimensions."),
    ).toBeTruthy();
  });

  it("waits for the exact original image to load, offers keyboard crop controls, and keeps crop/original choices exclusive", async () => {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (path === "/nodes/source") return source;
        if (path === "/nodes/source/split" && options?.method === "POST") {
          return {
            event_id: "event-1",
            operation_id: "operation-1",
            event_type: "split",
            source_node_ids: ["source"],
            result_node_ids: ["result-1", "result-2"],
            target_node_id: null,
          };
        }
        throw new Error(`Unexpected request: ${path}`);
      },
    );
    render(SplitEditor, { source, activeKinds: [kind] });

    const cropSelect = screen.getAllByRole("combobox", {
      name: "Crop source photo",
    })[0]!;
    await fireEvent.change(cropSelect, { target: { value: "shared-image" } });
    const cropButton = screen.getAllByRole("button", {
      name: "Crop this original",
    })[0]!;
    expect((cropButton as HTMLButtonElement).disabled).toBe(true);
    const preview = document.querySelector(".crop-source-preview img");
    if (!preview) throw new Error("Crop source image did not render");
    await fireEvent.load(preview);
    expect((cropButton as HTMLButtonElement).disabled).toBe(false);
    await fireEvent.click(cropButton);

    const width = screen.getAllByRole("slider", {
      name: "Width crop percentage",
    })[0]!;
    await fireEvent.input(width, { target: { value: "50" } });
    expect((width as HTMLInputElement).value).toBe("50");
    const height = screen.getAllByRole("slider", {
      name: "Height crop percentage",
    })[0]!;
    await fireEvent.input(height, { target: { value: "50" } });
    expect(screen.getByText(/Representative crop/)).toBeTruthy();

    const surface = document.querySelector<HTMLElement>(".crop-image-surface");
    const rectangle = document.querySelector<HTMLElement>(".crop-rectangle");
    if (!surface || !rectangle) throw new Error("Crop geometry did not render");
    Object.defineProperty(surface, "getBoundingClientRect", {
      configurable: true,
      value: () => ({ left: 0, top: 0, width: 100, height: 75 }),
    });
    Object.assign(surface, {
      setPointerCapture: vi.fn(),
      hasPointerCapture: vi.fn(() => true),
      releasePointerCapture: vi.fn(),
    });
    const initialCorner = screen.getAllByRole("button", {
      name: "Resize crop from the top left edge",
    })[0]!;
    await fireEvent.pointerDown(initialCorner, {
      pointerId: 7,
      clientX: 0,
      clientY: 0,
      pointerType: "touch",
    });
    await fireEvent.pointerMove(surface, {
      pointerId: 7,
      clientX: 10,
      clientY: 10,
      pointerType: "touch",
    });
    expect(rectangle.getAttribute("style")).toContain("left: 10%");
    expect(rectangle.getAttribute("style")).toContain("top: 13.333333%");
    await fireEvent.pointerUp(surface, { pointerId: 7, pointerType: "touch" });
    await fireEvent.input(
      screen.getAllByRole("slider", { name: "Left edge crop percentage" })[0]!,
      {
        target: { value: "0" },
      },
    );
    await fireEvent.input(
      screen.getAllByRole("slider", { name: "Top edge crop percentage" })[0]!,
      {
        target: { value: "0" },
      },
    );
    await fireEvent.pointerDown(rectangle, {
      pointerId: 1,
      clientX: 10,
      clientY: 15,
    });
    await fireEvent.pointerMove(surface, {
      pointerId: 1,
      clientX: 30,
      clientY: 30,
    });
    expect(rectangle.getAttribute("style")).toContain("left: 20%");
    expect(rectangle.getAttribute("style")).toContain("top: 20%");
    const afterOwnerMove = rectangle.getAttribute("style");
    await fireEvent.pointerDown(rectangle, {
      pointerId: 2,
      clientX: 80,
      clientY: 50,
    });
    await fireEvent.pointerMove(surface, {
      pointerId: 2,
      clientX: 80,
      clientY: 50,
    });
    await fireEvent.pointerUp(surface, { pointerId: 2 });
    expect(rectangle.getAttribute("style")).toBe(afterOwnerMove);
    await fireEvent.pointerMove(surface, {
      pointerId: 1,
      clientX: 40,
      clientY: 40,
    });
    expect(rectangle.getAttribute("style")).toContain("left: 30%");

    await fireEvent.click(
      screen.getByRole("button", { name: "Use original photo 1 for result 1" }),
    );
    expect(screen.queryByText(/Representative crop/)).toBeNull();
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );
    await waitFor(() => {
      const call = apiMock.mock.calls.find(
        ([path]) => path === "/nodes/source/split",
      );
      expect(call?.[1]?.json.parts[0]).toEqual(
        expect.objectContaining({ representative_media_id: "shared-image" }),
      );
      expect(call?.[1]?.json.parts[0].crop).toBeUndefined();
    });
  });

  it("keeps cropping unavailable when the selected original cannot load", async () => {
    render(SplitEditor, { source, activeKinds: [kind] });
    const cropSelect = screen.getAllByRole("combobox", {
      name: "Crop source photo",
    })[0]!;
    await fireEvent.change(cropSelect, { target: { value: "shared-image" } });
    const preview = document.querySelector(".crop-source-preview img");
    if (!preview) throw new Error("Crop source image did not render");
    await fireEvent.error(preview);

    expect(
      await screen.findByText(/could not be loaded for cropping/),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Crop this original" }),
    ).toBeNull();
  });
  it("refreshes prop-backed evidence and callbacks without replacing a pinned retry draft", async () => {
    let attempts = 0;
    const oldSuccess = vi.fn();
    const newSuccess = vi.fn();
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/nodes/source") return source;
      if (path === "/nodes/source/split") {
        attempts += 1;
        if (attempts === 1) throw new Error("Connection lost");
        return {
          event_id: "event-1",
          operation_id: "operation-1",
          event_type: "split",
          source_node_ids: ["source"],
          result_node_ids: ["result-1", "result-2"],
          target_node_id: null,
        };
      }
      throw new Error(`Unexpected request ${path}`);
    });
    const editor = render(SplitEditor, {
      source,
      activeKinds: [kind],
      onsuccess: oldSuccess,
    });
    await fireEvent.input(
      screen.getAllByRole("textbox", { name: "Name" })[0]!,
      { target: { value: "Retained draft" } },
    );
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );
    await screen.findByText(/Connection lost/);
    await editor.rerender({
      source: { ...sourceWithAdditionalImage(), version: source.version + 1 },
      activeKinds: [kind],
      onsuccess: newSuccess,
    });
    expect(
      screen.getByRole("button", { name: "Use original photo 2 for result 1" }),
    ).toBeTruthy();
    expect(
      (screen.getAllByRole("textbox", { name: "Name" })[0] as HTMLInputElement)
        .value,
    ).toBe("Retained draft");
    await fireEvent.click(
      screen.getByRole("button", { name: "Confirm 2 results" }),
    );
    await waitFor(() => expect(newSuccess).toHaveBeenCalledTimes(1));
    const writes = apiMock.mock.calls.filter(
      ([path]) => path === "/nodes/source/split",
    );
    expect(writes[1]?.[1]).toEqual(writes[0]?.[1]);
    expect(writes[1]?.[1].json.expected_version).toBe(source.version);
    expect(
      apiMock.mock.calls.filter(([path]) => path === "/nodes/source"),
    ).toHaveLength(1);
    expect(oldSuccess).not.toHaveBeenCalled();
  });

  it("disconnects crop layout observers when a crop is removed and the editor is destroyed", async () => {
    const observers: Array<{
      observe: ReturnType<typeof vi.fn>;
      disconnect: ReturnType<typeof vi.fn>;
    }> = [];
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe = vi.fn();
        disconnect = vi.fn();
        constructor() {
          observers.push(this);
        }
      },
    );
    const editor = render(SplitEditor, { source, activeKinds: [kind] });
    await fireEvent.change(
      screen.getAllByRole("combobox", { name: "Crop source photo" })[0]!,
      { target: { value: "shared-image" } },
    );
    const preview = document.querySelector(".crop-source-preview img");
    if (!preview) throw new Error("Crop preview missing");
    await fireEvent.load(preview);
    await fireEvent.click(
      screen.getAllByRole("button", { name: "Crop this original" })[0]!,
    );
    expect(observers).toHaveLength(1);
    expect(observers[0]?.observe).toHaveBeenCalledTimes(1);
    await fireEvent.click(screen.getByRole("button", { name: "Use no crop" }));
    expect(observers[0]?.disconnect).toHaveBeenCalledTimes(1);
    await fireEvent.click(
      screen.getAllByRole("button", { name: "Crop this original" })[0]!,
    );
    expect(observers).toHaveLength(2);
    await editor.unmount();
    expect(observers[1]?.disconnect).toHaveBeenCalledTimes(1);
    expect(observers[0]?.disconnect).toHaveBeenCalledTimes(1);
  });
});
