package io.github.lukaszliniewicz.pandary.sync

import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** What a link to a record could show, as the server words it. Suggested parts start ticked. */
@Serializable
data class ShareOptions(
    /** The name a link shows. It can differ from the one here, which may be a suggestion. */
    val title: String? = null,
    val kind: String = "Item",
    val description: String? = null,
    val book: ShareBook? = null,
    val photos: List<SharePhoto> = emptyList(),
    val properties: List<ShareProperty> = emptyList(),
)

@Serializable
data class ShareBook(
    val subtitle: String? = null,
    val authors: List<String> = emptyList(),
    val publisher: String? = null,
    val published: String? = null,
    val isbn: String? = null,
)

@Serializable
data class SharePhoto(val id: String, val suggested: Boolean)

@Serializable
data class ShareProperty(
    val key: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("value_type") val valueType: String,
    val text: String,
    val suggested: Boolean,
)

@Serializable
data class ShareLinkRequest(
    val description: Boolean,
    val book: Boolean,
    @SerialName("photo_ids") val photoIds: List<String>,
    @SerialName("property_keys") val propertyKeys: List<String>,
    val days: Int,
)

@Serializable
data class ShareLink(
    val id: String,
    @SerialName("expires_at") val expiresAt: String,
    @SerialName("opened_count") val openedCount: Int = 0,
)

@Serializable
internal data class ShareLinkList(val items: List<ShareLink> = emptyList())

/** A new link. The address is known only now: the server keeps a fingerprint of it. */
@Serializable
data class CreatedShareLink(val link: ShareLink, val url: String)

/** Links that show one record to somebody without an account. */
interface RecordSharing {
    /** What can be shared, and the links of the record that work now. */
    suspend fun read(nodeId: String): Pair<ShareOptions, List<ShareLink>>

    suspend fun create(nodeId: String, request: ShareLinkRequest): CreatedShareLink

    /** Also succeeds for a link that has ended already. */
    suspend fun stop(linkId: String)

    /** A photo in small, for one that is not on this phone. */
    suspend fun thumbnail(photoId: String): ByteArray
}

/** Works online only and keeps nothing on the phone, least of all a link. */
class ShareRepository(private val server: SignedInServer) : RecordSharing {
    override suspend fun read(nodeId: String): Pair<ShareOptions, List<ShareLink>> =
        server.ask { api ->
            coroutineScope {
                val options = async { api.shareOptions(nodeId) }
                val links = async { api.shareLinks(nodeId) }
                options.await() to links.await()
            }
        }

    override suspend fun create(nodeId: String, request: ShareLinkRequest): CreatedShareLink =
        server.ask { it.createShareLink(nodeId, request) }

    override suspend fun stop(linkId: String) = server.ask { api ->
        try {
            api.stopShareLink(linkId)
        } catch (error: PandaryApiException) {
            if (error.statusCode != 404) throw error
        }
    }

    override suspend fun thumbnail(photoId: String): ByteArray =
        server.ask { it.thumbnail(photoId) }
}
