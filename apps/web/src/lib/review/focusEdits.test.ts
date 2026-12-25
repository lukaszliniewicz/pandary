// @vitest-environment jsdom

import { describe, expect, it, vi } from "vitest";
import type { FocusReviewSlide, NodeDetail } from "$lib/api/types";
import { createFocusEdits } from "./focusEdits.svelte";

function focusSlide(
  id: string,
  overrides: Partial<FocusReviewSlide> = {},
): FocusReviewSlide {
  return {
    slide_id: `node-${id}:observation-${id}`,
    node_id: `node-${id}`,
    observation_id: `observation-${id}`,
    fifo_at: "2026-08-12T10:00:00Z",
    observed_at: "2026-08-12T10:00:00Z",
    received_at: "2026-08-12T10:00:01Z",
    node_version: 1,
    node_state: "captured",
    node_kind: "item",
    node_title: `Unclassified photo ${id}`,
    node_description: "A bounded current description",
    node_description_truncated: false,
    node_properties: { colour: "purple" },
    node_properties_truncated: false,
    parent_id: null,
    representative_media_id: `media-${id}`,
    raw_user_text: "The original captured note",
    raw_user_text_truncated: false,
    barcode_value: null,
    media: [
      {
        media_asset_id: `media-${id}`,
        mime_type: "image/jpeg",
        byte_size: 1234,
        width: 4000,
        height: 3000,
        role: "original",
        position: 0,
        content_url: `/api/v1/media/assets/media-${id}`,
      },
    ],
    available_media_count: 1,
    available_media_truncated: false,
    processing_run: null,
    decomposition_proposal: null,
    manual_split_allowed: false,
    ...overrides,
  };
}

function nodeDetail(
  id: string,
  overrides: Partial<NodeDetail> = {},
): NodeDetail {
  return {
    id: `node-${id}`,
    parent_id: null,
    kind: {
      id: "kind-item",
      key: "item",
      display_name: "Item",
      icon: null,
      suggests_children: false,
      label_by_default: false,
      usually_portable: true,
      is_structural: false,
    },
    provisional_name: `Unclassified photo ${id}`,
    description: "A bounded current description",
    record_state: "captured",
    version: 1,
    properties: {},
    representative_media_id: null,
    representative_media_source: null,
    crop_derivative_status: null,
    breadcrumb: [],
    direct_child_count: 0,
    observations: [],
    attributes: [],
    taxons: [],
    tags: [],
    field_values: [],
    transcript_history_count: 0,
    transcript_history_truncated: false,
    transcript_history: [],
    labels: [],
    book: null,
    lineage_events: [],
    created_at: "2026-08-12T10:00:00Z",
    updated_at: "2026-08-12T10:00:00Z",
    archived_at: null,
    ...overrides,
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

function ownerFor(request: (path: string) => Promise<NodeDetail>) {
  const merged = vi.fn();
  const unavailable = vi.fn(async () => undefined);
  return {
    merged,
    unavailable,
    edits: createFocusEdits({
      request,
      isUnavailable: (slide, detail) => detail.id !== slide.node_id,
      errorIsUnavailable: () => true,
      onUnavailable: unavailable,
      onDetailMerged: merged,
    }),
  };
}

describe("Focus edit detail ownership", () => {
  it("coalesces an ordinary read and ignores its late error after forced refresh", async () => {
    const old = deferred<NodeDetail>();
    const fresh = deferred<NodeDetail>();
    const request = vi
      .fn()
      .mockReturnValueOnce(old.promise)
      .mockReturnValueOnce(fresh.promise);
    const { edits, merged, unavailable } = ownerFor(request);
    const slide = focusSlide("one");
    const original = edits.loadFocusNodeDetail(slide);
    const coalesced = edits.loadFocusNodeDetail(slide);
    const forced = edits.loadFocusNodeDetail(slide, true);
    expect(request).toHaveBeenCalledTimes(2);
    expect(request).toHaveBeenNthCalledWith(1, "/nodes/node-one");
    fresh.resolve(nodeDetail("one", { version: 4 }));
    expect((await forced)?.version).toBe(4);
    old.reject(new Error("Obsolete detail is unavailable"));
    expect(await original).toBeNull();
    expect(await coalesced).toBeNull();
    expect(edits.nodeDetails[slide.slide_id]?.version).toBe(4);
    expect(edits.detailLoadingKey).toBeNull();
    expect(edits.focusEditorError(slide)).toBe("");
    expect(unavailable).not.toHaveBeenCalled();
    expect(merged).toHaveBeenCalledTimes(1);
  });

  it("keeps forced-refresh loading owned by the new read when the old read finishes first", async () => {
    const old = deferred<NodeDetail>();
    const fresh = deferred<NodeDetail>();
    const request = vi
      .fn()
      .mockReturnValueOnce(old.promise)
      .mockReturnValueOnce(fresh.promise);
    const { edits, merged } = ownerFor(request);
    const slide = focusSlide("one");
    const original = edits.loadFocusNodeDetail(slide);
    const forced = edits.loadFocusNodeDetail(slide, true);
    old.resolve(nodeDetail("one", { version: 1 }));
    expect(await original).toBeNull();
    expect(edits.detailLoadingKey).toBe(slide.slide_id);
    expect(edits.nodeDetails[slide.slide_id]).toBeUndefined();
    expect(merged).not.toHaveBeenCalled();
    fresh.resolve(nodeDetail("one", { version: 2 }));
    await forced;
    expect(edits.detailLoadingKey).toBeNull();
    expect(edits.nodeDetails[slide.slide_id]?.version).toBe(2);
  });

  it("does not replace a successful mutation detail with an older pending GET", async () => {
    const old = deferred<NodeDetail>();
    const { edits, merged } = ownerFor(vi.fn(() => old.promise));
    const slide = focusSlide("one");
    const pending = edits.loadFocusNodeDetail(slide);
    edits.mergeFocusNodeDetail(
      slide.slide_id,
      nodeDetail("one", { version: 8, provisional_name: "Accepted title" }),
    );
    old.resolve(nodeDetail("one", { version: 7 }));
    expect(await pending).toBeNull();
    expect(edits.nodeDetails[slide.slide_id]).toMatchObject({
      version: 8,
      provisional_name: "Accepted title",
    });
    expect(merged).toHaveBeenCalledTimes(1);
  });

  it("does not revive discarded source state or affect another owner with the same slide ID", async () => {
    const old = deferred<NodeDetail>();
    const slide = focusSlide("one");
    const { edits, merged } = ownerFor(vi.fn(() => old.promise));
    edits.ensureFocusDraft(slide, nodeDetail("one"));
    edits.updateFocusDraft(slide.slide_id, { title: "Source draft" });
    edits.setFocusEditorSuccess(slide.slide_id, "Source saved");
    const pending = edits.loadFocusNodeDetail(slide, true);
    edits.discardSlide(slide.slide_id);
    const next = ownerFor(vi.fn(async () => nodeDetail("one", { version: 9 })));
    await next.edits.loadFocusNodeDetail(slide);
    old.resolve(nodeDetail("one", { version: 1 }));
    expect(await pending).toBeNull();
    expect(edits.nodeDetails[slide.slide_id]).toBeUndefined();
    expect(edits.focusDraft(slide)).toBeNull();
    expect(edits.focusEditorSuccess(slide)).toBe("");
    expect(merged).not.toHaveBeenCalled();
    expect(next.edits.nodeDetails[slide.slide_id]?.version).toBe(9);
  });

  it("disposes late reads and prevents a scheduled or new mutation from starting", async () => {
    const late = deferred<NodeDetail>();
    const slide = focusSlide("one");
    const { edits, merged, unavailable } = ownerFor(vi.fn(() => late.promise));
    edits.ensureFocusDraft(slide, nodeDetail("one"));
    const reading = edits.loadFocusNodeDetail(slide);
    const mutation = vi.fn(async () => "sent");
    const scheduled = edits.runFocusMutation(slide, mutation);
    edits.dispose();
    expect(await scheduled).toBeNull();
    expect(await edits.runFocusMutation(slide, mutation)).toBeNull();
    late.reject(new Error("Late unavailable response"));
    expect(await reading).toBeNull();
    edits.setFocusEditorError(slide.slide_id, "Old error");
    edits.rememberFocusMetadataRetry(slide.slide_id, {
      kind: "add-tag",
      tagName: "old",
    });
    expect(edits.ensureFocusDraft(slide, nodeDetail("one"))).toBeNull();
    expect(edits.focusDraft(slide)).toBeNull();
    expect(edits.focusEditorError(slide)).toBe("");
    expect(edits.metadataRetryActions).toEqual({});
    expect(edits.detailLoadingKey).toBeNull();
    expect(mutation).not.toHaveBeenCalled();
    expect(merged).not.toHaveBeenCalled();
    expect(unavailable).not.toHaveBeenCalled();
  });
});
