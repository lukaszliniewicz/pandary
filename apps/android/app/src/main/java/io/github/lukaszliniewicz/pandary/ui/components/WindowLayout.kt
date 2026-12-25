package io.github.lukaszliniewicz.pandary.ui.components

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.movableContentOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** What the window has room for. A phone has room for neither, however it is held. */
internal data class WindowLayout(val sideNavigation: Boolean, val twoPanes: Boolean)

private val ListPaneWidth = 380.dp
private val ReadableWidth = 720.dp

internal fun windowLayout(width: Dp, height: Dp): WindowLayout {
    val roomy = width >= 600.dp && height >= 480.dp
    return WindowLayout(sideNavigation = roomy, twoPanes = roomy && width >= 840.dp)
}

/** Follows the window, so it also fits split screen and foldables. */
@Composable
internal fun rememberWindowLayout(): WindowLayout {
    val size = LocalWindowInfo.current.containerSize
    return with(LocalDensity.current) { windowLayout(size.width.toDp(), size.height.toDp()) }
}

/** The record or place shown next to a list, so that the list can mark it. */
internal val LocalOpenBeside = compositionLocalOf<String?> { null }

/**
 * Pages that keep what a person did on them wherever the window puts them: alone, or beside a
 * list. A saved state belongs to a place in the composition, and turning the device changes
 * that place; what is inside movable content is the same place everywhere.
 */
internal class MovingPages {
    private val pages = mutableMapOf<String, @Composable (@Composable () -> Unit) -> Unit>()

    private fun page(name: String) = pages.getOrPut(name) {
        movableContentOf { shown: @Composable () -> Unit -> shown() }
    }

    @Composable
    fun Page(name: String, content: @Composable () -> Unit) {
        val page = page(name)
        page(content)
    }
}

@Composable
internal fun TwoPanes(
    modifier: Modifier = Modifier,
    list: @Composable () -> Unit,
    page: @Composable () -> Unit,
) {
    Row(modifier.fillMaxSize()) {
        Column(Modifier.width(ListPaneWidth)) { list() }
        VerticalDivider(color = PandaryDesign.colors.line)
        Column(Modifier.weight(1f)) { page() }
    }
}

/** Keeps lines of text and rows of cards from stretching across a wide window. */
@Composable
internal fun ReadableWidth(limited: Boolean = true, content: @Composable () -> Unit) {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.TopCenter) {
        Box(
            Modifier
                .widthIn(max = if (limited) ReadableWidth else Dp.Infinity)
                .fillMaxSize(),
        ) { content() }
    }
}

/** Stands where a page will be, until something is chosen in the list beside it. */
@Composable
internal fun NothingChosen(text: String) {
    Box(Modifier.fillMaxSize().padding(32.dp), contentAlignment = Alignment.Center) {
        Text(
            text,
            style = MaterialTheme.typography.bodyLarge,
            color = PandaryDesign.colors.muted,
            textAlign = TextAlign.Center,
        )
    }
}
