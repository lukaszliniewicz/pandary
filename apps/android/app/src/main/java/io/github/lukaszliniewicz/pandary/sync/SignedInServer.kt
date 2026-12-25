package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.text.t

/** Asks the server as the person signed in, for what works online only. */
class SignedInServer(
    private val sessionManager: MobileSessionManager,
    private val apiFactory: (StoredServerSession) -> PandaryPrinterApi = { session ->
        PandaryPrinterApi(
            session.serverUrl,
            session.accessToken,
            client = clientForStoredServerSession(session),
            serverInstanceId = session.serverInstanceId,
        )
    },
) {
    /** Renews the session once when the server no longer takes it. */
    suspend fun <T> ask(action: suspend (PandaryPrinterApi) -> T): T {
        val session = checkNotNull(sessionManager.activeSession()) { t("Sign in first.") }
        return try {
            action(apiFactory(session))
        } catch (error: PandaryApiException) {
            if (error.statusCode != 401) throw error
            val refreshed = sessionManager.refreshAfterUnauthorized(session.accessToken)
                ?: throw error
            action(apiFactory(refreshed))
        }
    }
}
