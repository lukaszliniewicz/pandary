<script lang="ts">
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import Archive from "@lucide/svelte/icons/archive";
  import ArchiveRestore from "@lucide/svelte/icons/archive-restore";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import Save from "@lucide/svelte/icons/save";
  import X from "@lucide/svelte/icons/x";
  import { onDestroy, onMount, tick } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import { newUuid } from "$lib/browserCrypto";
  import CategoryFieldSettings from "$lib/components/settings/CategoryFieldSettings.svelte";
  import CategoryPackSettings from "$lib/components/settings/CategoryPackSettings.svelte";
  import {
    categoryTreeOrder,
    categoryTreeRows,
    reconcileCategoryExpansion,
    selectableCategoryParents,
  } from "$lib/categoryTree";
  import type { Category } from "$lib/api/types";
  import { authState } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import { t } from "$lib/i18n";
  import { categoryName } from "$lib/i18n/builtInNames";

  const GOVERNANCE_LABELS: Record<string, string> = {
    governed: t("governed"),
    provisional: t("provisional"),
    legacy: t("legacy"),
  };
  const governanceLabel = (state: string) => GOVERNANCE_LABELS[state] ?? state;
  const pathLabel = (parts: readonly string[]) =>
    parts.map(categoryName).join(" / ");

  type CategoryDraft = {
    stableKey: string;
    displayName: string;
    parentId: string;
    /** A number input binds a number, or null while it is empty. */
    sortOrder: number | null;
  };

  let categories: Category[] = $state([]);
  let loading = $state(true);
  let loaded = $state(false);
  let loadError = $state("");
  let saving = $state(false);
  let actionId = $state<string | null>(null);
  let editing: Category | null = $state(null);
  let fieldsCategory = $state<Category | null>(null);
  let fieldsTrigger: HTMLElement | null = null;
  let categorySection = $state<HTMLElement>();
  function closeFields(): void {
    const categoryId = fieldsCategory?.id;
    const identity = loadIdentity();
    fieldsCategory = null;
    void tick().then(() => {
      if (disposed || identity !== loadIdentity() || fieldsCategory) return;
      const currentTrigger = Array.from(
        categorySection?.querySelectorAll<HTMLButtonElement>(
          "[data-category-properties]",
        ) ?? [],
      ).find((button) => button.dataset.categoryProperties === categoryId);
      (currentTrigger ?? fieldsTrigger)?.focus();
    });
  }
  let editorOpen = $state(false);
  let draft: CategoryDraft = $state(emptyDraft());
  let expandedIds = $state<string[]>([]);
  let expansionInitialized = false;
  let disposed = false;
  let loadRequest = 0;

  const canManage = $derived(
    $authState.status === "authenticated" &&
      ($authState.session.role === "owner" ||
        $authState.session.role === "admin"),
  );

  const orderedCategories = $derived(categoryTreeOrder(categories));
  const visibleCategories = $derived(
    categoryTreeRows(categories, new Set(expandedIds)),
  );
  // Reserve the expand arrows' column only when something can be expanded.
  const hierarchical = $derived(
    categories.some((category) =>
      categories.some((other) => other.id === category.parent_id),
    ),
  );
  const selectableParents = $derived.by(() =>
    selectableCategoryParents(categories, editing?.id ?? null),
  );

  onMount(() => void load());
  onDestroy(() => {
    disposed = true;
    loadRequest += 1;
  });

  function loadIdentity(): string {
    const state = $authState;
    if (state.status !== "authenticated") return state.status;
    const session = state.session;
    return JSON.stringify([
      session.account_id,
      session.workspace_id,
      session.session_id,
      session.device_id,
      session.role,
    ]);
  }

  function emptyDraft(): CategoryDraft {
    return { stableKey: "", displayName: "", parentId: "", sortOrder: null };
  }

  function reconcileExpansion(
    values: Category[],
    revealId: string | null = null,
  ): void {
    expandedIds = reconcileCategoryExpansion(
      values,
      expandedIds,
      !expansionInitialized,
      revealId,
    );
    expansionInitialized = true;
  }

  async function load(
    revealId: string | null = null,
    propagateError = false,
  ): Promise<void> {
    if (disposed) return;
    const request = ++loadRequest;
    const identity = loadIdentity();
    const current = () =>
      !disposed && request === loadRequest && identity === loadIdentity();
    loading = true;
    try {
      const nextCategories = await api<Category[]>(
        "/metadata/categories?include_archived=true",
      );
      if (!current()) return;
      categories = nextCategories;
      loaded = true;
      loadError = "";
      reconcileExpansion(nextCategories, revealId);
    } catch (error) {
      if (!current()) return;
      loadError = failureReason(error);
      if (propagateError) throw error;
    } finally {
      if (current()) loading = false;
    }
  }

  function openEditor(category: Category | null = null): void {
    editing = category;
    draft = category
      ? {
          stableKey: category.stable_key,
          displayName: category.display_name,
          parentId: category.parent_id ?? "",
          sortOrder: category.sort_order,
        }
      : emptyDraft();
    editorOpen = true;
  }

  function dismissEditor(): void {
    editorOpen = false;
    editing = null;
  }

  function closeEditor(): void {
    if (!saving) {
      dismissEditor();
    }
  }

  function toggleExpanded(categoryId: string): void {
    let nextExpanded: string[];
    if (expandedIds.includes(categoryId)) {
      nextExpanded = expandedIds.filter((id) => id !== categoryId);
    } else {
      nextExpanded = [...expandedIds, categoryId];
    }
    expandedIds = nextExpanded;
  }

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!canManage || saving) return;
    const displayName = draft.displayName.trim();
    const stableKey = draft.stableKey.trim();
    if (!displayName || (!editing && !stableKey)) return;
    const operationId = newUuid();
    saving = true;
    try {
      const saved = editing
        ? await api<Category>(`/metadata/categories/${editing.id}`, {
            method: "PATCH",
            headers: { "Idempotency-Key": operationId },
            json: {
              expected_revision: editing.revision,
              display_name: displayName,
              parent_id: draft.parentId || null,
              sort_order: draft.sortOrder,
              operation_id: operationId,
            },
          })
        : await api<Category>("/metadata/categories", {
            method: "POST",
            headers: { "Idempotency-Key": operationId },
            json: {
              stable_key: stableKey,
              display_name: displayName,
              parent_id: draft.parentId || null,
              sort_order: draft.sortOrder,
              operation_id: operationId,
            },
          });
      categories = editing
        ? categories.map((category) =>
            category.id === saved.id ? saved : category,
          )
        : [...categories, saved];
      // A parent rename or move changes every descendant's canonical path.
      // Reload the authoritative tree rather than leaving mixed old/new paths.
      await load(saved.id);
      notify(
        editing ? t("Category updated.") : t("Category created."),
        "positive",
      );
      dismissEditor();
    } catch (error) {
      await handleMutationError(error);
    } finally {
      saving = false;
    }
  }

  async function changeLifecycle(category: Category): Promise<void> {
    if (!canManage || actionId) return;
    const action = category.archived_at ? "restore" : "archive";
    const path = pathLabel(category.full_path);
    if (
      !window.confirm(
        action === "archive"
          ? t("Archive {path}?", { path })
          : t("Restore {path}?", { path }),
      )
    )
      return;
    const operationId = newUuid();
    actionId = category.id;
    try {
      await api<Category>(`/metadata/categories/${category.id}/${action}`, {
        method: "POST",
        headers: { "Idempotency-Key": operationId },
        json: {
          expected_revision: category.revision,
          operation_id: operationId,
        },
      });
      await load();
      notify(
        action === "archive"
          ? t("Category archived.")
          : t("Category restored."),
        "positive",
      );
    } catch (error) {
      await handleMutationError(error);
    } finally {
      actionId = null;
    }
  }

  async function handleMutationError(error: unknown): Promise<void> {
    if (error instanceof ApiError && error.status === 409) {
      notify(
        t(
          "This Category changed elsewhere. The latest tree was reloaded; review it before trying again.",
        ),
        "warning",
      );
      await load();
      return;
    }
    notify(
      error instanceof Error ? error.message : t("Could not save Category"),
      "danger",
    );
  }
</script>

<section class="card category-manager" bind:this={categorySection}>
  <header class="category-header">
    <div>
      <h2>{t("Categories")}</h2>
      <p class="muted small-copy">
        {t(
          "A shared, server-governed hierarchy used for classification and search. Existing records keep legacy Categories readable.",
        )}
      </p>
    </div>
    {#if canManage}<button
        class="button primary"
        type="button"
        onclick={() => openEditor()}><Plus size={16} /> {t("Add")}</button
      >{/if}
  </header>

  {#if !canManage}<p class="category-readonly" role="status">
      {t(
        "You can read Categories, but only workspace owners and admins can change them.",
      )}
    </p>{/if}
  {#if loadError}
    <LoadError
      message={t("Could not load Categories.")}
      reason={loadError}
      stale={loaded}
      retrying={loading}
      onretry={() => void load()}
    />
  {/if}
  {#if !loaded}
    {#if loading}
      <div class="empty-row">
        <LoaderCircle class="spin" size={20} />
        {t("Loading Categories…")}
      </div>
    {/if}
  {:else if orderedCategories.length === 0}
    <div class="empty-row">{t("No Categories have been defined yet.")}</div>
  {:else}
    <!-- A list rather than a tree widget: every row carries its own buttons,
         and the expand buttons already say what is open. -->
    <ul class="category-list" aria-label={t("Category hierarchy")}>
      {#each visibleCategories as row (row.category.id)}
        {@const category = row.category}
        <li
          class:archived={Boolean(category.archived_at)}
          class:legacy={category.governance_state !== "governed"}
          class="category-row"
          style={`--depth: ${row.depth}`}
        >
          <div class="category-main" class:hierarchical>
            {#if hierarchical}{#if row.hasChildren}<button
                  class:expanded={expandedIds.includes(category.id)}
                  class="category-toggle"
                  type="button"
                  aria-label={expandedIds.includes(category.id)
                    ? t("Collapse {name}", {
                        name: categoryName(category.display_name),
                      })
                    : t("Expand {name}", {
                        name: categoryName(category.display_name),
                      })}
                  aria-expanded={expandedIds.includes(category.id)}
                  onclick={() => toggleExpanded(category.id)}
                  ><ChevronRight size={14} /></button
                >{:else}<span class="category-toggle-spacer" aria-hidden="true"
                ></span>{/if}{/if}
            <strong title={pathLabel(category.full_path)}
              >{categoryName(category.display_name)}</strong
            >{#if category.full_path.length > 1}<span class="visually-hidden"
                >{t(", in {path}", {
                  path: pathLabel(category.full_path.slice(0, -1)),
                })}</span
              >{/if}
            <small
              >{category.stable_key} ·
              {t("revision {revision}", { revision: category.revision })} ·
              {governanceLabel(
                category.governance_state,
              )}{#if category.archived_at}
                · {t("archived")}{/if}</small
            >
          </div>
          {#if canManage && category.governance_state === "governed"}<div
              class="category-actions"
            >
              <button
                class="button small"
                type="button"
                onclick={() => openEditor(category)}
                ><Pencil size={14} /> {t("Edit")}</button
              ><button
                class="button small"
                type="button"
                data-category-properties={category.id}
                disabled={Boolean(category.archived_at)}
                onclick={(event) => {
                  fieldsTrigger = event.currentTarget;
                  fieldsCategory = category;
                }}>{t("Properties")}</button
              ><button
                class="button small ghost"
                type="button"
                disabled={actionId === category.id}
                onclick={() => void changeLifecycle(category)}
                >{#if actionId === category.id}<LoaderCircle
                    class="spin"
                    size={14}
                  />{:else if category.archived_at}<ArchiveRestore
                    size={14}
                  />{:else}<Archive size={14} />{/if}
                {category.archived_at ? t("Restore") : t("Archive")}</button
              >
            </div>{/if}
        </li>
      {/each}
    </ul>
  {/if}
</section>

<CategoryPackSettings onCategoriesChanged={() => load(null, true)} />
{#if fieldsCategory && canManage}
  {#key fieldsCategory.id}<CategoryFieldSettings
      category={fieldsCategory}
      onclose={closeFields}
      onchanged={() => load(null, true)}
    />{/key}
{/if}

{#if editorOpen}
  <Dialog
    labelledby="category-editor-title"
    describedby="category-editor-description"
    busy={saving}
    onclose={closeEditor}
  >
    <div class="modal card category-editor">
      <header class="card-header">
        <div>
          <p class="eyebrow">{t("Category governance")}</p>
          <h2 id="category-editor-title">
            {editing ? t("Edit Category") : t("Add Category")}
          </h2>
          <p id="category-editor-description" class="muted small-copy">
            {t(
              "Stable keys are created once. Rename, reparent, and ordering changes are revisioned.",
            )}
          </p>
        </div>
        <button
          class="icon-button"
          type="button"
          aria-label={t("Close Category editor")}
          data-autofocus
          onclick={closeEditor}><X size={18} /></button
        >
      </header>
      <form class="category-form" onsubmit={save}>
        <label class="field"
          ><span>{t("Display name")}</span><input
            class="input"
            maxlength="240"
            required
            bind:value={draft.displayName}
          /></label
        >
        <label class="field"
          ><span>{t("Stable key")}</span><input
            class="input"
            maxlength="160"
            required
            disabled={editing !== null}
            bind:value={draft.stableKey}
          /></label
        >
        <label class="field"
          ><span>{t("Parent Category")}</span><select
            class="select"
            bind:value={draft.parentId}
            ><option value="">{t("Top level")}</option
            >{#each selectableParents as parent (parent.id)}<option
                value={parent.id}>{pathLabel(parent.full_path)}</option
              >{/each}</select
          ></label
        >
        <label class="field"
          ><span>{t("Order among siblings")}</span><input
            class="input"
            type="number"
            min="0"
            step="1"
            bind:value={draft.sortOrder}
            placeholder={t("Automatic")}
          /></label
        >
        <div class="edit-actions">
          <button class="button ghost" type="button" onclick={closeEditor}
            >{t("Cancel")}</button
          ><button class="button primary" type="submit" disabled={saving}
            >{#if saving}<LoaderCircle class="spin" size={16} />{:else}<Save
                size={16}
              />{/if}
            {editing ? t("Save Category") : t("Create Category")}</button
          >
        </div>
      </form>
    </div>
  </Dialog>
{/if}

<style>
  .category-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    padding: 1rem;
    border-bottom: 1px solid var(--line);
  }
  .category-header h2 {
    margin: 0 0 0.25rem;
  }
  .category-readonly {
    margin: 0.8rem 1rem 0;
    color: var(--muted);
    font-size: 0.8rem;
  }
  .category-list {
    display: grid;
    margin: 0;
    padding: 0;
    list-style: none;
  }
  .category-row {
    --indent: 1.35rem;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    padding: 0.8rem 1rem 0.8rem calc(1rem + var(--depth) * var(--indent));
    border-bottom: 1px solid var(--line);
  }
  .category-row.archived,
  .category-row.legacy {
    opacity: 0.72;
  }
  .category-main {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-items: center;
    column-gap: 0.4rem;
    min-width: 0;
  }
  /* With any nesting, every row keeps the arrow's column, so names and
     their details line up at each depth. A flat list has no such column. */
  .category-main.hierarchical {
    grid-template-columns: 1.55rem minmax(0, 1fr);
  }
  .category-main > strong,
  .category-main > small {
    grid-column: -2;
    min-width: 0;
  }
  .category-main > strong {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .category-toggle,
  .category-toggle-spacer {
    display: inline-grid;
    width: 1.55rem;
    height: 1.55rem;
    flex: 0 0 1.55rem;
    place-items: center;
  }
  .category-toggle {
    padding: 0;
    border: 1px solid transparent;
    border-radius: 0.45rem;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .category-toggle:hover,
  .category-toggle:focus-visible {
    border-color: var(--line);
    background: var(--raised);
    color: var(--ink);
  }
  .category-toggle :global(svg) {
    transition: transform 120ms ease;
  }
  .category-toggle.expanded :global(svg) {
    transform: rotate(90deg);
  }
  .category-main small {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .category-actions {
    display: flex;
    flex: 0 0 auto;
    gap: 0.4rem;
  }
  .category-form {
    display: grid;
    gap: 0.8rem;
    padding: 1rem;
  }
  .category-form .field {
    display: grid;
    gap: 0.35rem;
  }
  .category-editor {
    width: min(100%, 38rem);
    max-height: calc(100dvh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  @media (max-width: 680px) {
    .category-header,
    .category-row {
      align-items: stretch;
      flex-direction: column;
    }
    .category-row {
      padding-left: calc(1rem + var(--depth) * 0.7rem);
    }
    .category-actions {
      flex-wrap: wrap;
    }
  }
</style>
