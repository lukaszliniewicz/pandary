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
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material.icons.rounded.ShoppingCart
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.MAX_QUANTITY
import io.github.lukaszliniewicz.pandary.domain.Stock
import io.github.lukaszliniewicz.pandary.domain.StockedRecord
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

private val MAX_DIGITS = MAX_QUANTITY.toString().length

private val Stock.leftText: String get() = if (left ==
    0
) {
    t("None left")
} else {
    t(
        "{count, plural, one {# left} other {# left}}",
        "count" to left,
    )
}

/** How many are left, on the page of the record, with the quick counts. */
@Composable
internal fun StockCard(
    stock: Stock,
    /** Counting goes on while an earlier count waits to sync; other changes do not. */
    canCount: Boolean,
    onUsedOne: (() -> Unit)?,
    onAdd: (() -> Unit)?,
    onChange: (() -> Unit)?,
) {
    PandaryCard(modifier = Modifier.fillMaxWidth().testTag("catalogue-stock")) {
        Column(Modifier.padding(start = 16.dp, top = 14.dp, end = 16.dp, bottom = 6.dp)) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Rounded.ShoppingCart, contentDescription = null)
                Column {
                    Text(stock.leftText, style = MaterialTheme.typography.titleMedium)
                    Text(
                        listOfNotNull(
                            stock.minimum?.let {
                                t("Keep at least {minimum, number}", "minimum" to it)
                            },
                            t("Buy {count, number}", "count" to stock.buy)
                                .takeIf { stock.buy > 0 },
                        ).joinToString(" · "),
                        style = MaterialTheme.typography.bodyMedium,
                        color = PandaryDesign.colors.muted,
                    )
                }
            }
            // In line with the text beside the icon.
            FlowRow(
                modifier = Modifier.padding(start = 36.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                onUsedOne?.let {
                    TextButton(
                        onClick = it,
                        enabled = canCount && stock.left > 0,
                        contentPadding = PaddingValues(end = 12.dp),
                        modifier = Modifier.testTag("catalogue-used-one"),
                    ) { Text(t("Used one")) }
                }
                onAdd?.let {
                    TextButton(
                        onClick = it,
                        enabled = canCount,
                        modifier = Modifier.testTag("catalogue-stock-add"),
                    ) { Text(t("Add")) }
                }
                onChange?.let {
                    TextButton(
                        onClick = it,
                        modifier = Modifier.testTag("catalogue-stock-change"),
                    ) { Text(t("Change")) }
                }
            }
        }
    }
}

/** Asks how many were bought, starting from what the list says. */
@Composable
internal fun AddStockDialog(
    title: String,
    suggested: Int,
    onDismiss: () -> Unit,
    onAdd: (Int) -> Unit,
) {
    var count by rememberSaveable { mutableStateOf(suggested.coerceAtLeast(1).toString()) }
    val number = count.toIntOrNull()?.takeIf { it in 1..MAX_QUANTITY }
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("add-stock-dialog"),
        title = {
            Text(
                detailPreviewText(
                    t("Add to “{title}”", "title" to title),
                    DETAIL_ROW_LABEL_MAX_CHARS,
                ),
            )
        },
        text = {
            NumberField(t("How many did you get?"), count, "add-stock-count") { count = it }
        },
        confirmButton = {
            Button(
                onClick = { number?.let(onAdd) },
                enabled = number != null,
                modifier = Modifier.testTag("add-stock-save"),
            ) { Text(t("Add")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}

/** The numbers themselves, for a first count or a correction. */
@Composable
internal fun StockDialog(
    title: String,
    stock: Stock,
    /** False when this workspace retired "To buy". */
    canAskToBuy: Boolean,
    onDismiss: () -> Unit,
    onSave: (Stock) -> Unit,
) {
    var quantity by rememberSaveable { mutableStateOf(stock.left.toString()) }
    var minimum by rememberSaveable { mutableStateOf(stock.minimum?.toString().orEmpty()) }
    var toBuy by rememberSaveable { mutableStateOf(stock.toBuy?.toString().orEmpty()) }
    val next = Stock(quantity.toIntOrNull(), minimum.toIntOrNull(), toBuy.toIntOrNull())
    val usable = next.quantity in 0..MAX_QUANTITY &&
        (minimum.isEmpty() || next.minimum in 1..MAX_QUANTITY) &&
        (toBuy.isEmpty() || next.toBuy in 1..MAX_QUANTITY)
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("stock-dialog"),
        title = {
            Text(
                detailPreviewText(
                    t("Stock of “{title}”", "title" to title),
                    DETAIL_ROW_LABEL_MAX_CHARS,
                ),
            )
        },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                NumberField(t("You have"), quantity, "stock-quantity") { quantity = it }
                NumberField(
                    t("Keep at least"),
                    minimum,
                    "stock-minimum",
                    t("With fewer than that, it goes on your shopping list."),
                ) { minimum = it }
                if (canAskToBuy) {
                    NumberField(
                        t("To buy anyway"),
                        toBuy,
                        "stock-to-buy",
                        t("Puts it on the list once, even if you have enough."),
                    ) { toBuy = it }
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onSave(next) },
                enabled = usable,
                modifier = Modifier.testTag("stock-save"),
            ) { Text(t("Save")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}

@Composable
private fun NumberField(
    label: String,
    value: String,
    tag: String,
    help: String? = null,
    onChange: (String) -> Unit,
) {
    OutlinedTextField(
        value = value,
        onValueChange = { typed -> onChange(typed.filter(Char::isDigit).take(MAX_DIGITS)) },
        modifier = Modifier.fillMaxWidth().testTag(tag),
        label = { Text(label) },
        supportingText = help?.let { { Text(it) } },
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        singleLine = true,
    )
}

/** One line above the results in Find, shown only when there is something to buy. */
@Composable
internal fun ShoppingSummary(count: Int, onOpen: () -> Unit, modifier: Modifier = Modifier) {
    Surface(
        onClick = onOpen,
        modifier = modifier.testTag("catalogue-shopping-summary"),
        shape = MaterialTheme.shapes.medium,
        color = MaterialTheme.colorScheme.surfaceVariant,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.ShoppingCart, contentDescription = null)
            Text(
                t(
                    "{count, plural, one {# to buy} other {# to buy}}",
                    "count" to count,
                ),
                style = MaterialTheme.typography.titleSmall,
            )
        }
    }
}

/** What to buy, and what there is enough of. */
@Composable
internal fun ShoppingScreen(
    stocked: List<StockedRecord>,
    /** Records with a change that has to sync before the next one; a count is not one. */
    blockedNodeIds: Set<String>,
    ready: Boolean,
    onOpenRecord: (CatalogueEntry) -> Unit,
    onCount: (entry: CatalogueEntry, by: Int) -> Unit,
) {
    var adding by remember { mutableStateOf<StockedRecord?>(null) }
    val (toBuy, enough) = stocked.partition { it.stock.buy > 0 }
    LazyColumn(
        modifier = Modifier.fillMaxSize().testTag("shopping-screen"),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (toBuy.isEmpty()) {
            item {
                Text(
                    when {
                        !ready -> t("Reading your records…")

                        enough.isEmpty() ->
                            t(
                                "Your list is empty. Open a thing you use up, choose Stock from More and say how many you want to keep. It turns up here when there are fewer.",
                            )

                        else -> t(
                            "Nothing to buy. You have enough of everything you keep in stock.",
                        )
                    },
                    color = PandaryDesign.colors.muted,
                )
            }
        }
        listOf(
            Triple("to-buy", t("To buy"), toBuy),
            Triple("enough-at-home", t("Enough at home"), enough),
        ).forEach { (key, title, group) ->
            if (group.isEmpty()) return@forEach
            item(key = key) {
                Text(
                    title,
                    modifier = Modifier.padding(top = 4.dp).semantics { heading() },
                    style = MaterialTheme.typography.titleMedium,
                )
            }
            items(group, key = { it.entry.id }) { record ->
                val (entry, stock) = record
                val detail = when {
                    stock.buy > 0 && stock.left == 0 && stock.minimum != null -> t(
                        "None left, keep at least {minimum, number}",
                        "minimum" to stock.minimum,
                    )

                    stock.buy > 0 && stock.minimum != null -> t(
                        "{count, plural, one {# left, keep at least {minimum, number}} other {# left, keep at least {minimum, number}}}",
                        "count" to stock.left,
                        "minimum" to stock.minimum,
                    )

                    stock.buy > 0 -> stock.leftText

                    stock.minimum != null -> t(
                        "Keep at least {minimum, number}",
                        "minimum" to stock.minimum,
                    )

                    else -> null
                }
                RecordRow(
                    entry = entry,
                    place = entry.locationBreadcrumb.ifBlank { t("No place") },
                    headline = if (stock.buy >
                        0
                    ) {
                        t("Buy {count, number}", "count" to stock.buy)
                    } else {
                        stock.leftText
                    },
                    detail = detail,
                    late = stock.left == 0,
                    waitingToSync = entry.id in blockedNodeIds,
                    onOpen = { onOpenRecord(entry) },
                    action = if (stock.buy > 0) {
                        RowAction(
                            label = t("Bought"),
                            icon = Icons.Rounded.Check,
                            tag = "bought-${entry.id}",
                            description = t("{title}: bought", "title" to entry.cardTitle()),
                        ) { adding = record }
                    } else {
                        RowAction(
                            label = t("Used one"),
                            icon = Icons.Rounded.Remove,
                            tag = "used-one-${entry.id}",
                            description = t("{title}: used one", "title" to entry.cardTitle()),
                        ) { onCount(entry, -1) }
                    },
                )
            }
        }
    }
    adding?.let { record ->
        AddStockDialog(
            title = record.entry.cardTitle(),
            suggested = record.stock.buy,
            onDismiss = { adding = null },
            onAdd = { by ->
                adding = null
                onCount(record.entry, by)
            },
        )
    }
}
