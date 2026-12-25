package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.t

/**
 * How far a record has got: on the server or, for a capture still on this phone, on its
 * way there. Rules compare the state; only [label] is worded for people.
 */
enum class RecordState {
    Ready,
    Draft,
    Captured,
    Processing,
    NeedsReview,
    Archived,
    Deleted,
    WaitingToUpload,
    Uploading,
    RetryingUpload,
    Uploaded,
    UploadFailed,
    Conflict,
    Replaced,

    /** One a newer server knows and this app does not. */
    Unknown,
    ;

    val label: String
        get() = when (this) {
            Ready -> t("Ready")
            Draft -> t("Draft")
            Captured -> t("Waiting to be identified")
            Processing -> t("Identifying")
            NeedsReview -> t("Unconfirmed")
            Archived -> t("Archived")
            Deleted -> t("Deleted")
            WaitingToUpload -> t("Waiting to upload")
            Uploading -> t("Uploading")
            RetryingUpload -> t("Retrying upload")
            Uploaded -> t("Uploaded")
            UploadFailed -> t("Upload failed")
            Conflict -> t("Conflict")
            Replaced -> t("Replaced")
            Unknown -> t("Unknown state")
        }

    companion object {
        fun ofServer(state: String): RecordState = when (state.trim().lowercase()) {
            "ready" -> Ready
            "draft" -> Draft
            "captured" -> Captured
            "processing", "enriching" -> Processing
            "review_needed", "needs_review", "pending_review" -> NeedsReview
            "archived" -> Archived
            "deleted", "missing" -> Deleted
            else -> Unknown
        }

        fun of(upload: SyncState): RecordState = when (upload) {
            SyncState.Pending -> WaitingToUpload
            SyncState.Syncing -> Uploading
            SyncState.Retrying -> RetryingUpload
            SyncState.Synced -> Uploaded
            SyncState.Failed -> UploadFailed
            SyncState.Conflict -> Conflict
            SyncState.Superseded -> Replaced
        }
    }
}
