package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.PrintingDao
import io.github.lukaszliniewicz.pandary.domain.LabelCode
import io.github.lukaszliniewicz.pandary.domain.LabelScanSources
import io.github.lukaszliniewicz.pandary.domain.LocalLabelHit
import io.github.lukaszliniewicz.pandary.domain.PandarySnapshot
import io.github.lukaszliniewicz.pandary.domain.ServerLabelHit
import io.github.lukaszliniewicz.pandary.domain.ServerLabelLookup
import io.github.lukaszliniewicz.pandary.sync.LabelLookupApi
import io.github.lukaszliniewicz.pandary.sync.MobileSessionManager
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import io.github.lukaszliniewicz.pandary.sync.clientForStoredServerSession
import kotlinx.coroutines.CancellationException

/** Room, the live snapshot and the authenticated API behind [LabelScanResolver]. */
class AndroidLabelScanSources(
    private val snapshot: () -> PandarySnapshot,
    private val printingDao: PrintingDao,
    private val activeSession: suspend () -> StoredServerSession?,
    private val apiFactory: (StoredServerSession) -> LabelLookupApi,
) : LabelScanSources {
    constructor(
        snapshot: () -> PandarySnapshot,
        printingDao: PrintingDao,
        sessionManager: MobileSessionManager,
    ) : this(
        snapshot = snapshot,
        printingDao = printingDao,
        activeSession = sessionManager::activeSession,
        apiFactory = { session ->
            PandaryPrinterApi(
                session.serverUrl,
                session.accessToken,
                client = clientForStoredServerSession(session),
                serverInstanceId = session.serverInstanceId,
            )
        },
    )

    override fun snapshot(): PandarySnapshot = snapshot.invoke()

    override suspend fun localLabel(workspaceId: String, code: LabelCode): LocalLabelHit? {
        val label = when (code) {
            is LabelCode.Token -> printingDao.getActiveLabelByToken(workspaceId, code.canonical)
            is LabelCode.HumanCode -> printingDao.getActiveLabelByHumanCode(workspaceId, code.code)
        }
        return label?.let { LocalLabelHit(it.nodeId) }
    }

    override suspend fun serverLabel(code: LabelCode): ServerLabelLookup {
        val session = try {
            activeSession()
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            null
        }
        if (session == null || session.mustChangePassword || session.workspaceId.isBlank()) {
            return ServerLabelLookup.Unavailable
        }
        val identifier = when (code) {
            is LabelCode.Token -> code.canonical
            is LabelCode.HumanCode -> code.code
        }
        return try {
            val label = apiFactory(session).resolveLabel(identifier)
            if (label.status != "active") {
                ServerLabelLookup.NotFound
            } else {
                ServerLabelLookup.Found(ServerLabelHit(session.workspaceId, label.nodeId))
            }
        } catch (error: CancellationException) {
            throw error
        } catch (error: PandaryApiException) {
            if (error.statusCode ==
                404
            ) {
                ServerLabelLookup.NotFound
            } else {
                ServerLabelLookup.Unavailable
            }
        } catch (_: Exception) {
            ServerLabelLookup.Unavailable
        }
    }
}
