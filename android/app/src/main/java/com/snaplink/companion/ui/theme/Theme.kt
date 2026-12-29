package com.snaplink.companion.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import com.snaplink.companion.core.ThemeMode

val SnapBgDark = Color(0xFF090A0D)
val SnapSurfaceDark = Color(0xFF12141A)
val SnapSurfaceElevated = Color(0xFF191C24)
val SnapOutlineDark = Color(0xFF262A36)
val SnapAccent = Color(0xFF7C6AF7)
val SnapAccentBlue = Color(0xFF4F8EF7)
val SnapSuccess = Color(0xFF22C55E)
val SnapWarning = Color(0xFFF59E0B)
val SnapDanger = Color(0xFFEF4444)
val SnapTextPrimary = Color(0xFFF4F4F6)
val SnapTextSecondary = Color(0xFF9CA3AF)

private val DarkPalette = darkColorScheme(
    primary = SnapAccent,
    onPrimary = Color.White,
    primaryContainer = Color(0xFF252048),
    onPrimaryContainer = Color(0xFFDCD6FF),
    secondary = SnapAccentBlue,
    onSecondary = Color.White,
    background = SnapBgDark,
    onBackground = SnapTextPrimary,
    surface = SnapSurfaceDark,
    onSurface = SnapTextPrimary,
    surfaceVariant = SnapSurfaceElevated,
    onSurfaceVariant = SnapTextSecondary,
    outline = SnapOutlineDark,
    error = SnapDanger,
    onError = Color.White,
)

private val LightPalette = lightColorScheme(
    primary = Color(0xFF5B4BDB),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFE9E5FF),
    onPrimaryContainer = Color(0xFF1F1659),
    secondary = Color(0xFF2563EB),
    onSecondary = Color.White,
    background = Color(0xFFF6F7FB),
    onBackground = Color(0xFF111318),
    surface = Color.White,
    onSurface = Color(0xFF111318),
    surfaceVariant = Color(0xFFECEEF4),
    onSurfaceVariant = Color(0xFF525866),
    outline = Color(0xFFD6DAE4),
    error = Color(0xFFDC2626),
    onError = Color.White,
)

private val SnapTypography = Typography(
    headlineSmall = TextStyle(fontSize = 24.sp, fontWeight = FontWeight.Bold, letterSpacing = (-0.5).sp),
    titleLarge = TextStyle(fontSize = 20.sp, fontWeight = FontWeight.SemiBold, letterSpacing = (-0.2).sp),
    titleMedium = TextStyle(fontSize = 16.sp, fontWeight = FontWeight.SemiBold),
    bodyLarge = TextStyle(fontSize = 15.sp, fontWeight = FontWeight.Normal, lineHeight = 22.sp),
    bodyMedium = TextStyle(fontSize = 14.sp, fontWeight = FontWeight.Normal, lineHeight = 20.sp),
    bodySmall = TextStyle(fontSize = 12.sp, fontWeight = FontWeight.Normal, lineHeight = 16.sp),
    labelLarge = TextStyle(fontSize = 14.sp, fontWeight = FontWeight.SemiBold),
    labelSmall = TextStyle(fontSize = 11.sp, fontWeight = FontWeight.Medium, letterSpacing = 0.2.sp),
)

@Composable
fun SnapLinkTheme(
    mode: ThemeMode = ThemeMode.DARK,
    content: @Composable () -> Unit,
) {
    val dark = when (mode) {
        ThemeMode.DARK -> true
        ThemeMode.LIGHT -> false
        ThemeMode.SYSTEM -> isSystemInDarkTheme()
    }
    MaterialTheme(
        colorScheme = if (dark) DarkPalette else LightPalette,
        typography = SnapTypography,
        content = content,
    )
}
