package io.github.lukaszliniewicz.pandary.ui.components

import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.text.t

/**
 * A small "?" beside a control. Guidance that helps once but would clutter the screen every
 * time lives here: tapping it opens a short explanation, and nothing else changes.
 */
@Composable
fun HelpButton(
    title: String,
    text: String,
    modifier: Modifier = Modifier,
    tint: Color = LocalContentColor.current.copy(alpha = 0.7f),
) {
    var open by rememberSaveable { mutableStateOf(false) }
    IconButton(
        onClick = { open = true },
        modifier = modifier.size(40.dp).testTag("help-$title"),
    ) {
        Icon(
            Icons.AutoMirrored.Rounded.HelpOutline,
            contentDescription = t("Help: {title}", "title" to title),
            tint = tint,
            modifier = Modifier.size(20.dp),
        )
    }
    if (open) {
        AlertDialog(
            onDismissRequest = { open = false },
            title = { Text(title) },
            text = { Text(text) },
            confirmButton = { TextButton(onClick = { open = false }) { Text(t("OK")) } },
        )
    }
}
