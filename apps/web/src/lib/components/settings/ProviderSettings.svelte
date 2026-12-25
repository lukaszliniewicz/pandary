<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import Archive from "@lucide/svelte/icons/archive";
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import CloudDownload from "@lucide/svelte/icons/cloud-download";
  import Cpu from "@lucide/svelte/icons/cpu";
  import Gauge from "@lucide/svelte/icons/gauge";
  import KeyRound from "@lucide/svelte/icons/key-round";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import Search from "@lucide/svelte/icons/search";
  import TestTube2 from "@lucide/svelte/icons/test-tube-2";
  import X from "@lucide/svelte/icons/x";
  import Zap from "@lucide/svelte/icons/zap";
  import { resolve } from "$app/paths";
  import ModelActivationPreview from "./ModelActivationPreview.svelte";
  import {
    buildModelDefaults,
    buildTransportSettings,
    buildCapabilityPayload,
    parseJsonObject,
    isStructuredOutputMode,
    imagePolicyIntent,
    structuredOutputParameter,
    mediaPolicyParameter,
    mediaPolicySchema,
    type ProviderType,
    type ApiDialect,
    type EmbeddingProfile,
    type StructuredOutputMode,
    type ImageIntent,
    type CapabilitySpec,
  } from "$lib/settings/providerPayloads";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import { confirmAction } from "$lib/confirm.svelte";
  import ProviderEditor from "$lib/components/settings/ProviderEditor.svelte";
  import RetiredList from "$lib/components/settings/RetiredList.svelte";
  import { PROVIDER_CALL_TIMEOUT_MS } from "$lib/api/timeouts";
  import { newUuid } from "$lib/browserCrypto";
  import type {
    DiscoveredProviderModel,
    ModelDiscoveryResult,
    ModelEndpoint,
    ModelPreset,
    ImagePolicyDescriptor,
    Capability,
    Provider,
    ProviderBudgetPolicy,
    ProviderBudgetUsage,
    ProviderBudgetView,
  } from "$lib/api/types";
  import { notify } from "$lib/stores/toasts";
  import { parseVertexServiceAccount } from "$lib/vertexServiceAccount";
  import VertexProjectFields from "./VertexProjectFields.svelte";
  import Rich from "$lib/components/Rich.svelte";
  import { locale, rich, t } from "$lib/i18n";

  const providerLabels: Record<ProviderType, string> = {
    openai: "OpenAI",
    anthropic: "Anthropic",
    vertex: "Google Vertex AI",
    openrouter: "OpenRouter",
    opencode_go: "OpenCode Go",
    lm_studio: "LM Studio",
    llama_cpp: "llama.cpp server",
    openai_compatible: "OpenAI-compatible",
  };

  const providerDescriptions: Record<ProviderType, string> = {
    openai: t(
      "Native Responses, Chat Completions, embeddings, and model discovery.",
    ),
    anthropic: t("Native Claude Messages API and Anthropic model catalogue."),
    vertex: t(
      "Google publisher models with service-account or access-token authentication.",
    ),
    openrouter: t(
      "OpenAI-compatible routing with privacy, fallback, and provider preferences.",
    ),
    opencode_go: t(
      "OpenCode Go starts with its official Zen Go endpoint. The URL remains editable; documented models select their exact dialect and unfamiliar IDs require one.",
    ),
    lm_studio: t(
      "Local server; discovery includes downloaded models, not only loaded ones. Image handling remains provider-native.",
    ),
    llama_cpp: t(
      "Local OpenAI-compatible server; embedding models require --embedding. Image budgets are server runtime settings.",
    ),
    openai_compatible: t(
      "A custom hosted, LAN, or container endpoint with an OpenAI-style API.",
    ),
  };

  const lifecycleLabels: Record<string, string> = {
    active: t("active"),
    draft: t("draft"),
    tested: t("tested"),
    retired: t("retired"),
  };

  const healthLabels: Record<string, string> = {
    healthy: t("healthy"),
    unhealthy: t("unhealthy"),
  };

  const authStrategyLabels: Record<string, string> = {
    api_key: t("api key"),
    bearer_token: t("bearer token"),
    service_account: t("service account"),
    none: t("none"),
  };

  const capabilityCategoryLabels: Record<string, string> = {
    input: t("input"),
    output: t("output"),
    tools: t("tools"),
    reasoning: t("reasoning"),
    embedding: t("embedding"),
    limits: t("limits"),
  };

  const imageQualityLabels: Record<string, string> = {
    low: t("Low"),
    balanced: t("Balanced"),
    high: t("High"),
  };

  let providers: Provider[] = $state([]);
  let models: ModelEndpoint[] = $state([]);
  let modelPresets: ModelPreset[] = $state([]);
  let capabilitySpecs: CapabilitySpec[] = $state([]);
  let loading = $state(true);
  let busyId = $state("");
  let expandedProvider = $state("");
  let modal:
    | "provider"
    | "credentials"
    | "model"
    | "discover"
    | "budget"
    | "activation"
    | null = $state(null);

  let providerType = $state<ProviderType>("openai");
  let openAiCompatibleTemplate = $state<"custom" | "mimo" | "minimax">(
    "custom",
  );
  let providerName = $state("OpenAI");
  let baseUrl = $state("");
  let project = $state("");
  let location = $state("");
  let authStrategy = $state<
    "api_key" | "bearer_token" | "service_account" | "none"
  >("api_key");
  let credential = $state("");
  let credentialError = $state("");
  let credentialRotationProvider = $state<Provider | null>(null);
  let allowPrivate = $state(false);
  let timeoutSeconds = $state(60);
  let concurrencyLimit = $state(2);
  let budgetProviderId = $state("");
  let budgetProviderName = $state("");
  let budgetVersion = $state(1);
  let budgetUsage: ProviderBudgetUsage | null = $state(null);
  let budgetLoading = $state(false);
  let budgetEnforcementMode = $state<"observe" | "enforce">("observe");
  let budgetRequestsPerMinute = $state<number | undefined>();
  let budgetTokensPerMinute = $state<number | undefined>();
  let budgetDailySpendUsd = $state<number | undefined>();
  let budgetMonthlySpendUsd = $state<number | undefined>();
  let budgetMinimumCostUsd = $state(0);
  let budgetDefaultOutputTokens = $state(4096);
  let budgetMediaTokens = $state(1024);
  let budgetDenyUnpriced = $state(true);
  let anthropicVersion = $state("2023-06-01");
  let httpReferer = $state("");
  let appTitle = $state("Pandary");
  let openRouterUserCatalogue = $state(true);
  let openRouterAllowFallbacks = $state(true);
  let openRouterRequireParameters = $state(true);
  let openRouterDataCollection = $state<"allow" | "deny">("deny");
  let openRouterZdr = $state(false);
  let openRouterEnforceDistillableText = $state(false);
  let openRouterSort = $state<"" | "price" | "throughput" | "latency">("");
  let openRouterOrder = $state("");
  let openRouterOnly = $state("");
  let openRouterIgnore = $state("");
  let openRouterQuantizations = $state("");
  let openRouterMinThroughput = $state<number | undefined>();
  let openRouterMaxLatency = $state<number | undefined>();
  let openRouterMaxPromptPrice = $state<number | undefined>();
  let openRouterMaxCompletionPrice = $state<number | undefined>();

  let modelProviderId = $state("");
  let modelId = $state("");
  let modelAlias = $state("");
  let apiDialect = $state<ApiDialect>("openai_responses");
  let apiDialectNeedsSelection = $state(false);
  let contextLimit = $state<number | undefined>();
  let outputLimit = $state<number | undefined>();
  let selectedCapabilities: Record<string, boolean> = $state({
    "input.text": true,
    "output.text": true,
    "output.structured": true,
  });
  let reasoningLevels = $state("minimal, low, medium, high");
  let embeddingContext = $state<number | undefined>();
  let embeddingInputStyle = $state<
    "plain" | "data_url" | "jina_object" | "llama_cpp_qwen3_vl"
  >("plain");
  let embeddingProfile = $state<EmbeddingProfile>("custom");
  let embeddingQueryTaskType = $state("");
  let embeddingDocumentTaskType = $state("");
  let embeddingQueryTemplate = $state("");
  let embeddingDocumentTemplate = $state("");
  let embeddingLicense = $state("");
  let vertexEmbeddingLocation = $state("global");
  let embeddingAutoTruncate = $state(true);
  let embeddingDocumentOcr = $state(false);
  let embeddingAudioTrackExtraction = $state(false);
  let nativeDimensions = $state<number | undefined>();
  let requestedDimensions = $state<number | undefined>();
  let modelPresetKey = $state("custom");
  let modelMode = $state<"create" | "successor">("create");
  let modelSuccessorSource = $state<"active" | "retired">("active");
  let editingProvider = $state<Provider | null>(null);
  const usedProviders = $derived(
    providers.filter((provider) => provider.lifecycle_state !== "retired"),
  );
  const retiredProviders = $derived(
    providers.filter((provider) => provider.lifecycle_state === "retired"),
  );
  let modelActivationTarget = $state<ModelEndpoint | null>(null);
  let advancedModelDetails = $state(false);
  let pricingJson = $state("{}");
  let rateLimitsJson = $state("{}");
  let reasoningMappingJson = $state("{}");
  let generationDefaultsJson = $state("{}");
  let structuredOutputMode = $state<StructuredOutputMode>("json_object");
  let imagePolicyDescriptor = $state<ImagePolicyDescriptor | null>(null);
  let imageQuality = $state<ImageIntent>("native");
  let imagePolicyLookupVersion = 0;

  let discoveryProviderId = $state("");
  let discoveredModels: DiscoveredProviderModel[] = $state([]);
  let discoveryQuery = $state("");
  let discoveryLoading = $state(false);
  let discoveryDetail = $state("");
  let discoveryError = $state("");
  let discoveryTruncated = $state(false);

  onMount(() => void load());

  function optionalNumber(
    value: number | string | null | undefined,
  ): number | undefined {
    // Pandary sends null for "no limit"; Number(null) would turn that into 0.
    if (value === undefined || value === null || value === "") return undefined;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : undefined;
  }

  function resetBudgetPolicy(): void {
    budgetEnforcementMode = "observe";
    budgetRequestsPerMinute = undefined;
    budgetTokensPerMinute = undefined;
    budgetDailySpendUsd = undefined;
    budgetMonthlySpendUsd = undefined;
    budgetMinimumCostUsd = 0;
    budgetDefaultOutputTokens = 4096;
    budgetMediaTokens = 1024;
    budgetDenyUnpriced = true;
  }

  function applyBudgetPolicy(policy: ProviderBudgetPolicy): void {
    budgetEnforcementMode = policy.enforcement_mode;
    budgetRequestsPerMinute = optionalNumber(policy.requests_per_minute);
    budgetTokensPerMinute = optionalNumber(policy.tokens_per_minute);
    budgetDailySpendUsd = optionalNumber(policy.daily_spend_limit_usd);
    budgetMonthlySpendUsd = optionalNumber(policy.monthly_spend_limit_usd);
    budgetMinimumCostUsd =
      optionalNumber(policy.minimum_cost_reservation_usd) ?? 0;
    budgetDefaultOutputTokens = policy.default_output_token_reservation;
    budgetMediaTokens = policy.media_token_reservation;
    budgetDenyUnpriced = policy.deny_unpriced_when_capped;
  }

  function budgetPolicyPayload(): ProviderBudgetPolicy {
    return {
      enforcement_mode: budgetEnforcementMode,
      ...(budgetRequestsPerMinute
        ? { requests_per_minute: budgetRequestsPerMinute }
        : {}),
      ...(budgetTokensPerMinute
        ? { tokens_per_minute: budgetTokensPerMinute }
        : {}),
      ...(budgetDailySpendUsd !== undefined
        ? { daily_spend_limit_usd: String(budgetDailySpendUsd) }
        : {}),
      ...(budgetMonthlySpendUsd !== undefined
        ? { monthly_spend_limit_usd: String(budgetMonthlySpendUsd) }
        : {}),
      minimum_cost_reservation_usd: String(budgetMinimumCostUsd),
      default_output_token_reservation: budgetDefaultOutputTokens,
      media_token_reservation: budgetMediaTokens,
      deny_unpriced_when_capped: budgetDenyUnpriced,
    };
  }

  async function load(): Promise<void> {
    loading = true;
    try {
      [providers, models, capabilitySpecs, modelPresets] = await Promise.all([
        api<Provider[]>("/providers"),
        api<ModelEndpoint[]>("/models"),
        api<CapabilitySpec[]>("/capabilities"),
        api<ModelPreset[]>("/models/presets"),
      ]);
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not load model settings"),
        "danger",
      );
    } finally {
      loading = false;
    }
  }

  function openProvider(
    type: ProviderType = "openai",
    template: "custom" | "mimo" | "minimax" = "custom",
  ): void {
    providerType = type;
    providerName = providerLabels[type];
    baseUrl = {
      openai: "",
      anthropic: "https://api.anthropic.com/v1",
      vertex: "",
      openrouter: "https://openrouter.ai/api/v1",
      opencode_go: "https://opencode.ai/zen/go/v1",
      lm_studio: "http://host.docker.internal:1234/v1",
      llama_cpp: "http://host.docker.internal:8080/v1",
      openai_compatible: "http://host.docker.internal:8081/v1",
    }[type];
    project = "";
    location = type === "vertex" ? "global" : "";
    authStrategy =
      type === "vertex"
        ? "service_account"
        : ["lm_studio", "llama_cpp", "openai_compatible"].includes(type)
          ? "none"
          : "api_key";
    credential = "";
    credentialError = "";
    allowPrivate = ["lm_studio", "llama_cpp", "openai_compatible"].includes(
      type,
    );
    timeoutSeconds = 60;
    concurrencyLimit = type === "vertex" ? 4 : type === "llama_cpp" ? 1 : 2;
    resetBudgetPolicy();
    anthropicVersion = "2023-06-01";
    httpReferer = "";
    appTitle = "Pandary";
    openRouterUserCatalogue = true;
    openRouterAllowFallbacks = true;
    openRouterRequireParameters = true;
    openRouterDataCollection = "deny";
    openRouterZdr = false;
    openRouterEnforceDistillableText = false;
    openRouterSort = "";
    openRouterOrder = "";
    openRouterOnly = "";
    openRouterIgnore = "";
    openRouterQuantizations = "";
    openRouterMinThroughput = undefined;
    openRouterMaxLatency = undefined;
    openRouterMaxPromptPrice = undefined;
    openRouterMaxCompletionPrice = undefined;
    openAiCompatibleTemplate =
      type === "openai_compatible" ? template : "custom";
    if (type === "openai_compatible") applyOpenAiCompatibleTemplate(template);
    modal = "provider";
  }

  function applyOpenAiCompatibleTemplate(
    template: "custom" | "mimo" | "minimax",
  ): void {
    openAiCompatibleTemplate = template;
    if (template === "mimo") {
      providerName = "Xiaomi MiMo";
      baseUrl = "https://api.xiaomimimo.com/v1";
      authStrategy = "api_key";
      allowPrivate = false;
      return;
    }
    if (template === "minimax") {
      providerName = "MiniMax";
      baseUrl = "https://api.minimax.io/v1";
      authStrategy = "api_key";
      allowPrivate = false;
    }
  }

  function openCredentialRotation(provider: Provider): void {
    credentialRotationProvider = provider;
    credential = "";
    credentialError = "";
    modal = "credentials";
  }

  async function openBudget(provider: Provider): Promise<void> {
    budgetProviderId = provider.id;
    budgetProviderName = provider.display_name;
    budgetVersion = provider.version;
    budgetUsage = null;
    applyBudgetPolicy(provider.budget_policy);
    budgetLoading = true;
    modal = "budget";
    try {
      const result = await api<ProviderBudgetView>(
        `/providers/${provider.id}/budget`,
      );
      if (budgetProviderId !== provider.id) return;
      budgetVersion = result.version;
      budgetUsage = result.usage;
      applyBudgetPolicy(result.policy);
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not load provider usage"),
        "danger",
      );
    } finally {
      if (budgetProviderId === provider.id) budgetLoading = false;
    }
  }

  async function saveBudget(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    busyId = `budget-${budgetProviderId}`;
    try {
      const result = await api<ProviderBudgetView>(
        `/providers/${budgetProviderId}/budget`,
        {
          method: "PUT",
          json: {
            expected_version: budgetVersion,
            policy: budgetPolicyPayload(),
          },
        },
      );
      budgetVersion = result.version;
      budgetUsage = result.usage;
      applyBudgetPolicy(result.policy);
      providers = providers.map((provider) =>
        provider.id === budgetProviderId
          ? {
              ...provider,
              version: result.version,
              budget_policy: result.policy,
            }
          : provider,
      );
      notify(t("Provider guardrails updated."), "positive");
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not update provider guardrails"),
        "danger",
      );
      await load();
      const latest = providers.find(
        (provider) => provider.id === budgetProviderId,
      );
      if (latest) await openBudget(latest);
    } finally {
      busyId = "";
    }
  }

  function budgetLimitSummary(policy: ProviderBudgetPolicy): string {
    const limits = [
      policy.requests_per_minute
        ? t("{requests, number} RPM", {
            requests: policy.requests_per_minute,
          })
        : "",
      policy.tokens_per_minute
        ? t("{tokens, number} TPM", {
            tokens: policy.tokens_per_minute,
          })
        : "",
      policy.daily_spend_limit_usd
        ? t("${amount}/day", { amount: policy.daily_spend_limit_usd })
        : "",
      policy.monthly_spend_limit_usd
        ? t("${amount}/month", { amount: policy.monthly_spend_limit_usd })
        : "",
    ].filter(Boolean);
    return limits.length ? limits.join(" · ") : t("No limits set");
  }

  function formatUsd(value: string | null): string {
    if (value === null) return t("Unlimited");
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return `$${value}`;
    const digits = parsed !== 0 && parsed < 0.01 ? 6 : 2;
    return `$${parsed.toLocaleString(locale(), {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    })}`;
  }

  function defaultDialectForProvider(provider?: Provider): ApiDialect {
    if (provider?.provider_type === "vertex") return "vertex_generate_content";
    if (provider?.provider_type === "anthropic") return "anthropic_messages";
    if (provider?.provider_type === "openai") return "openai_responses";
    return "openai_chat";
  }

  function resetEmbeddingConfiguration(): void {
    embeddingInputStyle = "plain";
    embeddingProfile = "custom";
    embeddingQueryTaskType = "";
    embeddingDocumentTaskType = "";
    embeddingQueryTemplate = "";
    embeddingDocumentTemplate = "";
    embeddingLicense = "";
    vertexEmbeddingLocation = "global";
    embeddingAutoTruncate = true;
    embeddingDocumentOcr = false;
    embeddingAudioTrackExtraction = false;
    nativeDimensions = undefined;
    requestedDimensions = undefined;
  }

  function prettyJson(value: Record<string, unknown>): string {
    return JSON.stringify(value, null, 2);
  }

  function resetGenerationConfiguration(): void {
    modelPresetKey = "custom";
    pricingJson = "{}";
    rateLimitsJson = "{}";
    reasoningMappingJson = "{}";
    generationDefaultsJson = "{}";
    structuredOutputMode = defaultStructuredOutputMode();
    imagePolicyLookupVersion += 1;
    imagePolicyDescriptor = null;
    imageQuality = "native";
  }

  function defaultStructuredOutputMode(
    dialect: ApiDialect = apiDialect,
  ): StructuredOutputMode {
    const provider = providers.find((item) => item.id === modelProviderId);
    if (dialect === "anthropic_messages") return "prompt_only";
    if (provider?.provider_type === "lm_studio" && dialect === "openai_chat")
      return "json_schema";
    return "json_object";
  }

  function structuredOutputModeSupported(
    mode: StructuredOutputMode,
    dialect: ApiDialect = apiDialect,
  ): boolean {
    if (isEmbeddingDialect(dialect)) return false;
    if (dialect === "anthropic_messages") return mode === "prompt_only";
    if (dialect === "vertex_generate_content") return mode !== "json_schema";
    return true;
  }

  function configuredImageIntent(
    defaults: Record<string, unknown>,
    descriptor: ImagePolicyDescriptor | null = imagePolicyDescriptor,
  ): ImageIntent {
    if (!descriptor) return "native";
    return imagePolicyIntent(defaults, descriptor) ?? descriptor.current_intent;
  }

  function setImagePolicyDescriptor(
    descriptor: ImagePolicyDescriptor | null,
    defaults: Record<string, unknown> = {},
  ): void {
    imagePolicyDescriptor = descriptor;
    imageQuality = configuredImageIntent(defaults, descriptor);
  }

  function removeImagePolicyFromGenerationDefaults(): void {
    try {
      const defaults = parseJsonObject(
        generationDefaultsJson,
        t("Default request parameters"),
      );
      if (!(mediaPolicyParameter in defaults)) return;
      delete defaults[mediaPolicyParameter];
      generationDefaultsJson = prettyJson(defaults);
    } catch {
      // Invalid raw JSON remains visible so the existing submit-time validation can explain it.
    }
  }

  function clearImagePolicy(): void {
    imagePolicyLookupVersion += 1;
    imagePolicyDescriptor = null;
    imageQuality = "native";
    removeImagePolicyFromGenerationDefaults();
  }

  async function refreshManualImagePolicy(): Promise<void> {
    const connectionId = modelProviderId;
    const providerModelId = modelId.trim();
    if (
      !connectionId ||
      !providerModelId ||
      apiDialectNeedsSelection ||
      isEmbeddingDialect()
    )
      return;
    const lookupVersion = ++imagePolicyLookupVersion;
    imagePolicyDescriptor = null;
    imageQuality = "native";
    removeImagePolicyFromGenerationDefaults();
    try {
      const query = new URLSearchParams({
        connection_id: connectionId,
        provider_model_id: providerModelId,
        api_dialect: apiDialect,
      });
      const descriptor = await api<ImagePolicyDescriptor>(
        `/models/image-policy?${query}`,
      );
      if (
        lookupVersion !== imagePolicyLookupVersion ||
        connectionId !== modelProviderId ||
        providerModelId !== modelId.trim() ||
        apiDialect !== query.get("api_dialect") ||
        apiDialectNeedsSelection
      )
        return;
      setImagePolicyDescriptor(descriptor);
    } catch (error) {
      if (lookupVersion === imagePolicyLookupVersion) {
        notify(
          error instanceof Error
            ? error.message
            : t("Could not refresh image-quality support."),
          "danger",
        );
      }
    }
  }

  function updateManualModelIdentity(event: Event): void {
    modelId = (event.currentTarget as HTMLInputElement).value;
    modelPresetKey = "custom";
    clearImagePolicy();
  }

  function updateModelDialect(event: Event): void {
    const selected = (event.currentTarget as HTMLSelectElement).value;
    if (!isApiDialect(selected)) return;
    resetEmbeddingConfiguration();
    resetGenerationConfiguration();
    clearImagePolicy();
    chooseDialect(selected);
    void refreshManualImagePolicy();
  }

  function applyGenerationDefaults(defaults: Record<string, unknown>): void {
    const isolated = { ...defaults };
    const configuredMode = isolated[structuredOutputParameter];
    delete isolated[structuredOutputParameter];
    const candidate = isStructuredOutputMode(configuredMode)
      ? configuredMode
      : defaultStructuredOutputMode();
    structuredOutputMode = structuredOutputModeSupported(candidate)
      ? candidate
      : defaultStructuredOutputMode();
    generationDefaultsJson = prettyJson(isolated);
    imageQuality = configuredImageIntent(isolated);
  }

  function activeImagePolicy(): ImagePolicyDescriptor | null {
    return !isEmbeddingDialect() &&
      selectedCapabilities["input.image"] &&
      imagePolicyDescriptor?.surface === "request" &&
      imagePolicyDescriptor.allowed_intents.length > 1
      ? imagePolicyDescriptor
      : null;
  }

  function imageQualityLabel(intent: ImageIntent): string {
    return intent === "native"
      ? t("Auto / provider default")
      : (imageQualityLabels[intent] ?? intent);
  }

  function setImageQuality(intent: ImageIntent): void {
    const descriptor = activeImagePolicy();
    if (!descriptor || !descriptor.allowed_intents.includes(intent)) return;
    try {
      const defaults = parseJsonObject(
        generationDefaultsJson,
        t("Default request parameters"),
      );
      defaults[mediaPolicyParameter] = {
        schema: mediaPolicySchema,
        image: { intent, scope: descriptor.scope },
      };
      generationDefaultsJson = prettyJson(defaults);
      imageQuality = intent;
    } catch (error) {
      imageQuality = configuredImageIntent({}, descriptor);
      notify(
        error instanceof Error
          ? error.message
          : t("Fix the default parameters JSON first."),
        "danger",
      );
    }
  }

  function syncImageQualityFromJson(): void {
    const descriptor = activeImagePolicy();
    if (!descriptor) return;
    try {
      imageQuality = configuredImageIntent(
        parseJsonObject(
          generationDefaultsJson,
          t("Default request parameters"),
        ),
        descriptor,
      );
    } catch {
      // Keep the most recently valid selector value. The submit path reports the JSON error.
    }
  }

  function updateGenerationDefaults(event: Event): void {
    generationDefaultsJson = (event.currentTarget as HTMLTextAreaElement).value;
    syncImageQualityFromJson();
  }

  function compatibleGenerationPresets(
    providerId = modelProviderId,
  ): ModelPreset[] {
    const provider = providers.find((item) => item.id === providerId);
    return modelPresets.filter(
      (preset) =>
        !provider || preset.provider_types.includes(provider.provider_type),
    );
  }

  function exactGenerationPreset(
    providerId = modelProviderId,
    providerModelId = modelId,
  ): ModelPreset | undefined {
    const normalized = providerModelId.trim().toLocaleLowerCase();
    if (!normalized) return undefined;
    return compatibleGenerationPresets(providerId).find((preset) =>
      preset.provider_model_ids.some(
        (candidate) => candidate.toLocaleLowerCase() === normalized,
      ),
    );
  }

  function selectDefaultGenerationPreset(): void {
    const exact = exactGenerationPreset();
    if (exact) {
      applyGenerationPreset(exact.key, true);
      return;
    }
    if (!modelId.trim()) {
      const preset = compatibleGenerationPresets()[0];
      if (preset) applyGenerationPreset(preset.key);
    }
  }

  function applyGenerationPreset(key: string, preserveModelId = false): void {
    modelPresetKey = key;
    if (key === "custom") {
      clearImagePolicy();
      pricingJson = "{}";
      rateLimitsJson = "{}";
      reasoningMappingJson = "{}";
      generationDefaultsJson = "{}";
      structuredOutputMode = defaultStructuredOutputMode();
      return;
    }
    const preset = modelPresets.find((item) => item.key === key);
    if (!preset) return;
    if (!isApiDialect(preset.api_dialect)) {
      notify(
        t("Preset {name} uses an unsupported API dialect.", {
          name: preset.display_name,
        }),
        "danger",
      );
      return;
    }
    chooseDialect(preset.api_dialect);
    imagePolicyLookupVersion += 1;
    setImagePolicyDescriptor(
      preset.image_policy ?? null,
      preset.default_parameters,
    );
    if (!preserveModelId || !modelId.trim())
      modelId = preset.provider_model_ids[0] ?? "";
    if (!preserveModelId || !modelAlias.trim())
      modelAlias = preset.display_name;
    contextLimit = preset.context_limit ?? undefined;
    outputLimit = preset.output_limit ?? undefined;
    selectedCapabilities = {};
    for (const [key, value] of Object.entries(preset.capabilities)) {
      if (typeof value === "boolean") selectedCapabilities[key] = value;
    }
    const levels = preset.capabilities["reasoning.levels"];
    if (
      Array.isArray(levels) &&
      levels.every((item) => typeof item === "string")
    ) {
      selectedCapabilities["reasoning.levels"] = true;
      reasoningLevels = levels.join(", ");
    }
    const tokens = preset.capabilities["context.tokens"];
    if (typeof tokens === "number") {
      selectedCapabilities["context.tokens"] = true;
      embeddingContext = tokens;
    }
    pricingJson = prettyJson(preset.pricing);
    rateLimitsJson = prettyJson(preset.rate_limits);
    reasoningMappingJson = prettyJson(preset.reasoning_mapping);
    applyGenerationDefaults(preset.default_parameters);
  }

  function applyDetectedGenerationPreset(): void {
    if (isEmbeddingDialect() || modelPresetKey !== "custom") return;
    const preset = exactGenerationPreset();
    if (preset) {
      applyGenerationPreset(preset.key, true);
      return;
    }
    void refreshManualImagePolicy();
  }

  function detectedEmbeddingProfile(modelIdentifier: string): EmbeddingProfile {
    const normalized = modelIdentifier.toLocaleLowerCase();
    if (normalized.includes("gemini-embedding-2")) return "gemini_embedding_2";
    if (normalized.includes("qwen3-vl-embedding-2b"))
      return "qwen3_vl_embedding_2b";
    if (
      normalized.includes("siglip2-base") ||
      normalized.includes("siglip2_base")
    )
      return "siglip2_base";
    if (
      normalized.includes("qwen3-embedding-0.6b") ||
      normalized.includes("qwen3-embedding-06b")
    )
      return "qwen3_embedding_06b";
    if (normalized.includes("qwen3-embedding-4b")) return "qwen3_embedding_4b";
    if (normalized.includes("qwen3-embedding-8b")) return "qwen3_embedding_8b";
    return "custom";
  }

  function applyEmbeddingProfile(
    profile: EmbeddingProfile,
    preserveModelId = false,
  ): void {
    embeddingProfile = profile;
    if (profile === "custom") {
      embeddingInputStyle = "plain";
      embeddingQueryTaskType = "";
      embeddingDocumentTaskType = "";
      embeddingQueryTemplate = "";
      embeddingDocumentTemplate = "";
      embeddingLicense = "";
      vertexEmbeddingLocation = "global";
      embeddingAutoTruncate = true;
      embeddingDocumentOcr = false;
      embeddingAudioTrackExtraction = false;
      nativeDimensions = undefined;
      requestedDimensions = undefined;
      return;
    }
    if (profile === "gemini_embedding_2") {
      const selectedProvider = providers.find(
        (item) => item.id === modelProviderId,
      );
      chooseDialect("vertex_embed_content");
      if (!preserveModelId || !modelId.trim()) modelId = "gemini-embedding-2";
      if (!preserveModelId || !modelAlias.trim())
        modelAlias = "Gemini Embedding 2 catalogue";
      contextLimit = 8192;
      embeddingContext = 8192;
      nativeDimensions = 3072;
      requestedDimensions = 3072;
      embeddingQueryTemplate = "task: search result | query: {text}";
      embeddingDocumentTemplate = "title: {title} | text: {text}";
      embeddingLicense = "Google Cloud service terms";
      vertexEmbeddingLocation =
        selectedProvider?.provider_type === "vertex" &&
        ["global", "us", "eu"].includes(selectedProvider.location ?? "")
          ? (selectedProvider.location ?? "global")
          : "global";
      embeddingAutoTruncate = false;
      embeddingDocumentOcr = false;
      embeddingAudioTrackExtraction = false;
      selectedCapabilities = {
        "embedding.text": true,
        "embedding.image": true,
      };
      return;
    }
    if (profile === "qwen3_vl_embedding_2b") {
      chooseDialect("openai_embeddings");
      const provider = providers.find((item) => item.id === modelProviderId);
      if (!preserveModelId || !modelId.trim()) {
        modelId =
          provider?.provider_type === "llama_cpp"
            ? "qwen3-vl-embedding-2b-q8"
            : "Qwen/Qwen3-VL-Embedding-2B";
      }
      if (!preserveModelId || !modelAlias.trim())
        modelAlias = "Qwen3-VL Embedding 2B catalogue";
      contextLimit = 8192;
      embeddingContext = 8192;
      nativeDimensions = 2048;
      requestedDimensions = undefined;
      embeddingQueryTemplate = "";
      embeddingDocumentTemplate = "";
      embeddingLicense = "Apache-2.0";
      embeddingInputStyle = "llama_cpp_qwen3_vl";
      selectedCapabilities = {
        "embedding.text": true,
        "embedding.image": true,
      };
      return;
    }
    if (profile === "siglip2_base") {
      chooseDialect("openai_embeddings");
      if (!preserveModelId || !modelId.trim())
        modelId = "siglip2-base-patch16-224";
      if (!preserveModelId || !modelAlias.trim())
        modelAlias = "SigLIP 2 base catalogue";
      contextLimit = 64;
      embeddingContext = 64;
      nativeDimensions = 768;
      requestedDimensions = undefined;
      embeddingQueryTemplate = "";
      embeddingDocumentTemplate = "";
      embeddingLicense =
        "Apache-2.0 (onnx-community/siglip2-base-patch16-224-ONNX)";
      embeddingInputStyle = "data_url";
      selectedCapabilities = {
        "embedding.text": true,
        "embedding.image": true,
      };
      return;
    }
    chooseDialect("openai_embeddings");
    const size =
      profile === "qwen3_embedding_06b"
        ? "0.6B"
        : profile === "qwen3_embedding_4b"
          ? "4B"
          : "8B";
    const dimensionsByProfile: Record<
      "qwen3_embedding_06b" | "qwen3_embedding_4b" | "qwen3_embedding_8b",
      number
    > = {
      qwen3_embedding_06b: 1024,
      qwen3_embedding_4b: 2560,
      qwen3_embedding_8b: 4096,
    };
    const provider = providers.find((item) => item.id === modelProviderId);
    if (!preserveModelId || !modelId.trim()) {
      modelId =
        provider?.provider_type === "lm_studio"
          ? `text-embedding-qwen3-embedding-${size.toLocaleLowerCase()}`
          : `Qwen/Qwen3-Embedding-${size}`;
    }
    if (!preserveModelId || !modelAlias.trim())
      modelAlias = `Qwen3 Embedding ${size} catalogue`;
    contextLimit = 32768;
    embeddingContext = 32768;
    nativeDimensions = dimensionsByProfile[profile];
    requestedDimensions = undefined;
    embeddingQueryTemplate =
      "Instruct: Given a search query about household belongings, retrieve relevant inventory catalogue records that describe the item, book, container, or storage location\nQuery:{text}";
    embeddingDocumentTemplate = "{text}";
    embeddingLicense = "Apache-2.0";
    embeddingInputStyle = "plain";
    selectedCapabilities = { "embedding.text": true, "embedding.image": false };
  }

  function openModel(
    providerId?: string,
    discovered?: DiscoveredProviderModel,
  ): void {
    modelMode = "create";
    modelSuccessorSource = "active";
    advancedModelDetails = false;
    modelProviderId =
      providerId ??
      providers.find((provider) => provider.lifecycle_state !== "retired")
        ?.id ??
      "";
    modelId = discovered?.provider_model_id ?? "";
    modelAlias = discovered?.display_name ?? "";
    const provider = providers.find((item) => item.id === modelProviderId);
    const defaultDialect = defaultDialectForProvider(provider);
    const discoveredDialect = discovered?.suggested_api_dialect;
    const needsDialectSelection =
      provider?.provider_type === "opencode_go" &&
      !isApiDialect(discoveredDialect);
    resetEmbeddingConfiguration();
    resetGenerationConfiguration();
    chooseDialect(
      isApiDialect(discoveredDialect) ? discoveredDialect : defaultDialect,
    );
    apiDialectNeedsSelection = needsDialectSelection;
    if (!needsDialectSelection)
      setImagePolicyDescriptor(discovered?.image_policy ?? null);
    const contextMetadata =
      discovered?.metadata.context_length ??
      discovered?.metadata.max_context_length ??
      discovered?.metadata.max_input_tokens;
    contextLimit =
      typeof contextMetadata === "number" ? contextMetadata : undefined;
    const topProvider = discovered?.metadata.top_provider;
    const outputMetadata =
      discovered?.metadata.max_tokens ??
      (topProvider && typeof topProvider === "object"
        ? (topProvider as Record<string, unknown>).max_completion_tokens
        : undefined);
    outputLimit =
      typeof outputMetadata === "number" ? outputMetadata : undefined;
    const profile = detectedEmbeddingProfile(modelId);
    if (profile !== "custom") applyEmbeddingProfile(profile, true);
    else {
      selectDefaultGenerationPreset();
      advancedModelDetails = modelPresetKey === "custom";
    }
    modal = "model";
  }

  function isEmbeddingProfile(value: unknown): value is EmbeddingProfile {
    return [
      "custom",
      "gemini_embedding_2",
      "qwen3_vl_embedding_2b",
      "qwen3_embedding_06b",
      "qwen3_embedding_4b",
      "qwen3_embedding_8b",
      "siglip2_base",
    ].includes(String(value));
  }

  function isEmbeddingInputStyle(
    value: unknown,
  ): value is typeof embeddingInputStyle {
    return ["plain", "data_url", "jina_object", "llama_cpp_qwen3_vl"].includes(
      String(value),
    );
  }

  function seedEmbeddingConfiguration(defaults: Record<string, unknown>): void {
    embeddingProfile = isEmbeddingProfile(defaults.embedding_profile)
      ? defaults.embedding_profile
      : "custom";
    embeddingInputStyle = isEmbeddingInputStyle(defaults.embedding_input_style)
      ? defaults.embedding_input_style
      : "plain";
    embeddingQueryTaskType =
      typeof defaults.query_task_type === "string"
        ? defaults.query_task_type
        : "";
    embeddingDocumentTaskType =
      typeof defaults.document_task_type === "string"
        ? defaults.document_task_type
        : "";
    embeddingQueryTemplate =
      typeof defaults.query_template === "string"
        ? defaults.query_template
        : "";
    embeddingDocumentTemplate =
      typeof defaults.document_template === "string"
        ? defaults.document_template
        : "";
    embeddingLicense =
      typeof defaults.license === "string" ? defaults.license : "";
    vertexEmbeddingLocation =
      typeof defaults.vertex_location === "string"
        ? defaults.vertex_location
        : "global";
    embeddingAutoTruncate =
      typeof defaults.auto_truncate === "boolean"
        ? defaults.auto_truncate
        : true;
    embeddingDocumentOcr = defaults.document_ocr === true;
    embeddingAudioTrackExtraction = defaults.audio_track_extraction === true;
    nativeDimensions =
      typeof defaults.native_dimensions === "number"
        ? defaults.native_dimensions
        : undefined;
    requestedDimensions =
      typeof defaults.dimensions === "number"
        ? defaults.dimensions
        : typeof defaults.output_dimensionality === "number"
          ? defaults.output_dimensionality
          : undefined;
  }

  function seedDeclaredCapabilities(capabilities: Capability[]): void {
    selectedCapabilities = {};
    reasoningLevels = "";
    embeddingContext = undefined;
    for (const capability of capabilities) {
      if (typeof capability.declared_value === "boolean") {
        selectedCapabilities[capability.key] = capability.declared_value;
      } else if (
        capability.key === "reasoning.levels" &&
        Array.isArray(capability.declared_value) &&
        capability.declared_value.every((value) => typeof value === "string")
      ) {
        selectedCapabilities["reasoning.levels"] = true;
        reasoningLevels = capability.declared_value.join(", ");
      } else if (
        capability.key === "context.tokens" &&
        typeof capability.declared_value === "number"
      ) {
        selectedCapabilities["context.tokens"] = true;
        embeddingContext = capability.declared_value;
      }
    }
  }

  function openModelSuccessor(
    model: ModelEndpoint,
    source: "active" | "retired" = "active",
  ): void {
    modelMode = "successor";
    modelSuccessorSource = source;
    advancedModelDetails = true;
    modelProviderId = model.connection_id;
    modelId = model.provider_model_id;
    modelAlias = model.display_alias;
    resetEmbeddingConfiguration();
    resetGenerationConfiguration();
    chooseDialect(
      isApiDialect(model.api_dialect)
        ? model.api_dialect
        : defaultDialectForProvider(
            providers.find((provider) => provider.id === model.connection_id),
          ),
    );
    setImagePolicyDescriptor(
      model.image_policy ?? null,
      model.default_parameters,
    );
    contextLimit = model.context_limit ?? undefined;
    outputLimit = model.output_limit ?? undefined;
    pricingJson = prettyJson(model.pricing);
    rateLimitsJson = prettyJson(model.rate_limits);
    reasoningMappingJson = prettyJson(model.reasoning_mapping);
    modelPresetKey = "custom";
    if (isEmbeddingDialect())
      seedEmbeddingConfiguration(model.default_parameters);
    else applyGenerationDefaults(model.default_parameters);
    seedDeclaredCapabilities(model.capabilities);
    modal = "model";
  }

  function isApiDialect(value: string | null | undefined): value is ApiDialect {
    return [
      "openai_responses",
      "openai_chat",
      "anthropic_messages",
      "vertex_generate_content",
      "openai_embeddings",
      "vertex_predict",
      "vertex_embed_content",
    ].includes(value ?? "");
  }

  // Each browse gets a number, so only the latest call's answer is shown, even
  // after browsing A, then B, then A again.
  let discoveryCall = 0;

  async function browseModels(provider: Provider): Promise<void> {
    const call = ++discoveryCall;
    discoveryProviderId = provider.id;
    discoveredModels = [];
    discoveryQuery = "";
    discoveryDetail = "";
    discoveryError = "";
    discoveryTruncated = false;
    discoveryLoading = true;
    modal = "discover";
    try {
      const result = await api<ModelDiscoveryResult>(
        `/providers/${provider.id}/discover-models`,
        {
          method: "POST",
        },
      );
      if (call !== discoveryCall) return;
      discoveryDetail = result.detail;
      discoveryTruncated = result.truncated;
      if (result.success) discoveredModels = result.models;
      else discoveryError = result.detail;
      const refreshed = await api<Provider[]>("/providers");
      if (call === discoveryCall) providers = refreshed;
    } catch (error) {
      if (call !== discoveryCall) return;
      discoveryError =
        error instanceof Error
          ? error.message
          : t("Could not fetch the provider catalogue.");
    } finally {
      if (call === discoveryCall) discoveryLoading = false;
    }
  }

  function visibleDiscoveredModels(): DiscoveredProviderModel[] {
    const query = discoveryQuery.trim().toLocaleLowerCase();
    if (!query) return discoveredModels;
    return discoveredModels.filter((model) =>
      [
        model.provider_model_id,
        model.display_name,
        model.owned_by,
        model.lifecycle_state,
      ]
        .filter((value): value is string => typeof value === "string")
        .some((value) => value.toLocaleLowerCase().includes(query)),
    );
  }

  function configuredRevisions(model: DiscoveredProviderModel): number {
    return models.filter(
      (endpoint) =>
        endpoint.connection_id === discoveryProviderId &&
        endpoint.provider_model_id === model.provider_model_id,
    ).length;
  }

  function chooseDialect(value: ApiDialect): void {
    apiDialect = value;
    apiDialectNeedsSelection = false;
    if (
      value === "openai_embeddings" ||
      value === "vertex_predict" ||
      value === "vertex_embed_content"
    ) {
      selectedCapabilities = {
        "embedding.text": true,
        "embedding.image": false,
      };
      reasoningLevels = "";
    } else {
      selectedCapabilities = {
        "input.text": true,
        "output.text": true,
        "output.structured": true,
      };
      reasoningLevels = "minimal, low, medium, high";
      if (!structuredOutputModeSupported(structuredOutputMode, value)) {
        structuredOutputMode = defaultStructuredOutputMode(value);
      }
    }
  }

  function isEmbeddingDialect(value: ApiDialect = apiDialect): boolean {
    return [
      "openai_embeddings",
      "vertex_predict",
      "vertex_embed_content",
    ].includes(value);
  }

  function chooseModelProvider(): void {
    const provider = providers.find((item) => item.id === modelProviderId);
    modelId = "";
    modelAlias = "";
    contextLimit = undefined;
    outputLimit = undefined;
    resetEmbeddingConfiguration();
    resetGenerationConfiguration();
    chooseDialect(defaultDialectForProvider(provider));
    apiDialectNeedsSelection = provider?.provider_type === "opencode_go";
    advancedModelDetails = false;
    selectDefaultGenerationPreset();
    if (modelPresetKey === "custom") advancedModelDetails = true;
  }

  function chooseGenerationPreset(key: string): void {
    advancedModelDetails = key === "custom";
    applyGenerationPreset(key, modelMode === "successor");
  }

  function startEmbeddingEndpoint(): void {
    const provider = providers.find((item) => item.id === modelProviderId);
    modelPresetKey = "custom";
    modelId = "";
    modelAlias = "";
    contextLimit = undefined;
    outputLimit = undefined;
    resetEmbeddingConfiguration();
    resetGenerationConfiguration();
    chooseDialect(
      provider?.provider_type === "vertex"
        ? "vertex_embed_content"
        : "openai_embeddings",
    );
    advancedModelDetails = true;
  }

  function modelDefaults(): Record<string, unknown> {
    return buildModelDefaults({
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
      imagePolicy: activeImagePolicy(),
    });
  }

  function transportSettings(): Record<string, unknown> {
    return buildTransportSettings({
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
    });
  }

  function capabilityPayload(): Array<{ key: string; value: unknown }> {
    return buildCapabilityPayload({
      selectedCapabilities,
      capabilitySpecs,
      reasoningLevels,
      embeddingContext,
    });
  }

  function parseServiceAccount(): Record<string, unknown> {
    return parseVertexServiceAccount(credential);
  }

  function syncServiceAccountProject(): void {
    if (authStrategy !== "service_account") {
      credentialError = "";
      return;
    }
    if (!credential.trim()) {
      project = "";
      credentialError = "";
      return;
    }
    try {
      project = String(parseServiceAccount().project_id);
      credentialError = "";
    } catch (error) {
      project = "";
      credentialError =
        error instanceof Error
          ? error.message
          : t("The service account JSON is invalid.");
    }
  }

  function credentials(): Record<string, unknown> | null {
    if (authStrategy === "none" || !credential.trim()) return null;
    if (authStrategy === "service_account") {
      const serviceAccount = parseServiceAccount();
      project = String(serviceAccount.project_id);
      return { service_account: serviceAccount };
    }
    return {
      [authStrategy === "bearer_token" ? "bearer_token" : "api_key"]:
        credential.trim(),
    };
  }

  function replacementCredentials(provider: Provider): Record<string, unknown> {
    if (provider.auth_strategy === "service_account") {
      return { service_account: parseServiceAccount() };
    }
    if (provider.auth_strategy === "api_key") {
      if (!credential.trim())
        throw new Error(t("Enter the replacement API key."));
      return { api_key: credential };
    }
    if (provider.auth_strategy === "bearer_token") {
      if (!credential.trim())
        throw new Error(t("Enter the replacement bearer token."));
      return { bearer_token: credential };
    }
    throw new Error(
      t("This provider does not use replaceable authentication credentials."),
    );
  }

  async function rotateCredentials(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const provider = credentialRotationProvider;
    if (!provider) return;
    busyId = `credentials-${provider.id}`;
    try {
      const result = await api<{ success: boolean; detail: string }>(
        `/providers/${provider.id}/rotate-credentials`,
        {
          method: "POST",
          json: {
            expected_version: provider.version,
            credentials: replacementCredentials(provider),
          },
        },
      );
      if (!result.success) {
        notify(
          result.detail || t("Replacement credentials could not be validated."),
          "danger",
        );
        return;
      }
      modal = null;
      credentialRotationProvider = null;
      notify(
        result.detail || t("Authentication replaced after validation."),
        "positive",
      );
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not replace authentication"),
        "danger",
      );
    } finally {
      busyId = "";
    }
  }

  async function createProvider(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    busyId = "new-provider";
    try {
      const providerCredentials = credentials();
      await api("/providers", {
        method: "POST",
        json: {
          id: newUuid(),
          provider_type: providerType,
          display_name: providerName,
          base_url: baseUrl.trim() || null,
          project: project.trim() || null,
          location: location.trim() || null,
          auth_strategy: authStrategy,
          credentials: providerCredentials,
          transport_settings: transportSettings(),
          budget_policy: budgetPolicyPayload(),
          timeout_seconds: timeoutSeconds,
          concurrency_limit: concurrencyLimit,
        },
      });
      modal = null;
      notify(t("Provider saved. Test it before assigning models."), "positive");
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not save the provider"),
        "danger",
      );
    } finally {
      busyId = "";
    }
  }

  async function createModel(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (apiDialectNeedsSelection) {
      notify(
        t(
          "Select the documented API dialect for this OpenCode Go model before saving.",
        ),
        "danger",
      );
      return;
    }
    busyId = "new-model";
    try {
      const revision =
        Math.max(
          0,
          ...models
            .filter((model) => model.display_alias === modelAlias.trim())
            .map((model) => model.revision),
        ) + 1;
      await api("/models", {
        method: "POST",
        json: {
          id: newUuid(),
          connection_id: modelProviderId,
          provider_model_id: modelId.trim(),
          display_alias: modelAlias.trim(),
          revision,
          api_dialect: apiDialect,
          context_limit: contextLimit || null,
          output_limit: outputLimit || null,
          pricing: isEmbeddingDialect()
            ? {}
            : parseJsonObject(pricingJson, t("Pricing")),
          rate_limits: parseJsonObject(rateLimitsJson, t("Rate limits")),
          reasoning_mapping: isEmbeddingDialect()
            ? {}
            : parseJsonObject(reasoningMappingJson, t("Reasoning mapping")),
          default_parameters: modelDefaults(),
          capabilities: capabilityPayload(),
        },
      });
      modal = null;
      notify(
        modelMode === "successor"
          ? t(
              "New draft revision {revision} created. The current active revision is unchanged; test it before activation.",
              { revision },
            )
          : t(
              "New draft model revision {revision} created. Run its bounded probe next.",
              { revision },
            ),
        "positive",
      );
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not save the model endpoint"),
        "danger",
      );
    } finally {
      busyId = "";
    }
  }

  async function action(
    path: string,
    id: string,
    success: string,
  ): Promise<void> {
    busyId = id;
    try {
      const result = await api<{ success?: boolean; detail?: string }>(path, {
        method: "POST",
        timeoutMs: PROVIDER_CALL_TIMEOUT_MS,
      });
      if (result.success === false)
        notify(result.detail || t("The probe failed."), "danger");
      else notify(result.detail || success, "positive");
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Configuration action failed"),
        "danger",
      );
    } finally {
      busyId = "";
    }
  }

  async function retireProvider(provider: Provider): Promise<void> {
    const confirmed = await confirmAction({
      title: t("Retire {name}?", { name: provider.display_name }),
      body: t(
        "Its key stays stored and earlier runs stay readable. You can restore it later, and test it again then.",
      ),
      confirm: t("Retire provider"),
      tone: "danger",
    });
    if (confirmed)
      await action(
        `/providers/${provider.id}/retire`,
        provider.id,
        t("Provider retired."),
      );
  }

  async function retireModel(model: ModelEndpoint): Promise<void> {
    if (
      model.lifecycle_state === "active" &&
      !(await confirmAction({
        title: t("Retire {name}?", { name: model.display_alias }),
        body: t(
          "Pandary stops offering this model. You can bring it back later as a new revision.",
        ),
        confirm: t("Retire model"),
        tone: "danger",
      }))
    )
      return;
    await action(`/models/${model.id}/retire`, model.id, t("Model retired."));
  }

  function openModelActivationPreview(model: ModelEndpoint): void {
    modelActivationTarget = model;
    modal = "activation";
  }

  async function confirmModelActivation(): Promise<void> {
    const model = modelActivationTarget;
    if (!model) return;
    busyId = model.id;
    try {
      const result = await api<{ success?: boolean; detail?: string }>(
        `/models/${model.id}/activate`,
        { method: "POST" },
      );
      if (result.success === false) {
        notify(result.detail || t("The probe failed."), "danger");
        return;
      }
      notify(result.detail || t("Model activated."), "positive");
      modal = null;
      modelActivationTarget = null;
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Configuration action failed"),
        "danger",
      );
    } finally {
      busyId = "";
    }
  }

  function providerModels(providerId: string): ModelEndpoint[] {
    return models.filter((model) => model.connection_id === providerId);
  }

  function providerMark(type: string): string {
    return (
      (
        {
          openai: "OA",
          anthropic: "A",
          vertex: "G",
          openrouter: "OR",
          opencode_go: "GO",
          lm_studio: "LM",
          llama_cpp: "ll",
          openai_compatible: "</>",
        } as Record<string, string>
      )[type] ?? "AI"
    );
  }

  function providerAddress(provider: Provider): string {
    if (provider.base_url) return provider.base_url;
    if (provider.provider_type === "openai") return "https://api.openai.com/v1";
    if (provider.provider_type === "anthropic")
      return "https://api.anthropic.com/v1";
    return `${provider.project} · ${provider.location}`;
  }

  function modelProbeFailure(model: ModelEndpoint): string {
    const failed = model.capabilities.find(
      (capability) => capability.test_status === "failed",
    );
    const message = failed?.test_detail.message;
    return typeof message === "string" ? message : "";
  }

  function activeModelForAlias(
    model: ModelEndpoint,
  ): ModelEndpoint | undefined {
    return models.find(
      (candidate) =>
        candidate.id !== model.id &&
        candidate.display_alias === model.display_alias &&
        candidate.lifecycle_state === "active",
    );
  }

  function discoveredMeta(model: DiscoveredProviderModel): string {
    const lifecycle = model.lifecycle_state
      ? (lifecycleLabels[model.lifecycle_state] ?? model.lifecycle_state)
      : "";
    if (model.suggested_api_dialect) {
      return [
        model.suggested_api_dialect.replaceAll("_", " "),
        model.owned_by,
        lifecycle,
      ]
        .filter(Boolean)
        .join(" · ");
    }
    if (model.owned_by && lifecycle)
      return t("API dialect needs review · {owner} · {lifecycle}", {
        owner: model.owned_by,
        lifecycle,
      });
    if (model.owned_by)
      return t("API dialect needs review · {owner}", { owner: model.owned_by });
    if (lifecycle)
      return t("API dialect needs review · {lifecycle}", { lifecycle });
    return t("API dialect needs review");
  }
</script>

<section class="card provider-settings">
  <div class="card-header">
    <div>
      <h2>{t("Provider connections")}</h2>
      <p class="muted small-copy">
        {t(
          "Each connection keeps its own credentials. Add another connection when you need a separate account or endpoint; testing never changes an active role.",
        )}
      </p>
    </div>
    <button
      class="button small primary"
      type="button"
      onclick={() => openProvider()}
      ><Plus size={16} /> {t("Add connection")}</button
    >
  </div>
  {#if loading}<div class="settings-loading">
      <LoaderCircle class="spin" size={21} />
      {t("Loading providers…")}
    </div>
  {:else if usedProviders.length === 0}<div class="empty-configuration">
      <span class="configuration-icon"><KeyRound size={21} /></span>
      <div>
        <strong>{t("No model provider yet")}</strong>
        <p>
          {t(
            "Connect a hosted API or a private model server. The profile supplies transport defaults; capability declarations still decide what Pandary may use it for.",
          )}
        </p>
        <div class="quick-provider">
          <button
            class="button small"
            type="button"
            onclick={() => openProvider("openai")}>OpenAI</button
          ><button
            class="button small"
            type="button"
            onclick={() => openProvider("anthropic")}>Anthropic</button
          ><button
            class="button small"
            type="button"
            onclick={() => openProvider("vertex")}>Vertex AI</button
          ><button
            class="button small"
            type="button"
            onclick={() => openProvider("openrouter")}>OpenRouter</button
          ><button
            class="button small"
            type="button"
            onclick={() => openProvider("lm_studio")}>LM Studio</button
          ><button
            class="button small"
            type="button"
            onclick={() => openProvider("openai_compatible", "mimo")}
            >Xiaomi MiMo</button
          ><button
            class="button small"
            type="button"
            onclick={() => openProvider("openai_compatible", "minimax")}
            >MiniMax</button
          >
        </div>
      </div>
    </div>
  {:else}<div class="provider-list">
      {#each usedProviders as provider (provider.id)}
        <article class="provider-block">
          <button
            class="provider-row"
            type="button"
            aria-expanded={expandedProvider === provider.id}
            onclick={() =>
              (expandedProvider =
                expandedProvider === provider.id ? "" : provider.id)}
          >
            <span
              class:vertex={provider.provider_type === "vertex"}
              class:compatible={[
                "openai_compatible",
                "lm_studio",
                "llama_cpp",
              ].includes(provider.provider_type)}
              class="provider-logo">{providerMark(provider.provider_type)}</span
            >
            <span class="row-copy"
              ><strong>{provider.display_name}</strong><small
                >{t(
                  "{provider} · {count, plural, one {# model} other {# models}}",
                  {
                    provider: providerAddress(provider),
                    count: providerModels(provider.id).length,
                  },
                )}</small
              ></span
            >
            <span
              class:positive={provider.health_state === "healthy"}
              class:danger={provider.health_state === "unhealthy"}
              class="status-pill"
              >{lifecycleLabels[provider.lifecycle_state] ??
                provider.lifecycle_state} · {healthLabels[
                provider.health_state
              ] ?? provider.health_state}</span
            >
            {#if expandedProvider === provider.id}<ChevronDown
                size={17}
              />{:else}<ChevronRight size={17} />{/if}
          </button>
          {#if expandedProvider === provider.id}
            <div class="provider-detail">
              <div class="provider-facts">
                <span
                  ><b>{t("Authentication")}</b>{authStrategyLabels[
                    provider.auth_strategy
                  ] ?? provider.auth_strategy.replaceAll("_", " ")}</span
                ><span
                  ><b>{t("Credential")}</b>{provider.credential_present
                    ? t("Stored")
                    : t("None")}</span
                ><span
                  ><b>{t("Concurrency")}</b>{provider.concurrency_limit}</span
                ><span
                  ><Rich
                    parts={rich("<b>Timeout</b>{timeoutSeconds}s", {
                      timeoutSeconds: provider.timeout_seconds,
                    })}
                  /></span
                ><span
                  ><b
                    >{provider.budget_policy.enforcement_mode === "enforce"
                      ? t("Guardrails · enforce")
                      : t("Guardrails · observe")}</b
                  >{budgetLimitSummary(provider.budget_policy)}</span
                >
              </div>
              <div class="provider-actions">
                <button
                  class="button small"
                  type="button"
                  disabled={busyId === provider.id}
                  onclick={() =>
                    action(
                      `/providers/${provider.id}/test`,
                      provider.id,
                      t("Provider probe succeeded."),
                    )}><TestTube2 size={15} /> {t("Test provider")}</button
                >{#if provider.lifecycle_state !== "retired" && provider.auth_strategy !== "none"}<button
                    class="button small"
                    type="button"
                    onclick={() => openCredentialRotation(provider)}
                    >{t("Replace authentication")}</button
                  >{/if}<button
                  class="button small"
                  type="button"
                  onclick={() => openBudget(provider)}
                  ><Gauge size={15} /> {t("Usage & limits")}</button
                ><button
                  class="button small primary"
                  type="button"
                  onclick={() => browseModels(provider)}
                  ><CloudDownload size={15} /> {t("Browse models")}</button
                ><button
                  class="button small ghost"
                  type="button"
                  onclick={() => openModel(provider.id)}
                  ><Plus size={15} /> {t("Add manually")}</button
                ><button
                  class="button small ghost"
                  type="button"
                  onclick={() => (editingProvider = provider)}
                  ><Pencil size={15} /> {t("Edit")}</button
                ><button
                  class="button small ghost"
                  type="button"
                  disabled={busyId === provider.id}
                  onclick={() => void retireProvider(provider)}
                  ><Archive size={15} /> {t("Retire")}</button
                >
              </div>
              {#if providerModels(provider.id).length}<div class="model-list">
                  {#each providerModels(provider.id) as model (model.id)}<article
                      class="model-row"
                    >
                      <span class="row-copy"
                        ><strong
                          >{model.display_alias}
                          <small
                            >{t("r{revision}", {
                              revision: model.revision,
                            })}</small
                          ></strong
                        ><small
                          >{model.provider_model_id} · {model.api_dialect.replaceAll(
                            "_",
                            " ",
                          )}</small
                        ><span class="capability-line"
                          >{#each model.capabilities
                            .filter((capability) => capability.effective_value === true)
                            .slice(0, 7) as capability (capability.key)}<span
                              >{capability.key}</span
                            >{/each}</span
                        >{#if modelProbeFailure(model)}<span
                            class="model-probe-failure"
                            >{modelProbeFailure(model)}
                            <a href={resolve("/activity?tab=logs")}
                              >{t("Open logs")}</a
                            ></span
                          >{/if}</span
                      ><span
                        class:positive={model.lifecycle_state === "active"}
                        class="status-pill"
                        >{lifecycleLabels[model.lifecycle_state] ??
                          model.lifecycle_state}</span
                      >
                      <div class="model-actions">
                        {#if model.lifecycle_state === "active"}<button
                            class="button small"
                            type="button"
                            onclick={() => openModelSuccessor(model)}
                            >{t("Edit as successor")}</button
                          >{:else if model.lifecycle_state === "retired"}<button
                            class="button small"
                            type="button"
                            onclick={() => openModelSuccessor(model, "retired")}
                            >{t("Restore as successor")}</button
                          >{:else}<button
                            class="button small"
                            type="button"
                            disabled={busyId === model.id}
                            onclick={() =>
                              action(
                                `/models/${model.id}/test`,
                                model.id,
                                t("Model probe succeeded."),
                              )}><TestTube2 size={14} /> {t("Test")}</button
                          >{/if}{#if model.lifecycle_state === "tested"}<button
                            class="button small primary"
                            type="button"
                            disabled={busyId === model.id}
                            onclick={() => openModelActivationPreview(model)}
                            ><Zap size={14} /> {t("Activate")}</button
                          >{/if}{#if model.lifecycle_state !== "retired"}<button
                            class="button small ghost"
                            type="button"
                            disabled={busyId === model.id}
                            onclick={() => void retireModel(model)}
                            ><Archive size={14} /> {t("Retire")}</button
                          >{/if}
                      </div>
                    </article>{/each}
                </div>{:else}<p class="no-models">
                  {t(
                    "The provider is only a connection. Add one or more model revisions and declare their capabilities.",
                  )}
                </p>{/if}
            </div>
          {/if}
        </article>
      {/each}
    </div>{/if}
  <RetiredList
    title={t("Retired providers")}
    items={retiredProviders.map((provider) => ({
      id: provider.id,
      name: provider.display_name,
      detail: providerAddress(provider),
    }))}
    {busyId}
    disabled={Boolean(busyId) || loading}
    onrestore={(id) =>
      void action(
        `/providers/${id}/restore`,
        id,
        t("Provider restored. Test it before using its models."),
      )}
  />
</section>

{#if editingProvider}
  <ProviderEditor
    provider={editingProvider}
    onclose={() => (editingProvider = null)}
    onsaved={() => {
      editingProvider = null;
      void load();
    }}
  />
{/if}

<section class="card settings-card">
  <div class="settings-section">
    <h2>{t("Capability contract")}</h2>
    <p class="muted small-copy">
      {t(
        "Pandary composes work from declared input, output, reasoning, tool, and embedding capabilities. Model names never appear in task contracts.",
      )}
    </p>
  </div>
  <div class="capability-catalogue">
    {#each ["input", "output", "tools", "reasoning", "embedding", "limits"] as category (category)}<div
      >
        <strong>{capabilityCategoryLabels[category] ?? category}</strong
        >{#each capabilitySpecs.filter((spec) => spec.category === category) as spec (spec.key)}<span
            title={spec.description}
            >{spec.display_name}<small>{spec.key}</small></span
          >{/each}
      </div>{/each}
  </div>
</section>

{#if modal}{#key modal}
    <Dialog
      labelledby="provider-modal-title"
      busy={Boolean(busyId)}
      onclose={() => (modal = null)}
    >
      <div class="modal card">
        <div class="card-header">
          <div>
            <p class="eyebrow">
              {modal === "provider"
                ? t("Connection")
                : modal === "credentials"
                  ? t("Provider authentication")
                  : modal === "budget"
                    ? t("Provider guardrails")
                    : modal === "discover"
                      ? t("Provider catalogue")
                      : modal === "activation"
                        ? t("Activation preview")
                        : modelMode === "successor"
                          ? t("Successor endpoint revision")
                          : t("New endpoint revision")}
            </p>
            <h2 id="provider-modal-title">
              {modal === "provider"
                ? t("Add a provider connection")
                : modal === "credentials"
                  ? t("Replace authentication")
                  : modal === "budget"
                    ? t("{budgetProviderName} usage & limits", {
                        budgetProviderName,
                      })
                    : modal === "discover"
                      ? t("Choose a model to configure")
                      : modal === "activation"
                        ? t("Activate model revision")
                        : modelMode === "successor"
                          ? t("Create a successor model revision")
                          : t("Create a model revision")}
            </h2>
          </div>
          <button
            class="icon-button"
            type="button"
            aria-label={t("Close")}
            onclick={() => (modal = null)}><X size={18} /></button
          >
        </div>
        {#if modal === "provider"}
          <form class="modal-form" onsubmit={createProvider}>
            <div class="two-column">
              <label class="field"
                ><span>{t("Provider profile")}</span><select
                  class="select"
                  bind:value={providerType}
                  onchange={() => openProvider(providerType)}
                  >{#each Object.entries(providerLabels) as [value, label] (value)}<option
                      {value}>{label}</option
                    >{/each}</select
                ></label
              ><label class="field"
                ><span>{t("Display name")}</span><input
                  class="input"
                  bind:value={providerName}
                  required
                /></label
              >
            </div>
            <div class="provider-profile-note">
              <Cpu size={17} /><span
                ><b>{providerLabels[providerType]}</b><small
                  >{providerDescriptions[providerType]}</small
                ><small
                  >{t(
                    "Built-in profiles are independent connections. You can keep more than one credential or endpoint for the same provider.",
                  )}</small
                ></span
              >
            </div>
            {#if providerType === "openai_compatible"}<label class="field"
                ><span>{t("Connection template")}</span><select
                  class="select"
                  aria-label={t("OpenAI-compatible connection template")}
                  value={openAiCompatibleTemplate}
                  onchange={(event) =>
                    applyOpenAiCompatibleTemplate(
                      event.currentTarget
                        .value as typeof openAiCompatibleTemplate,
                    )}
                  ><option value="custom"
                    >{t("Custom OpenAI-compatible endpoint")}</option
                  ><option value="mimo">{t("Direct Xiaomi MiMo")}</option
                  ><option value="minimax">{t("Direct MiniMax")}</option
                  ></select
                ><small
                  >{openAiCompatibleTemplate === "custom"
                    ? t(
                        "Use the exact base URL and model identifiers supplied by this endpoint.",
                      )
                    : openAiCompatibleTemplate === "mimo"
                      ? t(
                          "A convenience template over OpenAI-compatible transport. Token Plan users can override the base URL or API key; Pandary preserves exact provider-scoped model IDs and discovers /models.",
                        )
                      : t(
                          "A convenience template over OpenAI-compatible transport. Pandary preserves exact provider-scoped model IDs and discovers /models. MiniMax M3 supports an exact image-detail adapter after its model ID and Chat Completions dialect are selected; other MiniMax models remain provider-native.",
                        )}</small
                ></label
              >{/if}
            {#if providerType !== "vertex"}<label class="field"
                ><span
                  >{providerType === "openai"
                    ? t("Base URL — leave empty for the official API")
                    : providerType === "opencode_go"
                      ? t("Base URL — leave empty for official Zen Go")
                      : t("Base URL")}</span
                ><input
                  class="input"
                  aria-label={t("Provider base URL")}
                  bind:value={baseUrl}
                  required={![
                    "openai",
                    "anthropic",
                    "openrouter",
                    "opencode_go",
                  ].includes(providerType)}
                  placeholder="https://api.example/v1"
                /><small
                  ><Rich
                    parts={rich(
                      "Include the provider API prefix, normally <code>/v1</code>. Pandary appends the operation path.",
                    )}
                  /></small
                ></label
              >{:else}<VertexProjectFields
                {authStrategy}
                bind:project
                bind:location
              />{/if}
            {#if providerType === "opencode_go"}<div
                class="embedding-profile-note"
              >
                <CircleAlert size={17} />
                <p>
                  <Rich
                    parts={rich(
                      "OpenCode Go uses its official Zen Go URL by default and uses the configured URL for <code>/models</code>. You may replace it for another compatible endpoint. Documented model IDs select their exact dialect; choose a dialect explicitly for an unfamiliar ID.",
                    )}
                  />
                </p>
              </div>{:else if providerType === "llama_cpp"}<div
                class="embedding-profile-note"
              >
                <CircleAlert size={17} />
                <p>
                  <Rich
                    parts={rich(
                      "Vision budgets are configured on the llama.cpp server with <code>--image-min-tokens</code> and <code>--image-max-tokens</code>. For Gemma 4, <code>max_soft_tokens</code> belongs to the model server (70, 140, 280 by default, 560, or 1,120); Qwen vision pixel/token limits also stay on the server.",
                    )}
                  />
                </p>
              </div>{:else if providerType === "lm_studio"}<div
                class="embedding-profile-note"
              >
                <CircleAlert size={17} />
                <p>
                  {t(
                    "LM Studio can serve vision models, but its image resolution/detail behaviour remains provider-native. Pandary discovers the local catalogue and will not send an undocumented OpenAI detail field.",
                  )}
                </p>
              </div>{/if}
            <div class="two-column">
              <label class="field"
                ><span>{t("Authentication")}</span><select
                  class="select"
                  value={authStrategy}
                  onchange={(event) => {
                    authStrategy = event.currentTarget
                      .value as typeof authStrategy;
                    syncServiceAccountProject();
                  }}
                  >{#if providerType !== "vertex"}<option value="api_key"
                      >{t("API key")}</option
                    >{/if}<option value="bearer_token"
                    >{t("Bearer token")}</option
                  >{#if providerType === "vertex"}<option
                      value="service_account"
                      >{t("Service account JSON")}</option
                    >{/if}<option value="none">{t("None")}</option></select
                ></label
              ><label class="field"
                ><span
                  >{authStrategy === "service_account"
                    ? t("Service account JSON")
                    : t("Secret")}</span
                >{#if authStrategy === "service_account"}<textarea
                    class="textarea credential-field"
                    value={credential}
                    oninput={(event) => {
                      credential = event.currentTarget.value;
                      syncServiceAccountProject();
                    }}
                    aria-invalid={credentialError ? "true" : undefined}
                    placeholder={t("Paste the JSON object")}
                  ></textarea>{#if credentialError}<small class="field-error"
                      >{credentialError}</small
                    >{:else}<small
                      >{t(
                        "The project ID is extracted locally before the encrypted credential is sent.",
                      )}</small
                    >{/if}{:else}<input
                    class="input"
                    bind:value={credential}
                    type="password"
                    autocomplete="off"
                    disabled={authStrategy === "none"}
                    placeholder={t("Stored encrypted; never returned")}
                  />{/if}</label
              >
            </div>
            {#if providerType === "anthropic"}<label class="field"
                ><span>{t("Anthropic API version")}</span><input
                  class="input"
                  bind:value={anthropicVersion}
                  required
                /><small
                  ><Rich
                    parts={rich(
                      "Sent as the required <code>anthropic-version</code> header.",
                    )}
                  /></small
                ></label
              >{/if}
            {#if providerType === "openrouter"}
              <fieldset class="provider-options">
                <legend>{t("OpenRouter attribution and routing")}</legend>
                <div class="two-column">
                  <label class="field"
                    ><span>{t("Site URL")} <small>{t("optional")}</small></span
                    ><input
                      class="input"
                      bind:value={httpReferer}
                      type="url"
                      placeholder="https://pandary.example"
                    /></label
                  ><label class="field"
                    ><span>{t("Application title")}</span><input
                      class="input"
                      bind:value={appTitle}
                      placeholder="Pandary"
                    /></label
                  >
                </div>
                <div class="two-column">
                  <label class="field"
                    ><span>{t("Data collection")}</span><select
                      class="select"
                      bind:value={openRouterDataCollection}
                      ><option value="deny"
                        >{t("Deny provider data collection")}</option
                      ><option value="allow">{t("Allow")}</option></select
                    ></label
                  ><label class="field"
                    ><span>{t("Sort endpoints by")}</span><select
                      class="select"
                      bind:value={openRouterSort}
                      ><option value="">{t("OpenRouter default")}</option
                      ><option value="price">{t("Price")}</option><option
                        value="throughput">{t("Throughput")}</option
                      ><option value="latency">{t("Latency")}</option></select
                    ></label
                  >
                </div>
                <label class="field"
                  ><span
                    >{t("Preferred provider order")}
                    <small>{t("comma-separated slugs, optional")}</small></span
                  ><input
                    class="input"
                    bind:value={openRouterOrder}
                    placeholder="anthropic, google, openai"
                  /></label
                >
                <div class="compact-checks">
                  <label
                    ><input
                      type="checkbox"
                      bind:checked={openRouterUserCatalogue}
                    />
                    {t("Account-filtered model catalogue")}</label
                  ><label
                    ><input
                      type="checkbox"
                      bind:checked={openRouterAllowFallbacks}
                    />
                    {t("Allow fallbacks")}</label
                  ><label
                    ><input
                      type="checkbox"
                      bind:checked={openRouterRequireParameters}
                    />
                    {t("Require requested parameters")}</label
                  ><label
                    ><input type="checkbox" bind:checked={openRouterZdr} />
                    {t("Zero-data-retention endpoints only")}</label
                  >
                </div>
                <details class="advanced-options">
                  <summary
                    >{t(
                      "Advanced provider filters, performance, and cost",
                    )}</summary
                  >
                  <div class="advanced-options-body">
                    <div class="two-column">
                      <label class="field"
                        ><span
                          >{t("Allow only providers")}
                          <small>{t("comma-separated slugs")}</small></span
                        ><input
                          class="input"
                          bind:value={openRouterOnly}
                          placeholder="google, anthropic"
                        /></label
                      ><label class="field"
                        ><span
                          >{t("Ignore providers")}
                          <small>{t("comma-separated slugs")}</small></span
                        ><input
                          class="input"
                          bind:value={openRouterIgnore}
                          placeholder="provider-to-skip"
                        /></label
                      >
                    </div>
                    <label class="field"
                      ><span
                        >{t("Accepted quantizations")}
                        <small>{t("comma-separated")}</small></span
                      ><input
                        class="input"
                        bind:value={openRouterQuantizations}
                        placeholder="fp8, fp16, bf16"
                      /></label
                    >
                    <div class="two-column">
                      <label class="field"
                        ><span
                          >{t("Preferred minimum throughput")}
                          <small>{t("tokens/second, p50")}</small></span
                        ><input
                          class="input"
                          bind:value={openRouterMinThroughput}
                          type="number"
                          min="0"
                          step="any"
                          placeholder={t("No preference")}
                        /></label
                      ><label class="field"
                        ><span
                          >{t("Preferred maximum latency")}
                          <small>{t("seconds, p50")}</small></span
                        ><input
                          class="input"
                          bind:value={openRouterMaxLatency}
                          type="number"
                          min="0"
                          step="any"
                          placeholder={t("No preference")}
                        /></label
                      >
                    </div>
                    <div class="two-column">
                      <label class="field"
                        ><span
                          >{t("Maximum prompt price")}
                          <small>{t("USD / million tokens")}</small></span
                        ><input
                          class="input"
                          bind:value={openRouterMaxPromptPrice}
                          type="number"
                          min="0"
                          step="any"
                          placeholder={t("No ceiling")}
                        /></label
                      ><label class="field"
                        ><span
                          >{t("Maximum completion price")}
                          <small>{t("USD / million tokens")}</small></span
                        ><input
                          class="input"
                          bind:value={openRouterMaxCompletionPrice}
                          type="number"
                          min="0"
                          step="any"
                          placeholder={t("No ceiling")}
                        /></label
                      >
                    </div>
                    <label class="check-field"
                      ><input
                        type="checkbox"
                        bind:checked={openRouterEnforceDistillableText}
                      /><span
                        ><b>{t("Require distillable-text permission")}</b><small
                          >{t(
                            "Use only endpoints whose model terms permit text distillation.",
                          )}</small
                        ></span
                      ></label
                    >
                  </div>
                </details>
              </fieldset>
            {/if}
            <div class="two-column">
              <label class="field"
                ><span>{t("Timeout seconds")}</span><input
                  class="input"
                  bind:value={timeoutSeconds}
                  type="number"
                  min="1"
                  max="600"
                /></label
              ><label class="field"
                ><span>{t("Concurrency limit")}</span><input
                  class="input"
                  bind:value={concurrencyLimit}
                  type="number"
                  min="1"
                  max="100"
                /><small
                  >{providerType === "llama_cpp"
                    ? t(
                        "Do not exceed the server slot count; the tested RX 480 profile is fastest at one.",
                      )
                    : providerType === "vertex"
                      ? t(
                          "Four concurrent Gemini embedding requests were validated without retries.",
                        )
                      : t(
                          "Maximum simultaneous work assigned to this provider.",
                        )}</small
                ></label
              >
            </div>
            <details class="advanced-options provider-budget-create">
              <summary>{t("Usage guardrails")}</summary>
              <div class="advanced-options-body">
                <div class="two-column">
                  <label class="field"
                    ><span>{t("Policy mode")}</span><select
                      class="select"
                      bind:value={budgetEnforcementMode}
                      ><option value="observe">{t("Observe only")}</option
                      ><option value="enforce"
                        >{t("Enforce before each call")}</option
                      ></select
                    ><small
                      >{t(
                        "Observe records every decision without refusing work. Switch to enforce after checking realistic reservations.",
                      )}</small
                    ></label
                  ><label class="field"
                    ><span
                      >{t("Minimum reservation")}
                      <small>{t("USD per unpriced call")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetMinimumCostUsd}
                      type="number"
                      min="0"
                      step="0.000001"
                    /></label
                  >
                </div>
                <div class="two-column">
                  <label class="field"
                    ><span
                      >{t("Requests per minute")}
                      <small>{t("optional")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetRequestsPerMinute}
                      type="number"
                      min="1"
                      placeholder={t("Provider default")}
                    /></label
                  ><label class="field"
                    ><span
                      >{t("Tokens per minute")}
                      <small>{t("optional")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetTokensPerMinute}
                      type="number"
                      min="1"
                      placeholder={t("Provider default")}
                    /></label
                  >
                </div>
                <div class="two-column">
                  <label class="field"
                    ><span
                      >{t("Daily spend limit")}
                      <small>{t("USD, optional")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetDailySpendUsd}
                      type="number"
                      min="0"
                      step="0.01"
                      placeholder={t("Unlimited")}
                    /></label
                  ><label class="field"
                    ><span
                      >{t("Monthly spend limit")}
                      <small>{t("USD, optional")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetMonthlySpendUsd}
                      type="number"
                      min="0"
                      step="0.01"
                      placeholder={t("Unlimited")}
                    /></label
                  >
                </div>
                <label class="check-field"
                  ><input
                    type="checkbox"
                    bind:checked={budgetDenyUnpriced}
                  /><span
                    ><b>{t("Deny unpriced calls when a spend cap is active")}</b
                    ><small
                      >{t(
                        "Add endpoint pricing or a conservative minimum reservation before enforcing a dollar cap.",
                      )}</small
                    ></span
                  ></label
                >
              </div>
            </details>
            {#if ["lm_studio", "llama_cpp", "openai_compatible"].includes(providerType)}<label
                class="check-field"
                ><input type="checkbox" bind:checked={allowPrivate} /><span
                  ><b>{t("Allow a private-network endpoint")}</b><small
                    ><Rich
                      parts={rich(
                        "Required for a LAN or host service. On an installed server, <code>host.docker.internal</code> means the machine Pandary runs on.",
                      )}
                    /></small
                  ></span
                ></label
              >{/if}
            <div class="modal-actions">
              <button
                class="button ghost"
                type="button"
                onclick={() => (modal = null)}>{t("Cancel")}</button
              ><button
                class="button primary"
                type="submit"
                disabled={busyId === "new-provider"}
                >{#if busyId === "new-provider"}<LoaderCircle
                    class="spin"
                    size={16}
                  />{/if}
                {t("Save provider")}</button
              >
            </div>
          </form>
        {:else if modal === "credentials" && credentialRotationProvider}
          <form class="modal-form" onsubmit={rotateCredentials}>
            <p class="muted small-copy">
              {t(
                "The replacement is write-only. Pandary keeps this provider’s endpoint, transport, models, roles, workflow assignments, and active setup unchanged until the replacement credential passes its bounded validation.",
              )}
            </p>
            <div class="provider-profile-note">
              <Cpu size={17} /><span
                ><b>{credentialRotationProvider.display_name}</b><small
                  >{t(
                    "{providerType} · {authStrategy} · current version {version}",
                    {
                      providerType: credentialRotationProvider.provider_type,
                      authStrategy:
                        authStrategyLabels[
                          credentialRotationProvider.auth_strategy
                        ] ??
                        credentialRotationProvider.auth_strategy.replaceAll(
                          "_",
                          " ",
                        ),
                      version: credentialRotationProvider.version,
                    },
                  )}</small
                ></span
              >
            </div>
            <label class="field"
              ><span
                >{credentialRotationProvider.auth_strategy === "service_account"
                  ? t("Replacement service account JSON")
                  : credentialRotationProvider.auth_strategy === "bearer_token"
                    ? t("Replacement bearer token")
                    : t("Replacement API key")}</span
              >{#if credentialRotationProvider.auth_strategy === "service_account"}<textarea
                  class="textarea credential-field"
                  aria-label={t("Replacement service account JSON")}
                  value={credential}
                  oninput={(event) => {
                    credential = event.currentTarget.value;
                    credentialError = "";
                  }}
                  aria-invalid={credentialError ? "true" : undefined}
                  required
                  placeholder={t("Paste the JSON object")}
                ></textarea>{#if credentialError}<small class="field-error"
                    >{credentialError}</small
                  >{:else}<small
                    >{t(
                      "The service account JSON is parsed locally before it is sent for validation.",
                    )}</small
                  >{/if}{:else}<input
                  class="input"
                  aria-label={t("Replacement secret")}
                  bind:value={credential}
                  type="password"
                  autocomplete="off"
                  required
                  placeholder={t("Stored encrypted; never returned")}
                />{/if}</label
            >
            <div class="safety-note">
              <CircleAlert size={17} />
              <p>
                {t(
                  "Model and workflow assignments do not change. After Pandary confirms the new credential, revoke the old key with its external provider; Pandary cannot do that for you.",
                )}
              </p>
            </div>
            <div class="modal-actions">
              <button
                class="button ghost"
                type="button"
                onclick={() => (modal = null)}>{t("Cancel")}</button
              ><button
                class="button primary"
                type="submit"
                disabled={busyId ===
                  `credentials-${credentialRotationProvider.id}`}
                >{#if busyId === `credentials-${credentialRotationProvider.id}`}<LoaderCircle
                    class="spin"
                    size={16}
                  />{/if}
                {t("Validate and replace")}</button
              >
            </div>
          </form>
        {:else if modal === "budget"}
          {#if budgetLoading}
            <div class="budget-loading">
              <LoaderCircle class="spin" size={22} />
              {t("Loading durable usage…")}
            </div>
          {:else}
            <form class="modal-form" onsubmit={saveBudget}>
              {#if budgetUsage}<div class="budget-overview">
                  <span
                    ><b
                      >{budgetUsage.requests_last_minute.toLocaleString(
                        locale(),
                      )}</b
                    ><small>{t("requests · last minute")}</small></span
                  ><span
                    ><b
                      >{budgetUsage.tokens_last_minute.toLocaleString(
                        locale(),
                      )}</b
                    ><small>{t("tokens · last minute")}</small></span
                  ><span
                    ><b>{formatUsd(budgetUsage.spent_today_usd)}</b><small
                      >{budgetUsage.remaining_today_usd === null
                        ? t("accounted today · Unlimited left")
                        : t("accounted today · {remainingToday} left", {
                            remainingToday: formatUsd(
                              budgetUsage.remaining_today_usd,
                            ),
                          })}</small
                    ></span
                  ><span
                    ><b>{formatUsd(budgetUsage.spent_month_usd)}</b><small
                      >{budgetUsage.remaining_month_usd === null
                        ? t("accounted this month · Unlimited left")
                        : t("accounted this month · {remainingMonth} left", {
                            remainingMonth: formatUsd(
                              budgetUsage.remaining_month_usd,
                            ),
                          })}</small
                    ></span
                  ><span
                    ><b>{budgetUsage.active_reservations}</b><small
                      >{t("active reservations")}</small
                    ></span
                  ><span class:danger-metric={budgetUsage.denied_today > 0}
                    ><b>{budgetUsage.denied_today}</b><small
                      >{t("denied today")}</small
                    ></span
                  >
                </div>{/if}
              <div
                class:enforcing={budgetEnforcementMode === "enforce"}
                class="budget-mode-note"
              >
                <Gauge size={18} /><span
                  ><b
                    >{budgetEnforcementMode === "enforce"
                      ? t("Enforcement is active")
                      : t("Observation mode")}</b
                  ><small
                    >{budgetEnforcementMode === "enforce"
                      ? t(
                          "Pandary reserves capacity and estimated cost transactionally before external I/O.",
                        )
                      : t(
                          "Pandary records would-be denials so limits can be tuned without interrupting ingestion.",
                        )}</small
                  ></span
                >
              </div>
              <div class="two-column">
                <label class="field"
                  ><span>{t("Policy mode")}</span><select
                    class="select"
                    bind:value={budgetEnforcementMode}
                    ><option value="observe">{t("Observe only")}</option><option
                      value="enforce">{t("Enforce before each call")}</option
                    ></select
                  ></label
                ><label class="field"
                  ><span
                    >{t("Minimum reservation")}
                    <small>{t("USD per unpriced call")}</small></span
                  ><input
                    class="input"
                    bind:value={budgetMinimumCostUsd}
                    type="number"
                    min="0"
                    step="0.000001"
                  /><small
                    >{t(
                      "Useful for providers whose response does not expose cost or whose endpoint has no price table.",
                    )}</small
                  ></label
                >
              </div>
              <fieldset class="provider-options">
                <legend>{t("Aggregate provider rates")}</legend>
                <div class="two-column">
                  <label class="field"
                    ><span
                      >{t("Requests per minute")}
                      <small>{t("optional")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetRequestsPerMinute}
                      type="number"
                      min="1"
                      placeholder={t("Unlimited")}
                    /></label
                  ><label class="field"
                    ><span
                      >{t("Tokens per minute")}
                      <small>{t("optional")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetTokensPerMinute}
                      type="number"
                      min="1"
                      placeholder={t("Unlimited")}
                    /></label
                  >
                </div>
                <small class="fieldset-note"
                  >{t(
                    "Endpoint-specific rate limits can be stricter. All generation, embedding, indexing, search, and billable model probes share this provider envelope.",
                  )}</small
                >
              </fieldset>
              <fieldset class="provider-options">
                <legend>{t("UTC spend caps")}</legend>
                <div class="two-column">
                  <label class="field"
                    ><span
                      >{t("Daily limit")}
                      <small>{t("USD, optional")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetDailySpendUsd}
                      type="number"
                      min="0"
                      step="0.01"
                      placeholder={t("Unlimited")}
                    /></label
                  ><label class="field"
                    ><span
                      >{t("Calendar-month limit")}
                      <small>{t("USD, optional")}</small></span
                    ><input
                      class="input"
                      bind:value={budgetMonthlySpendUsd}
                      type="number"
                      min="0"
                      step="0.01"
                      placeholder={t("Unlimited")}
                    /></label
                  >
                </div>
                <label class="check-field"
                  ><input
                    type="checkbox"
                    bind:checked={budgetDenyUnpriced}
                  /><span
                    ><b
                      >{t("Deny unpriced calls while a spend cap is active")}</b
                    ><small
                      >{t(
                        "Otherwise an unknown-cost call can pass a dollar cap. Configure endpoint pricing or the minimum reservation above.",
                      )}</small
                    ></span
                  ></label
                >
              </fieldset>
              <fieldset class="provider-options">
                <legend>{t("Conservative token reservation")}</legend>
                <div class="two-column">
                  <label class="field"
                    ><span>{t("Default generated output")}</span><input
                      class="input"
                      bind:value={budgetDefaultOutputTokens}
                      type="number"
                      min="0"
                      max="1000000"
                    /><small
                      >{t(
                        "Reserved when the endpoint request does not provide a smaller explicit bound.",
                      )}</small
                    ></label
                  ><label class="field"
                    ><span>{t("Per-media estimate")}</span><input
                      class="input"
                      bind:value={budgetMediaTokens}
                      type="number"
                      min="0"
                      max="1000000"
                    /><small
                      >{t(
                        "Minimum tokens reserved for each image, audio clip, or document.",
                      )}</small
                    ></label
                  >
                </div>
              </fieldset>
              {#if budgetUsage?.recent_denials.length}<details
                  class="denial-history"
                >
                  <summary
                    >{t("Recent denials ({count})", {
                      count: budgetUsage.recent_denials.length,
                    })}</summary
                  >
                  <div>
                    {#each budgetUsage.recent_denials as denial (denial.id)}<span
                        ><b
                          >{denial.failure_code?.replaceAll("_", " ") ??
                            t("denied")}</b
                        ><small
                          >{denial.failure_detail} · {new Date(
                            denial.reserved_at,
                          ).toLocaleString(locale())}</small
                        ></span
                      >{/each}
                  </div>
                </details>{/if}
              <div class="modal-actions">
                <button
                  class="button ghost"
                  type="button"
                  onclick={() => (modal = null)}>{t("Close")}</button
                ><button
                  class="button primary"
                  type="submit"
                  disabled={busyId === `budget-${budgetProviderId}`}
                  >{#if busyId === `budget-${budgetProviderId}`}<LoaderCircle
                      class="spin"
                      size={16}
                    />{/if}
                  {t("Save guardrails")}</button
                >
              </div>
            </form>
          {/if}
        {:else if modal === "discover"}
          <div class="discovery-panel">
            {#if discoveryLoading}
              <div class="discovery-loading">
                <LoaderCircle class="spin" size={22} /><strong
                  >{t("Fetching the provider catalogue…")}</strong
                ><small
                  >{t(
                    "This reads model metadata only; it does not run inference or download model weights.",
                  )}</small
                >
              </div>
            {:else if discoveryError}
              <div class="discovery-error">
                <CircleAlert size={19} />
                <div>
                  <strong>{t("Catalogue request failed")}</strong>
                  <p>{discoveryError}</p>
                  <a href={resolve("/activity?tab=logs")}
                    >{t("Inspect the structured log")}</a
                  >
                </div>
              </div>
            {:else}
              <div class="discovery-summary">
                <div>
                  <strong>{discoveryDetail}</strong><small
                    >{t(
                      "Selecting a model prefills a draft. Review capabilities, run the bounded probe, then activate it.",
                    )}</small
                  >
                </div>
                {#if discoveryTruncated}<span class="status-pill"
                    >{t("Result limited")}</span
                  >{/if}
              </div>
              <label class="discovery-search"
                ><Search size={17} /><input
                  bind:value={discoveryQuery}
                  aria-label={t("Search provider models")}
                  placeholder={t(
                    "Search model ID, title, owner, or lifecycle…",
                  )}
                /><span>{visibleDiscoveredModels().length}</span></label
              >
              {#if visibleDiscoveredModels().length}
                <div class="discovery-list">
                  {#each visibleDiscoveredModels() as discovered (discovered.provider_model_id)}
                    <article class="discovered-model">
                      <span class="row-copy"
                        ><strong>{discovered.display_name}</strong><code
                          >{discovered.provider_model_id}</code
                        ><small>{discoveredMeta(discovered)}</small></span
                      >{#if configuredRevisions(discovered)}<span
                          class="status-pill positive"
                          >{t("{count} configured", {
                            count: configuredRevisions(discovered),
                          })}</span
                        >{/if}<button
                        class="button small"
                        type="button"
                        onclick={() =>
                          openModel(discoveryProviderId, discovered)}
                        >{t("Configure")}</button
                      >
                    </article>
                  {/each}
                </div>
              {:else}
                <p class="no-models">
                  {t(
                    "No catalogue models match this search. You can still enter an exact provider model ID manually.",
                  )}
                </p>
              {/if}
            {/if}
            <div class="modal-actions">
              <button
                class="button ghost"
                type="button"
                onclick={() => (modal = null)}>{t("Close")}</button
              ><button
                class="button"
                type="button"
                onclick={() => openModel(discoveryProviderId)}
                ><Plus size={15} /> {t("Enter model ID manually")}</button
              >
            </div>
          </div>
        {:else if modal === "activation" && modelActivationTarget}
          {@const target = modelActivationTarget}
          <ModelActivationPreview
            {target}
            current={activeModelForAlias(target)}
            provider={providers.find(
              (item) => item.id === target.connection_id,
            )}
            busy={busyId === target.id}
            oncancel={() => (modal = null)}
            onconfirm={() => void confirmModelActivation()}
          />
        {:else}
          <form class="modal-form" onsubmit={createModel}>
            <div class="model-setup">
              <label class="field"
                ><span>{t("Provider connection")}</span><select
                  class="select"
                  bind:value={modelProviderId}
                  required
                  disabled={modelMode === "successor"}
                  onchange={chooseModelProvider}
                  ><option value="" disabled>{t("Select a connection")}</option
                  >{#each usedProviders as provider (provider.id)}<option
                      value={provider.id}>{provider.display_name}</option
                    >{/each}</select
                >{#if modelMode === "successor"}<small
                    >{t(
                      "The successor keeps this revision’s connection, model ID, and alias identity.",
                    )}</small
                  >{/if}</label
              >
              {#if !isEmbeddingDialect() && compatibleGenerationPresets().length}
                <fieldset class="provider-options generation-options">
                  <legend>{t("Start with a maintained preset")}</legend><label
                    class="field"
                    ><span>{t("Generation model setup")}</span><select
                      class="select"
                      aria-label={t("Generation model setup")}
                      value={modelPresetKey}
                      onchange={(event) =>
                        chooseGenerationPreset(event.currentTarget.value)}
                      ><option value="custom"
                        >{t("Custom / Advanced model")}</option
                      >{#each compatibleGenerationPresets() as preset (preset.key)}<option
                          value={preset.key}>{preset.display_name}</option
                        >{/each}</select
                    ><small
                      >{t(
                        "Maintained presets copy exact verified model values into a new immutable draft. Custom details stay available when needed.",
                      )}</small
                    ></label
                  >{#if modelPresetKey !== "custom"}{@const selectedPreset =
                      modelPresets.find(
                        (preset) => preset.key === modelPresetKey,
                      )}{#if selectedPreset}<div class="provider-profile-note">
                        <CheckCircle2 size={17} /><span
                          ><b>{selectedPreset.display_name}</b><small
                            >{selectedPreset.evidence.verified_at != null
                              ? t(
                                  "Applied model ID {modelId} · {contextLimit} context tokens · {outputLimit} output tokens · verified {verifiedAt}",
                                  {
                                    modelId,
                                    contextLimit:
                                      contextLimit?.toLocaleString(locale()) ??
                                      t("unknown"),
                                    outputLimit:
                                      outputLimit?.toLocaleString(locale()) ??
                                      t("unknown"),
                                    verifiedAt: String(
                                      selectedPreset.evidence.verified_at,
                                    ),
                                  },
                                )
                              : t(
                                  "Applied model ID {modelId} · {contextLimit} context tokens · {outputLimit} output tokens · verified date unavailable",
                                  {
                                    modelId,
                                    contextLimit:
                                      contextLimit?.toLocaleString(locale()) ??
                                      t("unknown"),
                                    outputLimit:
                                      outputLimit?.toLocaleString(locale()) ??
                                      t("unknown"),
                                  },
                                )}</small
                          ></span
                        >
                      </div>{/if}{/if}
                </fieldset>
              {:else if !isEmbeddingDialect()}
                <div class="embedding-profile-note">
                  <CircleAlert size={17} />
                  <p>
                    {t(
                      "No maintained preset is available for this connection and model identity. Enter the Custom / Advanced model details deliberately.",
                    )}
                  </p>
                </div>
              {/if}
              {#if !isEmbeddingDialect() && modelMode === "create"}<div
                  class="model-setup-actions"
                >
                  <button
                    class="button small ghost"
                    type="button"
                    onclick={startEmbeddingEndpoint}
                    >{t("Set up an embedding endpoint")}</button
                  ><small
                    >{t(
                      "Embedding endpoints are configured here, then separately tested and activated as a search projection under Search.",
                    )}</small
                  >
                </div>{/if}
              {#if isEmbeddingDialect()}<div class="embedding-profile-note">
                  <CircleAlert size={17} />
                  <p>
                    {t(
                      "This creates an embedding endpoint only. Search remains unchanged until its separate projection under Search is tested and activated.",
                    )}
                  </p>
                </div>{/if}
            </div>
            <details
              class="advanced-options model-details"
              bind:open={advancedModelDetails}
            >
              <summary>{t("Advanced model details")}</summary
              >{#if advancedModelDetails}<div class="advanced-options-body">
                  {#if modelMode === "successor"}<div
                      class="embedding-profile-note"
                    >
                      <CheckCircle2 size={17} />
                      <p>
                        {modelSuccessorSource === "retired"
                          ? t(
                              "Restore creates a new draft successor from this retired revision. The active revision remains unchanged.",
                            )
                          : t(
                              "Create a new draft successor from this active revision. Saving does not test, activate, archive, or change the current active revision.",
                            )}
                      </p>
                    </div>{/if}
                  <div class="two-column">
                    <label class="field"
                      ><span>{t("API dialect")}</span><select
                        class="select"
                        aria-label={t("API dialect")}
                        value={apiDialectNeedsSelection ? "" : apiDialect}
                        onchange={updateModelDialect}
                        ><option value="" disabled
                          >{t("Select a documented API dialect")}</option
                        ><option value="openai_responses"
                          >OpenAI Responses</option
                        ><option value="openai_chat"
                          >OpenAI Chat Completions</option
                        ><option value="anthropic_messages"
                          >Anthropic Messages</option
                        ><option value="vertex_generate_content"
                          >Vertex generateContent</option
                        ><option value="openai_embeddings"
                          >{t("OpenAI-compatible embeddings")}</option
                        ><option value="vertex_predict"
                          >{t("Vertex predict embeddings (legacy)")}</option
                        ><option value="vertex_embed_content"
                          >{t(
                            "Vertex embedContent (Gemini Embedding 2)",
                          )}</option
                        ></select
                      >{#if apiDialectNeedsSelection}<small
                          >{t(
                            "OpenCode Go did not publish a documented protocol mapping for this model. Select the endpoint dialect before saving.",
                          )}</small
                        >{/if}</label
                    >
                  </div>
                  <div class="two-column">
                    <label class="field"
                      ><span>{t("Provider model ID")}</span><input
                        class="input"
                        aria-label={t("Provider model ID")}
                        value={modelId}
                        oninput={updateManualModelIdentity}
                        onblur={applyDetectedGenerationPreset}
                        required
                        disabled={modelMode === "successor"}
                        placeholder={apiDialect.startsWith("vertex_")
                          ? "gemini-3.6-flash"
                          : t("gpt-… / local alias")}
                      /><small
                        >{apiDialect.startsWith("vertex_")
                          ? t(
                              "Enter only the bare publisher model ID. Pandary constructs the full Vertex resource path.",
                            )
                          : t(
                              "Use the identifier accepted by this endpoint.",
                            )}</small
                      ></label
                    ><label class="field"
                      ><span>{t("Pandary alias")}</span><input
                        class="input"
                        aria-label={t("Pandary alias")}
                        bind:value={modelAlias}
                        required
                        disabled={modelMode === "successor"}
                        placeholder={t("Fast multimodal")}
                      /><small
                        >{t(
                          "Reusing an alias automatically creates its next immutable revision.",
                        )}</small
                      ></label
                    >
                  </div>
                  <div class="two-column">
                    <label class="field"
                      ><span
                        >{t("Context limit")}
                        <small>{t("optional")}</small></span
                      ><input
                        class="input"
                        bind:value={contextLimit}
                        type="number"
                        min="1"
                      /></label
                    ><label class="field"
                      ><span
                        >{t("Output limit")}
                        <small>{t("optional")}</small></span
                      ><input
                        class="input"
                        bind:value={outputLimit}
                        type="number"
                        min="1"
                      /></label
                    >
                  </div>
                  {#if !isEmbeddingDialect()}
                    <fieldset class="provider-options generation-options">
                      <legend>{t("Generation profile")}</legend>
                      <label class="field"
                        ><span>{t("Known model configuration")}</span><select
                          class="select"
                          value={modelPresetKey}
                          onchange={(event) =>
                            chooseGenerationPreset(event.currentTarget.value)}
                          ><option value="custom"
                            >{t("Custom / Advanced model")}</option
                          >{#each compatibleGenerationPresets() as preset (preset.key)}<option
                              value={preset.key}>{preset.display_name}</option
                            >{/each}</select
                        ><small
                          >{t(
                            "Evidence-backed presets fill immutable limits, capability declarations, reasoning mappings, quota behavior, and dated pricing. Roles still select by capability.",
                          )}</small
                        ></label
                      >
                      {#if modelPresetKey !== "custom"}
                        {@const selectedPreset = modelPresets.find(
                          (preset) => preset.key === modelPresetKey,
                        )}
                        {#if selectedPreset}<div class="embedding-profile-note">
                            <CheckCircle2 size={17} />
                            <p>
                              {selectedPreset.evidence.verified_at != null
                                ? t(
                                    "Verified {verifiedAt} · {contextLimit} context tokens · pricing is stored with this endpoint revision.",
                                    {
                                      verifiedAt: String(
                                        selectedPreset.evidence.verified_at,
                                      ),
                                      contextLimit:
                                        selectedPreset.context_limit?.toLocaleString(
                                          locale(),
                                        ) ?? t("unknown"),
                                    },
                                  )
                                : t(
                                    "Verified profile · {contextLimit} context tokens · pricing is stored with this endpoint revision.",
                                    {
                                      contextLimit:
                                        selectedPreset.context_limit?.toLocaleString(
                                          locale(),
                                        ) ?? t("unknown"),
                                    },
                                  )}
                            </p>
                          </div>{/if}
                      {/if}
                      <label class="field"
                        ><span>{t("Structured-output transport")}</span><select
                          class="select"
                          bind:value={structuredOutputMode}
                          ><option
                            value="json_schema"
                            disabled={!structuredOutputModeSupported(
                              "json_schema",
                            )}>{t("JSON Schema guided")}</option
                          ><option
                            value="json_object"
                            disabled={!structuredOutputModeSupported(
                              "json_object",
                            )}>{t("JSON object mode")}</option
                          ><option
                            value="prompt_only"
                            disabled={!structuredOutputModeSupported(
                              "prompt_only",
                            )}>{t("Prompt instruction only")}</option
                          ></select
                        ><small
                          >{structuredOutputMode === "json_schema"
                            ? t(
                                "Sends Pandary’s catalogue schema as guidance to compatible servers. This is the validated LM Studio mode; tolerant parsing still verifies the result.",
                              )
                            : structuredOutputMode === "json_object"
                              ? apiDialect === "vertex_generate_content"
                                ? t(
                                    "Validated Vertex mode. The current full catalogue schema exceeds Vertex’s schema-serving complexity limit.",
                                  )
                                : t(
                                    "Requests a JSON object without imposing a field schema.",
                                  )
                              : t(
                                  "Relies on the Pandary prompt and parser when the provider has no compatible native response-format control.",
                                )}</small
                        ></label
                      >
                      {#if imagePolicyDescriptor && !isEmbeddingDialect() && selectedCapabilities["input.image"]}
                        <fieldset class="provider-options image-policy-options">
                          <legend>{t("Image quality")}</legend>
                          {#if imagePolicyDescriptor.surface === "request" && imagePolicyDescriptor.allowed_intents.length > 1}
                            <label class="field"
                              ><span>{t("Image quality")}</span><select
                                class="select"
                                aria-label={t("Image quality")}
                                value={imageQuality}
                                onchange={(event) =>
                                  setImageQuality(
                                    event.currentTarget.value as ImageIntent,
                                  )}
                                >{#each imagePolicyDescriptor.allowed_intents as intent (intent)}<option
                                    value={intent}
                                    >{imageQualityLabel(intent)}</option
                                  >{/each}</select
                              ><small>{imagePolicyDescriptor.explanation}</small
                              ></label
                            >
                          {:else}
                            <div class="embedding-profile-note">
                              <CircleAlert size={17} />
                              <p>
                                <b>{t("Provider-native image handling")}</b> — {imagePolicyDescriptor.explanation}
                              </p>
                            </div>
                          {/if}
                        </fieldset>
                      {/if}
                      <details class="advanced-model-json">
                        <summary
                          >{t("Advanced immutable configuration")}</summary
                        >
                        <p>
                          {t(
                            "Use the documented Pandary token-pricing schema for cost estimates. Unknown provider counters remain explicitly unpriced.",
                          )}
                        </p>
                        <div class="two-column">
                          <label class="field"
                            ><span>{t("Pricing JSON")}</span><textarea
                              class="textarea model-json"
                              bind:value={pricingJson}
                              spellcheck="false"></textarea></label
                          ><label class="field"
                            ><span>{t("Rate and quota JSON")}</span><textarea
                              class="textarea model-json"
                              bind:value={rateLimitsJson}
                              spellcheck="false"></textarea></label
                          >
                        </div>
                        <div class="two-column">
                          <label class="field"
                            ><span>{t("Reasoning mapping JSON")}</span><textarea
                              class="textarea model-json"
                              bind:value={reasoningMappingJson}
                              spellcheck="false"></textarea></label
                          ><label class="field"
                            ><span>{t("Default request parameters JSON")}</span
                            ><textarea
                              class="textarea model-json"
                              aria-label={t("Default request parameters JSON")}
                              value={generationDefaultsJson}
                              oninput={updateGenerationDefaults}
                              onblur={syncImageQualityFromJson}
                              spellcheck="false"></textarea></label
                          >
                        </div>
                      </details>
                    </fieldset>
                  {/if}
                  {#if isEmbeddingDialect()}
                    <fieldset class="provider-options embedding-options">
                      <legend>{t("Embedding profile")}</legend>
                      <label class="field"
                        ><span>{t("Known model configuration")}</span><select
                          class="select"
                          aria-label={t("Known model configuration")}
                          value={embeddingProfile}
                          onchange={(event) =>
                            applyEmbeddingProfile(
                              event.currentTarget.value as EmbeddingProfile,
                            )}
                          ><option value="custom"
                            >{t("Custom / discovered defaults")}</option
                          ><option value="gemini_embedding_2"
                            >{t(
                              "Gemini Embedding 2 · multimodal · 3,072 dimensions",
                            )}</option
                          ><option value="qwen3_vl_embedding_2b"
                            >{t(
                              "Qwen3-VL Embedding 2B · llama.cpp multimodal · 2,048 dimensions",
                            )}</option
                          ><option value="siglip2_base"
                            >{t(
                              "SigLIP 2 base · local ONNX server · 768 dimensions",
                            )}</option
                          ><option value="qwen3_embedding_06b"
                            >{t(
                              "Qwen3 Embedding 0.6B · text · 1,024 dimensions",
                            )}</option
                          ><option value="qwen3_embedding_4b"
                            >{t(
                              "Qwen3 Embedding 4B · text · 2,560 dimensions",
                            )}</option
                          ><option value="qwen3_embedding_8b"
                            >{t(
                              "Qwen3 Embedding 8B · text · 4,096 dimensions",
                            )}</option
                          ></select
                        ><small
                          >{t(
                            "Profiles fill the provider-specific request shape, asymmetric retrieval prompts, dimensions, context, licence, and declared modality. Every saved endpoint must still pass its probe.",
                          )}</small
                        ></label
                      >
                      {#if embeddingProfile.startsWith("qwen3_embedding_")}<div
                          class="embedding-profile-note"
                        >
                          <CircleAlert size={17} />
                          <p>
                            <Rich
                              parts={rich(
                                "The official Qwen3 text-embedding family is <b>0.6B, 4B, and 8B</b>—there is no text 2B checkpoint. Qwen3-VL Embedding is a separate multimodal family.",
                              )}
                            />
                          </p>
                        </div>{/if}
                      {#if embeddingProfile === "qwen3_vl_embedding_2b"}<div
                          class="embedding-profile-note"
                        >
                          <CircleAlert size={17} />
                          <p>
                            <Rich
                              parts={rich(
                                "This verified 8 GB profile requires a current llama.cpp server, its FP16 <code>mmproj</code>, and <code>LLAMA_MEDIA_MARKER=<__media__></code>. Start it with <code>--embedding --pooling last --ctx-size 8192 --parallel 1</code>. The model supports 32K natively, but the smaller tested window leaves substantially more VRAM for image processing; raise both limits only after a stress test.",
                              )}
                            />
                          </p>
                        </div>{/if}
                      {#if embeddingProfile === "qwen3_vl_embedding_2b" && providers.find((provider) => provider.id === modelProviderId)?.provider_type !== "llama_cpp"}<div
                          class="embedding-profile-note warning"
                        >
                          <CircleAlert size={17} />
                          <p>
                            {t(
                              "This request envelope is a llama.cpp multimodal extension. Select a llama.cpp provider connection unless your custom endpoint implements the same contract.",
                            )}
                          </p>
                        </div>{/if}
                      {#if embeddingProfile === "gemini_embedding_2" && providers.find((provider) => provider.id === modelProviderId)?.provider_type !== "vertex"}<div
                          class="embedding-profile-note warning"
                        >
                          <CircleAlert size={17} />
                          <p>
                            <Rich
                              parts={rich(
                                "Gemini Embedding 2 uses its Vertex <code>embedContent</code> endpoint. Select a Vertex AI provider connection for this profile.",
                              )}
                            />
                          </p>
                        </div>{/if}
                      <div class="two-column">
                        <label class="field"
                          ><span>{t("Native dimensions")}</span><input
                            class="input"
                            bind:value={nativeDimensions}
                            type="number"
                            min="1"
                            placeholder={t("Provider default")}
                          /></label
                        ><label class="field"
                          ><span>{t("Model licence / terms")}</span><input
                            class="input"
                            bind:value={embeddingLicense}
                            placeholder="Apache-2.0"
                          /></label
                        >
                      </div>
                      {#if apiDialect === "openai_embeddings"}
                        <div class="two-column">
                          <label class="field"
                            ><span>{t("Embedding input envelope")}</span><select
                              class="select"
                              bind:value={embeddingInputStyle}
                              ><option value="plain"
                                >{t("Plain text only")}</option
                              ><option value="data_url"
                                >{t("Text or image data URL")}</option
                              ><option value="jina_object"
                                >{t("Jina multimodal object")}</option
                              ><option value="llama_cpp_qwen3_vl"
                                >{t(
                                  "llama.cpp Qwen3-VL multimodal prompt",
                                )}</option
                              ></select
                            ></label
                          ><label class="field"
                            ><span
                              >{t("Requested dimensions")}
                              <small>{t("optional provider parameter")}</small
                              ></span
                            ><input
                              class="input"
                              bind:value={requestedDimensions}
                              type="number"
                              min="1"
                              placeholder={nativeDimensions
                                ? String(nativeDimensions)
                                : t("Native output")}
                            /></label
                          >
                        </div>
                      {:else if apiDialect === "vertex_predict"}
                        <div class="two-column">
                          <label class="field"
                            ><span
                              >{t("Query task type")}
                              <small>{t("optional")}</small></span
                            ><input
                              class="input"
                              bind:value={embeddingQueryTaskType}
                              placeholder="RETRIEVAL_QUERY"
                            /></label
                          ><label class="field"
                            ><span
                              >{t("Document task type")}
                              <small>{t("optional")}</small></span
                            ><input
                              class="input"
                              bind:value={embeddingDocumentTaskType}
                              placeholder="RETRIEVAL_DOCUMENT"
                            /></label
                          >
                        </div>
                        <div class="two-column">
                          <label class="field"
                            ><span
                              >{t("Requested dimensions")}
                              <small>{t("optional")}</small></span
                            ><input
                              class="input"
                              bind:value={requestedDimensions}
                              type="number"
                              min="1"
                            /></label
                          ><label class="check-field inset-check"
                            ><input
                              type="checkbox"
                              bind:checked={embeddingAutoTruncate}
                            /><span
                              ><b>{t("Allow Vertex truncation")}</b><small
                                >{t(
                                  "Truncate an overlong input instead of rejecting it.",
                                )}</small
                              ></span
                            ></label
                          >
                        </div>
                      {:else if apiDialect === "vertex_embed_content"}
                        <div class="two-column">
                          <label class="field"
                            ><span>{t("Embedding endpoint location")}</span
                            ><select
                              class="select"
                              bind:value={vertexEmbeddingLocation}
                              ><option value="global">{t("Global")}</option
                              ><option value="eu"
                                >{t("Europe multi-region")}</option
                              ><option value="us"
                                >{t("United States multi-region")}</option
                              ></select
                            ><small
                              >{t(
                                "Choose where data is stored at rest. Gemini Embedding 2 uses global quotas in every location.",
                              )}</small
                            ></label
                          ><label class="field"
                            ><span>{t("Requested dimensions")}</span><input
                              class="input"
                              bind:value={requestedDimensions}
                              type="number"
                              min="1"
                              max="3072"
                              placeholder="3072"
                            /></label
                          >
                        </div>
                        <div class="compact-checks">
                          <label
                            ><input
                              type="checkbox"
                              bind:checked={embeddingDocumentOcr}
                            />
                            {t("OCR uploaded PDF documents")}</label
                          ><label
                            ><input
                              type="checkbox"
                              bind:checked={embeddingAudioTrackExtraction}
                            />
                            {t("Extract audio tracks from video")}</label
                          >
                        </div>
                        {#if embeddingProfile === "gemini_embedding_2"}<small
                            class="embedding-behaviour"
                            ><Rich
                              parts={rich(
                                "Gemini Embedding 2 shares one 8,192-token window across modalities and silently truncates overlong input; it does not use the legacy Vertex <code>task_type</code> field.",
                              )}
                            /></small
                          >{:else}<label class="check-field"
                            ><input
                              type="checkbox"
                              bind:checked={embeddingAutoTruncate}
                            /><span
                              ><b>{t("Allow input truncation")}</b><small
                                >{t(
                                  "Keep ingestion moving when an input exceeds the endpoint limit.",
                                )}</small
                              ></span
                            ></label
                          >{/if}
                      {/if}
                      <label class="field"
                        ><span
                          >{t("Search-query template")}
                          <small>{t("optional; must contain '{'text'}'")}</small
                          ></span
                        ><textarea
                          class="textarea prompt-template"
                          bind:value={embeddingQueryTemplate}
                          placeholder={t("Instruct: …\nQuery:'{'text'}'")}
                        ></textarea><small
                          >{t(
                            "Applied only to search queries. Pandary keeps query and document formatting deliberately asymmetric.",
                          )}</small
                        ></label
                      >
                      <label class="field"
                        ><span
                          >{t("Catalogue-document template")}
                          <small>{t("optional; must contain '{'text'}'")}</small
                          ></span
                        ><textarea
                          class="textarea prompt-template"
                          bind:value={embeddingDocumentTemplate}
                          placeholder={t(
                            "title: '{'title'}' | text: '{'text'}'",
                          )}></textarea><small
                          ><Rich
                            parts={rich(
                              "<code>'{'title'}'</code> resolves to the catalogue title or <code>none</code>.",
                            )}
                          /></small
                        ></label
                      >
                      <details class="advanced-model-json">
                        <summary
                          >{t(
                            "Endpoint-specific rate and reservation limits",
                          )}</summary
                        >
                        <p>
                          <Rich
                            parts={rich(
                              "Optional JSON keys: <code>requests_per_minute</code>, <code>tokens_per_minute</code>, <code>input_token_reservation</code>, and <code>token_reservation_per_request</code>. These can only tighten the aggregate provider envelope.",
                            )}
                          />
                        </p>
                        <label class="field"
                          ><span>{t("Rate and quota JSON")}</span><textarea
                            class="textarea model-json"
                            bind:value={rateLimitsJson}
                            spellcheck="false"></textarea></label
                        >
                      </details>
                    </fieldset>
                  {/if}
                  <fieldset class="capability-fieldset">
                    <legend>{t("Declared capabilities")}</legend>
                    <div class="capability-checks">
                      {#each capabilitySpecs.filter((spec) => spec.value_type === "boolean") as spec (spec.key)}<label
                          title={spec.description}
                          ><input
                            type="checkbox"
                            bind:checked={selectedCapabilities[spec.key]}
                          /><span
                            >{spec.display_name}<small>{spec.key}</small></span
                          ></label
                        >{/each}
                    </div>
                  </fieldset>
                  <div class="two-column">
                    <label class="field"
                      ><span
                        >{t("Reasoning levels")}
                        <small>{t("comma-separated")}</small></span
                      ><input
                        class="input"
                        bind:value={reasoningLevels}
                        disabled={!selectedCapabilities["reasoning.levels"]}
                      /></label
                    ><label class="field"
                      ><span>{t("Declared context tokens")}</span><input
                        class="input"
                        bind:value={embeddingContext}
                        type="number"
                        min="1"
                        disabled={!selectedCapabilities["context.tokens"]}
                      /></label
                    >
                  </div>
                  <div class="safety-note">
                    <CircleAlert size={17} />
                    <p>
                      {t(
                        "A declaration is not proof. The endpoint test exercises its selected API dialect; a catalogue embedding projection separately verifies dimensions and, for multimodal models, the shared text/image space.",
                      )}
                    </p>
                  </div>
                </div>{/if}
            </details>
            <div class="modal-actions">
              <button
                class="button ghost"
                type="button"
                onclick={() => (modal = null)}>{t("Cancel")}</button
              ><button
                class="button primary"
                type="submit"
                disabled={busyId === "new-model" || apiDialectNeedsSelection}
                >{#if busyId === "new-model"}<LoaderCircle
                    class="spin"
                    size={16}
                  />{/if}{modelMode === "successor"
                  ? t("Create successor draft")
                  : t("Create model draft")}</button
              >
            </div>
          </form>
        {/if}
      </div>
    </Dialog>{/key}
{/if}

<style>
  .provider-settings {
    min-width: 0;
    container-type: inline-size;
  }
  .settings-card {
    margin-top: 1rem;
  }
  .settings-loading {
    display: flex;
    min-height: 10rem;
    align-items: center;
    justify-content: center;
    gap: 0.6rem;
    color: var(--muted);
  }
  .empty-configuration {
    display: flex;
    gap: 0.9rem;
    padding: 1.2rem;
  }
  .empty-configuration p {
    max-width: 45rem;
    margin: 0.2rem 0 0.8rem;
    color: var(--muted);
    font-size: 0.8rem;
  }
  .configuration-icon {
    display: grid;
    flex: 0 0 2.7rem;
    width: 2.7rem;
    height: 2.7rem;
    place-items: center;
    border-radius: 0.75rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .quick-provider {
    display: flex;
    flex-wrap: wrap;
    gap: 0.45rem;
  }
  .provider-block + .provider-block {
    border-top: 1px solid var(--line);
  }
  .provider-row {
    display: flex;
    width: 100%;
    min-height: 5rem;
    align-items: center;
    gap: 0.9rem;
    padding: 0.9rem 1.2rem;
    border: 0;
    background: transparent;
    color: inherit;
    cursor: pointer;
    text-align: left;
  }
  .provider-row:hover {
    background: var(--raised);
  }
  .provider-logo {
    display: grid;
    flex: 0 0 2.7rem;
    width: 2.7rem;
    height: 2.7rem;
    place-items: center;
    border-radius: 0.75rem;
    background: #252329;
    color: #fff;
    font-size: 0.9rem;
    font-weight: 780;
  }
  .provider-logo.vertex {
    background: linear-gradient(135deg, #5074da, #9b68bb);
  }
  .provider-logo.compatible {
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.68rem;
  }
  .provider-detail {
    padding: 0 1.2rem 1.2rem 4.8rem;
  }
  .provider-facts {
    display: flex;
    flex-wrap: wrap;
    gap: 0.6rem;
    margin-bottom: 0.7rem;
  }
  .provider-facts span {
    display: grid;
    min-width: 8rem;
    padding: 0.55rem 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .provider-facts :global(b) {
    color: var(--ink);
    font-size: 0.66rem;
    text-transform: uppercase;
  }
  .provider-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    margin-bottom: 0.8rem;
  }
  .model-list {
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .model-row {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.7rem;
    padding: 0.7rem;
    background: var(--raised);
  }
  .model-row + .model-row {
    border-top: 1px solid var(--line);
  }
  .capability-line {
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem;
    margin-top: 0.2rem;
  }
  .capability-line span {
    padding: 0.12rem 0.35rem;
    border-radius: 99px;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.58rem;
  }
  .model-actions {
    display: flex;
    gap: 0.35rem;
  }
  .model-probe-failure {
    margin-top: 0.3rem;
    color: var(--danger);
    font-size: 0.65rem;
  }
  .model-probe-failure a {
    color: inherit;
    font-weight: 700;
  }
  .no-models {
    margin: 0;
    padding: 0.8rem;
    border: 1px dashed var(--line);
    border-radius: 0.65rem;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .capability-catalogue {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 1rem;
    padding: 1rem 1.2rem 1.2rem;
    border-top: 1px solid var(--line);
  }
  .capability-catalogue > div {
    display: grid;
    align-content: start;
    gap: 0.35rem;
  }
  .capability-catalogue > div > strong {
    color: var(--muted);
    font-size: 0.65rem;
    letter-spacing: 0.08em;
    text-transform: uppercase;
  }
  .capability-catalogue span {
    display: grid;
    padding: 0.45rem 0.55rem;
    border: 1px solid var(--line);
    border-radius: 0.55rem;
    background: var(--raised);
    font-size: 0.72rem;
  }
  .capability-catalogue small {
    color: var(--muted);
    font-size: 0.58rem;
  }
  .modal {
    width: min(100%, 48rem);
    max-height: calc(100vh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  .modal .eyebrow {
    margin-bottom: 0.2rem;
  }
  .modal-form {
    display: grid;
    gap: 0.78rem;
    padding: 1rem 1.15rem 1.15rem;
  }
  .modal-form .field {
    gap: 0.28rem;
  }
  .modal-form .field > small {
    line-height: 1.35;
  }
  .budget-loading {
    display: grid;
    min-height: 16rem;
    place-items: center;
    align-content: center;
    gap: 0.45rem;
    color: var(--muted);
  }
  .budget-overview {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 0.55rem;
  }
  .budget-overview span {
    display: grid;
    min-width: 0;
    gap: 0.08rem;
    padding: 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .budget-overview b {
    font-size: 0.95rem;
    font-variant-numeric: tabular-nums;
  }
  .budget-overview small {
    overflow: hidden;
    color: var(--muted);
    font-size: 0.62rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .budget-overview .danger-metric {
    border-color: color-mix(in srgb, var(--danger) 30%, var(--line));
    color: var(--danger);
  }
  .budget-mode-note {
    display: flex;
    gap: 0.65rem;
    align-items: center;
    padding: 0.75rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--raised);
    color: var(--muted);
  }
  .budget-mode-note.enforcing {
    border-color: color-mix(in srgb, var(--accent) 28%, var(--line));
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .budget-mode-note span {
    display: grid;
    gap: 0.1rem;
  }
  .budget-mode-note b {
    color: var(--ink);
    font-size: 0.76rem;
  }
  .budget-mode-note small,
  .fieldset-note {
    color: var(--muted);
    font-size: 0.66rem;
  }
  .provider-options > .fieldset-note {
    display: block;
    margin-top: -0.25rem;
  }
  .denial-history {
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--raised);
  }
  .denial-history summary {
    padding: 0.7rem;
    color: var(--ink);
    cursor: pointer;
    font-size: 0.72rem;
    font-weight: 700;
  }
  .denial-history > div {
    display: grid;
    border-top: 1px solid var(--line);
  }
  .denial-history span {
    display: grid;
    gap: 0.1rem;
    padding: 0.55rem 0.7rem;
  }
  .denial-history span + span {
    border-top: 1px solid var(--line);
  }
  .denial-history b {
    color: var(--danger);
    font-size: 0.67rem;
  }
  .denial-history small {
    color: var(--muted);
    font-size: 0.62rem;
  }
  .discovery-panel {
    display: grid;
    gap: 0.9rem;
    padding: 1.2rem;
  }
  .discovery-loading {
    display: grid;
    min-height: 12rem;
    place-items: center;
    align-content: center;
    gap: 0.35rem;
    color: var(--muted);
    text-align: center;
  }
  .discovery-loading strong {
    color: var(--ink);
  }
  .discovery-loading small {
    max-width: 30rem;
  }
  .discovery-error {
    display: flex;
    gap: 0.7rem;
    padding: 0.9rem;
    border: 1px solid color-mix(in srgb, var(--danger) 30%, var(--line));
    border-radius: 0.75rem;
    background: color-mix(in srgb, var(--danger) 7%, var(--raised));
    color: var(--danger);
  }
  .discovery-error p {
    margin: 0.2rem 0;
    font-size: 0.76rem;
  }
  .discovery-error a {
    color: inherit;
    font-size: 0.7rem;
    font-weight: 700;
  }
  .discovery-summary {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 0.8rem;
  }
  .discovery-summary > div {
    display: grid;
    gap: 0.2rem;
  }
  .discovery-summary small {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .discovery-search {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    padding: 0.55rem 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
    color: var(--muted);
  }
  .discovery-search:focus-within {
    border-color: var(--accent);
    box-shadow: 0 0 0 2px var(--accent-wash);
  }
  .discovery-search input {
    min-width: 0;
    flex: 1;
    border: 0;
    outline: 0;
    background: transparent;
    color: var(--ink);
    font: inherit;
    font-size: 0.78rem;
  }
  .discovery-search span {
    min-width: 2rem;
    padding: 0.14rem 0.35rem;
    border-radius: 99px;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.62rem;
    text-align: center;
  }
  .discovery-list {
    max-height: min(32rem, 55vh);
    overflow: auto;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .discovered-model {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.7rem;
    padding: 0.7rem;
    background: var(--raised);
  }
  .discovered-model + .discovered-model {
    border-top: 1px solid var(--line);
  }
  .discovered-model code {
    overflow: hidden;
    color: var(--ink);
    font-size: 0.67rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .discovered-model .row-copy > small {
    color: var(--muted);
    font-size: 0.62rem;
  }
  .credential-field {
    min-height: 5rem;
    font-family: ui-monospace, monospace;
    font-size: 0.72rem;
  }
  .field-error {
    color: var(--danger) !important;
  }
  .provider-profile-note {
    display: flex;
    align-items: center;
    gap: 0.65rem;
    padding: 0.7rem 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--raised);
    color: var(--accent);
  }
  .provider-profile-note span {
    display: grid;
    gap: 0.08rem;
    color: var(--ink);
  }
  .provider-profile-note small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .provider-options {
    display: grid;
    gap: 0.85rem;
    padding: 0.9rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .provider-options legend {
    padding: 0 0.35rem;
    color: var(--muted);
    font-size: 0.72rem;
    font-weight: 680;
  }
  .compact-checks {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.45rem;
  }
  .compact-checks label {
    display: flex;
    align-items: flex-start;
    gap: 0.45rem;
    padding: 0.5rem;
    border-radius: 0.55rem;
    background: var(--raised);
    font-size: 0.68rem;
  }
  .compact-checks input {
    margin-top: 0.1rem;
    accent-color: var(--accent);
  }
  .advanced-options {
    border-top: 1px solid var(--line);
  }
  .advanced-options summary {
    padding-top: 0.75rem;
    color: var(--accent-ink);
    cursor: pointer;
    font-size: 0.7rem;
    font-weight: 700;
  }
  .advanced-options-body {
    display: grid;
    gap: 0.8rem;
    padding-top: 0.8rem;
  }
  .model-setup {
    display: grid;
    gap: 0.8rem;
  }
  .model-setup-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.55rem;
    padding: 0.65rem 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .model-setup-actions small {
    flex: 1 1 16rem;
    color: var(--muted);
    font-size: 0.67rem;
  }
  .model-details {
    margin-top: -0.15rem;
  }
  .embedding-options {
    background: color-mix(in srgb, var(--raised) 55%, transparent);
  }
  .generation-options {
    background: color-mix(in srgb, var(--raised) 55%, transparent);
  }
  .advanced-model-json {
    padding-top: 0.2rem;
    border-top: 1px solid var(--line);
  }
  .advanced-model-json summary {
    cursor: pointer;
    color: var(--ink);
    font-size: 0.72rem;
    font-weight: 700;
  }
  .advanced-model-json > p {
    margin: 0.45rem 0 0.7rem;
    color: var(--muted);
    font-size: 0.66rem;
  }
  .model-json {
    min-height: 9rem;
    font-family: ui-monospace, monospace;
    font-size: 0.66rem;
  }
  .embedding-profile-note {
    display: flex;
    gap: 0.55rem;
    padding: 0.7rem;
    border: 1px solid color-mix(in srgb, var(--accent) 20%, var(--line));
    border-radius: 0.65rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .embedding-profile-note.warning {
    border-color: color-mix(in srgb, var(--warning) 30%, var(--line));
    background: var(--warning-wash);
    color: var(--warning);
  }
  .embedding-profile-note p {
    margin: 0;
    color: inherit;
    font-size: 0.7rem;
  }
  .embedding-behaviour {
    display: block;
    padding: 0.6rem 0.7rem;
    border-radius: 0.55rem;
    background: var(--raised);
    color: var(--muted);
    font-size: 0.68rem;
  }
  .prompt-template {
    min-height: 4.5rem;
    font-family: ui-monospace, monospace;
    font-size: 0.7rem;
  }
  .check-field {
    display: flex;
    gap: 0.65rem;
    align-items: flex-start;
  }
  .check-field input {
    margin-top: 0.2rem;
    accent-color: var(--accent);
  }
  .check-field span {
    display: grid;
  }
  .check-field small {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .inset-check {
    align-self: end;
    min-height: 2.55rem;
    padding: 0.45rem 0.55rem;
    border: 1px solid var(--line);
    border-radius: 0.55rem;
    background: var(--raised);
  }
  .capability-fieldset {
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .capability-fieldset legend {
    padding: 0 0.35rem;
    color: var(--muted);
    font-size: 0.72rem;
    font-weight: 680;
  }
  .capability-checks {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 0.4rem;
  }
  .capability-checks label {
    display: flex;
    min-width: 0;
    gap: 0.45rem;
    padding: 0.45rem;
    border-radius: 0.5rem;
    background: var(--raised);
    font-size: 0.7rem;
  }
  .capability-checks input {
    accent-color: var(--accent);
  }
  .capability-checks span {
    display: grid;
    min-width: 0;
  }
  .capability-checks small {
    overflow: hidden;
    color: var(--muted);
    font-size: 0.56rem;
    text-overflow: ellipsis;
  }
  .safety-note {
    display: flex;
    gap: 0.6rem;
    padding: 0.75rem;
    border: 1px solid color-mix(in srgb, var(--warning) 25%, var(--line));
    border-radius: 0.7rem;
    background: var(--warning-wash);
    color: var(--warning);
  }
  .safety-note p {
    margin: 0;
    font-size: 0.72rem;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
  @container (max-width: 52rem) {
    .provider-row {
      flex-wrap: wrap;
    }
    .provider-row .row-copy {
      flex-basis: calc(100% - 5rem);
    }
    .provider-detail {
      padding-left: 1rem;
    }
    .model-row,
    .discovered-model {
      flex-wrap: wrap;
      align-items: flex-start;
    }
    .model-actions {
      width: 100%;
      flex-wrap: wrap;
      margin-left: 0;
    }
    .capability-catalogue,
    .capability-checks,
    .budget-overview {
      grid-template-columns: 1fr 1fr;
    }
  }
  @container (max-width: 34rem) {
    .capability-catalogue,
    .capability-checks,
    .compact-checks,
    .budget-overview {
      grid-template-columns: 1fr;
    }
  }
</style>
