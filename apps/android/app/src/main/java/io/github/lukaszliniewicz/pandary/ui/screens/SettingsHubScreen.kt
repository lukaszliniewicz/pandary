package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.BuildConfig
import io.github.lukaszliniewicz.pandary.printing.PrintingSnapshot
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import io.github.lukaszliniewicz.pandary.sync.isPropertyAdministrator
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.SetupPage
import io.github.lukaszliniewicz.pandary.ui.components.LocalOpenBeside
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

internal const val PANDARY_PROJECT_URL = "https://github.com/lukaszliniewicz/pandary"

@Composable
internal fun SettingsHubScreen(
    serverState: PrinterServerState,
    printingSnapshot: PrintingSnapshot,
    onOpenServerAndAccount: () -> Unit,
    onOpenPrintersAndLabels: () -> Unit,
    onOpenProperties: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val uriHandler = LocalUriHandler.current
    LazyColumn(
        modifier = modifier.padding(horizontal = 16.dp),
        contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            SettingsHubRouteCard(
                page = SetupPage.ServerAndAccount,
                summary = serverAccountSummary(serverState),
                modifier = Modifier.testTag("setup-server-account-route"),
                onClick = onOpenServerAndAccount,
            )
        }
        if (serverState.role.isPropertyAdministrator()) {
            item {
                SettingsHubRouteCard(
                    page = SetupPage.Properties,
                    summary = t("Add and manage item properties"),
                    modifier = Modifier.testTag("setup-properties-route"),
                    onClick = onOpenProperties,
                )
            }
        }
        item {
            SettingsHubRouteCard(
                page = SetupPage.PrintersAndLabels,
                summary = printerAccountSummary(printingSnapshot),
                modifier = Modifier.testTag("setup-printers-labels-route"),
                onClick = onOpenPrintersAndLabels,
            )
        }
        item { LanguageCard() }
        item {
            AboutCard(
                versionName = BuildConfig.VERSION_NAME,
                versionCode = BuildConfig.VERSION_CODE,
                onOpenProjectPage = { uriHandler.openUri(PANDARY_PROJECT_URL) },
            )
        }
    }
}

@Composable
private fun SettingsHubRouteCard(
    page: SetupPage,
    summary: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val open = LocalOpenBeside.current == page.name
    Card(
        modifier = modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .then(if (open) Modifier.semantics { selected = true } else Modifier),
        colors = CardDefaults.cardColors(
            containerColor = if (open) {
                MaterialTheme.colorScheme.primaryContainer
            } else {
                MaterialTheme.colorScheme.surface
            },
        ),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(page.title, fontWeight = FontWeight.SemiBold)
            Text(
                summary,
                color = PandaryDesign.colors.muted,
                fontSize = 12.sp,
            )
        }
    }
}

@Composable
private fun LanguageCard() {
    val activity = LocalActivity.current ?: return
    val chosen = Translations.chosen(activity)
    fun choose(language: String?) {
        if (language == chosen) return
        Translations.choose(activity, language)
        activity.recreate()
    }
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(16.dp).selectableGroup(),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text(t("Language"), fontWeight = FontWeight.SemiBold)
            LanguageRow(t("The same as this phone"), chosen == null) { choose(null) }
            Translations.LANGUAGES.forEach { (language, name) ->
                LanguageRow(name, chosen == language, Modifier.testTag("language-$language")) {
                    choose(language)
                }
            }
        }
    }
}

@Composable
private fun LanguageRow(
    name: String,
    selected: Boolean,
    modifier: Modifier = Modifier,
    onSelect: () -> Unit,
) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .selectable(selected = selected, role = Role.RadioButton, onClick = onSelect)
            .heightIn(min = 48.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        RadioButton(selected = selected, onClick = null)
        Text(name)
    }
}

@Composable
private fun AboutCard(versionName: String, versionCode: Int, onOpenProjectPage: () -> Unit) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
    ) {
        Column(
            modifier = Modifier.padding(start = 16.dp, top = 16.dp, end = 16.dp, bottom = 6.dp),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            Text(t("About"), fontWeight = FontWeight.SemiBold)
            Text(
                aboutVersionLine(versionName, versionCode),
                color = PandaryDesign.colors.muted,
                fontSize = 12.sp,
            )
            TextButton(
                onClick = onOpenProjectPage,
                modifier = Modifier.testTag("setup-project-page"),
            ) {
                Text(t("Project page"))
            }
        }
    }
}

internal fun aboutVersionLine(versionName: String, versionCode: Int): String = t(
    "Pandary {versionName} (build {versionCode})",
    "versionName" to versionName,
    "versionCode" to versionCode,
)

internal fun serverAccountSummary(state: PrinterServerState): String {
    if (!state.authenticated) {
        return if (state.lastError != null) {
            t("Sign-in needs attention")
        } else {
            t("Not signed in")
        }
    }
    val identity = listOfNotNull(
        state.accountEmail?.takeIf(String::isNotBlank),
        state.workspaceName?.takeIf(String::isNotBlank),
    ).joinToString(" · ")
    if (identity.isEmpty()) {
        return when (state.status) {
            "connecting" -> t("Connecting to this server")
            "syncing" -> t("Signed in to this server · syncing")
            "switching_workspace" -> t("Signed in to this server · switching workspace")
            "offline" -> t("Signed in to this server · can’t reach the server")
            "error" -> t("Signed in to this server · last sync needs attention")
            "password_change_required" -> t("Signed in to this server · password change needed")
            else -> t("Signed in to this server")
        }
    }
    return when (state.status) {
        "connecting" -> t("Connecting to {identity}", "identity" to identity)

        "syncing" -> t("Signed in as {identity} · syncing", "identity" to identity)

        "switching_workspace" -> t(
            "Signed in as {identity} · switching workspace",
            "identity" to identity,
        )

        "offline" -> t("Signed in as {identity} · can’t reach the server", "identity" to identity)

        "error" -> t("Signed in as {identity} · last sync needs attention", "identity" to identity)

        "password_change_required" -> t(
            "Signed in as {identity} · password change needed",
            "identity" to identity,
        )

        else -> t("Signed in as {identity}", "identity" to identity)
    }
}

internal fun printerAccountSummary(snapshot: PrintingSnapshot): String {
    val profile = snapshot.defaultProfile ?: snapshot.profiles.firstOrNull()
        ?: return t("No printer set up")
    val binding = snapshot.bindings.firstOrNull { it.profileId == profile.id }
    val readiness = when {
        binding == null -> t("No device")
        binding.lastError != null -> t("Needs attention")
        binding.inspectionStatus == "inspected" -> t("Ready")
        binding.inspectionStatus == "inspecting" -> t("Checking")
        binding.inspectionStatus == "failed" -> t("Needs checking")
        else -> t("Not checked")
    }
    val others = snapshot.profiles.size - 1
    val more = others.takeIf { it > 0 }?.let { t("{count, number} more", "count" to it) }
    return listOfNotNull(
        "${profile.displayName} (${profile.model.displayName})",
        readiness,
        more,
    ).joinToString(" · ")
}
