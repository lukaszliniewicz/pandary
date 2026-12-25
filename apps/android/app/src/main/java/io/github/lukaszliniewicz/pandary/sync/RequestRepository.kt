package io.github.lukaszliniewicz.pandary.sync

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** Something somebody asked for with a capture, and what an assistant would do about it. */
@Serializable
data class CatalogueRequest(
    val id: String,
    /** waiting for a plan, ready for an answer, or done. */
    val state: String,
    val version: Int,
    val record: RequestRecord,
    @SerialName("photo_ids") val photoIds: List<String> = emptyList(),
    val words: String = "",
    /** This or another phone still sends it, or the server still listens to it. */
    val arriving: Boolean = false,
    val feedback: String? = null,
    val plan: RequestPlan? = null,
    @SerialName("can_undo") val canUndo: Boolean = false,
)

@Serializable
data class RequestRecord(
    val id: String,
    val title: String? = null,
    val code: String? = null,
    @SerialName("photo_id") val photoId: String? = null,
    val place: String? = null,
    val quantity: Int? = null,
)

@Serializable
data class RequestPlan(
    val summary: String,
    val name: String? = null,
    val place: String? = null,
    val parts: List<RequestPart> = emptyList(),
    /** Every other change, in the server's words. */
    val also: List<RequestChange> = emptyList(),
)

@Serializable
data class RequestPart(
    val said: String,
    val sure: Boolean = true,
    val count: Int = 1,
    val record: RequestRecord,
    val others: List<RequestRecord> = emptyList(),
)

@Serializable
data class RequestChange(val record: RequestRecord? = null, val what: String)

@Serializable
internal data class CatalogueRequestList(val items: List<CatalogueRequest> = emptyList())

@Serializable
internal data class RequestAnswer(@SerialName("expected_version") val expectedVersion: Int)

@Serializable
internal data class RequestRun(
    @SerialName("expected_version") val expectedVersion: Int,
    /** For a part, by its position: the record it is. */
    val picks: Map<Int, String>,
)

@Serializable
internal data class RequestReturn(
    @SerialName("expected_version") val expectedVersion: Int,
    val words: String,
)

/** Reads and answers requests. Only a person can answer, and only online. */
interface RequestAnswers {
    suspend fun open(): List<CatalogueRequest>

    suspend fun doIt(request: CatalogueRequest, picks: Map<Int, String>): CatalogueRequest

    suspend fun undo(request: CatalogueRequest): CatalogueRequest

    suspend fun sendBack(request: CatalogueRequest, words: String): CatalogueRequest

    /** Forgets the request. The photo and the words stay on their record. */
    suspend fun drop(request: CatalogueRequest)

    suspend fun thumbnail(photoId: String): ByteArray
}

class RequestRepository(private val server: SignedInServer) : RequestAnswers {
    override suspend fun open(): List<CatalogueRequest> = server.ask { it.openRequests() }

    override suspend fun doIt(request: CatalogueRequest, picks: Map<Int, String>) =
        server.ask { it.runRequest(request.id, RequestRun(request.version, picks)) }

    override suspend fun undo(request: CatalogueRequest) =
        server.ask { it.undoRequest(request.id, RequestAnswer(request.version)) }

    override suspend fun sendBack(request: CatalogueRequest, words: String) =
        server.ask { it.returnRequest(request.id, RequestReturn(request.version, words)) }

    override suspend fun drop(request: CatalogueRequest) =
        server.ask { it.dropRequest(request.id, request.version) }

    override suspend fun thumbnail(photoId: String): ByteArray =
        server.ask { it.thumbnail(photoId) }
}
