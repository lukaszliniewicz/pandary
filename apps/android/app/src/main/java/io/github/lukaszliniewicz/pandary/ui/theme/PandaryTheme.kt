package io.github.lukaszliniewicz.pandary.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private val LightCanvas = Color(0xFFF2EDE3)
private val LightPaper = Color(0xFFFBF7EF)
private val LightRaised = Color(0xFFFFFDF8)
private val LightInk = Color(0xFF302B28)
private val LightMuted = Color(0xFF6F6760)
private val LightFaint = Color(0xFF736A63)
private val LightLine = Color(0xFFDED3C2)
private val LightLineStrong = Color(0xFFCBBDAA)
private val LightAccent = Color(0xFF7858A6)
private val LightAccentAction = Color(0xFF65478F)
private val LightAccentWash = Color(0xFFEDE4F7)
private val LightAccentInk = Color(0xFF51356F)

private val DarkCanvas = Color(0xFF232127)
private val DarkPaper = Color(0xFF2C2931)
private val DarkRaised = Color(0xFF34313A)
private val DarkInk = Color(0xFFF2EFF6)
private val DarkMuted = Color(0xFFAAA3B3)
private val DarkFaint = Color(0xFFA19AA9)
private val DarkLine = Color(0xFF47424F)
private val DarkLineStrong = Color(0xFF5A5363)
private val DarkAccent = Color(0xFFB193DD)
private val DarkAccentAction = Color(0xFF9E7ACA)
private val DarkAccentWash = Color(0xFF453A55)
private val DarkAccentInk = Color(0xFFE0CEF7)

@Immutable
data class PandarySemanticColors(
    val raised: Color,
    val muted: Color,
    val faint: Color,
    val line: Color,
    val lineStrong: Color,
    val accent: Color,
    val positive: Color,
    val positiveWash: Color,
    val warning: Color,
    val warningWash: Color,
)

private val LightSemanticColors = PandarySemanticColors(
    raised = LightRaised,
    muted = LightMuted,
    faint = LightFaint,
    line = LightLine,
    lineStrong = LightLineStrong,
    accent = LightAccent,
    positive = Color(0xFF39745A),
    positiveWash = Color(0xFFE1F0E7),
    warning = Color(0xFF9A641F),
    warningWash = Color(0xFFF7EAD4),
)

private val DarkSemanticColors = PandarySemanticColors(
    raised = DarkRaised,
    muted = DarkMuted,
    faint = DarkFaint,
    line = DarkLine,
    lineStrong = DarkLineStrong,
    accent = DarkAccent,
    positive = Color(0xFF7FC39D),
    positiveWash = Color(0xFF2F493C),
    warning = Color(0xFFE3B16B),
    warningWash = Color(0xFF4D3D2A),
)

private val LocalPandarySemanticColors = staticCompositionLocalOf { LightSemanticColors }

object PandaryDesign {
    val colors: PandarySemanticColors
        @Composable
        @ReadOnlyComposable
        get() = LocalPandarySemanticColors.current
}

private val LightColorScheme = lightColorScheme(
    primary = LightAccentAction,
    onPrimary = LightRaised,
    primaryContainer = LightAccentWash,
    onPrimaryContainer = LightAccentInk,
    secondary = LightAccent,
    onSecondary = LightRaised,
    background = LightCanvas,
    onBackground = LightInk,
    surface = LightPaper,
    onSurface = LightInk,
    surfaceVariant = LightRaised,
    onSurfaceVariant = LightMuted,
    outline = LightLineStrong,
    outlineVariant = LightLine,
    error = Color(0xFFA84C4C),
    errorContainer = Color(0xFFF7E2DF),
)

private val DarkColorScheme = darkColorScheme(
    primary = DarkAccent,
    onPrimary = Color(0xFF261D30),
    primaryContainer = DarkAccentWash,
    onPrimaryContainer = DarkAccentInk,
    secondary = DarkAccentAction,
    onSecondary = Color(0xFF261D30),
    background = DarkCanvas,
    onBackground = DarkInk,
    surface = DarkPaper,
    onSurface = DarkInk,
    surfaceVariant = DarkRaised,
    onSurfaceVariant = DarkMuted,
    outline = DarkLineStrong,
    outlineVariant = DarkLine,
    error = Color(0xFFE29191),
    errorContainer = Color(0xFF523435),
)

private val PandaryShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp),
    large = RoundedCornerShape(22.dp),
    extraLarge = RoundedCornerShape(28.dp),
)

private val PandaryTypography = Typography(
    displaySmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 39.sp,
        lineHeight = 41.sp,
        letterSpacing = (-1.1).sp,
    ),
    headlineSmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 25.sp,
        lineHeight = 31.sp,
        letterSpacing = (-0.45).sp,
    ),
    titleLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 20.sp,
        lineHeight = 26.sp,
        letterSpacing = (-0.2).sp,
    ),
    titleMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 16.sp,
        lineHeight = 22.sp,
    ),
    bodyLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 17.sp,
        lineHeight = 23.sp,
    ),
    bodyMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 15.sp,
        lineHeight = 20.sp,
    ),
    bodySmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 13.sp,
        lineHeight = 16.sp,
    ),
    labelLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 14.sp,
        lineHeight = 19.sp,
    ),
    labelMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 12.sp,
        lineHeight = 16.sp,
        letterSpacing = 0.15.sp,
    ),
)

@Composable
fun PandaryTheme(darkTheme: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val semanticColors = if (darkTheme) DarkSemanticColors else LightSemanticColors
    androidx.compose.runtime.CompositionLocalProvider(
        LocalPandarySemanticColors provides semanticColors,
    ) {
        MaterialTheme(
            colorScheme = if (darkTheme) DarkColorScheme else LightColorScheme,
            typography = PandaryTypography,
            shapes = PandaryShapes,
            content = content,
        )
    }
}
