<script lang="ts">
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import AddMenu from "$lib/components/AddMenu.svelte";
  import Bot from "@lucide/svelte/icons/bot";
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Combine from "@lucide/svelte/icons/combine";
  import GitBranch from "@lucide/svelte/icons/git-branch";
  import Layers3 from "@lucide/svelte/icons/layers-3";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Plus from "@lucide/svelte/icons/plus";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import TestTube2 from "@lucide/svelte/icons/test-tube-2";
  import X from "@lucide/svelte/icons/x";
  import Zap from "@lucide/svelte/icons/zap";
  import { resolve } from "$app/paths";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import { PROVIDER_CALL_TIMEOUT_MS } from "$lib/api/timeouts";
  import { newUuid } from "$lib/browserCrypto";
  import type {
    ModelEndpoint,
    ModelRole,
    ProcessingProfile,
    RoleRevision,
    TaskContract,
    ToolPolicy,
  } from "$lib/api/types";
  import {
    buildGuidedProfilePayload,
    buildProfileRevisionPayload,
    createStageDraft,
    createSuccessorDraft,
    isGenerationEndpoint,
    referencesEmbedding,
    requirementsMatch,
    type StageDraft,
    type ExecutionPolicy,
    type DecompositionPolicy,
    type RoleAssignment,
  } from "$lib/settings/processingProfiles";
  import ProcessingStageEditor from "./ProcessingStageEditor.svelte";
  import ProcessingActivationPreview from "./ProcessingActivationPreview.svelte";
  import { notify } from "$lib/stores/toasts";
  import { t, tc } from "$lib/i18n";

  const lifecycleLabels: Record<string, string> = {
    active: t("active"),
    draft: t("draft"),
    tested: t("tested"),
    retired: t("retired"),
  };
  const executionPolicyLabels: Record<string, string> = {
    unified: t("unified"),
    decomposed: t("decomposed"),
    adaptive: t("adaptive"),
  };
  const reasoningPresetLabels: Record<string, string> = {
    minimal: tc("reasoning", "minimal"),
    fast: t("fast"),
    balanced: t("balanced"),
    careful: t("careful"),
    deep: t("deep"),
  };
  function lifecycleLabel(state: string): string {
    return lifecycleLabels[state] ?? state;
  }
  function executionPolicyLabel(policy: string): string {
    return executionPolicyLabels[policy] ?? policy;
  }
  function reasoningPresetLabel(preset: string): string {
    return reasoningPresetLabels[preset] ?? preset;
  }

  let roles: ModelRole[] = $state([]);
  let models: ModelEndpoint[] = $state([]);
  let tasks: TaskContract[] = $state([]);
  let profiles: ProcessingProfile[] = $state([]);
  let policies: ToolPolicy[] = $state([]);
  let loading = $state(true);
  let loaded = $state(false);
  let loadError = $state("");
  let busyId = $state("");
  let expandedProfile = $state("");
  const rolePrimary: Record<string, string> = $state({});
  const roleFallback: Record<string, string> = $state({});
  let modalOpen = $state(false);
  let modalMode = $state<"guided" | "advanced">("guided");
  let profileMode = $state<"create" | "successor">("create");
  let profileSuccessorSource = $state<"active" | "retired">("active");
  let successorProfile = $state<ProcessingProfile | null>(null);
  let profileActivationPreview = $state<{
    profile: ProcessingProfile;
    revision: ProcessingProfile["revisions"][number];
  } | null>(null);
  let advancedOpen = $state(false);
  let guidedEndpointId = $state("");
  let omissionsConfirmed = $state(false);
  let serverIssues: string[] = $state([]);
  /** A profile this dialog already created; saving again revises it. */
  let savedDraftId: string | null = $state(null);

  let profileKey = $state("fast-capture");
  let profileName = $state("Fast capture");
  let profileDescription = $state(
    "A quick multimodal digest with attributable proposals.",
  );
  let executionMode = $state<"provider" | "passive">("provider");
  let executionPolicy = $state<ExecutionPolicy>("unified");
  let decompositionPolicy = $state<DecompositionPolicy>("suggest");
  let resourcePolicy = $state<Record<string, unknown>>({ queue_priority: 50 });
  let stages: StageDraft[] = $state([]);

  const activeModels = $derived(
    models.filter((model) => model.lifecycle_state === "active"),
  );
  const activeRoleRevisions = $derived(
    roles.flatMap((role) =>
      role.revisions
        .filter((revision) => revision.lifecycle_state === "active")
        .map((revision) => ({ ...revision, role })),
    ),
  );
  const allRoleRevisions = $derived(
    roles.flatMap((role) =>
      role.revisions.map((revision) => ({ ...revision, role })),
    ),
  );
  const activePolicies = $derived(
    policies.filter((policy) => policy.lifecycle_state === "active"),
  );
  const generationEndpoints = $derived(
    activeModels.filter(isGenerationEndpoint),
  );
  const selectedGenerationEndpoint = $derived(
    generationEndpoints.find((endpoint) => endpoint.id === guidedEndpointId),
  );
  const nonEmbeddingTasks = $derived(
    tasks.filter(
      (task) =>
        task.key !== "document_extract" &&
        !referencesEmbedding(task.capability_requirements),
    ),
  );
  const compatibleGuidedTasks = $derived(
    selectedGenerationEndpoint
      ? nonEmbeddingTasks.filter((task) =>
          requirementsMatch(
            selectedGenerationEndpoint,
            task.capability_requirements,
          ),
        )
      : [],
  );
  const unavailableGuidedTasks = $derived(
    selectedGenerationEndpoint
      ? nonEmbeddingTasks.filter(
          (task) =>
            !requirementsMatch(
              selectedGenerationEndpoint,
              task.capability_requirements,
            ),
        )
      : [],
  );
  const canSubmitGuided = $derived(
    Boolean(selectedGenerationEndpoint) &&
      compatibleGuidedTasks.length > 0 &&
      (unavailableGuidedTasks.length === 0 || omissionsConfirmed),
  );

  onMount(() => void load());

  async function load(): Promise<void> {
    loading = true;
    try {
      [roles, models, tasks, profiles, policies] = await Promise.all([
        api<ModelRole[]>("/model-roles"),
        api<ModelEndpoint[]>("/models"),
        api<TaskContract[]>("/task-contracts"),
        api<ProcessingProfile[]>("/processing-profiles"),
        api<ToolPolicy[]>("/tool-policies"),
      ]);
      for (const role of roles) {
        const active = role.revisions.find(
          (revision) => revision.lifecycle_state === "active",
        );
        rolePrimary[role.id] =
          active?.primary_endpoint_id ?? activeModels[0]?.id ?? "";
        roleFallback[role.id] = active?.fallback_endpoint_ids[0] ?? "";
      }
      loaded = true;
      loadError = "";
    } catch (error) {
      loadError = failureReason(error);
    } finally {
      loading = false;
    }
  }

  function endpointName(id: string): string {
    return (
      models.find((model) => model.id === id)?.display_alias ?? id.slice(0, 8)
    );
  }

  function activeRevision(role: ModelRole): RoleRevision | undefined {
    return role.revisions.find(
      (revision) => revision.lifecycle_state === "active",
    );
  }

  async function assignRole(role: ModelRole): Promise<void> {
    const primary = rolePrimary[role.id];
    if (!primary) {
      notify(t("Choose an active primary endpoint first."), "warning");
      return;
    }
    busyId = role.id;
    try {
      const revision = await api<RoleRevision>(
        `/model-roles/${role.id}/revisions`,
        {
          method: "POST",
          json: {
            primary_endpoint_id: primary,
            fallback_endpoint_ids: roleFallback[role.id]
              ? [roleFallback[role.id]]
              : [],
          },
        },
      );
      await api(`/model-roles/${role.id}/revisions/${revision.id}/activate`, {
        method: "POST",
      });
      notify(
        t("{name} assignment activated.", {
          name: role.display_name,
        }),
        "positive",
      );
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not activate role assignment"),
        "danger",
      );
    } finally {
      busyId = "";
    }
  }

  function newStage(position: number): StageDraft {
    return createStageDraft(
      position,
      activeRoleRevisions[0]?.id ?? "",
      nonEmbeddingTasks,
      newUuid,
    );
  }

  function resetProfileDraft(): void {
    profileKey = `capture-${profiles.length + 1}`;
    profileName = profiles.length
      ? `Capture profile ${profiles.length + 1}`
      : "Fast capture";
    profileDescription =
      "A quick multimodal digest with attributable proposals.";
    resourcePolicy = { queue_priority: 50 };
    executionMode = "provider";
    decompositionPolicy = "suggest";
    serverIssues = [];
    savedDraftId = null;
  }

  function openGuidedProfile(): void {
    resetProfileDraft();
    profileMode = "create";
    profileSuccessorSource = "active";
    successorProfile = null;
    guidedEndpointId = generationEndpoints[0]?.id ?? "";
    omissionsConfirmed = false;
    modalMode = "guided";
    modalOpen = true;
  }

  function openAdvancedProfile(): void {
    resetProfileDraft();
    profileMode = "create";
    profileSuccessorSource = "active";
    successorProfile = null;
    executionPolicy = "unified";
    stages = [newStage(0)];
    modalMode = "advanced";
    modalOpen = true;
  }

  function openPassiveProfile(): void {
    openAdvancedProfile();
    executionMode = "passive";
    profileName = "Passive catalogue enrichment";
    profileDescription =
      "External harnesses process queued captures and submit proposals for review.";
  }

  function changeGuidedEndpoint(): void {
    omissionsConfirmed = false;
    serverIssues = [];
  }

  function openAdvanced(): void {
    advancedOpen = true;
    modalOpen = false;
  }

  function roleAssignmentsFor(stage: StageDraft): RoleAssignment[] {
    const selected = allRoleRevisions.find(
      (assignment) => assignment.id === stage.roleRevisionId,
    );
    return selected &&
      !activeRoleRevisions.some((item) => item.id === selected.id)
      ? [selected, ...activeRoleRevisions]
      : activeRoleRevisions;
  }

  function toolPoliciesFor(stage: StageDraft): ToolPolicy[] {
    const selected = policies.find(
      (policy) => policy.id === stage.toolPolicyRevisionId,
    );
    return selected && !activePolicies.some((item) => item.id === selected.id)
      ? [selected, ...activePolicies]
      : activePolicies;
  }

  function openProfileSuccessor(
    profile: ProcessingProfile,
    revision: ProcessingProfile["revisions"][number],
    source: "active" | "retired" = "active",
  ): void {
    profileMode = "successor";
    profileSuccessorSource = source;
    successorProfile = profile;
    const draft = createSuccessorDraft(profile, revision, newUuid);
    profileKey = draft.profileKey;
    profileName = draft.profileName;
    profileDescription = draft.profileDescription;
    executionMode = draft.executionMode;
    executionPolicy = draft.executionPolicy;
    decompositionPolicy = draft.decompositionPolicy;
    resourcePolicy = draft.resourcePolicy;
    stages = draft.stages;
    serverIssues = [];
    savedDraftId = null;
    modalMode = "advanced";
    modalOpen = true;
  }

  function setExecutionPolicy(value: ExecutionPolicy): void {
    executionPolicy = value;
    if (value === "unified") stages = [stages[0] ?? newStage(0)];
  }

  function toggleTask(stage: StageDraft, key: string): void {
    stage.taskKeys = stage.taskKeys.includes(key)
      ? stage.taskKeys.filter((item) => item !== key)
      : [...stage.taskKeys, key];
  }

  async function ensureQuickDigestRevision(
    endpointId: string,
  ): Promise<RoleRevision> {
    const quickDigest = roles.find((role) => role.key === "quick_digest");
    if (!quickDigest)
      throw new Error(
        t(
          "Quick digest is unavailable. Open Advanced to repair role assignments before creating a profile.",
        ),
      );

    const current = activeRevision(quickDigest);
    if (
      current?.primary_endpoint_id === endpointId &&
      current.fallback_endpoint_ids.length === 0
    ) {
      return current;
    }

    let revision: RoleRevision;
    try {
      revision = await api<RoleRevision>(
        `/model-roles/${quickDigest.id}/revisions`,
        {
          method: "POST",
          json: { primary_endpoint_id: endpointId, fallback_endpoint_ids: [] },
        },
      );
    } catch (error) {
      throw new Error(
        error instanceof Error
          ? t(
              "Could not create the Quick digest role revision. No profile was created: {detail}",
              { detail: error.message },
            )
          : t(
              "Could not create the Quick digest role revision. No profile was created: The server did not create the revision.",
            ),
        { cause: error },
      );
    }

    try {
      await api(
        `/model-roles/${quickDigest.id}/revisions/${revision.id}/activate`,
        { method: "POST" },
      );
    } catch (error) {
      throw new Error(
        error instanceof Error
          ? t(
              "Quick digest role revision was created but could not be activated. No profile was created: {detail}",
              { detail: error.message },
            )
          : t(
              "Quick digest role revision was created but could not be activated. No profile was created: The server did not activate the revision.",
            ),
        { cause: error },
      );
    }
    return revision;
  }

  function profilePayload(
    roleRevisionId: string,
    selectedTasks: TaskContract[],
  ) {
    return buildGuidedProfilePayload(
      { profileKey, profileName, profileDescription, decompositionPolicy },
      roleRevisionId,
      selectedTasks,
      newUuid,
    );
  }

  interface NewProfilePayload {
    id: string;
    stable_key: string;
    display_name: string;
    description: string | null;
    execution_mode?: string;
    execution_policy: string;
    decomposition_policy: string;
    resource_policy: Record<string, unknown>;
    stages: Array<Record<string, unknown>>;
  }

  /**
   * Create the profile, or, when this dialog already created it and a later step
   * failed, add the corrected setup to that draft as a new revision. Creating it
   * again would reuse the same key.
   */
  async function saveNewProfile(
    payload: NewProfilePayload,
  ): Promise<{ profileId: string; revisionId: string }> {
    if (savedDraftId) {
      const revision = await api<{ id: string }>(
        `/processing-profiles/${savedDraftId}/revisions`,
        {
          method: "POST",
          json: {
            execution_mode: payload.execution_mode,
            execution_policy: payload.execution_policy,
            decomposition_policy: payload.decomposition_policy,
            resource_policy: payload.resource_policy,
            stages: payload.stages.map((stage) => ({
              ...stage,
              id: newUuid(),
            })),
          },
        },
      );
      return { profileId: savedDraftId, revisionId: revision.id };
    }
    const created = await api<ProcessingProfile>("/processing-profiles", {
      method: "POST",
      json: payload,
    });
    savedDraftId = created.id;
    return { profileId: created.id, revisionId: created.revisions[0].id };
  }

  async function createGuidedProfile(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!selectedGenerationEndpoint || compatibleGuidedTasks.length === 0) {
      notify(
        t(
          "Choose a generation model with at least one available outcome before saving.",
        ),
        "warning",
      );
      return;
    }
    if (unavailableGuidedTasks.length > 0 && !omissionsConfirmed) {
      notify(
        t(
          "Confirm that you want to continue without unavailable outcomes before saving.",
        ),
        "warning",
      );
      return;
    }

    busyId = "new-profile";
    serverIssues = [];
    let created: { profileId: string; revisionId: string } | undefined;
    try {
      const roleRevision = await ensureQuickDigestRevision(
        selectedGenerationEndpoint.id,
      );
      created = await saveNewProfile(
        profilePayload(roleRevision.id, compatibleGuidedTasks),
      );
      const test = await api<{
        valid: boolean;
        issues: Array<{ detail: string }>;
      }>(
        `/processing-profiles/${created.profileId}/revisions/${created.revisionId}/test`,
        { method: "POST", timeoutMs: PROVIDER_CALL_TIMEOUT_MS },
      );
      if (!test.valid) {
        serverIssues = test.issues.map((issue) => issue.detail).filter(Boolean);
        const detail = serverIssues.join("; ");
        notify(
          detail
            ? t("Profile saved as a draft: {detail}", { detail })
            : t(
                "Profile saved as a draft: The server found an incompatibility.",
              ),
          "warning",
          8_000,
        );
        await load();
        return;
      }
      await api(
        `/processing-profiles/${created.profileId}/revisions/${created.revisionId}/activate`,
        { method: "POST" },
      );
      notify(t("Processing profile tested and activated."), "positive");
      modalOpen = false;
      await load();
    } catch (error) {
      const detail = error instanceof Error ? error.message : null;
      if (created) {
        const issue =
          detail !== null
            ? t(
                "Profile draft was saved, but it still needs attention: {detail}",
                { detail },
              )
            : t(
                "Profile draft was saved, but it still needs attention: The server did not complete the request.",
              );
        serverIssues = [issue];
        notify(issue, "warning", 8_000);
        await load();
      } else {
        notify(
          detail ?? t("The server did not complete the request."),
          "danger",
          8_000,
        );
      }
    } finally {
      busyId = "";
    }
  }

  async function enableDocuments(profile: ProcessingProfile): Promise<void> {
    busyId = profile.id;
    try {
      await api(`/processing-profiles/${profile.id}/document-successor`, {
        method: "POST",
      });
      notify(
        t(
          "Document-enabled successor saved. Test and activate the draft under Advanced processing.",
        ),
        "positive",
      );
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : String(error), "danger");
    } finally {
      busyId = "";
    }
  }

  async function createAdvancedProfile(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const submittedStages =
      executionPolicy === "unified" ? stages.slice(0, 1) : stages;
    if (
      submittedStages.some(
        (stage) =>
          (executionMode === "provider" && !stage.roleRevisionId) ||
          stage.taskKeys.length === 0,
      )
    ) {
      notify(
        t("Every stage needs an active role assignment and at least one task."),
        "warning",
      );
      return;
    }
    busyId = "new-profile";
    try {
      const revisionPayload = buildProfileRevisionPayload(
        { executionMode, executionPolicy, decompositionPolicy, resourcePolicy },
        submittedStages,
      );
      if (profileMode === "successor" && successorProfile) {
        await api(`/processing-profiles/${successorProfile.id}/revisions`, {
          method: "POST",
          json: revisionPayload,
        });
        modalOpen = false;
        notify(
          t(
            "Successor draft saved. The current active revision is unchanged. Test the draft next, then Activate it.",
          ),
          "positive",
        );
        await load();
        return;
      }
      const created = await saveNewProfile({
        id: newUuid(),
        stable_key: profileKey.trim(),
        display_name: profileName.trim(),
        description: profileDescription.trim() || null,
        ...revisionPayload,
      });
      const test = await api<{
        valid: boolean;
        issues: Array<{ detail: string }>;
      }>(
        `/processing-profiles/${created.profileId}/revisions/${created.revisionId}/test`,
        { method: "POST", timeoutMs: PROVIDER_CALL_TIMEOUT_MS },
      );
      if (!test.valid) {
        serverIssues = test.issues.map((issue) => issue.detail).filter(Boolean);
        const detail = serverIssues.join("; ");
        notify(
          detail
            ? t("Profile saved as a draft: {detail}", { detail })
            : t(
                "Profile saved as a draft: The server found an incompatibility.",
              ),
          "warning",
          8_000,
        );
        await load();
        return;
      }
      await api(
        `/processing-profiles/${created.profileId}/revisions/${created.revisionId}/activate`,
        { method: "POST" },
      );
      notify(t("Processing profile tested and activated."), "positive");
      modalOpen = false;
      await load();
    } catch (error) {
      let message: string;
      if (profileMode === "successor") {
        message =
          error instanceof Error
            ? t(
                "Could not save successor draft. The current active revision is unchanged. Correct the settings, save a draft, then test and activate it: {message}",
                { message: error.message },
              )
            : t(
                "Could not save successor draft. The current active revision is unchanged. Correct the settings, save a draft, then test and activate it: The server did not complete the request.",
              );
      } else {
        message =
          error instanceof Error
            ? error.message
            : t("Could not create processing profile");
      }
      notify(message, "danger");
    } finally {
      busyId = "";
    }
  }

  async function profileAction(
    profile: ProcessingProfile,
    revisionId: string,
    operation: "test" | "activate",
  ): Promise<void> {
    busyId = revisionId;
    try {
      const result = await api<{
        valid?: boolean;
        issues?: Array<{ detail: string }>;
      }>(
        `/processing-profiles/${profile.id}/revisions/${revisionId}/${operation}`,
        { method: "POST" },
      );
      if (result.valid === false)
        notify(
          result.issues?.map((issue) => issue.detail).join("; ") ||
            t("The profile is incompatible."),
          "danger",
          8_000,
        );
      else
        notify(
          operation === "test"
            ? t("Profile configuration is compatible.")
            : t("Profile revision activated."),
          "positive",
        );
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : operation === "test"
            ? t("Could not test profile")
            : t("Could not activate profile"),
        "danger",
      );
    } finally {
      busyId = "";
    }
  }

  function openProfileActivationPreview(
    profile: ProcessingProfile,
    revision: ProcessingProfile["revisions"][number],
  ): void {
    profileActivationPreview = { profile, revision };
  }

  async function confirmProfileActivation(): Promise<void> {
    const preview = profileActivationPreview;
    if (!preview) return;
    profileActivationPreview = null;
    await profileAction(preview.profile, preview.revision.id, "activate");
  }

  async function useProfileForCapture(
    profile: ProcessingProfile,
  ): Promise<void> {
    busyId = profile.id;
    try {
      await api<ProcessingProfile>(
        `/processing-profiles/${profile.id}/capture-default`,
        { method: "POST" },
      );
      notify(
        t("{name} will be used for new default captures.", {
          name: profile.display_name,
        }),
        "positive",
      );
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not choose the capture processing profile"),
        "danger",
      );
    } finally {
      busyId = "";
    }
  }

  function profileStageAssignment(
    stage: ProcessingProfile["revisions"][number]["stages"][number],
  ): string {
    const assignment = allRoleRevisions.find(
      (candidate) => candidate.id === stage.role_revision_id,
    );
    if (!stage.role_revision_id) return t("External harness");
    if (!assignment)
      return t("Role revision {roleRevisionId}", {
        roleRevisionId: stage.role_revision_id,
      });
    return `${assignment.role.display_name} → ${endpointName(assignment.primary_endpoint_id)}`;
  }

  function profilePricingImplications(
    revision: ProcessingProfile["revisions"][number],
  ): string[] {
    const endpointIds = revision.stages.map(
      (stage) =>
        allRoleRevisions.find(
          (candidate) => candidate.id === stage.role_revision_id,
        )?.primary_endpoint_id,
    );
    return [...new Set(endpointIds.filter((id): id is string => Boolean(id)))]
      .map((endpointId) => models.find((model) => model.id === endpointId))
      .filter((model): model is ModelEndpoint => Boolean(model))
      .map((model) => {
        const pricing = Object.entries(model.pricing)
          .map(
            ([key, value]) =>
              `${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`,
          )
          .join(" · ");
        return pricing
          ? `${model.display_alias} · ${pricing}`
          : t("{model} · no recorded pricing or cost fields", {
              model: model.display_alias,
            });
      });
  }
</script>

<section class="card settings-card">
  <div class="card-header">
    <div>
      <h2>{t("Processing")}</h2>
      <p class="muted small-copy">
        {t(
          "Use a connected model or let an external harness process queued evidence. Results become proposals for review. Search embeddings are configured separately.",
        )}
      </p>
    </div>
    <AddMenu
      label={t("Add processing")}
      disabled={!loaded}
      options={[
        {
          label: t("Connected model"),
          description: t(
            "Process new evidence with a model set up under Models.",
          ),
          onselect: openGuidedProfile,
        },
        {
          label: t("Passive processing"),
          description: t("Queue evidence for an outside agent to process."),
          onselect: openPassiveProfile,
        },
      ]}
    />
  </div>
  {#if loadError}
    <LoadError
      message={t("Could not load the processing setup.")}
      reason={loadError}
      stale={loaded}
      retrying={loading}
      onretry={() => void load()}
    />
  {/if}
  {#if !loaded}
    {#if loading}
      <div class="settings-loading">
        <LoaderCircle class="spin" size={21} />
        {t("Loading processing setup…")}
      </div>
    {/if}
  {:else if profiles.length === 0}
    <div class="empty-profile">
      <Combine size={23} />
      <div>
        <strong>{t("No processing profile yet")}</strong>
        <p>
          {t(
            "Choose a connected model or passive processing to create a capture flow.",
          )}
        </p>
      </div>
    </div>
  {:else}
    <div class="profile-list">
      {#each profiles as profile (profile.id)}
        {@const active = profile.revisions.find(
          (revision) => revision.lifecycle_state === "active",
        )}
        <article class="profile-row">
          <span class="profile-icon"><Layers3 size={18} /></span><span
            class="row-copy"
            ><strong>{profile.display_name}</strong><small
              >{profile.description || t("No description")}</small
            ></span
          ><span class:positive={Boolean(active)} class="status-pill"
            >{active
              ? t("active v{revision}", { revision: active.revision })
              : lifecycleLabel(
                  profile.revisions[0]?.lifecycle_state || "draft",
                )}</span
          >
          {#if profile.is_capture_default}<span class="status-pill accent"
              >{t("Used for capture")}</span
            >{/if}
          {#if active}
            {#if active.execution_mode === "provider" && active.stages.some((stage) => stage.task_contracts.some((task) => task.key === "document_extract") && !stage.role_revision_id)}
              <small class="configuration-warning"
                >{t(
                  "Document capture needs an image-capable model assignment. Ordinary captures can still run.",
                )}</small
              >
            {/if}
            {#if !active.resource_policy.document_support}<button
                class="button small"
                type="button"
                disabled={busyId === profile.id}
                onclick={() => void enableDocuments(profile)}
                >{t("Enable documents")}</button
              >{/if}
            <button
              class="button small"
              type="button"
              onclick={() => openProfileSuccessor(profile, active)}
              >{t("Edit as successor")}</button
            >
            {#if !profile.is_capture_default}<button
                class="button small"
                type="button"
                disabled={busyId === profile.id}
                onclick={() => void useProfileForCapture(profile)}
                >{t("Use for capture")}</button
              >{/if}
          {/if}
        </article>
      {/each}
    </div>
  {/if}
  {#if loaded && generationEndpoints.length === 0 && !profiles.some( (profile) => profile.revisions.some((revision) => revision.lifecycle_state === "active" && revision.execution_mode === "passive") )}
    <div class="configuration-warning">
      <Sparkles size={20} />
      <div>
        <strong>{t("No active generation model")}</strong>
        <p>
          {t(
            "Add a generation model for connected processing, or set up passive processing for an external harness.",
          )}
        </p>
        <a class="button small" href={resolve("/settings?tab=Models")}
          >{t("Open model settings")}</a
        >
      </div>
    </div>
  {/if}
  <div class="advanced-entry">
    <div>
      <strong>{t("Need separate stages or detailed controls?")}</strong><small
        >{t(
          "Advanced keeps the existing role assignments and detailed workflow editor available when you deliberately need them.",
        )}</small
      >
    </div>
    <button
      class="button small"
      type="button"
      aria-expanded={advancedOpen}
      onclick={() => (advancedOpen = !advancedOpen)}
      >{t("Advanced processing")}</button
    >
  </div>
</section>

{#if advancedOpen}
  <section class="card">
    <div class="card-header">
      <div>
        <h2>{t("Role assignments")}</h2>
        <p class="muted small-copy">
          {t(
            "Stable logical roles point at immutable, active endpoint revisions with optional fallbacks.",
          )}
        </p>
      </div>
      <span class="status-pill"
        >{t("{count} active models", { count: activeModels.length })}</span
      >
    </div>
    {#if !loaded}{#if loading}<div class="settings-loading">
          <LoaderCircle class="spin" size={21} />
          {t("Loading roles…")}
        </div>{/if}
    {:else}<div class="role-list">
        {#each roles as role (role.id)}
          {@const current = activeRevision(role)}
          <article class="role-row">
            <span class="role-icon"><Bot size={18} /></span><span
              class="role-copy"
              ><strong>{role.display_name}</strong><small
                >{role.description}</small
              >{#if current}<span class="current-assignment"
                  ><CheckCircle2 size={13} />
                  {endpointName(
                    current.primary_endpoint_id,
                  )}{#if current.fallback_endpoint_ids.length}
                    → {current.fallback_endpoint_ids
                      .map(endpointName)
                      .join(", ")}{/if}</span
                >{/if}</span
            ><label
              ><span>{t("Primary")}</span><select
                class="select"
                bind:value={rolePrimary[role.id]}
                disabled={!activeModels.length}
                ><option value="">{t("Choose endpoint")}</option
                >{#each activeModels as model (model.id)}<option
                    value={model.id}>{model.display_alias}</option
                  >{/each}</select
              ></label
            ><label
              ><span>{t("Fallback")}</span><select
                class="select"
                bind:value={roleFallback[role.id]}
                disabled={!activeModels.length}
                ><option value="">{t("No fallback")}</option
                >{#each activeModels.filter((model) => model.id !== rolePrimary[role.id]) as model (model.id)}<option
                    value={model.id}>{model.display_alias}</option
                  >{/each}</select
              ></label
            ><button
              class="button small"
              type="button"
              disabled={!rolePrimary[role.id] || busyId === role.id}
              onclick={() => assignRole(role)}
              >{#if busyId === role.id}<LoaderCircle
                  class="spin"
                  size={14}
                />{:else}<Zap size={14} />{/if}
              {t("Activate")}</button
            >
          </article>
        {/each}
      </div>{/if}
  </section>

  <section class="card settings-card">
    <div class="card-header">
      <div>
        <h2>{t("Advanced processing workflows")}</h2>
        <p class="muted small-copy">
          {t(
            "Choose separate roles, stages, tools, and routing only when the guided Unified setup is not the right fit.",
          )}
        </p>
      </div>
      <button
        class="button small primary"
        type="button"
        disabled={!loaded}
        onclick={openAdvancedProfile}
        ><Plus size={16} /> {t("Configure advanced workflow")}</button
      >
    </div>
    {#if loaded && profiles.length === 0}<div class="empty-profile">
        <GitBranch size={23} />
        <div>
          <strong>{t("No advanced workflow yet")}</strong>
          <p>
            {t(
              "Use this editor for deliberately decomposed or adaptive processing.",
            )}
          </p>
        </div>
      </div>
    {:else if loaded}<div class="profile-list">
        {#each profiles as profile (profile.id)}
          {@const active = profile.revisions.find(
            (revision) => revision.lifecycle_state === "active",
          )}
          <article class="profile-block">
            <button
              class="profile-row"
              type="button"
              onclick={() =>
                (expandedProfile =
                  expandedProfile === profile.id ? "" : profile.id)}
              ><span class="profile-icon"><Layers3 size={18} /></span><span
                class="row-copy"
                ><strong>{profile.display_name}</strong><small
                  >{profile.description
                    ? t(
                        "{description} · {count, plural, one {# revision} other {# revisions}}",
                        {
                          description: profile.description,
                          count: profile.revisions.length,
                        },
                      )
                    : t(
                        "No description · {count, plural, one {# revision} other {# revisions}}",
                        { count: profile.revisions.length },
                      )}</small
                ></span
              ><span class:positive={Boolean(active)} class="status-pill"
                >{active
                  ? t("active v{revision}", { revision: active.revision })
                  : lifecycleLabel(
                      profile.revisions[0]?.lifecycle_state || "draft",
                    )}</span
              >{#if profile.is_capture_default}<span class="status-pill accent"
                  >{t("Used for capture")}</span
                >{/if}
              >{#if expandedProfile === profile.id}<ChevronDown
                  size={17}
                />{:else}<ChevronRight size={17} />{/if}</button
            >{#if expandedProfile === profile.id}<div class="profile-detail">
                {#each profile.revisions as revision (revision.id)}<article
                    class="revision"
                  >
                    <div class="revision-heading">
                      <strong
                        >{t("Revision {revision}", {
                          revision: revision.revision,
                        })}</strong
                      ><span class="status-pill"
                        >{lifecycleLabel(revision.lifecycle_state)}</span
                      ><span
                        >{executionPolicyLabel(revision.execution_policy)}</span
                      >{#if revision.execution_mode === "passive"}<span
                          >{t("Passive")}</span
                        >{/if}<span
                        >{t("{count, plural, one {# stage} other {# stages}}", {
                          count: revision.stages.length,
                        })}</span
                      >
                      <div>
                        {#if revision.lifecycle_state === "draft"}<button
                            class="button small"
                            type="button"
                            disabled={busyId === revision.id}
                            onclick={() =>
                              profileAction(profile, revision.id, "test")}
                            ><TestTube2 size={14} /> {t("Test")}</button
                          >{/if}{#if revision.lifecycle_state === "tested"}<button
                            class="button small primary"
                            type="button"
                            disabled={busyId === revision.id}
                            onclick={() =>
                              openProfileActivationPreview(profile, revision)}
                            ><Zap size={14} /> {t("Activate")}</button
                          >{/if}{#if revision.lifecycle_state === "active" && !profile.is_capture_default}<button
                            class="button small"
                            type="button"
                            disabled={busyId === profile.id}
                            onclick={() => void useProfileForCapture(profile)}
                            >{t("Use for capture")}</button
                          >{/if}{#if revision.lifecycle_state === "retired"}<button
                            class="button small"
                            type="button"
                            onclick={() =>
                              openProfileSuccessor(
                                profile,
                                revision,
                                "retired",
                              )}>{t("Restore as successor")}</button
                          >{/if}
                      </div>
                    </div>
                    <div class="stage-flow">
                      {#each revision.stages as stage, index (stage.id)}<div
                          class="stage-card"
                        >
                          <span>{index + 1}</span>
                          <div>
                            <strong>{stage.key}</strong><small
                              >{stage.task_contracts
                                .map((task) => task.display_name)
                                .join(" + ")}</small
                            ><small
                              >{activeRoleRevisions.find(
                                (item) => item.id === stage.role_revision_id,
                              )?.role.display_name ||
                                (revision.execution_mode === "passive"
                                  ? t("External harness")
                                  : t("Role revision"))} · {reasoningPresetLabel(
                                stage.reasoning_preset,
                              )}</small
                            >
                          </div>
                        </div>
                        {#if index < revision.stages.length - 1}<ChevronRight
                            size={16}
                          />{/if}{/each}
                    </div>
                  </article>{/each}
              </div>{/if}
          </article>
        {/each}
      </div>{/if}
  </section>
{/if}

{#if modalOpen}
  <Dialog
    labelledby="processing-profile-title"
    busy={Boolean(busyId)}
    onclose={() => (modalOpen = false)}
  >
    <div class="modal card">
      <div class="card-header">
        <div>
          <p class="eyebrow">
            {modalMode === "guided"
              ? t("Guided setup")
              : profileMode === "successor"
                ? t("Successor workflow revision")
                : t("Advanced processing")}
          </p>
          <h2 id="processing-profile-title">
            {modalMode === "guided"
              ? t("Set up Unified processing")
              : profileMode === "successor"
                ? t("Edit processing successor")
                : t("Create a processing profile")}
          </h2>
        </div>
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close")}
          onclick={() => (modalOpen = false)}><X size={18} /></button
        >
      </div>
      {#if modalMode === "guided"}
        {#if generationEndpoints.length === 0}
          <div class="modal-empty">
            <Sparkles size={22} />
            <div>
              <strong>{t("No active generation model")}</strong>
              <p>
                {t(
                  "Activate a model with at least one verified output capability, then return here. Embedding models are set up under Search.",
                )}
              </p>
              <a class="button small" href={resolve("/settings?tab=Models")}
                >{t("Open model settings")}</a
              >
            </div>
          </div>
        {:else}
          <form class="modal-form" onsubmit={createGuidedProfile}>
            <label class="field"
              ><span>{t("Generation model")}</span><select
                id="guided-generation-model"
                class="select"
                aria-label={t("Generation model")}
                bind:value={guidedEndpointId}
                required
                onchange={changeGuidedEndpoint}
                ><option value="" disabled
                  >{t("Select a generation model")}</option
                >{#each generationEndpoints as endpoint (endpoint.id)}<option
                    value={endpoint.id}
                    >{endpoint.display_alias} · {endpoint.provider_model_id}</option
                  >{/each}</select
              ><small
                >{t(
                  "Pandary will add every compatible generation outcome to one call. Embedding endpoints are managed separately.",
                )}</small
              ></label
            >
            <div class="two-column">
              <label class="field"
                ><span>{t("Stable key")}</span><input
                  class="input"
                  bind:value={profileKey}
                  required
                  pattern="[a-z0-9_\-]+"
                /></label
              ><label class="field"
                ><span>{t("Display name")}</span><input
                  class="input"
                  bind:value={profileName}
                  required
                /></label
              >
            </div>
            <label class="field"
              ><span>{t("Description")}</span><input
                class="input"
                bind:value={profileDescription}
              /></label
            >
            <fieldset class="decomposition-choice">
              <legend>{t("Multi-item capture proposals")}</legend>
              <p>
                {t(
                  "This only controls whether processing may save a reviewable suggestion that one capture contains several items. Pandary never splits records automatically.",
                )}
              </p>
              <label class:selected={decompositionPolicy === "suggest"}
                ><input
                  type="radio"
                  name="guided-decomposition-policy"
                  value="suggest"
                  checked={decompositionPolicy === "suggest"}
                  onchange={() => (decompositionPolicy = "suggest")}
                /><span
                  ><strong>{t("Suggest distinct items")}</strong><small
                    >{t(
                      "Store reviewable proposals when the model sees several items.",
                    )}</small
                  ></span
                ></label
              ><label class:selected={decompositionPolicy === "off"}
                ><input
                  type="radio"
                  name="guided-decomposition-policy"
                  value="off"
                  checked={decompositionPolicy === "off"}
                  onchange={() => (decompositionPolicy = "off")}
                /><span
                  ><strong>{t("Off")}</strong><small
                    >{t(
                      "Never ask for or store multi-item proposals for this profile.",
                    )}</small
                  ></span
                ></label
              >
            </fieldset>
            {#if selectedGenerationEndpoint && compatibleGuidedTasks.length > 0}
              <div class="outcome-summary">
                <strong
                  >{t(
                    "{count, plural, one {# available outcome} other {# available outcomes}}",
                    { count: compatibleGuidedTasks.length },
                  )}</strong
                ><span
                  >{compatibleGuidedTasks
                    .map((task) => task.display_name)
                    .join(" · ")}</span
                ><small
                  >{t(
                    "They will be sent together in one Unified processing stage.",
                  )}</small
                >
              </div>
            {:else if selectedGenerationEndpoint}
              <div class="configuration-warning">
                <Sparkles size={20} />
                <div>
                  <strong
                    >{t(
                      "This model cannot provide a configured generation outcome",
                    )}</strong
                  >
                  <p>
                    {t(
                      "Choose another model or use Advanced to configure a different workflow. Nothing can be saved from this guided setup yet.",
                    )}
                  </p>
                </div>
              </div>
            {/if}
            {#if unavailableGuidedTasks.length > 0}
              <div class="missing-outcomes" aria-live="polite">
                <strong
                  >{t("Some outcomes are unavailable with this model")}</strong
                >
                <p>
                  {unavailableGuidedTasks
                    .map((task) => task.display_name)
                    .join(" · ")}
                </p>
                <div class="missing-actions">
                  <button
                    class="button small"
                    type="button"
                    onclick={() =>
                      document
                        .getElementById("guided-generation-model")
                        ?.focus()}>{t("Choose another model")}</button
                  ><label class="check-field"
                    ><input
                      type="checkbox"
                      bind:checked={omissionsConfirmed}
                    /><span
                      ><b>{t("Continue without unavailable outcomes")}</b><small
                        >{t(
                          "Only the compatible outcomes above will be included in this profile.",
                        )}</small
                      ></span
                    ></label
                  ><button
                    class="button small"
                    type="button"
                    onclick={openAdvanced}>{t("Open Advanced")}</button
                  >
                </div>
              </div>
            {/if}
            {#if serverIssues.length > 0}
              <div class="server-issues" aria-live="assertive">
                <strong>{t("Profile draft needs attention")}</strong>
                <ul>
                  {#each serverIssues as issue, index (index)}<li>
                      {issue}
                    </li>{/each}
                </ul>
                <p>
                  {t(
                    "Update the setup or choose another model, then try again. The draft was not activated; saving again revises it.",
                  )}
                </p>
              </div>
            {/if}
            <div class="modal-actions">
              <button
                class="button ghost"
                type="button"
                onclick={() => (modalOpen = false)}>{t("Cancel")}</button
              ><button
                class="button primary"
                type="submit"
                disabled={busyId === "new-profile" || !canSubmitGuided}
                >{#if busyId === "new-profile"}<LoaderCircle
                    class="spin"
                    size={16}
                  />{/if}
                {t("Save, test, and activate")}</button
              >
            </div>
          </form>
        {/if}
      {:else}
        <form class="modal-form" onsubmit={createAdvancedProfile}>
          {#if profileMode === "successor"}
            <div class="successor-note">
              <CheckCircle2 size={18} />
              <div>
                <strong
                  >{profileSuccessorSource === "retired"
                    ? t("Restore as a new draft successor")
                    : t("Profile identity is retained")}</strong
                >
                <p>
                  {profileSuccessorSource === "retired"
                    ? t(
                        "This restore creates a new draft from the retired revision's persisted execution and stage fields. The active revision remains unchanged. Test the draft next, then Activate it.",
                      )
                    : t(
                        "This successor keeps the stable key, display name, and description of the active profile. Saving creates a draft; the current active revision is unchanged. Test the draft next, then Activate it.",
                      )}
                </p>
              </div>
            </div>
          {/if}
          <div class="two-column">
            <label class="field"
              ><span>{t("Stable key")}</span><input
                class="input"
                bind:value={profileKey}
                required
                pattern="[a-z0-9_\-]+"
                disabled={profileMode === "successor"}
              /></label
            ><label class="field"
              ><span>{t("Display name")}</span><input
                class="input"
                bind:value={profileName}
                required
                disabled={profileMode === "successor"}
              /></label
            >
          </div>
          <label class="field"
            ><span>{t("Description")}</span><input
              class="input"
              bind:value={profileDescription}
              disabled={profileMode === "successor"}
            /></label
          >
          <label class="field"
            ><span>{t("Processing mode")}</span>
            <select
              class="select"
              aria-label={t("Processing mode")}
              bind:value={executionMode}
            >
              <option value="provider">{t("Connected model")}</option>
              <option value="passive">{t("Passive — external harness")}</option>
            </select>
            <small
              >{executionMode === "passive"
                ? t(
                    "Pandary queues evidence and instructions. Your MCP client claims packets and submits proposals for review. No model connection is required.",
                  )
                : t(
                    "Pandary calls the configured model for each stage.",
                  )}</small
            >
          </label>
          <fieldset class="decomposition-choice">
            <legend>{t("Multi-item capture proposals")}</legend>
            <p>
              {t(
                "This setting is persisted with this revision. Suggesting is review-only: Pandary never creates separate records automatically.",
              )}
            </p>
            <label class:selected={decompositionPolicy === "suggest"}
              ><input
                type="radio"
                name="advanced-decomposition-policy"
                value="suggest"
                checked={decompositionPolicy === "suggest"}
                onchange={() => (decompositionPolicy = "suggest")}
              /><span
                ><strong>{t("Suggest distinct items")}</strong><small
                  >{t(
                    "Store reviewable proposals when the model sees several items.",
                  )}</small
                ></span
              ></label
            ><label class:selected={decompositionPolicy === "off"}
              ><input
                type="radio"
                name="advanced-decomposition-policy"
                value="off"
                checked={decompositionPolicy === "off"}
                onchange={() => (decompositionPolicy = "off")}
              /><span
                ><strong>{t("Off")}</strong><small
                  >{t(
                    "Never ask for or store multi-item proposals for this profile.",
                  )}</small
                ></span
              ></label
            >
          </fieldset>
          <fieldset class="execution-choice">
            <legend>{t("Composition policy")}</legend
            >{#each [{ key: "unified", title: t("Unified"), copy: t("Use exactly one capable stage."), icon: Combine }, { key: "decomposed", title: t("Decomposed"), copy: t("Run explicit stages in order."), icon: GitBranch }, { key: "adaptive", title: tc("processing", "Adaptive"), copy: t("Allow the engine to choose based on evidence."), icon: Sparkles }] as option (option.key)}{@const Icon =
                option.icon}<label
                class:selected={executionPolicy === option.key}
                ><input
                  type="radio"
                  name="execution"
                  value={option.key}
                  checked={executionPolicy === option.key}
                  onchange={() =>
                    setExecutionPolicy(option.key as ExecutionPolicy)}
                /><Icon size={18} /><span
                  ><strong>{option.title}</strong><small>{option.copy}</small
                  ></span
                ></label
              >{/each}
          </fieldset>
          <ProcessingStageEditor
            bind:stages
            {executionMode}
            {executionPolicy}
            {tasks}
            {roleAssignmentsFor}
            {toolPoliciesFor}
            {endpointName}
            {newStage}
            {toggleTask}
          />
          {#if serverIssues.length > 0}<div
              class="server-issues"
              aria-live="assertive"
            >
              <strong>{t("Profile draft needs attention")}</strong>
              <ul>
                {#each serverIssues as issue, index (index)}<li>
                    {issue}
                  </li>{/each}
              </ul>
            </div>{/if}
          <div class="modal-actions">
            <button
              class="button ghost"
              type="button"
              onclick={() => (modalOpen = false)}>{t("Cancel")}</button
            ><button
              class="button primary"
              type="submit"
              disabled={busyId === "new-profile"}
              >{#if busyId === "new-profile"}<LoaderCircle
                  class="spin"
                  size={16}
                />{/if}{profileMode === "successor"
                ? t("Save successor draft")
                : t("Save, test, and activate")}</button
            >
          </div>
        </form>
      {/if}
    </div>
  </Dialog>
{/if}

<ProcessingActivationPreview
  bind:profileActivationPreview
  {busyId}
  {profileStageAssignment}
  {profilePricingImplications}
  {confirmProfileActivation}
/>

<style>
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
  .card-header {
    gap: 1rem;
  }
  .role-row {
    display: grid;
    grid-template-columns:
      auto minmax(15rem, 1.2fr) minmax(10rem, 0.55fr)
      minmax(10rem, 0.55fr) auto;
    align-items: center;
    gap: 0.7rem;
    padding: 0.8rem 1.1rem;
    border-top: 1px solid var(--line);
  }
  .role-row:first-child {
    border-top: 0;
  }
  .role-icon,
  .profile-icon {
    display: grid;
    flex: 0 0 2.6rem;
    width: 2.6rem;
    height: 2.6rem;
    place-items: center;
    border-radius: 0.7rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .role-copy,
  .row-copy {
    display: grid;
    min-width: 0;
  }
  .role-copy > small,
  .row-copy small {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .current-assignment {
    display: flex;
    align-items: center;
    gap: 0.3rem;
    margin-top: 0.25rem;
    color: var(--positive);
    font-size: 0.65rem;
  }
  .role-row > label {
    display: grid;
    gap: 0.2rem;
  }
  .role-row > label > span {
    color: var(--muted);
    font-size: 0.63rem;
  }
  .empty-profile {
    display: flex;
    gap: 0.8rem;
    padding: 1.2rem;
    color: var(--muted);
  }
  .empty-profile p {
    margin: 0.2rem 0 0;
    font-size: 0.78rem;
  }
  .profile-list {
    display: grid;
  }
  .profile-block + .profile-block,
  .profile-row + .profile-row {
    border-top: 1px solid var(--line);
  }
  .profile-row {
    display: flex;
    width: 100%;
    align-items: center;
    gap: 0.8rem;
    padding: 0.85rem 1.2rem;
    border: 0;
    background: transparent;
    color: inherit;
    text-align: left;
  }
  button.profile-row {
    cursor: pointer;
  }
  button.profile-row:hover {
    background: var(--raised);
  }
  .profile-row .status-pill {
    margin-left: auto;
  }
  .profile-detail {
    padding: 0 1.2rem 1.1rem 4.6rem;
  }
  .revision {
    padding: 0.75rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--raised);
  }
  .revision + .revision {
    margin-top: 0.5rem;
  }
  .revision-heading {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .revision-heading strong {
    color: var(--ink);
  }
  .revision-heading > div {
    display: flex;
    gap: 0.35rem;
    margin-left: auto;
  }
  .stage-flow {
    display: flex;
    align-items: stretch;
    gap: 0.45rem;
    margin-top: 0.7rem;
    overflow-x: auto;
  }
  .stage-flow > :global(svg) {
    flex: 0 0 auto;
    align-self: center;
    color: var(--faint);
  }
  .stage-card {
    display: flex;
    min-width: 13rem;
    flex: 1;
    gap: 0.55rem;
    padding: 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--paper);
  }
  .stage-card > span {
    display: grid;
    flex: 0 0 1.6rem;
    width: 1.6rem;
    height: 1.6rem;
    place-items: center;
    border-radius: 50%;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.67rem;
    font-weight: 700;
  }
  .stage-card > div {
    display: grid;
  }
  .stage-card small {
    color: var(--muted);
    font-size: 0.62rem;
  }
  .configuration-warning,
  .missing-outcomes,
  .server-issues,
  .outcome-summary {
    display: flex;
    gap: 0.8rem;
    margin: 0 1.2rem 1.2rem;
    padding: 0.9rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--raised);
  }
  .configuration-warning {
    border-color: color-mix(in srgb, var(--warning) 25%, var(--line));
    background: var(--warning-wash);
    color: var(--warning);
  }
  .configuration-warning p,
  .missing-outcomes p,
  .server-issues p {
    margin: 0.2rem 0 0;
    font-size: 0.75rem;
  }
  .configuration-warning .button,
  .modal-empty .button {
    margin-top: 0.55rem;
  }
  .advanced-entry {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding: 1rem 1.2rem;
    border-top: 1px solid var(--line);
  }
  .advanced-entry > div {
    display: grid;
    gap: 0.2rem;
  }
  .advanced-entry small {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .modal {
    width: min(100%, 58rem);
    max-height: calc(100vh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  .modal .eyebrow {
    margin-bottom: 0.2rem;
  }
  .modal-form {
    display: grid;
    gap: 1rem;
    padding: 1.2rem;
  }
  .modal-empty {
    display: flex;
    gap: 0.8rem;
    padding: 1.2rem;
    color: var(--muted);
  }
  .modal-empty p {
    margin: 0.2rem 0 0;
    font-size: 0.78rem;
  }
  .outcome-summary {
    display: grid;
    gap: 0.25rem;
    margin: 0;
    border-color: color-mix(in srgb, var(--positive) 25%, var(--line));
  }
  .successor-note {
    display: flex;
    gap: 0.75rem;
    padding: 0.85rem;
    border: 1px solid color-mix(in srgb, var(--positive) 25%, var(--line));
    border-radius: 0.7rem;
    background: var(--raised);
    color: var(--positive);
  }
  .successor-note > div {
    display: grid;
    gap: 0.2rem;
  }
  .successor-note p {
    margin: 0;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .outcome-summary span {
    font-size: 0.76rem;
  }
  .outcome-summary small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .missing-outcomes,
  .server-issues {
    display: grid;
    margin: 0;
  }
  .missing-outcomes {
    border-color: color-mix(in srgb, var(--warning) 35%, var(--line));
    background: var(--warning-wash);
  }
  .server-issues {
    border-color: color-mix(in srgb, var(--danger) 35%, var(--line));
    background: var(--danger-wash);
  }
  .server-issues ul {
    margin: 0;
    padding-left: 1.2rem;
    font-size: 0.75rem;
  }
  .missing-actions {
    display: flex;
    align-items: flex-start;
    flex-wrap: wrap;
    gap: 0.6rem;
  }
  .check-field {
    display: flex;
    gap: 0.6rem;
    align-items: flex-start;
  }
  .check-field input {
    margin-top: 0.2rem;
    accent-color: var(--accent);
  }
  .check-field span {
    display: grid;
    gap: 0.1rem;
    font-size: 0.75rem;
  }
  .check-field small {
    color: var(--muted);
    font-size: 0.65rem;
  }
  .execution-choice {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 0.55rem;
    padding: 0.6rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .execution-choice legend {
    padding: 0 0.35rem;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .execution-choice label {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    padding: 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--raised);
    cursor: pointer;
  }
  .execution-choice label.selected {
    border-color: var(--accent);
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .execution-choice input {
    position: absolute;
    opacity: 0;
  }
  .execution-choice span {
    display: grid;
  }
  .execution-choice small {
    color: var(--muted);
    font-size: 0.62rem;
  }
  .decomposition-choice {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.55rem;
    padding: 0.6rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .decomposition-choice legend {
    padding: 0 0.35rem;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .decomposition-choice > p {
    grid-column: 1 / -1;
    margin: 0;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .decomposition-choice label {
    display: flex;
    gap: 0.55rem;
    align-items: center;
    padding: 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--raised);
    cursor: pointer;
  }
  .decomposition-choice label.selected {
    border-color: var(--accent);
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .decomposition-choice label:focus-within {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .decomposition-choice input {
    position: absolute;
    opacity: 0;
  }
  .decomposition-choice span {
    display: grid;
  }
  .decomposition-choice small {
    color: var(--muted);
    font-size: 0.62rem;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
  @media (max-width: 1050px) {
    .role-row {
      grid-template-columns: auto 1fr 1fr;
    }
    .role-row > label {
      grid-row: 2;
    }
    .role-row > button {
      grid-column: 3;
      grid-row: 2;
      justify-self: end;
    }
  }
  @media (max-width: 700px) {
    .card-header,
    .advanced-entry {
      align-items: flex-start;
      flex-direction: column;
    }
    .role-row {
      grid-template-columns: auto 1fr;
    }
    .role-row > label,
    .role-row > button {
      grid-column: 2;
      grid-row: auto;
    }
    .role-row > button {
      justify-self: start;
    }
    /* Status pills and actions wrap under the name instead of widening the page. */
    .profile-row {
      flex-wrap: wrap;
    }
    .profile-row .row-copy {
      flex: 1 1 10rem;
    }
    .profile-detail {
      padding-left: 1rem;
    }
    .revision-heading {
      flex-wrap: wrap;
    }
    .revision-heading > div {
      width: 100%;
      margin: 0;
    }
    .execution-choice,
    .decomposition-choice {
      grid-template-columns: 1fr;
    }
    .advanced-entry .button {
      width: 100%;
      justify-content: center;
    }
  }
</style>
