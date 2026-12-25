<script lang="ts">
  import { onDestroy } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import type { Provider } from "$lib/api/types";
  import { notify } from "$lib/stores/toasts";
  import { authState } from "$lib/stores/auth";
  import { sessionIdentity } from "$lib/sessionScope";
  import {
    transcriptionProviders,
    transcriptionDraftFor,
    transcriptionSettingsPayload,
    type TranscriptionSettingsView,
    type TranscriptionJobPage,
    type TranscriptionJobView,
  } from "$lib/transcription";
  import { appendPage, nextPagePath } from "$lib/api/paging";
  import LoadMore from "$lib/components/LoadMore.svelte";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";

  const modeLabels: Record<string, string> = {
    off: t("off"),
    local: t("local"),
    remote: t("remote"),
  };
  const jobStateLabels: Record<string, string> = {
    queued: t("queued"),
    running: t("running"),
    retry_wait: t("retry wait"),
    succeeded: t("succeeded"),
    failed: t("failed"),
  };

  let settings: TranscriptionSettingsView | null = $state(null);
  let providers: Provider[] = $state([]);
  let jobs: TranscriptionJobView[] = $state([]);
  let jobsTotal = $state(0);
  let jobsCursor: string | null = $state(null);
  let jobsLoadingMore = $state(false);
  let draft = $state(transcriptionDraftFor(null));
  let loading = $state(false);
  let jobsLoading = $state(false);
  let saving = $state(false);
  let retryingId = $state("");
  let settingsError = $state("");
  let saveError = $state("");
  let jobsError = $state("");
  let retryError = $state("");
  let confirmedRetry = $state(false);
  let settingsReview = $state(false);
  let settingsReviewed = $state(false);
  let retryReview = $state(false);
  let retryReviewed = $state(false);
  let identity = $state<string | null>(null);
  let generation = 0;
  let settingsRead = 0;
  let jobsRead = 0;
  let loadedIdentity: string | null = null;
  let disposed = false;
  const canManage = $derived(
    $authState.status === "authenticated" &&
      ["owner", "admin"].includes($authState.session.role),
  );
  const writeBusy = $derived(saving || Boolean(retryingId));
  const blocked = $derived(
    writeBusy ||
      loading ||
      jobsLoading ||
      settingsReview ||
      retryReview ||
      Boolean(settingsError || jobsError),
  );
  const compatibleProviders = $derived(transcriptionProviders(providers));
  const savedProviderId = $derived.by(
    () => settings?.provider_connection_id ?? null,
  );
  const savedProvider = $derived(
    providers.find((provider) => provider.id === savedProviderId)
      ?.display_name ?? savedProviderId,
  );

  const unsubscribeAuth = authState.subscribe((state) => {
    const next = sessionIdentity(state);
    if (next === identity) return;
    identity = next;
    generation += 1;
    settingsRead += 1;
    jobsRead += 1;
    loadedIdentity = null;
    settings = null;
    providers = [];
    jobs = [];
    draft = transcriptionDraftFor(null);
    loading = false;
    jobsLoading = false;
    saving = false;
    retryingId = "";
    settingsError = "";
    saveError = "";
    jobsError = "";
    retryError = "";
    confirmedRetry = false;
    settingsReview = false;
    settingsReviewed = false;
    retryReview = false;
    retryReviewed = false;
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
      void loadSettings();
      void readJobs();
    }
  }
  onDestroy(() => {
    disposed = true;
    generation += 1;
    settingsRead += 1;
    jobsRead += 1;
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
  function message(error: unknown, fallback: string): string {
    return error instanceof Error ? error.message : fallback;
  }
  function definiteRejection(error: unknown): boolean {
    return (
      error instanceof ApiError &&
      error.status >= 400 &&
      error.status < 500 &&
      error.status !== 408
    );
  }
  async function loadSettings(): Promise<void> {
    if (!canManage || disposed || writeBusy || loading) return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = ++settingsRead;
    const ownsRead = () =>
      current(expectedGeneration, expectedIdentity) && request === settingsRead;
    loading = true;
    settingsError = "";
    settingsReviewed = false;
    try {
      const [configured, connections] = await Promise.all([
        api<TranscriptionSettingsView>("/transcription/settings"),
        api<Provider[]>("/providers"),
      ]);
      if (!ownsRead()) return;
      settings = configured;
      providers = connections;
      if (settingsReview) settingsReviewed = true;
      else draft = transcriptionDraftFor(configured);
    } catch (error) {
      if (ownsRead())
        settingsError = message(
          error,
          t("Could not load transcription settings"),
        );
    } finally {
      if (ownsRead()) loading = false;
    }
  }
  async function readJobs(): Promise<boolean> {
    if (!canManage || disposed || jobsLoading) return false;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = ++jobsRead;
    const ownsRead = () =>
      current(expectedGeneration, expectedIdentity) && request === jobsRead;
    jobsLoading = true;
    jobsError = "";
    retryReviewed = false;
    try {
      const recent = await api<TranscriptionJobPage>("/transcription/jobs");
      if (!ownsRead()) return false;
      jobs = recent.items;
      jobsTotal = recent.total;
      jobsCursor = recent.next_cursor;
      confirmedRetry = false;
      if (retryReview) retryReviewed = true;
      return true;
    } catch (error) {
      if (ownsRead())
        jobsError = message(error, t("Could not refresh transcription jobs"));
      return false;
    } finally {
      if (ownsRead()) jobsLoading = false;
    }
  }
  async function loadMoreJobs(): Promise<void> {
    if (!canManage || disposed || jobsLoadingMore || !jobsCursor) return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = jobsRead;
    const ownsRead = () =>
      current(expectedGeneration, expectedIdentity) && request === jobsRead;
    jobsLoadingMore = true;
    try {
      const page = await api<TranscriptionJobPage>(
        nextPagePath("/transcription/jobs", jobsCursor),
      );
      if (!ownsRead()) return;
      jobs = appendPage(jobs, page.items, (job) => job.id);
      jobsTotal = page.total;
      jobsCursor = page.next_cursor;
    } catch (error) {
      if (ownsRead())
        jobsError = message(error, t("Could not load more transcription jobs"));
    } finally {
      if (ownsRead()) jobsLoadingMore = false;
    }
  }
  async function refreshJobs(): Promise<void> {
    if (!canManage || disposed || writeBusy) return;
    await readJobs();
  }
  function finishSettingsReview(keepDraft: boolean): void {
    if (
      !canManage ||
      disposed ||
      writeBusy ||
      loading ||
      !settingsReview ||
      !settingsReviewed ||
      settingsError ||
      !settings
    )
      return;
    if (!keepDraft) draft = transcriptionDraftFor(settings);
    settingsReview = false;
    settingsReviewed = false;
    saveError = "";
  }
  function finishRetryReview(): void {
    if (
      !canManage ||
      disposed ||
      writeBusy ||
      jobsLoading ||
      !retryReview ||
      !retryReviewed ||
      jobsError
    )
      return;
    retryReview = false;
    retryReviewed = false;
    retryError = "";
  }
  async function save(): Promise<void> {
    if (!canManage || disposed || !settings || blocked) return;
    if (
      draft.mode === "remote" &&
      (!draft.providerId || !draft.modelId.trim())
    ) {
      saveError = t(
        "Choose a connection and enter its transcription model ID.",
      );
      return;
    }
    const body = transcriptionSettingsPayload(draft, settings);
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    saving = true;
    saveError = "";
    try {
      const configured = await api<TranscriptionSettingsView>(
        "/transcription/settings",
        { method: "PUT", json: body },
      );
      if (!current(expectedGeneration, expectedIdentity)) return;
      settings = configured;
      draft = transcriptionDraftFor(configured);
      notify(t("Background transcription settings saved"), "positive");
    } catch (error) {
      if (!current(expectedGeneration, expectedIdentity)) return;
      if (error instanceof ApiError && error.status === 409) {
        saveError = t(
          "Transcription settings changed. Refresh settings and review the current values before starting a new update.",
        );
        settingsReview = true;
      } else if (definiteRejection(error)) {
        saveError = message(error, t("Could not save transcription settings"));
      } else {
        saveError = t(
          "Could not confirm the settings update. It may already have been saved. Refresh settings and review the current values before starting a new update.",
        );
        settingsReview = true;
      }
      settingsReviewed = false;
    } finally {
      if (current(expectedGeneration, expectedIdentity)) saving = false;
    }
  }
  async function retryJob(id: string): Promise<void> {
    if (!canManage || disposed || blocked) return;
    const job = jobs.find((candidate) => candidate.id === id);
    if (!job || job.state !== "failed") return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    if (
      job.provider_mode === "remote" &&
      !window.confirm(
        t(
          "Send this recording to the provider again? The earlier request may already have been accepted and billed. Retrying may incur another charge.",
        ),
      )
    )
      return;
    if (!current(expectedGeneration, expectedIdentity) || blocked) return;
    retryingId = id;
    retryError = "";
    jobsRead += 1;
    try {
      await api<TranscriptionJobView>(
        `/transcription/jobs/${encodeURIComponent(id)}/retry`,
        { method: "POST" },
      );
      if (!current(expectedGeneration, expectedIdentity)) return;
      notify(t("Transcription queued again"), "positive");
      confirmedRetry = true;
      await readJobs();
    } catch (error) {
      if (!current(expectedGeneration, expectedIdentity)) return;
      if (error instanceof ApiError && error.status === 409) {
        retryError = t(
          "The transcription job changed. Refresh recent jobs and review their current state before starting another retry.",
        );
        retryReview = true;
      } else if (definiteRejection(error)) {
        retryError = message(error, t("Could not retry transcription"));
      } else {
        retryError = t(
          "Could not confirm the retry. The recording may already have been sent again. Refresh recent jobs and review their current state before starting another retry.",
        );
        retryReview = true;
      }
      retryReviewed = false;
    } finally {
      if (current(expectedGeneration, expectedIdentity)) retryingId = "";
    }
  }
</script>

<section
  class="card transcription-settings"
  aria-labelledby="transcription-heading"
>
  <div class="settings-section">
    <h2 id="transcription-heading">{t("Background transcription")}</h2>
    <p class="muted small-copy">
      {t(
        "Transcribe audio notes after they sync to the server. The text enters review and is available to passive workers; audio-capable workers can still use the original recording.",
      )}
    </p>
  </div>

  {#if !canManage}
    <p class="settings-section muted">
      {t(
        "Only workspace owners and administrators can manage transcription settings.",
      )}
    </p>
  {:else if loading && !settings}
    <p class="settings-section muted">{t("Loading transcription settings…")}</p>
  {:else if settings}
    {#if saveError || settingsError || settingsReview}
      <div class="settings-section" role="status">
        {#if saveError}<p>{saveError}</p>{/if}
        {#if settingsError}<p>{settingsError}</p>{/if}
        <button
          class="button small"
          type="button"
          disabled={writeBusy || loading}
          onclick={loadSettings}>{t("Refresh settings")}</button
        >
        {#if settingsReview && settingsReviewed && !settingsError}
          <p class="small-copy">
            {#if settings.mode === "remote"}
              {settings.model_id
                ? t(
                    "Current saved settings: {mode} · {model} · {provider} · version {version}. This does not confirm the earlier request.",
                    {
                      mode: modeLabels[settings.mode] ?? settings.mode,
                      model: settings.model_id,
                      provider: savedProvider ?? "",
                      version: settings.version,
                    },
                  )
                : t(
                    "Current saved settings: {mode} · no model · {provider} · version {version}. This does not confirm the earlier request.",
                    {
                      mode: modeLabels[settings.mode] ?? settings.mode,
                      provider: savedProvider ?? "",
                      version: settings.version,
                    },
                  )}
            {:else if settings.model_id}
              {t(
                "Current saved settings: {mode} · {model} · version {version}. This does not confirm the earlier request.",
                {
                  mode: modeLabels[settings.mode] ?? settings.mode,
                  model: settings.model_id,
                  version: settings.version,
                },
              )}
            {:else}
              {t(
                "Current saved settings: {mode} · no model · version {version}. This does not confirm the earlier request.",
                {
                  mode: modeLabels[settings.mode] ?? settings.mode,
                  version: settings.version,
                },
              )}
            {/if}
          </p>
          <button
            class="button small"
            type="button"
            disabled={writeBusy || loading}
            onclick={() => finishSettingsReview(false)}
            >{t("Use current settings")}</button
          >
          <button
            class="button small"
            type="button"
            disabled={writeBusy || loading}
            onclick={() => finishSettingsReview(true)}
            >{t("Use draft for a new update")}</button
          >
        {/if}
      </div>
    {/if}
    <div class="settings-section transcription-form">
      <label for="transcription-mode">{t("Transcription method")}</label>
      <select
        id="transcription-mode"
        bind:value={draft.mode}
        disabled={blocked}
      >
        <option value="off">{t("Off")}</option>
        <option value="local">{t("Local · CrispASR / Parakeet Q8")}</option>
        <option value="remote">{t("OpenAI-compatible API")}</option>
      </select>

      {#if draft.mode === "local"}
        <p class="muted small-copy">
          <Rich
            parts={rich(
              "Pandary installs the pinned Parakeet 0.6B v3 Q8 model when the first note needs it. Transcription runs on this server's CPU and keeps audio local. The <link>Parakeet model</link> is licensed CC-BY-4.0.",
            )}
            >{#snippet link(text)}<a
                href="https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3"
                target="_blank"
                rel="noopener noreferrer">{text}</a
              >{/snippet}</Rich
          >
        </p>
      {:else if draft.mode === "remote"}
        <label for="transcription-provider">{t("Provider connection")}</label>
        <select
          id="transcription-provider"
          bind:value={draft.providerId}
          disabled={blocked}
        >
          <option value="">{t("Choose a connection")}</option>
          {#each compatibleProviders as provider (provider.id)}
            <option value={provider.id}>{provider.display_name}</option>
          {/each}
        </select>
        <label for="transcription-model">{t("Transcription model ID")}</label>
        <input
          id="transcription-model"
          bind:value={draft.modelId}
          disabled={blocked}
          placeholder="gpt-transcribe"
        />
        <p class="muted small-copy">
          <Rich
            parts={rich(
              "Pandary sends the recording to this connection's <code>/audio/transcriptions</code> endpoint. A transcription-only connection can be used without activating a chat model. For a LAN service, add an OpenAI-compatible connection in Models and allow private-network access there. If the service runs on the same host as Pandary, use <code>host.docker.internal</code> rather than <code>localhost</code> in its URL. Hosted APIs may charge for each recording; Pandary's model-generation budget limits do not meter transcription requests.",
            )}
          />
        </p>
      {/if}

      <button class="button" type="button" disabled={blocked} onclick={save}>
        {saving ? t("Saving…") : t("Save transcription settings")}
      </button>
    </div>

    <div class="settings-section">
      <div class="transcription-jobs-heading">
        <div>
          <h3>{t("Recent audio notes")}</h3>
          <p class="muted small-copy">
            {t(
              "Failed jobs can be retried; processing continues with audio if transcription fails.",
            )}
          </p>
        </div>
        <button
          class="button small"
          type="button"
          disabled={writeBusy || jobsLoading}
          onclick={refreshJobs}>{t("Refresh")}</button
        >
      </div>
      {#if retryError || jobsError}
        <div role="status">
          {#if retryError}<p>{retryError}</p>{/if}
          {#if jobsError}
            {#if confirmedRetry}<p>
                {t(
                  "The retry was queued, but recent jobs could not be refreshed. Use Refresh to load them.",
                )}
              </p>{/if}
            <p>{jobsError}</p>
          {/if}
          {#if retryReview && retryReviewed && !jobsError}
            <p class="small-copy">
              {t(
                "This list shows at most 50 recent jobs. A missing or failed job does not confirm whether the earlier retry ran. Any further retry is a new request.",
              )}
            </p>
            <button
              class="button small"
              type="button"
              disabled={writeBusy || jobsLoading}
              onclick={finishRetryReview}>{t("Finish job review")}</button
            >
          {/if}
        </div>
      {/if}
      {#if jobsLoading}<p class="muted small-copy">
          {t("Loading recent jobs…")}
        </p>{/if}
      {#if jobs.length === 0 && !jobsLoading && !jobsError}
        <p class="muted small-copy">
          {t("No background transcription jobs yet.")}
        </p>
      {:else}
        <ul class="transcription-jobs">
          {#each jobs as job (job.id)}
            <li>
              <span
                ><strong>{jobStateLabels[job.state] ?? job.state}</strong> · {modeLabels[
                  job.provider_mode
                ] ?? job.provider_mode} ·
                {job.model_id}</span
              >
              {#if job.failure_code}<span class="muted small-copy"
                  >{job.failure_code.replaceAll("_", " ")}</span
                >{/if}
              {#if job.state === "failed" && job.provider_mode === "remote"}
                <span class="muted small-copy"
                  >{t(
                    "Retrying sends the recording again and may incur another charge.",
                  )}</span
                >
              {/if}
              {#if job.state === "failed"}
                <button
                  class="button small"
                  type="button"
                  disabled={blocked}
                  onclick={() => retryJob(job.id)}>{t("Retry")}</button
                >
              {/if}
            </li>
          {/each}
        </ul>
        <LoadMore
          shown={jobs.length}
          total={jobsTotal}
          hasMore={jobsCursor !== null}
          loading={jobsLoadingMore}
          onmore={loadMoreJobs}
        />
      {/if}
    </div>
  {:else}
    <div class="settings-section">
      <p class="muted small-copy">
        {t("Transcription settings are unavailable right now.")}
      </p>
      {#if settingsError}<p role="status">{settingsError}</p>{/if}
      <button
        class="button small"
        type="button"
        disabled={writeBusy || loading}
        onclick={loadSettings}>{t("Try again")}</button
      >
    </div>
  {/if}
</section>

<style>
  .transcription-settings {
    margin-bottom: 1rem;
  }
  .transcription-form {
    display: grid;
    gap: 0.65rem;
    justify-items: start;
  }
  .transcription-form select,
  .transcription-form input {
    width: min(100%, 34rem);
  }
  .transcription-form p {
    max-width: 62ch;
    margin: 0 0 0.4rem;
  }
  .transcription-jobs-heading {
    display: flex;
    justify-content: space-between;
    align-items: start;
    gap: 1rem;
  }
  .transcription-jobs-heading h3 {
    margin: 0;
  }
  .transcription-jobs {
    list-style: none;
    margin: 0.75rem 0 0;
    padding: 0;
    display: grid;
    gap: 0.5rem;
  }
  .transcription-jobs li {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem 1rem;
    align-items: center;
    justify-content: space-between;
    padding: 0.75rem;
    border: 1px solid var(--border, #7775);
    border-radius: 0.5rem;
  }
</style>
