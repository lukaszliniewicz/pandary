package io.github.lukaszliniewicz.pandary.sync

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class RemoteLabelTemplatePartitionTest {
    @Test
    fun malformedTemplateIsSkippedWhileUsableTemplatesRemain() {
        val valid = remoteTemplate(
            stableKey = "standard",
            revision = 1,
            specification = buildJsonObject {
                put("schema_version", 1)
                put("layout", "adaptive")
                put("margins_mm", 2.5)
            },
        )
        val malformed = remoteTemplate(
            stableKey = "broken",
            revision = 2,
            specification = buildJsonObject {
                put("schema_version", "wrong-type")
            },
        )

        val partition = partitionRemoteLabelTemplates(listOf(valid, malformed))

        assertEquals(listOf(valid), partition.accepted)
        assertEquals(1, partition.rejected.size)
        assertEquals("broken r2", partition.rejected.single().label)
        assertTrue(partition.rejected.single().reason.isNotBlank())
    }

    @Test
    fun allUsableTemplatesAreReportedUnchanged() {
        val first = remoteTemplate("standard", 1, buildJsonObject { put("schema_version", 1) })
        val second = remoteTemplate("custom", 3, buildJsonObject { put("schema_version", 1) })

        val partition = partitionRemoteLabelTemplates(listOf(first, second))

        assertEquals(listOf(first, second), partition.accepted)
        assertTrue(partition.rejected.isEmpty())
    }

    private fun remoteTemplate(stableKey: String, revision: Int, specification: JsonObject) =
        RemoteLabelTemplate(
            id = "template-$stableKey-$revision",
            stableKey = stableKey,
            revision = revision,
            displayName = stableKey,
            layoutFamily = "adaptive",
            specification = specification,
            lifecycleState = "active",
            activatedAt = "2026-10-06T00:00:00Z",
            retiredAt = null,
            createdAt = "2026-10-06T00:00:00Z",
        )
}
