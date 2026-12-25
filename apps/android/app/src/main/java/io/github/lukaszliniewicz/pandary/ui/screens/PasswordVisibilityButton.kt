package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import io.github.lukaszliniewicz.pandary.text.t

@Composable
internal fun PasswordVisibilityButton(
    visible: Boolean,
    onToggle: () -> Unit,
    testTag: String,
    showMessage: String = t("Show password"),
    hideMessage: String = t("Hide password"),
) {
    IconButton(
        onClick = onToggle,
        modifier = Modifier.testTag(testTag),
    ) {
        Icon(
            imageVector = if (visible) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
            contentDescription = if (visible) hideMessage else showMessage,
        )
    }
}
