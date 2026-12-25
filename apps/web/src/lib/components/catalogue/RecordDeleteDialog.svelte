<script lang="ts">
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import X from "@lucide/svelte/icons/x";
  import type { MovableRecord } from "$lib/recordMoves";
  import Dialog from "$lib/components/Dialog.svelte";
  import { t } from "$lib/i18n";

  interface Props {
    records: readonly MovableRecord[];
    busy?: boolean;
    error?: string;
    /** Where focus goes on close; defaults to whatever had it on opening. */
    returnFocus?: HTMLElement | null;
    onclose: () => void;
    onconfirm: () => void;
  }

  const {
    records,
    busy = false,
    error = "",
    returnFocus = null,
    onclose,
    onconfirm,
  }: Props = $props();

  let cancelButton = $state<HTMLButtonElement>();

  const single = $derived(records.length === 1 ? records[0] : null);
  const heading = $derived(
    single
      ? t("Move “{title}” to Trash?", { title: single.title })
      : t("Move {count, plural, one {# record} other {# records}} to Trash?", {
          count: records.length,
        }),
  );
  const shown = $derived(records.slice(0, 5));

  function close(): void {
    if (!busy) onclose();
  }

  // The confirm button is disabled while busy, which drops focus to the page;
  // bring it back once the attempt ends so Escape and Tab still work.
  $effect(() => {
    if (!busy && error) cancelButton?.focus();
  });
</script>

<Dialog
  role="alertdialog"
  labelledby="delete-records-title"
  describedby="delete-records-copy"
  align="top"
  {busy}
  {returnFocus}
  onclose={close}
>
  <div class="delete-dialog card">
    <header class="delete-header">
      <h2 id="delete-records-title">{heading}</h2>
      <button
        class="icon-button small"
        type="button"
        aria-label={t("Close")}
        disabled={busy}
        onclick={close}><X size={17} /></button
      >
    </header>
    <p id="delete-records-copy" class="delete-copy">
      {single
        ? t(
            "It leaves the catalogue and any work on it stops. Undo puts it straight back, and Trash keeps it for a while after that.",
          )
        : t(
            "They leave the catalogue and any work on them stops. Undo puts them straight back, and Trash keeps them for a while after that.",
          )}
    </p>
    {#if !single}
      <ul class="delete-list">
        {#each shown as record (record.id)}<li>{record.title}</li>{/each}
        {#if records.length > shown.length}<li class="delete-more">
            {t("and {count} more", { count: records.length - shown.length })}
          </li>{/if}
      </ul>
    {/if}
    {#if error}<p class="form-error" role="alert">{error}</p>{/if}
    <footer class="delete-footer">
      <button
        class="button ghost"
        type="button"
        disabled={busy}
        data-autofocus
        bind:this={cancelButton}
        onclick={close}>{t("Cancel")}</button
      >
      <button
        class="button danger"
        type="button"
        disabled={busy}
        onclick={onconfirm}
        >{#if busy}<LoaderCircle class="spin" size={16} />{:else}<Trash2
            size={16}
          />{/if}
        {t("Move to Trash")}</button
      >
    </footer>
  </div>
</Dialog>

<style>
  .delete-dialog {
    display: grid;
    gap: 0.8rem;
    width: min(100%, 28rem);
    padding: 1.1rem 1.15rem 1rem;
    box-shadow: var(--shadow-md);
  }
  .delete-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
  }
  .delete-header h2 {
    margin: 0;
    font-size: 1.02rem;
    overflow-wrap: anywhere;
  }
  .delete-copy {
    margin: 0;
    color: var(--muted);
    font-size: 0.84rem;
  }
  .delete-list {
    margin: 0;
    padding: 0.55rem 0.75rem 0.55rem 1.6rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--raised);
    font-size: 0.8rem;
  }
  .delete-list li {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .delete-more {
    color: var(--muted);
    list-style: none;
  }
  .delete-footer {
    display: flex;
    justify-content: flex-end;
    gap: 0.5rem;
    padding-top: 0.2rem;
  }
  @media (max-width: 560px) {
    .delete-footer .button {
      flex: 1;
    }
  }
</style>
