package io.github.lukaszliniewicz.pandary.ui.screens

import android.Manifest
import android.app.Activity
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Bluetooth
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.Print
import androidx.compose.material.icons.rounded.Science
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.printing.PrintJobRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterBindingRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterMediaPreset
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProfileRecord
import io.github.lukaszliniewicz.pandary.printing.PrintingSnapshot
import io.github.lukaszliniewicz.pandary.printing.bluetooth.CompanionPrinterAssociation
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterAssociationCandidate
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.LabelPreviewState
import io.github.lukaszliniewicz.pandary.ui.components.HelpButton
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.forProfile
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

private const val RECENT_LABEL_COUNT = 5
private val printableJobStates = setOf("queued", "waiting_for_printer", "needs_attention")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun PrinterSettingsScreen(
    snapshot: PrintingSnapshot,
    preview: LabelPreviewState,
    onSaveProfile: (String, String, String, String?) -> Unit,
    onPreview: (String) -> Unit,
    onSimulateTest: (String) -> Unit,
    onPrintTest: (String) -> Unit,
    onSimulateJob: (String) -> Unit,
    onPrintJob: (String) -> Unit,
    onReportPrintOutcome: (String, String, Boolean?) -> Unit,
    onRememberAssociation: (String?, PrinterAssociationCandidate) -> Unit,
    onInspectBinding: (String) -> Unit,
    onAssignBinding: (String, String) -> Unit,
    onSetExperimentalPrinting: (String, Boolean) -> Unit,
    onForgetBinding: (String) -> Unit,
    onReprintLabel: (String) -> Unit,
    onMessage: (String) -> Unit,
) {
    var assigningBinding by remember { mutableStateOf<PrinterBindingRecord?>(null) }
    var forgettingBinding by remember { mutableStateOf<PrinterBindingRecord?>(null) }
    var enablingExperimentalProfile by remember { mutableStateOf<PrinterProfileRecord?>(null) }
    var reportingOutputForJob by remember { mutableStateOf<PrintJobRecord?>(null) }
    var pendingPhysicalPrint by remember { mutableStateOf<PendingPhysicalPrint?>(null) }
    var showEditor by rememberSaveable { mutableStateOf(false) }
    var editingProfileId by rememberSaveable { mutableStateOf<String?>(null) }
    val editing = snapshot.profiles.firstOrNull { it.id == editingProfileId }
    var settingsKey by rememberSaveable { mutableStateOf<String?>(null) }
    var showAddPrinter by rememberSaveable { mutableStateOf(false) }
    var showAllLabels by rememberSaveable { mutableStateOf(false) }
    var technicalExpanded by rememberSaveable { mutableStateOf(false) }
    val context = LocalContext.current
    val association = remember(context) { CompanionPrinterAssociation(context) }
    var pendingAssociation by rememberSaveable {
        mutableStateOf<PendingPrinterAssociation?>(null)
    }
    val chooserLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.StartIntentSenderForResult(),
    ) { result ->
        val request = pendingAssociation
        if (result.resultCode == Activity.RESULT_OK && request != null) {
            val candidate = association.candidateFromResult(result.data, request.transport)
            if (candidate == null) {
                onMessage(t("Android did not return a usable Bluetooth device"))
            } else {
                onRememberAssociation(request.profileId, candidate)
            }
        } else if (request != null) {
            onMessage(t("Printer association was cancelled"))
        }
        pendingAssociation = null
    }

    fun beginAssociation(request: PendingPrinterAssociation) {
        runCatching {
            association.associate(
                transport = request.transport,
                onLaunchChooser = { intentSender ->
                    chooserLauncher.launch(IntentSenderRequest.Builder(intentSender).build())
                },
                onAssociatedWithoutChooser = { candidate ->
                    onRememberAssociation(request.profileId, candidate)
                    pendingAssociation = null
                },
                onFailure = { message ->
                    onMessage(message)
                    pendingAssociation = null
                },
            )
        }.onFailure { error ->
            onMessage(error.message ?: t("Could not start printer association"))
            pendingAssociation = null
        }
    }

    val permissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        val request = pendingAssociation
        if (granted && request != null) {
            beginAssociation(request)
        } else {
            onMessage(t("Nearby devices permission is required to connect to a printer"))
            pendingAssociation = null
        }
    }

    fun requestAssociation(profileId: String?, transport: String) {
        val request = PendingPrinterAssociation(profileId, transport)
        pendingAssociation = request
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && !association.hasConnectPermission()) {
            permissionLauncher.launch(Manifest.permission.BLUETOOTH_CONNECT)
        } else {
            beginAssociation(request)
        }
    }

    val entries = remember(snapshot.bindings, snapshot.profiles) {
        printerEntries(snapshot.bindings, snapshot.profiles)
    }
    val settingsEntry = entries.firstOrNull { it.key == settingsKey }
    val visibleJobs = if (showAllLabels) snapshot.jobs else snapshot.jobs.take(RECENT_LABEL_COUNT)

    LazyColumn(
        modifier = Modifier.padding(horizontal = 16.dp),
        contentPadding = PaddingValues(vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            SectionHeadingRow(
                title = t("Printers"),
                action = {
                    TextButton(
                        onClick = {
                            editingProfileId = null
                            showEditor = true
                        },
                    ) { Text(t("Add label settings")) }
                },
            )
        }
        if (entries.isEmpty()) {
            item { EmptyPrinters() }
        } else {
            items(entries, key = { it.key }) { entry ->
                PrinterCard(
                    entry = entry,
                    onPrintTest = {
                        val profile = entry.profile
                        if (profile != null) {
                            if (profile.simulationOnly) {
                                onSimulateTest(profile.id)
                            } else {
                                pendingPhysicalPrint = PendingPhysicalPrint(
                                    id = profile.id,
                                    kind = PhysicalPrintKind.TEST,
                                    title = t("Print one test label?"),
                                    detail = listOfNotNull(
                                        profile.displayName,
                                        profile.model.displayName,
                                        profile.media?.name,
                                    ).joinToString(" · "),
                                    supportTier = profile.resolvedSupportTier,
                                )
                            }
                        }
                    },
                    onSettings = {
                        settingsKey = entry.key
                    },
                )
            }
        }
        item {
            SectionHeadingRow(title = t("Recent labels"))
        }
        if (snapshot.jobs.isEmpty()) {
            item {
                Text(
                    t("No labels yet."),
                    color = PandaryDesign.colors.muted,
                    fontSize = 12.sp,
                    modifier = Modifier.padding(bottom = 4.dp),
                )
            }
        } else {
            item {
                Card(
                    colors = CardDefaults.cardColors(
                        containerColor = MaterialTheme.colorScheme.surface,
                    ),
                ) {
                    Column {
                        visibleJobs.forEachIndexed { index, job ->
                            if (index > 0) HorizontalDivider()
                            RecentLabelRow(
                                job = job,
                                onReprint = {
                                    when {
                                        job.state in printableJobStates && job.physicalReady ->
                                            pendingPhysicalPrint = PendingPhysicalPrint(
                                                id = job.id,
                                                kind = PhysicalPrintKind.JOB,
                                                title = t("Print this label again?"),
                                                detail = listOfNotNull(
                                                    labelTitle(job),
                                                    job.profileName,
                                                    job.humanCode,
                                                ).joinToString(" · "),
                                                supportTier = job.physicalSupportTier,
                                            )

                                        job.state in printableJobStates ->
                                            onSimulateJob(job.id)

                                        job.physicalReady ->
                                            pendingPhysicalPrint = PendingPhysicalPrint(
                                                id = job.id,
                                                kind = PhysicalPrintKind.REPRINT,
                                                title = t("Print this label again?"),
                                                detail = listOfNotNull(
                                                    labelTitle(job),
                                                    job.profileName,
                                                    job.humanCode,
                                                ).joinToString(" · "),
                                                supportTier = job.physicalSupportTier,
                                            )

                                        else -> onReprintLabel(job.id)
                                    }
                                },
                                onReportOutput = if (job.needsOutputReport()) {
                                    { reportingOutputForJob = job }
                                } else {
                                    null
                                },
                            )
                        }
                    }
                }
            }
            if (snapshot.jobs.size > RECENT_LABEL_COUNT) {
                item {
                    TextButton(onClick = { showAllLabels = !showAllLabels }) {
                        Text(if (showAllLabels) t("Show fewer") else t("Show all"))
                    }
                }
            }
        }
        item {
            OutlinedButton(
                modifier = Modifier.fillMaxWidth(),
                onClick = { showAddPrinter = true },
            ) {
                Icon(
                    Icons.Rounded.Add,
                    contentDescription = null,
                    modifier = Modifier.size(17.dp),
                )
                Spacer(Modifier.width(6.dp))
                Text(t("Add printer"))
            }
        }
        item {
            TechnicalDetailsCard(
                snapshot = snapshot,
                entries = entries,
                expanded = technicalExpanded,
                onToggle = { technicalExpanded = !technicalExpanded },
            )
        }
        item { Spacer(Modifier.height(18.dp)) }
    }

    settingsEntry?.let { entry ->
        PrinterSettingsSheet(
            entry = entry,
            preview = preview.forProfile(entry.profile),
            onDismiss = { settingsKey = null },
            onConfigure = {
                editingProfileId = entry.profile?.id
                showEditor = true
            },
            onPreview = {
                entry.profile?.let { profile ->
                    onPreview(profile.id)
                }
            },
            onPair = {
                requestAssociation(
                    entry.profile?.id,
                    entry.profile?.model?.transport?.kind ?: entry.binding?.transport ?: "ble",
                )
            },
            onInspect = entry.binding?.let { binding ->
                { onInspectBinding(binding.id) }
            },
            onAssign = entry.binding?.takeIf { it.profileId == null }?.let { binding ->
                { assigningBinding = binding }
            },
            onToggleExperimental = entry.profile
                ?.takeIf { it.canEnableExperimentalPhysicalPrinting }
                ?.let { profile ->
                    {
                        if (profile.experimentalPhysicalPrintingEnabled) {
                            onSetExperimentalPrinting(profile.id, false)
                        } else {
                            enablingExperimentalProfile = profile
                        }
                    }
                },
            onForget = entry.binding?.let { binding ->
                { forgettingBinding = binding }
            },
        )
    }

    if (showAddPrinter) {
        AddPrinterSheet(
            available = association.isAvailable() && pendingAssociation == null,
            onPairBle = {
                showAddPrinter = false
                requestAssociation(null, "ble")
            },
            onPairClassic = {
                showAddPrinter = false
                requestAssociation(null, "bluetooth_classic")
            },
            onDismiss = { showAddPrinter = false },
        )
    }

    // After a rotation the profiles can arrive later than the dialog's saved state. Wait
    // for the edited one, because without it the dialog would add a second profile.
    if (showEditor && (editingProfileId == null || editing != null)) {
        PrinterProfileDialog(
            models = snapshot.catalogueModels,
            mediaPresets = snapshot.catalogueMediaPresets,
            existing = editing,
            onDismiss = { showEditor = false },
            onSave = { name, modelKey, mediaKey ->
                onSaveProfile(name, modelKey, mediaKey, editingProfileId)
                showEditor = false
            },
        )
    }
    assigningBinding?.let { binding ->
        AssignPrinterDialog(
            binding = binding,
            profiles = snapshot.profiles.filter { it.model.transport.kind == binding.transport },
            onDismiss = { assigningBinding = null },
            onCreate = {
                assigningBinding = null
                editingProfileId = null
                showEditor = true
            },
            onAssign = { profileId ->
                onAssignBinding(binding.id, profileId)
                assigningBinding = null
            },
        )
    }
    forgettingBinding?.let { binding ->
        AlertDialog(
            onDismissRequest = { forgettingBinding = null },
            title = {
                Text(
                    t(
                        "Forget {name}?",
                        "name" to (binding.displayName ?: t("Bluetooth device")),
                    ),
                )
            },
            text = {
                Text(
                    t(
                        "This removes Pandary's pairing for this device. Nothing is sent to the printer, and you can pair it again later.",
                    ),
                )
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        runCatching {
                            association.disassociate(
                                associationId = binding.associationId,
                                deviceAddress = binding.deviceAddress,
                            )
                        }.onSuccess {
                            onForgetBinding(binding.id)
                            forgettingBinding = null
                        }.onFailure { error ->
                            onMessage(error.message ?: t("Could not remove printer association"))
                        }
                    },
                ) { Text(t("Forget")) }
            },
            dismissButton = {
                TextButton(onClick = { forgettingBinding = null }) { Text(t("Keep")) }
            },
        )
    }
    enablingExperimentalProfile?.let { profile ->
        AlertDialog(
            onDismissRequest = { enablingExperimentalProfile = null },
            title = { Text(t("Enable experimental printing?")) },
            text = {
                Text(
                    t(
                        "{name} uses the implemented {driverKey} protocol family, and its inspected Bluetooth endpoint is compatible. Pandary has not physically tested this exact model. It may feed blank stock, print incorrectly, or require a power cycle. The permission is tied to this model, fingerprint, catalogue, and driver version and will not silently carry over.",
                        "name" to profile.model.displayName,
                        "driverKey" to profile.model.driverKey,
                    ),
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        onSetExperimentalPrinting(profile.id, true)
                        enablingExperimentalProfile = null
                    },
                ) { Text(t("I understand · enable")) }
            },
            dismissButton = {
                TextButton(onClick = {
                    enablingExperimentalProfile = null
                }) { Text(t("Keep safe")) }
            },
        )
    }
    reportingOutputForJob?.let { job ->
        PhysicalOutputDialog(
            title = t("How did the test label print?"),
            onDismiss = { reportingOutputForJob = null },
            onReport = { outcome, qrReadable ->
                onReportPrintOutcome(job.id, outcome, qrReadable)
                reportingOutputForJob = null
            },
        )
    }
    pendingPhysicalPrint?.let { request ->
        AlertDialog(
            onDismissRequest = { pendingPhysicalPrint = null },
            title = { Text(request.title) },
            text = {
                Text(
                    request.detail + "\n\n" + if (request.supportTier == "verified") {
                        t(
                            "Tested model: Pandary has printed on this model and label size. Check that the named stock is loaded before continuing.",
                        )
                    } else {
                        t(
                            "Experimental: the protocol family and inspected endpoint match, but Pandary has not tested this exact model. Check the stock and stay nearby for this one-copy attempt.",
                        )
                    },
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        when (request.kind) {
                            PhysicalPrintKind.TEST -> onPrintTest(request.id)
                            PhysicalPrintKind.JOB -> onPrintJob(request.id)
                            PhysicalPrintKind.REPRINT -> onReprintLabel(request.id)
                        }
                        pendingPhysicalPrint = null
                    },
                ) { Text(t("Print")) }
            },
            dismissButton = {
                TextButton(onClick = { pendingPhysicalPrint = null }) { Text(t("Cancel")) }
            },
        )
    }
}

private data class PendingPrinterAssociation(val profileId: String?, val transport: String) :
    java.io.Serializable

/** One printer as the page shows it: a paired device and its label settings, merged. */
internal data class PrinterEntry(
    val key: String,
    val profile: PrinterProfileRecord?,
    val binding: PrinterBindingRecord?,
)

private enum class PhysicalPrintKind { TEST, JOB, REPRINT }

private data class PendingPhysicalPrint(
    val id: String,
    val kind: PhysicalPrintKind,
    val title: String,
    val detail: String,
    val supportTier: String?,
)

private fun PrintJobRecord.needsOutputReport(): Boolean {
    val latestAttempt = attempts.maxByOrNull { it.sequence } ?: return false
    return kind == "test" &&
        latestAttempt.driverKey != "simulator" &&
        latestAttempt.state in setOf("printed", "outcome_unknown") &&
        latestAttempt.userReportedOutcome == null
}

private fun printerStateTone(
    profile: PrinterProfileRecord?,
    binding: PrinterBindingRecord?,
): StatusTone = when {
    binding?.inspectionStatus == "failed" -> StatusTone.Warning

    binding?.inspectionStatus == "inspecting" -> StatusTone.Accent

    profile != null && binding?.inspectionStatus == "inspected" && !profile.simulationOnly ->
        StatusTone.Positive

    else -> StatusTone.Neutral
}

@Composable
private fun SectionHeadingRow(title: String, action: (@Composable () -> Unit)? = null) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(title, style = MaterialTheme.typography.titleMedium)
        action?.invoke()
    }
}

@Composable
private fun EmptyPrinters() {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(3.dp),
        ) {
            Text(t("No printer yet"), fontWeight = FontWeight.SemiBold)
            Text(
                t("Labels wait safely until a printer is ready."),
                color = PandaryDesign.colors.muted,
                fontSize = 12.sp,
            )
        }
    }
}

@Composable
private fun PrinterCard(entry: PrinterEntry, onPrintTest: () -> Unit, onSettings: () -> Unit) {
    val profile = entry.profile
    val binding = entry.binding
    val state = printerStateLabel(profile, binding)
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Print, contentDescription = null)
                Spacer(Modifier.width(10.dp))
                Column(modifier = Modifier.weight(1f)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            profile?.displayName
                                ?: binding?.displayName
                                ?: t("Unnamed printer"),
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        if (profile?.isDefault == true) {
                            Spacer(Modifier.width(7.dp))
                            Text(
                                t("Default"),
                                color = MaterialTheme.colorScheme.primary,
                                fontSize = 10.sp,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                    }
                    Text(
                        printerSummaryLine(profile, binding),
                        color = PandaryDesign.colors.muted,
                        fontSize = 11.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                Spacer(Modifier.width(8.dp))
                StatusPill(text = state, tone = printerStateTone(profile, binding))
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                OutlinedButton(
                    modifier = Modifier.weight(1f),
                    enabled = profile != null,
                    onClick = onPrintTest,
                ) {
                    Icon(
                        if (profile?.simulationOnly == false) {
                            Icons.Rounded.Print
                        } else {
                            Icons.Rounded.Science
                        },
                        contentDescription = null,
                        modifier = Modifier.size(17.dp),
                    )
                    Spacer(Modifier.width(5.dp))
                    Text(t("Print test"))
                }
                OutlinedButton(modifier = Modifier.weight(1f), onClick = onSettings) {
                    Text(t("Settings"))
                }
            }
        }
    }
}

@Composable
private fun RecentLabelRow(
    job: PrintJobRecord,
    onReprint: () -> Unit,
    onReportOutput: (() -> Unit)?,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = 14.dp, top = 8.dp, end = 6.dp, bottom = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(
            when (job.state) {
                "printed" -> Icons.Rounded.CheckCircle
                "needs_attention", "outcome_unknown" -> Icons.Rounded.Warning
                else -> Icons.Rounded.Print
            },
            contentDescription = null,
            tint = when (job.state) {
                "printed" -> PandaryDesign.colors.positive
                "needs_attention", "outcome_unknown" -> PandaryDesign.colors.warning
                else -> MaterialTheme.colorScheme.primary
            },
            modifier = Modifier.size(20.dp),
        )
        Spacer(Modifier.width(9.dp))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                labelTitle(job),
                fontWeight = FontWeight.SemiBold,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                "${formatLabelTime(job.createdAt)} · ${jobStateLabel(job)}",
                color = PandaryDesign.colors.muted,
                fontSize = 11.sp,
            )
        }
        TextButton(onClick = onReprint) { Text(t("Reprint")) }
    }
    if (onReportOutput != null) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(start = 14.dp, end = 14.dp, bottom = 4.dp),
            horizontalArrangement = Arrangement.End,
        ) {
            TextButton(onClick = onReportOutput) { Text(t("Report what printed")) }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PrinterSettingsSheet(
    entry: PrinterEntry,
    preview: LabelPreviewState?,
    onDismiss: () -> Unit,
    onConfigure: () -> Unit,
    onPreview: () -> Unit,
    onPair: () -> Unit,
    onInspect: (() -> Unit)?,
    onAssign: (() -> Unit)?,
    onToggleExperimental: (() -> Unit)?,
    onForget: (() -> Unit)?,
) {
    val profile = entry.profile
    val binding = entry.binding
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp)
                .padding(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        profile?.displayName ?: binding?.displayName ?: t("Printer"),
                        style = MaterialTheme.typography.headlineSmall,
                    )
                    Text(
                        printerSummaryLine(profile, binding),
                        color = PandaryDesign.colors.muted,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
                StatusPill(
                    text = printerStateLabel(profile, binding),
                    tone = printerStateTone(profile, binding),
                )
            }
            profile?.let {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        supportLabel(it.model.androidSupport),
                        color = if (it.model.androidSupport == "verified") {
                            PandaryDesign.colors.positive
                        } else {
                            MaterialTheme.colorScheme.primary
                        },
                        style = MaterialTheme.typography.labelMedium,
                    )
                    if (it.model.androidSupport == "verified") {
                        HelpButton(
                            title = t("Tested model"),
                            text = t(
                                "Pandary has printed on this model and label size, so labels should come out right without tuning.",
                            ),
                        )
                    }
                }
            }
            preview?.let { state ->
                when (state) {
                    is LabelPreviewState.Ready -> Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .background(Color.White, RoundedCornerShape(6.dp))
                            .border(1.dp, Color.LightGray, RoundedCornerShape(6.dp))
                            .padding(8.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Image(
                            bitmap = state.bitmap.asImageBitmap(),
                            contentDescription = t("Rendered label preview"),
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }

                    is LabelPreviewState.Preparing -> Text(
                        t("Preparing preview…"),
                        color = PandaryDesign.colors.muted,
                        fontSize = 12.sp,
                    )

                    is LabelPreviewState.Failed -> Text(
                        t("Could not prepare the label preview. Tap Preview to try again."),
                        color = MaterialTheme.colorScheme.error,
                        fontSize = 12.sp,
                    )

                    LabelPreviewState.Idle -> Unit
                }
            }
            HorizontalDivider(modifier = Modifier.padding(vertical = 4.dp))
            SettingsAction(
                icon = Icons.Rounded.Settings,
                title = t("Configure"),
                subtitle = t("Model, label size and stock"),
                onClick = onConfigure,
            )
            SettingsAction(
                icon = Icons.Rounded.Visibility,
                title = t("Preview"),
                subtitle = t("See the label before printing"),
                enabled = profile != null,
                onClick = onPreview,
            )
            SettingsAction(
                icon = Icons.Rounded.Bluetooth,
                title = t("Re-pair"),
                subtitle = t("Pair this printer again"),
                onClick = onPair,
            )
            if (onInspect != null) {
                SettingsAction(
                    icon = Icons.Rounded.Info,
                    title = t("Inspect"),
                    subtitle = t("Check the printer's Bluetooth services"),
                    onClick = onInspect,
                )
            }
            if (onAssign != null) {
                SettingsAction(
                    icon = Icons.Rounded.Link,
                    title = t("Use label settings"),
                    subtitle = t("Choose settings for this printer"),
                    onClick = onAssign,
                )
            }
            if (onToggleExperimental != null && profile != null) {
                SettingsAction(
                    icon = Icons.Rounded.Science,
                    title = if (profile.experimentalPhysicalPrintingEnabled) {
                        t("Disable experimental printing")
                    } else {
                        t("Enable experimental printing")
                    },
                    subtitle = t("Only for an inspected, compatible printer"),
                    onClick = onToggleExperimental,
                )
            }
            if (onForget != null) {
                SettingsAction(
                    icon = Icons.Rounded.Delete,
                    title = t("Forget"),
                    subtitle = t("Remove this printer from the phone"),
                    onClick = onForget,
                )
            }
        }
    }
}

@Composable
private fun SettingsAction(
    icon: ImageVector,
    title: String,
    subtitle: String?,
    onClick: () -> Unit,
    enabled: Boolean = true,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(enabled = enabled, onClick = onClick)
            .padding(vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(
            icon,
            contentDescription = null,
            tint = if (enabled) {
                MaterialTheme.colorScheme.primary
            } else {
                PandaryDesign.colors.faint
            },
        )
        Spacer(Modifier.width(12.dp))
        Column(modifier = Modifier.weight(1f)) {
            Text(
                title,
                style = MaterialTheme.typography.titleMedium,
                color = if (enabled) {
                    MaterialTheme.colorScheme.onSurface
                } else {
                    PandaryDesign.colors.faint
                },
            )
            if (subtitle != null) {
                Text(
                    subtitle,
                    color = PandaryDesign.colors.muted,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
        Icon(
            Icons.Rounded.ChevronRight,
            contentDescription = null,
            tint = PandaryDesign.colors.faint,
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun AddPrinterSheet(
    available: Boolean,
    onPairBle: () -> Unit,
    onPairClassic: () -> Unit,
    onDismiss: () -> Unit,
) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 18.dp)
                .padding(bottom = 28.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    t("Add printer"),
                    style = MaterialTheme.typography.headlineSmall,
                    modifier = Modifier.weight(1f),
                )
                HelpButton(
                    title = t("Pairing a printer"),
                    text = t(
                        "Android's system picker scans for nearby printers without exposing your location. Pairing and inspection send no printer commands or image data.",
                    ),
                )
            }
            Text(
                t("Pair a Bluetooth printer with this phone."),
                color = PandaryDesign.colors.muted,
                style = MaterialTheme.typography.bodyMedium,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(
                    modifier = Modifier.weight(1f),
                    enabled = available,
                    onClick = onPairBle,
                ) {
                    Icon(
                        Icons.Rounded.Bluetooth,
                        contentDescription = null,
                        modifier = Modifier.size(17.dp),
                    )
                    Spacer(Modifier.width(5.dp))
                    Text(t("Pair BLE"))
                }
                OutlinedButton(
                    modifier = Modifier.weight(1f),
                    enabled = available,
                    onClick = onPairClassic,
                ) {
                    Icon(
                        Icons.Rounded.Link,
                        contentDescription = null,
                        modifier = Modifier.size(17.dp),
                    )
                    Spacer(Modifier.width(5.dp))
                    Text(t("Pair classic"))
                }
            }
            Text(
                t("Android asks which device to use."),
                color = PandaryDesign.colors.muted,
                fontSize = 11.sp,
            )
        }
    }
}

@Composable
private fun TechnicalDetailsCard(
    snapshot: PrintingSnapshot,
    entries: List<PrinterEntry>,
    expanded: Boolean,
    onToggle: () -> Unit,
) {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable(onClick = onToggle)
                    .padding(14.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    t("Technical details"),
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f),
                )
                Icon(
                    if (expanded) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                    contentDescription = null,
                    tint = PandaryDesign.colors.muted,
                )
            }
            if (expanded) {
                Column(
                    modifier = Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp),
                    verticalArrangement = Arrangement.spacedBy(5.dp),
                ) {
                    val hasDetails = entries.any { it.binding != null || it.profile != null } ||
                        snapshot.jobs.isNotEmpty()
                    if (!hasDetails) {
                        TechnicalLine(t("Nothing recorded yet."))
                    }
                    entries.forEach { entry ->
                        entry.binding?.let { binding ->
                            TechnicalLine(
                                "${binding.displayName ?: t("Unnamed device")} · " +
                                    "${transportLabel(binding.transport)} · " +
                                    "••:${binding.deviceAddress.takeLast(5)}",
                                muted = false,
                            )
                            TechnicalLine(
                                listOfNotNull(
                                    inspectionStatusLabel(binding.inspectionStatus),
                                    binding.serviceCount?.let { count ->
                                        t(
                                            "{count, plural, one {# service} other {# services}}",
                                            "count" to count,
                                        )
                                    },
                                    binding.fingerprint?.take(12),
                                ).joinToString(" · "),
                            )
                        }
                        entry.profile?.let { profile ->
                            TechnicalLine(
                                listOf(
                                    profile.displayName,
                                    profile.model.driverKey,
                                    t(
                                        "{count, plural, one {# dot} other {# dots}}",
                                        "count" to profile.model.geometry.printableWidthDots,
                                    ),
                                    testStatusLabel(profile.lastTestStatus),
                                ).joinToString(" · "),
                                muted = false,
                            )
                            TechnicalLine(
                                "${profile.model.displayName} · " +
                                    (profile.media?.name ?: t("No label stock")),
                            )
                        }
                    }
                    snapshot.jobs.forEach { job ->
                        TechnicalLine(
                            "${job.humanCode.ifBlank { job.id.take(8) }} · " +
                                "${jobStateLabel(job)} · " +
                                (job.profileName ?: t("No printer")),
                            muted = false,
                        )
                        TechnicalLine(attemptsLabel(job.attemptCount))
                        job.attempts.forEach { attempt ->
                            TechnicalLine(
                                listOf(
                                    t(
                                        "Attempt {sequence, number}: {state}",
                                        "sequence" to attempt.sequence,
                                        "state" to attemptStateLabel(attempt.state),
                                    ),
                                    t(
                                        "{count, plural, one {# byte} other {# bytes}}",
                                        "count" to attempt.bytesSent,
                                    ),
                                    confidenceLabel(attempt.completionConfidence),
                                ).joinToString(" · "),
                            )
                        }
                        job.lastErrorDetail?.let { TechnicalLine(it) }
                    }
                }
            }
        }
    }
}

@Composable
private fun TechnicalLine(text: String, muted: Boolean = true) {
    Text(
        text,
        color = if (muted) PandaryDesign.colors.muted else MaterialTheme.colorScheme.onSurface,
        fontFamily = FontFamily.Monospace,
        fontSize = 10.sp,
    )
}

@Composable
private fun PhysicalOutputDialog(
    title: String,
    onDismiss: () -> Unit,
    onReport: (String, Boolean?) -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    t("This stays on this phone. No Bluetooth address is included."),
                    color = PandaryDesign.colors.muted,
                    fontSize = 11.sp,
                )
                Button(
                    modifier = Modifier.fillMaxWidth(),
                    onClick = { onReport("success", true) },
                ) { Text(t("Looks good · QR scans")) }
                OutlinedButton(
                    modifier = Modifier.fillMaxWidth(),
                    onClick = { onReport("qr_unreadable", false) },
                ) { Text(t("Printed · QR does not scan")) }
                OutlinedButton(
                    modifier = Modifier.fillMaxWidth(),
                    onClick = { onReport("garbled", null) },
                ) { Text(t("Garbled or wrong layout")) }
                OutlinedButton(
                    modifier = Modifier.fillMaxWidth(),
                    onClick = { onReport("blank", null) },
                ) { Text(t("Blank label")) }
                OutlinedButton(
                    modifier = Modifier.fillMaxWidth(),
                    onClick = { onReport("no_feed", null) },
                ) { Text(t("No label fed")) }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Not now")) } },
    )
}

@Composable
private fun AssignPrinterDialog(
    binding: PrinterBindingRecord,
    profiles: List<PrinterProfileRecord>,
    onDismiss: () -> Unit,
    onCreate: () -> Unit,
    onAssign: (String) -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(t("Use label settings")) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (profiles.isEmpty()) {
                    Text(
                        t(
                            "Create label settings for {transport} first. The pairing stays stored.",
                            "transport" to transportLabel(binding.transport),
                        ),
                        color = PandaryDesign.colors.muted,
                    )
                    Button(modifier = Modifier.fillMaxWidth(), onClick = onCreate) {
                        Text(t("Add label settings"))
                    }
                } else {
                    Text(
                        t("Choose the settings for this printer."),
                        color = PandaryDesign.colors.muted,
                        fontSize = 11.sp,
                    )
                    profiles.forEach { profile ->
                        OutlinedButton(
                            modifier = Modifier.fillMaxWidth(),
                            onClick = { onAssign(profile.id) },
                        ) {
                            Text("${profile.displayName} · ${profile.model.displayName}")
                        }
                    }
                }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Close")) } },
    )
}

@Composable
private fun PrinterProfileDialog(
    models: List<PrinterModel>,
    mediaPresets: List<PrinterMediaPreset>,
    existing: PrinterProfileRecord?,
    onDismiss: () -> Unit,
    onSave: (String, String, String) -> Unit,
) {
    var name by rememberSaveable(existing?.id) { mutableStateOf(existing?.displayName.orEmpty()) }
    var search by rememberSaveable { mutableStateOf(existing?.model?.displayName.orEmpty()) }
    var selectedModelKey by rememberSaveable(existing?.id) {
        mutableStateOf(existing?.model?.key.orEmpty())
    }
    var selectedMediaKey by rememberSaveable(existing?.id) {
        mutableStateOf(existing?.media?.key.orEmpty())
    }
    val selectedModel = models.firstOrNull { it.key == selectedModelKey }
    val mediaByKey = remember(mediaPresets) { mediaPresets.associateBy(PrinterMediaPreset::key) }
    val visibleModels = remember(models, search) {
        val query = search.trim().lowercase()
        if (query.isBlank()) {
            models.take(24)
        } else {
            models.filter {
                "${it.displayName} ${it.vendor} ${it.key}".lowercase().contains(query)
            }.take(40)
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    if (existing == null) t("Add label settings") else t("Label settings"),
                    modifier = Modifier.weight(1f),
                )
                HelpButton(
                    title = t("Label settings"),
                    text = t(
                        "Choose the printer model and the label stock loaded in it. Physical printing needs a paired device and an inspected connection; an untested model needs an explicit opt-in.",
                    ),
                )
            }
        },
        text = {
            LazyColumn(
                modifier = Modifier.height(470.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                item {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            supportLabel(selectedModel?.androidSupport.orEmpty()),
                            color = MaterialTheme.colorScheme.primary,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold,
                        )
                        if (selectedModel?.androidSupport == "verified") {
                            HelpButton(
                                title = t("Tested model"),
                                text = t(
                                    "Pandary has printed on this model and label size, so labels should come out right without tuning.",
                                ),
                            )
                        }
                    }
                }
                item {
                    OutlinedTextField(
                        value = name,
                        onValueChange = { name = it },
                        modifier = Modifier.fillMaxWidth(),
                        label = { Text(t("Name")) },
                        singleLine = true,
                    )
                }
                item {
                    OutlinedTextField(
                        value = search,
                        onValueChange = { search = it },
                        modifier = Modifier.fillMaxWidth(),
                        label = { Text(t("Find exact model")) },
                        singleLine = true,
                    )
                }
                items(visibleModels, key = PrinterModel::key) { model ->
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable {
                                selectedModelKey = model.key
                                selectedMediaKey = model.mediaPresetKeys.firstOrNull().orEmpty()
                                if (name.isBlank()) name = model.displayName
                            }
                            .padding(vertical = 5.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        FilterChip(
                            selected = model.key == selectedModelKey,
                            onClick = {
                                selectedModelKey = model.key
                                selectedMediaKey = model.mediaPresetKeys.firstOrNull().orEmpty()
                                if (name.isBlank()) name = model.displayName
                            },
                            label = { Text(model.displayName) },
                        )
                        Spacer(Modifier.width(8.dp))
                        Text(
                            "${model.vendor} · ${model.driverKey} · " +
                                supportStatusLabel(model.androidSupport),
                            color = PandaryDesign.colors.muted,
                            fontSize = 9.sp,
                        )
                    }
                }
                if (selectedModel != null) {
                    item {
                        Text(
                            t("Loaded label stock"),
                            modifier = Modifier.padding(top = 8.dp),
                            fontWeight = FontWeight.SemiBold,
                        )
                    }
                    items(selectedModel.mediaPresetKeys) { mediaKey ->
                        val media = mediaByKey[mediaKey]
                        val validation = media?.validationByModel?.get(selectedModel.key)
                        FilterChip(
                            selected = mediaKey == selectedMediaKey,
                            onClick = { selectedMediaKey = mediaKey },
                            label = {
                                Text(
                                    listOfNotNull(
                                        media?.name ?: mediaKey.replace('_', ' '),
                                        when (validation?.status) {
                                            "physically_verified" -> t("TESTED")

                                            "manufacturer_listed_calculated" ->
                                                t("OFFICIAL / CALCULATED")

                                            else -> null
                                        },
                                    ).joinToString(" · "),
                                )
                            },
                        )
                    }
                }
            }
        },
        confirmButton = {
            Button(
                enabled =
                    name.isNotBlank() && selectedModelKey.isNotBlank() &&
                        selectedMediaKey.isNotBlank(),
                onClick = { onSave(name, selectedModelKey, selectedMediaKey) },
            ) { Text(t("Save")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}
