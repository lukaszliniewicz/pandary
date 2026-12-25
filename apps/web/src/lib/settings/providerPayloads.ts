import type { ImagePolicyDescriptor, ModelEndpoint } from "$lib/api/types";
import { t } from "$lib/i18n";

export interface CapabilitySpec {
  key: string;
  display_name: string;
  category: string;
  value_type: "boolean" | "string_list" | "integer";
  description: string;
}

export type ProviderType =
  | "openai"
  | "anthropic"
  | "vertex"
  | "openrouter"
  | "opencode_go"
  | "lm_studio"
  | "llama_cpp"
  | "openai_compatible";
export type ApiDialect =
  | "openai_responses"
  | "openai_chat"
  | "anthropic_messages"
  | "vertex_generate_content"
  | "openai_embeddings"
  | "vertex_predict"
  | "vertex_embed_content";
export type EmbeddingProfile =
  | "custom"
  | "gemini_embedding_2"
  | "qwen3_vl_embedding_2b"
  | "qwen3_embedding_06b"
  | "qwen3_embedding_4b"
  | "qwen3_embedding_8b"
  | "siglip2_base";
export type StructuredOutputMode =
  "json_object" | "json_schema" | "prompt_only";

export const structuredOutputParameter = "pandary_structured_output_mode";
export const mediaPolicyParameter = "pandary_media_policy";
export const mediaPolicySchema = "pandary.media-policy.v1";
export type ImageIntent = ImagePolicyDescriptor["current_intent"];

export function isStructuredOutputMode(
  value: unknown,
): value is StructuredOutputMode {
  return ["json_object", "json_schema", "prompt_only"].includes(String(value));
}

function isImageIntent(value: unknown): value is ImageIntent {
  return (
    value === "native" ||
    value === "low" ||
    value === "balanced" ||
    value === "high"
  );
}

export function imagePolicyIntent(
  defaults: Record<string, unknown>,
  descriptor: ImagePolicyDescriptor,
): ImageIntent | null {
  const raw = defaults[mediaPolicyParameter];
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const policy = raw as Record<string, unknown>;
  const image = policy.image;
  if (
    policy.schema === mediaPolicySchema &&
    image &&
    typeof image === "object" &&
    !Array.isArray(image) &&
    isImageIntent((image as Record<string, unknown>).intent) &&
    descriptor.allowed_intents.includes(
      (image as Record<string, unknown>).intent as ImageIntent,
    ) &&
    (image as Record<string, unknown>).scope === descriptor.scope
  ) {
    return (image as Record<string, unknown>).intent as ImageIntent;
  }
  return null;
}

export function parseJsonObject(
  source: string,
  label: string,
): Record<string, unknown> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(source);
  } catch {
    throw new Error(t("“{label}” is not valid JSON.", { label }));
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(t("“{label}” must be one JSON object.", { label }));
  }
  return parsed as Record<string, unknown>;
}

export function previewValue(value: unknown): string {
  if (value === undefined || value === null) return t("not recorded");
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

export function recordedFields(value: Record<string, unknown>): string {
  const fields = Object.entries(value).map(
    ([key, field]) => `${key}: ${previewValue(field)}`,
  );
  return fields.length
    ? fields.join(" · ")
    : t("No recorded pricing or cost fields.");
}

function valuesMatch(left: unknown, right: unknown): boolean {
  return JSON.stringify(left) === JSON.stringify(right);
}

export function modelCapabilityChanges(
  target: ModelEndpoint,
  current?: ModelEndpoint,
): Array<{
  key: string;
  targetDeclared: unknown;
  currentDeclared: unknown;
  targetEffective: unknown;
  currentEffective: unknown;
}> {
  const targetByKey = new Map(
    target.capabilities.map((capability) => [capability.key, capability]),
  );
  const currentByKey = new Map(
    current?.capabilities.map((capability) => [capability.key, capability]) ??
      [],
  );
  return [...new Set([...targetByKey.keys(), ...currentByKey.keys()])]
    .map((key) => {
      const targetCapability = targetByKey.get(key);
      const currentCapability = currentByKey.get(key);
      return {
        key,
        targetDeclared: targetCapability?.declared_value,
        currentDeclared: currentCapability?.declared_value,
        targetEffective: targetCapability?.effective_value,
        currentEffective: currentCapability?.effective_value,
      };
    })
    .filter(
      (change) =>
        !valuesMatch(change.targetDeclared, change.currentDeclared) ||
        !valuesMatch(change.targetEffective, change.currentEffective),
    );
}

interface ModelDefaultsInput {
  apiDialect: ApiDialect;
  embeddingProfile: EmbeddingProfile;
  nativeDimensions: number | undefined;
  embeddingLicense: string;
  embeddingQueryTemplate: string;
  embeddingDocumentTemplate: string;
  embeddingInputStyle:
    "plain" | "data_url" | "jina_object" | "llama_cpp_qwen3_vl";
  requestedDimensions: number | undefined;
  embeddingQueryTaskType: string;
  embeddingDocumentTaskType: string;
  embeddingAutoTruncate: boolean;
  vertexEmbeddingLocation: string;
  embeddingDocumentOcr: boolean;
  embeddingAudioTrackExtraction: boolean;
  generationDefaultsJson: string;
  imageQuality: ImageIntent;
  structuredOutputMode: StructuredOutputMode;
  imagePolicy: ImagePolicyDescriptor | null;
}

export function buildModelDefaults(
  draft: ModelDefaultsInput,
): Record<string, unknown> {
  const {
    apiDialect,
    embeddingProfile,
    nativeDimensions,
    embeddingLicense,
    embeddingQueryTemplate,
    embeddingDocumentTemplate,
    embeddingInputStyle,
    requestedDimensions,
    embeddingQueryTaskType,
    embeddingDocumentTaskType,
    embeddingAutoTruncate,
    vertexEmbeddingLocation,
    embeddingDocumentOcr,
    embeddingAudioTrackExtraction,
    generationDefaultsJson,
    imageQuality,
    structuredOutputMode,
  } = draft;
  const embeddingMetadata = {
    ...(embeddingProfile !== "custom"
      ? { embedding_profile: embeddingProfile }
      : {}),
    ...(nativeDimensions ? { native_dimensions: nativeDimensions } : {}),
    ...(embeddingLicense.trim() ? { license: embeddingLicense.trim() } : {}),
    ...(embeddingQueryTemplate.trim()
      ? { query_template: embeddingQueryTemplate }
      : {}),
    ...(embeddingDocumentTemplate.trim()
      ? { document_template: embeddingDocumentTemplate }
      : {}),
    ...(embeddingProfile === "qwen3_vl_embedding_2b"
      ? {
          embedding_instruction: "Represent the user's input.",
          media_marker: "<__media__>",
        }
      : {}),
  };
  if (apiDialect === "openai_embeddings") {
    return {
      ...embeddingMetadata,
      embedding_input_style: embeddingInputStyle,
      ...(requestedDimensions ? { dimensions: requestedDimensions } : {}),
    };
  }
  if (apiDialect === "vertex_predict") {
    return {
      ...embeddingMetadata,
      ...(embeddingQueryTaskType.trim()
        ? { query_task_type: embeddingQueryTaskType.trim() }
        : {}),
      ...(embeddingDocumentTaskType.trim()
        ? { document_task_type: embeddingDocumentTaskType.trim() }
        : {}),
      ...(requestedDimensions
        ? { output_dimensionality: requestedDimensions }
        : {}),
      auto_truncate: embeddingAutoTruncate,
    };
  }
  if (apiDialect === "vertex_embed_content") {
    return {
      ...embeddingMetadata,
      vertex_location: vertexEmbeddingLocation.trim() || "global",
      ...(requestedDimensions
        ? { output_dimensionality: requestedDimensions }
        : {}),
      ...(embeddingProfile !== "gemini_embedding_2"
        ? { auto_truncate: embeddingAutoTruncate }
        : {}),
      ...(embeddingDocumentOcr ? { document_ocr: true } : {}),
      ...(embeddingAudioTrackExtraction
        ? { audio_track_extraction: true }
        : {}),
    };
  }
  const defaults = parseJsonObject(
    generationDefaultsJson,
    t("Default parameters"),
  );
  const policy = draft.imagePolicy;
  if (policy) {
    const persistedIntent = imagePolicyIntent(defaults, policy);
    if (mediaPolicyParameter in defaults && persistedIntent === null) {
      throw new Error(
        t(
          "Default parameters contain an image policy that does not match this endpoint's supported image-quality contract.",
        ),
      );
    }
    defaults[mediaPolicyParameter] = {
      schema: mediaPolicySchema,
      image: { intent: persistedIntent ?? imageQuality, scope: policy.scope },
    };
  }
  return {
    ...defaults,
    [structuredOutputParameter]: structuredOutputMode,
  };
}

interface ProviderTransportInput {
  providerType: ProviderType;
  openAiCompatibleTemplate: "custom" | "mimo" | "minimax";
  allowPrivate: boolean;
  anthropicVersion: string;
  openRouterOrder: string;
  openRouterOnly: string;
  openRouterIgnore: string;
  openRouterQuantizations: string;
  openRouterMaxPromptPrice: number | undefined;
  openRouterMaxCompletionPrice: number | undefined;
  httpReferer: string;
  appTitle: string;
  openRouterUserCatalogue: boolean;
  openRouterAllowFallbacks: boolean;
  openRouterRequireParameters: boolean;
  openRouterDataCollection: "allow" | "deny";
  openRouterZdr: boolean;
  openRouterEnforceDistillableText: boolean;
  openRouterSort: "" | "price" | "throughput" | "latency";
  openRouterMinThroughput: number | undefined;
  openRouterMaxLatency: number | undefined;
}

export function buildTransportSettings(
  draft: ProviderTransportInput,
): Record<string, unknown> {
  const {
    providerType,
    openAiCompatibleTemplate,
    allowPrivate,
    anthropicVersion,
    openRouterOrder,
    openRouterOnly,
    openRouterIgnore,
    openRouterQuantizations,
    openRouterMaxPromptPrice,
    openRouterMaxCompletionPrice,
    httpReferer,
    appTitle,
    openRouterUserCatalogue,
    openRouterAllowFallbacks,
    openRouterRequireParameters,
    openRouterDataCollection,
    openRouterZdr,
    openRouterEnforceDistillableText,
    openRouterSort,
    openRouterMinThroughput,
    openRouterMaxLatency,
  } = draft;
  const settings: Record<string, unknown> = {
    allow_private_network: allowPrivate,
  };
  if (
    providerType === "openai_compatible" &&
    openAiCompatibleTemplate !== "custom"
  ) {
    settings.compatibility_profile =
      openAiCompatibleTemplate === "mimo" ? "xiaomi_mimo" : "minimax";
  }
  if (providerType === "anthropic")
    settings.anthropic_version = anthropicVersion.trim() || "2023-06-01";
  if (providerType === "openrouter") {
    const order = openRouterOrder
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean);
    const only = openRouterOnly
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean);
    const ignore = openRouterIgnore
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean);
    const quantizations = openRouterQuantizations
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean);
    const maxPrice = {
      ...(openRouterMaxPromptPrice && openRouterMaxPromptPrice > 0
        ? { prompt: openRouterMaxPromptPrice }
        : {}),
      ...(openRouterMaxCompletionPrice && openRouterMaxCompletionPrice > 0
        ? { completion: openRouterMaxCompletionPrice }
        : {}),
    };
    settings.http_referer = httpReferer.trim();
    settings.app_title = appTitle.trim();
    settings.user_catalogue = openRouterUserCatalogue;
    settings.provider_routing = {
      allow_fallbacks: openRouterAllowFallbacks,
      require_parameters: openRouterRequireParameters,
      data_collection: openRouterDataCollection,
      ...(openRouterZdr ? { zdr: true } : {}),
      ...(openRouterEnforceDistillableText
        ? { enforce_distillable_text: true }
        : {}),
      ...(openRouterSort ? { sort: openRouterSort } : {}),
      ...(order.length ? { order } : {}),
      ...(only.length ? { only } : {}),
      ...(ignore.length ? { ignore } : {}),
      ...(quantizations.length ? { quantizations } : {}),
      ...(openRouterMinThroughput && openRouterMinThroughput > 0
        ? { preferred_min_throughput: openRouterMinThroughput }
        : {}),
      ...(openRouterMaxLatency && openRouterMaxLatency > 0
        ? { preferred_max_latency: openRouterMaxLatency }
        : {}),
      ...(Object.keys(maxPrice).length ? { max_price: maxPrice } : {}),
    };
  }
  return settings;
}

interface CapabilityPayloadInput {
  selectedCapabilities: Record<string, boolean>;
  capabilitySpecs: CapabilitySpec[];
  reasoningLevels: string;
  embeddingContext: number | undefined;
}

export function buildCapabilityPayload(
  draft: CapabilityPayloadInput,
): Array<{ key: string; value: unknown }> {
  const {
    selectedCapabilities,
    capabilitySpecs,
    reasoningLevels,
    embeddingContext,
  } = draft;
  const output: Array<{ key: string; value: unknown }> = [];
  for (const [key, enabled] of Object.entries(selectedCapabilities)) {
    const spec = capabilitySpecs.find((entry) => entry.key === key);
    if (spec?.value_type === "boolean") output.push({ key, value: enabled });
  }
  const levels = reasoningLevels
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);
  if (selectedCapabilities["reasoning.levels"] && levels.length)
    output.push({ key: "reasoning.levels", value: levels });
  if (selectedCapabilities["context.tokens"] && embeddingContext)
    output.push({ key: "context.tokens", value: embeddingContext });
  return output;
}
