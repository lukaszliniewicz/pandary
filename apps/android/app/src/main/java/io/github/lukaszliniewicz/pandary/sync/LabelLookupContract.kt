package io.github.lukaszliniewicz.pandary.sync

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** The slice of `GET /api/v1/labels/{identifier}` a scan needs; the server scopes it to the session workspace. */
@Serializable
data class RemoteLabelLookup(
    val id: String,
    @SerialName("node_id") val nodeId: String? = null,
    val token: String,
    @SerialName("human_code") val humanCode: String,
    val status: String = "active",
)

interface LabelLookupApi {
    /** Throws [PandaryApiException] with status 404 when no active label matches. */
    suspend fun resolveLabel(identifier: String): RemoteLabelLookup
}
