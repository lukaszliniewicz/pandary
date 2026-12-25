package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.category.RemoteCategory

/** Read-only category metadata surface. Category lifecycle stays server-admin-only. */
interface CategoryApi {
    suspend fun categories(
        includeArchived: Boolean = false,
        includeLegacy: Boolean = false,
    ): List<RemoteCategory>
}
