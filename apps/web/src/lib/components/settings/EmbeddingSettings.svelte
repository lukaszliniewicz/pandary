<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import Archive from "@lucide/svelte/icons/archive";
  import Database from "@lucide/svelte/icons/database";
  import ImageIcon from "@lucide/svelte/icons/image";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Plus from "@lucide/svelte/icons/plus";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import Search from "@lucide/svelte/icons/search";
  import TestTube2 from "@lucide/svelte/icons/test-tube-2";
  import Type from "@lucide/svelte/icons/type";
  import X from "@lucide/svelte/icons/x";
  import Zap from "@lucide/svelte/icons/zap";
  import { onDestroy } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import { confirmAction } from "$lib/confirm.svelte";
  import RetiredList from "$lib/components/settings/RetiredList.svelte";
  import { PROVIDER_CALL_TIMEOUT_MS } from "$lib/api/timeouts";
  import { newUuid } from "$lib/browserCrypto";
  import type { EmbeddingModelRevision, ModelEndpoint } from "$lib/api/types";
  import { notify } from "$lib/stores/toasts";
  import { authState } from "$lib/stores/auth";
  import { sessionIdentity } from "$lib/sessionScope";
  import {
    type EmbeddingDraft,
    usableEmbeddingEndpoints,
    embeddingDraftFor,
    embeddingProjectionPayload,
    nextEmbeddingRevision,
    buildLabel,
    buildProgress,
    buildCountLabel,
    actionLabel,
  } from "$lib/embeddingProjections";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";

  const lifecycleLabels: Record<string, string> = {
    draft: t("draft"),
    tested: t("tested"),
    active: t("active"),
    retired: t("retired"),
  };
  const modalityLabels: Record<string, string> = {
    text: t("text"),
    image: t("image"),
    multimodal: t("multimodal"),
  };
  const distanceLabels: Record<string, string> = {
    cosine: t("cosine"),
    inner_product: t("inner product"),
    l2: t("l2"),
  };

  let revisions: EmbeddingModelRevision[] = $state([]);
  let endpoints: ModelEndpoint[] = $state([]);
  const usedRevisions = $derived(
    revisions.filter((revision) => revision.lifecycle_state !== "retired"),
  );
  const retiredRevisions = $derived(
    revisions.filter((revision) => revision.lifecycle_state === "retired"),
  );
  let loading = $state(false);
  let reading = $state(false);
  let busyId = $state("");
  let modal = $state(false);
  let draft: EmbeddingDraft = $state(embeddingDraftFor());
  let readError = $state("");
  let writeError = $state("");
  let refreshNotice = $state("");
  let needsReview = $state(false);
  let reviewed = $state(false);
  let newOperation = $state(false);
  let identity = $state<string | null>(null);
  let generation = 0;
  let revisionRead = 0;
  let loadedIdentity: string | null = null;
  let disposed = false;
  let pollTimer: ReturnType<typeof setTimeout> | undefined;
  const BUILD_POLL_INTERVAL_MS = 3_000;
  const canManage = $derived(
    $authState.status === "authenticated" &&
      ["owner", "admin"].includes($authState.session.role),
  );
  const blocked = $derived(
    Boolean(busyId) || loading || reading || needsReview || Boolean(readError),
  );
  const usableEndpoints = $derived(usableEmbeddingEndpoints(endpoints));
  const nextRevision = $derived(
    nextEmbeddingRevision(revisions, draft.stableKey),
  );

  const unsubscribeAuth = authState.subscribe((state) => {
    const next = sessionIdentity(state);
    if (next === identity) return;
    identity = next;
    generation += 1;
    revisionRead += 1;
    loadedIdentity = null;
    stopPolling();
    revisions = [];
    endpoints = [];
    clearEditor();
    loading = false;
    reading = false;
    busyId = "";
    readError = "";
    writeError = "";
    refreshNotice = "";
    needsReview = false;
    reviewed = false;
    newOperation = false;
  });
  $effect(() => syncIdentity(identity, canManage));
  function syncIdentity(
    currentIdentity: string | null,
    allowed: boolean,
  ): void {
    if (
      !disposed &&
      currentIdentity &&
      allowed &&
      loadedIdentity !== currentIdentity
    ) {
      loadedIdentity = currentIdentity;
      void load();
    }
  }
  onDestroy(() => {
    disposed = true;
    generation += 1;
    revisionRead += 1;
    stopPolling();
    clearEditor();
    unsubscribeAuth();
  });
  function current(
    expectedGeneration: number,
    expectedIdentity: string | null,
  ): boolean {
    return (
      !disposed &&
      canManage &&
      generation === expectedGeneration &&
      identity === expectedIdentity
    );
  }
  function stopPolling(): void {
    if (pollTimer !== undefined) {
      clearTimeout(pollTimer);
      pollTimer = undefined;
    }
  }
  function scheduleBuildPoll(): void {
    stopPolling();
    if (
      !disposed &&
      canManage &&
      !busyId &&
      !modal &&
      !loading &&
      !reading &&
      !needsReview &&
      !readError &&
      revisions.some((revision) => revision.build_status === "building")
    ) {
      pollTimer = setTimeout(
        () => void refreshBuilds(),
        BUILD_POLL_INTERVAL_MS,
      );
    }
  }
  async function refreshBuilds(): Promise<void> {
    if (
      disposed ||
      !canManage ||
      busyId ||
      modal ||
      loading ||
      reading ||
      needsReview ||
      readError
    )
      return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = ++revisionRead;
    const ownsRead = () =>
      current(expectedGeneration, expectedIdentity) && request === revisionRead;
    reading = true;
    try {
      const refreshed =
        await api<EmbeddingModelRevision[]>("/embedding-models");
      if (ownsRead()) revisions = refreshed;
    } catch (error) {
      if (ownsRead())
        readError =
          error instanceof Error
            ? error.message
            : t("Could not refresh search models");
    } finally {
      if (ownsRead()) {
        reading = false;
        scheduleBuildPoll();
      }
    }
  }
  async function load(): Promise<boolean> {
    if (disposed || !canManage) return false;
    stopPolling();
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = ++revisionRead;
    const ownsRead = () =>
      current(expectedGeneration, expectedIdentity) && request === revisionRead;
    loading = true;
    reading = true;
    readError = "";
    reviewed = false;
    try {
      const [loadedRevisions, loadedEndpoints] = await Promise.all([
        api<EmbeddingModelRevision[]>("/embedding-models"),
        api<ModelEndpoint[]>("/models"),
      ]);
      if (!ownsRead()) return false;
      revisions = loadedRevisions;
      endpoints = loadedEndpoints;
      refreshNotice = "";
      if (needsReview) reviewed = true;
      return true;
    } catch (error) {
      if (ownsRead())
        readError =
          error instanceof Error
            ? error.message
            : t("Could not load search models");
      return false;
    } finally {
      if (ownsRead()) {
        loading = false;
        reading = false;
        scheduleBuildPoll();
      }
    }
  }
  async function refreshProjections(): Promise<void> {
    if (disposed || !canManage || busyId || loading || (modal && !needsReview))
      return;
    await load();
  }
  function finishReview(): void {
    if (
      disposed ||
      !canManage ||
      busyId ||
      loading ||
      reading ||
      modal ||
      !needsReview ||
      !reviewed ||
      readError
    )
      return;
    needsReview = false;
    reviewed = false;
    writeError = "";
    newOperation = true;
    scheduleBuildPoll();
  }
  function clearEditor(): void {
    modal = false;
    draft = embeddingDraftFor();
  }
  function openCreate(): void {
    if (disposed || !canManage || blocked || modal) return;
    stopPolling();
    draft = embeddingDraftFor(usableEndpoints[0] ?? null);
    writeError = "";
    modal = true;
  }
  function dismissEditor(): void {
    clearEditor();
    scheduleBuildPoll();
  }
  function closeEditor(): void {
    if (busyId) return;
    dismissEditor();
    if (!needsReview) writeError = "";
  }
  function applyEndpointDefaults(): void {
    if (blocked || !modal) return;
    const defaults = embeddingDraftFor(
      usableEndpoints.find((endpoint) => endpoint.id === draft.endpointId) ??
        null,
    );
    draft = { ...defaults, stableKey: draft.stableKey };
  }
  function recordWriteFailure(error: unknown): void {
    if (error instanceof ApiError && error.status === 409) {
      writeError = t(
        "Search projection state changed. Refresh projections, close the editor if it is open, and review current results before starting a new operation.",
      );
      needsReview = true;
    } else if (
      error instanceof ApiError &&
      error.status >= 400 &&
      error.status < 500 &&
      error.status !== 408
    ) {
      writeError = error.message;
    } else {
      writeError = t(
        "Could not confirm the search model operation. It may already have run. Refresh projections, close the editor if it is open, and review current results before starting a new operation.",
      );
      needsReview = true;
    }
    reviewed = false;
  }
  async function retire(revision: EmbeddingModelRevision): Promise<void> {
    const serving = revision.active_generation !== null;
    const confirmed = await confirmAction({
      title: t("Retire {stableKey} revision {revision}?", {
        stableKey: revision.stable_key,
        revision: revision.revision,
      }),
      body: serving
        ? t(
            "Search uses it now. Its vectors are removed, and search falls back to words and filters unless another search model is active. After restoring, it has to be built again.",
          )
        : t(
            "Its vectors are removed. After restoring, it has to be built again before search can use it.",
          ),
      confirm: t("Retire search model"),
      tone: "danger",
    });
    if (confirmed)
      await action(
        `/embedding-models/${revision.id}/retire`,
        revision.id,
        t("Search model retired."),
      );
  }
  async function createProjection(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (disposed || !canManage || !modal || blocked) return;
    if (
      !draft.endpointId ||
      draft.dimensions === undefined ||
      !Number.isInteger(draft.dimensions) ||
      draft.dimensions < 1 ||
      draft.dimensions > 65535
    ) {
      writeError = t(
        "Choose an endpoint and enter vector dimensions from 1 to 65535.",
      );
      return;
    }
    const body = embeddingProjectionPayload(draft, revisions, newUuid());
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    stopPolling();
    busyId = "new-projection";
    writeError = "";
    newOperation = false;
    try {
      await api<EmbeddingModelRevision>("/embedding-models", {
        method: "POST",
        json: body,
      });
      if (!current(expectedGeneration, expectedIdentity)) return;
      dismissEditor();
      notify(
        t("Search projection created. Test it before activation."),
        "positive",
      );
      if (!(await load()) && current(expectedGeneration, expectedIdentity))
        refreshNotice = t(
          "The projection was created, but the list could not be refreshed. Use Refresh projections to load it.",
        );
    } catch (error) {
      if (current(expectedGeneration, expectedIdentity))
        recordWriteFailure(error);
    } finally {
      if (current(expectedGeneration, expectedIdentity)) {
        busyId = "";
        scheduleBuildPoll();
      }
    }
  }
  async function action(
    path: string,
    id: string,
    fallback: string,
  ): Promise<void> {
    if (
      disposed ||
      !canManage ||
      blocked ||
      modal ||
      !revisions.some((revision) => revision.id === id)
    )
      return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    stopPolling();
    busyId = id;
    writeError = "";
    newOperation = false;
    try {
      const response = await api<{
        success?: boolean;
        detail?: string;
        scheduled?: number;
      }>(path, { method: "POST", timeoutMs: PROVIDER_CALL_TIMEOUT_MS });
      if (!current(expectedGeneration, expectedIdentity)) return;
      if (response.success === false)
        notify(response.detail || t("The embedding probe failed."), "danger");
      else
        notify(
          response.detail ||
            (typeof response.scheduled === "number"
              ? t(
                  "{count, plural, one {# catalogue record queued.} other {# catalogue records queued.}}",
                  { count: response.scheduled },
                )
              : fallback),
          "positive",
        );
      if (!(await load()) && current(expectedGeneration, expectedIdentity))
        refreshNotice =
          response.success === false
            ? t(
                "The probe failed, but the projection list could not be refreshed. Use Refresh projections to load it.",
              )
            : t(
                "The operation was accepted, but the projection list could not be refreshed. Use Refresh projections to load it.",
              );
    } catch (error) {
      if (current(expectedGeneration, expectedIdentity))
        recordWriteFailure(error);
    } finally {
      if (current(expectedGeneration, expectedIdentity)) {
        busyId = "";
        scheduleBuildPoll();
      }
    }
  }
  function modalityIcon(
    value: EmbeddingModelRevision["modality"],
  ): typeof Search {
    return value === "image" ? ImageIcon : value === "text" ? Type : Search;
  }
</script>

{#snippet recovery()}
  {#if readError || writeError || refreshNotice || needsReview || newOperation}
    <div class="settings-section" role="status">
      {#if writeError}<p>{writeError}</p>{/if}
      {#if refreshNotice}<p>{refreshNotice}</p>{/if}
      {#if readError}<p>{readError}</p>{/if}
      {#if needsReview || readError || refreshNotice}
        <button
          class="button small"
          type="button"
          disabled={Boolean(busyId) || loading}
          onclick={refreshProjections}>{t("Refresh projections")}</button
        >
      {/if}
      {#if needsReview && reviewed && !modal && !readError}
        <p class="small-copy">
          {t(
            "Current projections and generations do not confirm the earlier request. Any further probe or completed-build retry starts a new operation and may incur provider charges.",
          )}
        </p>
        <button
          class="button small"
          type="button"
          disabled={Boolean(busyId) || loading || reading}
          onclick={finishReview}>{t("Finish projection review")}</button
        >
      {/if}
      {#if newOperation}<p class="small-copy">
          {t(
            "The next action starts a new operation. A probe or another build can send new requests to the provider.",
          )}
        </p>{/if}
    </div>
  {/if}
{/snippet}

<section class="card">
  <div class="card-header">
    <div>
      <h2>{t("Semantic and image search")}</h2>
      <p class="muted small-copy">
        {t(
          "Immutable projections keep vectors reproducible. Lexical search always remains available, even while an index is rebuilding.",
        )}
      </p>
    </div>
    <div class="header-actions">
      <button
        class="button small"
        type="button"
        disabled={!canManage ||
          loading ||
          Boolean(busyId) ||
          (modal && !needsReview)}
        onclick={refreshProjections}
        aria-label={t("Refresh embedding projections")}
        ><RefreshCw size={15} /> {t("Refresh")}</button
      ><button
        class="button small primary icon-only"
        type="button"
        aria-label={t("Add projection")}
        title={t("Add a search projection")}
        disabled={!canManage || blocked || modal}
        onclick={openCreate}><Plus size={17} /></button
      >
    </div>
  </div>
  {#if !modal}{@render recovery()}{/if}
  {#if !canManage}<p class="settings-section muted">
      {t(
        "Only workspace owners and administrators can manage search projections.",
      )}
    </p>
  {:else if loading && revisions.length === 0}<div class="settings-loading">
      <LoaderCircle class="spin" size={21} />
      {t("Loading search models…")}
    </div>
  {:else if usedRevisions.length === 0}<div class="empty-configuration">
      <span class="configuration-icon"><Search size={22} /></span>
      <div>
        <strong>{t("No embedding projection configured")}</strong>
        <p>
          {t(
            "Catalogue search currently uses exact identifiers, full text, fuzzy titles, and facets. Add a tested text, image, or shared multimodal embedding space when you want smart retrieval.",
          )}
        </p>
      </div>
    </div>
  {:else}<div class="projection-list">
      {#each usedRevisions as revision (revision.id)}
        {@const Icon = modalityIcon(revision.modality)}
        <article class="projection-row">
          <span class="projection-icon"><Icon size={18} /></span>
          <div class="row-copy">
            <strong
              >{revision.stable_key}
              <small>{t("r{revision}", { revision: revision.revision })}</small
              ></strong
            >
            <span
              >{t(
                "{endpoint} · {modality} · {dimensions, plural, one {# dimension} other {# dimensions}} · {metric}",
                {
                  endpoint:
                    revision.endpoint_alias || revision.model_identifier,
                  modality:
                    modalityLabels[revision.modality] ?? revision.modality,
                  dimensions: revision.dimensions,
                  metric:
                    distanceLabels[revision.distance_metric] ??
                    revision.distance_metric.replaceAll("_", " "),
                },
              )}</span
            >
            <small
              >{#if revision.test_detail}{t(
                  "{nodes, plural, one {# item vector} other {# item vectors}} · {media, plural, one {# image vector} other {# image vectors}} · {detail}",
                  {
                    nodes: revision.indexed_nodes,
                    media: revision.indexed_media,
                    detail: revision.test_detail,
                  },
                )}{:else}{t(
                  "{nodes, plural, one {# item vector} other {# item vectors}} · {media, plural, one {# image vector} other {# image vectors}}",
                  {
                    nodes: revision.indexed_nodes,
                    media: revision.indexed_media,
                  },
                )}{/if}</small
            >
            {#if revision.build_status || revision.active_generation !== null}
              <div
                class:danger={revision.build_status === "failed"}
                class:building={revision.build_status === "building"}
                class="build-state"
                aria-live="polite"
              >
                <div class="build-heading">
                  <b>{buildLabel(revision)}</b><span
                    >{buildCountLabel(revision)}</span
                  >
                </div>
                {#if !revision.build_progress_known}
                  <small
                    >{t(
                      "This legacy generation can serve search, but its original completion total was not recorded. Start a fresh rebuild to establish audited progress.",
                    )}</small
                  >
                {:else if revision.build_status === "building"}
                  <div
                    class="progress-track"
                    role="progressbar"
                    aria-label={t(
                      "Embedding generation {buildGeneration} progress",
                      { buildGeneration: revision.build_generation ?? "" },
                    )}
                    aria-valuemin="0"
                    aria-valuemax="100"
                    aria-valuenow={buildProgress(revision)}
                  >
                    <span style={`width: ${buildProgress(revision)}%`}></span>
                  </div>
                  <small
                    >{#if revision.active_generation !== null}{t(
                        "Search continues to serve generation {generation} until every item in this shadow generation finishes.",
                        { generation: revision.active_generation },
                      )}{:else}{t(
                        "This first generation is not searchable until every item finishes; lexical search remains available.",
                      )}{/if}</small
                  >
                {:else if revision.build_status === "failed"}
                  <small
                    >{t("This generation was not activated.")}
                    {#if revision.active_generation !== null}{t(
                        "Search still serves generation {generation}.",
                        { generation: revision.active_generation },
                      )}{:else}{t("Semantic search remains unavailable.")}{/if}
                    {t(
                      "Review Activity and server logs, resolve the failed job or provider issue, then start a fresh build.",
                    )}</small
                  >
                {:else if revision.build_status === "serving"}
                  <small
                    >{t(
                      "This is the generation currently used for semantic retrieval.",
                    )}</small
                  >
                {/if}
              </div>
            {/if}
          </div>
          <span
            class:positive={revision.lifecycle_state === "active"}
            class:warning={revision.lifecycle_state === "building"}
            class:danger={revision.test_status === "failed" ||
              revision.build_status === "failed"}
            class="status-pill"
            >{lifecycleLabels[revision.lifecycle_state] ??
              revision.lifecycle_state}</span
          >
          <div class="projection-actions">
            {#if revision.lifecycle_state === "draft"}<button
                class="button small"
                type="button"
                disabled={blocked || modal}
                onclick={() =>
                  action(
                    `/embedding-models/${revision.id}/test`,
                    revision.id,
                    t("Embedding probe passed."),
                  )}
                ><TestTube2 size={14} />
                {newOperation ? t("Run new probe") : t("Test")}</button
              >{/if}
            {#if revision.lifecycle_state === "tested"}<button
                class="button small primary"
                type="button"
                disabled={blocked || modal}
                onclick={() =>
                  action(
                    `/embedding-models/${revision.id}/activate`,
                    revision.id,
                    t(
                      "Activation build queued. Semantic search will change only after the complete generation is ready.",
                    ),
                  )}
                ><Zap size={14} />
                {newOperation
                  ? t("Start new activation")
                  : actionLabel(revision)}</button
              >{/if}
            {#if revision.lifecycle_state === "active"}<button
                class="button small"
                type="button"
                disabled={blocked ||
                  modal ||
                  revision.build_status === "building"}
                onclick={() =>
                  action(
                    `/embedding-models/${revision.id}/rebuild`,
                    revision.id,
                    t(
                      "Shadow rebuild queued. Search will keep serving the current generation until it finishes.",
                    ),
                  )}
                ><RefreshCw
                  class={revision.build_status === "building"
                    ? "spin"
                    : undefined}
                  size={14}
                />
                {newOperation
                  ? t("Start new rebuild")
                  : actionLabel(revision)}</button
              >{/if}<button
              class="icon-button"
              type="button"
              aria-label={t("Retire {stableKey} revision {revision}", {
                stableKey: revision.stable_key,
                revision: revision.revision,
              })}
              title={t("Retire")}
              disabled={blocked || modal}
              onclick={() => void retire(revision)}
              ><Archive size={15} /></button
            >
          </div>
        </article>
      {/each}
    </div>{/if}
  {#if canManage}<RetiredList
      title={t("Retired search models")}
      items={retiredRevisions.map((revision) => ({
        id: revision.id,
        name: t("{stableKey} revision {revision}", {
          stableKey: revision.stable_key,
          revision: revision.revision,
        }),
        detail: revision.endpoint_alias || revision.model_identifier,
      }))}
      {busyId}
      disabled={blocked || modal}
      onrestore={(id) =>
        void action(
          `/embedding-models/${id}/restore`,
          id,
          t("Search model restored. Activate it to build its vectors again."),
        )}
    />{/if}
</section>

<section class="card search-behaviour">
  <div class="settings-section">
    <h2>{t("How retrieval is combined")}</h2>
    <p class="muted small-copy">
      {t(
        "Pandary keeps classification and similarity as separate signals. Structured properties answer “what is it?”; embeddings help with “this looks or sounds like what I mean.”",
      )}
    </p>
  </div>
  <div class="retriever-grid">
    <span
      ><b>{t("Exact + identifiers")}</b><small
        >{t("Label UUIDs, human codes, and ISBNs")}</small
      ></span
    ><span
      ><b>{t("Lexical")}</b><small
        >{t("Full text and typo-tolerant titles")}</small
      ></span
    ><span
      ><b>{t("Semantic")}</b><small
        >{t("Meaning across notes, metadata, and location")}</small
      ></span
    ><span
      ><b>{t("Similar photo")}</b><small
        >{t("Shared image or multimodal vector space")}</small
      ></span
    >
  </div>
</section>

{#if modal}
  <Dialog
    labelledby="embedding-editor-heading"
    busy={Boolean(busyId)}
    onclose={closeEditor}
  >
    <div class="modal card">
      <div class="card-header">
        <div>
          <p class="eyebrow">{t("Versioned projection")}</p>
          <h2 id="embedding-editor-heading">
            {t("Add a catalogue embedding model")}
          </h2>
        </div>
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close")}
          disabled={Boolean(busyId)}
          onclick={() => closeEditor()}><X size={18} /></button
        >
      </div>
      {@render recovery()}
      {#if usableEndpoints.length === 0}<div class="modal-empty">
          <Database size={22} />
          <div>
            <strong>{t("No active embedding endpoint")}</strong>
            <p>
              <Rich
                parts={rich(
                  "Add and activate a model with an embedding API dialect and the matching <code>embedding.text</code> or <code>embedding.image</code> capability first.",
                )}
              />
            </p>
          </div>
        </div>
      {:else}<form class="modal-form" onsubmit={createProjection}>
          <div class="two-column">
            <label class="field"
              ><span>{t("Stable projection key")}</span><input
                class="input"
                bind:value={draft.stableKey}
                disabled={blocked}
                required
                pattern="[a-z0-9][a-z0-9._\-]*"
              /></label
            ><label class="field"
              ><span>{t("Revision")}</span><input
                class="input"
                value={nextRevision}
                disabled
              /></label
            >
          </div>
          <label class="field"
            ><span>{t("Active model endpoint")}</span><select
              class="select"
              bind:value={draft.endpointId}
              disabled={blocked}
              required
              onchange={applyEndpointDefaults}
              ><option value="" disabled>{t("Select an endpoint")}</option
              >{#each usableEndpoints as endpoint (endpoint.id)}<option
                  value={endpoint.id}
                  >{endpoint.display_alias} · {endpoint.provider_model_id}</option
                >{/each}</select
            ><small
              >{t(
                "Known endpoint profiles prefill modality, effective dimensions, and licence; the projection probe verifies the actual vector before activation.",
              )}</small
            ></label
          >
          <div class="two-column">
            <label class="field"
              ><span>{t("Modality")}</span><select
                class="select"
                bind:value={draft.modality}
                disabled={blocked}
                ><option value="text">{t("Text catalogue")}</option><option
                  value="image">{t("Images only")}</option
                ><option value="multimodal"
                  >{t("Shared text + image space")}</option
                ></select
              ></label
            ><label class="field"
              ><span>{t("Vector dimensions")}</span><input
                class="input"
                bind:value={draft.dimensions}
                disabled={blocked}
                type="number"
                min="1"
                max="65535"
                required
              /></label
            >
          </div>
          <div class="two-column">
            <label class="field"
              ><span>{t("Distance metric")}</span><select
                class="select"
                bind:value={draft.distanceMetric}
                disabled={blocked}
                ><option value="cosine">{t("Cosine")}</option><option
                  value="inner_product">{t("Inner product")}</option
                ><option value="l2">{t("Euclidean / L2")}</option></select
              ></label
            ><label class="field"
              ><span>{t("Model licence")} <small>{t("optional")}</small></span
              ><input
                class="input"
                bind:value={draft.licenseName}
                disabled={blocked}
                placeholder="Apache-2.0"
              /></label
            >
          </div>
          <label class="check-field"
            ><input
              type="checkbox"
              bind:checked={draft.normalized}
              disabled={blocked}
            /><span
              ><b>{t("L2-normalize vectors before storage")}</b><small
                >{t(
                  "Recommended for cosine and inner-product retrieval unless the endpoint guarantees normalized output.",
                )}</small
              ></span
            ></label
          >
          <div class="modal-actions">
            <button
              class="button ghost"
              type="button"
              disabled={Boolean(busyId)}
              onclick={closeEditor}
              >{needsReview
                ? t("Close and review projections")
                : t("Cancel")}</button
            ><button class="button primary" type="submit" disabled={blocked}
              >{#if busyId === "new-projection"}<LoaderCircle
                  class="spin"
                  size={16}
                />{/if}
              {newOperation
                ? t("Save new projection")
                : t("Save projection")}</button
            >
          </div>
        </form>{/if}
    </div>
  </Dialog>
{/if}

<style>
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
    max-width: 50rem;
    margin: 0.2rem 0 0;
    color: var(--muted);
    font-size: 0.8rem;
  }
  .configuration-icon,
  .projection-icon {
    display: grid;
    flex: 0 0 2.7rem;
    width: 2.7rem;
    height: 2.7rem;
    place-items: center;
    border-radius: 0.75rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .header-actions {
    display: flex;
    align-items: center;
    gap: 0.4rem;
  }
  .projection-row {
    display: flex;
    min-width: 0;
    align-items: flex-start;
    gap: 0.75rem;
    padding: 0.85rem 1.2rem;
  }
  .projection-row + .projection-row {
    border-top: 1px solid var(--line);
  }
  .projection-row .row-copy {
    display: grid;
    min-width: 0;
    flex: 1;
    gap: 0.12rem;
  }
  .projection-row .row-copy strong small {
    color: var(--muted);
  }
  .projection-row .row-copy > span {
    color: var(--muted);
    font-size: 0.72rem;
  }
  .projection-row .row-copy > small {
    overflow: hidden;
    color: var(--faint);
    font-size: 0.65rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .build-state {
    display: grid;
    gap: 0.38rem;
    margin-top: 0.55rem;
    padding: 0.62rem 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--raised);
  }
  .build-state.building {
    border-color: color-mix(in srgb, var(--warning) 25%, var(--line));
    background: var(--warning-wash);
  }
  .build-state.danger {
    border-color: color-mix(in srgb, var(--danger) 28%, var(--line));
    background: var(--danger-wash);
  }
  .build-heading {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 0.75rem;
    font-size: 0.7rem;
  }
  .build-heading span {
    color: var(--muted);
    font-size: 0.64rem;
  }
  .build-state > small {
    color: var(--muted);
    font-size: 0.65rem;
    line-height: 1.45;
  }
  .progress-track {
    height: 0.28rem;
    overflow: hidden;
    border-radius: 999px;
    background: color-mix(in srgb, var(--line) 75%, transparent);
  }
  .progress-track span {
    display: block;
    height: 100%;
    border-radius: inherit;
    background: var(--warning);
    transition: width 0.25s ease;
  }
  .projection-actions {
    display: flex;
    gap: 0.35rem;
  }
  .search-behaviour {
    margin-top: 1rem;
  }
  .retriever-grid {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 0.55rem;
    padding: 0 1.2rem 1.2rem;
  }
  .retriever-grid span {
    display: grid;
    gap: 0.2rem;
    padding: 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
    font-size: 0.72rem;
  }
  .retriever-grid small {
    color: var(--muted);
    font-size: 0.64rem;
  }
  .modal {
    width: min(100%, 46rem);
    max-height: calc(100vh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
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
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
  @media (max-width: 800px) {
    .retriever-grid {
      grid-template-columns: 1fr 1fr;
    }
    .projection-row {
      display: grid;
      grid-template-columns: 2.7rem minmax(0, 1fr);
    }
    .projection-row .row-copy,
    .projection-row > .status-pill,
    .projection-actions {
      grid-column: 2;
    }
    .projection-row .row-copy small {
      overflow: visible;
      white-space: normal;
      overflow-wrap: anywhere;
    }
    .projection-row > .status-pill,
    .projection-actions {
      justify-self: start;
    }
    .projection-actions {
      flex-wrap: wrap;
    }
  }
  @media (max-width: 520px) {
    .header-actions {
      flex-wrap: wrap;
      justify-content: flex-end;
    }
    .retriever-grid {
      grid-template-columns: 1fr;
    }
    .build-heading {
      align-items: flex-start;
      flex-direction: column;
      gap: 0.15rem;
    }
  }
</style>
