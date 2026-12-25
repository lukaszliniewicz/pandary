package io.github.lukaszliniewicz.pandary.domain

// What this phone may offer for a record. The server still decides; these only keep the
// record page from offering something that cannot work here.

internal fun CatalogueEntry.canEditCanonicalOnThisPhone(cachedOnDevice: Boolean): Boolean =
    cachedOnDevice && source == CatalogueEntrySource.Canonical &&
        !isArchived && !isDeleted

internal fun CatalogueEntry.canShowAttributePropertiesOnThisPhone(
    cachedOnDevice: Boolean,
): Boolean =
    canEditCanonicalOnThisPhone(cachedOnDevice) && isCachedCanonical && hasValidCachedDetail

internal fun CatalogueEntry.canManageCanonicalLifecycleOnThisPhone(
    cachedOnDevice: Boolean,
): Boolean = cachedOnDevice && source == CatalogueEntrySource.Canonical && !isDeleted

internal fun CatalogueEntry.canMoveCanonicalOnThisPhone(cachedOnDevice: Boolean): Boolean =
    canEditCanonicalOnThisPhone(cachedOnDevice) && isItem && isCachedCanonical

internal fun CatalogueEntry.canStartManualSplitOnThisPhone(cachedOnDevice: Boolean): Boolean =
    canEditCanonicalOnThisPhone(cachedOnDevice) && isItem && isCachedCanonical &&
        hasValidCachedDetail && (version ?: 0) >= 1

internal fun CatalogueEntry.canProcessCanonicalOnThisPhone(cachedOnDevice: Boolean): Boolean =
    cachedOnDevice && source == CatalogueEntrySource.Canonical && !isArchived && !isDeleted &&
        (
            state == RecordState.Captured ||
                (state in setOf(RecordState.Ready, RecordState.NeedsReview) && !isStructural)
            ) &&
        processingObservationIds.isNotEmpty()

internal fun CatalogueEntry.canRequestReclassificationOnThisPhone(
    cachedOnDevice: Boolean,
): Boolean = cachedOnDevice && source == CatalogueEntrySource.Canonical && isCachedCanonical &&
    !isArchived && !isDeleted && state == RecordState.Ready &&
    evidenceImages.isNotEmpty()

internal fun CatalogueEntry.canQueueLabelOnThisPhone(cachedOnDevice: Boolean): Boolean =
    cachedOnDevice && source == CatalogueEntrySource.Canonical && isCachedCanonical &&
        !isArchived && !isDeleted

internal fun CatalogueEntry.canChooseRepresentativeMediaOnThisPhone(
    cachedOnDevice: Boolean,
): Boolean = source == CatalogueEntrySource.Canonical && cachedOnDevice && isCachedCanonical &&
    !isArchived && !isDeleted &&
    (
        evidenceImages.isNotEmpty() || representativeMediaSource in setOf(
            "manual",
            "unknown",
        ) ||
            hasStoredCoverSelection()
        )

/** A generated crop is an automatic selection, but it is not the original fallback. */
internal fun CatalogueEntry.usesAutomaticOriginalCover(): Boolean =
    (representativeMediaId == null && representativeMediaSource in setOf(null, "automatic")) ||
        (
            representativeMediaSource == "automatic" &&
                evidenceImages.any { it.mediaId == representativeMediaId }
            )

internal fun CatalogueEntry.hasStoredCoverSelection(): Boolean =
    representativeMediaId != null && !usesAutomaticOriginalCover()
