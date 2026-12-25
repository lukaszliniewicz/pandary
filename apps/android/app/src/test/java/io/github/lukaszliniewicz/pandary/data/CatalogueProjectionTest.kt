package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.CollectionEntity
import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionMembershipEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeState
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.SyncedCatalogueNode
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeKind
import io.github.lukaszliniewicz.pandary.sync.RemoteProcessingSummary
import io.github.lukaszliniewicz.pandary.sync.RemoteProcessingSummaryRun
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueProjectionTest {
    @Test
    fun savedEvidenceUsesTheVisibleAcceptedBookTitleWhenNoProvisionalNameExists() {
        val detail = imageDetail(emptyList()).copy(
            provisionalName = null,
            kind = RemoteNodeKind("book", "Book"),
            book = buildJsonObject {
                put("title", "  A little book  ")
                put("review_state", "accepted")
            },
        )
        assertEquals("A little book", detail.cachedCatalogueTitle(null))
        assertEquals("A manual name", detail.cachedCatalogueTitle("A manual name"))
        assertNull(
            detail.copy(
                book = buildJsonObject {
                    put("title", "Unreviewed candidate")
                    put("review_state", "pending")
                },
            ).cachedCatalogueTitle(null),
        )
    }

    @Test
    fun readyAndNeedsReviewProcessingSourcesRequireLiteralServerEligibility() {
        val first = "00000000-0000-0000-0000-000000000101"
        val second = "00000000-0000-0000-0000-000000000102"
        fun observation(id: String, flag: JsonElement?) = buildJsonObject {
            put("id", id)
            if (flag != null) put("processing_eligible", flag)
        }
        val observations = listOf(
            observation(first, JsonPrimitive(true)),
            observation("00000000-0000-0000-0000-000000000103", JsonPrimitive(false)),
            observation("00000000-0000-0000-0000-000000000104", null),
            observation("00000000-0000-0000-0000-000000000105", JsonNull),
            observation("00000000-0000-0000-0000-000000000106", JsonPrimitive("true")),
            observation("not-a-uuid", JsonPrimitive(true)),
            observation(first, JsonPrimitive(true)),
            observation(second, JsonPrimitive(true)),
        )
        for (state in listOf("ready", "needs_review")) {
            val detail = imageDetail(observations).copy(recordState = state)
            assertEquals(listOf(first, second), detail.processableObservationIds())
            // A place's own later evidence follows the server's flag like any record's.
            assertEquals(
                listOf(first, second),
                detail.copy(kind = RemoteNodeKind("shelf", "Shelf", isStructural = true))
                    .processableObservationIds(),
            )
            assertEquals(
                listOf(first, second),
                detail.copy(kind = RemoteNodeKind("shelf", "Shelf"))
                    .processableObservationIds(),
            )
        }
        for (state in listOf("archived", "deleted", "missing", "unknown")) {
            assertTrue(
                imageDetail(observations).copy(recordState = state)
                    .processableObservationIds().isEmpty(),
            )
        }
        assertTrue(
            imageDetail(observations).copy(archivedAt = "2026-10-12T10:00:00Z")
                .processableObservationIds().isEmpty(),
        )
    }

    @Test
    fun capturedProcessingSourcesRetainTheOldServerFallbackAndStableOrder() {
        val first = "00000000-0000-0000-0000-000000000101"
        val second = "00000000-0000-0000-0000-000000000102"
        val detail = imageDetail(
            listOf(
                buildJsonObject { put("id", first) },
                buildJsonObject { put("id", "not-a-uuid") },
                buildJsonObject {
                    put("id", second)
                    put("processing_eligible", false)
                },
                buildJsonObject { put("id", first) },
            ),
        ).copy(recordState = "captured")
        assertEquals(listOf(first, second), detail.processableObservationIds())
    }

    @Test
    fun moneySurvivesCacheRoundTripAndKeepsEstimatesDistinctFromPendingSuggestions() {
        val purchase = buildJsonObject {
            put("amount", "123456789012.1234")
            put("currency", "USD")
            put("basis", "user_provided")
        }
        val resale = buildJsonObject {
            put("amount", "75.00")
            put("currency", "PLN")
            put("basis", "estimate")
            put("as_of", "2026-10-10")
            put("notes", "Approximate, used condition.")
        }
        fun attributes(resaleState: String) = listOf(
            buildJsonObject {
                put("key", "purchase_price")
                put("display_name", "Purchase price")
                put("value", purchase)
                put("review_state", "accepted")
            },
            buildJsonObject {
                put("key", "resale_value")
                put("display_name", "Resale value")
                put("value", resale)
                put("source_kind", "model")
                put("confidence", 0.55)
                put("review_state", resaleState)
            },
        )
        val detail = cropDetail(
            "money-node",
            buildJsonObject {
            },
        ).copy(attributes = attributes("proposed"))
        val cached = detail.toSyncedEntity()
        val restored = PrinterJson.format.decodeFromString<RemoteNodeDetail>(cached.detailJson)
        assertEquals(resale, restored.attributes[1]["value"])
        val pending = projectSyncedCatalogueNodes(listOf(cached), emptyList()).single()
        assertEquals("123456789012.1234 USD · User-provided", pending.facts.single().value)
        assertEquals(purchase, pending.attributeValues.single().value)
        assertEquals("75.00 PLN · Estimate · 2026-10-10", pending.suggestions.single().value)
        assertEquals(0.55, pending.suggestions.single().confidence!!, 0.001)
        val accepted = projectSyncedCatalogueNodes(
            listOf(detail.copy(attributes = attributes("accepted")).toSyncedEntity()),
            emptyList(),
        ).single()
        assertTrue(accepted.suggestions.isEmpty())
        assertEquals(
            resale,
            accepted.attributeValues.first {
                it.stableKey == "resale_value"
            }.value,
        )
        assertEquals(
            "75.00 PLN · Estimate · 2026-10-10",
            accepted.facts.first { it.key == "resale_value" }.value,
        )
    }

    @Test
    fun keepsProposedValuesOutOfPropertiesAndExposesServerProcessingSummary() {
        val detail = RemoteNodeDetail(
            id = "node-1",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = null,
            description = null,
            recordState = "captured",
            version = 1,
            properties = buildJsonObject {},
            attributes = listOf(
                buildJsonObject {
                    put("key", "material")
                    put("display_name", "Material")
                    put("value", "steel")
                    put("review_state", "accepted")
                },
                buildJsonObject {
                    put("key", "colour")
                    put("display_name", "Colour")
                    put("value", "invented blue")
                    put("source_kind", "model")
                    put("review_state", "proposed")
                },
            ),
            fieldValues = listOf(
                buildJsonObject {
                    put("field_key", "ocr_text")
                    put("display_name", "OCR")
                    put("value", "Unclassified photo")
                    put("source", "model")
                    put("confidence", 0.42)
                    put("review_state", "proposed")
                },
                buildJsonObject {
                    put("field_key", "serial")
                    put("display_name", "Serial")
                    put("value", "A-12")
                    put("review_state", "accepted")
                },
                buildJsonObject {
                    put("field_key", "future_classifier_value")
                    put("display_name", "Future classifier")
                    put("value", "must not be canonical")
                    put("review_state", "future_state")
                },
            ),
            taxons = listOf(
                buildJsonObject {
                    put("taxon_id", "category-tools")
                    put("stable_key", "tools")
                    put("display_name", "Tools")
                    putJsonArray("full_path") {
                        add(JsonPrimitive("Tools"))
                    }
                    put("governance_state", "governed")
                    put("origin", "admin")
                    put("review_state", "accepted")
                },
                buildJsonObject {
                    put("taxon_id", "category-legacy")
                    put("stable_key", "legacy-tools")
                    put("display_name", "Old tools")
                    putJsonArray("full_path") {
                        add(JsonPrimitive("Legacy"))
                        add(JsonPrimitive("Old tools"))
                    }
                    put("governance_state", "legacy")
                    put("origin", "legacy")
                    put("archived_at", "2026-08-20T00:00:00Z")
                    put("review_state", "edited")
                },
                buildJsonObject {
                    put("display_name", "Invented taxonomy")
                    put("source_kind", "model")
                    put("review_state", "proposed")
                },
            ),
            tags = listOf(
                buildJsonObject {
                    put("name", "canonical-tag")
                    put("review_state", "accepted")
                },
                buildJsonObject {
                    put("name", "invented-tag")
                    put("source_kind", "model")
                    put("review_state", "proposed")
                },
            ),
            book = buildJsonObject {
                put("title", "Invented book")
                put("subtitle", "Invented subtitle")
                put("source_kind", "model")
                put("review_state", "proposed")
            },
            processingSummary = RemoteProcessingSummary(
                activeRun = RemoteProcessingSummaryRun(
                    id = "0198ca25-1111-7000-8000-000000000001",
                    state = "running",
                    source = "ingestion",
                    origin = "automatic",
                ),
            ),
            createdAt = "2026-08-21T10:00:00Z",
            updatedAt = "2026-08-21T10:01:00Z",
            archivedAt = null,
        )
        val projected = projectSyncedCatalogueNodes(
            listOf(detail.toSyncedEntity()),
            emptyList(),
        ).single()

        assertEquals(listOf("material", "serial"), projected.facts.map { it.key }.sorted())
        assertEquals(listOf("material"), projected.attributeValues.map { it.stableKey })
        assertEquals(listOf("canonical-tag"), projected.tags)
        assertEquals(
            listOf(
                "book_subtitle",
                "book_title",
                "colour",
                "future_classifier_value",
                "ocr_text",
                "tag",
                "taxonomy",
            ),
            projected.suggestions.map { it.key }.sorted(),
        )
        assertTrue(projected.facts.none { it.key.startsWith("book_") })
        assertEquals(
            "Unclassified photo",
            projected.suggestions.first {
                it.key == "ocr_text"
            }.value,
        )
        assertTrue("Invented taxonomy" !in projected.searchTerms)
        assertTrue("Tools" in projected.searchTerms)
        assertTrue("Old tools" !in projected.searchTerms)
        assertEquals("running", projected.processingSummary?.activeRun?.state)
        assertNull(projected.processingSummary?.latestRun)
        assertEquals(
            listOf("Tools"),
            projected.categories.filter {
                it.isCanonical
            }.map { it.pathLabel },
        )
        assertEquals(
            listOf("Legacy › Old tools"),
            projected.categories.filter { it.isHistorical }.map { it.pathLabel },
        )
        assertTrue(projected.categories.none { it.isProposed && it.pathLabel == "Tools" })
    }

    @Test
    fun projectsTheCachedServerDetailWithoutInventingMissingFields() {
        val detail = RemoteNodeDetail(
            id = "node-1",
            parentId = "shelf-1",
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Red adjustable wrench",
            description = "A medium adjustable wrench",
            recordState = "ready",
            version = 4,
            properties = buildJsonObject { },
            breadcrumb = listOf(
                buildJsonObject {
                    put("id", "house-1")
                    put("name", "House")
                    put("kind_key", "place")
                },
                buildJsonObject {
                    put("id", "shelf-1")
                    put("name", "Workbench shelf")
                    put("kind_key", "shelf")
                },
                buildJsonObject {
                    put("id", "node-1")
                    put("name", "Red adjustable wrench")
                    put("kind_key", "item")
                },
            ),
            observations = listOf(
                buildJsonObject {
                    putJsonArray("media") {
                        add(
                            buildJsonObject {
                                put("id", "media-2")
                                put("url", "/api/v1/media/media-2/content")
                            },
                        )
                    }
                },
            ),
            attributes = listOf(
                buildJsonObject {
                    put("key", "quantity")
                    put("display_name", "Quantity")
                    put("value", 3)
                    put("review_state", "accepted")
                },
                buildJsonObject {
                    put("key", "colour")
                    put("display_name", "Colour")
                    put("value", "red")
                    put("review_state", "accepted")
                },
            ),
            tags = listOf(
                buildJsonObject {
                    put("name", "plumbing")
                    put("review_state", "accepted")
                },
            ),
            labels = listOf(
                buildJsonObject {
                    put("token", "019fcafe-token")
                    put("human_code", "WRNCH-00001-X")
                    put("status", "active")
                },
            ),
            representativeMediaId = "media-2",
            createdAt = "2026-08-08T10:00:00Z",
            updatedAt = "2026-08-08T10:01:00Z",
            archivedAt = null,
        )
        val entity = SyncedNodeEntity(
            id = "node-1",
            workspaceId = "workspace-1",
            parentId = "shelf-1",
            kindKey = "item",
            title = "Red adjustable wrench",
            recordState = "ready",
            version = 4,
            representativeMediaId = "media-2",
            detailJson = PrinterJson.format.encodeToString(detail),
            updatedAt = 1234L,
        )
        val localMedia = MediaUploadEntity(
            id = "upload-2",
            workspaceId = "workspace-1",
            captureId = "node-1",
            mediaKind = "photo",
            position = 1,
            path = "/phone/second.jpg",
            mimeType = "image/jpeg",
            serverMediaId = "media-2",
            state = SyncState.Synced.name,
            createdAt = 100L,
            updatedAt = 200L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), listOf(localMedia)).single()

        assertEquals("shelf-1", projected.parentId)
        assertEquals("House › Workbench shelf", projected.locationBreadcrumb)
        assertEquals(3, projected.quantity)
        assertEquals("/api/v1/media/media-2/content", projected.representativeMediaUrl)
        assertEquals("/phone/second.jpg", projected.localRepresentativePath)
        assertEquals(listOf("WRNCH-00001-X"), projected.labels)
        assertEquals(listOf("plumbing"), projected.tags)
        assertEquals("red", projected.facts.single { it.key == "colour" }.value)
        assertEquals(listOf("019fcafe-token"), projected.searchTerms)
    }

    @Test
    fun currentUnarchivedCollectionOverridesRetainedMembershipArchiveMetadata() {
        val detail = RemoteNodeDetail(
            id = "node-collections",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Cable",
            description = null,
            recordState = "ready",
            version = 1,
            properties = buildJsonObject {},
            createdAt = "2026-08-21T10:00:00Z",
            updatedAt = "2026-08-21T10:01:00Z",
            archivedAt = null,
        )
        val membership = NodeCollectionMembershipEntity(
            authorityKey = "authority-a",
            workspaceId = "workspace-1",
            nodeId = detail.id,
            collectionId = "collection-1",
            collectionName = "Workshop",
            collectionArchivedAt = 1234L,
            acceptedAt = 2000L,
        )
        val current = CollectionEntity(
            authorityKey = "authority-a",
            workspaceId = "workspace-1",
            id = "collection-1",
            displayName = "Workshop",
            version = 2,
            archivedAt = null,
            updatedAt = 3000L,
        )

        val projected = projectSyncedCatalogueNodes(
            entities = listOf(detail.toSyncedEntity()),
            mediaUploads = emptyList(),
            collectionMemberships = listOf(membership),
            collectionCache = listOf(current),
        ).single()

        assertNull(projected.collections.single().archivedAt)
    }

    @Test
    fun cropDeliveryProjectionAcceptsOnlyCompleteKnownStatesAndKeepsRawFailures() {
        val expectedStates = listOf(
            CatalogueCropDerivativeState.Pending to cropStatus("pending"),
            CatalogueCropDerivativeState.Ready to cropStatus(
                state = "ready",
                derivativeMediaId = "0198ca25-1111-7000-8000-000000000013",
                activeRepresentative = JsonPrimitive(true),
            ),
            CatalogueCropDerivativeState.Fallback to cropStatus("fallback"),
            CatalogueCropDerivativeState.Superseded to cropStatus("superseded"),
        )

        expectedStates.forEachIndexed { index, (expectedState, status) ->
            val detail = cropDetail("crop-$index", status)
            val projected = projectSyncedCatalogueNodes(
                listOf(detail.toSyncedEntity()),
                emptyList(),
            ).single()

            assertEquals(expectedState, projected.cropDerivativeStatus?.state)
        }

        val malformed = cropDetail(
            id = "crop-malformed",
            status = cropStatus(
                state = "ready",
                derivativeMediaId = "0198ca25-1111-7000-8000-000000000013",
                activeRepresentative = JsonPrimitive("not-a-boolean"),
            ),
        )
        val malformedEntity = malformed.toSyncedEntity()
        val malformedProjection = projectSyncedCatalogueNodes(
            listOf(malformedEntity),
            emptyList(),
        ).single()
        val unknown = cropDetail("crop-unknown", cropStatus("newer-server-state"))
        val unknownEntity = unknown.toSyncedEntity()

        assertNull(malformedProjection.cropDerivativeStatus)
        assertNull(
            projectSyncedCatalogueNodes(
                listOf(unknownEntity),
                emptyList(),
            ).single().cropDerivativeStatus,
        )
        assertTrue(malformedEntity.detailJson.contains("not-a-boolean"))
        assertTrue(unknownEntity.detailJson.contains("newer-server-state"))
    }

    @Test
    fun photoOrderPreservesValidAndMalformedRawJsonAcrossRoundTrips() {
        val detail = imageDetail(observations = emptyList())
        val validOrder = JsonArray(
            listOf(
                JsonPrimitive("00000000-0000-0000-0000-000000000201"),
                JsonPrimitive("00000000-0000-0000-0000-000000000202"),
            ),
        )
        val validJson = PrinterJson.format.encodeToString(detail.copy(photoOrder = validOrder))
        val validWireDetail = PrinterJson.format.parseToJsonElement(validJson).jsonObject

        assertEquals(validOrder, validWireDetail["photo_order"])
        assertEquals(
            validOrder,
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(validJson).photoOrder,
        )

        val malformedOrder = buildJsonObject {
            put("format", "future-order-v2")
            putJsonArray("entries") {
                add(JsonPrimitive(3))
                add(JsonPrimitive("not-a-canonical-uuid"))
            }
        }
        val malformedJson =
            PrinterJson.format.encodeToString(detail.copy(photoOrder = malformedOrder))
        val malformedWireDetail = PrinterJson.format.parseToJsonElement(malformedJson).jsonObject

        assertEquals(malformedOrder, malformedWireDetail["photo_order"])
        assertEquals(
            malformedOrder,
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(malformedJson).photoOrder,
        )
    }

    @Test
    fun imageLocalCropMetadataRequiresOneMatchingWorkspaceSyncedUpload() {
        val nodeId = "00000000-0000-0000-0000-000000000101"
        val mediaId = "00000000-0000-0000-0000-000000000201"
        val detail = RemoteNodeDetail(
            id = nodeId,
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Camera evidence",
            description = null,
            recordState = "ready",
            version = 4,
            properties = buildJsonObject { },
            observations = listOf(
                buildJsonObject {
                    put("id", "00000000-0000-0000-0000-000000000301")
                    putJsonArray("media") {
                        add(
                            buildJsonObject {
                                put("id", mediaId)
                                put("mime_type", "image/jpeg")
                            },
                        )
                    }
                },
            ),
            createdAt = "2026-08-14T10:00:00Z",
            updatedAt = "2026-08-14T10:00:00Z",
            archivedAt = null,
        )
        val entity = SyncedNodeEntity(
            id = nodeId,
            workspaceId = "workspace-a",
            parentId = null,
            kindKey = "item",
            title = "Camera evidence",
            recordState = "ready",
            version = 4,
            detailJson = PrinterJson.format.encodeToString(detail),
            updatedAt = 1L,
        )
        fun upload(
            id: String,
            workspace: String,
            state: String,
            mediaKind: String = "photo",
            mimeType: String = "image/jpeg",
        ) = MediaUploadEntity(
            id = id,
            workspaceId = workspace,
            captureId = nodeId,
            mediaKind = mediaKind,
            position = 0,
            path = "/phone/captures/photos/original.jpg",
            mimeType = mimeType,
            sha256 = "c".repeat(64),
            byteSize = 42L,
            serverMediaId = mediaId,
            state = state,
            createdAt = 1L,
            updatedAt = 1L,
        )

        val projected = projectSyncedCatalogueNodes(
            listOf(entity),
            listOf(
                upload(
                    "00000000-0000-0000-0000-000000000401",
                    "workspace-a",
                    SyncState.Synced.name,
                ),
                upload(
                    "00000000-0000-0000-0000-000000000402",
                    "workspace-b",
                    SyncState.Synced.name,
                ),
                upload("00000000-0000-0000-0000-000000000403", "workspace-a", "Pending"),
            ),
        ).single().evidenceImages.single()

        assertEquals("00000000-0000-0000-0000-000000000401", projected.localUploadId)
        assertEquals("/phone/captures/photos/original.jpg", projected.localPath)
        assertEquals("c".repeat(64), projected.localSha256)
        assertEquals(42L, projected.localByteSize)

        val wrongKind = projectSyncedCatalogueNodes(
            listOf(entity),
            listOf(
                upload(
                    "00000000-0000-0000-0000-000000000404",
                    "workspace-a",
                    SyncState.Synced.name,
                    mediaKind = "audio",
                    mimeType = "audio/mp4",
                ),
            ),
        ).single().evidenceImages.single()
        assertNull(wrongKind.localUploadId)
        assertNull(wrongKind.localPath)
    }

    @Test
    fun photoOrderMovesRequestedImagesAndKeepsTheirSourceIdentity() {
        val firstObservationId = "00000000-0000-0000-0000-000000000301"
        val secondObservationId = "00000000-0000-0000-0000-000000000302"
        val firstMediaId = "00000000-0000-0000-0000-000000000401"
        val secondMediaId = "00000000-0000-0000-0000-000000000402"
        val preferredMediaId = "00000000-0000-0000-0000-000000000403"
        val detail = imageDetail(
            observations = listOf(
                imageObservation(
                    firstObservationId,
                    imageMedia(firstMediaId, position = 7),
                    imageMedia(secondMediaId, position = 2),
                ),
                imageObservation(
                    secondObservationId,
                    imageMedia(preferredMediaId, position = 11),
                ),
            ),
            photoOrder = JsonArray(
                listOf(JsonPrimitive(preferredMediaId), JsonPrimitive(firstMediaId)),
            ),
        )
        val localUpload = MediaUploadEntity(
            id = "00000000-0000-0000-0000-000000000501",
            workspaceId = "workspace-1",
            captureId = detail.id,
            mediaKind = "photo",
            position = 11,
            path = "/phone/preferred.jpg",
            mimeType = "image/jpeg",
            sha256 = "d".repeat(64),
            byteSize = 53L,
            serverMediaId = preferredMediaId,
            state = SyncState.Synced.name,
            createdAt = 1L,
            updatedAt = 2L,
        )

        val projected = projectSyncedCatalogueNodes(
            listOf(detail.toSyncedEntity()),
            listOf(localUpload),
        ).single()

        assertEquals(
            listOf(preferredMediaId, firstMediaId, secondMediaId),
            projected.evidenceImages.map { image -> image.mediaId },
        )
        assertEquals(secondObservationId, projected.evidenceImages[0].observationId)
        assertEquals(11, projected.evidenceImages[0].position)
        assertEquals(firstObservationId, projected.evidenceImages[1].observationId)
        assertEquals(7, projected.evidenceImages[1].position)
        assertEquals(firstObservationId, projected.evidenceImages[2].observationId)
        assertEquals(2, projected.evidenceImages[2].position)
        assertEquals("/phone/preferred.jpg", projected.evidenceImages[0].localPath)
        assertEquals(localUpload.id, projected.evidenceImages[0].localUploadId)
        assertEquals("d".repeat(64), projected.evidenceImages[0].localSha256)
        assertEquals(53L, projected.evidenceImages[0].localByteSize)
    }

    @Test
    fun malformedDuplicateAndUnknownPhotoOrderEntriesAreIgnoredBeforeAppendingSourceOrder() {
        val firstObservationId = "00000000-0000-0000-0000-000000000601"
        val firstMediaId = "00000000-0000-0000-0000-000000000701"
        val secondMediaId = "00000000-0000-0000-0000-000000000702"
        val thirdMediaId = "00000000-0000-0000-0000-000000000703"
        val observations = listOf(
            imageObservation(
                firstObservationId,
                imageMedia(firstMediaId, position = 0),
                imageMedia(secondMediaId, position = 1),
                imageMedia(thirdMediaId, position = 2),
            ),
        )
        val mixedOrder = JsonArray(
            listOf(
                JsonPrimitive(1),
                JsonPrimitive("not-a-canonical-uuid"),
                JsonPrimitive("00000000-0000-0000-0000-000000000799"),
                JsonPrimitive(secondMediaId),
                JsonPrimitive(secondMediaId),
            ),
        )
        val mixedProjection = projectSyncedCatalogueNodes(
            listOf(imageDetail(observations, photoOrder = mixedOrder).toSyncedEntity()),
            emptyList(),
        ).single()

        assertEquals(
            listOf(secondMediaId, firstMediaId, thirdMediaId),
            mixedProjection.evidenceImages.map { image -> image.mediaId },
        )
        assertEquals(3, mixedProjection.evidenceImageCount)

        val malformedNonArray = buildJsonObject { put("version", 2) }
        val malformedProjection = projectSyncedCatalogueNodes(
            listOf(
                imageDetail(observations, photoOrder = malformedNonArray).toSyncedEntity(),
            ),
            emptyList(),
        ).single()
        assertEquals(
            listOf(firstMediaId, secondMediaId, thirdMediaId),
            malformedProjection.evidenceImages.map { image -> image.mediaId },
        )
    }

    @Test
    fun photoOrderEntriesPastTheParsingBoundAreIgnored() {
        val firstObservationId = "00000000-0000-0000-0000-000000000901"
        val firstMediaId = "00000000-0000-0000-0000-000000000902"
        val preferredMediaId = "00000000-0000-0000-0000-000000000903"
        val orderBeforePreferred = (1..MAX_EVIDENCE_IMAGE_ORDER_ENTRIES).map { index ->
            val suffix = (index + 1_000).toString().padStart(12, '0')
            JsonPrimitive("00000000-0000-0000-0000-$suffix")
        }
        val detail = imageDetail(
            observations = listOf(
                imageObservation(
                    firstObservationId,
                    imageMedia(firstMediaId, position = 0),
                    imageMedia(preferredMediaId, position = 1),
                ),
            ),
            photoOrder = JsonArray(orderBeforePreferred + JsonPrimitive(preferredMediaId)),
        )

        val projected = projectSyncedCatalogueNodes(
            listOf(detail.toSyncedEntity()),
            emptyList(),
        ).single()

        assertEquals(
            listOf(firstMediaId, preferredMediaId),
            projected.evidenceImages.map { image -> image.mediaId },
        )
    }

    @Test
    fun projectsBoundedExactImageEvidenceAndLocalOriginalPaths() {
        val observationId = "00000000-0000-0000-0000-000000000101"
        val mediaIds = (1..60).map { index ->
            "00000000-0000-0000-0000-${index.toString().padStart(12, '0')}"
        }
        val detail = RemoteNodeDetail(
            id = "node-images",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Photo set",
            description = null,
            recordState = "ready",
            version = 3,
            properties = buildJsonObject {},
            observations = listOf(
                buildJsonObject {
                    put("id", observationId)
                    putJsonArray("media") {
                        mediaIds.forEachIndexed { index, mediaId ->
                            add(
                                buildJsonObject {
                                    put("id", mediaId)
                                    put("mime_type", "image/jpeg")
                                    put("role", "original")
                                    put("position", index)
                                    put("url", "/api/v1/media/assets/$mediaId")
                                },
                            )
                        }
                        add(
                            buildJsonObject {
                                put("id", "00000000-0000-0000-0000-000000000099")
                                put("mime_type", "audio/mp4")
                            },
                        )
                        add(
                            buildJsonObject {
                                put("id", "not-a-uuid")
                                put("mime_type", "image/png")
                            },
                        )
                    }
                },
            ),
            representativeMediaId = mediaIds[1],
            representativeMediaSource = "manual",
            createdAt = "2026-08-13T10:00:00Z",
            updatedAt = "2026-08-13T10:01:00Z",
            archivedAt = null,
        )
        val entity = SyncedNodeEntity(
            id = detail.id,
            workspaceId = "workspace-1",
            parentId = null,
            kindKey = "item",
            title = detail.provisionalName,
            recordState = detail.recordState,
            version = detail.version,
            representativeMediaId = detail.representativeMediaId,
            detailJson = PrinterJson.format.encodeToString(detail),
            updatedAt = 1L,
        )
        val local = MediaUploadEntity(
            id = "upload-local",
            workspaceId = "workspace-1",
            captureId = detail.id,
            mediaKind = "photo",
            position = 0,
            path = "/phone/original.jpg",
            mimeType = "image/jpeg",
            serverMediaId = mediaIds[0],
            state = SyncState.Synced.name,
            createdAt = 1L,
            updatedAt = 1L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), listOf(local)).single()

        assertEquals(60, projected.evidenceImageCount)
        assertEquals(MAX_CACHED_EVIDENCE_IMAGES, projected.evidenceImages.size)
        assertEquals(
            mediaIds.take(MAX_CACHED_EVIDENCE_IMAGES),
            projected.evidenceImages.map {
                it.mediaId
            },
        )
        assertEquals(observationId, projected.evidenceImages.first().observationId)
        assertEquals("/phone/original.jpg", projected.evidenceImages.first().localPath)
        assertEquals("manual", projected.representativeMediaSource)

        val unknownProjected = projectSyncedCatalogueNodes(
            listOf(
                entity.copy(
                    detailJson = PrinterJson.format.encodeToString(
                        detail.copy(representativeMediaSource = "unknown"),
                    ),
                ),
            ),
            listOf(local),
        ).single()
        assertEquals("unknown", unknownProjected.representativeMediaSource)
        assertTrue(entity.detailJson.contains(mediaIds.last()))
    }

    @Test
    fun everyPhotoOfTheLargestCaptureIsHeldSoItsSplitCanBeReviewed() {
        val mediaIds = (1..32).map { index ->
            "00000000-0000-0000-0000-${index.toString().padStart(12, '0')}"
        }
        val detail = imageDetail(
            observations = listOf(
                imageObservation(
                    "00000000-0000-0000-0000-000000000801",
                    *mediaIds.mapIndexed { index, mediaId ->
                        imageMedia(mediaId, position = index)
                    }.toTypedArray(),
                ),
            ),
        )

        val projected = projectSyncedCatalogueNodes(
            listOf(detail.toSyncedEntity()),
            emptyList(),
        ).single()

        assertEquals(mediaIds, projected.evidenceImages.map { image -> image.mediaId })
    }

    @Test
    fun preferredImageBeyondInitialCacheIsIncludedWithoutIncreasingTheCap() {
        val observationId = "00000000-0000-0000-0000-000000000801"
        val mediaIds = (1..60).map { index ->
            "00000000-0000-0000-0000-${index.toString().padStart(12, '0')}"
        }
        val detail = imageDetail(
            observations = listOf(
                imageObservation(
                    observationId,
                    *mediaIds.mapIndexed { index, mediaId ->
                        imageMedia(mediaId, position = index)
                    }.toTypedArray(),
                ),
            ),
            photoOrder = JsonArray(listOf(JsonPrimitive(mediaIds.last()))),
        )

        val projected = projectSyncedCatalogueNodes(
            listOf(detail.toSyncedEntity()),
            emptyList(),
        ).single()

        assertEquals(60, projected.evidenceImageCount)
        assertEquals(MAX_CACHED_EVIDENCE_IMAGES, projected.evidenceImages.size)
        assertEquals(
            listOf(mediaIds.last()) + mediaIds.take(MAX_CACHED_EVIDENCE_IMAGES - 1),
            projected.evidenceImages.map { image -> image.mediaId },
        )
        assertEquals(observationId, projected.evidenceImages.first().observationId)
        assertEquals(59, projected.evidenceImages.first().position)
    }

    @Test
    fun containerCapabilityCodesAndBreadcrumbCodesArriveFromCurrentDetail() {
        val detail = RemoteNodeDetail(
            id = "box-node",
            parentId = "shelf-1",
            kind = RemoteNodeKind("box", "Box", isStructural = false, suggestsChildren = true),
            provisionalName = "Blue box",
            description = null,
            recordState = "ready",
            version = 2,
            properties = buildJsonObject {},
            holdsItems = true,
            isContainer = true,
            code = "12",
            formerCodes = listOf("box_3", "spare_cables"),
            breadcrumb = listOf(
                buildJsonObject {
                    put("id", "house-1")
                    put("name", "House")
                    put("code", "1")
                },
                buildJsonObject {
                    put("id", "shelf-1")
                    put("name", "Workbench shelf")
                },
                buildJsonObject {
                    put("id", "box-node")
                    put("name", "Blue box")
                    put("code", "12")
                },
            ),
            createdAt = "2026-12-01T10:00:00Z",
            updatedAt = "2026-12-01T10:01:00Z",
            archivedAt = null,
        )

        val projected = projectSyncedCatalogueNodes(
            listOf(detail.toSyncedEntity()),
            emptyList(),
        ).single()

        assertEquals("12", projected.code)
        assertEquals(listOf("box_3", "spare_cables"), projected.formerCodes)
        assertTrue(projected.isContainer)
        assertFalse(projected.isStructural)
        assertEquals("House #1 › Workbench shelf", projected.locationBreadcrumb)
    }

    @Test
    fun anUnreviewedTitleNamesARecordOnlyUntilItHasAnAcceptedName() {
        val bag = suggestedBag(
            titleField("Old guess", "rejected"),
            titleField("  Cable zip bag  ", "proposed"),
        )

        val suggested = projectSyncedCatalogueNodes(listOf(bag.toSyncedEntity()), emptyList())
            .single()
        assertNull(suggested.title)
        assertEquals("Cable zip bag", suggested.suggestedTitle)
        assertEquals("Cable zip bag", suggested.displayTitle)
        assertEquals(CatalogueTitleSource.Suggested, suggested.titleSource)

        val onlyDeclined = projectSyncedCatalogueNodes(
            listOf(
                suggestedBag(
                    titleField("Old guess", "rejected"),
                    titleField("Older guess", "superseded"),
                ).toSyncedEntity(),
            ),
            emptyList(),
        ).single()
        assertNull(onlyDeclined.displayTitle)
        assertEquals(CatalogueTitleSource.Placeholder, onlyDeclined.titleSource)

        val named = projectSyncedCatalogueNodes(
            listOf(bag.copy(provisionalName = "Zip bag").toSyncedEntity()),
            emptyList(),
        ).single()
        assertEquals("Zip bag", named.displayTitle)
        assertEquals(CatalogueTitleSource.Accepted, named.titleSource)
    }

    @Test
    fun theNewestTextProposalIsTheSuggestionWhateverTheListOrder() {
        // UUIDv7 ids sort by age. The non-text value is newest but cannot be a name.
        val older = "019a0000-0000-7000-8000-000000000001"
        val newer = "019a0000-0000-7000-8000-000000000002"
        val newest = "019a0000-0000-7000-8000-000000000003"
        val bag = suggestedBag(
            titleField("Cable organiser", "proposed", id = newer),
            titleField("Zip bag", "proposed", id = older),
            buildJsonObject {
                put("id", newest)
                put("field_key", "title")
                put("value", 42)
                put("review_state", "proposed")
            },
        )

        assertEquals("Cable organiser", bag.suggestedCatalogueTitle())
    }

    @Test
    fun aContainerNamedOnlyBySuggestionKeepsItsPlaceInItsContentsPaths() {
        val bag = suggestedBag(titleField("Cable zip bag", "proposed"))
        fun cable(id: String, breadcrumb: List<JsonObject>) = RemoteNodeDetail(
            id = id,
            parentId = bag.id,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "USB-C cable",
            description = null,
            recordState = "ready",
            version = 1,
            properties = buildJsonObject {},
            breadcrumb = breadcrumb,
            createdAt = "2026-12-01T10:00:00Z",
            updatedAt = "2026-12-01T10:01:00Z",
            archivedAt = null,
        )
        // The server names accepted records only: the bag arrives with a null name,
        // and so does a drawer this phone has never cached.
        val serverPath = cable(
            "cable-1",
            listOf(
                buildJsonObject {
                    put("id", "house-1")
                    put("name", "House")
                    put("kind_key", "house")
                },
                buildJsonObject {
                    put("id", "drawer-9")
                    put("name", JsonNull)
                    put("kind_key", "storage_drawer")
                },
                buildJsonObject {
                    put("id", bag.id)
                    put("name", JsonNull)
                    put("kind_key", "item")
                    put("code", "2")
                },
                buildJsonObject {
                    put("id", "cable-1")
                    put("name", "USB-C cable")
                    put("kind_key", "item")
                },
            ),
        )
        val cachedParents = cable("cable-2", emptyList())

        val projected = projectSyncedCatalogueNodes(
            listOf(bag, serverPath, cachedParents).map { detail -> detail.toSyncedEntity() },
            emptyList(),
        ).associateBy(SyncedCatalogueNode::id)

        assertEquals(
            "House › Untitled storage drawer › Cable zip bag #2",
            projected.getValue("cable-1").locationBreadcrumb,
        )
        assertEquals("Cable zip bag #2", projected.getValue("cable-2").locationBreadcrumb)
    }

    @Test
    fun anOlderPayloadDerivesContainerCapabilityWithoutInventingCodes() {
        val holdsItemsDetail = RemoteNodeDetail(
            id = "holds-items",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Promoted bag",
            description = null,
            recordState = "ready",
            version = 1,
            properties = buildJsonObject {},
            holdsItems = true,
            createdAt = "2026-12-01T10:00:00Z",
            updatedAt = "2026-12-01T10:01:00Z",
            archivedAt = null,
        )
        val legacyBoxDetail = holdsItemsDetail.copy(
            id = "legacy-box",
            kind = RemoteNodeKind("box", "Box"),
            holdsItems = false,
        )
        val plainItemDetail = holdsItemsDetail.copy(id = "plain-item", holdsItems = false)

        val projected = projectSyncedCatalogueNodes(
            listOf(
                holdsItemsDetail.toSyncedEntity(),
                legacyBoxDetail.toSyncedEntity(),
                plainItemDetail.toSyncedEntity(),
            ),
            emptyList(),
        ).associateBy { node -> node.id }

        assertTrue(projected.getValue("holds-items").isContainer)
        assertTrue(projected.getValue("legacy-box").isContainer)
        assertFalse(projected.getValue("plain-item").isContainer)
        assertNull(projected.getValue("holds-items").code)
        assertTrue(projected.getValue("holds-items").formerCodes.isEmpty())
    }

    @Test
    fun tombstoneWithNoDetailKeepsHonestFallbacks() {
        val projected = projectSyncedCatalogueNodes(
            entities = listOf(
                SyncedNodeEntity(
                    id = "deleted-node",
                    workspaceId = "workspace-1",
                    parentId = null,
                    kindKey = "unknown",
                    title = null,
                    recordState = "deleted",
                    version = 0,
                    detailJson = "{}",
                    deletedAt = 500L,
                    updatedAt = 500L,
                ),
            ),
            mediaUploads = emptyList(),
        ).single()

        assertEquals("Unknown", projected.kindLabel)
        assertEquals("", projected.locationBreadcrumb)
        assertNull(projected.title)
        assertFalse(projected.isVisible)
    }

    @Test
    fun archivedAndDeletedProjectionStatesRemainDistinct() {
        val archived = SyncedNodeEntity(
            id = "archived-node",
            workspaceId = "workspace-1",
            parentId = null,
            kindKey = "item",
            title = "Archived record",
            recordState = "archived",
            version = 2,
            detailJson = PrinterJson.format.encodeToString(
                RemoteNodeDetail(
                    id = "archived-node",
                    parentId = null,
                    kind = RemoteNodeKind("item", "Item"),
                    provisionalName = "Archived record",
                    description = null,
                    recordState = "archived",
                    version = 2,
                    properties = buildJsonObject { },
                    createdAt = "2026-08-12T10:00:00Z",
                    updatedAt = "2026-08-12T10:01:00Z",
                    archivedAt = "2026-08-12T10:01:00Z",
                ),
            ),
            archivedAt = 1L,
            updatedAt = 1L,
        )
        val deleted = archived.copy(
            id = "deleted-node",
            recordState = "deleted",
            archivedAt = null,
            deletedAt = 2L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(archived, deleted), emptyList())
        assertTrue(projected.first { it.id == "archived-node" }.isArchived)
        assertFalse(projected.first { it.id == "archived-node" }.isDeleted)
        assertTrue(projected.first { it.id == "deleted-node" }.isDeleted)
        assertFalse(projected.first { it.id == "deleted-node" }.isArchived)
    }

    @Test
    fun membershipRowsOverrideStaleDetailAndCurrentCollectionCacheControlsArchiveState() {
        val stale = RemoteNodeDetail(
            id = "node-collections",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Record",
            description = null,
            recordState = "ready",
            version = 2,
            properties = buildJsonObject {},
            collectionMembershipVersion = 1,
            collections = listOf(
                io.github.lukaszliniewicz.pandary.sync.RemoteNodeCollection(
                    id = "old",
                    displayName = "Old detail",
                    revision = 1,
                ),
            ),
            createdAt = "2026-08-21T00:00:00Z",
            updatedAt = "2026-08-21T00:00:00Z",
            archivedAt = null,
        )
        val entity = stale.toSyncedEntity().copy(collectionMembershipVersion = 3)
        val projected = projectSyncedCatalogueNodes(
            entities = listOf(entity),
            mediaUploads = emptyList(),
            collectionMemberships = listOf(
                NodeCollectionMembershipEntity(
                    "authority",
                    "workspace-1",
                    entity.id,
                    "new",
                    "Old membership name",
                    null,
                    1L,
                ),
            ),
            collectionCache = listOf(
                CollectionEntity(
                    authorityKey = "authority",
                    workspaceId = "workspace-1",
                    id = "new",
                    displayName = "Renamed and archived",
                    version = 4,
                    archivedAt = 9L,
                    updatedAt = 9L,
                ),
            ),
        ).single()

        assertEquals(3, projected.collectionMembershipVersion)
        assertEquals(listOf("new"), projected.collections.map { it.id })
        assertEquals("Renamed and archived", projected.collections.single().displayName)
        assertEquals("9", projected.collections.single().archivedAt)
    }

    @Test
    fun projectionPreservesCanonicalObservationNotesWithinItsBoundedCache() {
        val exactNote = "  Keep this original spacing.  "
        val secondNote = "A second observation note."
        val longNote = "n".repeat(2_000)
        val detail = RemoteNodeDetail(
            id = "node-notes",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Observed item",
            description = "Generated description stays separate.",
            recordState = "ready",
            version = 2,
            properties = buildJsonObject { },
            observations = listOf(
                buildJsonObject { put("raw_user_text", exactNote) },
                buildJsonObject { put("raw_user_text", exactNote) },
                buildJsonObject { put("raw_user_text", secondNote) },
                buildJsonObject { put("raw_user_text", longNote) },
                buildJsonObject { put("raw_user_text", "   ") },
            ),
            createdAt = "2026-08-12T10:00:00Z",
            updatedAt = "2026-08-12T10:01:00Z",
            archivedAt = null,
        )
        val entity = SyncedNodeEntity(
            id = detail.id,
            workspaceId = "workspace-1",
            parentId = null,
            kindKey = "item",
            title = "Observed item",
            recordState = "ready",
            version = 2,
            detailJson = PrinterJson.format.encodeToString(detail),
            updatedAt = 2L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), emptyList()).single()

        assertEquals(
            listOf(exactNote, exactNote, secondNote, longNote),
            projected.canonicalObservationNotes,
        )
        assertEquals("Generated description stays separate.", projected.description)
        assertEquals(4, projected.canonicalObservationNoteCount)
        assertFalse(projected.canonicalObservationNotesArePartial)
    }

    @Test
    fun projectionKeepsLineageUsefulAndBoundedWithoutChangingCachedJson() {
        val events = (1..MAX_CACHED_LINEAGE_EVENTS + 2).map { eventIndex ->
            buildJsonObject {
                put("id", "event-$eventIndex")
                put("event_type", if (eventIndex % 2 == 0) "merge" else "split")
                put("occurred_at", "2026-08-12T10:${eventIndex.toString().padStart(2, '0')}:00Z")
                putJsonObject("detail") {
                    put("note", "n".repeat(MAX_CACHED_LINEAGE_NOTE_CHARS + 25))
                }
                putJsonArray("members") {
                    (1..MAX_CACHED_LINEAGE_MEMBERS + 2).forEach { memberIndex ->
                        add(
                            buildJsonObject {
                                put("node_id", "node-$eventIndex-$memberIndex")
                                put("role", if (memberIndex == 1) "source" else "result")
                                put("position", memberIndex - 1)
                                putJsonObject("snapshot") {
                                    put("title", "Result $memberIndex")
                                    put("quantity", memberIndex)
                                }
                            },
                        )
                    }
                }
            }
        }
        val detail = RemoteNodeDetail(
            id = "node-lineage",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Split bundle",
            description = null,
            recordState = "ready",
            version = 8,
            properties = buildJsonObject {},
            lineageEvents = events,
            createdAt = "2026-08-12T10:00:00Z",
            updatedAt = "2026-08-12T10:15:00Z",
            archivedAt = null,
        )
        val encoded = PrinterJson.format.encodeToString(detail)
        val entity = SyncedNodeEntity(
            id = detail.id,
            workspaceId = "workspace-1",
            parentId = null,
            kindKey = "item",
            title = detail.provisionalName,
            recordState = detail.recordState,
            version = detail.version,
            detailJson = encoded,
            updatedAt = 1L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), emptyList()).single()

        assertEquals(MAX_CACHED_LINEAGE_EVENTS + 2, projected.lineageEventCount)
        assertEquals(MAX_CACHED_LINEAGE_EVENTS, projected.lineageEvents.size)
        val first = projected.lineageEvents.first()
        assertEquals("split", first.eventType)
        assertEquals(MAX_CACHED_LINEAGE_MEMBERS + 2, first.memberCount)
        assertEquals(MAX_CACHED_LINEAGE_MEMBERS, first.members.size)
        assertEquals(1, first.members.first().quantity)
        assertEquals(MAX_CACHED_LINEAGE_NOTE_CHARS, requireNotNull(first.note).length)
        assertEquals(encoded, entity.detailJson)
    }

    @Test
    fun projectionKeepsCropEventsAndDropsUnknownLineageTypes() {
        val events = listOf("crop", "teleport").map { type ->
            buildJsonObject {
                put("id", "event-$type")
                put("event_type", type)
                put("occurred_at", "2026-12-20T10:00:00Z")
                putJsonObject("detail") {}
                putJsonArray("members") {
                    listOf("source", "result").forEachIndexed { index, role ->
                        add(
                            buildJsonObject {
                                put("node_id", "node-cropped")
                                put("role", role)
                                put("position", index)
                                putJsonObject("snapshot") { put("title", "Desk lamp") }
                            },
                        )
                    }
                }
            }
        }
        val detail = RemoteNodeDetail(
            id = "node-cropped",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Desk lamp",
            description = null,
            recordState = "ready",
            version = 4,
            properties = buildJsonObject {},
            lineageEvents = events,
            createdAt = "2026-12-20T09:00:00Z",
            updatedAt = "2026-12-20T10:00:00Z",
            archivedAt = null,
        )
        val entity = SyncedNodeEntity(
            id = detail.id,
            workspaceId = "workspace-1",
            parentId = null,
            kindKey = "item",
            title = detail.provisionalName,
            recordState = detail.recordState,
            version = detail.version,
            detailJson = PrinterJson.format.encodeToString(detail),
            updatedAt = 1L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), emptyList()).single()

        assertEquals(listOf("crop"), projected.lineageEvents.map { it.eventType })
    }

    @Test
    fun projectionBoundsCanonicalNotesWithoutChangingAuthoritativeDetailJson() {
        val exactNote = "  Preserve exact spacing within the cap.  "
        val oversizedNote = "x".repeat(MAX_CACHED_CANONICAL_OBSERVATION_NOTE_CHARS + 17)
        val fillerNotes = (1..MAX_CACHED_CANONICAL_OBSERVATION_NOTES)
            .map { index -> "observation $index" }
        val detail = RemoteNodeDetail(
            id = "node-many-notes",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Many observations",
            description = null,
            recordState = "ready",
            version = 3,
            properties = buildJsonObject { },
            observations = (listOf(exactNote, oversizedNote) + fillerNotes + "   ").map { note ->
                buildJsonObject { put("raw_user_text", note) }
            },
            createdAt = "2026-08-12T10:00:00Z",
            updatedAt = "2026-08-12T10:01:00Z",
            archivedAt = null,
        )
        val detailJson = PrinterJson.format.encodeToString(detail)
        val entity = SyncedNodeEntity(
            id = detail.id,
            workspaceId = "workspace-1",
            parentId = null,
            kindKey = "item",
            title = "Many observations",
            recordState = "ready",
            version = 3,
            detailJson = detailJson,
            updatedAt = 3L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), emptyList()).single()

        assertEquals(
            MAX_CACHED_CANONICAL_OBSERVATION_NOTES,
            projected.canonicalObservationNotes.size,
        )
        assertEquals(
            MAX_CACHED_CANONICAL_OBSERVATION_NOTES + 2,
            projected.canonicalObservationNoteCount,
        )
        assertEquals(exactNote, projected.canonicalObservationNotes.first())
        assertEquals(
            oversizedNote.take(MAX_CACHED_CANONICAL_OBSERVATION_NOTE_CHARS),
            projected.canonicalObservationNotes[1],
        )
        assertTrue(
            projected.canonicalObservationNotes.all {
                it.length <=
                    MAX_CACHED_CANONICAL_OBSERVATION_NOTE_CHARS
            },
        )
        assertTrue(
            projected.searchTerms.contains(
                oversizedNote.take(MAX_CACHED_CANONICAL_OBSERVATION_NOTE_CHARS),
            ),
        )
        assertFalse(projected.searchTerms.contains(oversizedNote))
        assertTrue(projected.canonicalObservationNotesArePartial)
        assertEquals(detailJson, entity.detailJson)
        val preservedDetail = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            entity.detailJson,
        )
        assertEquals(
            oversizedNote,
            (
                preservedDetail.observations[1]["raw_user_text"] as?
                    kotlinx.serialization.json.JsonPrimitive
                )
                ?.contentOrNull,
        )
    }

    @Test
    fun projectsBoundedCanonicalAudioAndTranscriptProvenanceWithoutMutatingDetailJson() {
        val observationId = "00000000-0000-0000-0000-000000000401"
        val localAudioId = "00000000-0000-0000-0000-000000000402"
        val remoteAudioId = "00000000-0000-0000-0000-000000000403"
        val transcriptIds = (1..MAX_CACHED_TRANSCRIPT_HISTORY + 1).map { index ->
            "00000000-0000-0000-0000-${(500 + index).toString().padStart(12, '0')}"
        }
        val detail = RemoteNodeDetail(
            id = "node-transcripts",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Spoken item",
            description = null,
            recordState = "ready",
            version = 5,
            properties = buildJsonObject {},
            observations = listOf(
                buildJsonObject {
                    put("id", observationId)
                    putJsonArray("media") {
                        add(
                            buildJsonObject {
                                put("id", localAudioId)
                                put("mime_type", "audio/mp4")
                                put("role", "original")
                                put("position", 0)
                                put("url", "https://example.test/never-follow-this")
                            },
                        )
                        add(
                            buildJsonObject {
                                put("id", remoteAudioId)
                                put("mime_type", "audio/mpeg")
                                put("role", "original")
                                put("position", 1)
                                put("url", "https://example.test/also-never-follow")
                            },
                        )
                    }
                },
            ),
            transcriptHistory = transcriptIds.mapIndexed { index, id ->
                buildJsonObject {
                    put("id", id)
                    put("observation_id", observationId)
                    put("value", "Transcript $index")
                    put("source_kind", if (index == 1) "user" else "model")
                    put("confidence", 0.9)
                    put("review_state", if (index == 1) "superseded" else "accepted")
                    put("stage_run_id", "00000000-0000-0000-0000-000000000404")
                    if (index == 1) put("supersedes_id", transcriptIds.first())
                    put("is_current", index != 1)
                    put("created_at", "2026-08-13T10:00:00Z")
                    put("transcript_kind", if (index == 1) "user_correction" else "generated")
                }
            },
            transcriptHistoryCount = MAX_CACHED_TRANSCRIPT_HISTORY + 3,
            transcriptHistoryTruncated = true,
            createdAt = "2026-08-13T10:00:00Z",
            updatedAt = "2026-08-13T10:01:00Z",
            archivedAt = null,
        )
        val detailJson = PrinterJson.format.encodeToString(detail)
        val entity = SyncedNodeEntity(
            id = detail.id,
            workspaceId = "workspace-1",
            parentId = null,
            kindKey = "item",
            title = detail.provisionalName,
            recordState = detail.recordState,
            version = detail.version,
            detailJson = detailJson,
            updatedAt = 1L,
        )
        val localAudio = MediaUploadEntity(
            id = "upload-audio",
            workspaceId = "workspace-1",
            captureId = detail.id,
            mediaKind = "audio",
            position = 0,
            path = "/phone/captures/audio/spoken.m4a",
            mimeType = "audio/mp4",
            serverMediaId = localAudioId,
            state = SyncState.Synced.name,
            createdAt = 1L,
            updatedAt = 1L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), listOf(localAudio)).single()

        assertEquals(2, projected.evidenceAudioCount)
        assertEquals(
            listOf(localAudioId, remoteAudioId),
            projected.evidenceAudio.map {
                it.mediaId
            },
        )
        assertEquals("/phone/captures/audio/spoken.m4a", projected.evidenceAudio.first().localPath)
        assertNull(projected.evidenceAudio[1].localPath)
        assertEquals(MAX_CACHED_TRANSCRIPT_HISTORY, projected.transcriptHistory.size)
        assertEquals(MAX_CACHED_TRANSCRIPT_HISTORY + 3, projected.transcriptHistoryCount)
        assertTrue(projected.transcriptHistoryTruncated)
        assertTrue(projected.transcriptHistoryIsPartial)
        assertEquals(observationId, projected.transcriptHistory.first().observationId)
        assertEquals("Transcript 1", projected.transcriptHistory[1].value)
        assertEquals("superseded", projected.transcriptHistory[1].reviewState)
        assertEquals(
            io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptKind.UserCorrection,
            projected.transcriptHistory[1].transcriptKind,
        )
        assertEquals(detailJson, entity.detailJson)
    }

    @Test
    fun rejectsMalformedOrOversizedTranscriptEntriesWithoutInventingEvidence() {
        val validId = "00000000-0000-0000-0000-000000000601"
        val detail = RemoteNodeDetail(
            id = "node-safe-transcripts",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Safe preview",
            description = null,
            recordState = "ready",
            version = 1,
            properties = buildJsonObject {},
            transcriptHistory = listOf(
                buildJsonObject {
                    put("id", "not-a-uuid")
                    put("value", "Must not be shown")
                    put("source_kind", "model")
                    put("is_current", true)
                    put("created_at", "2026-08-13T10:00:00Z")
                    put("transcript_kind", "generated")
                },
                buildJsonObject {
                    put("id", validId)
                    put("observation_id", "invalid-observation")
                    put("value", "x".repeat(MAX_CACHED_TRANSCRIPT_VALUE_CHARS + 1))
                    put("source_kind", "model")
                    put("is_current", true)
                    put("created_at", "2026-08-13T10:00:00Z")
                    put("transcript_kind", "generated")
                },
                buildJsonObject {
                    put("id", "00000000-0000-0000-0000-000000000602")
                    put("value", "Safe generated transcript")
                    put("source_kind", "model")
                    put("is_current", true)
                    put("created_at", "2026-08-13T10:00:00Z")
                    put("transcript_kind", "generated")
                },
            ),
            transcriptHistoryCount = 3,
            createdAt = "2026-08-13T10:00:00Z",
            updatedAt = "2026-08-13T10:01:00Z",
            archivedAt = null,
        )
        val detailJson = PrinterJson.format.encodeToString(detail)
        val entity = SyncedNodeEntity(
            id = detail.id,
            workspaceId = "workspace-1",
            parentId = null,
            kindKey = "item",
            title = detail.provisionalName,
            recordState = detail.recordState,
            version = detail.version,
            detailJson = detailJson,
            updatedAt = 1L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), emptyList()).single()

        assertEquals(1, projected.transcriptHistory.size)
        assertEquals(
            "00000000-0000-0000-0000-000000000602",
            projected.transcriptHistory.single().id,
        )
        assertNull(projected.transcriptHistory.single().observationId)
        assertEquals("Safe generated transcript", projected.transcriptHistory.single().value)
        assertEquals(3, projected.transcriptHistoryCount)
        assertTrue(projected.transcriptHistoryIsPartial)
        assertEquals(detailJson, entity.detailJson)
    }

    @Test
    fun currentAttributeProjectionKeepsTheServerUnit() {
        val detail = imageDetail(emptyList()).copy(
            attributes = listOf(
                buildJsonObject {
                    put("key", "capacity")
                    put("display_name", "Capacity")
                    put("value", 1)
                    put("unit", "TB")
                    put("review_state", "accepted")
                },
            ),
        )
        val projected = projectSyncedCatalogueNodes(
            listOf(detail.toSyncedEntity()),
            emptyList(),
        ).single()
        assertEquals("TB", projected.attributeValues.single().unit)
    }

    private fun imageDetail(observations: List<JsonObject>, photoOrder: JsonElement? = null) =
        RemoteNodeDetail(
            id = "node-photo-order",
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Photo order fixture",
            description = null,
            recordState = "ready",
            version = 1,
            properties = buildJsonObject {},
            observations = observations,
            photoOrder = photoOrder,
            createdAt = "2026-08-14T10:00:00Z",
            updatedAt = "2026-08-14T10:01:00Z",
            archivedAt = null,
        )

    private fun imageObservation(id: String, vararg media: JsonObject) = buildJsonObject {
        put("id", id)
        putJsonArray("media") {
            media.forEach { entry -> add(entry) }
        }
    }

    private fun imageMedia(id: String, position: Int, mimeType: String = "image/jpeg") =
        buildJsonObject {
            put("id", id)
            put("mime_type", mimeType)
            put("role", "original")
            put("position", position)
            put("url", "/api/v1/media/assets/$id")
        }

    @Test
    fun suggestionsCarryTheProposalIdentityTheReviewApiNeeds() {
        val ids = (1..5).map { "00000000-0000-0000-0000-00000000000$it" }
        val detail = cropDetail("node-ids", buildJsonObject {}).copy(
            attributes = listOf(
                buildJsonObject {
                    put("id", ids[0])
                    put("key", "colour")
                    put("value", "red")
                    put("review_state", "proposed")
                },
            ),
            fieldValues = listOf(
                buildJsonObject {
                    put("id", ids[1])
                    put("field_key", "description")
                    put("value", "A thermometer")
                    put("review_state", "proposed")
                },
                buildJsonObject {
                    put("id", "not-a-uuid")
                    put("field_key", "search_description")
                    put("value", "IR gun")
                    put("review_state", "proposed")
                },
            ),
            taxons = listOf(
                buildJsonObject {
                    put("id", ids[2])
                    put("taxon_id", "00000000-0000-0000-0000-0000000000aa")
                    put("display_name", "Tools")
                    put("review_state", "proposed")
                },
            ),
            tags = listOf(
                buildJsonObject {
                    put("id", "00000000-0000-0000-0000-0000000000ff")
                    put("proposal_id", ids[3])
                    put("name", "ir")
                    put("review_state", "proposed")
                },
            ),
            book = buildJsonObject {
                put("binding_id", ids[4])
                put("title", "A book")
                put("review_state", "proposed")
            },
        )
        val projected = projectSyncedCatalogueNodes(listOf(detail.toSyncedEntity()), emptyList())
            .single().suggestions.associateBy { it.key }

        assertEquals(
            ids[0] to "attribute",
            projected.getValue("colour").let {
                it.proposalId to
                    it.subjectType
            },
        )
        assertEquals(
            ids[1] to "field",
            projected.getValue("description").let {
                it.proposalId to
                    it.subjectType
            },
        )
        assertEquals(
            ids[2] to "taxon",
            projected.getValue("taxonomy").let {
                it.proposalId to
                    it.subjectType
            },
        )
        assertEquals(
            ids[3] to "tag",
            projected.getValue("tag").let {
                it.proposalId to
                    it.subjectType
            },
        )
        assertEquals(
            ids[4] to "book_binding",
            projected.getValue("book_title").let { it.proposalId to it.subjectType },
        )
        // A malformed identity must never become something the phone tries to decide.
        assertNull(projected.getValue("search_description").proposalId)
    }

    @Test
    fun tagsAreDecidedByTheReviewProposalIdAndNeverByTheTagsOwnId() {
        val detail = cropDetail("node-tags", buildJsonObject {}).copy(
            tags = listOf(
                buildJsonObject {
                    put("id", "00000000-0000-0000-0000-0000000000a1")
                    put("proposal_id", "00000000-0000-0000-0000-0000000000b1")
                    put("name", "new server")
                    put("review_state", "proposed")
                },
                // An older server sends only the tag's own id, which the review API rejects.
                buildJsonObject {
                    put("id", "00000000-0000-0000-0000-0000000000a2")
                    put("name", "old server")
                    put("review_state", "proposed")
                },
            ),
        )
        val tags = projectSyncedCatalogueNodes(listOf(detail.toSyncedEntity()), emptyList())
            .single().suggestions.filter { it.key == "tag" }.associateBy { it.value }

        assertEquals("00000000-0000-0000-0000-0000000000b1", tags.getValue("new server").proposalId)
        assertNull(tags.getValue("old server").proposalId)
    }

    @Test
    fun anEditionBindingIsOneDecisionEvenThoughItShowsThreeRows() {
        val binding = "00000000-0000-0000-0000-0000000000c1"
        val detail = cropDetail("node-book", buildJsonObject {}).copy(
            book = buildJsonObject {
                put("binding_id", binding)
                put("title", "A book")
                put("subtitle", "A subtitle")
                put("work_title", "The work")
                put("review_state", "proposed")
            },
        )
        val rows = projectSyncedCatalogueNodes(listOf(detail.toSyncedEntity()), emptyList())
            .single().suggestions.filter { it.subjectType == "book_binding" }

        assertEquals(listOf("book_title", "book_subtitle", "book_work_title"), rows.map { it.key })
        assertEquals(listOf(binding, null, null), rows.map { it.proposalId })
    }

    @Test
    fun aBindingWithoutATitleStillGetsExactlyOneDecisionRow() {
        val binding = "00000000-0000-0000-0000-0000000000c2"
        val detail = cropDetail("node-book-2", buildJsonObject {}).copy(
            book = buildJsonObject {
                put("binding_id", binding)
                put("subtitle", "Only a subtitle")
                put("review_state", "proposed")
            },
        )
        val rows = projectSyncedCatalogueNodes(listOf(detail.toSyncedEntity()), emptyList())
            .single().suggestions.filter { it.subjectType == "book_binding" }

        assertEquals(listOf(binding), rows.mapNotNull { it.proposalId })
    }

    private fun cropDetail(id: String, status: JsonObject) = RemoteNodeDetail(
        id = id,
        parentId = null,
        kind = RemoteNodeKind("item", "Item"),
        provisionalName = "Crop result",
        description = null,
        recordState = "ready",
        version = 1,
        properties = buildJsonObject {},
        cropDerivativeStatus = status,
        createdAt = "2026-08-14T10:00:00Z",
        updatedAt = "2026-08-14T10:01:00Z",
        archivedAt = null,
    )

    private fun titleField(value: String, reviewState: String, id: String? = null) =
        buildJsonObject {
            id?.let { put("id", it) }
            put("field_key", "title")
            put("value", value)
            put("review_state", reviewState)
        }

    /** A bag promoted to a container whose only name is the server's title proposal. */
    private fun suggestedBag(vararg titleFields: JsonObject) = RemoteNodeDetail(
        id = "bag-node",
        parentId = null,
        kind = RemoteNodeKind("item", "Item"),
        provisionalName = null,
        description = null,
        recordState = "ready",
        version = 4,
        properties = buildJsonObject {},
        holdsItems = true,
        isContainer = true,
        code = "2",
        fieldValues = titleFields.toList(),
        createdAt = "2026-12-01T10:00:00Z",
        updatedAt = "2026-12-01T10:01:00Z",
        archivedAt = null,
    )

    private fun RemoteNodeDetail.toSyncedEntity() = SyncedNodeEntity(
        id = id,
        workspaceId = "workspace-1",
        parentId = parentId,
        kindKey = kind.key,
        title = provisionalName,
        recordState = recordState,
        version = version,
        representativeMediaId = representativeMediaId,
        detailJson = PrinterJson.format.encodeToString(this),
        updatedAt = 1L,
    )

    private fun cropStatus(
        state: String,
        derivativeMediaId: String? = null,
        activeRepresentative: JsonElement = JsonPrimitive(false),
    ) = buildJsonObject {
        put("state", state)
        put("lineage_event_id", "0198ca25-1111-7000-8000-000000000011")
        put("source_media_id", "0198ca25-1111-7000-8000-000000000012")
        if (derivativeMediaId == null) {
            put("derivative_media_id", JsonNull)
        } else {
            put("derivative_media_id", derivativeMediaId)
        }
        put("active_representative", activeRepresentative)
        put("outbox_event_id", "0198ca25-1111-7000-8000-000000000014")
        put("outbox_state", "completed")
        put("attempts", 1)
        put("retry_generation", 0)
        put("next_attempt_at", JsonNull)
        put("failure_code", JsonNull)
        put("retryable", false)
    }
}
