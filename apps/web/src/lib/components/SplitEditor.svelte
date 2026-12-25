<script lang="ts">
  import GitFork from "@lucide/svelte/icons/git-fork";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Minus from "@lucide/svelte/icons/minus";
  import Plus from "@lucide/svelte/icons/plus";

  import { SvelteSet } from "svelte/reactivity";

  import { api, ApiError, mediaUrl } from "$lib/api/client";
  import CropSurface from "$lib/components/CropSurface.svelte";
  import { newUuid } from "$lib/browserCrypto";
  import type { SplitSubmissionMetadata } from "$lib/splitSuccess";
  import type {
    NodeDetail,
    NodeKind,
    NodeLineageResult,
    MediaAssetView,
    ObservationMedia,
  } from "$lib/api/types";
  import {
    MAX_SPLIT_PARTS,
    MIN_SPLIT_PARTS,
    buildNodeSplitRequest,
    canonicalSplitCropRect,
    fullSplitCrop,
    newSplitPartDraft,
    semanticSplitDraftSignature,
    splitPartAllowsImageMedia,
    splitEligibility,
    type SplitCropRect,
    type SplitPartDraft,
    type SplitPartSeed,
    validateSplitDraft,
  } from "$lib/splitEditor";
  import { t } from "$lib/i18n";
  import { kindName } from "$lib/i18n/builtInNames";

  interface Props {
    source: NodeDetail;
    activeKinds: NodeKind[];
    initialParts?: SplitPartSeed[];
    initialInheritSourceFacts?: boolean;
    proposalId?: string | null;
    conservedQuantity?: number | null;
    note?: string | null;
    oncancel?: () => void;
    onsuccess?: (
      result: NodeLineageResult,
      submission: SplitSubmissionMetadata,
    ) => void | Promise<void>;
    onversionconflict?: (refreshed: NodeDetail) => void | Promise<void>;
    onbusychange?: (busy: boolean) => void;
  }

  const {
    source,
    activeKinds,
    initialParts = [],
    initialInheritSourceFacts = false,
    proposalId = null,
    conservedQuantity = null,
    note = null,
    oncancel,
    onsuccess,
    onversionconflict,
    onbusychange,
  }: Props = $props();

  function initialDrafts(): SplitPartDraft[] {
    const seeds = initialParts.length
      ? initialParts
      : ([{}, {}] satisfies SplitPartSeed[]);
    return seeds.slice(0, MAX_SPLIT_PARTS).map((seed, index) => {
      const draft = newSplitPartDraft(newUuid(), source, index, seed);
      if (!activeKinds.some((kind) => kind.key === draft.kindKey)) {
        draft.kindKey = source.kind.key;
      }
      return draft;
    });
  }

  function initialInheritance(): boolean {
    return initialInheritSourceFacts;
  }

  let parts = $state<SplitPartDraft[]>(initialDrafts());
  let inheritSourceFacts = $state(initialInheritance());
  let operationId = $state(newUuid());
  let pinnedExpectedVersion = $state<number | null>(null);
  let semanticSignature = $state("");
  let busy = $state(false);
  let status = $state("");
  let successCount = $state<number | null>(null);
  let cropSourceSelections = $state<Record<string, string>>({});
  let loadedCropMediaIds = $state<string[]>([]);
  let failedCropMediaIds = $state<string[]>([]);
  let verifiedCropDimensions = $state<
    Record<string, { width: number; height: number }>
  >({});
  let verifyingCropMediaIds = $state<string[]>([]);
  let cropVerificationErrors = $state<Record<string, string>>({});
  const imageMedia = $derived.by(() => {
    const seen = new SvelteSet<string>();
    return source.observations
      .flatMap((observation) => observation.media)
      .filter((media) => media.mime_type.startsWith("image/"))
      .filter((media) => {
        if (seen.has(media.id)) return false;
        seen.add(media.id);
        return true;
      });
  });
  const cropMedia = $derived(
    imageMedia.map((media) => {
      const dimensions = cropSourceDimensions(media);
      return {
        id: media.id,
        mimeType: media.mime_type,
        width: dimensions?.width ?? null,
        height: dimensions?.height ?? null,
      };
    }),
  );
  const quantityAssigned = $derived(
    parts.reduce((total, part) => total + (Number(part.quantity) || 0), 0),
  );
  const sourceIneligibleReason = $derived(splitEligibility(source));
  const sourceQuantity = $derived.by(() => {
    const value = source.attributes.find(
      (attribute) =>
        attribute.key === "quantity" && attribute.review_state !== "rejected",
    )?.value;
    const quantity = typeof value === "number" ? value : Number(value);
    return Number.isInteger(quantity) && quantity > 0 ? quantity : null;
  });
  const effectiveConservedQuantity = $derived(
    conservedQuantity ?? (inheritSourceFacts ? sourceQuantity : null),
  );
  const proposalPartCountLocked = $derived(Boolean(proposalId));

  semanticSignature = currentSignature();

  function currentSignature(): string {
    return semanticSplitDraftSignature(parts, {
      inheritSourceFacts,
      note,
      proposalId,
      conservedQuantity: effectiveConservedQuantity,
    });
  }

  function markSemanticChange(): void {
    const nextSignature = currentSignature();
    if (nextSignature === semanticSignature) return;
    semanticSignature = nextSignature;
    operationId = newUuid();
    pinnedExpectedVersion = null;
    status = "";
    successCount = null;
  }

  function textValue(event: Event): string {
    return (event.currentTarget as HTMLInputElement | HTMLTextAreaElement)
      .value;
  }

  function updatePart(
    index: number,
    field:
      "name" | "description" | "kindKey" | "quantity" | "representativeMediaId",
    value: string,
  ): void {
    if (busy) return;
    const part = parts[index];
    if (!part) return;
    part[field] = value;
    parts = [...parts];
    markSemanticChange();
  }

  function selectAutomaticRepresentative(index: number): void {
    if (busy) return;
    const part = parts[index];
    if (!part) return;
    part.representativeMediaId = "";
    part.crop = null;
    parts = [...parts];
    markSemanticChange();
  }

  function selectOriginalRepresentative(index: number, mediaId: string): void {
    if (busy) return;
    const part = parts[index];
    if (!part || !splitPartAllowsImageMedia(part, mediaId)) return;
    part.representativeMediaId = mediaId;
    part.crop = null;
    parts = [...parts];
    markSemanticChange();
  }

  // An explicit choice wins over the current crop's source, so a part that
  // already has a crop can switch to another original and crop that instead.
  function selectedCropSource(part: SplitPartDraft): string {
    return cropSourceSelections[part.id] ?? part.crop?.source_media_id ?? "";
  }

  function selectCropSource(part: SplitPartDraft, value: string): void {
    if (busy || (value && !splitPartAllowsImageMedia(part, value))) return;
    cropSourceSelections = { ...cropSourceSelections, [part.id]: value };
  }

  function availableImageMedia(part: SplitPartDraft): ObservationMedia[] {
    return imageMedia.filter((media) =>
      splitPartAllowsImageMedia(part, media.id),
    );
  }

  function cropSourceMedia(part: SplitPartDraft): ObservationMedia | null {
    const mediaId = selectedCropSource(part);
    return (
      availableImageMedia(part).find((media) => media.id === mediaId) ?? null
    );
  }

  function croppedMedia(part: SplitPartDraft): ObservationMedia | null {
    const mediaId = part.crop?.source_media_id;
    return (
      availableImageMedia(part).find((media) => media.id === mediaId) ?? null
    );
  }

  function cropSourceDimensions(
    media: ObservationMedia | null,
  ): { width: number; height: number } | null {
    if (!media) return null;
    const verified = verifiedCropDimensions[media.id];
    if (verified) return verified;
    if (
      Number.isInteger(media.width) &&
      (media.width ?? 0) > 0 &&
      Number.isInteger(media.height) &&
      (media.height ?? 0) > 0
    ) {
      return { width: media.width!, height: media.height! };
    }
    return null;
  }

  function mediaHasTrustedDimensions(media: ObservationMedia | null): boolean {
    return cropSourceDimensions(media) !== null;
  }

  function isVerifyingCropMedia(mediaId: string): boolean {
    return verifyingCropMediaIds.includes(mediaId);
  }

  function isVerifiedCropDimensions(
    value: unknown,
  ): value is { width: number; height: number } {
    if (!value || typeof value !== "object") return false;
    const dimensions = value as { width?: unknown; height?: unknown };
    return (
      typeof dimensions.width === "number" &&
      Number.isInteger(dimensions.width) &&
      dimensions.width > 0 &&
      typeof dimensions.height === "number" &&
      Number.isInteger(dimensions.height) &&
      dimensions.height > 0
    );
  }

  async function verifyCropSource(media: ObservationMedia): Promise<void> {
    if (
      busy ||
      mediaHasTrustedDimensions(media) ||
      isVerifyingCropMedia(media.id)
    ) {
      return;
    }
    verifyingCropMediaIds = [...verifyingCropMediaIds, media.id];
    cropVerificationErrors = { ...cropVerificationErrors, [media.id]: "" };
    try {
      const verified = await api<MediaAssetView>(
        `/media/assets/${media.id}/verify-crop-source`,
        { method: "POST" },
      );
      if (
        verified.id !== media.id ||
        verified.mime_type !== media.mime_type ||
        verified.status !== "available" ||
        !isVerifiedCropDimensions(verified)
      ) {
        throw new Error(
          t("Pandary could not verify trusted dimensions for this original."),
        );
      }
      verifiedCropDimensions = {
        ...verifiedCropDimensions,
        [media.id]: { width: verified.width, height: verified.height },
      };
    } catch (error) {
      cropVerificationErrors = {
        ...cropVerificationErrors,
        [media.id]:
          error instanceof Error
            ? error.message
            : t(
                "Pandary could not verify trusted dimensions for this original.",
              ),
      };
    } finally {
      verifyingCropMediaIds = verifyingCropMediaIds.filter(
        (id) => id !== media.id,
      );
    }
  }

  function cropImageLoaded(mediaId: string): boolean {
    return loadedCropMediaIds.includes(mediaId);
  }

  function cropImageFailed(mediaId: string): boolean {
    return failedCropMediaIds.includes(mediaId);
  }

  function markCropImageLoaded(mediaId: string): void {
    if (!loadedCropMediaIds.includes(mediaId)) {
      loadedCropMediaIds = [...loadedCropMediaIds, mediaId];
    }
    if (failedCropMediaIds.includes(mediaId)) {
      failedCropMediaIds = failedCropMediaIds.filter((id) => id !== mediaId);
    }
  }

  function markCropImageFailed(mediaId: string): void {
    if (!failedCropMediaIds.includes(mediaId)) {
      failedCropMediaIds = [...failedCropMediaIds, mediaId];
    }
  }

  function beginCrop(index: number, part: SplitPartDraft): void {
    if (busy) return;
    const media = cropSourceMedia(part);
    if (
      !media ||
      !mediaHasTrustedDimensions(media) ||
      !cropImageLoaded(media.id)
    ) {
      status = t(
        "Wait for a dimensioned original photo to load before adding a crop.",
      );
      return;
    }
    part.representativeMediaId = "";
    part.crop = fullSplitCrop(media.id);
    parts = [...parts];
    markSemanticChange();
  }

  function clearCrop(index: number): void {
    if (busy) return;
    const part = parts[index];
    if (!part?.crop) return;
    part.crop = null;
    parts = [...parts];
    markSemanticChange();
  }

  function updateCrop(index: number, rect: SplitCropRect): void {
    if (busy) return;
    const part = parts[index];
    if (!part?.crop) return;
    part.representativeMediaId = "";
    part.crop = { ...part.crop, rect: canonicalSplitCropRect(rect) };
    parts = [...parts];
    markSemanticChange();
  }

  function addPart(): void {
    if (busy || proposalPartCountLocked || parts.length >= MAX_SPLIT_PARTS) {
      return;
    }
    if (effectiveConservedQuantity !== null) {
      const donor = [...parts]
        .map((part, index) => ({
          part,
          index,
          quantity: Number(part.quantity),
        }))
        .filter(({ quantity }) => Number.isInteger(quantity) && quantity > 1)
        .sort((left, right) => right.quantity - left.quantity)[0];
      if (!donor) {
        status = t(
          "Increase a result quantity before adding another quantity-preserving result.",
        );
        return;
      }
      donor.part.quantity = String(donor.quantity - 1);
    }
    parts = [
      ...parts,
      newSplitPartDraft(newUuid(), source, parts.length, {
        quantity: effectiveConservedQuantity !== null ? 1 : null,
      }),
    ];
    markSemanticChange();
  }

  function removePart(index: number): void {
    if (busy || proposalPartCountLocked || parts.length <= MIN_SPLIT_PARTS) {
      return;
    }
    const removed = parts[index];
    if (!removed) return;
    const next = parts.filter((_, position) => position !== index);
    if (effectiveConservedQuantity !== null) {
      const quantity = Number(removed.quantity);
      if (Number.isInteger(quantity) && quantity > 0 && next[0]) {
        next[0].quantity = String((Number(next[0].quantity) || 0) + quantity);
      }
    }
    parts = next;
    markSemanticChange();
  }

  function setInheritSourceFacts(event: Event): void {
    if (busy) return;
    inheritSourceFacts = (event.currentTarget as HTMLInputElement).checked;
    markSemanticChange();
  }

  async function refreshAfterConflict(): Promise<void> {
    try {
      const refreshed = await api<NodeDetail>(`/nodes/${source.id}`);
      operationId = newUuid();
      pinnedExpectedVersion = null;
      status = t(
        "This record changed on another client. Your split draft is still here; review the refreshed record and submit again.",
      );
      await onversionconflict?.(refreshed);
    } catch (error) {
      status =
        error instanceof Error
          ? `${error.message} ${t("Your split draft has been retained.")}`
          : t(
              "The record changed and could not be refreshed. Your split draft has been retained.",
            );
    }
  }

  async function submit(): Promise<void> {
    if (busy) return;
    const validation = validateSplitDraft(parts, {
      activeKinds,
      conservedQuantity: effectiveConservedQuantity,
      cropMedia,
    });
    if (validation) {
      status = validation;
      return;
    }
    if (sourceIneligibleReason) {
      status = sourceIneligibleReason;
      return;
    }

    busy = true;
    onbusychange?.(true);
    status = "";
    try {
      let expectedVersion = pinnedExpectedVersion;
      if (expectedVersion === null) {
        const current = await api<NodeDetail>(`/nodes/${source.id}`);
        const currentEligibility = splitEligibility(current);
        if (currentEligibility) {
          status = currentEligibility;
          await onversionconflict?.(current);
          return;
        }
        expectedVersion = current.version;
        pinnedExpectedVersion = expectedVersion;
      }
      const request = buildNodeSplitRequest(parts, {
        operationId,
        expectedVersion,
        inheritSourceFacts,
        activeKinds,
        conservedQuantity: effectiveConservedQuantity,
        cropMedia,
        note,
        proposalId,
      });
      const result = await api<NodeLineageResult>(`/nodes/${source.id}/split`, {
        method: "POST",
        headers: { "Idempotency-Key": operationId },
        json: request,
      });
      successCount = result.result_node_ids.length;
      status = t(
        "Created {successCount, plural, one {# record} other {# records}}. The source is now historical and its original evidence remains linked to every result.",
        { successCount },
      );
      // This comes from the exact serialized request that succeeded, not the
      // original proposal or the current mutable editor state.
      const submission: SplitSubmissionMetadata = {
        croppedResultCount: request.parts.filter(
          (part) => part.crop !== undefined,
        ).length,
      };
      await onsuccess?.(result, submission);
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        await refreshAfterConflict();
      } else {
        status =
          error instanceof Error
            ? `${error.message} ${t("You can retry with the same split draft.")}`
            : t(
                "Could not split this record. You can retry with the same split draft.",
              );
      }
    } finally {
      busy = false;
      onbusychange?.(false);
    }
  }
</script>

<section class="split-editor" aria-label={t("Split into items")}>
  <header>
    <div>
      <p class="eyebrow">{t("Split into items")}</p>
      <h2>
        {proposalId
          ? t("Review suggested items")
          : t("Create separate item records")}
      </h2>
      <p>
        {t(
          "The source record becomes historical. Every result stays linked to the original capture and its media.",
        )}
      </p>
    </div>
  </header>

  <div class="split-parts">
    {#each parts as part, index (part.id)}
      {@const partImageMedia = availableImageMedia(part)}
      <fieldset class="split-part">
        <legend>{t("Result {index}", { index: index + 1 })}</legend>
        <label class="field name-field">
          <span>{t("Name")}</span>
          <input
            class="input"
            value={part.name}
            maxlength="320"
            disabled={busy}
            oninput={(event) => updatePart(index, "name", textValue(event))}
          />
        </label>
        <label class="field">
          <span>{t("Kind")}</span>
          <select
            class="select"
            value={part.kindKey}
            disabled={busy}
            onchange={(event) => updatePart(index, "kindKey", textValue(event))}
          >
            {#each activeKinds as kind (kind.id)}
              <option value={kind.key}>{kindName(kind.display_name)}</option>
            {/each}
          </select>
        </label>
        <label class="field quantity-field">
          <span
            >{effectiveConservedQuantity === null
              ? t("Quantity (optional)")
              : t("Quantity")}</span
          >
          <input
            class="input"
            type="number"
            min="1"
            max="1000000"
            step="1"
            value={part.quantity}
            disabled={busy}
            oninput={(event) => updatePart(index, "quantity", textValue(event))}
          />
        </label>
        {#if !proposalPartCountLocked && parts.length > MIN_SPLIT_PARTS}
          <button
            class="icon-button remove-part"
            type="button"
            aria-label={t("Remove result {index}", { index: index + 1 })}
            disabled={busy}
            onclick={() => removePart(index)}><Minus size={16} /></button
          >
        {/if}
        <label class="field description-field">
          <span>{t("Description (optional)")}</span>
          <textarea
            class="textarea"
            rows="2"
            maxlength="100000"
            value={part.description}
            disabled={busy}
            oninput={(event) =>
              updatePart(index, "description", textValue(event))}></textarea>
        </label>
        {#if imageMedia.length}
          <div class="cover-field">
            <span>{t("Representative photo (optional)")}</span>
            <small>
              {t(
                "Use an original as-is, or make an optional crop. A crop becomes this result’s representative derivative; the original remains shared evidence for every result.",
              )}
            </small>
            <div class="cover-options">
              <button
                class:selected={!part.representativeMediaId && !part.crop}
                type="button"
                disabled={busy}
                onclick={() => selectAutomaticRepresentative(index)}
                >{t("Automatic")}</button
              >
              {#each partImageMedia as media, mediaPosition (media.id)}
                <button
                  class="photo-option"
                  class:selected={part.representativeMediaId === media.id &&
                    !part.crop}
                  type="button"
                  aria-label={t(
                    "Use original photo {mediaPosition} for result {index}",
                    { mediaPosition: mediaPosition + 1, index: index + 1 },
                  )}
                  disabled={busy}
                  onclick={() => selectOriginalRepresentative(index, media.id)}
                  ><img
                    src={mediaUrl(media.id, "thumbnail")}
                    alt=""
                    loading="lazy"
                  /></button
                >
              {/each}
            </div>

            <div class="crop-source-field">
              <label class="field" for={`crop-source-${part.id}`}>
                <span>{t("Crop source photo")}</span>
                <select
                  id={`crop-source-${part.id}`}
                  class="select"
                  value={selectedCropSource(part)}
                  disabled={busy}
                  onchange={(event) => selectCropSource(part, textValue(event))}
                >
                  <option value="">{t("Choose original evidence")}</option>
                  {#each partImageMedia as media, mediaPosition (media.id)}
                    <option value={media.id}>
                      {media.width && media.height
                        ? t(
                            "Original photo {mediaPosition} · {width} × {height}",
                            {
                              mediaPosition: mediaPosition + 1,
                              width: media.width,
                              height: media.height,
                            },
                          )
                        : t(
                            "Original photo {mediaPosition} · dimensions unavailable",
                            { mediaPosition: mediaPosition + 1 },
                          )}
                    </option>
                  {/each}
                </select>
              </label>
              {#if part.allowedImageMediaIds !== null && !partImageMedia.length}
                <p class="crop-feedback" role="status">
                  {t(
                    "This proposed item has no original photo evidence assigned to it.",
                  )}
                </p>
              {/if}
              {#if cropSourceMedia(part)}
                {@const selectedMedia = cropSourceMedia(part)!}
                {#if !mediaHasTrustedDimensions(selectedMedia)}
                  {#if isVerifyingCropMedia(selectedMedia.id)}
                    <p class="crop-feedback" role="status">
                      {t("Verifying trusted pixel dimensions for cropping…")}
                    </p>
                  {:else}
                    <p class="crop-feedback" role="status">
                      {t(
                        "This original lacks trusted pixel dimensions. Verify it before cropping; browser image dimensions are never used as trusted metadata.",
                      )}
                    </p>
                    <button
                      class="button small"
                      type="button"
                      disabled={busy || isVerifyingCropMedia(selectedMedia.id)}
                      onclick={() => void verifyCropSource(selectedMedia)}
                      >{t("Verify for cropping")}</button
                    >
                    {#if cropVerificationErrors[selectedMedia.id]}
                      <p class="crop-feedback error" role="alert">
                        {cropVerificationErrors[selectedMedia.id]}
                      </p>
                    {/if}
                  {/if}
                {:else if cropImageFailed(selectedMedia.id)}
                  <p class="crop-feedback error" role="alert">
                    {t(
                      "This original could not be loaded for cropping. You can still use it as the unchanged representative photo.",
                    )}
                  </p>
                {:else}
                  <div class="crop-source-preview">
                    <img
                      src={mediaUrl(selectedMedia.id, "original")}
                      alt=""
                      onload={() => markCropImageLoaded(selectedMedia.id)}
                      onerror={() => markCropImageFailed(selectedMedia.id)}
                    />
                    {#if !cropImageLoaded(selectedMedia.id)}
                      <p class="crop-feedback" role="status">
                        {t("Loading original photo for cropping…")}
                      </p>
                    {/if}
                  </div>
                  {#if part.crop?.source_media_id !== selectedMedia.id}
                    <button
                      class="button small"
                      type="button"
                      disabled={busy || !cropImageLoaded(selectedMedia.id)}
                      onclick={() => beginCrop(index, part)}
                      >{t("Crop this original")}</button
                    >
                  {/if}
                {/if}
              {/if}
            </div>

            {#if part.crop}
              {@const cropMediaSource = croppedMedia(part)}
              {#if cropMediaSource && mediaHasTrustedDimensions(cropMediaSource)}
                {@const cropDimensions = cropSourceDimensions(cropMediaSource)!}
                <section
                  class="crop-editor"
                  aria-label={t("Crop original evidence for result {index}", {
                    index: index + 1,
                  })}
                >
                  <header>
                    <div>
                      <strong>{t("Representative crop")}</strong>
                      <p>
                        {t(
                          "Drag the crop or its handles. The source original stays shared evidence.",
                        )}
                      </p>
                    </div>
                    <button
                      class="button small ghost"
                      type="button"
                      disabled={busy}
                      onclick={() => clearCrop(index)}
                      >{t("Use no crop")}</button
                    >
                  </header>
                  {#if cropImageLoaded(cropMediaSource.id)}
                    <CropSurface
                      src={mediaUrl(cropMediaSource.id, "original")}
                      alt={t("Original evidence used for this crop")}
                      sourceWidth={cropDimensions.width}
                      sourceHeight={cropDimensions.height}
                      rect={part.crop.rect}
                      disabled={busy}
                      surfaceLabel={t(
                        "Pointer crop surface for result {index}",
                        { index: index + 1 },
                      )}
                      controlsLabel={t("Crop bounds for result {index}", {
                        index: index + 1,
                      })}
                      onchange={(rect) => updateCrop(index, rect)}
                    />
                  {:else}
                    <p class="crop-feedback" role="status">
                      {t("Loading crop editor…")}
                    </p>
                  {/if}
                </section>
              {:else if !cropMediaSource}
                <p class="crop-feedback error" role="alert">
                  {t(
                    "This saved crop is unavailable because its original evidence is no longer available for this result.",
                  )}
                </p>
              {/if}
            {/if}
          </div>
        {/if}
      </fieldset>
    {/each}
  </div>

  <div class="split-options">
    <label class="check-row">
      <input
        type="checkbox"
        checked={inheritSourceFacts}
        disabled={busy}
        onchange={setInheritSourceFacts}
      />
      <span>
        <strong>{t("Inherit accepted source facts")}</strong>
        <small
          >{t(
            "Shared original evidence is always retained; this controls accepted facts such as tags and attributes.",
          )}</small
        >
      </span>
    </label>
    {#if effectiveConservedQuantity !== null}
      <span
        class:warning={quantityAssigned !== effectiveConservedQuantity}
        class="status-pill"
        >{t(
          "{quantityAssigned} / {effectiveConservedQuantity, plural, one {# unit} other {# units}} assigned",
          { quantityAssigned, effectiveConservedQuantity },
        )}</span
      >
    {/if}
  </div>

  {#if status}
    <p class:success={successCount !== null} class="split-status" role="status">
      {status}
    </p>
  {/if}

  <footer>
    {#if !proposalPartCountLocked}
      <button
        class="button small"
        type="button"
        disabled={busy || parts.length >= MAX_SPLIT_PARTS}
        onclick={addPart}><Plus size={15} /> {t("Add result")}</button
      >
    {/if}
    <span></span>
    <button
      class="button small ghost"
      type="button"
      disabled={busy}
      onclick={oncancel}>{t("Cancel")}</button
    >
    <button
      class="button small primary"
      type="button"
      disabled={busy || Boolean(sourceIneligibleReason)}
      onclick={() => void submit()}
    >
      {#if busy}<LoaderCircle class="spin" size={15} />{:else}<GitFork
          size={15}
        />{/if}
      {successCount === null
        ? t("Confirm {count, plural, one {# result} other {# results}}", {
            count: parts.length,
          })
        : t(
            "Created {successCount, plural, one {# result} other {# results}}",
            { successCount },
          )}
    </button>
  </footer>
</section>

<style>
  .split-editor {
    display: grid;
    gap: 0.75rem;
    max-width: 54rem;
    padding: 0.8rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--raised);
  }
  header p {
    margin: 0.2rem 0 0;
    color: var(--muted);
    font-size: 0.8rem;
  }
  header h2 {
    margin: 0;
    font-size: 1rem;
  }
  .split-parts {
    display: grid;
    gap: 0.6rem;
  }
  .split-part {
    display: grid;
    grid-template-columns: minmax(10rem, 1.25fr) minmax(8rem, 0.8fr) 7rem auto;
    gap: 0.55rem;
    margin: 0;
    padding: 0.65rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
  }
  .split-part legend {
    padding: 0 0.25rem;
    color: var(--muted);
    font-size: 0.68rem;
    font-weight: 720;
    text-transform: uppercase;
  }
  .field {
    display: grid;
    gap: 0.2rem;
    min-width: 0;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .description-field,
  .cover-field {
    grid-column: 1 / -1;
  }
  .remove-part {
    align-self: end;
    margin-bottom: 0.03rem;
    color: var(--danger);
  }
  .cover-field {
    display: grid;
    gap: 0.3rem;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .cover-field > small,
  .crop-editor p {
    margin: 0;
    color: var(--muted);
    font-size: 0.72rem;
    line-height: 1.35;
  }
  .cover-options {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
  }
  .cover-options button {
    min-width: 3.4rem;
    min-height: 2.9rem;
    overflow: hidden;
    padding: 0.18rem;
    border: 1px solid var(--line);
    border-radius: 0.45rem;
    background: var(--raised);
    color: var(--muted);
    font: inherit;
    cursor: pointer;
  }
  .cover-options .photo-option {
    width: 3.4rem;
    height: 2.9rem;
  }
  .cover-options button.selected {
    border-color: var(--accent);
    box-shadow: 0 0 0 1px var(--accent);
    color: var(--ink);
  }
  .cover-options img {
    width: 100%;
    height: 100%;
    border-radius: 0.25rem;
    object-fit: cover;
  }
  .crop-source-field {
    display: grid;
    grid-template-columns: minmax(12rem, 1fr) auto;
    gap: 0.45rem;
    align-items: end;
    padding-top: 0.15rem;
  }
  .crop-source-preview {
    display: none;
  }
  .crop-feedback {
    grid-column: 1 / -1;
    margin: 0;
    color: var(--muted);
    font-size: 0.72rem;
  }
  .crop-feedback.error {
    color: var(--danger);
  }
  .crop-editor {
    display: grid;
    gap: 0.55rem;
    padding: 0.6rem;
    border: 1px solid color-mix(in srgb, var(--accent) 42%, var(--line));
    border-radius: 0.6rem;
    background: color-mix(in srgb, var(--accent-wash) 40%, var(--raised));
  }
  .crop-editor header {
    display: flex;
    align-items: start;
    justify-content: space-between;
    gap: 0.5rem;
  }
  .crop-editor header strong {
    color: var(--ink);
    font-size: 0.78rem;
  }
  .split-options {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.65rem;
  }
  .check-row {
    flex: 1 1 20rem;
  }
  .split-status {
    margin: 0;
    color: var(--danger);
    font-size: 0.8rem;
  }
  .split-status.success {
    color: var(--positive);
  }
  footer {
    display: grid;
    grid-template-columns: auto 1fr auto auto;
    gap: 0.5rem;
    align-items: center;
  }
  @media (max-width: 620px) {
    .split-part {
      grid-template-columns: 1fr 1fr auto;
    }
    .name-field,
    .description-field,
    .cover-field {
      grid-column: 1 / -1;
    }
    .quantity-field {
      grid-column: 2;
    }
    footer {
      grid-template-columns: 1fr 1fr;
    }
    footer > span {
      display: none;
    }
    footer .button {
      justify-content: center;
    }
    .crop-source-field {
      grid-template-columns: 1fr 1fr;
    }
    .crop-source-field > .field,
    .crop-source-field > .crop-feedback {
      grid-column: 1 / -1;
    }
  }
</style>
