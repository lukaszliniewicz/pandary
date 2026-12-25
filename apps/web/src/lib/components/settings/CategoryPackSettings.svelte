<script lang="ts">
  import AlertTriangle from "@lucide/svelte/icons/alert-triangle";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import Download from "@lucide/svelte/icons/download";
  import Eye from "@lucide/svelte/icons/eye";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import ShieldCheck from "@lucide/svelte/icons/shield-check";
  import X from "@lucide/svelte/icons/x";
  import { onDestroy } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import { newUuid } from "$lib/browserCrypto";
  import CategoryPackChange from "$lib/components/settings/CategoryPackChange.svelte";
  import {
    categoryPackGroups,
    categoryPackInstallationLabel,
    categoryPackIsOutdated,
    categoryPackImportMatches,
    createCategoryPackImportIntent,
    type CategoryPackChangeKind,
    type CategoryPackImportIntent,
  } from "$lib/categoryPacks";
  import type {
    CategoryPack,
    CategoryPackImportResult,
    CategoryPackPreview,
  } from "$lib/api/types";
  import { authState, type AuthState } from "$lib/stores/auth";
  import { sessionIdentity } from "$lib/sessionScope";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";
  import { categoryName } from "$lib/i18n/builtInNames";

  type Props = {
    onCategoriesChanged?: () => Promise<void> | void;
  };

  type ErrorKind = "conflict" | "error" | "refresh";

  const { onCategoriesChanged = () => undefined }: Props = $props();
  let packs = $state<CategoryPack[]>([]);
  let loading = $state(false);
  let listError = $state("");
  let selectedKey = $state("");
  let changing = $state<{
    pack: CategoryPack;
    change: CategoryPackChangeKind;
  } | null>(null);
  let preview = $state<CategoryPackPreview | null>(null);
  let previewLoading = $state(false);
  let previewError = $state("");
  let importConfirm = $state(false);
  let importing = $state(false);
  let importError = $state("");
  let importErrorKind = $state<ErrorKind>("error");
  let loadedForRole = false;
  let disposed = false;
  let pendingImport: CategoryPackImportIntent | null = null;

  let sessionGeneration = 0;
  let listRequest = 0;
  let previewRequest = 0;
  let observedIdentity = $state<string | null>(null);
  let observedCanManage = false;

  const canManage = $derived(
    $authState.status === "authenticated" &&
      ($authState.session.role === "owner" ||
        $authState.session.role === "admin"),
  );
  const selectedPack = $derived(
    packs.find((pack) => pack.key === selectedKey) ?? null,
  );
  const groupedEntries = $derived(categoryPackGroups(preview));
  const treeNeedsRefresh = $derived(
    Boolean(importError) && importErrorKind === "refresh",
  );
  const importNeedsRecovery = $derived(
    Boolean(importError) && importErrorKind !== "error",
  );
  const createCount = $derived(
    preview?.entries.filter((entry) => entry.action === "create").length ?? 0,
  );
  const previewHasConflicts = $derived(
    Boolean(preview && (!preview.can_import || preview.conflicts.length > 0)),
  );

  function installationState(pack: CategoryPack): string {
    if (!pack.installation) return "available";
    return categoryPackIsOutdated(pack) ? "update-available" : "installed";
  }

  function stateCanManage(state: AuthState): boolean {
    return (
      state.status === "authenticated" &&
      (state.session.role === "owner" || state.session.role === "admin")
    );
  }

  function invalidateIdentityState(): void {
    pendingImport = null;
    sessionGeneration += 1;
    listRequest += 1;
    previewRequest += 1;
    loadedForRole = false;
    loading = false;
    previewLoading = false;
    importing = false;
    packs = [];
    changing = null;
    selectedKey = "";
    preview = null;
    listError = "";
    previewError = "";
    importConfirm = false;
    importError = "";
    importErrorKind = "error";
  }

  // A same-role account/workspace/session switch must invalidate immediately,
  // before the next reactive render can expose the previous identity's data.
  const unsubscribeAuth = authState.subscribe((state) => {
    const nextIdentity = sessionIdentity(state);
    const nextCanManage = stateCanManage(state);
    if (
      nextIdentity !== observedIdentity ||
      nextCanManage !== observedCanManage
    ) {
      observedIdentity = nextIdentity;
      observedCanManage = nextCanManage;
      invalidateIdentityState();
    }
  });

  $effect(() => syncPackList(observedIdentity, canManage));

  function syncPackList(identity: string | null, allowed: boolean): void {
    if (identity && allowed && !disposed) {
      if (!loadedForRole) {
        loadedForRole = true;
        void loadPacks();
      }
      return;
    }
    loadedForRole = false;
    packs = [];
    selectedKey = "";
    preview = null;
    importConfirm = false;
    importError = "";
  }

  onDestroy(() => {
    disposed = true;
    unsubscribeAuth();
    pendingImport = null;
    sessionGeneration += 1;
    listRequest += 1;
    previewRequest += 1;
  });

  function currentRequest(
    generation: number,
    expectedIdentity: string | null,
  ): boolean {
    return (
      !disposed &&
      generation === sessionGeneration &&
      expectedIdentity === observedIdentity &&
      canManage
    );
  }

  async function loadPacks(): Promise<void> {
    if (!canManage || disposed) return;
    const requestId = ++listRequest;
    const generation = sessionGeneration;
    const expectedIdentity = observedIdentity;
    loading = true;
    listError = "";
    try {
      const loaded = await api<CategoryPack[]>("/metadata/category-packs");
      if (
        !currentRequest(generation, expectedIdentity) ||
        requestId !== listRequest
      )
        return;
      packs = loaded;
      if (selectedKey && !loaded.some((pack) => pack.key === selectedKey)) {
        selectedKey = "";
        preview = null;
        pendingImport = null;
      }
    } catch (error) {
      if (
        !currentRequest(generation, expectedIdentity) ||
        requestId !== listRequest
      )
        return;
      listError =
        error instanceof Error
          ? error.message
          : t("Could not load Category packs");
    } finally {
      if (requestId === listRequest) loading = false;
    }
  }

  async function previewPack(pack: CategoryPack): Promise<void> {
    if (
      !canManage ||
      previewLoading ||
      importing ||
      treeNeedsRefresh ||
      disposed
    )
      return;
    const requestId = ++previewRequest;
    const generation = sessionGeneration;
    const expectedIdentity = observedIdentity;
    if (selectedKey !== pack.key) pendingImport = null;
    selectedKey = pack.key;
    preview = null;
    previewError = "";
    importConfirm = false;
    importError = "";
    previewLoading = true;
    try {
      const loaded = await api<CategoryPackPreview>(
        `/metadata/category-packs/${encodeURIComponent(pack.key)}/preview`,
      );
      if (
        !currentRequest(generation, expectedIdentity) ||
        requestId !== previewRequest ||
        selectedKey !== pack.key
      )
        return;
      preview = loaded;
      if (pendingImport && !categoryPackImportMatches(pendingImport, loaded))
        pendingImport = null;
    } catch (error) {
      if (
        !currentRequest(generation, expectedIdentity) ||
        requestId !== previewRequest ||
        selectedKey !== pack.key
      )
        return;
      previewError =
        error instanceof Error
          ? error.message
          : t("Could not preview this pack");
    } finally {
      if (requestId === previewRequest) previewLoading = false;
    }
  }

  async function refreshPreview(): Promise<void> {
    const pack = selectedPack;
    if (pack) await previewPack(pack);
  }

  function closePreview(): void {
    if (importing || previewLoading) return;
    selectedKey = "";
    preview = null;
    previewError = "";
    importError = "";
    importConfirm = false;
    pendingImport = null;
    previewRequest += 1;
  }

  async function refreshImportedCategories(): Promise<void> {
    if (!canManage || importing || disposed) return;
    const generation = sessionGeneration;
    const identity = observedIdentity;
    importing = true;
    try {
      await onCategoriesChanged();
      if (!currentRequest(generation, identity)) return;
      importError = "";
      await loadPacks();
    } catch {
      if (currentRequest(generation, identity)) {
        importErrorKind = "refresh";
        importError = t(
          "The pack was imported, but the Category tree could not be refreshed. Use Refresh to load it.",
        );
      }
    } finally {
      if (currentRequest(generation, identity)) importing = false;
    }
  }

  async function finishChange(): Promise<void> {
    changing = null;
    closePreview();
    const generation = sessionGeneration;
    const identity = observedIdentity;
    try {
      await onCategoriesChanged();
    } catch {
      notify(
        t(
          "The pack changed, but the categories could not be refreshed. Reload the page to see them.",
        ),
        "warning",
      );
    }
    if (currentRequest(generation, identity)) await loadPacks();
  }

  function requestImport(): void {
    if (
      !preview ||
      previewHasConflicts ||
      importNeedsRecovery ||
      importing ||
      !canManage ||
      disposed
    )
      return;
    importError = "";
    importConfirm = true;
  }

  async function importPack(): Promise<void> {
    if (
      !preview ||
      previewHasConflicts ||
      importNeedsRecovery ||
      importing ||
      !canManage ||
      disposed
    )
      return;
    const selectedPreview = preview;
    const generation = sessionGeneration;
    const expectedIdentity = observedIdentity;
    const intent =
      pendingImport && categoryPackImportMatches(pendingImport, selectedPreview)
        ? pendingImport
        : createCategoryPackImportIntent(selectedPreview, newUuid());
    pendingImport = intent;
    importing = true;
    importConfirm = false;
    importError = "";
    importErrorKind = "error";
    try {
      const result = await api<CategoryPackImportResult>(
        `/metadata/category-packs/${encodeURIComponent(selectedPreview.key)}/import`,
        {
          method: "POST",
          headers: { "Idempotency-Key": intent.body.operation_id },
          json: intent.body,
        },
      );
      if (
        !currentRequest(generation, expectedIdentity) ||
        preview?.key !== selectedPreview.key
      )
        return;
      // The response is a server-authoritative post-import preview. Categories
      // are reloaded through the owning CategorySettings component below.
      pendingImport = null;
      preview = result;
      let categoryTreeRefreshFailed = false;
      try {
        await onCategoriesChanged();
      } catch {
        categoryTreeRefreshFailed = true;
      }
      if (!currentRequest(generation, expectedIdentity)) return;
      if (categoryTreeRefreshFailed) {
        importErrorKind = "refresh";
        importError = t(
          "The pack was imported, but the Category tree could not be refreshed. Use Refresh to load it.",
        );
      }
      await loadPacks();
      if (!currentRequest(generation, expectedIdentity)) return;
      notify(
        result.outcome === "noop"
          ? t("Category pack was already installed; nothing changed.")
          : t("Category pack imported. {count} Categories created.", {
              count: result.created_category_ids.length,
            }),
        "positive",
      );
    } catch (error) {
      if (!currentRequest(generation, expectedIdentity)) return;
      const definitiveRejection =
        error instanceof ApiError &&
        error.status >= 400 &&
        error.status < 500 &&
        error.status !== 408;
      if (definitiveRejection) pendingImport = null;
      if (error instanceof ApiError && error.status === 409) {
        importErrorKind = "conflict";
        importError = t(
          "The pack cannot be imported with the current Category tree. Refresh the preview, review the conflicts, and try again when they are resolved.",
        );
      } else {
        importErrorKind = "error";
        importError = definitiveRejection
          ? error.message
          : t(
              "Could not confirm the import. It may already have succeeded; try again to check the result.",
            );
      }
    } finally {
      if (currentRequest(generation, expectedIdentity)) importing = false;
    }
  }
</script>

<section class="card pack-manager" aria-labelledby="category-pack-title">
  <header class="pack-header">
    <div>
      <p class="eyebrow">{t("Curated vocabulary")}</p>
      <h2 id="category-pack-title">{t("Category packs")}</h2>
      <p class="muted small-copy">
        {t(
          "Optional starter groups for common domains. Preview the exact changes before installing; existing Categories are never altered.",
        )}
      </p>
    </div>
    {#if canManage}<button
        class="button small ghost"
        type="button"
        disabled={loading || importing}
        onclick={() => void loadPacks()}
        ><RefreshCw size={14} /> {t("Refresh")}</button
      >{/if}
  </header>

  {#if !canManage}
    <p class="pack-readonly">
      {t(
        "Category packs are optional admin tools. Workspace members can use the Categories already installed, but only owners and admins can preview or install packs.",
      )}
    </p>
  {:else if listError}
    <div class="pack-error" role="alert">
      <span>{listError}</span>
      <button
        class="button small"
        type="button"
        disabled={importing || previewLoading}
        onclick={() => void loadPacks()}>{t("Retry")}</button
      >
    </div>
  {:else if loading && packs.length === 0}
    <div class="empty-row">
      <LoaderCircle class="spin" size={18} />
      {t("Loading Category packs…")}
    </div>
  {:else if packs.length === 0}
    <div class="empty-row">
      {t("No optional Category packs are available.")}
    </div>
  {:else}
    <div class="pack-grid" aria-label={t("Available Category packs")}>
      {#each packs as pack (pack.key)}
        <article class:selected={selectedKey === pack.key} class="pack-card">
          <div class="pack-card-main">
            <div class="pack-card-title">
              <h3>{categoryName(pack.display_name)}</h3>
              <span class="status-pill" data-state={installationState(pack)}
                >{categoryPackInstallationLabel(pack)}</span
              >
            </div>
            <p>{pack.description}</p>
            <small
              >{t(
                "{categoryCount} Categories · manifest revision {manifestRevision}",
                {
                  categoryCount: pack.category_count,
                  manifestRevision: pack.manifest_revision,
                },
              )}</small
            >
          </div>
          <div class="pack-card-actions">
            <button
              class="button small"
              type="button"
              disabled={previewLoading || importing || treeNeedsRefresh}
              aria-label={t("Preview {name} Category pack", {
                name: categoryName(pack.display_name),
              })}
              onclick={() => void previewPack(pack)}
              ><Eye size={14} />
              {selectedKey === pack.key
                ? t("Refresh preview")
                : t("Preview")}</button
            >
            {#if pack.installation}
              {#if categoryPackIsOutdated(pack)}<button
                  class="button small primary"
                  type="button"
                  disabled={previewLoading || importing || treeNeedsRefresh}
                  aria-label={t("Update {name} Category pack", {
                    name: categoryName(pack.display_name),
                  })}
                  onclick={() => (changing = { pack, change: "update" })}
                  >{t("Update")}</button
                >{/if}<button
                class="button small ghost"
                type="button"
                disabled={previewLoading || importing || treeNeedsRefresh}
                aria-label={t("Remove {name} Category pack", {
                  name: categoryName(pack.display_name),
                })}
                onclick={() => (changing = { pack, change: "remove" })}
                >{t("Remove")}</button
              >
            {/if}
          </div>
        </article>
      {/each}
    </div>
  {/if}
</section>

{#if changing}
  <CategoryPackChange
    {...changing}
    onclose={() => (changing = null)}
    onchanged={() => void finishChange()}
  />
{/if}

{#if canManage && selectedKey}
  <section
    class="card pack-preview"
    aria-labelledby="category-pack-preview-title"
  >
    <header class="pack-preview-header">
      <div>
        <p class="eyebrow">{t("Authoritative preview")}</p>
        <h2 id="category-pack-preview-title">
          {preview?.display_name
            ? categoryName(preview.display_name)
            : selectedPack?.display_name
              ? categoryName(selectedPack.display_name)
              : t("Category pack")}
        </h2>
        {#if preview}<p class="muted small-copy">
            {t(
              "Manifest revision {manifestRevision} · changes are scoped to this pack.",
              { manifestRevision: preview.manifest_revision },
            )}
          </p>{/if}
      </div>
      {#if preview}<button
          class="icon-button"
          type="button"
          disabled={importing}
          aria-label={t("Close Category pack preview")}
          onclick={closePreview}><X size={18} /></button
        >{/if}
    </header>

    {#if previewLoading}
      <div class="empty-row">
        <LoaderCircle class="spin" size={18} />
        {t("Building preview…")}
      </div>
    {:else if previewError}
      <div class="pack-error" role="alert">
        <span>{previewError}</span>
        <button
          class="button small"
          type="button"
          disabled={importing}
          onclick={() => void refreshPreview()}>{t("Retry preview")}</button
        >
      </div>
    {:else if preview}
      {#if previewHasConflicts}
        <div class="preview-conflict" role="alert">
          <AlertTriangle size={18} />
          <div>
            <strong>{t("Resolve these conflicts before importing")}</strong>
            <p>
              {t(
                "The server will not change any Categories while a conflict remains.",
              )}
            </p>
          </div>
        </div>
        {#if preview.conflicts.length}<ul
            class="conflict-list"
            aria-label={t("Category pack conflicts")}
          >
            {#each preview.conflicts as conflict, index (index)}
              <li>
                <strong
                  >{conflict.stable_key ?? t("Pack")}: {conflict.reason}</strong
                >
                <span>{conflict.remediation}</span>
              </li>
            {/each}
          </ul>{/if}
      {/if}

      <div class="preview-summary" role="status">
        <span
          ><Rich
            parts={rich("<strong>{createCount}</strong> to create", {
              createCount,
            })}
          /></span
        >
        <span
          ><Rich
            parts={rich("<strong>{count}</strong> to reuse", {
              count: preview.entries.filter((entry) => entry.action === "reuse")
                .length,
            })}
          /></span
        >
        <span
          ><Rich
            parts={rich("<strong>{count}</strong> already present", {
              count: preview.entries.filter((entry) => entry.action === "noop")
                .length,
            })}
          /></span
        >
        <span
          ><Rich
            parts={rich("<strong>{count}</strong> conflicts", {
              count: preview.entries.filter(
                (entry) => entry.action === "conflict",
              ).length,
            })}
          /></span
        >
      </div>

      <div
        class="preview-groups"
        aria-label={t("Category pack preview entries")}
      >
        {#each groupedEntries as group (group.action)}
          <details
            open={group.action === "create" || group.action === "conflict"}
            class={`entry-group entry-${group.action}`}
          >
            <summary
              ><ChevronDown size={15} />
              {group.label} <span>{group.entries.length}</span></summary
            >
            <ul>
              {#each group.entries as entry (entry.stable_key)}
                <li>
                  <div>
                    <strong>{entry.path.map(categoryName).join(" / ")}</strong>
                    <small>{entry.stable_key}</small>
                  </div>
                  {#if entry.reason || entry.remediation}<p>
                      {#if entry.reason}<span>{entry.reason}</span>{/if}
                      {#if entry.remediation}<span>{entry.remediation}</span
                        >{/if}
                    </p>{/if}
                </li>
              {/each}
            </ul>
          </details>
        {/each}
      </div>

      {#if importError}
        <div
          class:error={importErrorKind === "error"}
          class="import-error"
          role="alert"
        >
          <span>{importError}</span>
          {#if importErrorKind === "conflict"}
            <button
              class="button small"
              type="button"
              disabled={importing}
              aria-label={t("Refresh preview after conflict")}
              onclick={() => void refreshPreview()}
              >{t("Refresh preview")}</button
            >
          {:else if importErrorKind === "refresh"}
            <button
              class="button small"
              type="button"
              disabled={importing}
              onclick={() => void refreshImportedCategories()}
              >{t("Refresh Category tree")}</button
            >
          {:else}<div class="inline-actions">
              <button
                class="button small"
                type="button"
                disabled={importing}
                onclick={requestImport}>{t("Try import again")}</button
              ><button
                class="button small ghost"
                type="button"
                disabled={importing}
                onclick={() => void loadPacks()}>{t("Refresh packs")}</button
              >
            </div>{/if}
        </div>
      {/if}

      <div class="preview-actions">
        <button
          class="button primary"
          type="button"
          disabled={previewHasConflicts ||
            importNeedsRecovery ||
            importing ||
            importConfirm}
          onclick={requestImport}
          ><Download size={15} /> {t("Import pack")}</button
        >
        <button
          class="button ghost"
          type="button"
          aria-label={t("Refresh current Category pack preview")}
          onclick={() => void refreshPreview()}
          disabled={previewLoading || importing || treeNeedsRefresh}
          ><RefreshCw size={14} /> {t("Refresh preview")}</button
        >
      </div>

      {#if importConfirm}
        <div
          class="import-confirm"
          role="alertdialog"
          aria-labelledby="category-pack-confirm-title"
        >
          <ShieldCheck size={20} />
          <div>
            <h3 id="category-pack-confirm-title">
              {t("Import {createCount} Categories?", { createCount })}
            </h3>
            <p>
              {t(
                "The server will create exactly {createCount, plural, one {# new Category} other {# new Categories}}. Existing Categories will not be altered; matching entries are reused without changing their names or parents.",
                { createCount },
              )}
            </p>
            <div class="inline-actions">
              <button
                class="button primary"
                type="button"
                disabled={importing}
                onclick={() => void importPack()}>{t("Confirm import")}</button
              ><button
                class="button ghost"
                type="button"
                onclick={() => (importConfirm = false)}>{t("Cancel")}</button
              >
            </div>
          </div>
        </div>
      {/if}
    {/if}
  </section>
{/if}

<style>
  .pack-card-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .pack-manager,
  .pack-preview {
    margin-top: 1rem;
  }
  .pack-header,
  .pack-preview-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    padding: 1rem;
    border-bottom: 1px solid var(--line);
  }
  .pack-header h2,
  .pack-preview-header h2,
  .pack-card h3,
  .import-confirm h3 {
    margin: 0 0 0.25rem;
  }
  .pack-readonly {
    margin: 0.85rem 1rem 1rem;
    color: var(--muted);
    font-size: 0.82rem;
  }
  .pack-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
    gap: 0.75rem;
    padding: 1rem;
  }
  .pack-card {
    display: flex;
    min-height: 10rem;
    flex-direction: column;
    justify-content: space-between;
    gap: 0.8rem;
    padding: 0.9rem;
    border: 1px solid var(--line);
    border-radius: 0.8rem;
    background: color-mix(in srgb, var(--surface) 85%, transparent);
  }
  .pack-card.selected {
    border-color: var(--accent);
    box-shadow: 0 0 0 1px color-mix(in srgb, var(--accent) 35%, transparent);
  }
  .pack-card-title {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 0.5rem;
  }
  .pack-card p {
    min-height: 2.5rem;
    margin: 0.5rem 0;
    color: var(--muted);
    font-size: 0.82rem;
  }
  .pack-card small {
    color: var(--muted);
    font-size: 0.72rem;
  }
  .status-pill {
    flex: 0 0 auto;
    padding: 0.18rem 0.42rem;
    border: 1px solid var(--line);
    border-radius: 999px;
    color: var(--muted);
    font-size: 0.68rem;
    white-space: nowrap;
  }
  .status-pill[data-state="installed"] {
    color: var(--positive, #8fd0a4);
  }
  .status-pill[data-state="update-available"] {
    color: var(--warning, #e5bc76);
  }
  .pack-error,
  .import-error,
  .preview-conflict,
  .import-confirm {
    display: flex;
    align-items: flex-start;
    gap: 0.65rem;
    margin: 0.9rem 1rem;
    padding: 0.8rem;
    border: 1px solid
      color-mix(in srgb, var(--warning, #e5bc76) 50%, var(--line));
    border-radius: 0.65rem;
    color: var(--warning, #e5bc76);
    font-size: 0.82rem;
  }
  .pack-error,
  .import-error {
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
  }
  .import-error.error {
    color: var(--danger, #ed9d9d);
    border-color: color-mix(in srgb, var(--danger, #ed9d9d) 50%, var(--line));
  }
  .preview-conflict p,
  .import-confirm p {
    margin: 0.25rem 0 0;
    color: var(--muted);
  }
  .conflict-list {
    display: grid;
    gap: 0.5rem;
    margin: 0 1rem 1rem;
    padding: 0;
    list-style: none;
  }
  .conflict-list li {
    display: grid;
    gap: 0.18rem;
    padding: 0.55rem 0.7rem;
    border-left: 3px solid var(--warning, #e5bc76);
    background: color-mix(in srgb, var(--warning, #e5bc76) 8%, transparent);
  }
  .conflict-list span,
  .conflict-list strong {
    font-size: 0.78rem;
  }
  .preview-summary {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    padding: 0.85rem 1rem;
    border-bottom: 1px solid var(--line);
    color: var(--muted);
    font-size: 0.75rem;
  }
  .preview-summary span {
    padding: 0.28rem 0.5rem;
    border: 1px solid var(--line);
    border-radius: 999px;
  }
  .preview-summary strong {
    color: var(--text);
  }
  .preview-groups {
    display: grid;
  }
  .entry-group {
    border-bottom: 1px solid var(--line);
  }
  .entry-group summary {
    display: flex;
    align-items: center;
    gap: 0.4rem;
    padding: 0.7rem 1rem;
    cursor: pointer;
    list-style: none;
    font-size: 0.8rem;
    font-weight: 650;
  }
  .entry-group summary::-webkit-details-marker {
    display: none;
  }
  .entry-group summary span {
    margin-left: auto;
    color: var(--muted);
  }
  .entry-group ul {
    display: grid;
    gap: 0.35rem;
    margin: 0;
    padding: 0 1rem 0.8rem 2.2rem;
    list-style: none;
  }
  .entry-group li {
    display: grid;
    gap: 0.22rem;
    padding: 0.4rem 0;
  }
  .entry-group li > div {
    display: grid;
    gap: 0.1rem;
  }
  .entry-group li strong {
    font-size: 0.8rem;
  }
  .entry-group li small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .entry-group li p {
    display: grid;
    gap: 0.12rem;
    margin: 0;
    color: var(--muted);
    font-size: 0.74rem;
  }
  .entry-conflict li p {
    color: var(--warning, #e5bc76);
  }
  .preview-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.6rem;
    padding: 1rem;
  }
  .import-confirm {
    color: var(--text);
    border-color: var(--accent);
  }
  .inline-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.45rem;
    margin-top: 0.65rem;
  }
  @media (max-width: 600px) {
    .pack-header,
    .pack-preview-header,
    .pack-card-title {
      flex-direction: column;
    }
    .pack-header > .button {
      align-self: flex-start;
    }
  }
</style>
