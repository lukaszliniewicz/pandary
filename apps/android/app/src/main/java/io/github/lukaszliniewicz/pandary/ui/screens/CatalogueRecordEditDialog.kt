package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.data.MAX_CANONICAL_NODE_NAME_LENGTH
import io.github.lukaszliniewicz.pandary.data.MAX_MOBILE_CANONICAL_DESCRIPTION_LENGTH
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** The name an edit starts from; never the "Untitled item" stand-in. */
internal fun CatalogueEntry.editableName(): String =
    if (titleSource == CatalogueTitleSource.Placeholder) "" else title

/**
 * True when saving [trimmedName] would change the record's accepted name. A record with
 * only a suggested name has none yet, so saving the suggestion unchanged adopts it.
 */
internal fun CatalogueEntry.nameEditChangesRecord(trimmedName: String): Boolean =
    titleSource != CatalogueTitleSource.Accepted || trimmedName != title.trim()

@Composable
internal fun CanonicalNodeEditDialog(
    entry: CatalogueEntry,
    onDismiss: () -> Unit,
    onSave: (name: String, description: String?, descriptionEdited: Boolean) -> Unit,
) {
    val initialDescription = entry.description
    val descriptionCanBeEdited = initialDescription.orEmpty().length <=
        MAX_MOBILE_CANONICAL_DESCRIPTION_LENGTH
    var name by rememberSaveable(entry.id) { mutableStateOf(entry.editableName()) }
    var description by rememberSaveable(entry.id) { mutableStateOf(initialDescription.orEmpty()) }
    var descriptionEdited by rememberSaveable(entry.id) { mutableStateOf(false) }
    val scrollState = rememberScrollState()
    val trimmedName = name.trim()
    val trimmedDescription = description.trim()
    val nameValid = trimmedName.length in 1..MAX_CANONICAL_NODE_NAME_LENGTH
    val descriptionValid = !descriptionEdited ||
        trimmedDescription.length <= MAX_MOBILE_CANONICAL_DESCRIPTION_LENGTH
    val descriptionChanged = descriptionEdited &&
        trimmedDescription.takeIf(String::isNotEmpty) != initialDescription
    val canSave = nameValid && descriptionValid &&
        (entry.nameEditChangesRecord(trimmedName) || descriptionChanged)
    val keepsSuggestedName = entry.titleSource == CatalogueTitleSource.Suggested &&
        trimmedName == entry.title.trim()

    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier
            .imePadding()
            .testTag("catalogue-edit-dialog"),
        title = { Text(t("Edit details")) },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 320.dp)
                    .verticalScroll(scrollState),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(
                    t(
                        "Saved on this phone first, then sent to Pandary. If another edit wins first, Queue will ask what to keep.",
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it.take(MAX_CANONICAL_NODE_NAME_LENGTH + 1) },
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("catalogue-edit-name"),
                    label = { Text(t("Name")) },
                    supportingText = {
                        Text(
                            if (keepsSuggestedName) {
                                t("Suggested name. Save to keep it.")
                            } else {
                                t(
                                    "1–{maximum} characters",
                                    "maximum" to MAX_CANONICAL_NODE_NAME_LENGTH,
                                )
                            },
                        )
                    },
                    isError = name.isNotEmpty() && !nameValid,
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Text,
                        imeAction = if (descriptionCanBeEdited) ImeAction.Next else ImeAction.Done,
                    ),
                    singleLine = true,
                )
                if (descriptionCanBeEdited) {
                    OutlinedTextField(
                        value = description,
                        onValueChange = {
                            description = it.take(MAX_MOBILE_CANONICAL_DESCRIPTION_LENGTH + 1)
                            descriptionEdited = true
                        },
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("catalogue-edit-description"),
                        label = { Text(t("Description (optional)")) },
                        supportingText = {
                            Text(
                                t(
                                    "Up to {maximum} characters on this phone",
                                    "maximum" to MAX_MOBILE_CANONICAL_DESCRIPTION_LENGTH,
                                ),
                            )
                        },
                        isError = descriptionEdited && !descriptionValid,
                        minLines = 4,
                        maxLines = 6,
                        keyboardOptions = KeyboardOptions(
                            keyboardType = KeyboardType.Text,
                            imeAction = ImeAction.Done,
                        ),
                    )
                } else {
                    Text(
                        t(
                            "This record has a long description. Editing its description on a phone would risk truncation, so title edits preserve it exactly. Use the web app to revise the full description.",
                        ),
                        style = MaterialTheme.typography.bodySmall,
                        color = PandaryDesign.colors.muted,
                    )
                }
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    onSave(
                        trimmedName,
                        trimmedDescription.takeIf(String::isNotEmpty),
                        descriptionChanged,
                    )
                },
                enabled = canSave,
            ) {
                Text(t("Save"))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(t("Cancel")) }
        },
    )
}
