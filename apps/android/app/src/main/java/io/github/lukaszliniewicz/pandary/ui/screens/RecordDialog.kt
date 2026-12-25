package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallSplit
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.CatalogueSuggestion
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.attributeDisplayValue
import io.github.lukaszliniewicz.pandary.domain.fittedIn
import io.github.lukaszliniewicz.pandary.media.SplitCropLocalSource
import io.github.lukaszliniewicz.pandary.media.retainedPhotoManifestOrNull
import io.github.lukaszliniewicz.pandary.sync.ReviewDecisionRequest
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.io.File
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonElement

/** The dialogs of the record page. At most one is open. */
internal enum class RecordDialog {
    Status,
    Lend,
    Return,
    Stock,
    AddStock,
    Edit,
    Move,
    Cover,
    Archive,
    Identify,
    AskAgain,
    FitInto,
    AddPart,
}

/** Shows [open], unless its action has gone away in the meantime. The page draws the others. */
@Composable
internal fun RecordActionDialogs(
    open: RecordDialog?,
    entry: CatalogueEntry,
    moveDestinationEntries: List<CatalogueEntry>,
    onDismiss: () -> Unit,
    onEdit: ((name: String, description: String?, descriptionEdited: Boolean) -> Unit)?,
    onMove: ((newParentId: String?) -> Unit)?,
    onChooseCover: ((mediaAssetId: String?) -> Unit)?,
    onArchive: ((LeftAs?) -> Unit)?,
    onIdentify: ((observationId: String, contextNote: String?) -> Unit)?,
    onAskAgain: ((observationId: String, correctionNote: String?) -> Unit)?,
    onResolveLabel: ResolveLabel? = null,
) {
    when (open) {
        RecordDialog.Edit -> onEdit?.let { edit ->
            CanonicalNodeEditDialog(
                entry = entry,
                onDismiss = onDismiss,
                onSave = { name, description, descriptionEdited ->
                    edit(name, description, descriptionEdited)
                    onDismiss()
                },
            )
        }

        RecordDialog.Move -> onMove?.let { move ->
            MoveCanonicalItemDialog(
                entry = entry,
                cachedEntries = moveDestinationEntries,
                onDismiss = onDismiss,
                onMove = { destinationId ->
                    move(destinationId)
                    onDismiss()
                },
                onResolveLabel = onResolveLabel,
            )
        }

        RecordDialog.Cover -> onChooseCover?.let { choose ->
            RepresentativeMediaDialog(
                entry = entry,
                onDismiss = onDismiss,
                onSelect = { mediaAssetId ->
                    choose(mediaAssetId)
                    onDismiss()
                },
            )
        }

        RecordDialog.Archive -> onArchive?.let { archive ->
            ArchiveDialog(
                partCount = fittedIn(entry.id, moveDestinationEntries).size,
                onDismiss = onDismiss,
                onArchive = { reason ->
                    archive(reason)
                    onDismiss()
                },
            )
        }

        RecordDialog.Identify -> onIdentify?.let { identify ->
            ProcessCanonicalNodeDialog(
                entry = entry,
                onDismiss = onDismiss,
                onProcess = { observationId, contextNote ->
                    identify(observationId, contextNote)
                    onDismiss()
                },
            )
        }

        RecordDialog.AskAgain -> onAskAgain?.let { ask ->
            ReclassificationDialog(
                entry = entry,
                onDismiss = onDismiss,
                onRequest = { observationId, correctionNote ->
                    ask(observationId, correctionNote)
                    onDismiss()
                },
            )
        }

        RecordDialog.Status,
        RecordDialog.Lend,
        RecordDialog.Return,
        RecordDialog.Stock,
        RecordDialog.AddStock,
        RecordDialog.FitInto,
        RecordDialog.AddPart,
        null,
        -> Unit
    }
}
