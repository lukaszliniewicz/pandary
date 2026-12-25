<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import X from "@lucide/svelte/icons/x";
  import { onMount } from "svelte";
  import { api, ApiError, mediaUrl } from "$lib/api/client";
  import type { MediaAssetView, NodeDetail } from "$lib/api/types";
  import { newUuid } from "$lib/browserCrypto";
  import CropSurface from "$lib/components/CropSurface.svelte";
  import {
    SPLIT_CROP_COORDINATE_SPACE,
    canonicalSplitCropRect,
    type SplitCropRect,
  } from "$lib/splitEditor";
  import { t } from "$lib/i18n";

  /**
   * Crops one photo of a record. The crop becomes the record's cover; the
   * original photo is never changed and stays as evidence.
   */
  interface Props {
    nodeId: string;
    nodeVersion: number;
    media: { id: string; width: number | null; height: number | null };
    returnFocus?: HTMLElement | null;
    onclose: () => void;
    oncropped: (detail: NodeDetail) => void;
    /** The record was re-read after a conflict. */
    onrefreshed?: (detail: NodeDetail) => void;
  }

  const {
    nodeId,
    nodeVersion,
    media,
    returnFocus = null,
    onclose,
    oncropped,
    onrefreshed,
  }: Props = $props();

  const FULL: SplitCropRect = { x: 0, y: 0, width: 1, height: 1 };
  let rect = $state<SplitCropRect>(FULL);
  let verified = $state<{ width: number; height: number } | null>(null);
  let verifying = $state(false);
  let busy = $state(false);
  let error = $state("");
  // The record's version as re-read after a conflict, if it has been.
  let latestVersion = $state<number | null>(null);
  const version = $derived(latestVersion ?? nodeVersion);
  let attempt: { signature: string; operationId: string } | null = null;

  const dimensions = $derived(
    verified ??
      (isDimension(media.width) && isDimension(media.height)
        ? { width: media.width, height: media.height }
        : null),
  );
  const changed = $derived(
    rect.x > 0 || rect.y > 0 || rect.width < 1 || rect.height < 1,
  );

  function isDimension(value: unknown): value is number {
    return typeof value === "number" && Number.isInteger(value) && value > 0;
  }

  async function verifyDimensions(): Promise<void> {
    verifying = true;
    error = "";
    try {
      const asset = await api<MediaAssetView>(
        `/media/assets/${media.id}/verify-crop-source`,
        { method: "POST" },
      );
      if (
        asset.id !== media.id ||
        !isDimension(asset.width) ||
        !isDimension(asset.height)
      ) {
        throw new Error(
          t("Pandary could not measure this photo for cropping."),
        );
      }
      verified = { width: asset.width, height: asset.height };
    } catch (cause) {
      error =
        cause instanceof Error
          ? cause.message
          : t("Pandary could not measure this photo for cropping.");
    } finally {
      verifying = false;
    }
  }

  async function save(): Promise<void> {
    if (busy || !dimensions || !changed) return;
    const crop = {
      source_media_id: media.id,
      rect: canonicalSplitCropRect(rect),
      coordinate_space: SPLIT_CROP_COORDINATE_SPACE,
    };
    // A retry of the same crop reuses its operation, so it cannot apply twice.
    const signature = JSON.stringify({ crop, version });
    if (attempt?.signature !== signature) {
      attempt = { signature, operationId: newUuid() };
    }
    busy = true;
    error = "";
    try {
      const detail = await api<NodeDetail>(`/nodes/${nodeId}/crop`, {
        method: "POST",
        headers: { "Idempotency-Key": attempt.operationId },
        json: {
          operation_id: attempt.operationId,
          expected_version: version,
          crop,
        },
      });
      busy = false;
      oncropped(detail);
      onclose();
    } catch (cause) {
      error =
        cause instanceof ApiError && cause.status === 409
          ? await catchUp()
          : cause instanceof Error
            ? cause.message
            : t("The crop could not be saved.");
    } finally {
      busy = false;
    }
  }

  /** Re-read the record after a conflict so the next save can succeed. */
  async function catchUp(): Promise<string> {
    try {
      const latest = await api<NodeDetail>(`/nodes/${nodeId}`);
      latestVersion = latest.version;
      onrefreshed?.(latest);
      return t(
        "This record changed while the crop was open. It is up to date now; save again to apply your crop.",
      );
    } catch {
      return t(
        "This record changed while the crop was open. Close the crop and open it again.",
      );
    }
  }

  function close(): void {
    if (busy) return;
    onclose();
  }

  onMount(() => {
    if (!dimensions) void verifyDimensions();
  });
</script>

<Dialog
  labelledby="crop-dialog-title"
  describedby="crop-dialog-note"
  closeOnBackdrop={false}
  {busy}
  {returnFocus}
  onclose={close}
>
  <div class="crop-dialog">
    <header>
      <div>
        <h2 id="crop-dialog-title">{t("Crop this photo")}</h2>
        <p id="crop-dialog-note">
          {t(
            "The crop becomes the record's cover. The original photo stays as it is.",
          )}
        </p>
      </div>
      <button
        class="button ghost icon-only"
        type="button"
        aria-label={t("Close")}
        disabled={busy}
        onclick={close}><X size={18} /></button
      >
    </header>

    <div class="crop-dialog-body">
      {#if dimensions}
        <CropSurface
          src={mediaUrl(media.id, "preview")}
          alt={t("The photo being cropped")}
          sourceWidth={dimensions.width}
          sourceHeight={dimensions.height}
          {rect}
          disabled={busy}
          surfaceLabel={t("Crop area")}
          controlsLabel={t("Crop edges")}
          collapseControls
          onchange={(next) => (rect = next)}
        />
      {:else if verifying}
        <p class="crop-dialog-status" role="status">
          {t("Measuring the photo…")}
        </p>
      {:else}
        <p class="crop-dialog-status">
          {t("Pandary needs this photo's exact size before it can be cropped.")}
        </p>
        <button
          class="button small"
          type="button"
          onclick={() => void verifyDimensions()}
          >{t("Measure it again")}</button
        >
      {/if}
    </div>

    <footer>
      {#if error}
        <p class="crop-dialog-error" role="alert">{error}</p>
      {/if}
      <div class="crop-dialog-actions">
        <button
          class="button ghost"
          type="button"
          disabled={busy || !changed}
          onclick={() => (rect = FULL)}>{t("Reset")}</button
        >
        <button class="button" type="button" disabled={busy} onclick={close}
          >{t("Cancel")}</button
        >
        <button
          class="button primary"
          type="button"
          disabled={busy || !dimensions || !changed}
          onclick={() => void save()}
          >{busy ? t("Saving…") : t("Save crop")}</button
        >
      </div>
    </footer>
  </div>
</Dialog>

<style>
  .crop-dialog {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: auto minmax(0, 1fr) auto;
    gap: 1rem;
    width: min(100%, 52rem);
    max-height: calc(100dvh - 2rem);
    padding: 1.25rem;
    overflow: auto;
    border: 1px solid var(--line);
    border-radius: 0.9rem;
    background: var(--raised);
    color: var(--ink);
    box-shadow: var(--shadow-md);
    --crop-surface-width: 100%;
    --crop-surface-height: min(62dvh, 40rem);
  }
  .crop-dialog:focus {
    outline: none;
  }
  header {
    display: flex;
    gap: 1rem;
    align-items: flex-start;
    justify-content: space-between;
  }
  h2 {
    margin: 0;
    font-size: 1.15rem;
  }
  header p {
    margin: 0.25rem 0 0;
    color: var(--muted);
  }
  .crop-dialog-body {
    display: grid;
    align-content: center;
    gap: 0.75rem;
    min-width: 0;
    min-height: 0;
  }
  .crop-dialog-status {
    margin: 0;
    color: var(--muted);
  }
  footer {
    display: grid;
    gap: 0.6rem;
  }
  .crop-dialog-error {
    margin: 0;
    color: var(--danger);
  }
  .crop-dialog-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.5rem;
    justify-content: flex-end;
  }
  .crop-dialog-actions > :first-child {
    margin-inline-end: auto;
  }
  @media (max-width: 560px) {
    .crop-dialog {
      width: 100%;
      max-height: calc(100dvh - 1rem);
      height: calc(100dvh - 1rem);
      padding: 1rem;
      --crop-surface-height: 58dvh;
    }
  }
</style>
