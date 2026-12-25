package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import java.util.Locale
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.withTimeout

/** What a scanned label means for capture. The scan itself never changes workspace. */
sealed interface LabelScanResult {
    /** The record the label is on, when this phone knows it. */
    val nodeId: String? get() = null

    /** Why nothing can be captured into it or shown for it, in words. */
    val problem: String? get() = null

    /** A place or container that can receive captures in the active workspace. */
    data class Destination(val location: LocationNode) : LabelScanResult {
        override val nodeId: String get() = location.id
    }

    /** A label bound to a cached record that is not a container. */
    data class Record(override val nodeId: String, val title: String) : LabelScanResult

    /**
     * A label that is probably Pandary's, which this phone cannot use right now. With a
     * [nodeId], its record is here and can be opened, only not captured into.
     */
    data class NotOnPhone(val message: String, override val nodeId: String? = null) :
        LabelScanResult {
        override val problem: String get() = message
    }

    /** Not a Pandary label, a label from another workspace, or a label that does not exist. */
    data class NotPandary(val message: String) : LabelScanResult {
        override val problem: String get() = message
    }
}

/** The label row the server returned for the active session. */
data class ServerLabelHit(val workspaceId: String, val nodeId: String?)

sealed interface ServerLabelLookup {
    data class Found(val hit: ServerLabelHit) : ServerLabelLookup

    data object NotFound : ServerLabelLookup

    /** No session, offline, rejected credentials or a server error. */
    data object Unavailable : ServerLabelLookup
}

/** A label stored on this phone: its bound node, null while it is not bound to anything. */
data class LocalLabelHit(val nodeId: String?)

interface LabelScanSources {
    fun snapshot(): PandarySnapshot

    suspend fun localLabel(workspaceId: String, code: LabelCode): LocalLabelHit?

    suspend fun serverLabel(code: LabelCode): ServerLabelLookup
}

/**
 * Local Room labels first, then labels in cached catalogue records, then the server, and
 * finally the node's role on this phone. Everything is scoped to the snapshot's active
 * workspace; a server answer from any other workspace is treated as no such label.
 */
class LabelScanResolver(
    private val sources: LabelScanSources,
    private val serverTimeoutMillis: Long = SERVER_TIMEOUT_MILLIS,
) {
    suspend fun resolve(raw: String): LabelScanResult {
        val code = LabelCodeParser.parse(raw) ?: return LabelScanResult.NotPandary(NOT_PANDARY)
        val snapshot = sources.snapshot()
        val workspaceId = snapshot.workspaceId
        if (workspaceId != null) {
            sources.localLabel(workspaceId, code)?.let { local ->
                return local.nodeId?.let { nodeResult(snapshot, it) } ?: UNBOUND
            }
            cachedNodeId(snapshot, code)?.let { return nodeResult(snapshot, it) }
        }
        return when (val remote = lookupOnServer(code)) {
            is ServerLabelLookup.Found -> when {
                remote.hit.workspaceId != workspaceId -> LabelScanResult.NotPandary(NO_SUCH_LABEL)
                remote.hit.nodeId == null -> UNBOUND
                else -> nodeResult(snapshot, remote.hit.nodeId)
            }

            ServerLabelLookup.NotFound -> LabelScanResult.NotPandary(NO_SUCH_LABEL)

            ServerLabelLookup.Unavailable -> LabelScanResult.NotOnPhone(UNKNOWN_OFFLINE)
        }
    }

    private suspend fun lookupOnServer(code: LabelCode): ServerLabelLookup = try {
        withTimeout(serverTimeoutMillis) { sources.serverLabel(code) }
    } catch (_: TimeoutCancellationException) {
        ServerLabelLookup.Unavailable
    } catch (error: CancellationException) {
        throw error
    } catch (_: Exception) {
        ServerLabelLookup.Unavailable
    }

    private fun cachedNodeId(snapshot: PandarySnapshot, code: LabelCode): String? =
        snapshot.syncedNodes.firstOrNull { node ->
            when (code) {
                is LabelCode.Token -> node.searchTerms.any { it.equals(code.canonical, true) }

                is LabelCode.HumanCode ->
                    node.labels.any { it.uppercase(Locale.ROOT) == code.code }
            }
        }?.id

    private fun nodeResult(snapshot: PandarySnapshot, nodeId: String): LabelScanResult {
        snapshot.captureDestinations.firstOrNull { it.id == nodeId }?.let {
            return LabelScanResult.Destination(it)
        }
        val node = snapshot.syncedNodes.firstOrNull { it.id == nodeId }
            ?: return LabelScanResult.NotOnPhone(RECORD_NOT_CACHED)
        if (!node.isVisible) return LabelScanResult.NotPandary(NO_LONGER_AVAILABLE)
        if (node.isContainer) {
            return LabelScanResult.NotOnPhone(
                if (node.displayTitle == null) PLACE_WITHOUT_NAME else RECORD_NOT_CACHED,
                node.id,
            )
        }
        return LabelScanResult.Record(
            nodeId = node.id,
            title = node.displayTitle ?: kindName(node.kindLabel),
        )
    }

    companion object {
        const val SERVER_TIMEOUT_MILLIS = 5_000L
        val NOT_PANDARY: String
            get() = t("That does not look like a Pandary label.")

        val NO_SUCH_LABEL: String
            get() = t("No label like that exists in this workspace.")

        val UNKNOWN_OFFLINE: String
            get() = t(
                "This label is not stored on this phone, and the server could not be reached to check it.",
            )

        val RECORD_NOT_CACHED: String
            get() = t("This label is known, but its record has not reached this phone yet.")

        val PLACE_WITHOUT_NAME: String
            get() = t(
                "This label is on something without a name yet. Give it one to file things there.",
            )

        val NO_LONGER_AVAILABLE: String
            get() = t("The record on this label has been archived or deleted.")

        private val UNBOUND: LabelScanResult
            get() = LabelScanResult.NotPandary(
                t("This label is not attached to anything yet."),
            )
    }
}
