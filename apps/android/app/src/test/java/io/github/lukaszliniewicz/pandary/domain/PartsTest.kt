package io.github.lukaszliniewicz.pandary.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PartsTest {
    private val room = entry("room").copy(isStructural = true, isContainer = true)
    private val printer = entry("printer", parentId = "room")
    private val hotend = entry("hotend", parentId = "printer").copy(isPart = true)
    private val nozzle = entry("nozzle", parentId = "hotend").copy(isPart = true)
    private val spare = entry("spare", parentId = "room")
    private val all = listOf(room, printer, hotend, nozzle, spare)

    @Test
    fun listsOnlyWhatIsFittedDirectlyAndStillInUse() {
        val worn = entry("worn", parentId = "printer").copy(isPart = true, isArchived = true)
        val inDrawer = entry("drawer", parentId = "printer")
        assertEquals(listOf(hotend), fittedIn("printer", all + worn + inDrawer))
    }

    @Test
    fun offersNoPlaceNoLoopAndNothingThatIsThereAlready() {
        assertEquals(listOf("spare"), thingsToFitInto(hotend, all).map { it.id })
        assertEquals(listOf("spare"), thingsToFitInto(printer, all).map { it.id })
        assertEquals(listOf("nozzle", "spare"), thingsThatFit(printer, all).map { it.id })
        assertEquals(listOf("spare"), thingsThatFit(nozzle, all).map { it.id })
        // What is only kept in the printer can still be fitted in it.
        val inDrawer = entry("drawer", parentId = "printer")
        assertTrue(inDrawer in thingsThatFit(printer, all + inDrawer))
        assertTrue(printer in thingsToFitInto(inDrawer, all + inDrawer))
        // A change waiting on the phone, or a row that only the server has, is no record yet.
        val remote = spare.copy(id = "remote", isCachedCanonical = false)
        assertFalse(remote in thingsThatFit(printer, all + remote))
    }

    @Test
    fun saysWhatItIsAPartOfBeforeWhereThatIs() {
        val path = "Home › Workshop › Printer #4"
        assertEquals(path, spare.copy(locationBreadcrumb = path).whereText())
        assertEquals(
            "Part of Printer #4, in Home › Workshop",
            nozzle.copy(locationBreadcrumb = path).whereText(),
        )
        assertEquals("Part of Sensor", nozzle.copy(locationBreadcrumb = "Sensor").whereText())
        assertEquals("", nozzle.whereText())
    }

    @Test
    fun aLotIsMoreThanOneThatSomebodyCounted() {
        assertTrue(spare.copy(quantity = 8, quantityIsCanonical = true).isLot)
        assertFalse(spare.copy(quantity = 8).isLot)
        assertFalse(spare.copy(quantity = 1, quantityIsCanonical = true).isLot)
        assertFalse(spare.isLot)
    }

    @Test
    fun knowsTheReasonsOfTheServer() {
        assertEquals(LeftAs.WornOut, LeftAs.of("worn_out"))
        assertEquals(null, LeftAs.of("evaporated"))
        assertFalse(LeftAs.TakenApart in LeftAs.choices)
    }

    private fun entry(id: String, parentId: String? = null) = CatalogueEntry(
        id = id,
        source = CatalogueEntrySource.Canonical,
        title = id,
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "",
        description = null,
        localNote = null,
        quantity = null,
        localPhotoPath = null,
        representativeMediaId = null,
        representativeMediaUrl = null,
        audioPath = null,
        labels = emptyList(),
        tags = emptyList(),
        facts = emptyList(),
        searchTerms = emptyList(),
        sortTimestamp = 0,
        version = 1,
        isCachedCanonical = true,
        hasValidCachedDetail = true,
        parentId = parentId,
    )
}
