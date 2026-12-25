package io.github.lukaszliniewicz.pandary.domain

enum class CaptureRecoveryEligibility {
    Candidate,
    PreflightFailed,
}

enum class CaptureRecoveryPreflightFailureCode {
    AppPrivateRootUnavailable,
    OrphanCapture,
    IncompleteCapture,
    UnsupportedCaptureMode,
    MissingRequiredMedia,
    UnexpectedMedia,
    MissingStoredMediaMetadata,
    UnsafeMediaPath,
    SymlinkMediaPath,
    MissingMediaFile,
    NonRegularMediaFile,
    MediaSizeMismatch,
    MediaDigestMismatch,
    UnsupportedMediaMimeType,
    DuplicateMediaContentIdentity,
}

data class CaptureRecoveryPreflightFailure(
    val code: CaptureRecoveryPreflightFailureCode,
    val mediaKind: String? = null,
    val position: Int? = null,
)

/** Minimal, credential-gated summary for a finalized capture from another workspace. */
data class CaptureRecoveryCandidate(
    val sourceWorkspaceId: String,
    val sourceCaptureId: String,
    val sourceLocationId: String,
    val title: String,
    val mode: CaptureMode,
    val createdAt: Long,
    val mediaCount: Int,
    val eligibility: CaptureRecoveryEligibility,
    val preflightFailure: CaptureRecoveryPreflightFailure? = null,
)

data class CaptureRecoveryMediaManifest(
    val id: String,
    val sourceMediaId: String,
    val clientUploadId: String,
    val mediaKind: String,
    val position: Int,
    val mimeType: String,
    val sha256: String,
    val byteSize: Long,
)

data class CaptureRecoveryPlan(
    val id: String,
    val targetWorkspaceId: String,
    val targetLocationId: String,
    val sourceWorkspaceId: String,
    val sourceCaptureId: String,
    val sourceLocationId: String,
    val sourceMode: CaptureMode,
    val sourceTitle: String,
    val sourceTextNote: String?,
    val sourceQuantity: Int?,
    val sourceCreatedAt: Long,
    val sourceManifestSha256: String,
    val targetBatchId: String,
    val targetClientOperationId: String,
    val targetEntryId: String,
    val targetClientEntryId: String,
    val targetNodeId: String,
    val targetObservationId: String,
    val processingIntent: String,
    val state: CaptureRecoveryPlanState,
    val media: List<CaptureRecoveryMediaManifest>,
    val createdAt: Long,
    val updatedAt: Long,
    /** True when this call returned the already-existing immutable plan. */
    val wasExisting: Boolean = false,
)

enum class CaptureRecoveryPlanState {
    Planned,
    PreflightFailed,
    MetadataAccepted,
    Uploading,
    Completed,
    Failed,
    Conflict,
}

class CaptureRecoveryManifestConflictException(val existingPlanId: String) :
    IllegalStateException(
        "This source capture changed after its recovery plan was created. Review it again before retrying.",
    )

class CaptureRecoveryPreflightException(val failure: CaptureRecoveryPreflightFailure) :
    IllegalStateException(
        "This capture is not available for safe recovery (${failure.code.name.lowercase()}).",
    )
