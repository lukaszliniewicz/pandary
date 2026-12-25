package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.OutboxRecord
import io.github.lukaszliniewicz.pandary.domain.SyncActivityRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import java.time.LocalDate
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class QueuePresentationTest {
    @Test
    fun syncedHistoryIsNotCountedAsWaitingWork() {
        assertTrue(isUnresolvedQueueEntry(entry(SyncState.Conflict)))
        assertFalse(isUnresolvedQueueEntry(entry(SyncState.Synced)))
        assertFalse(isUnresolvedQueueEntry(entry(SyncState.Superseded)))
    }

    @Test
    fun collectionConflictExplainsTheChoiceWithoutShowingTheRawCode() {
        val copy = queueIssueCopy(entry(SyncState.Conflict))

        assertEquals(
            "Pandary's Collection memberships changed after this edit was saved. " +
                "Use server to discard the phone's edit, or Keep mine to apply it to the " +
                "latest server version.",
            copy,
        )
    }

    @Test
    fun workBlockedBehindAFailedStepSaysWhatToDo() {
        val copy = queueIssueCopy(
            entry(SyncState.Pending).copy(
                operation = OutboxOperation.UploadMedia,
                lastError = null,
                waitingForFailedStep = true,
            ),
        )

        assertEquals(
            "Waiting for an earlier step in this chain that needs attention. Try again " +
                "there first, and this work will continue.",
            copy,
        )
    }

    @Test
    fun everyOperationHasPlainWordsAndNoInternalNames() {
        val labels = enumValues<OutboxOperation>().map { queueOperationLabel(it) }

        assertTrue(labels.all { it.isNotBlank() })
        labels.forEach { label ->
            assertFalse(label, label.contains("evidence", ignoreCase = true))
            assertFalse(label, label.contains("observation", ignoreCase = true))
            assertFalse(label, label.contains("immutable", ignoreCase = true))
        }
        assertEquals("Photo uploaded", queueOperationLabel(OutboxOperation.UploadMedia))
        assertEquals("Capture saved", queueOperationLabel(OutboxOperation.CreateObservation))
    }

    @Test
    fun captureTitlesUseTheNamingTable() {
        assertEquals(
            "Not named yet",
            queueEntryTitle(entry(SyncState.Pending).copy(title = "Unclassified photo")),
        )
        assertEquals("Photos", queueEntryTitle(entry(SyncState.Pending).copy(title = "Evidence")))
        assertEquals(
            "Add to “Glasses”",
            queueEntryTitle(
                entry(SyncState.Pending).copy(
                    operation = OutboxOperation.AppendObservation,
                    title = "Add to Glasses",
                ),
            ),
        )
        assertEquals(
            "Box of cables",
            queueEntryTitle(entry(SyncState.Pending).copy(title = "Box of cables")),
        )
    }

    @Test
    fun historyIsGroupedByDayNewestFirst() {
        val rows = listOf(
            outboxRow("newer-today", day(2026, 12, 20, hour = 9)),
            outboxRow("older-today", day(2026, 12, 20, hour = 4)),
            outboxRow("yesterday", day(2026, 12, 19, hour = 22)),
            serverRow("older", day(2026, 12, 17, hour = 12)),
        )

        val days = queueHistoryDays(rows, ZoneOffset.UTC)

        assertEquals(
            listOf(
                LocalDate.of(2026, 12, 20),
                LocalDate.of(2026, 12, 19),
                LocalDate.of(2026, 12, 17),
            ),
            days.map(QueueHistoryDay::date),
        )
        assertEquals(
            listOf("newer-today", "older-today"),
            days.first().rows.map(QueueHistoryRow::key),
        )
    }

    @Test
    fun dayLabelsSayTodayAndYesterdayBeforeTheDate() {
        val today = LocalDate.of(2026, 12, 20)

        assertEquals("Today", queueDayLabel(today, today))
        assertEquals("Yesterday", queueDayLabel(today.minusDays(1), today))
        assertEquals("18 Dec 2026", queueDayLabel(today.minusDays(2), today))
    }

    @Test
    fun clockTimeIsLocalToTheGivenZone() {
        val instant = day(2026, 12, 20, hour = 4, minute = 31)

        assertEquals("04:31", queueClockTime(instant, ZoneOffset.UTC))
    }

    private fun outboxRow(id: String, createdAt: Long) = QueueHistoryRow.Outbox(
        entry(SyncState.Synced).copy(id = id, createdAt = createdAt),
    )

    private fun serverRow(id: String, createdAt: Long) = QueueHistoryRow.Server(
        SyncActivityRecord(
            id = id,
            entityId = "node",
            operation = "update",
            createdAt = createdAt,
        ),
    )

    private fun day(year: Int, month: Int, day: Int, hour: Int, minute: Int = 0): Long =
        LocalDate.of(year, month, day)
            .atTime(hour, minute)
            .toInstant(ZoneOffset.UTC)
            .toEpochMilli()

    private fun entry(state: SyncState) = OutboxRecord(
        id = "operation",
        aggregateId = "node",
        operation = OutboxOperation.ReplaceNodeCollections,
        title = "Catalogue record",
        detail = "Collection choices saved on this phone",
        createdAt = 1L,
        state = state,
        attemptCount = 1,
        errorCode = "version_conflict",
        lastError = "version_conflict",
        availableAt = 1L,
    )
}
