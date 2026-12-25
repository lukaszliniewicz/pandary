import type {
  ModelEndpoint,
  ModelRole,
  ProcessingProfile,
  RoleRevision,
  TaskContract,
} from "$lib/api/types";

export interface StageDraft {
  id: string;
  stableKey: string;
  roleRevisionId: string;
  taskKeys: string[];
  toolPolicyRevisionId: string;
  reasoningPreset: string;
  promptRevision: string;
  schemaRevision: string;
  timeoutSeconds: number;
  maximumAttempts: number;
  stagePolicy: Record<string, unknown>;
}

export type ExecutionPolicy = "unified" | "decomposed" | "adaptive";
export type DecompositionPolicy = "off" | "suggest";
type CapabilityValues = Record<string, unknown>;
export type RoleAssignment = RoleRevision & { role: ModelRole };

function endpointCapabilities(endpoint: ModelEndpoint): CapabilityValues {
  return Object.fromEntries(
    endpoint.capabilities
      .filter((capability) => capability.effective_value !== null)
      .map((capability) => [capability.key, capability.effective_value]),
  );
}

function hasTrueCapability(endpoint: ModelEndpoint, prefix: string): boolean {
  return endpoint.capabilities.some(
    (capability) =>
      capability.key.startsWith(prefix) && capability.effective_value === true,
  );
}

function isEmbeddingOnlyEndpoint(endpoint: ModelEndpoint): boolean {
  return (
    hasTrueCapability(endpoint, "embedding.") &&
    !hasTrueCapability(endpoint, "output.")
  );
}

export function isGenerationEndpoint(endpoint: ModelEndpoint): boolean {
  return (
    !isEmbeddingOnlyEndpoint(endpoint) && hasTrueCapability(endpoint, "output.")
  );
}

export function referencesEmbedding(value: unknown): boolean {
  if (Array.isArray(value)) return value.some(referencesEmbedding);
  if (!isRecord(value)) return false;
  return Object.entries(value).some(
    ([key, nested]) =>
      key.startsWith("embedding.") || referencesEmbedding(nested),
  );
}

export function requirementsMatch(
  endpoint: ModelEndpoint,
  requirements: Record<string, unknown>,
): boolean {
  const capabilities = endpointCapabilities(endpoint);
  const allOf = requirements.all_of;
  if ("all_of" in requirements) {
    if (!isRecord(allOf)) return false;
    if (
      !Object.entries(allOf).every(([key, expected]) =>
        capabilityMatches(capabilities[key], expected),
      )
    ) {
      return false;
    }
  }

  const anyOf = requirements.any_of;
  if ("any_of" in requirements && !Array.isArray(anyOf)) return false;
  return (
    !Array.isArray(anyOf) ||
    anyOf.length === 0 ||
    anyOf.some(
      (option) =>
        isRecord(option) &&
        Object.entries(option).every(([key, expected]) =>
          capabilityMatches(capabilities[key], expected),
        ),
    )
  );
}

function capabilityMatches(actual: unknown, expected: unknown): boolean {
  if (!isRecord(expected)) return actual === expected;
  if ("minimum" in expected) {
    return (
      typeof actual === "number" &&
      typeof expected.minimum === "number" &&
      actual >= expected.minimum
    );
  }
  if ("contains" in expected)
    return Array.isArray(actual) && actual.includes(expected.contains);
  if ("contains_any" in expected) {
    return (
      Array.isArray(actual) &&
      Array.isArray(expected.contains_any) &&
      expected.contains_any.some((value) => actual.includes(value))
    );
  }
  return false;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

interface ProfileDraftMetadata {
  profileKey: string;
  profileName: string;
  profileDescription: string;
  decompositionPolicy: DecompositionPolicy;
}
interface ProfileRevisionDraft {
  executionMode: "provider" | "passive";
  executionPolicy: ExecutionPolicy;
  decompositionPolicy: DecompositionPolicy;
  resourcePolicy: Record<string, unknown>;
}

export function createStageDraft(
  position: number,
  roleRevisionId: string,
  nonEmbeddingTasks: TaskContract[],
  createId: () => string,
): StageDraft {
  return {
    id: createId(),
    stableKey: position === 0 ? "digest" : `stage-${position + 1}`,
    roleRevisionId,
    taskKeys:
      position === 0
        ? nonEmbeddingTasks.slice(0, 4).map((task) => task.key)
        : [],
    toolPolicyRevisionId: "",
    reasoningPreset: "balanced",
    promptRevision: "v1",
    schemaRevision: "v1",
    timeoutSeconds: 90,
    maximumAttempts: 2,
    stagePolicy: {},
  };
}

function clonePolicy(policy: Record<string, unknown>): Record<string, unknown> {
  return JSON.parse(JSON.stringify(policy)) as Record<string, unknown>;
}

export function createSuccessorDraft(
  profile: ProcessingProfile,
  revision: ProcessingProfile["revisions"][number],
  createId: () => string,
) {
  return {
    profileKey: profile.key,
    profileName: profile.display_name,
    profileDescription: profile.description ?? "",
    executionMode: revision.execution_mode ?? "provider",
    executionPolicy: revision.execution_policy,
    decompositionPolicy: revision.decomposition_policy,
    resourcePolicy: clonePolicy(revision.resource_policy),
    stages: revision.stages.map((stage): StageDraft => ({
      id: createId(),
      stableKey: stage.key,
      roleRevisionId: stage.role_revision_id ?? "",
      taskKeys: stage.task_contracts.map((task) => task.key),
      toolPolicyRevisionId: stage.tool_policy_revision_id ?? "",
      reasoningPreset: stage.reasoning_preset,
      promptRevision: stage.prompt_revision,
      schemaRevision: stage.schema_revision,
      timeoutSeconds: stage.timeout_seconds,
      maximumAttempts: stage.maximum_attempts,
      stagePolicy: clonePolicy(stage.stage_policy),
    })),
  };
}

export function buildGuidedProfilePayload(
  {
    profileKey,
    profileName,
    profileDescription,
    decompositionPolicy,
  }: ProfileDraftMetadata,
  roleRevisionId: string,
  selectedTasks: TaskContract[],
  createId: () => string,
) {
  return {
    id: createId(),
    stable_key: profileKey.trim(),
    display_name: profileName.trim(),
    description: profileDescription.trim() || null,
    execution_policy: "unified" as const,
    decomposition_policy: decompositionPolicy,
    resource_policy: { queue_priority: 50 },
    stages: [
      {
        id: createId(),
        stable_key: "digest",
        role_revision_id: roleRevisionId,
        task_contract_keys: selectedTasks
          .filter((task) => task.key !== "document_extract")
          .map((task) => task.key),
        tool_policy_revision_id: null,
        reasoning_preset: "balanced",
        prompt_revision: "v1",
        schema_revision: "v2-documents",
        timeout_seconds: 90,
        maximum_attempts: 2,
        stage_policy: {},
      },
    ],
  };
}

export function buildProfileRevisionPayload(
  {
    executionMode,
    executionPolicy,
    decompositionPolicy,
    resourcePolicy,
  }: ProfileRevisionDraft,
  submittedStages: StageDraft[],
) {
  return {
    execution_mode: executionMode,
    execution_policy: executionPolicy,
    decomposition_policy: decompositionPolicy,
    document_support: resourcePolicy.document_support !== false,
    resource_policy: resourcePolicy,
    stages: submittedStages.map((stage) => ({
      id: stage.id,
      stable_key: stage.stableKey,
      role_revision_id:
        executionMode === "passive" ? null : stage.roleRevisionId,
      task_contract_keys: stage.taskKeys,
      tool_policy_revision_id:
        executionMode === "passive" ? null : stage.toolPolicyRevisionId || null,
      reasoning_preset: stage.reasoningPreset,
      prompt_revision: stage.promptRevision,
      schema_revision: stage.schemaRevision,
      timeout_seconds: stage.timeoutSeconds,
      maximum_attempts: stage.maximumAttempts,
      stage_policy: stage.stagePolicy,
    })),
  };
}
