<script lang="ts">
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import Ban from "@lucide/svelte/icons/ban";
  import Bluetooth from "@lucide/svelte/icons/bluetooth";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import FileClock from "@lucide/svelte/icons/file-clock";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Plus from "@lucide/svelte/icons/plus";
  import Printer from "@lucide/svelte/icons/printer";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import Settings2 from "@lucide/svelte/icons/settings-2";
  import Smartphone from "@lucide/svelte/icons/smartphone";
  import TestTube2 from "@lucide/svelte/icons/test-tube-2";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api } from "$lib/api/client";
  import type {
    CustomPrinterMedia,
    LabelTemplateRevision,
    LabelTemplateSpecification,
    PrintAgent,
    PrintJob,
    PrinterCapability,
    PrinterCatalogue,
    PrinterMediaCatalogue,
    PrinterMediaPreset,
    PrinterModel,
    PrinterProfile,
    PrintingPolicy,
  } from "$lib/api/types";
  import { newUuid } from "$lib/browserCrypto";
  import { confirmAction } from "$lib/confirm.svelte";
  import { notify } from "$lib/stores/toasts";

  import PrinterLabelPreview from "./PrinterLabelPreview.svelte";
  import RetiredList from "./RetiredList.svelte";
  import StockAndTemplates from "./StockAndTemplates.svelte";
  import {
    printerProfilePayload,
    printerMediaPayload,
  } from "./printerPayloads";
  import {
    pendingTemplateActivation,
    resumeTemplateActivation,
    type PendingTemplateActivation,
  } from "./templateActivation";
  import { listed, locale, t } from "$lib/i18n";

  const TEST_STATUS_LABELS: Record<string, string> = {
    passed: t("passed"),
    failed: t("failed"),
    untested: t("untested"),
    unknown: t("unknown"),
  };
  const AGENT_STATUS_LABELS: Record<string, string> = {
    online: t("online"),
    offline: t("offline"),
    revoked: t("revoked"),
  };
  const JOB_STATE_LABELS: Record<string, string> = {
    queued: t("queued"),
    waiting_for_printer: t("waiting for printer"),
    claimed: t("claimed"),
    preparing: t("preparing"),
    connecting: t("connecting"),
    sending: t("sending"),
    awaiting_completion: t("awaiting completion"),
    printed: t("printed"),
    cancelled: t("cancelled"),
    needs_attention: t("needs attention"),
    outcome_unknown: t("outcome unknown"),
    failed: t("failed"),
  };
  const ATTEMPT_STATE_LABELS: Record<string, string> = {
    started: t("started"),
    failed: t("failed"),
    outcome_unknown: t("outcome unknown"),
  };
  const CONFIDENCE_LABELS: Record<string, string> = {
    none: t("none"),
    transport_ack: t("transport acknowledgement"),
    printer_ack: t("printer acknowledgement"),
    assumed: t("assumed"),
  };
  const ANDROID_SUPPORT_LABELS: Record<string, string> = {
    catalogued: t("catalogued"),
    implemented: t("implemented"),
    experimental: t("experimental"),
    verified: t("verified"),
  };
  const CAPABILITY_LABELS: Record<string, string> = {
    density: t("density"),
    speed: t("speed"),
  };
  const label = (labels: Record<string, string>, value: string) =>
    labels[value] ?? value;
  const jobStateLabel = (state: string) =>
    JOB_STATE_LABELS[state] ?? state.replaceAll("_", " ");
  const attemptStateLabel = (state: string) =>
    ATTEMPT_STATE_LABELS[state] ?? state.replaceAll("_", " ");
  const capabilityLabel = (key: string) =>
    CAPABILITY_LABELS[key] ?? key.replaceAll("_", " ");

  type Modal = "profile" | "media" | "template" | null;
  type Attempt = {
    id: string;
    sequence: number;
    state: string;
    driver_key: string;
    driver_version: string;
    started_at: string;
    finished_at: string | null;
    bytes_sent: number;
    completion_confidence: string;
    error_code: string | null;
    error_detail: string | null;
    diagnostics: Record<string, unknown>;
  };

  let catalogue = $state<PrinterCatalogue | null>(null);
  let media: PrinterMediaCatalogue = $state({ built_in: [], custom: [] });
  let agents: PrintAgent[] = $state([]);
  let profiles: PrinterProfile[] = $state([]);
  let templates: LabelTemplateRevision[] = $state([]);
  let policy: PrintingPolicy | null = $state(null);
  let jobs: PrintJob[] = $state([]);
  const attemptsByJob: Record<string, Attempt[]> = $state({});
  let expandedJob = $state("");
  let loading = $state(true);
  let busy = $state("");
  let modal: Modal = $state(null);
  let pendingTemplate = $state<PendingTemplateActivation | null>(null);

  let policyProfileId = $state("");
  let policyMode: PrintingPolicy["on_label_create"] = $state("ask");
  let policyCopies = $state(1);

  let editingProfileId = $state("");
  let profileName = $state("");
  let modelSearch = $state("");
  let profileModelKey = $state("");
  let profileMedia = $state("");
  let profileAgentId = $state("");
  let profileTemplate = $state("standard@1");
  let settingValues: Record<string, number | string> = $state({});

  let editingMediaId = $state("");
  let mediaName = $state("");
  let mediaKey = $state("");
  let mediaType: "continuous" | "die_cut" = $state("die_cut");
  let mediaWidth = $state(50);
  let mediaHeight = $state(30);
  let mediaGap = $state(2);

  /** Editing a template that is not the default leaves the default alone. */
  /** Set when an existing template is edited, rather than the default label. */
  let editedTemplateKey = $state<string | null>(null);
  let templateName = $state("Standard identity label");
  let templateKey = $state("standard");
  let templateLayout: LabelTemplateSpecification["layout"] = $state("adaptive");
  let templateEcc: LabelTemplateSpecification["code"]["error_correction"] =
    $state("Q");
  let templateMargin = $state(1);
  let templateHumanCode = $state(true);
  let templateItemName = $state(true);
  let templateKind = $state(true);
  let templateBreadcrumb = $state(false);

  const activeProfiles = $derived(
    profiles.filter((profile) => profile.lifecycle_state === "active"),
  );
  const retiredProfiles = $derived(
    profiles.filter((profile) => profile.lifecycle_state === "retired"),
  );
  const ownMedia = $derived(media.custom.filter((value) => !value.archived_at));
  const selectedModel = $derived<PrinterModel | null>(
    catalogue?.models.find((model) => model.key === profileModelKey) ?? null,
  );
  const visibleModels = $derived.by(() => {
    const query = modelSearch.trim().toLocaleLowerCase();
    const values = catalogue?.models ?? [];
    if (!query) return values;
    return values.filter((model) =>
      `${model.display_name} ${model.vendor} ${model.key}`
        .toLocaleLowerCase()
        .includes(query),
    );
  });
  const compatibleMedia = $derived.by(() => {
    if (!selectedModel) return [];
    const keys = new Set(selectedModel.media_preset_keys);
    // Most models list no presets, which the server reads as "any stock".
    if (keys.size === 0) return media.built_in;
    return media.built_in.filter((preset) => keys.has(preset.key));
  });
  const modelSettings = $derived.by((): Array<[string, PrinterCapability]> => {
    if (!selectedModel) return [];
    return (
      Object.entries(selectedModel.capabilities) as Array<
        [string, PrinterCapability]
      >
    ).filter(([, value]) => value.available);
  });
  const previewProfile = $derived(
    activeProfiles.find((profile) => profile.id === policyProfileId) ??
      activeProfiles[0] ??
      null,
  );
  const previewTemplate = $derived.by(() => {
    if (!previewProfile) {
      return templates.find(
        (template) =>
          template.stable_key === policy?.default_template_key &&
          template.revision === policy?.default_template_revision,
      );
    }
    return templates.find(
      (template) =>
        template.stable_key === previewProfile.default_template_key &&
        template.revision === previewProfile.default_template_revision,
    );
  });
  const previewMedia = $derived.by(() => resolveProfileMedia(previewProfile));

  onMount(() => void load());

  // Each read stands alone, so one failing endpoint cannot blank the tab.
  const sources = {
    catalogue: t("the printer catalogue"),
    media: t("label stock"),
    agents: t("Android print agents"),
    profiles: t("printer profiles"),
    templates: t("label templates"),
    policy: t("default behaviour"),
    jobs: t("the print queue"),
  } as const;
  type Source = keyof typeof sources;
  const loadedSources = $state<Record<Source, boolean>>({
    catalogue: false,
    media: false,
    agents: false,
    profiles: false,
    templates: false,
    policy: false,
    jobs: false,
  });
  let loadFailures = $state<{ sources: Source[]; reason: string }>({
    sources: [],
    reason: "",
  });
  const anyLoaded = $derived(Object.values(loadedSources).some(Boolean));
  const failedParts = $derived(
    listed(loadFailures.sources.map((source) => sources[source])),
  );
  const policyEdited = $derived.by(
    () =>
      policy !== null &&
      (policyProfileId !== (policy.default_profile_id ?? "") ||
        policyMode !== policy.on_label_create ||
        policyCopies !== policy.default_copies),
  );

  async function load(): Promise<void> {
    loading = true;
    // Refreshing after an action must not throw away an unsaved policy edit.
    const keepPolicyDraft = policyEdited;
    const failures: Partial<Record<Source, string>> = {};
    async function read<T>(
      source: Source,
      request: Promise<T>,
      apply: (value: T) => void,
    ): Promise<void> {
      try {
        apply(await request);
        loadedSources[source] = true;
      } catch (error) {
        failures[source] = failureReason(error);
      }
    }
    await Promise.all([
      read("catalogue", api<PrinterCatalogue>("/printer-catalog"), (value) => {
        catalogue = value;
      }),
      read(
        "media",
        api<PrinterMediaCatalogue>("/printer-media?include_archived=true"),
        (value) => {
          media = value;
        },
      ),
      read("agents", api<PrintAgent[]>("/print-agents"), (value) => {
        agents = value;
      }),
      read("profiles", api<PrinterProfile[]>("/printer-profiles"), (value) => {
        profiles = value;
      }),
      read(
        "templates",
        api<LabelTemplateRevision[]>("/label-templates?include_retired=true"),
        (value) => {
          templates = value;
        },
      ),
      read("policy", api<PrintingPolicy>("/printing-policy"), (value) => {
        // A draft is only kept against the version it was made from: saving
        // it over a newer policy would silently undo another device's change.
        const changedElsewhere =
          policy !== null && value.version !== policy.version;
        policy = value;
        if (keepPolicyDraft && !changedElsewhere) return;
        if (keepPolicyDraft)
          notify(
            t(
              "Default behaviour was changed on another device. It now shows that version; make your edit again if it still applies.",
            ),
            "warning",
          );
        policyProfileId = value.default_profile_id ?? "";
        policyMode = value.on_label_create;
        policyCopies = value.default_copies;
      }),
      read(
        "jobs",
        api<{ jobs: PrintJob[] }>("/print-jobs?limit=30"),
        (page) => {
          jobs = page.jobs;
        },
      ),
    ]);
    // A default printer retired since the draft was made cannot stay selected.
    if (
      loadedSources.profiles &&
      policyProfileId &&
      !activeProfiles.some((profile) => profile.id === policyProfileId)
    )
      policyProfileId = "";
    loadFailures = {
      sources: Object.keys(failures) as Source[],
      reason: Object.values(failures).find(Boolean) ?? "",
    };
    loading = false;
  }

  function protocolKey(model: PrinterModel): string {
    return model.protocol.variant
      ? `${model.protocol.family}:${model.protocol.variant}`
      : model.protocol.family;
  }

  function modelFor(profile: PrinterProfile): PrinterModel | undefined {
    return catalogue?.models.find(
      (model) => model.key === profile.catalog_model_key,
    );
  }

  function agentFor(profile: PrinterProfile): PrintAgent | undefined {
    return agents.find((agent) => agent.id === profile.assigned_agent_id);
  }

  function templateFor(
    profile: PrinterProfile,
  ): LabelTemplateRevision | undefined {
    return templates.find(
      (template) =>
        template.stable_key === profile.default_template_key &&
        template.revision === profile.default_template_revision,
    );
  }

  function resolveProfileMedia(
    profile: PrinterProfile | null,
  ): PrinterMediaPreset | CustomPrinterMedia | null {
    if (!profile) return null;
    if (profile.catalog_media_key) {
      return (
        media.built_in.find(
          (value) => value.key === profile.catalog_media_key,
        ) ?? null
      );
    }
    if (profile.media_profile_id) {
      return (
        media.custom.find((value) => value.id === profile.media_profile_id) ??
        null
      );
    }
    return null;
  }

  function mediaLabel(profile: PrinterProfile): string {
    const value = resolveProfileMedia(profile);
    if (!value) return t("No media selected");
    const name = "name" in value ? value.name : value.display_name;
    return value.height_mm === null
      ? t("{name} · {width} × continuous mm", {
          name,
          width: value.width_mm,
        })
      : t("{name} · {width} × {height} mm", {
          name,
          width: value.width_mm,
          height: value.height_mm,
        });
  }

  function resetSettings(
    model: PrinterModel,
    existing: Record<string, unknown> = {},
  ): void {
    const next: Record<string, number | string> = {};
    for (const [key, capability] of Object.entries(model.capabilities)) {
      if (!capability.available) continue;
      const value = existing[key] ?? capability.default;
      if (typeof value === "number" || typeof value === "string")
        next[key] = value;
    }
    settingValues = next;
  }

  function applyModelDefaults(): void {
    if (!selectedModel) return;
    profileMedia = selectedModel.media_preset_keys[0]
      ? `catalog:${selectedModel.media_preset_keys[0]}`
      : "";
    resetSettings(selectedModel);
  }

  function stockOptionLabel(preset: PrinterMediaPreset): string {
    const status = preset.validation_by_model?.[profileModelKey]?.status;
    if (status === "physically_verified")
      return t("{name} · tested", { name: preset.name });
    if (status === "manufacturer_listed_calculated") {
      return t("{name} · official / calculated", { name: preset.name });
    }
    return preset.name;
  }

  function openProfile(profile?: PrinterProfile): void {
    editingProfileId = profile?.id ?? "";
    profileName = profile?.display_name ?? "";
    profileModelKey =
      profile?.catalog_model_key ?? catalogue?.models[0]?.key ?? "";
    profileMedia = profile?.catalog_media_key
      ? `catalog:${profile.catalog_media_key}`
      : profile?.media_profile_id
        ? `custom:${profile.media_profile_id}`
        : "";
    profileAgentId = profile?.assigned_agent_id ?? "";
    profileTemplate = profile
      ? `${profile.default_template_key}@${profile.default_template_revision}`
      : `${policy?.default_template_key ?? "standard"}@${policy?.default_template_revision ?? 1}`;
    modelSearch = "";
    const model = catalogue?.models.find(
      (value) => value.key === profileModelKey,
    );
    if (model) resetSettings(model, profile?.setting_overrides ?? {});
    modal = "profile";
  }

  async function saveProfile(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const current = profiles.find((profile) => profile.id === editingProfileId);
    const payload = printerProfilePayload({
      name: profileName,
      modelKey: profileModelKey,
      mediaChoice: profileMedia,
      agentId: profileAgentId,
      templateChoice: profileTemplate,
      settings: settingValues,
    });
    busy = "profile";
    try {
      if (current) {
        await api(`/printer-profiles/${current.id}`, {
          method: "PATCH",
          json: { expected_version: current.version, ...payload },
        });
      } else {
        await api("/printer-profiles", {
          method: "POST",
          json: { id: newUuid(), ...payload },
        });
      }
      modal = null;
      notify(
        current ? t("Printer profile updated.") : t("Printer profile created."),
        "positive",
      );
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not save the printer"),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  function openMedia(existing?: CustomPrinterMedia): void {
    editingMediaId = existing?.id ?? "";
    mediaName = existing?.display_name ?? "";
    mediaKey = existing?.stable_key ?? "";
    mediaType = existing?.media_type ?? "die_cut";
    mediaWidth = existing?.width_mm ?? 50;
    mediaHeight = existing?.height_mm ?? 30;
    mediaGap = existing?.gap_mm ?? 2;
    modal = "media";
  }

  async function saveMedia(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    busy = "media";
    try {
      const draft = printerMediaPayload({
        id: editingMediaId || newUuid(),
        key: mediaKey,
        name: mediaName,
        type: mediaType,
        width: mediaWidth,
        height: mediaHeight,
        gap: mediaGap,
      });
      const saved = editingMediaId
        ? await api<CustomPrinterMedia>(`/printer-media/${editingMediaId}`, {
            method: "PATCH",
            json: {
              display_name: draft.display_name,
              width_mm: draft.width_mm,
              height_mm: draft.height_mm,
              gap_mm: draft.gap_mm,
            },
          })
        : await api<CustomPrinterMedia>("/printer-media", {
            method: "POST",
            json: draft,
          });
      modal = null;
      await load();
      profileMedia = `custom:${saved.id}`;
      notify(t("Label stock saved."), "positive");
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not save label stock"),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  function openTemplate(chosen?: LabelTemplateRevision): void {
    if (pendingTemplate) {
      modal = "template";
      return;
    }
    const current =
      chosen ??
      previewTemplate ??
      templates.find((template) => template.lifecycle_state === "active");
    editedTemplateKey = chosen?.stable_key ?? null;
    if (current) {
      templateName = current.display_name;
      templateKey = current.stable_key;
      templateLayout = current.specification.layout;
      templateEcc = current.specification.code.error_correction;
      templateMargin = current.specification.margins_mm;
      templateHumanCode = current.specification.fields.human_code;
      templateItemName = current.specification.fields.name;
      templateKind = current.specification.fields.kind;
      templateBreadcrumb = current.specification.fields.breadcrumb;
    }
    modal = "template";
  }

  async function saveTemplate(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (busy === "template") return;
    pendingTemplate ??= pendingTemplateActivation({
      id: newUuid(),
      key: templateKey,
      name: templateName,
      layout: templateLayout,
      ecc: templateEcc,
      margin: templateMargin,
      fields: {
        human_code: templateHumanCode,
        name: templateItemName,
        kind: templateKind,
        breadcrumb: templateBreadcrumb,
      },
      // Whatever uses an edited template moves on to its new revision, and nothing else.
      profiles: activeProfiles.filter((value) =>
        editedTemplateKey === null
          ? value.id === policyProfileId
          : value.default_template_key === editedTemplateKey,
      ),
      policy:
        editedTemplateKey === null ||
        policy?.default_template_key === editedTemplateKey
          ? policy
          : null,
      profileId: policyProfileId,
      mode: policyMode,
      copies: policyCopies,
    });
    busy = "template";
    try {
      const created = await resumeTemplateActivation(pendingTemplate);
      pendingTemplate = null;
      modal = null;
      notify(
        t("Template {key} r{revision} activated.", {
          key: created.stable_key,
          revision: created.revision,
        }),
        "positive",
      );
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not save the label template"),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  async function stopTemplateRecovery(): Promise<void> {
    pendingTemplate = null;
    modal = null;
    await load();
  }

  async function savePolicy(): Promise<void> {
    if (!policy) return;
    busy = "policy";
    try {
      policy = await api<PrintingPolicy>("/printing-policy", {
        method: "PUT",
        json: {
          expected_version: policy.version,
          default_profile_id: policyProfileId || null,
          default_template_key: policy.default_template_key,
          default_template_revision: policy.default_template_revision,
          on_label_create: policyMode,
          default_copies: policyCopies,
        },
      });
      notify(t("Default printing behaviour saved."), "positive");
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not save printing defaults"),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  async function testPrint(profile: PrinterProfile): Promise<void> {
    busy = `test:${profile.id}`;
    try {
      const job = await api<PrintJob>("/print-jobs/test", {
        method: "POST",
        json: {
          id: newUuid(),
          client_operation_id: newUuid(),
          printer_profile_id: profile.id,
        },
      });
      notify(
        job.state === "queued"
          ? t("Test label queued for the Android print agent.")
          : t(
              "Test label saved; it will wait until a compatible Android agent is ready.",
            ),
        job.state === "queued" ? "positive" : "warning",
      );
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not queue the test label"),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  async function retireProfile(profile: PrinterProfile): Promise<void> {
    const confirmed = await confirmAction({
      title: t("Retire {name}?", {
        name: profile.display_name,
      }),
      body: t(
        "Labels waiting for it stay in the queue. You can restore it later.",
      ),
      confirm: t("Retire printer"),
      tone: "danger",
    });
    if (!confirmed) return;
    busy = `retire:${profile.id}`;
    try {
      await api(`/printer-profiles/${profile.id}/retire`, { method: "POST" });
      notify(t("Printer profile retired."), "positive");
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not retire the printer"),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  async function restoreProfile(id: string): Promise<void> {
    busy = id;
    try {
      await api(`/printer-profiles/${id}/restore`, { method: "POST" });
      notify(t("Printer restored."), "positive");
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not restore the printer"),
        "danger",
      );
    }
    try {
      // After a refusal or a lost answer too, so that the list shows the truth.
      await load();
    } finally {
      busy = "";
    }
  }

  async function cancelJob(job: PrintJob): Promise<void> {
    busy = `cancel:${job.id}`;
    try {
      await api(`/print-jobs/${job.id}/cancel`, { method: "POST" });
      notify(t("Print job cancelled."), "positive");
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not cancel the print job"),
        "danger",
      );
    } finally {
      busy = "";
    }
  }

  async function toggleAttempts(job: PrintJob): Promise<void> {
    if (expandedJob === job.id) {
      expandedJob = "";
      return;
    }
    expandedJob = job.id;
    if (attemptsByJob[job.id]) return;
    try {
      attemptsByJob[job.id] = await api<Attempt[]>(
        `/print-jobs/${job.id}/attempts`,
      );
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not load print diagnostics"),
        "danger",
      );
    }
  }

  function displayTime(value: string | null): string {
    return value
      ? new Intl.DateTimeFormat(locale(), {
          dateStyle: "medium",
          timeStyle: "short",
        }).format(new Date(value))
      : t("Never");
  }
</script>

{#if !anyLoaded}
  {#if loading}
    <section class="card printer-loading">
      <LoaderCircle class="spin" size={21} />
      {t("Loading printers…")}
    </section>
  {:else}
    <LoadError
      message={t("Could not load printer settings.")}
      reason={loadFailures.reason}
      onretry={() => void load()}
    />
  {/if}
{:else}
  <div class="printer-settings">
    {#if loadFailures.sources.length}
      <LoadError
        message={t("Could not load {parts}.", { parts: failedParts })}
        reason={loadFailures.reason}
        stale={loadFailures.sources.every((source) => loadedSources[source])}
        retrying={loading}
        onretry={() => void load()}
      />
    {/if}
    <section class="printer-intro card">
      <span class="intro-icon"><Printer size={22} /></span>
      <div>
        <h2>{t("Labels and printers")}</h2>
        <p>
          {t(
            "One constrained label contract is shared by the web app and Android. Layout is frozen into every queued job; the phone owns Bluetooth and the final printer protocol.",
          )}
        </p>
      </div>
      <span class="catalogue-revision"
        >{#if catalogue}{t("Catalogue {revision}", {
            revision: catalogue.catalog_revision,
          })}{:else}{t("Catalogue unavailable")}{/if}</span
      >
    </section>

    <div class="printer-grid">
      <section class="card profiles-card">
        <div class="card-header">
          <div>
            <h2>{t("Printer profiles")}</h2>
            <p class="muted small-copy">
              {t(
                "Exact model, loaded stock, Android agent, and safe device settings.",
              )}
            </p>
          </div>
          <div class="header-actions">
            <button
              class="button small primary"
              type="button"
              onclick={() => openProfile()}
              ><Plus size={15} /> {t("Printer")}</button
            >
          </div>
        </div>
        {#if loadedSources.profiles && activeProfiles.length === 0}
          <div class="empty-printers">
            <span><Bluetooth size={22} /></span>
            <div>
              <strong>{t("No printer configured")}</strong>
              <p>
                {t(
                  "Add the exact model now. Pairing and Bluetooth access remain on Android, where the printer physically lives.",
                )}
              </p>
            </div>
          </div>
        {:else}
          <div class="profile-list">
            {#each activeProfiles as profile (profile.id)}
              {@const model = modelFor(profile)}
              {@const agent = agentFor(profile)}
              {@const driver = model ? protocolKey(model) : "unknown"}
              {@const compatible =
                !!agent?.supported_driver_keys.includes(driver)}
              <article class="profile-row">
                <span class="profile-icon"><Printer size={19} /></span>
                <div class="profile-copy">
                  <div class="profile-title">
                    <strong>{profile.display_name}</strong
                    >{#if profile.id === policyProfileId}<span class="mini-pill"
                        >{t("Default")}</span
                      >{/if}
                  </div>
                  <span
                    >{model?.display_name ?? profile.catalog_model_key} · {mediaLabel(
                      profile,
                    )}</span
                  >
                  <small
                    >{agent
                      ? `${agent.display_name} · ${compatible ? t("driver ready") : model ? t("missing {driver} driver", { driver }) : t("driver not known")}`
                      : t("No Android print agent assigned")} · {templateFor(
                      profile,
                    )?.display_name ??
                      `${profile.default_template_key} r${profile.default_template_revision}`}</small
                  >
                </div>
                <span
                  class:positive={profile.last_test_status === "passed"}
                  class:danger={profile.last_test_status === "failed"}
                  class="status-pill"
                  >{label(TEST_STATUS_LABELS, profile.last_test_status)}</span
                >
                <div class="profile-actions">
                  <button
                    class="button small"
                    type="button"
                    onclick={() => openProfile(profile)}
                    ><Settings2 size={14} /> {t("Configure")}</button
                  ><button
                    class="button small"
                    type="button"
                    disabled={busy === `test:${profile.id}`}
                    onclick={() => testPrint(profile)}
                    >{#if busy === `test:${profile.id}`}<LoaderCircle
                        class="spin"
                        size={14}
                      />{:else}<TestTube2 size={14} />{/if}
                    {t("Test")}</button
                  ><button
                    class="icon-button"
                    type="button"
                    aria-label={t("Retire {name}", {
                      name: profile.display_name,
                    })}
                    disabled={busy === `retire:${profile.id}`}
                    onclick={() => retireProfile(profile)}
                    ><Ban size={15} /></button
                  >
                </div>
              </article>
            {/each}
          </div>
        {/if}
        <RetiredList
          title={t("Retired printers")}
          items={retiredProfiles.map((profile) => ({
            id: profile.id,
            name: profile.display_name,
            detail:
              modelFor(profile)?.display_name ?? profile.catalog_model_key,
          }))}
          busyId={busy}
          disabled={Boolean(busy)}
          onrestore={(id) => void restoreProfile(id)}
        />
      </section>

      <aside class="card agent-card">
        <div class="settings-section">
          <h2>{t("Android print agents")}</h2>
          <p class="muted small-copy">
            {t(
              "A phone registers itself after sign-in and advertises only drivers it actually implements.",
            )}
          </p>
        </div>
        {#if loadedSources.agents && agents.length === 0}<div
            class="agent-empty"
          >
            <Smartphone size={22} />
            <div>
              <strong>{t("No phone registered yet")}</strong>
              <p>
                {t(
                  "Profiles can be prepared now; jobs will wait without blocking capture.",
                )}
              </p>
            </div>
          </div>
        {:else}<div class="agent-list">
            {#each agents as agent (agent.id)}<div>
                <span class:online={agent.status === "online"} class="agent-dot"
                ></span><span
                  ><strong>{agent.display_name}</strong><small
                    >{t("{drivers} · seen {seenAt}", {
                      drivers:
                        agent.supported_driver_keys.join(", ") ||
                        t("No printer drivers"),
                      seenAt: displayTime(agent.last_seen_at),
                    })}</small
                  ></span
                >
              </div>{/each}
          </div>{/if}
      </aside>
    </div>

    <div class="template-grid">
      <section class="card defaults-card">
        <div class="card-header">
          <div>
            <h2>{t("Default behaviour")}</h2>
            <p class="muted small-copy">
              {t("Capture stays fast even when no printer is reachable.")}
            </p>
          </div>
          <button
            class="button small"
            type="button"
            onclick={() => openTemplate()}
            ><Settings2 size={14} />
            {pendingTemplate
              ? t("Resume label save")
              : t("Label content")}</button
          >
        </div>
        <div class="defaults-form">
          <label class="field"
            ><span>{t("Default printer")}</span><select
              class="select"
              disabled={!loadedSources.policy}
              bind:value={policyProfileId}
              ><option value="">{t("None — keep jobs waiting")}</option
              >{#each activeProfiles as profile (profile.id)}<option
                  value={profile.id}>{profile.display_name}</option
                >{/each}</select
            ></label
          >
          <label class="field"
            ><span>{t("After a label is allocated")}</span><select
              class="select"
              disabled={!loadedSources.policy}
              bind:value={policyMode}
              ><option value="ask">{t("Ask whether to print")}</option><option
                value="queue">{t("Queue immediately")}</option
              ><option value="never">{t("Never print automatically")}</option
              ></select
            ></label
          >
          <label class="field compact-field"
            ><span>{t("Copies")}</span><input
              class="input"
              disabled={!loadedSources.policy}
              bind:value={policyCopies}
              type="number"
              min="1"
              max="100"
            /></label
          >
          <button
            class="button primary save-policy"
            type="button"
            disabled={!policy || busy === "policy"}
            onclick={savePolicy}
            >{#if busy === "policy"}<LoaderCircle class="spin" size={15} />{/if}
            {t("Save defaults")}</button
          >
        </div>
        <div class="durability-note">
          <FileClock size={17} /><span
            ><strong>{t("Offline-safe by design")}</strong><small
              >{t(
                "UUID allocation and print intent are local first. Frozen jobs drain quickly when the server and assigned phone reconnect.",
              )}</small
            ></span
          >
        </div>
      </section>

      <PrinterLabelPreview media={previewMedia} template={previewTemplate} />
    </div>

    {#if loadedSources.media || loadedSources.templates}
      <StockAndTemplates
        stock={media.custom}
        {templates}
        printers={profiles}
        {policy}
        onaddstock={() => openMedia()}
        oneditstock={openMedia}
        onedittemplate={openTemplate}
        onchanged={load}
      />
    {/if}

    <section class="card queue-card">
      <div class="card-header">
        <div>
          <h2>{t("Print queue and diagnostics")}</h2>
          <p class="muted small-copy">
            {t(
              "Retries are automatic only before label bytes are sent. Ambiguous outcomes always require a human check.",
            )}
          </p>
        </div>
        <button
          class="button small"
          type="button"
          disabled={loading}
          onclick={() => void load()}
          >{#if loading}<LoaderCircle class="spin" size={14} />{:else}<RefreshCw
              size={14}
            />{/if}
          {t("Refresh")}</button
        >
      </div>
      {#if loadedSources.jobs && jobs.length === 0}<div class="queue-empty">
          {t("No labels have been queued yet.")}
        </div>
      {:else}<div class="job-list">
          {#each jobs as job (job.id)}<article class="job-row">
              <button
                class="job-summary"
                type="button"
                onclick={() => toggleAttempts(job)}
                ><span class="job-icon"
                  >{#if ["needs_attention", "outcome_unknown"].includes(job.state)}<CircleAlert
                      size={17}
                    />{:else}<FileClock size={17} />{/if}</span
                ><span class="job-copy"
                  ><strong
                    >{job.kind === "test"
                      ? t("Test label")
                      : t("Label {code}", {
                          code: String(job.document_snapshot.human_code ?? ""),
                        })}</strong
                  ><small
                    >{t(
                      "{created} · {count, plural, one {# attempt} other {# attempts}} · {digest}",
                      {
                        created: displayTime(job.created_at),
                        count: job.attempt_count,
                        digest: job.content_sha256.slice(0, 10),
                      },
                    )}</small
                  ></span
                ><span
                  class:positive={job.state === "printed"}
                  class:warning={[
                    "queued",
                    "claimed",
                    "preparing",
                    "connecting",
                    "sending",
                    "awaiting_completion",
                  ].includes(job.state)}
                  class:danger={["needs_attention", "outcome_unknown"].includes(
                    job.state,
                  )}
                  class="status-pill">{jobStateLabel(job.state)}</span
                ></button
              >{#if ["queued", "waiting_for_printer", "claimed", "preparing", "connecting"].includes(job.state)}<button
                  class="icon-button cancel-job"
                  type="button"
                  aria-label={t("Cancel print job")}
                  disabled={busy === `cancel:${job.id}`}
                  onclick={() => cancelJob(job)}><X size={14} /></button
                >{/if}{#if expandedJob === job.id}<div class="job-detail">
                  {#if job.last_error_detail}<p class="job-error">
                      <strong>{job.last_error_code}</strong
                      >{job.last_error_detail}
                    </p>{/if}{#if !attemptsByJob[job.id]}<span
                      ><LoaderCircle class="spin" size={14} />
                      {t("Loading attempts…")}</span
                    >{:else if attemptsByJob[job.id].length === 0}<span
                      >{t("No transport attempts yet.")}</span
                    >{:else}{#each attemptsByJob[job.id] as attempt (attempt.id)}<div
                        class="attempt"
                      >
                        <strong
                          >{t("Attempt {sequence}", {
                            sequence: attempt.sequence,
                          })} · {attemptStateLabel(attempt.state)}</strong
                        ><span
                          >{attempt.driver_key}
                          {attempt.driver_version} · {t(
                            "{count, plural, one {# byte} other {# bytes}}",
                            { count: attempt.bytes_sent },
                          )} · {label(
                            CONFIDENCE_LABELS,
                            attempt.completion_confidence,
                          )}</span
                        >{#if attempt.error_detail}<small
                            >{attempt.error_code}: {attempt.error_detail}</small
                          >{/if}
                      </div>{/each}{/if}
                </div>{/if}
            </article>{/each}
        </div>{/if}
    </section>
  </div>
{/if}

{#if modal}
  <Dialog
    labelledby="printer-modal-title"
    busy={busy === modal}
    onclose={() => (modal = null)}
  >
    <div class="modal card">
      {#if modal === "profile"}
        <div class="card-header">
          <div>
            <p class="eyebrow">{t("Shared printer profile")}</p>
            <h2 id="printer-modal-title">
              {editingProfileId ? t("Configure printer") : t("Add printer")}
            </h2>
          </div>
          <button
            class="icon-button"
            type="button"
            aria-label={t("Close")}
            onclick={() => (modal = null)}><X size={18} /></button
          >
        </div>
        <form class="modal-form" onsubmit={saveProfile}>
          <label class="field"
            ><span>{t("Friendly name")}</span><input
              class="input"
              bind:value={profileName}
              placeholder={t("Garage NIIMBOT")}
              required
            /></label
          >
          <label class="field"
            ><span>{t("Find the exact model ID or name")}</span><input
              class="input"
              bind:value={modelSearch}
              placeholder={t("B1, D110, 15P3, or another exact model ID")}
            /></label
          >
          <label class="field"
            ><span>{t("Printer model")}</span><select
              class="select"
              bind:value={profileModelKey}
              required
              onchange={applyModelDefaults}
              >{#each visibleModels as model (model.key)}<option
                  value={model.key}
                  >{model.display_name} · {model.vendor} · {protocolKey(model)} ·
                  {label(ANDROID_SUPPORT_LABELS, model.android_support)}</option
                >{/each}</select
            ><small
              >{#if selectedModel}
                {t("{dots} dots at {dpi} dpi", {
                  dots: selectedModel.geometry.printable_width_dots,
                  dpi: selectedModel.geometry.dpi,
                })} · {selectedModel.transport.kind.toUpperCase()} · {label(
                  ANDROID_SUPPORT_LABELS,
                  selectedModel.android_support,
                )}
              {:else}{t(
                  "Choose the exact model printed on the device.",
                )}{/if}</small
            ></label
          >
          {#if selectedModel}<p class="model-support-note">
              {#if selectedModel.android_support === "verified"}
                {t(
                  "This model has a Pandary-confirmed physical Android print result.",
                )}
              {:else if selectedModel.android_support === "experimental"}
                {t(
                  "Android has this protocol-family driver, but the exact model is not physically verified. Pair and inspect it on the phone, then explicitly enable experimental printing there.",
                )}
              {:else}
                {t(
                  "The model is available for configuration and preview; this Android build will keep it in simulation until its protocol driver is implemented.",
                )}
              {/if}
            </p>{/if}
          <div class="two-column">
            <label class="field"
              ><span>{t("Loaded label stock")}</span><select
                class="select"
                bind:value={profileMedia}
                required
                ><option value="" disabled>{t("Select stock")}</option><optgroup
                  label={selectedModel?.media_preset_keys.length
                    ? t("Compatible built-in stock")
                    : t("Built-in stock")}
                  >{#each compatibleMedia as preset (preset.key)}<option
                      value={`catalog:${preset.key}`}
                      >{stockOptionLabel(preset)}</option
                    >{/each}</optgroup
                >{#if ownMedia.length}<optgroup label={t("Custom stock")}
                    >{#each ownMedia as value (value.id)}<option
                        value={`custom:${value.id}`}
                        >{value.height_mm === null
                          ? t("{name} · {width} × continuous mm", {
                              name: value.display_name,
                              width: value.width_mm,
                            })
                          : t("{name} · {width} × {height} mm", {
                              name: value.display_name,
                              width: value.width_mm,
                              height: value.height_mm,
                            })}</option
                      >{/each}</optgroup
                  >{/if}</select
              ></label
            ><label class="field"
              ><span>{t("Android print agent")}</span><select
                class="select"
                bind:value={profileAgentId}
                ><option value="">{t("Assign later")}</option
                >{#each agents as agent (agent.id)}<option value={agent.id}
                    >{agent.display_name} · {label(
                      AGENT_STATUS_LABELS,
                      agent.status,
                    )}</option
                  >{/each}</select
              ></label
            >
          </div>
          <label class="field"
            ><span>{t("Label template")}</span><select
              class="select"
              bind:value={profileTemplate}
              >{#each templates.filter((template) => template.lifecycle_state === "active") as template (template.id)}<option
                  value={`${template.stable_key}@${template.revision}`}
                  >{t("{name} · r{revision}", {
                    name: template.display_name,
                    revision: template.revision,
                  })}</option
                >{/each}</select
            ></label
          >
          {#if modelSettings.length}<fieldset class="settings-fieldset">
              <legend>{t("Model-supported settings")}</legend>
              <div class="setting-grid">
                {#each modelSettings as [key, capability] (key)}<label
                    class="field"
                    ><span>{capabilityLabel(key)}</span
                    >{#if capability.values?.length}<select
                        class="select"
                        bind:value={settingValues[key]}
                        >{#each capability.values as value (value)}<option
                            {value}>{value}</option
                          >{/each}</select
                      >{:else}<input
                        class="input"
                        bind:value={settingValues[key]}
                        type="number"
                        min={capability.min ?? undefined}
                        max={capability.max ?? undefined}
                      />{/if}</label
                  >{/each}
              </div>
            </fieldset>{/if}
          <div class="modal-actions">
            <button
              class="button ghost"
              type="button"
              onclick={() => (modal = null)}>{t("Cancel")}</button
            ><button
              class="button primary"
              type="submit"
              disabled={busy === "profile"}
              >{#if busy === "profile"}<LoaderCircle
                  class="spin"
                  size={15}
                />{/if}
              {t("Save printer")}</button
            >
          </div>
        </form>
      {:else if modal === "media"}
        <div class="card-header">
          <div>
            <h2 id="printer-modal-title">
              {editingMediaId
                ? t("Edit label stock")
                : t("Add custom label stock")}
            </h2>
          </div>
          <button
            class="icon-button"
            type="button"
            aria-label={t("Close")}
            onclick={() => (modal = null)}><X size={18} /></button
          >
        </div>
        <form class="modal-form" onsubmit={saveMedia}>
          <div class="two-column">
            <label class="field"
              ><span>{t("Name")}</span><input
                class="input"
                bind:value={mediaName}
                placeholder={t("Generic 50 × 30 mm")}
                required
              /></label
            ><label class="field"
              ><span>{t("Stable key")}</span><input
                class="input"
                bind:value={mediaKey}
                disabled={Boolean(editingMediaId)}
                pattern="[a-z0-9][a-z0-9_\-]*"
                placeholder="generic_50x30"
                required
              /></label
            >
          </div>
          <label class="field"
            ><span>{t("Stock type")}</span><select
              class="select"
              bind:value={mediaType}
              disabled={Boolean(editingMediaId)}
              ><option value="die_cut">{t("Pre-cut labels")}</option><option
                value="continuous">{t("Continuous roll")}</option
              ></select
            ></label
          >
          <div class="three-column">
            <label class="field"
              ><span>{t("Width (mm)")}</span><input
                class="input"
                bind:value={mediaWidth}
                type="number"
                min="1"
                max="1000"
                step="0.1"
              /></label
            >{#if mediaType === "die_cut"}<label class="field"
                ><span>{t("Height (mm)")}</span><input
                  class="input"
                  bind:value={mediaHeight}
                  type="number"
                  min="1"
                  max="2000"
                  step="0.1"
                /></label
              ><label class="field"
                ><span>{t("Gap (mm)")}</span><input
                  class="input"
                  bind:value={mediaGap}
                  type="number"
                  min="0"
                  max="100"
                  step="0.1"
                /></label
              >{/if}
          </div>
          <div class="modal-actions">
            <button
              class="button ghost"
              type="button"
              onclick={() => (modal = null)}>{t("Cancel")}</button
            ><button
              class="button primary"
              type="submit"
              disabled={busy === "media"}>{t("Save stock")}</button
            >
          </div>
        </form>
      {:else}
        <div class="card-header">
          <div>
            <p class="eyebrow">{t("Immutable revision")}</p>
            <h2 id="printer-modal-title">{t("Label content")}</h2>
          </div>
          <button
            class="icon-button"
            type="button"
            aria-label={t("Close")}
            disabled={busy === "template"}
            onclick={() => (modal = null)}><X size={18} /></button
          >
        </div>
        <form class="modal-form" onsubmit={saveTemplate}>
          <fieldset class="template-fields" disabled={pendingTemplate !== null}>
            <div class="two-column">
              <label class="field"
                ><span>{t("Template name")}</span><input
                  class="input"
                  bind:value={templateName}
                  required
                /></label
              ><label class="field"
                ><span>{t("Stable key")}</span><input
                  class="input"
                  bind:value={templateKey}
                  disabled={editedTemplateKey !== null}
                  pattern="[a-z0-9][a-z0-9_\-]*"
                  required
                /></label
              >
            </div>
            <div class="three-column">
              <label class="field"
                ><span>{t("Layout")}</span><select
                  class="select"
                  bind:value={templateLayout}
                  ><option value="adaptive">{t("Adaptive")}</option><option
                    value="compact">{t("Compact")}</option
                  ><option value="standard">{t("Standard")}</option><option
                    value="large">{t("Large")}</option
                  ></select
                ></label
              ><label class="field"
                ><span>{t("QR resilience")}</span><select
                  class="select"
                  bind:value={templateEcc}
                  ><option value="M">{t("Medium")}</option><option value="Q"
                    >{t("Quartile")}</option
                  ><option value="H">{t("High")}</option></select
                ></label
              ><label class="field"
                ><span>{t("Margin (mm)")}</span><input
                  class="input"
                  bind:value={templateMargin}
                  type="number"
                  min="0"
                  max="20"
                  step="0.25"
                /></label
              >
            </div>
            <fieldset class="settings-fieldset">
              <legend>{t("Optional text")}</legend>
              <div class="check-grid">
                <label
                  ><input type="checkbox" bind:checked={templateHumanCode} />
                  {t("Human-readable code")}</label
                ><label
                  ><input type="checkbox" bind:checked={templateItemName} />
                  {t("Item or container name")}</label
                ><label
                  ><input type="checkbox" bind:checked={templateKind} />
                  {t("Kind")}</label
                ><label
                  ><input type="checkbox" bind:checked={templateBreadcrumb} />
                  {t("Full location path")}</label
                >
              </div>
            </fieldset>
          </fieldset>
          <p class="revision-note">
            {#if pendingTemplate}
              {#if pendingTemplate.created}{t("Revision {revision} is saved.", {
                  revision: pendingTemplate.created.revision,
                })}{:else}{t(
                  "This save may already have created a revision.",
                )}{/if}
              {t(
                "Retry resumes the same save and checks current settings. Fields stay locked until recovery finishes or is stopped. Closing this dialog keeps recovery available on this page. Reloading or leaving the page clears local recovery.",
              )}
            {:else if editedTemplateKey === null}
              {t(
                "Saving creates a new revision and points the current default printer at it. Existing queued jobs retain their original layout.",
              )}
            {:else}
              {t(
                "Saving creates a new revision, and whatever uses this template prints with it from then on. Queued labels keep the old one.",
              )}
            {/if}
          </p>
          <div class="modal-actions">
            <button
              class="button ghost"
              type="button"
              disabled={busy === "template"}
              onclick={() => (modal = null)}
              >{pendingTemplate ? t("Close") : t("Cancel")}</button
            >{#if pendingTemplate}<button
                class="button ghost"
                type="button"
                disabled={busy === "template"}
                onclick={stopTemplateRecovery}
                >{t("Stop recovery and reload")}</button
              >{/if}<button
              class="button primary"
              type="submit"
              disabled={busy === "template"}
              >{pendingTemplate
                ? t("Resume save")
                : t("Create revision")}</button
            >
          </div>
        </form>
      {/if}
    </div>
  </Dialog>
{/if}

<style>
  .printer-settings {
    min-width: 0;
    container-type: inline-size;
  }
  .printer-loading {
    display: flex;
    min-height: 12rem;
    align-items: center;
    justify-content: center;
    gap: 0.6rem;
    color: var(--muted);
  }
  .printer-intro {
    display: flex;
    align-items: center;
    gap: 0.85rem;
    padding: 1rem 1.2rem;
    margin-bottom: 1rem;
  }
  .printer-intro h2,
  .printer-intro p {
    margin: 0;
  }
  .printer-intro p {
    max-width: 55rem;
    color: var(--muted);
    font-size: 0.76rem;
  }
  .intro-icon,
  .profile-icon {
    display: grid;
    flex: 0 0 2.8rem;
    width: 2.8rem;
    height: 2.8rem;
    place-items: center;
    border-radius: 0.75rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .catalogue-revision {
    margin-left: auto;
    color: var(--faint);
    font-family: ui-monospace, monospace;
    font-size: 0.62rem;
  }
  .printer-grid {
    display: grid;
    grid-template-columns: minmax(0, 2fr) minmax(16rem, 0.8fr);
    gap: 1rem;
    align-items: start;
  }
  .header-actions,
  .profile-actions {
    display: flex;
    gap: 0.4rem;
    align-items: center;
  }
  .empty-printers,
  .agent-empty {
    display: flex;
    gap: 0.8rem;
    padding: 1.2rem;
    color: var(--muted);
  }
  .empty-printers > span {
    display: grid;
    flex: 0 0 2.8rem;
    height: 2.8rem;
    place-items: center;
    border-radius: 0.75rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .empty-printers p,
  .agent-empty p {
    margin: 0.15rem 0 0;
    font-size: 0.74rem;
  }
  .profile-row {
    display: flex;
    align-items: center;
    gap: 0.7rem;
    padding: 0.8rem 1.2rem;
  }
  .profile-row + .profile-row {
    border-top: 1px solid var(--line);
  }
  .profile-copy {
    display: grid;
    min-width: 0;
    flex: 1;
    gap: 0.1rem;
  }
  .profile-title {
    display: flex;
    align-items: center;
    gap: 0.4rem;
  }
  .profile-copy > span {
    color: var(--muted);
    font-size: 0.72rem;
  }
  .profile-copy > small {
    overflow: hidden;
    color: var(--faint);
    font-size: 0.64rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .mini-pill {
    padding: 0.08rem 0.38rem;
    border-radius: 99px;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.58rem;
    font-weight: 720;
  }
  .agent-list {
    display: grid;
    padding: 0 0.9rem 0.9rem;
  }
  .agent-list > div {
    display: flex;
    align-items: flex-start;
    gap: 0.55rem;
    padding: 0.65rem 0.3rem;
    border-top: 1px solid var(--line);
  }
  .agent-list span:last-child {
    display: grid;
    min-width: 0;
  }
  .agent-list small {
    overflow: hidden;
    color: var(--muted);
    font-size: 0.64rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .agent-dot {
    flex: 0 0 0.5rem;
    width: 0.5rem;
    height: 0.5rem;
    margin-top: 0.38rem;
    border-radius: 50%;
    background: var(--faint);
  }
  .agent-dot.online {
    background: var(--positive);
    box-shadow: 0 0 0 3px var(--positive-wash);
  }
  .template-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 1rem;
    margin-top: 1rem;
    align-items: stretch;
  }
  .defaults-form {
    display: grid;
    grid-template-columns: 1.2fr 1fr 0.45fr auto;
    gap: 0.7rem;
    padding: 1rem 1.2rem;
    align-items: end;
  }
  .save-policy {
    min-height: 2.5rem;
  }
  .durability-note {
    display: flex;
    align-items: flex-start;
    gap: 0.6rem;
    margin: 0 1.2rem 1.2rem;
    padding: 0.75rem;
    border-radius: 0.65rem;
    background: var(--positive-wash);
    color: var(--positive);
  }
  .durability-note span {
    display: grid;
  }
  .durability-note small {
    opacity: 0.85;
    font-size: 0.67rem;
  }
  .queue-card {
    margin-top: 1rem;
  }
  .queue-empty {
    padding: 1.2rem;
    color: var(--muted);
  }
  .job-row {
    position: relative;
    border-top: 1px solid var(--line);
  }
  .job-summary {
    display: flex;
    width: 100%;
    align-items: center;
    gap: 0.7rem;
    padding: 0.75rem 3.4rem 0.75rem 1.2rem;
    border: 0;
    background: transparent;
    color: inherit;
    cursor: pointer;
    text-align: left;
  }
  .job-summary:hover {
    background: color-mix(in srgb, var(--raised) 70%, transparent);
  }
  .job-icon {
    display: grid;
    color: var(--muted);
  }
  .job-copy {
    display: grid;
    min-width: 0;
    flex: 1;
  }
  .job-copy small {
    color: var(--muted);
    font-family: ui-monospace, monospace;
    font-size: 0.62rem;
  }
  .cancel-job {
    position: absolute;
    top: 0.65rem;
    right: 0.8rem;
  }
  .job-detail {
    display: grid;
    gap: 0.45rem;
    padding: 0 1.2rem 0.9rem 3.6rem;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .job-detail > span {
    display: flex;
    gap: 0.4rem;
    align-items: center;
  }
  .job-error {
    display: grid;
    margin: 0;
    padding: 0.6rem;
    border-radius: 0.55rem;
    background: var(--danger-wash);
    color: var(--danger);
  }
  .attempt {
    display: grid;
    padding: 0.55rem;
    border: 1px solid var(--line);
    border-radius: 0.55rem;
  }
  .attempt small {
    color: var(--danger);
  }
  .modal {
    width: min(100%, 48rem);
    max-height: calc(100vh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  .modal-form {
    display: grid;
    gap: 0.9rem;
    padding: 1.2rem;
  }
  .model-support-note {
    margin: -0.25rem 0 0;
    padding: 0.7rem 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    color: var(--muted);
    font-size: 0.72rem;
    line-height: 1.45;
  }
  .three-column {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 0.75rem;
  }
  .settings-fieldset {
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
  }
  .settings-fieldset legend {
    padding: 0 0.3rem;
    color: var(--muted);
    font-size: 0.7rem;
    font-weight: 700;
  }
  .setting-grid,
  .check-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.65rem;
  }
  .check-grid label {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    font-size: 0.75rem;
  }
  .check-grid input {
    accent-color: var(--accent);
  }
  .template-fields {
    border: 0;
    padding: 0;
    margin: 0;
    min-width: 0;
    display: grid;
    gap: 0.9rem;
  }
  .revision-note {
    margin: 0;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .modal-actions {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.55rem;
  }
  @container (max-width: 54rem) {
    .printer-intro {
      flex-wrap: wrap;
      align-items: flex-start;
    }
    .catalogue-revision {
      margin-left: 0;
    }
    .printer-grid,
    .template-grid {
      grid-template-columns: 1fr;
    }
    .profiles-card .card-header,
    .defaults-card .card-header {
      display: grid;
      gap: 0.8rem;
    }
    .header-actions {
      flex-wrap: wrap;
      justify-content: flex-start;
    }
    .defaults-form {
      grid-template-columns: 1fr 1fr;
    }
  }
  @container (max-width: 38rem) {
    .profile-row {
      flex-wrap: wrap;
    }
    .profile-actions {
      width: 100%;
      flex-wrap: wrap;
      margin-left: 3.5rem;
    }
    .profile-row .status-pill {
      margin-left: 3.5rem;
    }
    .defaults-form,
    .setting-grid,
    .check-grid,
    .three-column {
      grid-template-columns: 1fr;
    }
  }
  @media (max-width: 760px) {
    .catalogue-revision {
      display: none;
    }
  }
  @media (max-width: 520px) {
    .profile-row .status-pill {
      order: 4;
    }
  }
</style>
