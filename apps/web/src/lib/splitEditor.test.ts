import { describe, expect, it } from "vitest";

import type { NodeDetail, NodeKind } from "$lib/api/types";
import {
  buildNodeSplitRequest,
  canonicalSplitCropRect,
  fullSplitCrop,
  isCanonicalSplitCropRect,
  newSplitPartDraft,
  semanticSplitDraftSignature,
  splitCropContentRect,
  splitCropNormalizedPoint,
  splitPartAllowsImageMedia,
  splitEligibility,
  validateSplitDraft,
} from "./splitEditor";

const itemKind: NodeKind = {
  id: "kind-item",
  key: "item",
  display_name: "Item",
  icon: null,
  suggests_children: false,
  label_by_default: false,
  usually_portable: true,
  is_structural: false,
};

const source = {
  provisional_name: "Mixed drawer",
  kind: itemKind,
} satisfies Pick<NodeDetail, "provisional_name" | "kind">;

function detail(overrides: Partial<NodeDetail> = {}): NodeDetail {
  return {
    id: "source-node",
    parent_id: null,
    kind: itemKind,
    provisional_name: "Mixed drawer",
    description: null,
    record_state: "ready",
    version: 4,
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
    created_at: "2026-08-14T00:00:00Z",
    updated_at: "2026-08-14T00:00:00Z",
    archived_at: null,
    ...overrides,
  };
}

describe("split editor request builder", () => {
  it("keeps result IDs stable while a semantic edit changes the retry signature", () => {
    const first = newSplitPartDraft("result-1", source, 0);
    const second = newSplitPartDraft("result-2", source, 1);
    const before = semanticSplitDraftSignature([first, second], {
      inheritSourceFacts: true,
    });
    second.name = "Wrench";
    const after = semanticSplitDraftSignature([first, second], {
      inheritSourceFacts: true,
    });

    expect(second.id).toBe("result-2");
    expect(after).not.toBe(before);
  });

  it("builds one replay-safe request with optional quantities and original evidence", () => {
    const parts = [
      newSplitPartDraft("result-1", source, 0, {
        name: "Wrench",
        representativeMediaId: "image-1",
      }),
      newSplitPartDraft("result-2", source, 1, {
        name: "Tape measure",
        description: "Metric",
        quantity: 2,
      }),
    ];

    expect(
      buildNodeSplitRequest(parts, {
        operationId: "operation-1",
        expectedVersion: 4,
        inheritSourceFacts: true,
        activeKinds: [itemKind],
        note: "Manual review split",
      }),
    ).toEqual({
      operation_id: "operation-1",
      expected_version: 4,
      inherit_source_facts: true,
      note: "Manual review split",
      parts: [
        {
          id: "result-1",
          provisional_name: "Wrench",
          description: null,
          kind_key: "item",
          representative_media_id: "image-1",
        },
        {
          id: "result-2",
          provisional_name: "Tape measure",
          description: "Metric",
          kind_key: "item",
          quantity: 2,
          representative_media_id: null,
        },
      ],
    });
  });

  it("serializes a canonical crop instead of an unchanged representative photo", () => {
    const crop = fullSplitCrop("image-1");
    crop.rect = canonicalSplitCropRect({
      x: 0.10000001,
      y: 0.2,
      width: 0.50000009,
      height: 0.6,
    });
    const parts = [
      newSplitPartDraft("result-1", source, 0, {
        name: "Wrench",
        representativeMediaId: "image-1",
        crop,
      }),
      newSplitPartDraft("result-2", source, 1, { name: "Tape measure" }),
    ];

    expect(isCanonicalSplitCropRect(crop.rect)).toBe(true);
    const before = semanticSplitDraftSignature(parts, {
      inheritSourceFacts: false,
    });
    parts[0]!.crop = {
      ...crop,
      rect: { ...crop.rect, x: 0.2 },
    };
    const after = semanticSplitDraftSignature(parts, {
      inheritSourceFacts: false,
    });
    expect(after).not.toBe(before);
    parts[0]!.crop = crop;
    expect(
      buildNodeSplitRequest(parts, {
        operationId: "operation-1",
        expectedVersion: 4,
        inheritSourceFacts: false,
        activeKinds: [itemKind],
        cropMedia: [
          { id: "image-1", mimeType: "image/jpeg", width: 4000, height: 3000 },
        ],
      }).parts[0],
    ).toEqual({
      id: "result-1",
      provisional_name: "Wrench",
      description: null,
      kind_key: "item",
      representative_media_id: null,
      crop,
    });
  });

  it("keeps proposal evidence boundaries in signatures and rejects unrelated sources, while manual splits stay unrestricted", () => {
    const proposalPart = newSplitPartDraft("result-1", source, 0, {
      name: "Assigned result",
      allowedImageMediaIds: ["image-assigned", "image-assigned"],
      representativeMediaId: "image-assigned",
    });
    const manualPart = newSplitPartDraft("result-2", source, 1, {
      name: "Manual result",
      representativeMediaId: "image-unassigned",
    });

    expect(proposalPart.allowedImageMediaIds).toEqual(["image-assigned"]);
    expect(splitPartAllowsImageMedia(proposalPart, "image-unassigned")).toBe(
      false,
    );
    expect(splitPartAllowsImageMedia(manualPart, "image-unassigned")).toBe(
      true,
    );
    expect(
      semanticSplitDraftSignature([proposalPart, manualPart], {
        inheritSourceFacts: false,
        proposalId: "proposal-1",
      }),
    ).toContain('"allowedImageMediaIds":["image-assigned"]');

    proposalPart.representativeMediaId = "image-unassigned";
    expect(
      validateSplitDraft([proposalPart, manualPart], {
        activeKinds: [itemKind],
        cropMedia: [
          {
            id: "image-assigned",
            mimeType: "image/jpeg",
            width: 40,
            height: 30,
          },
          {
            id: "image-unassigned",
            mimeType: "image/jpeg",
            width: 40,
            height: 30,
          },
        ],
      }),
    ).toMatch(/assigned original image evidence/);

    proposalPart.representativeMediaId = "";
    proposalPart.crop = fullSplitCrop("image-unassigned");
    expect(
      validateSplitDraft([proposalPart, manualPart], {
        activeKinds: [itemKind],
        cropMedia: [
          {
            id: "image-assigned",
            mimeType: "image/jpeg",
            width: 40,
            height: 30,
          },
          {
            id: "image-unassigned",
            mimeType: "image/jpeg",
            width: 40,
            height: 30,
          },
        ],
      }),
    ).toMatch(/assigned original image evidence/);

    manualPart.crop = fullSplitCrop("image-unassigned");
    manualPart.representativeMediaId = "";
    proposalPart.crop = fullSplitCrop("image-assigned");
    expect(
      validateSplitDraft([proposalPart, manualPart], {
        activeKinds: [itemKind],
        cropMedia: [
          {
            id: "image-assigned",
            mimeType: "image/jpeg",
            width: 40,
            height: 30,
          },
          {
            id: "image-unassigned",
            mimeType: "image/jpeg",
            width: 40,
            height: 30,
          },
        ],
      }),
    ).toBeNull();
  });

  it("maps contained portrait-image pointers to the painted image instead of letterbox margins", () => {
    expect(splitCropContentRect(400, 200, 1000, 2000)).toEqual({
      x: 0.375,
      y: 0,
      width: 0.25,
      height: 1,
    });
    expect(splitCropNormalizedPoint(400, 200, 1000, 2000, 150, 0)).toEqual({
      x: 0,
      y: 0,
    });
    expect(splitCropNormalizedPoint(400, 200, 1000, 2000, 250, 200)).toEqual({
      x: 1,
      y: 1,
    });
    expect(splitCropNormalizedPoint(400, 200, 1000, 2000, 0, 100)).toEqual({
      x: 0,
      y: 0.5,
    });
  });

  it("fails closed for an invalid crop source, dimensions, coordinate space, or bounds", () => {
    const invalidCrop = fullSplitCrop("missing-image");
    invalidCrop.rect.width = 0.001;
    const parts = [
      newSplitPartDraft("result-1", source, 0, {
        name: "One",
        crop: invalidCrop,
      }),
      newSplitPartDraft("result-2", source, 1, { name: "Two" }),
    ];
    expect(
      validateSplitDraft(parts, {
        activeKinds: [itemKind],
        cropMedia: [
          { id: "image-1", mimeType: "image/jpeg", width: null, height: null },
        ],
      }),
    ).toMatch(/trusted pixel dimensions/);

    parts[0]!.crop = {
      ...fullSplitCrop("image-1"),
      coordinate_space: "other_space" as "normalized_orientation_v1",
    };
    expect(
      validateSplitDraft(parts, {
        activeKinds: [itemKind],
        cropMedia: [
          { id: "image-1", mimeType: "image/jpeg", width: 4000, height: 3000 },
        ],
      }),
    ).toMatch(/normalized image coordinate space/);
  });

  it("requires a conserved quantity only when the caller asks for it", () => {
    const parts = [
      newSplitPartDraft("result-1", source, 0, { quantity: 1 }),
      newSplitPartDraft("result-2", source, 1, { quantity: 1 }),
    ];

    expect(validateSplitDraft(parts, { activeKinds: [itemKind] })).toBeNull();
    expect(
      validateSplitDraft(parts, {
        activeKinds: [itemKind],
        conservedQuantity: 3,
      }),
    ).toBe("Part quantities must total 3.");
  });

  it("blocks historical and container sources before transport", () => {
    expect(
      splitEligibility(detail({ archived_at: "2026-08-14T00:00:00Z" })),
    ).toMatch(/Historical/);
    expect(splitEligibility(detail({ direct_child_count: 2 }))).toMatch(
      /Move this container/,
    );
    expect(splitEligibility(detail())).toBeNull();
  });
});
