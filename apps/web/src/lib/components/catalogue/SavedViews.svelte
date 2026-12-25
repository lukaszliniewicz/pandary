<script lang="ts">
  import BookmarkPlus from "@lucide/svelte/icons/bookmark-plus";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import TriangleAlert from "@lucide/svelte/icons/triangle-alert";
  import { api, ApiError } from "$lib/api/client";
  import { newUuid } from "$lib/browserCrypto";
  import { confirmAction } from "$lib/confirm.svelte";
  import Dialog from "$lib/components/Dialog.svelte";
  import {
    byName,
    missingText,
    sameSearch,
    type SavedView,
    type SavedViewQuery,
  } from "$lib/savedViews";
  import { notify } from "$lib/stores/toasts";
  import { t, tc } from "$lib/i18n";

  interface Props {
    views: SavedView[];
    /** The search on screen. */
    current: SavedViewQuery;
    /** Whether that search is worth a name, or cannot be saved at all. */
    savable: boolean;
    /** Whether the collection filter works; without it, it is not on screen. */
    collectionsReady: boolean;
    /** Opens a view, or with null goes back to everything. False: it could not. */
    onopen: (view: SavedView | null) => Promise<boolean>;
    /** Someone else changed or deleted a view; load the list again. */
    onstale: () => void;
  }
  let {
    views = $bindable(),
    current,
    savable,
    collectionsReady,
    onopen,
    onstale,
  }: Props = $props();

  // The view last opened; it stays open while its filters are being changed.
  let openedId = $state<string | null>(null);
  let naming = $state<{ view: SavedView | null; id: string } | null>(null);
  let name = $state("");
  let busy = $state(false);
  let error = $state("");

  // Two views may hold the same search; the one that was opened stays open.
  const matching = $derived.by(() => {
    const same = views.filter((view) => sameSearch(view.query, current));
    return same.find((view) => view.id === openedId) ?? same[0] ?? null;
  });
  const opened = $derived(
    views.find((view) => view.id === openedId) ?? matching,
  );
  const changed = $derived(
    opened !== null && !sameSearch(opened.query, current),
  );

  $effect(() => {
    // Remember a view that the address or Back opened, so editing it works.
    if (matching) openedId = matching.id;
    // Everything cleared by other means leaves the view.
    else if (!savable) openedId = null;
  });

  async function open(view: SavedView): Promise<void> {
    const leave = view.id === opened?.id && !changed;
    if (await onopen(leave ? null : view)) openedId = leave ? null : view.id;
  }

  function startNaming(view: SavedView | null): void {
    name = view?.name ?? "";
    error = "";
    naming = { view, id: newUuid() };
  }

  function replace(view: SavedView): void {
    views = [...views.filter((entry) => entry.id !== view.id), view].sort(
      byName,
    );
  }

  function message(failure: unknown): string {
    if (failure instanceof ApiError && [404, 409].includes(failure.status))
      onstale();
    return failure instanceof Error
      ? failure.message
      : t("The view was not saved.");
  }

  async function saveName(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!naming || busy || !name.trim()) return;
    busy = true;
    error = "";
    const { id } = naming;
    // The list may have been loaded again since, after somebody else's change.
    const view = views.find((entry) => entry.id === naming?.view?.id) ?? null;
    if (naming.view && !view) {
      error = t("Somebody has deleted this view.");
      busy = false;
      return;
    }
    try {
      const saved = view
        ? await api<SavedView>(`/catalogue/views/${view.id}`, {
            method: "PATCH",
            json: { expected_revision: view.revision, name: name.trim() },
          })
        : await api<SavedView>("/catalogue/views", {
            method: "POST",
            json: { id, name: name.trim(), query: current },
          });
      replace(saved);
      openedId = saved.id;
      naming = null;
      notify(
        view
          ? t("Renamed to “{name}”.", { name: saved.name })
          : t("Saved “{name}”.", { name: saved.name }),
        "positive",
      );
    } catch (failure) {
      error = message(failure);
    } finally {
      busy = false;
    }
  }

  async function saveFilters(view: SavedView): Promise<void> {
    if (busy) return;
    busy = true;
    try {
      const saved = await api<SavedView>(`/catalogue/views/${view.id}`, {
        method: "PATCH",
        json: { expected_revision: view.revision, query: current },
      });
      replace(saved);
      notify(
        t("Saved the changes to “{name}”.", { name: saved.name }),
        "positive",
      );
    } catch (failure) {
      notify(message(failure), "danger");
    } finally {
      busy = false;
    }
  }

  async function remove(view: SavedView): Promise<void> {
    const agreed = await confirmAction({
      title: t("Delete “{name}”?", { name: view.name }),
      body: t(
        "Everyone in this workspace loses this view. The records stay as they are.",
      ),
      confirm: t("Delete view"),
      tone: "danger",
    });
    if (!agreed || busy) return;
    busy = true;
    try {
      await api(
        `/catalogue/views/${view.id}?expected_revision=${view.revision}`,
        { method: "DELETE" },
      );
      views = views.filter((entry) => entry.id !== view.id);
      openedId = null;
      notify(t("Deleted “{name}”.", { name: view.name }), "positive");
    } catch (failure) {
      notify(message(failure), "danger");
    } finally {
      busy = false;
    }
  }
</script>

{#if views.length || savable}
  <section class="saved-views" aria-label={t("Saved views")}>
    {#each views as view (view.id)}
      <button
        class="chip"
        class:active={view.id === opened?.id}
        type="button"
        aria-pressed={view.id === opened?.id}
        title={view.id === opened?.id && !changed
          ? t("Leave this view")
          : t("Open “{name}”", { name: view.name })}
        onclick={() => void open(view)}
        >{#if view.missing.length}<TriangleAlert
            size={13}
            aria-label={t("Needs attention")}
          />{/if}{view.name +
          (view.id === opened?.id && changed
            ? " "
            : "")}{#if view.id === opened?.id && changed}<span
            class="view-changed">{tc("saved view", "changed")}</span
          >{/if}</button
      >
    {/each}
    <span class="view-actions">
      {#if opened}
        {@const view = opened}
        {#if changed && savable && (collectionsReady || !view.query.collection_id)}<button
            class="button ghost small"
            type="button"
            disabled={busy}
            onclick={() => void saveFilters(view)}>{t("Save changes")}</button
          >{/if}
        <button
          class="icon-button small"
          type="button"
          aria-label={t("Rename “{name}”", { name: view.name })}
          title={t("Rename this view")}
          disabled={busy}
          onclick={() => startNaming(view)}><Pencil size={15} /></button
        >
        <button
          class="icon-button small"
          type="button"
          aria-label={t("Delete “{name}”", { name: view.name })}
          title={t("Delete this view")}
          disabled={busy}
          onclick={() => void remove(view)}><Trash2 size={15} /></button
        >
      {/if}
      {#if savable && !matching}<button
          class="button ghost small"
          type="button"
          disabled={busy}
          onclick={() => startNaming(null)}
          ><BookmarkPlus size={15} />
          {opened ? t("Save as new") : t("Save this search")}</button
        >{/if}
    </span>
  </section>
  {#if opened?.missing.length && !changed}
    <p class="view-missing" role="status">
      {t(
        "{missing} {count, plural, one {is} other {are}} no longer in use, so this view may find nothing. Change the filters and save the view, or delete it.",
        { missing: missingText(opened.missing), count: opened.missing.length },
      )}
    </p>
  {/if}
{/if}

{#if naming}
  <Dialog
    labelledby="view-name-title"
    align="top"
    {busy}
    onclose={() => (naming = null)}
  >
    <form class="view-name card" onsubmit={saveName}>
      <h2 id="view-name-title">
        {naming.view ? t("Rename this view") : t("Save this search")}
      </h2>
      <label class="field"
        ><span>{t("Name")}</span><input
          class="input"
          bind:value={name}
          maxlength="80"
          autocomplete="off"
          aria-describedby="view-name-help"
        /></label
      >
      <p id="view-name-help" class:view-error={error} aria-live="polite">
        {error ||
          t(
            "It keeps the words and filters, and always shows the records that match them now. Everyone in this workspace sees it.",
          )}
      </p>
      <footer>
        <button
          class="button ghost"
          type="button"
          disabled={busy}
          onclick={() => (naming = null)}>{t("Cancel")}</button
        >
        <button
          class="button primary"
          type="submit"
          disabled={busy || !name.trim()}
          >{#if busy}<LoaderCircle class="spin" size={16} />{/if}
          {t("Save")}</button
        >
      </footer>
    </form>
  </Dialog>
{/if}

<style>
  .saved-views {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.45rem;
    margin-bottom: 0.75rem;
  }
  .saved-views .chip {
    max-width: 100%;
    min-height: 2.2rem;
    color: var(--ink);
    font-size: 0.8rem;
    overflow-wrap: anywhere;
    cursor: pointer;
  }
  .saved-views .chip:hover {
    border-color: var(--line-strong);
  }
  .saved-views .chip.active {
    border-color: var(--accent);
    color: var(--accent-ink);
  }
  .view-changed {
    font-weight: 500;
    opacity: 0.8;
  }
  .view-actions {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.25rem;
  }
  .view-missing {
    margin: 0 0 0.75rem;
    padding: 0.6rem 0.8rem;
    border: 1px solid color-mix(in srgb, var(--warning) 45%, var(--line));
    border-radius: 0.6rem;
    background: var(--raised);
    font-size: 0.82rem;
    line-height: 1.45;
  }
  .view-name {
    display: grid;
    gap: 0.85rem;
    width: min(100%, 26rem);
    padding: 1.1rem 1.15rem 1rem;
    box-shadow: var(--shadow-md);
  }
  .view-name h2 {
    margin: 0;
    font-size: 1.02rem;
  }
  .view-name p {
    margin: 0;
    color: var(--muted);
    font-size: 0.8rem;
    line-height: 1.45;
  }
  .view-name p.view-error {
    color: var(--danger);
  }
  .view-name footer {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
  }
</style>
