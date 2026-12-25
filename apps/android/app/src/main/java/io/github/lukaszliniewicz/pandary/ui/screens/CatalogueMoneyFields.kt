package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.text.t
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

@Composable
internal fun CatalogueMoneyFields(raw: String, allowEstimate: Boolean, onChange: (String) -> Unit) {
    val latestRaw = rememberUpdatedState(raw)
    val latestOnChange = rememberUpdatedState(onChange)
    val fields = runCatching { Json.parseToJsonElement(raw) as? JsonObject }.getOrNull()
    fun field(key: String): String = (fields?.get(key) as? JsonPrimitive)?.content.orEmpty()
    val basis = field("basis").ifEmpty { "user_provided" }
    val choices = listOfNotNull(
        "user_provided" to t("User-provided"),
        "evidence" to t("From evidence"),
        ("estimate" to t("Estimate")).takeIf { allowEstimate },
    )
    var basisOpen by remember { mutableStateOf(false) }

    fun update(key: String, text: String) {
        // Retained input callbacks must merge into the latest draft, including the other fields.
        val current = runCatching {
            Json.parseToJsonElement(latestRaw.value) as? JsonObject
        }.getOrNull()
        fun currentField(member: String) =
            (current?.get(member) as? JsonPrimitive)?.content.orEmpty()
        val values = listOf("amount", "currency", "as_of", "notes").associateWith(::currentField)
            .toMutableMap()
        values["basis"] = currentField("basis").ifEmpty { "user_provided" }
        values[key] = if (key == "currency") text.uppercase() else text
        latestOnChange.value(
            buildJsonObject {
                put("amount", values.getValue("amount").trim())
                put("currency", values.getValue("currency").trim())
                put("basis", values.getValue("basis"))
                values.getValue("as_of").trim().takeIf(String::isNotEmpty)
                    ?.let { put("as_of", it) }
                values.getValue("notes").takeIf(String::isNotEmpty)?.let { put("notes", it) }
            }.toString(),
        )
    }

    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                value = field("amount"),
                onValueChange = { update("amount", it) },
                modifier = Modifier.weight(1f).testTag("catalogue-money-amount"),
                label = { Text(t("Amount")) },
                placeholder = { Text(t("249.99")) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                singleLine = true,
            )
            OutlinedTextField(
                value = field("currency"),
                onValueChange = { update("currency", it) },
                modifier = Modifier.weight(0.65f).testTag("catalogue-money-currency"),
                label = { Text(t("Currency")) },
                placeholder = { Text(t("PLN")) },
                keyboardOptions = KeyboardOptions(
                    capitalization = KeyboardCapitalization.Characters,
                ),
                singleLine = true,
            )
        }
        Text(t("Source basis"))
        Box {
            OutlinedButton(
                onClick = { basisOpen = true },
                modifier = Modifier.fillMaxWidth().testTag("catalogue-money-basis"),
            ) {
                Text(choices.firstOrNull { it.first == basis }?.second ?: t("Choose source basis"))
            }
            DropdownMenu(expanded = basisOpen, onDismissRequest = { basisOpen = false }) {
                choices.forEach { (key, label) ->
                    DropdownMenuItem(
                        text = { Text(label) },
                        modifier = Modifier.testTag("catalogue-money-basis-$key"),
                        onClick = {
                            update("basis", key)
                            basisOpen = false
                        },
                    )
                }
            }
        }
        OutlinedTextField(
            value = field("as_of"),
            onValueChange = { update("as_of", it) },
            modifier = Modifier.fillMaxWidth().testTag("catalogue-money-date"),
            label = { Text(t("Value date (optional)")) },
            placeholder = { Text(t("YYYY-MM-DD")) },
            singleLine = true,
        )
        OutlinedTextField(
            value = field("notes"),
            onValueChange = { update("notes", it) },
            modifier = Modifier.fillMaxWidth().testTag("catalogue-money-notes"),
            label = { Text(t("Notes (optional)")) },
            maxLines = 3,
        )
        Text(t("Use a decimal point. Estimates retain their label after review."))
    }
}
