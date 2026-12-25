<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import ArrowDown from "@lucide/svelte/icons/arrow-down";
  import ArrowUp from "@lucide/svelte/icons/arrow-up";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import Save from "@lucide/svelte/icons/save";
  import X from "@lucide/svelte/icons/x";
  import { onMount, untrack } from "svelte";
  import { get } from "svelte/store";
  import { api, ApiError, mediaUrl } from "$lib/api/client";
  import type { NodeDetail } from "$lib/api/types";
  import { newUuid } from "$lib/browserCrypto";
  import { recordPhotos } from "$lib/photoOrder";
  import { authState } from "$lib/stores/auth";
  import { t } from "$lib/i18n";

  interface Props {
    source: NodeDetail;
    returnFocus?: HTMLElement | null;
    onclose: () => void;
    onsaved: (detail: NodeDetail) => void;
    onrefresh?: (detail: NodeDetail) => void;
  }
  const {
    source,
    returnFocus = null,
    onclose,
    onsaved,
    onrefresh,
  }: Props = $props();
  let accepted = $state(untrack(() => source));
  let desired = $state(
    untrack(() => recordPhotos(source).map((photo) => photo.id)),
  );
  let reset = $state(false);
  let saving = $state(false);
  let error = $state("");
  let conflict = $state(false);
  let refreshRequired = $state(false);
  let disposed = false;
  let closing = false;
  let pending: { operationId: string; version: number; ids: string[] } | null =
    $state(null);
  const scopeId = untrack(() => source.id);
  const owner = authority();
  const photos = $derived(recordPhotos(accepted));
  const changed = $derived(
    reset || desired.join(",") !== photos.map((photo) => photo.id).join(","),
  );

  function authority(): string {
    const state = get(authState);
    if (state.status !== "authenticated") return state.status;
    const s = state.session;
    return JSON.stringify([
      s.account_id,
      s.workspace_id,
      s.session_id,
      s.device_id,
      s.role,
    ]);
  }
  function current(): boolean {
    return (
      !disposed && !closing && source.id === scopeId && authority() === owner
    );
  }

  onMount(() => () => {
    disposed = true;
  });

  function close(): void {
    if (saving || closing) return;
    closing = true;
    onclose();
  }
  function move(id: string, destination: number): void {
    if (saving || pending || refreshRequired) return;
    const from = desired.indexOf(id);
    if (
      from < 0 ||
      !Number.isInteger(destination) ||
      destination < 0 ||
      destination >= desired.length
    )
      return;
    const next = [...desired];
    next.splice(from, 1);
    next.splice(destination, 0, id);
    desired = next;
    reset = false;
    error = "";
  }
  function position(id: string, input: HTMLInputElement): void {
    move(id, Number(input.value) - 1);
    input.value = String(desired.indexOf(id) + 1);
  }
  function resetOrder(): void {
    if (saving || pending || refreshRequired) return;
    desired = recordPhotos({ ...accepted, photo_order: [] }).map(
      (photo) => photo.id,
    );
    reset = true;
    error = "";
  }
  async function refresh(): Promise<void> {
    try {
      const detail = await api<NodeDetail>(`/nodes/${scopeId}`);
      if (!current()) return;
      accepted = detail;
      const available = recordPhotos(detail).map((photo) => photo.id);
      desired = reset
        ? recordPhotos({ ...detail, photo_order: [] }).map((photo) => photo.id)
        : [
            ...desired.filter((id) => available.includes(id)),
            ...available.filter((id) => !desired.includes(id)),
          ];
      refreshRequired = false;
      error = detail.archived_at
        ? t("This record is archived. Close the editor to review it.")
        : t(
            "The record changed. Your draft is retained; review it before saving again.",
          );
      conflict = true;
      onrefresh?.(detail);
    } catch (reason) {
      if (current())
        error = t("Could not reload the changed record: {message}", {
          message:
            reason instanceof Error ? reason.message : t("unknown error"),
        });
    }
  }
  async function save(): Promise<void> {
    if (
      !current() ||
      saving ||
      refreshRequired ||
      !changed ||
      accepted.archived_at
    )
      return;
    const ids = reset ? [] : [...desired];
    if (!pending)
      pending = { operationId: newUuid(), version: accepted.version, ids };
    const intent = pending;
    saving = true;
    error = "";
    let detail: NodeDetail;
    try {
      detail = await api<NodeDetail>(`/nodes/${scopeId}/photo-order`, {
        method: "PUT",
        headers: { "Idempotency-Key": intent.operationId },
        json: {
          operation_id: intent.operationId,
          expected_version: intent.version,
          photo_order: intent.ids,
        },
      });
    } catch (reason) {
      if (!current()) return;
      if (
        reason instanceof ApiError &&
        (reason.status === 409 || reason.status === 422)
      ) {
        pending = null;
        refreshRequired = true;
        await refresh();
      } else {
        error = t(
          "The save could not be confirmed. Retry to check the same request, or close and reload the record.",
        );
      }
      if (current()) saving = false;
      return;
    }
    if (!current()) return;
    pending = null;
    accepted = detail;
    desired = recordPhotos(detail).map((photo) => photo.id);
    reset = false;
    saving = false;
    // A view-update failure must not retry an already committed mutation.
    try {
      onsaved(detail);
      close();
    } catch (reason) {
      error = t("Photo order saved, but the view could not update: {message}", {
        message: reason instanceof Error ? reason.message : t("unknown error"),
      });
    }
  }
</script>

<Dialog
  labelledby="photo-order-title"
  describedby="photo-order-help"
  busy={saving}
  {returnFocus}
  onclose={close}
>
  <div class="modal card photo-order-editor">
    <header class="card-header">
      <div>
        <h2 id="photo-order-title">{t("Reorder photos")}</h2>
        <p class="muted small-copy" id="photo-order-help">
          {t(
            "Use the arrows or enter a position. Save when the sequence looks right.",
          )}
        </p>
      </div>
      <button
        class="icon-button"
        type="button"
        aria-label={t("Close photo order")}
        disabled={saving}
        data-autofocus
        onclick={close}><X size={18} /></button
      >
    </header>
    <ol class="photo-order-list" aria-label={t("Photo order")}>
      {#each desired as id, index (id)}
        <li>
          <img src={mediaUrl(id, "thumbnail")} alt="" loading="lazy" />
          <span>{t("Photo {index}", { index: index + 1 })}</span>
          <label
            >{t("Position")}<input
              type="number"
              min="1"
              max={desired.length}
              step="1"
              value={index + 1}
              aria-label={t("Position of photo {index}", { index: index + 1 })}
              disabled={saving || Boolean(pending) || refreshRequired}
              onchange={(event) => position(id, event.currentTarget)}
            /></label
          >
          <div class="move-controls">
            <button
              class="icon-button"
              type="button"
              aria-label={t("Move photo {index} earlier", { index: index + 1 })}
              title={t("Move earlier")}
              disabled={index === 0 ||
                saving ||
                Boolean(pending) ||
                refreshRequired}
              onclick={() => move(id, index - 1)}><ArrowUp size={17} /></button
            >
            <button
              class="icon-button"
              type="button"
              aria-label={t("Move photo {index} later", { index: index + 1 })}
              title={t("Move later")}
              disabled={index === desired.length - 1 ||
                saving ||
                Boolean(pending) ||
                refreshRequired}
              onclick={() => move(id, index + 1)}
              ><ArrowDown size={17} /></button
            >
          </div>
        </li>
      {/each}
    </ol>
    {#if error}<p class="editor-message" role="alert">{error}</p>{/if}
    {#if refreshRequired}<button
        class="button"
        type="button"
        disabled={saving}
        onclick={() => void refresh()}>{t("Reload record")}</button
      >{/if}
    {#if reset}<p class="editor-message muted small-copy" role="status">
        {t("The default order will be restored when you save.")}
      </p>{/if}
    <footer class="card-footer">
      <button
        class="button small"
        type="button"
        disabled={saving || Boolean(pending) || refreshRequired}
        onclick={resetOrder}><RotateCcw size={15} /> {t("Reset order")}</button
      >
      <div class="footer-actions">
        <button
          class="button small"
          type="button"
          disabled={saving}
          onclick={close}>{t("Cancel")}</button
        ><button
          class="button primary small"
          type="button"
          disabled={saving ||
            refreshRequired ||
            !changed ||
            Boolean(accepted.archived_at)}
          onclick={() => void save()}
          >{#if saving}<LoaderCircle class="spin" size={15} />{:else}<Save
              size={15}
            />{/if}{pending && !saving
            ? t("Retry save")
            : conflict
              ? t("Save reviewed order")
              : t("Save order")}</button
        >
      </div>
    </footer>
  </div>
</Dialog>

<style>
  .photo-order-editor {
    width: min(100%, 42rem);
    max-height: calc(100dvh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  .card-header {
    gap: 1rem;
  }
  .photo-order-list {
    list-style: none;
    margin: 0;
    padding: 1rem;
    display: grid;
    gap: 0.65rem;
  }
  .photo-order-list li {
    display: grid;
    grid-template-columns: 4.5rem minmax(0, 1fr) 4.5rem auto;
    align-items: center;
    gap: 0.8rem;
    padding: 0.55rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
  }
  .photo-order-list img {
    width: 4.5rem;
    height: 3.5rem;
    object-fit: contain;
    background: var(--canvas);
    border-radius: 0.35rem;
  }
  label {
    display: grid;
    gap: 0.25rem;
    color: var(--muted);
    font-size: 0.75rem;
  }
  input {
    width: 100%;
    padding: 0.35rem;
  }
  .move-controls,
  .footer-actions {
    display: flex;
    gap: 0.35rem;
  }
  .card-footer {
    display: flex;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 0.75rem;
    padding: 1rem;
    border-top: 1px solid var(--line);
  }
  .editor-message {
    margin: 0;
    padding: 0 1.25rem 1rem;
  }
  @media (max-width: 480px) {
    .photo-order-list li {
      grid-template-columns: 3.5rem minmax(0, 1fr) 3.5rem auto;
      gap: 0.45rem;
    }
    .photo-order-list img {
      width: 3.5rem;
    }
    .move-controls {
      flex-direction: column;
    }
    .footer-actions {
      margin-left: auto;
    }
  }
</style>
