package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Handshake
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SelectableDates
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.DUE_BACK_KEY
import io.github.lukaszliniewicz.pandary.domain.LENT_ON_KEY
import io.github.lukaszliniewicz.pandary.domain.LentRecord
import io.github.lukaszliniewicz.pandary.domain.Loan
import io.github.lukaszliniewicz.pandary.domain.MAX_BORROWER_LENGTH
import io.github.lukaszliniewicz.pandary.domain.dueWhen
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset

private const val SUGGESTED_BORROWERS = 5

private fun dueBackText(dueBack: LocalDate, today: LocalDate): String =
    t("Due back {dueBack}", "dueBack" to longDate(dueBack)) + ". " +
        dueWhen(dueBack, today)

/** Who has the record, on its page, with the way back. */
@Composable
internal fun LoanCard(
    loan: Loan,
    canEdit: Boolean,
    onReturned: (() -> Unit)?,
    onChange: (() -> Unit)?,
) {
    val today = rememberToday()
    PandaryCard(modifier = Modifier.fillMaxWidth().testTag("catalogue-loan")) {
        Column(Modifier.padding(start = 16.dp, top = 14.dp, end = 16.dp, bottom = 6.dp)) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Rounded.Handshake, contentDescription = null)
                Column {
                    loan.lentTo?.let { name ->
                        Text(
                            t("Lent to {name}", "name" to name),
                            style = MaterialTheme.typography.titleMedium,
                        )
                    }
                    loan.lentOn?.takeIf { loan.lentTo != null }?.let {
                        Text(
                            t("Since {date}", "date" to longDate(it)),
                            style = MaterialTheme.typography.bodyMedium,
                        )
                    }
                    loan.dueBack?.let {
                        Text(
                            dueBackText(it, today),
                            style = MaterialTheme.typography.bodyMedium,
                            color = if (it < today) {
                                MaterialTheme.colorScheme.error
                            } else {
                                PandaryDesign.colors.muted
                            },
                        )
                    }
                }
            }
            // In line with the text beside the icon.
            Row(
                modifier = Modifier.padding(start = 36.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                onReturned?.let {
                    TextButton(
                        onClick = it,
                        enabled = canEdit,
                        contentPadding = PaddingValues(end = 12.dp),
                        modifier = Modifier.testTag("catalogue-returned"),
                    ) { Text(t("Returned")) }
                }
                onChange?.let {
                    TextButton(
                        onClick = it,
                        enabled = canEdit,
                        modifier = Modifier.testTag("catalogue-loan-change"),
                    ) { Text(t("Change")) }
                }
            }
        }
    }
}

@Composable
internal fun LendDialog(
    title: String,
    /** The loan to correct, when there is one. */
    loan: Loan?,
    /** People who have something now, offered while a name is typed. */
    borrowers: List<String>,
    /** The dates this workspace keeps; the server refuses the others. */
    dates: Set<String>,
    onDismiss: () -> Unit,
    onSave: (Loan) -> Unit,
) {
    var lentTo by rememberSaveable { mutableStateOf(loan?.lentTo.orEmpty()) }
    var lentOn by rememberSaveable {
        mutableStateOf(
            if (loan == null) LocalDate.now().takeIf { LENT_ON_KEY in dates } else loan.lentOn,
        )
    }
    var dueBack by rememberSaveable { mutableStateOf(loan?.dueBack) }
    val backwards = lentOn?.let { since -> dueBack?.let { it < since } } == true
    val name = lentTo.trim()
    val suggestions = borrowers
        .filter { it.contains(name, ignoreCase = true) && it != name }
        .take(SUGGESTED_BORROWERS)
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("lend-dialog"),
        title = {
            Text(
                detailPreviewText(
                    if (loan ==
                        null
                    ) {
                        t("Lend “{title}”", "title" to title)
                    } else {
                        t(
                            "Loan of “{title}”",
                            "title" to title,
                        )
                    },
                    DETAIL_ROW_LABEL_MAX_CHARS,
                ),
            )
        },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                OutlinedTextField(
                    value = lentTo,
                    onValueChange = { lentTo = it.take(MAX_BORROWER_LENGTH) },
                    modifier = Modifier.fillMaxWidth().testTag("lend-to"),
                    label = { Text(t("Lent to")) },
                    keyboardOptions = KeyboardOptions(
                        capitalization = KeyboardCapitalization.Words,
                    ),
                    singleLine = true,
                )
                if (suggestions.isNotEmpty()) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        suggestions.forEach { suggestion ->
                            SuggestionChip(
                                onClick = { lentTo = suggestion },
                                label = { Text(suggestion) },
                            )
                        }
                    }
                }
                if (LENT_ON_KEY in dates) {
                    DateRow(
                        t("Since"),
                        lentOn,
                        t("Not known"),
                        "lend-since",
                        t("Clear since"),
                    ) { lentOn = it }
                }
                if (DUE_BACK_KEY in dates) {
                    DateRow(
                        t("Due back"),
                        dueBack,
                        t("No date agreed"),
                        "lend-due",
                        t("Clear due back"),
                        from = lentOn,
                    ) {
                        dueBack = it
                    }
                }
                if (backwards) {
                    Text(
                        t("The return date is before the day it was lent."),
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onSave(Loan(name, lentOn, dueBack)) },
                enabled = name.isNotEmpty() && !backwards,
                modifier = Modifier.testTag("lend-save"),
            ) { Text(if (loan == null) t("Lend") else t("Save")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}

/** A date to tap and choose, or to leave out. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DateRow(
    label: String,
    date: LocalDate?,
    empty: String,
    tag: String,
    clearDescription: String,
    from: LocalDate? = null,
    onChange: (LocalDate?) -> Unit,
) {
    var choosing by rememberSaveable { mutableStateOf(false) }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(
                label,
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
            TextButton(
                onClick = { choosing = true },
                contentPadding = PaddingValues(end = 12.dp),
                modifier = Modifier.testTag(tag),
            ) { Text(date?.let(::longDate) ?: empty) }
        }
        if (date != null) {
            IconButton(onClick = { onChange(null) }) {
                Icon(
                    Icons.Rounded.Close,
                    contentDescription = clearDescription,
                )
            }
        }
    }
    if (choosing) {
        val state = rememberDatePickerState(
            initialSelectedDateMillis = (date ?: from ?: LocalDate.now()).toPickerMillis(),
            selectableDates = object : SelectableDates {
                override fun isSelectableDate(utcTimeMillis: Long): Boolean =
                    from == null || utcTimeMillis >= from.toPickerMillis()
            },
        )
        DatePickerDialog(
            onDismissRequest = { choosing = false },
            confirmButton = {
                TextButton(
                    onClick = {
                        onChange(state.selectedDateMillis?.toPickedDate())
                        choosing = false
                    },
                ) { Text(t("Choose")) }
            },
            dismissButton = {
                TextButton(onClick = { choosing = false }) { Text(t("Cancel")) }
            },
        ) { DatePicker(state) }
    }
}

/** The picker counts days as UTC midnights, wherever the phone is. */
private fun LocalDate.toPickerMillis(): Long =
    atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()

private fun Long.toPickedDate(): LocalDate =
    Instant.ofEpochMilli(this).atZone(ZoneOffset.UTC).toLocalDate()

/** Asks first: one tap would forget who had the thing. */
@Composable
internal fun ReturnDialog(title: String, loan: Loan, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    val shortTitle = detailPreviewText(title, DETAIL_ROW_LABEL_MAX_CHARS)
    val lentTo = loan.lentTo
    val lentOn = loan.lentOn
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.testTag("return-dialog"),
        title = { Text(t("Is it back?")) },
        text = {
            Text(
                when {
                    lentTo != null && lentOn != null -> t(
                        "“{title}” was lent to {name} on {date}.",
                        "title" to shortTitle,
                        "name" to lentTo,
                        "date" to longDate(lentOn),
                    )

                    lentTo != null -> t(
                        "“{title}” was lent to {name}.",
                        "title" to shortTitle,
                        "name" to lentTo,
                    )

                    lentOn != null -> t(
                        "“{title}” was due back on {date}.",
                        "title" to shortTitle,
                        "date" to longDate(lentOn),
                    )

                    else -> t(
                        "“{title}” was due back.",
                        "title" to shortTitle,
                    )
                },
            )
        },
        confirmButton = {
            Button(onClick = onConfirm, modifier = Modifier.testTag("return-confirm")) {
                Text(t("It is back"))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Not yet")) } },
    )
}

/** One line above the results in Find, shown only when something is lent out. */
@Composable
internal fun LentSummary(count: Int, onOpen: () -> Unit, modifier: Modifier = Modifier) {
    Surface(
        onClick = onOpen,
        modifier = modifier.testTag("catalogue-lent-summary"),
        shape = MaterialTheme.shapes.medium,
        color = MaterialTheme.colorScheme.surfaceVariant,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.Handshake, contentDescription = null)
            Text(
                t(
                    "{count, plural, one {# lent out} other {# lent out}}",
                    "count" to count,
                ),
                style = MaterialTheme.typography.titleSmall,
            )
        }
    }
}

/** Who has what and since when, by person. */
@Composable
internal fun LentOutScreen(
    lent: List<LentRecord>,
    today: LocalDate,
    pendingNodeIds: Set<String>,
    ready: Boolean,
    onOpenRecord: (CatalogueEntry) -> Unit,
    onReturned: (CatalogueEntry) -> Unit,
) {
    val people = remember(lent) { lent.groupBy { it.lentTo.lowercase() }.values.toList() }
    var returning by remember { mutableStateOf<LentRecord?>(null) }
    LazyColumn(
        modifier = Modifier.fillMaxSize().testTag("lent-screen"),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (lent.isEmpty()) {
            item {
                Text(
                    if (ready) {
                        t(
                            "Everything is at home. Open a record and choose Lend from More when someone borrows it.",
                        )
                    } else {
                        t("Reading your records…")
                    },
                    color = PandaryDesign.colors.muted,
                )
            }
        }
        people.forEach { items ->
            item(key = "person-${items.first().lentTo.lowercase()}") {
                Text(
                    items.first().lentTo,
                    modifier = Modifier.padding(top = 4.dp).semantics { heading() },
                    style = MaterialTheme.typography.titleMedium,
                )
            }
            items(items, key = { it.entry.id }) { record ->
                val dueBack = record.loan.dueBack
                RecordRow(
                    entry = record.entry,
                    place = record.entry.locationBreadcrumb.let {
                        if (it.isBlank()) {
                            t("No place")
                        } else {
                            t("Belongs in {place}", "place" to it)
                        }
                    },
                    headline =
                        record.loan.lentOn?.let { t("Since {date}", "date" to longDate(it)) }
                            ?: t("Since when is not known"),
                    detail = dueBack?.let { dueBackText(it, today) },
                    late = dueBack != null && dueBack < today,
                    waitingToSync = record.entry.id in pendingNodeIds,
                    onOpen = { onOpenRecord(record.entry) },
                    action = returnedAction(record.entry) { returning = record },
                )
            }
        }
    }
    returning?.let { record ->
        ReturnDialog(
            title = record.entry.cardTitle(),
            loan = record.loan,
            onDismiss = { returning = null },
            onConfirm = {
                returning = null
                onReturned(record.entry)
            },
        )
    }
}
