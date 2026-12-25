package io.github.lukaszliniewicz.pandary.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.CloudSync
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Wifi
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
fun PageHeading(
    eyebrow: String,
    title: String,
    description: String,
    modifier: Modifier = Modifier,
    descriptionMaxLines: Int = Int.MAX_VALUE,
) {
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(7.dp),
    ) {
        Text(
            text = eyebrow.uppercase(),
            color = MaterialTheme.colorScheme.primary,
            style = MaterialTheme.typography.labelMedium,
            letterSpacing = 1.25.sp,
        )
        Text(
            text = title,
            modifier = Modifier.semantics { heading() },
            color = MaterialTheme.colorScheme.onBackground,
            style = MaterialTheme.typography.headlineSmall,
        )
        Text(
            text = description,
            color = PandaryDesign.colors.muted,
            style = MaterialTheme.typography.bodyMedium,
            maxLines = descriptionMaxLines,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
fun SectionHeading(title: String, modifier: Modifier = Modifier, description: String? = null) {
    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Text(
            text = title,
            modifier = Modifier.semantics { heading() },
            style = MaterialTheme.typography.titleMedium,
            color = MaterialTheme.colorScheme.onBackground,
        )
        if (description != null) {
            Text(
                text = description,
                style = MaterialTheme.typography.bodyMedium,
                color = PandaryDesign.colors.muted,
            )
        }
    }
}

@Composable
fun PandaryCard(
    modifier: Modifier = Modifier,
    /** Its page is open beside the list. */
    selected: Boolean = false,
    onClick: (() -> Unit)? = null,
    content: @Composable () -> Unit,
) {
    val clickModifier = if (onClick == null) modifier else modifier.clickable(onClick = onClick)
    Surface(
        modifier = clickModifier.then(
            if (selected) Modifier.semantics { this.selected = true } else Modifier,
        ),
        shape = MaterialTheme.shapes.large,
        color = if (selected) {
            MaterialTheme.colorScheme.primaryContainer
        } else {
            MaterialTheme.colorScheme.surface
        },
        border = BorderStroke(
            1.dp,
            if (selected) PandaryDesign.colors.accent else PandaryDesign.colors.line,
        ),
        shadowElevation = 1.dp,
        content = content,
    )
}

@Composable
fun StatusPill(
    text: String,
    tone: StatusTone,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
) {
    val (background, foreground) = when (tone) {
        StatusTone.Accent ->
            MaterialTheme.colorScheme.primaryContainer to
                MaterialTheme.colorScheme.onPrimaryContainer

        StatusTone.Positive -> PandaryDesign.colors.positiveWash to PandaryDesign.colors.positive

        StatusTone.Warning -> PandaryDesign.colors.warningWash to PandaryDesign.colors.warning

        StatusTone.Neutral -> MaterialTheme.colorScheme.surfaceVariant to PandaryDesign.colors.muted
    }
    Surface(
        modifier = modifier,
        shape = CircleShape,
        color = background,
        contentColor = foreground,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(5.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (icon != null) {
                Icon(
                    imageVector = icon,
                    contentDescription = null,
                    modifier = Modifier.size(14.dp),
                )
            }
            Text(
                text = text,
                style = MaterialTheme.typography.labelMedium,
                maxLines = 1,
            )
        }
    }
}

@Composable
fun DestinationRibbon(
    currentLocation: String,
    onChange: () -> Unit,
    modifier: Modifier = Modifier,
) {
    PandaryCard(
        modifier = modifier.fillMaxWidth(),
        onClick = onChange,
    ) {
        Row(
            modifier = Modifier.padding(start = 15.dp, top = 12.dp, end = 8.dp, bottom = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Surface(
                shape = MaterialTheme.shapes.medium,
                color = MaterialTheme.colorScheme.primaryContainer,
                contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
            ) {
                Icon(
                    imageVector = Icons.Rounded.LocationOn,
                    contentDescription = null,
                    modifier = Modifier.padding(10.dp).size(20.dp),
                )
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    text = t("Current destination"),
                    style = MaterialTheme.typography.labelMedium,
                    color = PandaryDesign.colors.muted,
                )
                Text(
                    text = currentLocation,
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            TextButton(onClick = onChange) {
                Text(t("Change"))
                Icon(
                    imageVector = Icons.Rounded.ChevronRight,
                    contentDescription = null,
                    modifier = Modifier.size(18.dp),
                )
            }
        }
    }
}

@Composable
fun QueueSummaryBanner(queueCount: Int, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val caughtUp = queueCount == 0
    PandaryCard(
        modifier = modifier.fillMaxWidth(),
        onClick = onClick,
    ) {
        Row(
            modifier = Modifier.padding(15.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Surface(
                shape = CircleShape,
                color = if (caughtUp) {
                    PandaryDesign.colors.positiveWash
                } else {
                    MaterialTheme.colorScheme.primaryContainer
                },
                contentColor = if (caughtUp) {
                    PandaryDesign.colors.positive
                } else {
                    MaterialTheme.colorScheme.primary
                },
            ) {
                Icon(
                    imageVector = if (caughtUp) Icons.Rounded.Wifi else Icons.Rounded.CloudSync,
                    contentDescription = null,
                    modifier = Modifier.padding(10.dp).size(21.dp),
                )
            }
            Column(Modifier.weight(1f)) {
                Text(
                    text =
                        if (caughtUp) {
                            t("Everything is safely synced")
                        } else {
                            t(
                                "{queueCount, number} waiting locally",
                                "queueCount" to queueCount,
                            )
                        },
                    style = MaterialTheme.typography.titleMedium,
                )
                Text(
                    text =
                        if (caughtUp) {
                            t("Online · nothing to drain")
                        } else {
                            t("Online · draining in the background")
                        },
                    color = PandaryDesign.colors.muted,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
            Icon(
                imageVector = Icons.Rounded.ChevronRight,
                contentDescription = t("Open queue"),
                tint = PandaryDesign.colors.faint,
            )
        }
    }
}

/** A checkbox whose whole row can be tapped and is read out as one control. */
@Composable
fun CheckboxRow(
    label: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .toggleable(value = checked, role = Role.Checkbox, onValueChange = onCheckedChange)
            .heightIn(min = 48.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Checkbox(checked = checked, onCheckedChange = null)
        Text(label, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
fun IconTile(
    icon: ImageVector,
    contentDescription: String?,
    modifier: Modifier = Modifier,
    tint: Color = MaterialTheme.colorScheme.primary,
) {
    Surface(
        modifier = modifier,
        shape = MaterialTheme.shapes.medium,
        color = PandaryDesign.colors.raised,
        contentColor = tint,
        border = BorderStroke(1.dp, PandaryDesign.colors.line),
    ) {
        Icon(
            imageVector = icon,
            contentDescription = contentDescription,
            modifier = Modifier.padding(12.dp).size(22.dp),
        )
    }
}
