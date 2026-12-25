package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.domain.canonicalLocationKindKey
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class NodeKindCacheTest {
    @Test
    fun namespaceUsesBothLengthDelimitedAuthorityAndWorkspace() {
        val first = NodeKindCache.settingKey("a", "bc")

        assertEquals(first, NodeKindCache.settingKey("a", "bc"))
        assertNotEquals(first, NodeKindCache.settingKey("ab", "c"))
        assertNotEquals(first, NodeKindCache.settingKey("other", "bc"))
        assertNotEquals(first, NodeKindCache.settingKey("a", "other"))
        assertTrue(first.startsWith("active_node_kinds:v1:"))
    }

    @Test
    fun validatedListRoundTripsAndEmptyResponseIsAuthoritative() {
        val definitions = listOf(
            NodeKindDefinition(
                id = "type-1",
                key = "archive-crate",
                displayName = "Archive crate",
                suggestsChildren = true,
                usuallyPortable = true,
                version = 3,
            ),
        )

        assertEquals(definitions, NodeKindCache.decodeOrEmpty(NodeKindCache.encode(definitions)))
        assertTrue(NodeKindCache.decodeOrEmpty(NodeKindCache.encode(emptyList())).isEmpty())
        assertTrue(NodeKindCache.decodeOrEmpty("not-json").isEmpty())
    }

    @Test
    fun invalidOrDuplicateDefinitionRejectsTheWholeList() {
        val valid = NodeKindDefinition("type-1", "room-type", "Room type")
        val duplicate = valid.copy(id = "type-2", displayName = "Second room type")
        val invalidRows = listOf(
            valid.copy(key = "Uppercase"),
            valid.copy(displayName = "  "),
            valid.copy(id = ""),
            valid.copy(version = 0),
        )

        assertThrows(IllegalArgumentException::class.java) {
            NodeKindCache.validate(listOf(valid, duplicate))
        }
        invalidRows.forEach { invalid ->
            assertThrows(IllegalArgumentException::class.java) {
                NodeKindCache.validate(listOf(valid, invalid))
            }
        }
        assertThrows(IllegalArgumentException::class.java) {
            NodeKindCache.validate(
                (0..1_000).map { index -> valid.copy(id = "type-$index", key = "kind-$index") },
            )
        }
    }

    @Test
    fun canonicalLocationKeysKeepLegacyMappingAndPreserveValidCustomKeys() {
        assertEquals("room", canonicalLocationKindKey(LocationKind.Room.name))
        assertEquals("shelf", canonicalLocationKindKey(LocationKind.Shelf.name))
        assertEquals("cabinet", canonicalLocationKindKey(LocationKind.Cabinet.name))
        assertEquals("drawer", canonicalLocationKindKey(LocationKind.Drawer.name))
        assertEquals("box", canonicalLocationKindKey(LocationKind.Box.name))
        assertEquals("box", canonicalLocationKindKey(LocationKind.OtherStorage.name))
        assertEquals("place", canonicalLocationKindKey(LocationKind.House.name))
        assertEquals("archive-crate", canonicalLocationKindKey("archive-crate"))
        assertEquals("place", canonicalLocationKindKey("Invalid Custom Key"))
    }
}
