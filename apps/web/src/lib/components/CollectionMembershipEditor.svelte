<script lang="ts">
  import Archive from "@lucide/svelte/icons/archive";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import Save from "@lucide/svelte/icons/save";
  import { onMount, untrack } from "svelte";

  import { api, ApiError } from "$lib/api/client";
  import { newUuid } from "$lib/browserCrypto";
  import type {
    Collection,
    NodeCollection,
    NodeCollectionsView,
    NodeDetail,
  } from "$lib/api/types";

  interface Props {
    nodeId: string;
    membershipVersion?: number;
    acceptedCollections?: NodeCollection[];
    onupdated?: (view: NodeCollectionsView) => void | Promise<void>;
    onserverrefresh?: (detail: NodeDetail) => void | Promise<void>;
  }

  import {
    activeIds,
    canonicalIds,
    selectableCollections,
  } from "$lib/collectionMembership";
  import { t } from "$lib/i18n";

  const {
    nodeId,
    membershipVersion = 1,
    acceptedCollections = [],
    onupdated,
    onserverrefresh,
  }: Props = $props();
  let available = $state<Collection[]>([]);
  let accepted = $state<NodeCollection[]>([]);
  let acceptedVersion = $state(1);
  let desiredIds = $state<string[]>([]);
  let loading = $state(true);
  let saving = $state(false);
  let loadError = $state("");
  let conflict = $state(false);
  let disposed = false;
  let scope = 0;
  let activeNodeId: string | null = null;
  let availableRequest = 0;
  let pending: { operationId: string; version: number; ids: string[] } | null =
    null;

  const archivedAccepted = $derived(
    accepted.filter((item) => Boolean(item.archived_at)),
  );
  const selectable = $derived(selectableCollections(available, accepted));
  const hasChanges = $derived(
    canonicalIds(desiredIds).join(",") !== activeIds(accepted).join(","),
  );
  const unavailableDesiredIds = $derived(
    desiredIds.filter((id) => !selectable.some((item) => item.id === id)),
  );

  $effect(() => {
    const id = nodeId;
    if (id === activeNodeId) return;
    activeNodeId = id;
    untrack(() => {
      scope++;
      pending = null;
      available = [];
      accepted = [...acceptedCollections];
      acceptedVersion = membershipVersion;
      desiredIds = activeIds(acceptedCollections);
      saving = false;
      conflict = false;
      void loadAvailable(id, scope);
    });
  });
  onMount(() => () => {
    disposed = true;
    scope++;
    availableRequest++;
  });

  function current(id: string, owner: number): boolean {
    return !disposed && nodeId === id && scope === owner;
  }

  async function loadAvailable(id = nodeId, owner = scope): Promise<boolean> {
    if (!current(id, owner)) return false;
    const request = ++availableRequest;
    loading = true;
    loadError = "";
    try {
      const result = await api<Collection[]>("/collections");
      if (!current(id, owner) || request !== availableRequest) return false;
      available = result;
      return true;
    } catch (error) {
      if (current(id, owner) && request === availableRequest)
        loadError =
          error instanceof Error
            ? error.message
            : t("Could not load collections");
      return false;
    } finally {
      if (current(id, owner) && request === availableRequest) loading = false;
    }
  }

  function isSelected(id: string): boolean {
    return desiredIds.includes(id);
  }
  function toggle(id: string, checked: boolean): void {
    if (saving) return;
    desiredIds = checked
      ? canonicalIds([...desiredIds, id])
      : desiredIds.filter((value) => value !== id);
    conflict = false;
  }
  function resetDraft(): void {
    if (saving) return;
    desiredIds = activeIds(accepted);
    conflict = false;
    pending = null;
  }
  function removeUnavailableDraftSelections(): void {
    if (saving) return;
    desiredIds = desiredIds.filter((id) =>
      selectable.some((item) => item.id === id),
    );
    conflict = false;
  }

  async function save(): Promise<void> {
    if (!hasChanges || saving || loading || disposed) return;
    const id = nodeId;
    const owner = scope;
    const ids = canonicalIds(desiredIds);
    if (
      !pending ||
      pending.version !== acceptedVersion ||
      pending.ids.join(",") !== ids.join(",")
    )
      pending = { operationId: newUuid(), version: acceptedVersion, ids };
    const intent = pending;
    saving = true;
    loadError = "";
    availableRequest++; // An older active-set read cannot publish across this write.
    let result: NodeCollectionsView;
    try {
      result = await api<NodeCollectionsView>(`/nodes/${id}/collections`, {
        method: "PUT",
        headers: { "Idempotency-Key": intent.operationId },
        json: {
          operation_id: intent.operationId,
          expected_membership_version: intent.version,
          collection_ids: intent.ids,
        },
      });
    } catch (error) {
      if (!current(id, owner)) return;
      if (
        error instanceof ApiError &&
        (error.status === 409 || error.status === 422)
      ) {
        pending = null;
        await refreshRejected(id, owner, error);
      } else {
        loadError =
          error instanceof Error
            ? error.message
            : t("Could not save collection membership");
      }
      if (current(id, owner)) saving = false;
      return;
    }
    if (!current(id, owner)) return;
    pending = null;
    accepted = [...result.collections, ...archivedAccepted];
    acceptedVersion = result.collection_membership_version;
    desiredIds = activeIds(result.collections);
    conflict = false;
    // Subscriber errors cannot turn a committed write into a mutation retry.
    try {
      await onupdated?.(result);
    } catch (error) {
      if (current(id, owner))
        loadError = t(
          "Collections saved, but the view could not update: {message}",
          {
            message:
              error instanceof Error ? error.message : t("unknown error"),
          },
        );
    } finally {
      if (current(id, owner)) saving = false;
    }
  }

  async function refreshRejected(
    id: string,
    owner: number,
    error: ApiError,
  ): Promise<void> {
    const isConflict = error.status === 409;
    try {
      const detail = await api<NodeDetail>(`/nodes/${id}`);
      if (!current(id, owner)) return;
      accepted = detail.collections ?? accepted;
      acceptedVersion = detail.collection_membership_version ?? acceptedVersion;
      const activeLoaded = await loadAvailable(id, owner);
      if (!current(id, owner)) return;
      conflict = isConflict;
      if (!isConflict)
        loadError = activeLoaded
          ? t(
              "{reason}. Active collections were refreshed; review the draft before retrying.",
              { reason: error.message },
            )
          : t(
              "{reason}. Active collections could not be refreshed; review the draft before retrying.",
              { reason: error.message },
            );
      await onserverrefresh?.(detail);
    } catch (refreshError) {
      if (!current(id, owner)) return;
      conflict = isConflict;
      loadError =
        refreshError instanceof Error
          ? t("{reason}. Could not refresh the changed record: {detail}", {
              reason: error.message,
              detail: refreshError.message,
            })
          : t(
              "{reason}. Could not refresh the changed record: unknown error.",
              { reason: error.message },
            );
    }
  }
</script>

<section
  class="collection-editor card"
  aria-labelledby="collection-editor-heading"
  aria-busy={loading || saving}
>
  <div class="card-header">
    <div>
      <p class="eyebrow">{t("Virtual grouping")}</p>
      <h2 id="collection-editor-heading">{t("Collections")}</h2>
      <p class="muted small-copy">
        {t(
          "Collections are independent of location. Changing them never moves the item between rooms, shelves, or containers.",
        )}
      </p>
    </div>
    <span class="status-pill"
      >{t("Membership version {acceptedVersion}", { acceptedVersion })}</span
    >
  </div>

  {#if loadError}
    <div class="collection-error" role="alert" aria-live="polite">
      <p>{loadError}</p>
      <button
        class="button small"
        type="button"
        disabled={saving || loading}
        onclick={() => void loadAvailable()}>{t("Try again")}</button
      >
    </div>
  {/if}

  {#if loading}
    <div class="collection-loading">
      <LoaderCircle class="spin" size={19} />
      {t("Loading active collections…")}
    </div>
  {:else}
    <div class="collection-editor-body">
      <fieldset class="collection-options" disabled={saving}>
        <legend>{t("Active collections")}</legend>
        {#if selectable.length}
          {#each selectable as collection (collection.id)}
            <label class="collection-option">
              <input
                type="checkbox"
                disabled={saving}
                checked={isSelected(collection.id)}
                onchange={(event) =>
                  toggle(collection.id, event.currentTarget.checked)}
              />
              <span
                ><strong>{collection.display_name}</strong><small
                  >{t("{count, plural, one {# member} other {# members}}", {
                    count: collection.member_count,
                  })}</small
                ></span
              >
            </label>
          {/each}
        {:else}
          <p class="muted small-copy">
            {t(
              "No active collections exist yet. Add one from Places → Collections.",
            )}
          </p>
        {/if}
      </fieldset>

      {#if archivedAccepted.length}
        <section
          class="collection-history"
          aria-labelledby="collection-history-heading"
        >
          <div class="history-heading">
            <h3 id="collection-history-heading">
              {t("Archived membership history")}
            </h3>
            <Archive size={16} />
          </div>
          <ul>
            {#each archivedAccepted as collection (collection.id)}<li>
                <strong>{collection.display_name}</strong><span
                  >{t("Archived collection · retained for history")}</span
                >
              </li>{/each}
          </ul>
          <p class="muted small-copy">
            {t(
              "Archived memberships remain visible but cannot be selected or removed from this active set.",
            )}
          </p>
        </section>
      {/if}

      {#if conflict}
        <div class="collection-conflict" role="alert" aria-live="polite">
          <strong>{t("This item’s collections changed elsewhere.")}</strong>
          <p>
            {t(
              "The server has been refreshed to the newer membership version. Your draft is still here; review the active set and retry when it looks right.",
            )}
          </p>
        </div>
      {/if}

      {#if unavailableDesiredIds.length}
        <div class="collection-conflict" role="alert" aria-live="polite">
          <strong>{t("Your draft includes an unavailable collection.")}</strong>
          <p>
            {t(
              "It may have been archived while you were editing. Remove that selection explicitly, then retry if you still want to change the active set.",
            )}
          </p>
          <button
            class="button small"
            type="button"
            disabled={saving}
            onclick={removeUnavailableDraftSelections}
            >{t("Remove unavailable selections")}</button
          >
        </div>
      {/if}

      <div class="collection-actions">
        <button
          class="button ghost small"
          type="button"
          disabled={!hasChanges || saving}
          onclick={resetDraft}
          ><RotateCcw size={15} /> {t("Reset draft")}</button
        >
        <button
          class="button primary small"
          type="button"
          disabled={!hasChanges || saving || loading}
          onclick={() => void save()}
          >{#if saving}<LoaderCircle class="spin" size={15} />{:else}<Save
              size={15}
            />{/if}
          {t("Save collections")}</button
        >
      </div>
    </div>
  {/if}
</section>

<style>
  .collection-editor {
    margin-top: 1rem;
    overflow: hidden;
  }
  .collection-editor .card-header {
    align-items: flex-start;
  }
  .collection-editor .eyebrow {
    margin-bottom: 0.2rem;
  }
  .collection-editor h2 {
    margin: 0;
    font-size: 1rem;
  }
  .collection-editor .card-header p {
    max-width: 42rem;
    margin-bottom: 0;
  }
  .collection-editor-body {
    display: grid;
    gap: 1rem;
    padding: 1rem;
  }
  .collection-loading {
    display: flex;
    min-height: 7rem;
    align-items: center;
    justify-content: center;
    gap: 0.5rem;
    color: var(--muted);
  }
  .collection-options {
    display: grid;
    gap: 0.5rem;
    margin: 0;
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
  }
  .collection-options legend {
    padding: 0 0.25rem;
    color: var(--muted);
    font-size: 0.74rem;
    font-weight: 700;
  }
  .collection-option {
    display: flex;
    align-items: center;
    gap: 0.6rem;
    padding: 0.55rem;
    border-radius: 0.55rem;
    cursor: pointer;
  }
  .collection-option:hover {
    background: var(--raised);
  }
  .collection-option input {
    width: 1rem;
    height: 1rem;
    accent-color: var(--accent);
  }
  .collection-option span,
  .collection-history li {
    display: grid;
    gap: 0.1rem;
  }
  .collection-option small,
  .collection-history li span {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .collection-history {
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.7rem;
    background: var(--raised);
  }
  .history-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem;
    color: var(--muted);
  }
  .history-heading h3 {
    margin: 0;
    color: var(--ink);
    font-size: 0.78rem;
  }
  .collection-history ul {
    display: grid;
    gap: 0.45rem;
    margin: 0.7rem 0;
    padding: 0;
    list-style: none;
  }
  .collection-history li {
    padding: 0.45rem 0.55rem;
    border: 1px solid var(--line);
    border-radius: 0.5rem;
  }
  .collection-history p {
    margin: 0;
  }
  .collection-error,
  .collection-conflict {
    margin: 1rem;
    padding: 0.8rem;
    border: 1px solid color-mix(in srgb, var(--warning) 48%, var(--line));
    border-radius: 0.7rem;
    background: var(--raised);
  }
  .collection-error p,
  .collection-conflict p {
    margin: 0 0 0.55rem;
    color: var(--muted);
    font-size: 0.76rem;
    line-height: 1.45;
  }
  .collection-conflict strong {
    color: var(--warning-ink, var(--ink));
    font-size: 0.8rem;
  }
  .collection-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.55rem;
  }
  @container (max-width: 34rem) {
    .collection-editor .card-header {
      flex-direction: column;
    }
    .collection-actions {
      flex-direction: column-reverse;
    }
    .collection-actions .button {
      width: 100%;
      justify-content: center;
    }
  }
</style>
