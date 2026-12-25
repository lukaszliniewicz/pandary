<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import Archive from "@lucide/svelte/icons/archive";
  import ArchiveRestore from "@lucide/svelte/icons/archive-restore";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import { onDestroy } from "svelte";
  import { api, ApiError } from "$lib/api/client";
  import type { AttributeDefinition, NodeKind } from "$lib/api/types";
  import { notify } from "$lib/stores/toasts";
  import { authState } from "$lib/stores/auth";
  import { sessionIdentity } from "$lib/sessionScope";
  import {
    editablePropertyValueTypes as valueTypes,
    groupAttributeDefinitions,
    propertyDraftFor,
    propertyWriteRequest,
    type PropertyDraft,
  } from "$lib/attributeDefinitions";
  import { t, tc } from "$lib/i18n";
  import { kindName, propertyName } from "$lib/i18n/builtInNames";

  const VALUE_TYPE_LABELS: Record<string, string> = {
    text: t("text"),
    number: t("number"),
    boolean: t("boolean"),
    enum: t("enum"),
    date: t("date"),
    identifier: t("identifier"),
    taxon: t("taxon"),
    interval: t("interval"),
    measurement: t("measurement"),
    json: t("json"),
  };
  const valueTypeLabel = (valueType: string) =>
    VALUE_TYPE_LABELS[valueType] ?? valueType;

  let definitions: AttributeDefinition[] = $state([]);
  let kinds: NodeKind[] = $state([]);
  let loading = $state(true);
  let editorOpen = $state(false);
  let saving = $state(false);
  let actionId: string | null = $state(null);
  let editing: AttributeDefinition | null = $state(null);
  let draft: PropertyDraft = $state(propertyDraftFor(null));
  let listError = $state("");
  let writeError = $state("");
  let refreshError = $state("");
  let needsReview = $state(false);
  let reviewed = $state(false);
  let identity = $state<string | null>(null);
  let generation = 0;
  let readRequest = 0;
  let loadedIdentity: string | null = null;
  let disposed = false;
  const canManage = $derived(
    $authState.status === "authenticated" &&
      ["owner", "admin"].includes($authState.session.role),
  );
  const writeBusy = $derived(saving || actionId !== null);
  const blocked = $derived(
    writeBusy || loading || needsReview || Boolean(refreshError || listError),
  );
  const groupedDefinitions = $derived(groupAttributeDefinitions(definitions));

  const unsubscribeAuth = authState.subscribe((state) => {
    const next = sessionIdentity(state);
    if (next === identity) return;
    identity = next;
    generation += 1;
    readRequest += 1;
    loadedIdentity = null;
    definitions = [];
    kinds = [];
    clearEditor();
    saving = false;
    actionId = null;
    loading = false;
    listError = "";
    writeError = "";
    refreshError = "";
    needsReview = false;
    reviewed = false;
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
  function clearEditor(): void {
    editorOpen = false;
    editing = null;
    draft = propertyDraftFor(null);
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
    if (needsReview) reviewed = false;
    try {
      const [loadedDefinitions, loadedKinds] = await Promise.all([
        api<AttributeDefinition[]>("/metadata/attribute-definitions/manage"),
        api<NodeKind[]>("/nodes/kinds"),
      ]);
      if (!ownsRead()) return false;
      definitions = loadedDefinitions;
      kinds = loadedKinds;
      refreshError = "";
      if (needsReview) reviewed = true;
      return true;
    } catch (error) {
      if (ownsRead())
        listError =
          error instanceof Error
            ? error.message
            : t("Could not load properties");
      return false;
    } finally {
      if (ownsRead()) loading = false;
    }
  }
  async function refreshProperties(): Promise<void> {
    if (writeBusy || loading || disposed || !canManage) return;
    await load();
  }
  function finishReview(): void {
    if (
      writeBusy ||
      loading ||
      editorOpen ||
      !canManage ||
      disposed ||
      !needsReview ||
      !reviewed ||
      listError
    )
      return;
    needsReview = false;
    reviewed = false;
    writeError = "";
  }
  function openEditor(definition: AttributeDefinition | null = null): void {
    if (blocked || editorOpen || !canManage || disposed) return;
    editing = definition;
    draft = propertyDraftFor(definition);
    writeError = "";
    editorOpen = true;
  }
  function closeEditor(): void {
    if (writeBusy) return;
    dismissEditor();
    if (!needsReview) writeError = "";
  }
  function dismissEditor(): void {
    clearEditor();
  }
  function toggleKind(key: string, checked: boolean): void {
    if (blocked || !editorOpen) return;
    draft.kindKeys = checked
      ? Array.from(new Set([...draft.kindKeys, key]))
      : draft.kindKeys.filter((candidate) => candidate !== key);
  }
  function recordWriteFailure(error: unknown, fallback: string): void {
    const status = error instanceof ApiError ? error.status : null;
    if (status === 409) {
      needsReview = true;
      reviewed = false;
      writeError = t(
        "The property state changed. Refresh properties, close the editor if it is open, and review the current revisions before starting another operation.",
      );
    } else if (
      status !== null &&
      status >= 400 &&
      status < 500 &&
      status !== 408
    ) {
      writeError = error instanceof Error ? error.message : fallback;
    } else {
      needsReview = true;
      reviewed = false;
      writeError = t(
        "Could not confirm the property change. It may already have been applied. Refresh properties, close the editor if it is open, and review the current revisions before starting another operation.",
      );
    }
  }
  async function refreshAfterWrite(
    message: string,
    expectedGeneration: number,
    expectedIdentity: string | null,
  ): Promise<void> {
    const refreshed = await load();
    if (!refreshed && current(expectedGeneration, expectedIdentity))
      refreshError = `${message} ${t(
        "The property list could not be refreshed. Use Refresh properties to load it.",
      )}`;
  }
  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (blocked || !editorOpen || !canManage || disposed) return;
    if (draft.kindKeys.length === 0) {
      notify(t("Choose at least one archetype."), "danger");
      return;
    }
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const request = propertyWriteRequest(draft, editing);
    saving = true;
    writeError = "";
    try {
      const saved = await api<AttributeDefinition>(request.path, {
        method: "POST",
        json: request.json,
      });
      if (!current(expectedGeneration, expectedIdentity)) return;
      dismissEditor();
      const message =
        saved.revision === 1
          ? t("{name} created.", { name: propertyName(saved.display_name) })
          : t("{name} saved as a new revision.", {
              name: propertyName(saved.display_name),
            });
      notify(message, "positive");
      await refreshAfterWrite(message, expectedGeneration, expectedIdentity);
    } catch (error) {
      if (current(expectedGeneration, expectedIdentity))
        recordWriteFailure(error, t("Could not save property"));
    } finally {
      if (current(expectedGeneration, expectedIdentity)) saving = false;
    }
  }
  async function changeLifecycle(
    definition: AttributeDefinition,
  ): Promise<void> {
    if (blocked || editorOpen || !canManage || disposed) return;
    const expectedGeneration = generation;
    const expectedIdentity = identity;
    const action = definition.retired_at ? "restore" : "retire";
    const warning = definition.retired_at
      ? t(
          "Restore {name} revision {revision}? Any active revision of this property will be retired.",
          {
            name: propertyName(definition.display_name),
            revision: definition.revision,
          },
        )
      : t(
          "Retire {name}? Existing values stay on records, but new values will no longer be offered.",
          { name: propertyName(definition.display_name) },
        );
    if (
      !window.confirm(warning) ||
      !current(expectedGeneration, expectedIdentity) ||
      blocked
    )
      return;
    const path = `/metadata/attribute-definitions/${definition.id}/${action}`;
    const payload = { expected_revision: definition.revision };
    actionId = definition.id;
    writeError = "";
    try {
      await api<AttributeDefinition>(path, { method: "POST", json: payload });
      if (!current(expectedGeneration, expectedIdentity)) return;
      const message =
        action === "restore"
          ? t("{name} restored.", {
              name: propertyName(definition.display_name),
            })
          : t("{name} retired.", {
              name: propertyName(definition.display_name),
            });
      notify(message, "positive");
      await refreshAfterWrite(message, expectedGeneration, expectedIdentity);
    } catch (error) {
      if (current(expectedGeneration, expectedIdentity))
        recordWriteFailure(
          error,
          action === "restore"
            ? t("Could not restore property")
            : t("Could not retire property"),
        );
    } finally {
      if (current(expectedGeneration, expectedIdentity)) actionId = null;
    }
  }
  function kindNames(keys: string[]): string {
    return keys
      .map((key) => {
        const kind = kinds.find((candidate) => candidate.key === key);
        return kind ? kindName(kind.display_name) : key;
      })
      .join(", ");
  }
  function propertySummary(definition: AttributeDefinition): string {
    const applicableKindKeys =
      kindNames(definition.applicable_kind_keys) || t("No active archetypes");
    const revision = definition.revision;
    if (definition.searchable && definition.facetable)
      return t("{kinds} · revision {revision} · searchable · filterable", {
        kinds: applicableKindKeys,
        revision,
      });
    if (definition.searchable)
      return t("{kinds} · revision {revision} · searchable", {
        kinds: applicableKindKeys,
        revision,
      });
    if (definition.facetable)
      return t("{kinds} · revision {revision} · not searched · filterable", {
        kinds: applicableKindKeys,
        revision,
      });
    return t("{kinds} · revision {revision} · not searched", {
      kinds: applicableKindKeys,
      revision,
    });
  }
</script>

{#snippet recovery()}
  {#if writeError || refreshError || listError}
    <div class="card" style="padding: 1rem; margin-bottom: 1rem" role="status">
      {#if writeError}<p>{writeError}</p>{/if}
      {#if refreshError}<p>{refreshError}</p>{/if}
      {#if listError}<p>{listError}</p>{/if}
      {#if needsReview || refreshError || listError}
        <button
          class="button small"
          type="button"
          disabled={writeBusy || loading}
          onclick={() => void refreshProperties()}
          >{t("Refresh properties")}</button
        >
      {/if}
      {#if needsReview && reviewed && !editorOpen}
        <p class="muted small-copy">
          {t(
            "The current property history is loaded. Review it before choosing a fresh operation. This does not confirm the earlier request.",
          )}
        </p>
        <button
          class="button small"
          type="button"
          disabled={writeBusy || loading || Boolean(listError)}
          onclick={finishReview}>{t("Finish review")}</button
        >
      {/if}
    </div>
  {/if}
{/snippet}

{#if !canManage}
  <p class="muted">
    {t(
      "Property management is available to workspace owners and administrators.",
    )}
  </p>
{:else}
  {#if !editorOpen}{@render recovery()}{/if}
  <section class="card property-manager">
    <header class="property-header">
      <div>
        <h2>{t("Searchable properties")}</h2>
        <p class="muted small-copy">
          {t(
            "Define the facts that belong to each archetype. Changes create a new revision, so existing catalogue history keeps its meaning.",
          )}
        </p>
      </div>
      <button
        class="button primary"
        type="button"
        disabled={blocked || editorOpen}
        onclick={() => openEditor()}
      >
        <Plus size={16} />
        {t("Add property")}
      </button>
    </header>

    {#if loading}
      <div class="empty-row">
        <LoaderCircle class="spin" size={20} />
        {t("Loading properties…")}
      </div>
    {:else if groupedDefinitions.length === 0}
      <div class="empty-row">{t("No property definitions yet.")}</div>
    {:else}
      <div class="property-list">
        {#each groupedDefinitions as group (group.key)}
          {@const current = group.active ?? group.revisions[0]}
          <article class="property-row">
            <div class="property-main">
              <div class="property-title">
                <strong>{propertyName(current.display_name)}</strong>
                <span class="badge">{valueTypeLabel(current.value_type)}</span>
                <span class:positive={group.active} class="badge">
                  {group.active
                    ? tc("property", "active")
                    : tc("property", "retired")}
                </span>
                {#if current.is_system}<span class="badge">{t("built in")}</span
                  >{/if}
              </div>
              <code>{group.key}</code>
              <p class="muted small-copy">
                {propertySummary(current)}
              </p>
            </div>
            <div class="property-actions">
              {#if group.active}
                <button
                  class="button"
                  type="button"
                  disabled={blocked || editorOpen}
                  onclick={() => openEditor(current)}
                >
                  <Pencil size={15} />
                  {t("Edit as successor")}
                </button>
                <button
                  aria-label={t("Retire {name}", {
                    name: propertyName(current.display_name),
                  })}
                  class="button ghost"
                  disabled={blocked || editorOpen}
                  type="button"
                  onclick={() => void changeLifecycle(current)}
                >
                  {#if actionId === current.id}<LoaderCircle
                      class="spin"
                      size={15}
                    />{:else}<Archive size={15} />{/if}
                  {t("Retire")}
                </button>
              {/if}
            </div>
            {#if group.revisions.length > 1 || !group.active}
              <details class="revision-history">
                <summary
                  ><ChevronDown size={15} /> {t("Revision history")}</summary
                >
                <div class="revision-list">
                  {#each group.revisions as revision (revision.id)}
                    <div class="revision-row">
                      <span>
                        {revision.retired_at
                          ? t("r{revision} · {name} · retired", {
                              revision: revision.revision,
                              name: propertyName(revision.display_name),
                            })
                          : t("r{revision} · {name} · active", {
                              revision: revision.revision,
                              name: propertyName(revision.display_name),
                            })}
                      </span>
                      {#if revision.retired_at}
                        <button
                          class="button ghost compact"
                          disabled={blocked || editorOpen}
                          type="button"
                          onclick={() => void changeLifecycle(revision)}
                        >
                          {#if actionId === revision.id}<LoaderCircle
                              class="spin"
                              size={14}
                            />{:else}<ArchiveRestore size={14} />{/if}
                          {t("Restore this revision")}
                        </button>
                      {/if}
                    </div>
                  {/each}
                </div>
              </details>
            {/if}
          </article>
        {/each}
      </div>
    {/if}
  </section>

  {#if editorOpen}
    <Dialog
      labelledby="property-editor-title"
      busy={writeBusy}
      onclose={closeEditor}
    >
      <div class="modal card property-editor">
        <header>
          <p class="eyebrow">{t("Property definition")}</p>
          <h2 id="property-editor-title">
            {editing
              ? t("Create successor to r{revision}", {
                  revision: editing.revision,
                })
              : t("Add a property")}
          </h2>
          <p class="muted small-copy">
            {t(
              "The canonical key and value type stay fixed after creation. Editing creates a traceable successor instead of rewriting history.",
            )}
          </p>
        </header>
        {@render recovery()}
        <form class="modal-form" onsubmit={save}>
          <div class="form-grid">
            <label>
              {t("Display name")}
              <input
                disabled={blocked}
                id="property-display-name"
                maxlength="240"
                required
                bind:value={draft.displayName}
              />
            </label>
            <label>
              {t("Canonical key")}
              <input
                disabled={editing !== null || blocked}
                maxlength="160"
                pattern="[a-z0-9][a-z0-9_\-]*"
                required
                bind:value={draft.stableKey}
              />
            </label>
            <label>
              {t("Value type")}
              <select
                class="select"
                disabled={editing !== null || blocked}
                bind:value={draft.valueType}
              >
                {#if editing && !valueTypes.some((entry) => entry.value === draft.valueType)}
                  <option value={draft.valueType}
                    >{t("{valueType} (built in)", {
                      valueType: valueTypeLabel(draft.valueType),
                    })}</option
                  >
                {/if}
                {#each valueTypes as valueType (valueType.value)}
                  <option value={valueType.value}>{valueType.label}</option>
                {/each}
              </select>
            </label>
            <label>
              {t("Display priority")}
              <input
                disabled={blocked}
                max="1000"
                min="-1000"
                required
                type="number"
                bind:value={draft.displayPriority}
              />
            </label>
          </div>

          {#if draft.valueType === "enum"}
            <label>
              {t("Choices — one per line")}
              <textarea
                disabled={blocked}
                aria-label={t("Property choices")}
                maxlength="16100"
                required
                rows="5"
                bind:value={draft.enumOptions}></textarea>
            </label>
          {:else if draft.valueType === "number"}
            <div class="form-grid">
              <label
                >{t("Minimum")}
                <input
                  disabled={blocked}
                  type="number"
                  step="any"
                  bind:value={draft.minimum}
                /></label
              >
              <label
                >{t("Maximum")}
                <input
                  disabled={blocked}
                  type="number"
                  step="any"
                  bind:value={draft.maximum}
                /></label
              >
            </div>
            <label class="check-row">
              <input
                disabled={blocked}
                type="checkbox"
                bind:checked={draft.integer}
              />
              {t("Whole numbers only")}
            </label>
            <div class="form-grid">
              <label
                >{t("Allowed units")}
                <small>{t("one per line, optional")}</small>
                <textarea
                  disabled={blocked}
                  rows="3"
                  bind:value={draft.units}
                  placeholder="GB\nTB"></textarea>
              </label>
              <label
                >{t("Default unit")}
                <input
                  disabled={blocked}
                  maxlength="40"
                  bind:value={draft.defaultUnit}
                  placeholder="GB"
                />
              </label>
            </div>
          {/if}

          <fieldset>
            <legend>{t("Available for archetypes")}</legend>
            <div class="kind-grid">
              {#each kinds as kind (kind.id)}
                <label class="check-row">
                  <input
                    disabled={blocked}
                    type="checkbox"
                    checked={draft.kindKeys.includes(kind.key)}
                    onchange={(event) =>
                      toggleKind(kind.key, event.currentTarget.checked)}
                  />
                  {kindName(kind.display_name)}
                </label>
              {/each}
            </div>
          </fieldset>

          <div class="form-grid">
            <label class="check-row">
              <input
                disabled={blocked}
                type="checkbox"
                bind:checked={draft.searchable}
              />
              {t("Include in text search")}
            </label>
            <label class="check-row">
              <input
                disabled={blocked}
                type="checkbox"
                bind:checked={draft.facetable}
              />
              {t("Offer as a catalogue filter")}
            </label>
            <label>
              {t("Search weight")}
              <input
                disabled={blocked}
                max="10"
                min="0"
                required
                step="0.001"
                type="number"
                bind:value={draft.searchWeight}
              />
            </label>
          </div>

          <p class="muted">
            {t(
              "Catalogue filters support text, identifiers, choices, numbers, dates and yes/no properties. Enable “Offer as a catalogue filter” to include this property in the filter picker.",
            )}
          </p>
          <div class="modal-actions">
            <button
              class="button ghost"
              type="button"
              disabled={writeBusy}
              onclick={closeEditor}
            >
              {needsReview ? t("Close and review properties") : t("Cancel")}
            </button>
            <button class="button primary" disabled={blocked} type="submit">
              {#if saving}<LoaderCircle class="spin" size={16} />{/if}
              {editing ? t("Create successor") : t("Create property")}
            </button>
          </div>
        </form>
      </div>
    </Dialog>
  {/if}
{/if}

<style>
  .property-manager {
    overflow: hidden;
  }
  .property-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    padding: 1.35rem;
    border-bottom: 1px solid var(--line);
  }
  .property-header h2,
  .property-editor h2 {
    margin: 0;
  }
  .property-header p,
  .property-editor p {
    margin: 0.35rem 0 0;
  }
  .property-list {
    display: grid;
  }
  .property-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 0.85rem 1rem;
    padding: 1.1rem 1.35rem;
    border-bottom: 1px solid var(--line);
  }
  .property-row:last-child {
    border-bottom: 0;
  }
  .property-main {
    min-width: 0;
  }
  .property-title {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.45rem;
  }
  .property-main code {
    display: inline-block;
    margin-top: 0.35rem;
    color: var(--muted);
  }
  .property-main p {
    margin: 0.35rem 0 0;
  }
  .property-actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.45rem;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    border: 1px solid var(--line);
    border-radius: 999px;
    padding: 0.16rem 0.45rem;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .badge.positive {
    border-color: color-mix(in srgb, var(--positive) 35%, var(--line));
    color: var(--positive);
  }
  .revision-history {
    grid-column: 1 / -1;
    border-top: 1px dashed var(--line);
    padding-top: 0.7rem;
  }
  .revision-history summary {
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
    cursor: pointer;
    color: var(--muted);
    font-size: 0.85rem;
  }
  .revision-list {
    display: grid;
    gap: 0.45rem;
    margin-top: 0.6rem;
  }
  .revision-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    border-radius: 0.65rem;
    background: var(--raised);
    padding: 0.55rem 0.7rem;
    font-size: 0.85rem;
  }
  .empty-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 0.55rem;
    min-height: 9rem;
    color: var(--muted);
  }
  .property-editor {
    width: min(760px, 100%);
    max-height: calc(100dvh - 2rem);
    overflow: auto;
    padding: 1.35rem;
  }
  .modal-form {
    display: grid;
    gap: 1rem;
    margin-top: 1rem;
  }
  .form-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.8rem;
  }
  label {
    display: grid;
    gap: 0.4rem;
    font-size: 0.85rem;
    font-weight: 650;
  }
  fieldset {
    margin: 0;
    border: 1px solid var(--line);
    border-radius: 0.8rem;
    padding: 0.85rem;
  }
  legend {
    padding: 0 0.35rem;
    color: var(--muted);
    font-size: 0.8rem;
    font-weight: 700;
  }
  .kind-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.65rem;
  }
  .check-row {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    font-weight: 550;
  }
  .modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.55rem;
    padding-top: 0.25rem;
  }
  .button.compact {
    min-height: 2rem;
    padding: 0.35rem 0.55rem;
    font-size: 0.78rem;
  }
  @media (max-width: 720px) {
    .property-header,
    .property-row {
      grid-template-columns: 1fr;
    }
    .property-header {
      flex-direction: column;
    }
    .property-actions {
      justify-content: flex-start;
    }
    .form-grid,
    .kind-grid {
      grid-template-columns: 1fr;
    }
    .revision-row {
      align-items: flex-start;
      flex-direction: column;
    }
  }
</style>
