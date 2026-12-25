package io.github.lukaszliniewicz.pandary.data.category

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * A category is server-owned metadata.  Android can display and select these
 * records, but it intentionally has no offline create, rename, move, archive,
 * or restore operation.
 */
@Serializable
data class RemoteCategory(
    val id: String,
    @SerialName("parent_id") val parentId: String? = null,
    @SerialName("stable_key") val stableKey: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("full_path") val fullPath: List<String> = emptyList(),
    val revision: Int = 1,
    @SerialName("sort_order") val sortOrder: Int = 0,
    @SerialName("archived_at") val archivedAt: String? = null,
    val origin: String = "admin",
    @SerialName("governance_state") val governanceState: String = "governed",
) {
    val canonicalPath: List<String>
        get() = fullPath.ifEmpty { listOf(displayName) }

    val pathLabel: String
        get() = canonicalPath.joinToString(" › ")

    val isActiveGoverned: Boolean
        get() = archivedAt == null && governanceState.equals("governed", ignoreCase = true)
}

/** A bounded, read-only category filter option exposed to Compose. */
data class CategoryFilterOption(
    val id: String,
    val stableKey: String,
    val pathLabel: String,
    val parentId: String?,
    val sortOrder: Int,
) {
    companion object {
        fun from(category: RemoteCategory): CategoryFilterOption? {
            if (!category.isActiveGoverned || category.id.isBlank() ||
                category.stableKey.isBlank()
            ) {
                return null
            }
            return CategoryFilterOption(
                id = category.id,
                stableKey = category.stableKey,
                pathLabel = category.pathLabel,
                parentId = category.parentId,
                sortOrder = category.sortOrder,
            )
        }
    }
}
