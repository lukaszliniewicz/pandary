package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueLineageEvent
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

@Composable
internal fun LineageHistoryCard(entry: CatalogueEntry) {
    PandaryCard(modifier = Modifier.fillMaxWidth().testTag("catalogue-lineage-history")) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            entry.lineageEvents.forEach { event ->
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .padding(vertical = 4.dp),
                    verticalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    Text(
                        "${lineageEventTitle(event)} · ${lineageOccurredLabel(event.occurredAt)}",
                        style = MaterialTheme.typography.titleSmall,
                    )
                    event.note?.takeIf(String::isNotBlank)?.let { note ->
                        Text(
                            detailPreviewText(note, DETAIL_ROW_VALUE_MAX_CHARS),
                            style = MaterialTheme.typography.bodySmall,
                            color = PandaryDesign.colors.muted,
                        )
                    }
                    event.members.forEach { member ->
                        Text(
                            buildString {
                                append(lineageRoleLabel(member.role))
                                append(" · ")
                                append(
                                    member.title?.takeIf(String::isNotBlank)
                                        ?: member.nodeId.take(8),
                                )
                                member.quantity?.let { quantity -> append(" · ×$quantity") }
                            },
                            style = MaterialTheme.typography.bodySmall,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    val hiddenMembers = (event.memberCount - event.members.size).coerceAtLeast(0)
                    if (hiddenMembers > 0) {
                        Text(
                            t(
                                "+{hiddenMembers, plural, one {# more lineage member} other {# more lineage members}} in the cached record",
                                "hiddenMembers" to hiddenMembers,
                            ),
                            style = MaterialTheme.typography.labelSmall,
                            color = PandaryDesign.colors.faint,
                        )
                    }
                }
            }
            val hiddenEvents = (entry.lineageEventCount - entry.lineageEvents.size).coerceAtLeast(0)
            if (hiddenEvents > 0) {
                Text(
                    t(
                        "{hiddenEvents, plural, one {# older lineage event remains} other {# older lineage events remain}} in the complete cached record.",
                        "hiddenEvents" to hiddenEvents,
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
    }
}

private fun lineageRoleLabel(role: String): String = when (role.trim().lowercase()) {
    "source" -> t("Source")
    "target" -> t("Target")
    "result" -> t("Result")
    else -> role.replaceFirstChar { character -> character.titlecase() }
}

internal fun lineageEventTitle(event: CatalogueLineageEvent): String = when (event.eventType) {
    "split" -> t("Quantity split")
    "merge" -> t("Records merged")
    "crop" -> t("Cropped the cover photo")
    else -> t("Lineage event")
}

internal fun lineageOccurredLabel(value: String): String = runCatching {
    LINEAGE_TIME_FORMATTER.format(Instant.parse(value))
}.getOrElse { detailPreviewText(value, DETAIL_VALUE_MAX_CHARS) }

private val LINEAGE_TIME_FORMATTER: DateTimeFormatter
    get() = DateTimeFormatter
        .ofPattern("yyyy-MM-dd HH:mm", Translations.locale)
        .withZone(ZoneId.systemDefault())
