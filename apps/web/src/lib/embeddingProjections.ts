import type { EmbeddingModelRevision, ModelEndpoint } from "$lib/api/types";
import { t } from "$lib/i18n";

export interface EmbeddingDraft {
  stableKey: string;
  endpointId: string;
  modality: EmbeddingModelRevision["modality"];
  dimensions: number | undefined;
  normalized: boolean;
  distanceMetric: EmbeddingModelRevision["distance_metric"];
  licenseName: string;
}
export function usableEmbeddingEndpoints(
  endpoints: readonly ModelEndpoint[],
): ModelEndpoint[] {
  return endpoints.filter(
    (endpoint) =>
      endpoint.lifecycle_state === "active" &&
      ["openai_embeddings", "vertex_predict", "vertex_embed_content"].includes(
        endpoint.api_dialect,
      ),
  );
}
function capabilityEnabled(endpoint: ModelEndpoint, key: string): boolean {
  return endpoint.capabilities.some(
    (capability) =>
      capability.key === key && capability.effective_value === true,
  );
}
function positiveNumber(value: unknown): number | undefined {
  return typeof value === "number" && Number.isInteger(value) && value > 0
    ? value
    : undefined;
}
export function embeddingDraftFor(
  endpoint: ModelEndpoint | null = null,
): EmbeddingDraft {
  const defaults = endpoint?.default_parameters ?? {};
  const hasText = endpoint
    ? capabilityEnabled(endpoint, "embedding.text")
    : true;
  const hasImage = endpoint
    ? capabilityEnabled(endpoint, "embedding.image")
    : false;
  return {
    stableKey: "catalogue-search",
    endpointId: endpoint?.id ?? "",
    modality: hasText && hasImage ? "multimodal" : hasImage ? "image" : "text",
    dimensions:
      positiveNumber(defaults.output_dimensionality) ??
      positiveNumber(defaults.dimensions) ??
      positiveNumber(defaults.native_dimensions) ??
      768,
    normalized: true,
    distanceMetric: "cosine",
    licenseName: typeof defaults.license === "string" ? defaults.license : "",
  };
}
export function nextEmbeddingRevision(
  revisions: readonly EmbeddingModelRevision[],
  stableKey: string,
): number {
  return (
    Math.max(
      0,
      ...revisions
        .filter((revision) => revision.stable_key === stableKey.trim())
        .map((revision) => revision.revision),
    ) + 1
  );
}
export function embeddingProjectionPayload(
  draft: EmbeddingDraft,
  revisions: readonly EmbeddingModelRevision[],
  id: string,
) {
  return {
    id,
    stable_key: draft.stableKey.trim(),
    revision: nextEmbeddingRevision(revisions, draft.stableKey),
    endpoint_id: draft.endpointId,
    modality: draft.modality,
    dimensions: draft.dimensions,
    normalized: draft.normalized,
    distance_metric: draft.distanceMetric,
    license_metadata: draft.licenseName.trim()
      ? { license: draft.licenseName.trim() }
      : {},
  };
}

export function buildLabel(revision: EmbeddingModelRevision): string {
  const generation = revision.build_generation ?? revision.active_generation;
  switch (revision.build_status) {
    case "building":
      return generation === null
        ? t("Building")
        : t("Building generation {generation}", { generation });
    case "failed":
      return generation === null
        ? t("Failed")
        : t("Failed generation {generation}", { generation });
    case "serving":
      return generation === null
        ? t("Serving")
        : t("Serving generation {generation}", { generation });
    case "retired":
      return generation === null
        ? t("Retired")
        : t("Retired generation {generation}", { generation });
    case "superseded":
      return generation === null
        ? t("Superseded")
        : t("Superseded generation {generation}", { generation });
    default:
      return revision.active_generation === null
        ? t("Not indexed")
        : t("Serving generation {generation}", {
            generation: revision.active_generation,
          });
  }
}

export function buildProgress(revision: EmbeddingModelRevision): number {
  if (!revision.build_progress_known) return 0;
  if (revision.expected_nodes === 0)
    return revision.build_status === "serving" ? 100 : 0;
  return Math.min(
    100,
    Math.round((revision.completed_nodes / revision.expected_nodes) * 100),
  );
}

export function buildCountLabel(revision: EmbeddingModelRevision): string {
  if (!revision.build_progress_known)
    return t("Historical progress not recorded");
  if (revision.failed_nodes > 0)
    return t(
      "{completed} / {expected, plural, one {# item} other {# items}} complete · {failed} failed",
      {
        completed: revision.completed_nodes,
        expected: revision.expected_nodes,
        failed: revision.failed_nodes,
      },
    );
  return t(
    "{completed} / {expected, plural, one {# item} other {# items}} complete",
    {
      completed: revision.completed_nodes,
      expected: revision.expected_nodes,
    },
  );
}

export function actionLabel(revision: EmbeddingModelRevision): string {
  if (revision.lifecycle_state === "tested")
    return revision.build_status === "failed"
      ? t("Retry activation")
      : t("Activate");
  if (revision.build_status === "building") return t("Rebuild running");
  if (revision.build_status === "failed") return t("Start fresh rebuild");
  return t("Rebuild");
}
