<script lang="ts">
  import Activity from "@lucide/svelte/icons/activity";
  import AlertTriangle from "@lucide/svelte/icons/alert-triangle";
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import Clock3 from "@lucide/svelte/icons/clock-3";
  import CloudUpload from "@lucide/svelte/icons/cloud-upload";
  import Cpu from "@lucide/svelte/icons/cpu";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import Search from "@lucide/svelte/icons/search";
  import Terminal from "@lucide/svelte/icons/terminal";
  import Wifi from "@lucide/svelte/icons/wifi";
  import XCircle from "@lucide/svelte/icons/x-circle";
  import { onMount, onDestroy } from "svelte";
  import { resolve } from "$app/paths";
  import { authState } from "$lib/stores/auth";
  import { sessionIdentity } from "$lib/sessionScope";
  import {
    jobCounts,
    appendActivityEvents,
    activityLogEntries,
    activityLogComponents,
    filterActivityLogs,
    jobIdentity,
    activityActionFor,
    activityActionPath,
    isActivityReceipt,
    type ActivityAction,
  } from "$lib/activity";
  import { api, ApiError } from "$lib/api/client";
  import type {
    ActivityEvent,
    ActivityFeed,
    DeliveryAttempt,
    Job,
    JobList,
    JobSummary,
    OperationalLogEntry,
    OperationalLogFeed,
  } from "$lib/api/types";
  import { appendPage, nextPagePath } from "$lib/api/paging";
  import { newUuid } from "$lib/browserCrypto";
  import LoadMore from "$lib/components/LoadMore.svelte";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import { notify } from "$lib/stores/toasts";
  import { locale, t } from "$lib/i18n";

  const JOBS_PATH = "/jobs?limit=200";
  const STATE_LABELS: Record<string, string> = {
    pending: t("pending"),
    queued: t("queued"),
    runnable: t("runnable"),
    running: t("running"),
    processing: t("processing"),
    dispatching: t("dispatching"),
    retry_wait: t("retry wait"),
    waiting_external: t("waiting for an agent"),
    completed: t("completed"),
    succeeded: t("succeeded"),
    needs_review: t("needs review"),
    partial: t("partial"),
    partially_succeeded: t("partially succeeded"),
    failed: t("failed"),
    dead: t("dead"),
    failed_permanent: t("failed permanent"),
    dead_letter: t("dead letter"),
    cancelled: t("cancelled"),
    publishing: t("publishing"),
    claimed: t("claimed"),
    published: t("published"),
    superseded: t("superseded"),
    interrupted: t("interrupted"),
  };
  const LOG_LEVEL_LABELS: Record<string, string> = {
    info: t("info"),
    warning: t("warning"),
    error: t("error"),
  };

  let jobs: Job[] = $state([]);
  let events: ActivityEvent[] = $state([]);
  let nextCursor = $state<string | null>(null);
  let olderLoading = $state(false);
  let olderError = $state("");
  let olderRead = 0;
  let operationalLogs: OperationalLogEntry[] = $state([]);
  let operationalLogState: "available" | "restricted" | "unavailable" =
    $state("unavailable");
  let loading = $state(false);
  let busy = $state(false);
  let busyKey = $state("");
  let attemptBusy = $state("");
  let readError = $state("");
  let writeError = $state("");
  let notice = $state("");
  let pending: ActivityAction | null = $state(null);
  let confirmed: ActivityAction | null = $state(null);
  let uncertain = $state(false);
  let mayRetry = $state(false);
  let needsReview = $state(false);
  let reviewed = $state(false);
  let identity = $state<string | null>(null);
  let generation = 0;
  let ledgerRead = 0;
  let attemptRead = 0;
  let loadedIdentity: string | null = null;
  let disposed = false;
  const authenticated = $derived($authState.status === "authenticated");
  const blocked = $derived(
    !authenticated ||
      busy ||
      loading ||
      olderLoading ||
      Boolean(readError) ||
      needsReview ||
      Boolean(confirmed),
  );
  let activeTab = $state<"jobs" | "audit" | "logs">("jobs");
  let stateFilter = $state("");
  /** A state named in the link that opened this page, e.g. from the dashboard. */
  let linkedStateFilter = "";
  let logLevelFilter = $state("");
  let logComponentFilter = $state("");
  let logSearch = $state("");
  let expandedJobId = $state("");
  let attemptsByJob: Record<string, DeliveryAttempt[]> = $state({});

  const visibleJobs = $derived(
    jobs.filter((job) => !stateFilter || job.state === stateFilter),
  );
  const counts = $derived(jobCounts(jobs));
  let jobSummary: JobSummary | null = $state(null);
  let jobsTotal = $state(0);
  let jobsCursor: string | null = $state(null);
  let jobsLoadingMore = $state(false);
  const logEntries = $derived(
    activityLogEntries(jobs, events, operationalLogs),
  );
  const logComponents = $derived(activityLogComponents(logEntries));
  const visibleLogs = $derived(
    filterActivityLogs(logEntries, {
      level: logLevelFilter,
      component: logComponentFilter,
      search: logSearch,
    }),
  );

  const unsubscribe = authState.subscribe((state) => {
    const next = sessionIdentity(state);
    if (next === identity) return;
    identity = next;
    generation += 1;
    ledgerRead += 1;
    invalidateContinuation();
    attemptRead += 1;
    loadedIdentity = null;
    jobs = [];
    events = [];
    operationalLogs = [];
    operationalLogState = "unavailable";
    attemptsByJob = {};
    expandedJobId = "";
    attemptBusy = "";
    stateFilter = linkedStateFilter;
    linkedStateFilter = "";
    logLevelFilter = "";
    logComponentFilter = "";
    logSearch = "";
    busy = false;
    busyKey = "";
    loading = false;
    readError = "";
    writeError = "";
    notice = "";
    pending = null;
    confirmed = null;
    uncertain = false;
    mayRetry = false;
    needsReview = false;
    reviewed = false;
  });
  $effect(() => syncIdentity(identity, authenticated));
  function syncIdentity(id: string | null, allowed: boolean): void {
    if (!disposed && id && allowed && loadedIdentity !== id) {
      loadedIdentity = id;
      void load();
    }
  }
  onMount(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("tab") === "logs") activeTab = "logs";
    const linkedState = params.get("state");
    if (linkedState && /^[a-z_]{1,32}$/.test(linkedState)) {
      stateFilter = linkedState;
      linkedStateFilter = linkedState;
    }
  });
  onDestroy(() => {
    disposed = true;
    generation += 1;
    ledgerRead += 1;
    olderRead += 1;
    attemptRead += 1;
    unsubscribe();
  });
  function current(g: number, id: string | null): boolean {
    return !disposed && authenticated && generation === g && identity === id;
  }
  async function loadOperationalLogs(): Promise<{
    entries: OperationalLogEntry[];
    state: typeof operationalLogState;
  }> {
    try {
      const feed = await api<OperationalLogFeed>("/diagnostics/logs?limit=200");
      return { entries: feed.entries, state: "available" };
    } catch (error) {
      return {
        entries: [],
        state:
          error instanceof ApiError && error.status === 403
            ? "restricted"
            : "unavailable",
      };
    }
  }
  async function load(): Promise<boolean> {
    if (disposed || !authenticated) return false;
    const g = generation,
      id = identity,
      request = ++ledgerRead;
    const owns = () => current(g, id) && ledgerRead === request;
    invalidateContinuation();
    loading = true;
    readError = "";
    reviewed = false;
    try {
      const [jobList, summary, feed, logs] = await Promise.all([
        api<JobList>(JOBS_PATH),
        // The cards fall back to the loaded rows if the summary cannot be read.
        api<JobSummary>("/jobs/summary").catch(() => null),
        api<ActivityFeed>("/activity?limit=200"),
        loadOperationalLogs(),
      ]);
      if (!owns()) return false;
      jobs = jobList.jobs;
      jobsTotal = jobList.total;
      jobsCursor = jobList.next_cursor;
      jobSummary = summary;
      events = feed.events;
      nextCursor = feed.next_cursor ?? null;
      operationalLogs = logs.entries;
      operationalLogState = logs.state;
      // A successful ledger read invalidates cached delivery history for changed generations.
      attemptRead += 1;
      attemptBusy = "";
      expandedJobId = "";
      attemptsByJob = {};
      if (needsReview) reviewed = true;
      return true;
    } catch (error) {
      if (owns())
        readError =
          error instanceof Error
            ? error.message
            : t("Could not load the activity ledger");
      return false;
    } finally {
      if (owns()) loading = false;
    }
  }
  async function loadMoreJobs(): Promise<void> {
    if (disposed || !authenticated || loading || jobsLoadingMore || !jobsCursor)
      return;
    const g = generation,
      id = identity,
      ledger = ledgerRead;
    const owns = () => current(g, id) && ledgerRead === ledger;
    jobsLoadingMore = true;
    try {
      const page = await api<JobList>(nextPagePath(JOBS_PATH, jobsCursor));
      if (!owns()) return;
      jobs = appendPage(jobs, page.jobs, jobIdentity);
      jobsTotal = page.total;
      jobsCursor = page.next_cursor;
    } catch (error) {
      if (owns())
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load more jobs"),
          "danger",
        );
    } finally {
      if (owns()) jobsLoadingMore = false;
    }
  }
  function invalidateContinuation(): void {
    olderRead += 1;
    nextCursor = null;
    olderLoading = false;
    olderError = "";
  }
  async function loadOlder(): Promise<void> {
    if (
      disposed ||
      !authenticated ||
      loading ||
      busy ||
      olderLoading ||
      readError ||
      !nextCursor
    )
      return;
    if ($authState.status !== "authenticated") return;
    const g = generation,
      id = identity,
      ledger = ledgerRead,
      request = ++olderRead,
      cursor = nextCursor,
      workspace = $authState.session.workspace_id;
    const owns = () =>
      current(g, id) &&
      ledgerRead === ledger &&
      olderRead === request &&
      nextCursor === cursor;
    olderLoading = true;
    olderError = "";
    try {
      const feed = await api<ActivityFeed>(
        `/activity?limit=200&cursor=${encodeURIComponent(cursor)}`,
        {
          headers: { "X-Pandary-Workspace-Id": workspace },
        },
      );
      if (!owns()) return;
      events = appendActivityEvents(events, feed.events);
      nextCursor = feed.next_cursor ?? null;
    } catch (error) {
      if (owns())
        olderError =
          error instanceof Error
            ? error.message
            : t("Could not load older activity");
    } finally {
      // A successful page may advance the cursor; the read token still owns its lock.
      if (current(g, id) && ledgerRead === ledger && olderRead === request)
        olderLoading = false;
    }
  }
  function requiresNewReview(packet: ActivityAction): boolean {
    const row = jobs.find(
      (job) => job.id === packet.id && job.record_type === packet.recordType,
    );
    return Boolean(
      row && (packet.action === "retry" ? row.retryable : canCancel(row)),
    );
  }
  function reconcileConfirmed(packet: ActivityAction): void {
    confirmed = null;
    if (requiresNewReview(packet)) {
      needsReview = true;
      reviewed = true;
      notice = t(
        "The earlier request is confirmed. This job can be acted on again; review its current state before starting a new request.",
      );
    } else {
      needsReview = false;
      reviewed = false;
      notice = "";
    }
  }
  async function refreshActivity(): Promise<void> {
    if (disposed || !authenticated || busy || loading) return;
    const packet = confirmed,
      g = generation,
      id = identity;
    if (packet) busy = true;
    try {
      if ((await load()) && packet && current(g, id))
        reconcileConfirmed(packet);
    } finally {
      if (packet && current(g, id)) busy = false;
    }
  }
  function finishReview(): void {
    if (
      disposed ||
      !authenticated ||
      busy ||
      loading ||
      readError ||
      !needsReview ||
      !reviewed ||
      (uncertain && pending)
    )
      return;
    pending = null;
    uncertain = false;
    mayRetry = false;
    needsReview = false;
    reviewed = false;
    writeError = "";
    notice = "";
  }
  function stopRecovery(): void {
    if (disposed || !authenticated || busy || loading || !uncertain || !pending)
      return;
    pending = null;
    uncertain = false;
    mayRetry = false;
    writeError = "";
    notice = t(
      "Local recovery stopped. This did not undo or confirm the earlier request. Refresh and review current jobs before another action.",
    );
  }
  async function sendAction(packet: ActivityAction): Promise<void> {
    const g = generation,
      id = identity,
      previouslyUncertain = uncertain;
    busy = true;
    busyKey = `${packet.recordType}:${packet.id}`;
    writeError = "";
    notice = "";
    reviewed = false;
    try {
      const response = await api<unknown>(
        activityActionPath(packet),
        packet.action === "retry"
          ? {
              method: "POST",
              headers: { "Idempotency-Key": packet.operationId },
            }
          : { method: "POST", json: { reason: packet.reason } },
      );
      if (!current(g, id)) return;
      if (!isActivityReceipt(response, packet))
        throw new Error(
          t("The action response did not contain a matching receipt."),
        );
      pending = null;
      uncertain = false;
      mayRetry = false;
      needsReview = false;
      confirmed = packet;
      notify(
        packet.action === "retry"
          ? t("Retry request accepted.")
          : (response as { state: string }).state === "cancelled"
            ? t("Job cancelled.")
            : t("Cancellation requested."),
        "positive",
      );
      if (await load()) {
        if (current(g, id)) reconcileConfirmed(packet);
      } else if (current(g, id))
        notice = t(
          "The request was accepted, but activity could not be refreshed. Refresh to load current results; do not repeat the action.",
        );
    } catch (error) {
      if (!current(g, id)) return;
      const definite =
        error instanceof ApiError &&
        error.status >= 400 &&
        error.status < 500 &&
        error.status !== 408;
      if (definite) {
        writeError = error.message;
        mayRetry = false;
        if (error.status === 409 || previouslyUncertain) {
          needsReview = true;
          uncertain = previouslyUncertain;
        } else {
          pending = null;
          needsReview = false;
          uncertain = false;
        }
      } else {
        writeError = t(
          "Could not confirm the request. It may already have completed.",
        );
        uncertain = true;
        mayRetry = packet.action === "retry";
        needsReview = true;
      }
    } finally {
      if (current(g, id)) {
        busy = false;
        busyKey = "";
      }
    }
  }
  async function startAction(
    job: Job,
    action: ActivityAction["action"],
  ): Promise<void> {
    const currentJob = jobs.find(
      (row) => jobIdentity(row) === jobIdentity(job),
    );
    if (
      disposed ||
      blocked ||
      !currentJob ||
      currentJob.state !== job.state ||
      currentJob.retry_generation !== job.retry_generation ||
      (action === "retry" ? !canRetry(job) : !canCancel(job))
    )
      return;
    pending = activityActionFor(job, action, newUuid());
    await sendAction(pending);
  }
  async function retrySameRequest(): Promise<void> {
    if (
      disposed ||
      !authenticated ||
      busy ||
      loading ||
      olderLoading ||
      !uncertain ||
      !mayRetry ||
      !pending
    )
      return;
    await sendAction(pending);
  }
  function canCancel(job: Job): boolean {
    return (
      job.record_type === "processing_run" &&
      [
        "pending",
        "runnable",
        "running",
        "retry_wait",
        "waiting_external",
      ].includes(job.state)
    );
  }
  function canRetry(job: Job): boolean {
    return job.retryable;
  }
  async function toggleAttempts(job: Job): Promise<void> {
    if (
      disposed ||
      !authenticated ||
      busy ||
      loading ||
      job.record_type !== "outbox_event"
    )
      return;
    const key = jobIdentity(job);
    if (expandedJobId === key) {
      expandedJobId = "";
      attemptRead += 1;
      attemptBusy = "";
      return;
    }
    expandedJobId = key;
    const request = ++attemptRead,
      g = generation,
      id = identity;
    if (attemptsByJob[key]) {
      attemptBusy = "";
      return;
    }
    const owns = () =>
      current(g, id) && attemptRead === request && expandedJobId === key;
    attemptBusy = key;
    try {
      const response = await api<{ attempts: DeliveryAttempt[] }>(
        `/jobs/${job.id}/attempts`,
      );
      if (owns())
        attemptsByJob = { ...attemptsByJob, [key]: response.attempts };
    } catch (error) {
      if (owns()) {
        expandedJobId = "";
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load delivery attempts"),
          "danger",
        );
      }
    } finally {
      if (current(g, id) && attemptRead === request) attemptBusy = "";
    }
  }

  function tone(
    state: string,
  ): "positive" | "warning" | "danger" | "accent" | "" {
    if (["completed", "succeeded"].includes(state)) return "positive";
    if (["failed", "dead", "failed_permanent", "dead_letter"].includes(state))
      return "danger";
    if (
      [
        "partial",
        "partially_succeeded",
        "needs_review",
        "retry_wait",
        "waiting_external",
        "cancelled",
      ].includes(state)
    )
      return "warning";
    if (
      [
        "queued",
        "running",
        "processing",
        "dispatching",
        "pending",
        "publishing",
        "runnable",
      ].includes(state)
    )
      return "accent";
    return "";
  }

  function icon(kind: string): typeof Activity {
    if (kind.includes("processing")) return Cpu;
    if (kind.includes("media") || kind.includes("upload")) return CloudUpload;
    return Activity;
  }

  function detail(event: ActivityEvent): string {
    const useful = Object.entries(event.detail).slice(0, 3);
    return useful
      .map(
        ([key, value]) =>
          `${key.replaceAll("_", " ")}: ${typeof value === "object" ? JSON.stringify(value) : value}`,
      )
      .join(" · ");
  }

  function costLabel(job: Job): string {
    if (!job.estimated_cost) return "";
    const value = Number(job.estimated_cost);
    if (!Number.isFinite(value)) return "";
    const currency = job.cost_currency ?? t("configured currency");
    const digits = value < 0.01 ? 6 : 4;
    const amount = value.toLocaleString(locale(), {
      useGrouping: false,
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
    return `${currency} ${amount}`;
  }

  function stateLabel(job: Job): string {
    if (job.record_type === "processing_run" && job.available_at) {
      return t("retry {time}", {
        time: new Date(job.available_at).toLocaleTimeString(locale(), {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }),
      });
    }
    return stateName(job.state);
  }

  function stateName(state: string): string {
    return STATE_LABELS[state] ?? state.replaceAll("_", " ");
  }
</script>

<PageHeader
  title={t("Every job leaves a trail.")}
  description={t(
    "Uploads, sync, AI stages, research tools, embeddings, and print jobs remain inspectable, with only safe recovery actions offered.",
  )}
>
  <button
    class="button"
    type="button"
    disabled={!authenticated || loading || busy}
    onclick={refreshActivity}><RefreshCw size={17} /> {t("Refresh")}</button
  >
</PageHeader>

{#if readError || writeError || notice || needsReview}
  <section class="card action-recovery" aria-label={t("Activity recovery")}>
    {#if writeError}<p role="alert">{writeError}</p>{/if}
    {#if readError}<p role="alert">{readError}</p>{/if}
    {#if notice}<p role="status">{notice}</p>{/if}
    {#if uncertain && pending}
      <p>
        {pending.action === "retry"
          ? t(
              "Refreshing job state does not confirm the earlier retry request.",
            )
          : t(
              "Refreshing job state does not confirm the earlier cancel request.",
            )}
      </p>
      <div class="recovery-actions">
        {#if mayRetry}<button
            class="button"
            type="button"
            disabled={busy || loading || olderLoading}
            onclick={retrySameRequest}>{t("Retry same request")}</button
          >{/if}
        <button
          class="button ghost"
          type="button"
          disabled={busy || loading}
          onclick={stopRecovery}>{t("Stop local recovery")}</button
        >
      </div>
    {/if}
    {#if needsReview}
      <p>
        {t("Refresh and review current jobs before starting another action.")}
      </p>
      <button
        class="button"
        type="button"
        disabled={busy ||
          loading ||
          Boolean(readError) ||
          !reviewed ||
          (uncertain && Boolean(pending))}
        onclick={finishReview}>{t("Finish action review")}</button
      >
    {/if}
  </section>
{/if}

<div class="three-column activity-summary">
  <div class="card stat">
    <span class="stat-label">{t("Active or waiting")}</span><strong
      class="stat-value"
      >{jobSummary
        ? jobSummary.active + jobSummary.waiting_external
        : counts.active}</strong
    ><span class="meta">{t("Durably recorded work")}</span>
  </div>
  <div class="card stat">
    <span class="stat-label">{t("Needs attention")}</span><strong
      class="stat-value"
      >{jobSummary ? jobSummary.failed : counts.failed}</strong
    ><span class="meta">{t("Failed jobs and undelivered events")}</span>
  </div>
  <div class="card stat">
    <span class="stat-label">{t("Finished in view")}</span><strong
      class="stat-value">{counts.completed}</strong
    ><span class="meta"
      >{t("Of the {count, number} ledger records loaded", {
        count: jobs.length,
      })}</span
    >
  </div>
</div>

<nav class="tabs activity-tabs" aria-label={t("Activity sections")}>
  <button
    class:active={activeTab === "jobs"}
    class="tab"
    type="button"
    onclick={() => (activeTab = "jobs")}
    ><Clock3 size={16} /> {t("Queue ledger")}</button
  ><button
    class:active={activeTab === "audit"}
    class="tab"
    type="button"
    onclick={() => (activeTab = "audit")}
    ><Activity size={16} /> {t("Audit trail")}</button
  ><button
    class:active={activeTab === "logs"}
    class="tab"
    type="button"
    onclick={() => (activeTab = "logs")}
    ><Terminal size={16} /> {t("Logs")}</button
  >
</nav>

{#if activeTab === "jobs"}
  <section class="card">
    <div class="card-header">
      <div>
        <h2>{t("Queue ledger")}</h2>
        <p class="muted small-copy">
          {t("Newest work first. A broker message is never the only record.")}
        </p>
      </div>
      <div class="header-controls">
        <select
          class="select compact-select"
          bind:value={stateFilter}
          aria-label={t("Filter job state")}
          ><option value="">{t("Every state")}</option
          >{#each [...new Set( [...jobs.map((job) => job.state), ...(stateFilter ? [stateFilter] : [])] )] as state (state)}<option
              value={state}>{stateName(state)}</option
            >{/each}</select
        ><span
          class="status-pill"
          class:positive={!readError}
          class:warning={Boolean(readError)}
          ><Wifi size={14} />
          {readError ? t("Read unavailable") : t("Recent workspace jobs")}</span
        >
      </div>
    </div>
    {#if loading}<div class="activity-loading">
        <LoaderCircle class="spin" size={22} />
        {t("Reading durable work…")}
      </div>
    {:else if visibleJobs.length === 0}<div class="empty-state">
        <div class="empty-state-copy">
          <span class="empty-state-icon"><Activity size={24} /></span>
          <h2>
            {stateFilter ? t("No jobs in this state") : t("No activity yet")}
          </h2>
          <p>
            {t(
              "Capture something and its durable acceptance, media work, model calls, and review proposals will be shown here.",
            )}
          </p>
          {#if stateFilter}<button
              class="button"
              type="button"
              onclick={() => (stateFilter = "")}>{t("Clear filter")}</button
            >{:else}<a class="button" href={resolve("/capture")}
              >{t("Go to capture")}</a
            >{/if}
        </div>
      </div>
    {:else}<div class="job-list">
        {#each visibleJobs as job (jobIdentity(job))}
          {@const Icon = icon(job.kind)}
          {@const jobTone = tone(job.state)}
          <article class="job-entry">
            <div class="job-row">
              <span class="row-icon"><Icon size={18} /></span>
              <span class="row-copy">
                <strong
                  >{job.kind
                    .replaceAll(".", " · ")
                    .replaceAll("_", " ")}</strong
                >
                <small>
                  {job.subject_type.replaceAll("_", " ")} · {job.subject_id.slice(
                    0,
                    8,
                  )}{#if job.profile_name}
                    · {job.profile_name}{/if}
                  {t("· priority {priority, number}", {
                    priority: job.priority,
                  })}
                  {#if job.stage_count !== null}
                    {t(
                      "· {stageCount, plural, one {# stage} other {# stages}}",
                      { stageCount: job.stage_count },
                    )}
                  {/if}
                  {#if job.delivery_attempts !== null && job.delivery_attempts > 0}
                    {t(
                      "· delivery {retryGeneration, number}.{deliveryAttempts, number}",
                      {
                        retryGeneration: job.retry_generation,
                        deliveryAttempts: job.delivery_attempts,
                      },
                    )}
                  {/if}
                  {#if job.latency_ms}
                    {t("· {seconds}s", {
                      seconds: (job.latency_ms / 1000).toLocaleString(
                        locale(),
                        {
                          minimumFractionDigits: 2,
                          maximumFractionDigits: 2,
                        },
                      ),
                    })}
                  {/if}
                  {#if costLabel(job)}
                    · {costLabel(job)}{/if}
                </small>
                {#if job.failure_detail}<span class="job-error"
                    >{job.failure_detail}</span
                  >{/if}
                {#if job.retry_guidance}<span class="job-error"
                    >{job.retry_guidance}</span
                  >{/if}
                {#if job.state === "waiting_external"}<span class="job-hint"
                    >{job.profile_name
                      ? t(
                          "“{profileName}” is a passive profile, so this waits until an outside agent claims the work through the API or MCP. Cancel it to stop waiting.",
                          { profileName: job.profile_name },
                        )
                      : t(
                          "This waits until an outside agent claims the work through the API or MCP. Cancel it to stop waiting.",
                        )}</span
                  >{/if}
              </span>
              <span
                class:positive={jobTone === "positive"}
                class:warning={jobTone === "warning" ||
                  Boolean(job.available_at)}
                class:danger={jobTone === "danger"}
                class:accent={jobTone === "accent" && !job.available_at}
                class="status-pill">{stateLabel(job)}</span
              >
              <time datetime={job.created_at}
                >{new Date(job.created_at).toLocaleString(locale())}</time
              >
              {#if job.record_type === "outbox_event" && job.delivery_attempts !== null && job.delivery_attempts > 0}
                <button
                  class="button small"
                  type="button"
                  disabled={!authenticated || busy || loading}
                  aria-expanded={expandedJobId === jobIdentity(job)}
                  onclick={() => toggleAttempts(job)}
                >
                  {#if attemptBusy === jobIdentity(job)}<LoaderCircle
                      class="spin"
                      size={15}
                    />{:else}<ChevronDown size={15} />{/if}
                  {t("Attempts")}
                </button>
              {/if}
              {#if canCancel(job)}<button
                  class="button small"
                  type="button"
                  disabled={blocked}
                  onclick={() => startAction(job, "cancel")}
                  >{#if busyKey === jobIdentity(job)}<LoaderCircle
                      class="spin"
                      size={15}
                    />{:else}<XCircle size={15} />{/if}
                  {t("Cancel")}</button
                >{/if}
              {#if canRetry(job)}<button
                  class="button small"
                  type="button"
                  disabled={blocked}
                  onclick={() => startAction(job, "retry")}
                  >{#if busyKey === jobIdentity(job)}<LoaderCircle
                      class="spin"
                      size={15}
                    />{:else}<RotateCcw size={15} />{/if}
                  {t("Retry")}</button
                >{/if}
            </div>
            {#if expandedJobId === jobIdentity(job)}
              <div class="attempt-list">
                {#each attemptsByJob[jobIdentity(job)] ?? [] as attempt (attempt.id)}
                  <div class="attempt-row">
                    <span
                      >{t(
                        "Generation {retryGeneration, number}, attempt {attemptNumber, number}",
                        {
                          retryGeneration: attempt.retry_generation,
                          attemptNumber: attempt.attempt_number,
                        },
                      )}</span
                    >
                    <span class="status-pill">{stateName(attempt.state)}</span>
                    <span
                      >{attempt.failure_detail ??
                        attempt.failure_code ??
                        t("No failure recorded")}</span
                    >
                    <time datetime={attempt.claimed_at}
                      >{new Date(attempt.claimed_at).toLocaleString(
                        locale(),
                      )}</time
                    >
                  </div>
                {:else}
                  <p class="muted small-copy">
                    {t("No delivery attempts were recorded.")}
                  </p>
                {/each}
              </div>
            {/if}
          </article>
        {/each}
      </div>
      <LoadMore
        shown={jobs.length}
        total={jobsTotal}
        hasMore={jobsCursor !== null}
        loading={jobsLoadingMore}
        onmore={loadMoreJobs}
      />{/if}
  </section>
{:else if activeTab === "audit"}
  <section class="card">
    <div class="card-header">
      <div>
        <h2>{t("Human and system changes")}</h2>
        <p class="muted small-copy">
          {t(
            "Attribution follows records across capture, review, movement, and configuration.",
          )}
        </p>
      </div>
    </div>
    {#if loading}<div class="activity-loading">
        <LoaderCircle class="spin" size={22} />
        {t("Loading audit events…")}
      </div>
    {:else if events.length === 0}<div class="empty-state">
        <div class="empty-state-copy">
          <span class="empty-state-icon"><CheckCircle2 size={24} /></span>
          <h2>{t("No audit events yet")}</h2>
          <p>
            {t(
              "Changes will appear after the first capture or configuration update.",
            )}
          </p>
        </div>
      </div>
    {:else}<div class="timeline">
        {#each events as event (event.id)}<article class="timeline-event">
            <span class="timeline-dot"
              >{#if event.action.includes("failed")}<XCircle
                  size={15}
                />{:else if event.action.includes("review")}<AlertTriangle
                  size={15}
                />{:else}<CheckCircle2 size={15} />{/if}</span
            >
            <div>
              <strong
                >{event.action
                  .replaceAll(".", " · ")
                  .replaceAll("_", " ")}</strong
              >
              <p>
                {event.subject_type.replaceAll("_", " ")}{event.subject_id
                  ? ` · ${event.subject_id.slice(0, 8)}`
                  : ""}
              </p>
              {#if detail(event)}<small>{detail(event)}</small>{/if}
            </div>
            <time datetime={event.occurred_at}
              >{new Date(event.occurred_at).toLocaleString(locale())}</time
            >
          </article>{/each}
      </div>{/if}
  </section>
{:else}
  <section class="card">
    <div class="card-header log-header">
      <div>
        <h2>{t("Application logs")}</h2>
        <p class="muted small-copy">
          {t(
            "Workspace-safe diagnostics from provider probes, configuration, workers, tools, processing runs, and—when permitted—the current API process. Credentials, request bodies, query strings, and raw provider bodies are never stored here.",
          )}
        </p>
        <small class="diagnostic-scope"
          >{#if operationalLogState === "available"}{t(
              "Service request log: current API process, bounded memory, cleared on restart.",
            )}{:else if operationalLogState === "restricted"}{t(
              "Service request log requires an administrator; the workspace audit and job ledgers remain visible.",
            )}{:else}{t(
              "Service request log is unavailable; durable workspace and job diagnostics are still shown.",
            )}{/if}</small
        >
      </div>
      <div class="log-controls">
        <label class="log-search"
          ><Search size={15} /><input
            bind:value={logSearch}
            placeholder={t("Search logs")}
            aria-label={t("Search logs")}
          /></label
        ><select
          class="select compact-select"
          bind:value={logLevelFilter}
          aria-label={t("Filter log level")}
          ><option value="">{t("Every level")}</option><option value="error"
            >{t("Errors")}</option
          ><option value="warning">{t("Warnings")}</option><option value="info"
            >{t("Information")}</option
          ></select
        ><select
          class="select compact-select"
          bind:value={logComponentFilter}
          aria-label={t("Filter log component")}
          ><option value="">{t("Every component")}</option
          >{#each logComponents as component (component)}<option
              value={component}>{component}</option
            >{/each}</select
        >
      </div>
    </div>
    {#if loading}<div class="activity-loading">
        <LoaderCircle class="spin" size={22} />
        {t("Loading diagnostics…")}
      </div>
    {:else if visibleLogs.length === 0}<div class="empty-state">
        <div class="empty-state-copy">
          <span class="empty-state-icon"><Terminal size={24} /></span>
          <h2>{t("No matching log entries")}</h2>
          <p>
            {t(
              "Provider tests and other application operations will leave structured, inspectable entries here.",
            )}
          </p>
        </div>
      </div>
    {:else}<div class="log-list">
        {#each visibleLogs as entry (entry.id)}<details
            class:error={entry.level === "error"}
            class:warning={entry.level === "warning"}
            class="log-entry"
          >
            <summary
              ><span class="log-level"
                >{#if entry.level === "error"}<XCircle
                    size={16}
                  />{:else if entry.level === "warning"}<AlertTriangle
                    size={16}
                  />{:else}<CheckCircle2 size={16} />{/if}</span
              ><span class="row-copy"
                ><strong>{entry.summary}</strong><small
                  >{entry.component} · {entry.subject}</small
                ></span
              ><span class="status-pill"
                >{LOG_LEVEL_LABELS[entry.level] ?? entry.level}</span
              ><time datetime={entry.occurredAt}
                >{new Date(entry.occurredAt).toLocaleString(locale())}</time
              ><ChevronDown size={16} class="log-chevron" /></summary
            >
            <div class="log-detail">
              <pre>{JSON.stringify(entry.detail, null, 2)}</pre>
            </div>
          </details>{/each}
      </div>{/if}
  </section>
{/if}

{#if activeTab !== "jobs" && (nextCursor || olderError)}
  <section
    class="card activity-continuation"
    aria-label={t("Older audit events")}
  >
    <div>
      <p class="muted small-copy">
        {t("Audit events in view: {count, number}.", { count: events.length })}
      </p>
      {#if olderError}<p role="alert">{olderError}</p>{/if}
    </div>
    <button
      class="button"
      type="button"
      disabled={!authenticated ||
        loading ||
        busy ||
        olderLoading ||
        Boolean(readError)}
      onclick={loadOlder}
    >
      {#if olderLoading}<LoaderCircle class="spin" size={16} />
        {t("Loading older activity…")}{:else}{t("Load older activity")}{/if}
    </button>
  </section>
{/if}

<style>
  .activity-continuation {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 20px;
    margin-top: 16px;
  }
  .activity-continuation p {
    margin: 0;
    overflow-wrap: anywhere;
  }
  .action-recovery {
    padding: 20px;
    margin-bottom: 20px;
  }
  .action-recovery p {
    margin: 0 0 12px;
    overflow-wrap: anywhere;
  }
  .recovery-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 12px;
  }

  .activity-summary {
    margin-bottom: 1rem;
  }
  .activity-tabs {
    margin-top: 1.2rem;
  }
  .header-controls {
    display: flex;
    align-items: center;
    gap: 0.5rem;
  }
  .compact-select {
    width: auto;
    min-height: 2.1rem;
  }
  .activity-loading {
    display: flex;
    min-height: 17rem;
    align-items: center;
    justify-content: center;
    gap: 0.6rem;
    color: var(--muted);
  }
  .job-entry {
    border-bottom: 1px solid var(--line);
  }
  .job-entry:last-child {
    border-bottom: 0;
  }
  .job-row {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.8rem;
    padding: 0.75rem 1rem;
  }
  .job-row time {
    width: 10rem;
    color: var(--muted);
    font-size: 0.68rem;
    text-align: right;
  }
  .job-row .status-pill {
    text-transform: capitalize;
  }
  .job-error {
    margin-top: 0.2rem;
    color: var(--danger);
    font-size: 0.65rem;
  }
  .job-hint {
    margin-top: 0.2rem;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .attempt-list {
    display: grid;
    gap: 0.35rem;
    padding: 0 1rem 0.8rem 3.65rem;
  }
  .attempt-row {
    display: grid;
    grid-template-columns: minmax(11rem, auto) auto minmax(12rem, 1fr) 10rem;
    align-items: center;
    gap: 0.65rem;
    padding: 0.55rem 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.55rem;
    background: var(--page);
    color: var(--muted);
    font-size: 0.68rem;
  }
  .attempt-row time {
    text-align: right;
  }
  .timeline {
    padding: 0.4rem 0;
  }
  .timeline-event {
    position: relative;
    display: grid;
    grid-template-columns: 2.2rem minmax(0, 1fr) auto;
    gap: 0.7rem;
    padding: 0.75rem 1rem;
  }
  .timeline-event::before {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 2.08rem;
    border-left: 1px solid var(--line);
    content: "";
  }
  .timeline-dot {
    z-index: 1;
    display: grid;
    width: 2.1rem;
    height: 2.1rem;
    place-items: center;
    border: 1px solid var(--line);
    border-radius: 50%;
    background: var(--raised);
    color: var(--positive);
  }
  .timeline-event > div {
    display: grid;
    gap: 0.08rem;
  }
  .timeline-event strong {
    font-size: 0.8rem;
    text-transform: capitalize;
  }
  .timeline-event p,
  .timeline-event small {
    margin: 0;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .timeline-event time {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .log-header {
    align-items: flex-end;
  }
  .diagnostic-scope {
    display: block;
    margin-top: 0.35rem;
    color: var(--muted);
    font-size: 0.65rem;
  }
  .log-controls {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.45rem;
  }
  .log-search {
    display: flex;
    min-width: 13rem;
    min-height: 2.1rem;
    align-items: center;
    gap: 0.4rem;
    padding: 0 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.55rem;
    background: var(--raised);
    color: var(--muted);
  }
  .log-search:focus-within {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 14%, transparent);
  }
  .log-search input {
    width: 100%;
    border: 0;
    outline: 0;
    background: transparent;
    color: var(--ink);
    font: inherit;
    font-size: 0.72rem;
  }
  .log-entry {
    border-bottom: 1px solid var(--line);
  }
  .log-entry:last-child {
    border-bottom: 0;
  }
  .log-entry summary {
    display: grid;
    grid-template-columns: 2rem minmax(0, 1fr) auto 10rem 1rem;
    align-items: center;
    gap: 0.65rem;
    padding: 0.75rem 1rem;
    cursor: pointer;
    list-style: none;
  }
  .log-entry summary::-webkit-details-marker {
    display: none;
  }
  .log-level {
    display: grid;
    width: 2rem;
    height: 2rem;
    place-items: center;
    border-radius: 50%;
    background: var(--positive-wash);
    color: var(--positive);
  }
  .log-entry.error .log-level {
    background: var(--danger-wash);
    color: var(--danger);
  }
  .log-entry.warning .log-level {
    background: var(--warning-wash);
    color: var(--warning);
  }
  .log-entry summary time {
    color: var(--muted);
    font-size: 0.68rem;
    text-align: right;
  }
  :global(.log-chevron) {
    color: var(--muted);
    transition: transform 0.15s ease;
  }
  .log-entry[open] :global(.log-chevron) {
    transform: rotate(180deg);
  }
  .log-detail {
    padding: 0 1rem 1rem 3.65rem;
  }
  .log-detail pre {
    max-height: 24rem;
    margin: 0;
    padding: 0.8rem;
    overflow: auto;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--page);
    color: var(--ink);
    font:
      0.68rem/1.55 ui-monospace,
      SFMono-Regular,
      Consolas,
      monospace;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  @media (max-width: 800px) {
    .job-row {
      flex-wrap: wrap;
    }
    .job-row .row-copy {
      flex-basis: calc(100% - 3.5rem);
    }
    .job-row time {
      width: auto;
      margin-left: 3.5rem;
      text-align: left;
    }
    .attempt-list {
      padding-left: 1rem;
    }
    .attempt-row {
      grid-template-columns: 1fr auto;
    }
    .attempt-row time {
      text-align: left;
    }
  }
  @media (max-width: 680px) {
    .header-controls {
      align-items: flex-end;
      flex-direction: column;
    }
    .timeline-event {
      grid-template-columns: 2.2rem 1fr;
    }
    .timeline-event time {
      grid-column: 2;
    }
    .log-header {
      align-items: stretch;
      flex-direction: column;
    }
    .log-controls {
      justify-content: stretch;
    }
    .log-search,
    .log-controls .compact-select {
      width: 100%;
    }
    .log-entry summary {
      grid-template-columns: 2rem minmax(0, 1fr) auto 1rem;
    }
    .log-entry summary time {
      grid-column: 2 / -1;
      text-align: left;
    }
    .log-detail {
      padding-left: 1rem;
    }
  }
</style>
