package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Undo
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.DueDate
import io.github.lukaszliniewicz.pandary.domain.DueReason
import io.github.lukaszliniewicz.pandary.domain.Loan
import io.github.lukaszliniewicz.pandary.domain.dueWhen
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.LocalOpenBeside
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle

/** The current day, which can change while the app stays open in the background. */
@Composable
internal fun rememberToday(): LocalDate {
    var today by remember { mutableStateOf(LocalDate.now()) }
    LifecycleResumeEffect(Unit) {
        today = LocalDate.now()
        onPauseOrDispose {}
    }
    return today
}

internal fun longDate(date: LocalDate): String =
    date.format(DateTimeFormatter.ofLocalizedDate(FormatStyle.LONG).withLocale(Translations.locale))

/** One line above the results in Find, shown only when there is something to see. */
@Composable
internal fun DueSummary(
    dates: List<DueDate>,
    today: LocalDate,
    onOpen: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val overdue = dates.count { it.on < today }
    val ahead = dates.size - overdue
    Surface(
        onClick = onOpen,
        modifier = modifier.testTag("catalogue-due-summary"),
        shape = MaterialTheme.shapes.medium,
        color = if (overdue > 0) {
            PandaryDesign.colors.warningWash
        } else {
            MaterialTheme.colorScheme.surfaceVariant
        },
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.Event, contentDescription = null)
            Text(
                listOfNotNull(
                    overdue.takeIf { it > 0 }?.let {
                        t(
                            "{count, plural, one {# overdue} other {# overdue}}",
                            "count" to it,
                        )
                    },
                    ahead.takeIf { it > 0 }?.let {
                        t(
                            "{count, plural, one {# coming up} other {# coming up}}",
                            "count" to it,
                        )
                    },
                ).joinToString(" · "),
                style = MaterialTheme.typography.titleSmall,
            )
        }
    }
}

@Composable
internal fun DueScreen(
    dates: List<DueDate>,
    today: LocalDate,
    pendingNodeIds: Set<String>,
    ready: Boolean,
    onOpenRecord: (CatalogueEntry) -> Unit,
    /** Null when the workspace has no property to record a service in. */
    onServiced: ((CatalogueEntry) -> Unit)?,
    onReturned: (CatalogueEntry) -> Unit = {},
) {
    var returning by remember { mutableStateOf<DueDate?>(null) }
    val (overdue, ahead) = dates.partition { it.on < today }
    LazyColumn(
        modifier = Modifier.fillMaxSize().testTag("due-screen"),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (dates.isEmpty()) {
            item {
                Text(
                    if (ready) {
                        t(
                            "Nothing is due in the next two months. A record with a warranty, an expiry date, a service interval or a date to be back by shows up here in time.",
                        )
                    } else {
                        t("Reading your records…")
                    },
                    color = PandaryDesign.colors.muted,
                )
            }
        }
        listOf(
            Triple("overdue", t("Overdue"), overdue),
            Triple("coming-up", t("Coming up"), ahead),
        ).forEach { (key, title, group) ->
            dueGroup(key, title, group, today, pendingNodeIds, onOpenRecord, onServiced) {
                returning = it
            }
        }
    }
    returning?.let { due ->
        ReturnDialog(
            title = due.entry.cardTitle(),
            loan = due.loan ?: Loan(lentTo = null, dueBack = due.on),
            onDismiss = { returning = null },
            onConfirm = {
                returning = null
                onReturned(due.entry)
            },
        )
    }
}

private fun LazyListScope.dueGroup(
    key: String,
    title: String,
    dates: List<DueDate>,
    today: LocalDate,
    pendingNodeIds: Set<String>,
    onOpenRecord: (CatalogueEntry) -> Unit,
    onServiced: ((CatalogueEntry) -> Unit)?,
    onReturned: (DueDate) -> Unit,
) {
    if (dates.isEmpty()) return
    item(key = key) {
        Text(
            title,
            modifier = Modifier.padding(top = 4.dp).semantics { heading() },
            style = MaterialTheme.typography.titleMedium,
        )
    }
    items(dates, key = { "${it.entry.id}-${it.reason}" }) { due ->
        val late = due.on < today
        val place = due.entry.locationBreadcrumb
        RecordRow(
            entry = due.entry,
            place = due.loan?.lentTo
                ?.let { name ->
                    listOf(t("Lent to {name}", "name" to name), place).filter(String::isNotBlank)
                }
                ?.joinToString(" · ")
                ?: place.ifBlank { t("Loose / unassigned") },
            headline = dueHeadline(due.reason, late, longDate(due.on)),
            detail = dueWhen(due.on, today),
            late = late,
            waitingToSync = due.entry.id in pendingNodeIds,
            onOpen = { onOpenRecord(due.entry) },
            action = when (due.reason) {
                DueReason.Service -> onServiced?.let { record ->
                    RowAction(
                        label = t("Serviced today"),
                        icon = Icons.Rounded.Check,
                        tag = "due-serviced-${due.entry.id}",
                        description = t(
                            "{title}: serviced today",
                            "title" to due.entry.cardTitle(),
                        ),
                    ) { record(due.entry) }
                }

                DueReason.Loan -> returnedAction(due.entry) { onReturned(due) }

                else -> null
            },
        )
    }
}

/** What can be done with a row, on one button. */
internal class RowAction(
    val label: String,
    val icon: ImageVector,
    val tag: String,
    val description: String,
    val onClick: () -> Unit,
)

internal fun returnedAction(entry: CatalogueEntry, onClick: () -> Unit) = RowAction(
    label = t("Returned"),
    icon = Icons.AutoMirrored.Rounded.Undo,
    tag = "returned-${entry.id}",
    description = t("{title}: returned", "title" to entry.cardTitle()),
    onClick = onClick,
)

/** A record with what matters about it, as listed under Coming up, Lent out and Shopping list. */
@Composable
internal fun RecordRow(
    entry: CatalogueEntry,
    place: String,
    headline: String,
    detail: String?,
    late: Boolean,
    waitingToSync: Boolean,
    onOpen: () -> Unit,
    action: RowAction?,
) {
    PandaryCard(
        modifier = Modifier.fillMaxWidth(),
        selected = entry.id == LocalOpenBeside.current,
        onClick = onOpen,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(12.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            CatalogueThumbnail(entry)
            Column(Modifier.weight(1f)) {
                Text(
                    entry.cardTitle(),
                    style = MaterialTheme.typography.titleSmall,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    place,
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    headline,
                    modifier = Modifier.padding(top = 6.dp),
                    style = MaterialTheme.typography.bodyMedium,
                )
                detail?.let {
                    Text(
                        it,
                        style = MaterialTheme.typography.bodySmall,
                        color = if (late) {
                            MaterialTheme.colorScheme.error
                        } else {
                            PandaryDesign.colors.muted
                        },
                    )
                }
                if (action != null && waitingToSync) {
                    Text(
                        t("A change to this record is waiting to sync."),
                        style = MaterialTheme.typography.bodySmall,
                        color = PandaryDesign.colors.muted,
                    )
                } else if (action != null) {
                    TextButton(
                        onClick = action.onClick,
                        contentPadding = PaddingValues(end = 12.dp),
                        modifier = Modifier
                            .testTag(action.tag)
                            .semantics { contentDescription = action.description },
                    ) {
                        Icon(action.icon, contentDescription = null)
                        Text(" ${action.label}")
                    }
                }
            }
        }
    }
}

private fun dueHeadline(reason: DueReason, late: Boolean, date: String): String = when (reason) {
    DueReason.Warranty -> t("Warranty ends {date}", "date" to date)

    DueReason.Expiry ->
        if (late) t("Expired {date}", "date" to date) else t("Expires {date}", "date" to date)

    DueReason.Service -> t("Service {date}", "date" to date)

    DueReason.Loan -> t("Due back {date}", "date" to date)
}
