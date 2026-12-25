<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Archive from "@lucide/svelte/icons/archive";
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import Database from "@lucide/svelte/icons/database";
  import Globe2 from "@lucide/svelte/icons/globe-2";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import KeyRound from "@lucide/svelte/icons/key-round";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import ShieldCheck from "@lucide/svelte/icons/shield-check";
  import TestTube2 from "@lucide/svelte/icons/test-tube-2";
  import X from "@lucide/svelte/icons/x";
  import Zap from "@lucide/svelte/icons/zap";
  import { onDestroy } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import { confirmAction } from "$lib/confirm.svelte";
  import RetiredList from "$lib/components/settings/RetiredList.svelte";
  import ToolConnectionEditor from "$lib/components/settings/ToolConnectionEditor.svelte";
  import { PROVIDER_CALL_TIMEOUT_MS } from "$lib/api/timeouts";
  import { newUuid } from "$lib/browserCrypto";
  import type { ToolConnection, ToolPolicy } from "$lib/api/types";
  import { notify } from "$lib/stores/toasts";

  import { authState } from "$lib/stores/auth";
  import { sessionIdentity } from "$lib/sessionScope";
  import {
    compatibleToolConnections,
    suggestedToolConnection,
    toolConnectionPayload,
    toolPolicyPayload,
    type ToolAdapter,
    type ToolDefinition,
    type GrantDraft,
  } from "$lib/tools";
  import { t, tc } from "$lib/i18n";

  const ADAPTER_LABELS: Record<string, string> = {
    google_books: t("google books"),
    open_library: t("open library"),
    book_catalogues: t("book catalogues"),
    jina_search_reader: t("jina search reader"),
    jina_search: t("jina search"),
  };
  const LIFECYCLE_LABELS: Record<string, string> = {
    draft: t("draft"),
    tested: t("tested"),
    active: t("active"),
    retired: t("retired"),
  };
  const HEALTH_LABELS: Record<string, string> = {
    healthy: t("healthy"),
    unhealthy: t("unhealthy"),
    unknown: tc("health", "unknown"),
  };
  const GRANT_MODE_LABELS: Record<string, string> = {
    automatic: t("automatic"),
    explicit_request: t("explicit request"),
    test_lab_only: t("test lab only"),
    denied: t("denied"),
  };
  const label = (labels: Record<string, string>, value: string) =>
    labels[value] ?? value;
  const adapterLabel = (value: string) =>
    ADAPTER_LABELS[value] ?? value.replaceAll("_", " ");

  let connections: ToolConnection[] = $state([]);
  let policies: ToolPolicy[] = $state([]);
  let tools: ToolDefinition[] = $state([]);
  let loading = $state(true);
  let busyId = $state("");
  let modal: "connection" | "policy" | null = $state(null);
  let editing = $state<{
    connection: ToolConnection;
    mode: "edit" | "key";
  } | null>(null);
  const usedConnections = $derived(
    connections.filter((item) => item.lifecycle_state !== "retired"),
  );
  const retiredConnections = $derived(
    connections.filter((item) => item.lifecycle_state === "retired"),
  );

  let adapterType = $state<ToolAdapter>("google_books");
  let connectionName = $state("Google Books");
  let endpoint = $state("");
  let apiKey = $state("");
  let contact = $state("");
  let readerEndpoint = $state("");
  let privacyNotes = $state("");
  let requestsPerMinute = $state(60);
  let concurrencyLimit = $state(2);
  let cacheEnabled = $state(true);
  let cacheTtlHours = $state(168);
  let staleIfErrorHours = $state(336);
  let estimatedCostPerCall = $state<number | undefined>(undefined);

  let policyKey = $state("research-default");
  let policyName = $state("Catalogue research");
  let maximumCalls = $state(5);
  let maximumSeconds = $state(30);
  let maximumCost = $state<number | undefined>(undefined);
  let maximumQueryCharacters = $state(240);
  let allowBookFallback = $state(true);
  let allowSensitiveQueries = $state(false);
  let permittedDomains = $state("");
  let grants: GrantDraft[] = $state([]);

  let listError = $state("");
  let writeError = $state("");
  let refreshError = $state("");
  let uncertain = $state<
    { kind: "connection"; id: string } | { kind: "policy" } | null
  >(null);
  let uncertaintyReviewed = $state(false);
  let identity = $state<string | null>(null);
  let generation = 0;
  let readRequest = 0;
  let loadedIdentity: string | null = null;
  let disposed = false;
  const canManage = $derived(
    $authState.status === "authenticated" &&
      ["owner", "admin"].includes($authState.session.role),
  );

  const unsubscribeAuth = authState.subscribe((state) => {
    const next = sessionIdentity(state);
    if (next === identity) return;
    identity = next;
    generation += 1;
    readRequest += 1;
    loadedIdentity = null;
    connections = [];
    policies = [];
    tools = [];
    modal = null;
    editing = null;
    clearDrafts();
    busyId = "";
    loading = false;
    listError = "";
    writeError = "";
    refreshError = "";
    uncertain = null;
    uncertaintyReviewed = false;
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
    readRequest += 1;
    clearDrafts();
    unsubscribeAuth();
  });
  function clearDrafts(): void {
    apiKey = "";
    connectionName = "";
    endpoint = "";
    contact = "";
    readerEndpoint = "";
    privacyNotes = "";
    policyKey = "";
    policyName = "";
    permittedDomains = "";
    grants = [];
  }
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
  async function load(): Promise<boolean> {
    if (!canManage || disposed) return false;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = ++readRequest;
    const ownsRead = () =>
      current(expectedGeneration, expectedIdentity) && request === readRequest;
    loading = true;
    listError = "";
    try {
      const [configuredConnections, configuredPolicies, catalogue] =
        await Promise.all([
          api<ToolConnection[]>("/tool-connections"),
          api<ToolPolicy[]>("/tool-policies"),
          api<{ tools: ToolDefinition[] }>("/tools"),
        ]);
      if (!ownsRead()) return false;
      connections = configuredConnections;
      policies = configuredPolicies;
      tools = catalogue.tools;
      refreshError = "";
      const pending = uncertain;
      if (
        pending?.kind === "connection" &&
        configuredConnections.some((connection) => connection.id === pending.id)
      ) {
        uncertain = null;
        writeError = "";
        closeModal();
        notify(
          t("The connection was found. Review and test it before using it."),
          "positive",
        );
      } else if (uncertain?.kind === "policy") uncertaintyReviewed = true;
      return true;
    } catch (error) {
      if (ownsRead())
        listError =
          error instanceof Error
            ? error.message
            : t("Could not load tool settings");
      return false;
    } finally {
      if (ownsRead()) loading = false;
    }
  }
  async function refreshSettings(): Promise<void> {
    if (busyId || loading || disposed || !canManage) return;
    await load();
  }
  function showModal(kind: "connection" | "policy"): void {
    writeError = "";
    uncertain = null;
    uncertaintyReviewed = false;
    modal = kind;
  }
  function closeModal(): void {
    if (busyId) return;
    dismissModal();
  }
  function dismissModal(): void {
    modal = null;
    apiKey = "";
    uncertain = null;
    uncertaintyReviewed = false;
  }
  function openConnection(type: ToolAdapter = "google_books"): void {
    if (
      busyId ||
      loading ||
      !canManage ||
      disposed ||
      modal === "policy" ||
      uncertain
    )
      return;
    adapterType = type;
    connectionName =
      type === "google_books"
        ? "Google Books"
        : type === "open_library"
          ? "Open Library"
          : type.startsWith("jina")
            ? "Jina Search & Reader"
            : "Book catalogues";
    endpoint = "";
    apiKey = "";
    contact = "";
    readerEndpoint = "";
    privacyNotes = "";
    requestsPerMinute = type.startsWith("jina") ? 90 : 60;
    concurrencyLimit = type === "open_library" ? 1 : 2;
    cacheEnabled = true;
    cacheTtlHours = type.startsWith("jina") ? 24 : 168;
    staleIfErrorHours = type.startsWith("jina") ? 168 : 336;
    estimatedCostPerCall = undefined;
    showModal("connection");
  }

  function openPolicy(): void {
    if (busyId || loading || !tools.length || !canManage || disposed || modal)
      return;
    policyKey = policies.length
      ? `research-${policies.length + 1}`
      : "research-default";
    policyName = "Catalogue research";
    maximumCalls = 5;
    maximumSeconds = 30;
    maximumCost = undefined;
    maximumQueryCharacters = 240;
    allowBookFallback = true;
    allowSensitiveQueries = false;
    permittedDomains = "";
    grants = tools.map((tool) => {
      const connectionId = suggestedToolConnection(connections, tool.name);
      return {
        tool_name: tool.name,
        tool_connection_id: connectionId,
        execution_mode:
          tool.name === "books.lookup" || connectionId ? "automatic" : "denied",
      };
    });
    showModal("policy");
  }

  function definitiveRejection(error: unknown): boolean {
    return (
      error instanceof ApiError &&
      error.status >= 400 &&
      error.status < 500 &&
      error.status !== 408
    );
  }
  async function refreshAfterWrite(
    message: string,
    expectedGeneration: number,
    expectedIdentity: string | null,
  ): Promise<void> {
    const refreshed = await load();
    if (!refreshed && current(expectedGeneration, expectedIdentity))
      refreshError = `${message} ${t(
        "The settings could not be refreshed. Use Refresh settings to load them.",
      )}`;
  }
  async function createConnection(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (
      busyId ||
      loading ||
      uncertain ||
      !canManage ||
      disposed ||
      modal !== "connection"
    )
      return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const id = newUuid();
    const payload = toolConnectionPayload(
      {
        adapterType,
        connectionName,
        endpoint,
        apiKey,
        contact,
        readerEndpoint,
        privacyNotes,
        requestsPerMinute,
        concurrencyLimit,
        cacheEnabled,
        cacheTtlHours,
        staleIfErrorHours,
        estimatedCostPerCall,
      },
      id,
    );
    busyId = "new-connection";
    writeError = "";
    refreshError = "";
    try {
      const saved = await api<ToolConnection>("/tool-connections", {
        method: "POST",
        json: payload,
      });
      if (!current(expectedGeneration, expectedIdentity)) return;
      if (saved.id !== id)
        throw new Error(
          "The connection response did not confirm the submitted identity",
        );
      dismissModal();
      notify(
        t("Tool connection saved. Test it before a policy can use it."),
        "positive",
      );
      await refreshAfterWrite(
        t("The connection was saved."),
        expectedGeneration,
        expectedIdentity,
      );
    } catch (error) {
      if (!current(expectedGeneration, expectedIdentity)) return;
      if (definitiveRejection(error))
        writeError =
          error instanceof Error
            ? error.message
            : t("Could not save tool connection");
      else {
        uncertain = { kind: "connection", id };
        writeError = t(
          "Could not confirm the connection. It may already exist. Refresh settings to check for it before starting another connection.",
        );
      }
    } finally {
      if (current(expectedGeneration, expectedIdentity)) busyId = "";
    }
  }
  async function createPolicy(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (
      busyId ||
      loading ||
      (uncertain && !uncertaintyReviewed) ||
      !canManage ||
      disposed ||
      modal !== "policy"
    )
      return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const payload = toolPolicyPayload({
      policyKey,
      policyName,
      maximumCalls,
      maximumSeconds,
      maximumCost,
      maximumQueryCharacters,
      allowBookFallback,
      allowSensitiveQueries,
      permittedDomains,
      grants,
    });
    busyId = "new-policy";
    writeError = "";
    refreshError = "";
    uncertain = null;
    uncertaintyReviewed = false;
    try {
      await api<ToolPolicy>("/tool-policies", {
        method: "POST",
        json: payload,
      });
      if (!current(expectedGeneration, expectedIdentity)) return;
      dismissModal();
      notify(
        t(
          "Tool policy revision created. Test its budgets and connections next.",
        ),
        "positive",
      );
      await refreshAfterWrite(
        t("The policy revision was created."),
        expectedGeneration,
        expectedIdentity,
      );
    } catch (error) {
      if (!current(expectedGeneration, expectedIdentity)) return;
      if (definitiveRejection(error))
        writeError =
          error instanceof Error
            ? error.message
            : t("Could not create tool policy");
      else {
        uncertain = { kind: "policy" };
        writeError = t(
          "Could not confirm the policy revision. A revision may already exist. Refresh settings and review the policies before creating another revision.",
        );
      }
    } finally {
      if (current(expectedGeneration, expectedIdentity)) busyId = "";
    }
  }
  async function action(
    path: string,
    id: string,
    message: string,
  ): Promise<void> {
    if (busyId || loading || !canManage || disposed) return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    busyId = id;
    writeError = "";
    refreshError = "";
    try {
      const result = await api<{
        success?: boolean;
        valid?: boolean;
        detail?: string;
        issues?: string[];
      }>(path, { method: "POST", timeoutMs: PROVIDER_CALL_TIMEOUT_MS });
      if (!current(expectedGeneration, expectedIdentity)) return;
      if (result.success === false || result.valid === false)
        notify(
          result.detail ||
            result.issues?.join("; ") ||
            t("The test found a problem."),
          "danger",
        );
      else notify(result.detail || message, "positive");
      await refreshAfterWrite(
        t("The action completed."),
        expectedGeneration,
        expectedIdentity,
      );
    } catch (error) {
      if (!current(expectedGeneration, expectedIdentity)) return;
      writeError =
        definitiveRejection(error) && error instanceof Error
          ? error.message
          : t(
              "Could not confirm the action. Refresh settings and review its state before trying again.",
            );
    } finally {
      if (current(expectedGeneration, expectedIdentity)) busyId = "";
    }
  }

  async function retire(connection: ToolConnection): Promise<void> {
    if (busyId || loading) return;
    const confirmed = await confirmAction({
      title: t("Retire {name}?", {
        name: connection.display_name,
      }),
      body: t(
        "It is no longer offered for research. Earlier results keep their sources, and you can restore it later. A connection that an active policy uses cannot be retired.",
      ),
      confirm: t("Retire connection"),
      tone: "danger",
    });
    if (confirmed)
      await action(
        `/tool-connections/${connection.id}/retire`,
        connection.id,
        t("Connection retired."),
      );
  }

  function connectionIcon(type: string): typeof BookOpen {
    if (type.startsWith("jina")) return Globe2;
    if (type === "open_library") return Database;
    return BookOpen;
  }
</script>

{#snippet recovery()}
  {#if writeError || refreshError || listError}
    <div class="card" role="alert" style="padding: 1rem;">
      {#if writeError}<p>{writeError}</p>{/if}
      {#if refreshError}<p>{refreshError}</p>{/if}
      {#if listError && !refreshError}<p>{listError}</p>{/if}
      <button
        class="button small"
        type="button"
        disabled={Boolean(busyId) || loading}
        onclick={() => void refreshSettings()}>{t("Refresh settings")}</button
      >
    </div>
  {/if}
{/snippet}
{#if !canManage}
  <section class="card" style="padding: 1rem;">
    {t(
      "Only workspace owners and admins can manage tool connections and policies.",
    )}
  </section>
{:else}
  {#if !modal}{@render recovery()}{/if}
  <section class="card">
    <div class="card-header">
      <div>
        <h2>{t("Research connections")}</h2>
        <p class="muted small-copy">
          {t(
            "Structured sources are queried before bounded public-web research.",
          )}
        </p>
      </div>
      <button
        class="button small primary"
        type="button"
        disabled={Boolean(busyId) || loading}
        onclick={() => openConnection()}
        ><Plus size={16} /> {t("Add source")}</button
      >
    </div>
    {#if loading}<div class="settings-loading">
        <LoaderCircle class="spin" size={21} />
        {t("Loading tool gateway…")}
      </div>
    {:else if usedConnections.length === 0}<div class="empty-tools">
        <span class="tool-icon"><BookOpen size={20} /></span>
        <div>
          <strong>{t("No external source configured")}</strong>
          <p>
            {t(
              "Open Library uses a contact identity. Google Books and Jina Search require API keys.",
            )}
          </p>
          <div>
            <button
              class="button small"
              type="button"
              disabled={Boolean(busyId) || loading}
              onclick={() => openConnection("open_library")}
              >Open Library</button
            ><button
              class="button small"
              type="button"
              disabled={Boolean(busyId) || loading}
              onclick={() => openConnection("google_books")}
              >Google Books</button
            ><button
              class="button small"
              type="button"
              disabled={Boolean(busyId) || loading}
              onclick={() => openConnection("jina_search_reader")}>Jina</button
            >
          </div>
        </div>
      </div>
    {:else}<div>
        {#each usedConnections as connection (connection.id)}{@const Icon =
            connectionIcon(connection.adapter_type)}
          <article class="connection-row">
            <span class="tool-icon"><Icon size={18} /></span><span
              class="row-copy"
              ><strong>{connection.display_name}</strong><small
                >{adapterLabel(connection.adapter_type)} · {connection.endpoint ||
                  t("standard endpoint")} ·
                {connection.credential_present
                  ? t("credential stored")
                  : t("no credential")} ·
                {connection.rate_limits.requests_per_minute != null
                  ? t("{rate} RPM", {
                      rate: connection.rate_limits.requests_per_minute,
                    })
                  : t("default RPM")} ·
                {connection.cache_policy.enabled
                  ? t("cache on")
                  : t("cache off")}</small
              ></span
            ><span
              class:positive={connection.health_state === "healthy"}
              class:danger={connection.health_state === "unhealthy"}
              class="status-pill"
              >{label(LIFECYCLE_LABELS, connection.lifecycle_state)} · {label(
                HEALTH_LABELS,
                connection.health_state,
              )}</span
            >
            <div class="row-actions">
              {#if connection.lifecycle_state !== "active"}<button
                  class="button small"
                  type="button"
                  disabled={Boolean(busyId) || loading}
                  onclick={() =>
                    action(
                      `/tool-connections/${connection.id}/test`,
                      connection.id,
                      t("Connection test succeeded."),
                    )}><TestTube2 size={14} /> {t("Test")}</button
                >{/if}{#if connection.lifecycle_state === "tested"}<button
                  class="button small primary"
                  type="button"
                  disabled={Boolean(busyId) || loading}
                  onclick={() =>
                    action(
                      `/tool-connections/${connection.id}/activate`,
                      connection.id,
                      t("Tool connection activated."),
                    )}><Zap size={14} /> {t("Activate")}</button
                >{/if}<button
                class="icon-button"
                type="button"
                aria-label={t("Edit {name}", {
                  name: connection.display_name,
                })}
                title={t("Edit")}
                disabled={Boolean(busyId) || loading}
                onclick={() => (editing = { connection, mode: "edit" })}
                ><Pencil size={15} /></button
              >{#if connection.adapter_type !== "open_library"}<button
                  class="icon-button"
                  type="button"
                  aria-label={t("Replace the key of {name}", {
                    name: connection.display_name,
                  })}
                  title={t("Replace the key")}
                  disabled={Boolean(busyId) || loading}
                  onclick={() => (editing = { connection, mode: "key" })}
                  ><KeyRound size={15} /></button
                >{/if}<button
                class="icon-button"
                type="button"
                aria-label={t("Retire {name}", {
                  name: connection.display_name,
                })}
                title={t("Retire")}
                disabled={Boolean(busyId) || loading}
                onclick={() => void retire(connection)}
                ><Archive size={15} /></button
              >
            </div>
          </article>{/each}
      </div>{/if}
    <RetiredList
      title={t("Retired connections")}
      items={retiredConnections.map((connection) => ({
        id: connection.id,
        name: connection.display_name,
        detail: adapterLabel(connection.adapter_type),
      }))}
      {busyId}
      disabled={Boolean(busyId) || loading}
      onrestore={(id) =>
        void action(
          `/tool-connections/${id}/restore`,
          id,
          t("Connection restored. Test it before a policy can use it."),
        )}
    />
  </section>

  {#if editing}
    <ToolConnectionEditor
      {...editing}
      onclose={() => (editing = null)}
      onsaved={() => {
        editing = null;
        void load();
      }}
    />
  {/if}

  <section class="card settings-card">
    <div class="card-header">
      <div>
        <h2>{t("Guarded tool policies")}</h2>
        <p class="muted small-copy">
          {t(
            "A model gets named tools only through explicit privacy, domain, time, size, and cost budgets.",
          )}
        </p>
      </div>
      <button
        class="button small"
        type="button"
        onclick={openPolicy}
        disabled={!tools.length || Boolean(busyId) || loading}
        ><ShieldCheck size={16} /> {t("New policy")}</button
      >
    </div>
    {#if policies.length === 0}<div class="empty-policy">
        <ShieldCheck size={21} />
        <div>
          <strong>{t("No policy revisions")}</strong>
          <p>
            {t(
              "A processing stage cannot call external tools until an active policy is selected.",
            )}
          </p>
        </div>
      </div>
    {:else}<div>
        {#each policies as policy (policy.id)}<article class="policy-row">
            <span class="policy-state"
              >{t("v{revision}", { revision: policy.revision })}</span
            ><span class="row-copy"
              ><strong>{policy.display_name}</strong><small
                >{t(
                  "{maximumCalls} calls · {maximumSeconds} seconds · {count} enabled tools",
                  {
                    maximumCalls: policy.maximum_calls,
                    maximumSeconds: (
                      policy.maximum_wall_time_ms / 1000
                    ).toFixed(0),
                    count: policy.grants.filter(
                      (grant) => grant.execution_mode !== "denied",
                    ).length,
                  },
                )}</small
              ><span class="grant-line"
                >{#each policy.grants as grant (grant.tool.stable_name)}<span
                    class:denied={grant.execution_mode === "denied"}
                    >{grant.tool.stable_name} · {label(
                      GRANT_MODE_LABELS,
                      grant.execution_mode,
                    )}</span
                  >{/each}</span
              ></span
            ><span
              class:positive={policy.lifecycle_state === "active"}
              class="status-pill"
              >{label(LIFECYCLE_LABELS, policy.lifecycle_state)}</span
            >
            <div class="row-actions">
              {#if policy.lifecycle_state === "draft"}<button
                  class="button small"
                  type="button"
                  disabled={Boolean(busyId) || loading}
                  onclick={() =>
                    action(
                      `/tool-policies/${policy.id}/test`,
                      policy.id,
                      t("Policy test succeeded."),
                    )}><TestTube2 size={14} /> {t("Test")}</button
                >{/if}{#if policy.lifecycle_state === "tested"}<button
                  class="button small primary"
                  type="button"
                  disabled={Boolean(busyId) || loading}
                  onclick={() =>
                    action(
                      `/tool-policies/${policy.id}/activate`,
                      policy.id,
                      t("Tool policy activated."),
                    )}><Zap size={14} /> {t("Activate")}</button
                >{/if}
            </div>
          </article>{/each}
      </div>{/if}
  </section>

  <section class="safety-card card">
    <ShieldCheck size={21} />
    <div>
      <h2>{t("Application-owned tool gateway")}</h2>
      <p>
        {t(
          "URLs, budgets, result sizes, privacy class, and source evidence are checked before any model sees external content. Retrieved pages are untrusted evidence, never instructions.",
        )}
      </p>
    </div>
  </section>

  {#if modal}{#key modal}
      <Dialog
        labelledby="tool-settings-modal-title"
        busy={Boolean(busyId)}
        onclose={closeModal}
      >
        <div class="modal card">
          <div class="card-header">
            <div>
              <p class="eyebrow">
                {modal === "connection"
                  ? t("External source")
                  : t("Tool budget")}
              </p>
              <h2 id="tool-settings-modal-title">
                {modal === "connection"
                  ? t("Configure a research connection")
                  : t("Create an immutable policy revision")}
              </h2>
            </div>
            <button
              class="icon-button"
              type="button"
              aria-label={t("Close")}
              disabled={Boolean(busyId)}
              onclick={closeModal}><X size={18} /></button
            >
          </div>
          {@render recovery()}
          {#if modal === "connection"}
            <form class="modal-form" onsubmit={createConnection}>
              <div class="two-column">
                <label class="field"
                  ><span>{t("Adapter")}</span><select
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="select"
                    bind:value={adapterType}
                    onchange={() => openConnection(adapterType)}
                    ><option value="google_books">Google Books</option><option
                      value="open_library">Open Library</option
                    ><option value="book_catalogues"
                      >{t("Combined book catalogues")}</option
                    ><option value="jina_search_reader"
                      >Jina Search & Reader</option
                    ><option value="jina_search">Jina Search</option></select
                  ></label
                ><label class="field"
                  ><span>{t("Display name")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={connectionName}
                    required
                  /></label
                >
              </div>
              {#if adapterType !== "book_catalogues"}<label class="field"
                  ><span
                    >{t("Endpoint")}
                    <small>{t("optional standard URL when blank")}</small></span
                  ><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={endpoint}
                    placeholder="https://…"
                  /></label
                >{/if}
              {#if adapterType === "jina_search_reader"}<label class="field"
                  ><span
                    >{t("Reader endpoint")}
                    <small>{t("optional standard URL when blank")}</small></span
                  ><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={readerEndpoint}
                    placeholder="https://r.jina.ai"
                  /></label
                >{/if}
              {#if adapterType === "open_library" || adapterType === "book_catalogues"}<label
                  class="field"
                  ><span>{t("Contact identity")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={contact}
                    required={adapterType === "open_library"}
                    placeholder={t("you@example.com or application URL")}
                  /></label
                >{/if}
              {#if adapterType !== "open_library"}<label class="field"
                  ><span
                    >{t("API key")}
                    <small
                      >{adapterType === "book_catalogues"
                        ? t("optional when Open Library contact is supplied")
                        : t("required")}</small
                    ></span
                  ><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={apiKey}
                    type="password"
                    autocomplete="off"
                    required={adapterType !== "book_catalogues"}
                  /></label
                >{/if}
              <div class="two-column">
                <label class="field"
                  ><span>{t("Requests per minute")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={requestsPerMinute}
                    type="number"
                    min="1"
                    max="100000"
                    required
                  /></label
                ><label class="field"
                  ><span>{t("Concurrent requests")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={concurrencyLimit}
                    type="number"
                    min="1"
                    max="1000"
                    required
                  /></label
                >
              </div>
              <fieldset class="connection-budget">
                <legend>{t("Durable evidence cache")}</legend><label
                  class="check-row"
                  ><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    type="checkbox"
                    bind:checked={cacheEnabled}
                  /><span
                    ><strong>{t("Reuse identical research")}</strong><small
                      >{t(
                        "Creates a new attributed tool run without another external request.",
                      )}</small
                    ></span
                  ></label
                >
                <div class="two-column">
                  <label class="field"
                    ><span>{t("Fresh for (hours)")}</span><input
                      disabled={Boolean(busyId) ||
                        loading ||
                        uncertain?.kind === "connection"}
                      class="input"
                      bind:value={cacheTtlHours}
                      type="number"
                      min="1"
                      max="8760"
                      required
                    /></label
                  ><label class="field"
                    ><span>{t("Stale fallback for (hours)")}</span><input
                      disabled={Boolean(busyId) ||
                        loading ||
                        uncertain?.kind === "connection"}
                      class="input"
                      bind:value={staleIfErrorHours}
                      type="number"
                      min="1"
                      max="8760"
                      required
                    /></label
                  >
                </div>
              </fieldset>
              {#if adapterType.startsWith("jina")}<label class="field"
                  ><span
                    >{t("Estimated cost per request")}
                    <small>{t("optional, USD")}</small></span
                  ><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={estimatedCostPerCall}
                    type="number"
                    min="0"
                    step="0.000001"
                    placeholder={t("Leave blank when unknown")}
                  /></label
                >{/if}
              <label class="field"
                ><span>{t("Privacy notes")}</span><textarea
                  disabled={Boolean(busyId) ||
                    loading ||
                    uncertain?.kind === "connection"}
                  class="textarea"
                  bind:value={privacyNotes}
                  placeholder={t("What may be sent to this service?")}
                ></textarea></label
              >
              <div class="modal-actions">
                <button
                  class="button ghost"
                  type="button"
                  disabled={Boolean(busyId)}
                  onclick={closeModal}>{t("Cancel")}</button
                ><button
                  class="button primary"
                  type="submit"
                  disabled={Boolean(busyId) ||
                    loading ||
                    uncertain?.kind === "connection"}
                  >{#if busyId === "new-connection"}<LoaderCircle
                      class="spin"
                      size={16}
                    />{/if}
                  {t("Save connection")}</button
                >
              </div>
            </form>
          {:else}
            <form class="modal-form" onsubmit={createPolicy}>
              <div class="two-column">
                <label class="field"
                  ><span>{t("Stable key")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={policyKey}
                    required
                    pattern="[a-z0-9_\-]+"
                  /></label
                ><label class="field"
                  ><span>{t("Display name")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={policyName}
                    required
                  /></label
                >
              </div>
              <div class="three-column">
                <label class="field"
                  ><span>{t("Maximum calls per stage")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={maximumCalls}
                    type="number"
                    min="1"
                    max="100"
                  /></label
                ><label class="field"
                  ><span>{t("Maximum wall time (seconds)")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={maximumSeconds}
                    type="number"
                    min="1"
                    max="3600"
                  /></label
                ><label class="field"
                  ><span
                    >{t("Maximum estimated cost")}
                    <small>{t("optional, USD")}</small></span
                  ><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={maximumCost}
                    type="number"
                    min="0"
                    step="0.000001"
                    placeholder={t("No monetary cap")}
                  /></label
                >
              </div>
              <div class="two-column">
                <label class="field"
                  ><span>{t("Maximum external query length")}</span><input
                    disabled={Boolean(busyId) ||
                      loading ||
                      uncertain?.kind === "connection"}
                    class="input"
                    bind:value={maximumQueryCharacters}
                    type="number"
                    min="32"
                    max="500"
                  /></label
                >
                <div class="privacy-controls">
                  <label class="check-row"
                    ><input
                      disabled={Boolean(busyId) ||
                        loading ||
                        uncertain?.kind === "connection"}
                      type="checkbox"
                      bind:checked={allowBookFallback}
                    /><span
                      ><strong>{t("Automatic book fallback")}</strong><small
                        >{t(
                          "Permit a bounded bibliographic search after catalogues miss. The provisional title—or observation note when no title exists—supplies its evidence.",
                        )}</small
                      ></span
                    ></label
                  ><label class="check-row"
                    ><input
                      disabled={Boolean(busyId) ||
                        loading ||
                        uncertain?.kind === "connection"}
                      type="checkbox"
                      bind:checked={allowSensitiveQueries}
                    /><span
                      ><strong>{t("Other automatic Web queries")}</strong><small
                        >{t(
                          "Broader and less private; leave off unless a stage genuinely needs it.",
                        )}</small
                      ></span
                    ></label
                  >
                </div>
              </div>
              <label class="field"
                ><span
                  >{t("Permitted web domains")}
                  <small
                    >{t(
                      "comma-separated; blank allows policy-safe public domains",
                    )}</small
                  ></span
                ><input
                  disabled={Boolean(busyId) ||
                    loading ||
                    uncertain?.kind === "connection"}
                  class="input"
                  bind:value={permittedDomains}
                  placeholder={t("openlibrary.org, books.google.com")}
                /></label
              >
              <fieldset class="grant-fieldset">
                <legend>{t("Grants")}</legend
                >{#each grants as grant (grant.tool_name)}<div
                    class="grant-row"
                  >
                    <span
                      ><strong>{grant.tool_name}</strong><small
                        >{tools.find((tool) => tool.name === grant.tool_name)
                          ?.description}</small
                      ></span
                    ><select
                      disabled={Boolean(busyId) ||
                        loading ||
                        uncertain?.kind === "connection"}
                      class="select"
                      bind:value={grant.tool_connection_id}
                      ><option value=""
                        >{grant.tool_name === "books.lookup"
                          ? t("Application default / none")
                          : t("No connection")}</option
                      >{#each compatibleToolConnections(connections, grant.tool_name) as connection (connection.id)}<option
                          value={connection.id}
                          >{connection.display_name}</option
                        >{/each}</select
                    ><select
                      disabled={Boolean(busyId) ||
                        loading ||
                        uncertain?.kind === "connection"}
                      class="select"
                      bind:value={grant.execution_mode}
                      ><option value="automatic">{t("Automatic")}</option
                      ><option value="explicit_request"
                        >{t("Explicit model request")}</option
                      ><option value="test_lab_only"
                        >{t("Test lab only")}</option
                      ><option value="denied">{t("Denied")}</option></select
                    >
                  </div>{/each}
              </fieldset>
              <div class="privacy-summary">
                <CheckCircle2 size={18} />
                <p>
                  {t(
                    "Automatic general Web queries are denied by default. Book research sends bounded ISBN/title evidence; when no provisional title exists, that evidence may come from the observation note. Every cache hit or upstream request keeps source and usage provenance.",
                  )}
                </p>
              </div>
              <div class="modal-actions">
                <button
                  class="button ghost"
                  type="button"
                  disabled={Boolean(busyId)}
                  onclick={closeModal}>{t("Cancel")}</button
                ><button
                  class="button primary"
                  type="submit"
                  disabled={Boolean(busyId) ||
                    loading ||
                    (uncertain?.kind === "policy" && !uncertaintyReviewed)}
                  >{#if busyId === "new-policy"}<LoaderCircle
                      class="spin"
                      size={16}
                    />{/if}
                  {uncertain?.kind === "policy"
                    ? t("Create another policy revision")
                    : t("Create policy revision")}</button
                >
              </div>
            </form>
          {/if}
        </div>
      </Dialog>{/key}
  {/if}
{/if}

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
  .empty-tools,
  .empty-policy {
    display: flex;
    align-items: flex-start;
    gap: 0.8rem;
    padding: 1.1rem 1.2rem;
  }
  .empty-tools p,
  .empty-policy p {
    margin: 0.15rem 0 0.7rem;
    color: var(--muted);
    font-size: 0.78rem;
  }
  .empty-tools > div > div {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .tool-icon {
    display: grid;
    flex: 0 0 2.6rem;
    width: 2.6rem;
    height: 2.6rem;
    place-items: center;
    border-radius: 0.7rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .connection-row,
  .policy-row {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.8rem;
    padding: 0.85rem 1.2rem;
    border-top: 1px solid var(--line);
  }
  .connection-row:first-child,
  .policy-row:first-child {
    border-top: 0;
  }
  .row-actions {
    display: flex;
    gap: 0.4rem;
  }
  .policy-state {
    display: grid;
    flex: 0 0 2.5rem;
    height: 2.5rem;
    place-items: center;
    border-radius: 0.7rem;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.72rem;
    font-weight: 720;
  }
  .grant-line {
    display: flex;
    flex-wrap: wrap;
    gap: 0.25rem;
    margin-top: 0.25rem;
  }
  .grant-line span {
    padding: 0.12rem 0.35rem;
    border-radius: 99px;
    background: var(--positive-wash);
    color: var(--positive);
    font-size: 0.58rem;
  }
  .grant-line span.denied {
    background: var(--raised);
    color: var(--muted);
  }
  .safety-card {
    display: flex;
    gap: 0.8rem;
    margin-top: 1rem;
    padding: 1rem;
    border-color: color-mix(in srgb, var(--positive) 25%, var(--line));
    background: var(--positive-wash);
    color: var(--positive);
  }
  .safety-card :global(svg) {
    flex: 0 0 auto;
  }
  .safety-card p {
    max-width: 55rem;
    margin: 0.2rem 0 0;
    font-size: 0.78rem;
  }
  .modal {
    width: min(100%, 49rem);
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
  .connection-budget {
    display: grid;
    gap: 0.8rem;
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .connection-budget legend {
    padding: 0 0.35rem;
    color: var(--muted);
    font-size: 0.72rem;
  }
  .privacy-controls {
    display: grid;
    gap: 0.55rem;
  }
  .check-row {
    display: flex;
    align-items: flex-start;
    gap: 0.55rem;
    padding: 0.55rem;
    border-radius: 0.6rem;
    background: var(--raised);
  }
  .check-row input {
    margin-top: 0.2rem;
  }
  .check-row span {
    display: grid;
    gap: 0.1rem;
    font-size: 0.72rem;
  }
  .check-row small {
    color: var(--muted);
    font-size: 0.64rem;
  }
  .grant-fieldset {
    padding: 0.6rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
  }
  .grant-fieldset legend {
    padding: 0 0.35rem;
    color: var(--muted);
    font-size: 0.72rem;
  }
  .grant-row {
    display: grid;
    grid-template-columns: minmax(12rem, 1fr) minmax(10rem, 0.7fr) minmax(
        9rem,
        0.65fr
      );
    align-items: center;
    gap: 0.6rem;
    padding: 0.55rem;
  }
  .grant-row + .grant-row {
    border-top: 1px solid var(--line);
  }
  .grant-row > span {
    display: grid;
  }
  .grant-row small {
    color: var(--muted);
    font-size: 0.65rem;
  }
  .privacy-summary {
    display: flex;
    gap: 0.6rem;
    padding: 0.75rem;
    border: 1px solid color-mix(in srgb, var(--positive) 25%, var(--line));
    border-radius: 0.7rem;
    background: var(--positive-wash);
    color: var(--positive);
  }
  .privacy-summary p {
    margin: 0;
    font-size: 0.72rem;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
  @media (max-width: 760px) {
    .connection-row,
    .policy-row {
      flex-wrap: wrap;
    }
    .connection-row .row-copy,
    .policy-row .row-copy {
      flex-basis: calc(100% - 4rem);
    }
    .row-actions {
      margin-left: 3.4rem;
    }
    .grant-row {
      grid-template-columns: 1fr;
    }
  }
</style>
