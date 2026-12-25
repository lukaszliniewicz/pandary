package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.toEntity
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Serializes the server fetch and Room replacement as one operation.
 *
 * Holding the lock across the fetch matters: otherwise a background sync can fetch
 * revision N, an administrator can publish N+1, and the older response can win the
 * final cache write after the administration refresh completes.
 */
class AttributeDefinitionCacheCoordinator(database: PandaryDatabase) {
    private val dao = database.pandaryDao()
    private val mutex = Mutex()

    suspend fun refresh(
        workspaceId: String,
        loadValidated: suspend () -> List<RemoteAttributeDefinition>,
    ): List<RemoteAttributeDefinition> = mutex.withLock {
        val definitions = loadValidated()
        dao.replaceAttributeDefinitions(
            workspaceId,
            definitions.map { it.toEntity(workspaceId) },
        )
        definitions
    }
}
