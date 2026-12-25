import type { NodeDetail, NodeKind } from "$lib/api/types";
import { t } from "$lib/i18n";

export const MIN_SPLIT_PARTS = 2;
export const MAX_SPLIT_PARTS = 50;
const MAX_SPLIT_QUANTITY = 1_000_000;
export const SPLIT_CROP_COORDINATE_SPACE = "normalized_orientation_v1";
/** Matches the API's canonical crop-decimal limit. */
export const SPLIT_CROP_PRECISION = 100_000_000;
/** A crop smaller than 2% in either direction is not useful in the review UI. */
export const MIN_SPLIT_CROP_SIZE = 0.02;

export interface SplitCropRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface SplitPartCrop {
  source_media_id: string;
  rect: SplitCropRect;
  coordinate_space: typeof SPLIT_CROP_COORDINATE_SPACE;
}

/** Only server-advertised, original image evidence is eligible for a crop. */
interface SplitCropMedia {
  id: string;
  mimeType: string;
  width: number | null;
  height: number | null;
}

/** Fractional bounds of a contained image inside an arbitrary surface. */
export interface SplitCropContentRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface SplitPartDraft {
  /** A durable client UUID for this result node, independent of retry attempts. */
  id: string;
  proposalPosition: number | null;
  name: string;
  description: string;
  kindKey: string;
  quantity: string;
  representativeMediaId: string;
  crop: SplitPartCrop | null;
  /**
   * A proposal-specific evidence boundary. `null` denotes a manual split,
   * where every source image remains available; an empty array denies media
   * selection for this particular proposed result.
   */
  allowedImageMediaIds: string[] | null;
}

export interface SplitPartSeed {
  proposalPosition?: number | null;
  name?: string | null;
  description?: string | null;
  kindKey?: string | null;
  quantity?: number | string | null;
  representativeMediaId?: string | null;
  crop?: SplitPartCrop | null;
  allowedImageMediaIds?: readonly string[] | null;
}

interface SplitRequestPart {
  id: string;
  provisional_name: string;
  description: string | null;
  kind_key: string;
  quantity?: number;
  representative_media_id: string | null;
  crop?: SplitPartCrop;
  proposal_position?: number;
}

export interface NodeSplitRequestBody {
  operation_id: string;
  expected_version: number;
  inherit_source_facts: boolean;
  parts: SplitRequestPart[];
  note: string | null;
  proposal_id?: string;
}

export interface SplitDraftValidationOptions {
  activeKinds: NodeKind[];
  conservedQuantity?: number | null;
  cropMedia?: readonly SplitCropMedia[];
}

export interface SplitRequestBuildOptions extends SplitDraftValidationOptions {
  operationId: string;
  expectedVersion: number;
  inheritSourceFacts: boolean;
  note?: string | null;
  proposalId?: string | null;
}

export function newSplitPartDraft(
  id: string,
  source: Pick<NodeDetail, "provisional_name" | "kind">,
  position: number,
  seed: SplitPartSeed = {},
): SplitPartDraft {
  const sourceName =
    source.provisional_name?.trim() || source.kind.display_name;
  const allowedImageMediaIds =
    seed.allowedImageMediaIds === undefined ||
    seed.allowedImageMediaIds === null
      ? null
      : [...new Set(seed.allowedImageMediaIds)].sort();
  return {
    id,
    proposalPosition: seed.proposalPosition ?? null,
    name: seed.name?.trim() || `${sourceName} · ${position + 1}`,
    description: seed.description ?? "",
    kindKey: seed.kindKey || source.kind.key,
    quantity:
      seed.quantity === null || seed.quantity === undefined
        ? ""
        : String(seed.quantity),
    representativeMediaId: seed.crop ? "" : (seed.representativeMediaId ?? ""),
    crop: seed.crop ?? null,
    allowedImageMediaIds,
  };
}

export function splitPartAllowsImageMedia(
  part: Pick<SplitPartDraft, "allowedImageMediaIds">,
  mediaId: string,
): boolean {
  return (
    part.allowedImageMediaIds === null ||
    part.allowedImageMediaIds.includes(mediaId)
  );
}

function cropPrecision(value: number): number {
  return Math.round(value * SPLIT_CROP_PRECISION) / SPLIT_CROP_PRECISION;
}

function boundedCropValue(
  value: number,
  minimum: number,
  maximum: number,
): number {
  return Math.min(maximum, Math.max(minimum, cropPrecision(value)));
}

/**
 * Produces the only crop form emitted by the editor. It stays normalized to the
 * rendered source image's oriented pixel bounds; browser display size never
 * leaks into persisted coordinates.
 */
export function canonicalSplitCropRect(rect: SplitCropRect): SplitCropRect {
  const width = boundedCropValue(rect.width, MIN_SPLIT_CROP_SIZE, 1);
  const height = boundedCropValue(rect.height, MIN_SPLIT_CROP_SIZE, 1);
  return {
    x: boundedCropValue(rect.x, 0, 1 - width),
    y: boundedCropValue(rect.y, 0, 1 - height),
    width,
    height,
  };
}

/**
 * Maps an object-fit: contain image to its painted bounds. The crop overlay and
 * pointer normalization share this helper so a max-height or narrow viewport
 * cannot accidentally include letterbox pixels in persisted coordinates.
 */
export function splitCropContentRect(
  surfaceWidth: number,
  surfaceHeight: number,
  imageWidth: number,
  imageHeight: number,
): SplitCropContentRect {
  if (
    !Number.isFinite(surfaceWidth) ||
    !Number.isFinite(surfaceHeight) ||
    !Number.isFinite(imageWidth) ||
    !Number.isFinite(imageHeight) ||
    surfaceWidth <= 0 ||
    surfaceHeight <= 0 ||
    imageWidth <= 0 ||
    imageHeight <= 0
  ) {
    return { x: 0, y: 0, width: 1, height: 1 };
  }
  const scale = Math.min(
    surfaceWidth / imageWidth,
    surfaceHeight / imageHeight,
  );
  const width = (imageWidth * scale) / surfaceWidth;
  const height = (imageHeight * scale) / surfaceHeight;
  return {
    x: (1 - width) / 2,
    y: (1 - height) / 2,
    width,
    height,
  };
}

export function splitCropNormalizedPoint(
  surfaceWidth: number,
  surfaceHeight: number,
  imageWidth: number,
  imageHeight: number,
  offsetX: number,
  offsetY: number,
): { x: number; y: number } {
  const content = splitCropContentRect(
    surfaceWidth,
    surfaceHeight,
    imageWidth,
    imageHeight,
  );
  return {
    x: Math.min(
      1,
      Math.max(0, offsetX / surfaceWidth - content.x) / content.width,
    ),
    y: Math.min(
      1,
      Math.max(0, offsetY / surfaceHeight - content.y) / content.height,
    ),
  };
}

export function fullSplitCrop(sourceMediaId: string): SplitPartCrop {
  return {
    source_media_id: sourceMediaId,
    rect: { x: 0, y: 0, width: 1, height: 1 },
    coordinate_space: SPLIT_CROP_COORDINATE_SPACE,
  };
}

function isCanonicalNumber(value: number): boolean {
  return Number.isFinite(value) && cropPrecision(value) === value;
}

export function isCanonicalSplitCropRect(rect: SplitCropRect): boolean {
  if (
    !isCanonicalNumber(rect.x) ||
    !isCanonicalNumber(rect.y) ||
    !isCanonicalNumber(rect.width) ||
    !isCanonicalNumber(rect.height)
  ) {
    return false;
  }
  return (
    rect.x >= 0 &&
    rect.y >= 0 &&
    rect.width >= MIN_SPLIT_CROP_SIZE &&
    rect.height >= MIN_SPLIT_CROP_SIZE &&
    rect.width <= 1 &&
    rect.height <= 1 &&
    rect.x + rect.width <= 1 &&
    rect.y + rect.height <= 1
  );
}

function isTrustedCropMedia(media: SplitCropMedia | undefined): boolean {
  return Boolean(
    media &&
    media.mimeType.startsWith("image/") &&
    Number.isInteger(media.width) &&
    (media.width ?? 0) > 0 &&
    Number.isInteger(media.height) &&
    (media.height ?? 0) > 0,
  );
}

function validateSplitPartCrop(
  crop: SplitPartCrop,
  cropMedia: readonly SplitCropMedia[] | undefined,
  allowedImageMediaIds: readonly string[] | null = null,
): string | null {
  if (crop.coordinate_space !== SPLIT_CROP_COORDINATE_SPACE) {
    return t(
      "Crop coordinates must use the normalized image coordinate space.",
    );
  }
  if (!crop.source_media_id)
    return t("Choose an original image for every crop.");
  if (
    allowedImageMediaIds !== null &&
    !allowedImageMediaIds.includes(crop.source_media_id)
  ) {
    return t(
      "This proposed result can only use its assigned original image evidence.",
    );
  }
  if (
    !isTrustedCropMedia(
      cropMedia?.find((media) => media.id === crop.source_media_id),
    )
  ) {
    return t("Crop source images need trusted pixel dimensions.");
  }
  if (!isCanonicalSplitCropRect(crop.rect)) {
    return t("Crop bounds must stay within the original image.");
  }
  return null;
}

export function splitEligibility(node: NodeDetail): string | null {
  if (node.archived_at || node.record_state === "archived") {
    return t("Historical records cannot be split again.");
  }
  if (node.record_state === "deleted") {
    return t("Deleted records cannot be split.");
  }
  if (node.direct_child_count > 0) {
    return t("Move this container’s contents before splitting it.");
  }
  return null;
}

export function semanticSplitDraftSignature(
  parts: SplitPartDraft[],
  options: Pick<
    SplitRequestBuildOptions,
    "inheritSourceFacts" | "note" | "proposalId" | "conservedQuantity"
  >,
): string {
  return JSON.stringify({
    proposalId: options.proposalId ?? null,
    inheritSourceFacts: options.inheritSourceFacts,
    note: options.note?.trim() || null,
    conservedQuantity: options.conservedQuantity ?? null,
    parts: parts.map((part) => ({
      id: part.id,
      proposalPosition: part.proposalPosition,
      name: part.name.trim(),
      description: part.description.trim() || null,
      kindKey: part.kindKey,
      quantity: part.quantity.trim() || null,
      representativeMediaId: part.representativeMediaId || null,
      crop: part.crop,
      ...(part.allowedImageMediaIds === null
        ? {}
        : { allowedImageMediaIds: part.allowedImageMediaIds }),
    })),
  });
}

export function validateSplitDraft(
  parts: SplitPartDraft[],
  { activeKinds, conservedQuantity, cropMedia }: SplitDraftValidationOptions,
): string | null {
  if (parts.length < MIN_SPLIT_PARTS || parts.length > MAX_SPLIT_PARTS) {
    return t("Choose between {minParts} and {maxParts} resulting records.", {
      minParts: MIN_SPLIT_PARTS,
      maxParts: MAX_SPLIT_PARTS,
    });
  }
  if (!activeKinds.length) return t("Active record kinds are still loading.");

  const activeKindKeys = new Set(activeKinds.map((kind) => kind.key));
  let quantityTotal = 0;
  for (const part of parts) {
    if (!part.name.trim()) return t("Every resulting record needs a name.");
    if (!activeKindKeys.has(part.kindKey)) {
      return t("Choose an active record kind for every result.");
    }
    if (part.crop && part.representativeMediaId) {
      return t(
        "Choose either an original representative photo or a crop, not both.",
      );
    }
    if (
      part.representativeMediaId &&
      !splitPartAllowsImageMedia(part, part.representativeMediaId)
    ) {
      return t(
        "This proposed result can only use its assigned original image evidence.",
      );
    }
    if (part.crop) {
      const cropValidation = validateSplitPartCrop(
        part.crop,
        cropMedia,
        part.allowedImageMediaIds,
      );
      if (cropValidation) return cropValidation;
    }
    const rawQuantity = part.quantity.trim();
    if (!rawQuantity) {
      if (conservedQuantity !== undefined && conservedQuantity !== null) {
        return t(
          "Every result needs a quantity when conserving {conservedQuantity, plural, one {# unit} other {# units}}.",
          { conservedQuantity },
        );
      }
      continue;
    }
    const quantity = Number(rawQuantity);
    if (
      !Number.isInteger(quantity) ||
      quantity < 1 ||
      quantity > MAX_SPLIT_QUANTITY
    ) {
      return t("Quantities must be positive whole numbers.");
    }
    quantityTotal += quantity;
  }
  if (
    conservedQuantity !== undefined &&
    conservedQuantity !== null &&
    quantityTotal !== conservedQuantity
  ) {
    return t("Part quantities must total {conservedQuantity}.", {
      conservedQuantity,
    });
  }
  return null;
}

export function buildNodeSplitRequest(
  parts: SplitPartDraft[],
  options: SplitRequestBuildOptions,
): NodeSplitRequestBody {
  const validation = validateSplitDraft(parts, options);
  if (validation) throw new Error(validation);

  return {
    operation_id: options.operationId,
    expected_version: options.expectedVersion,
    ...(options.proposalId ? { proposal_id: options.proposalId } : {}),
    inherit_source_facts: options.inheritSourceFacts,
    parts: parts.map((part) => {
      const quantity = part.quantity.trim();
      return {
        id: part.id,
        ...(options.proposalId && part.proposalPosition !== null
          ? { proposal_position: part.proposalPosition }
          : {}),
        provisional_name: part.name.trim(),
        description: part.description.trim() || null,
        kind_key: part.kindKey,
        ...(quantity ? { quantity: Number(quantity) } : {}),
        representative_media_id: part.crop
          ? null
          : part.representativeMediaId || null,
        ...(part.crop ? { crop: part.crop } : {}),
      };
    }),
    note: options.note?.trim() || null,
  };
}
