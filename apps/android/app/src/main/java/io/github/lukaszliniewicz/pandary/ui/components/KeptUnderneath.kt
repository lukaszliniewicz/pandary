package io.github.lukaszliniewicz.pandary.ui.components

import androidx.compose.foundation.layout.Box
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.clearAndSetSemantics

/**
 * Keeps [content] composed while another page is on top of it, so that coming back finds it
 * exactly as it was, without building it again. While hidden it is measured but not placed:
 * it is not drawn, cannot be touched and is not read out. Content that has never been
 * visible is not composed at all.
 */
@Composable
internal fun KeptUnderneath(visible: Boolean, content: @Composable () -> Unit) {
    var shownOnce by remember { mutableStateOf(visible) }
    SideEffect { if (visible) shownOnce = true }
    if (!visible && !shownOnce) return

    // A focused field would otherwise keep the keyboard open over the page on top.
    val focusManager = LocalFocusManager.current
    LaunchedEffect(visible) { if (!visible) focusManager.clearFocus() }

    Box(
        Modifier
            .then(if (visible) Modifier else Modifier.clearAndSetSemantics {})
            .layout { measurable, constraints ->
                val placeable = measurable.measure(constraints)
                layout(placeable.width, placeable.height) {
                    if (visible) placeable.place(0, 0)
                }
            },
    ) { content() }
}
