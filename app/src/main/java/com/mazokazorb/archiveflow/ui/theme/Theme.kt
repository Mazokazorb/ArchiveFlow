package com.mazokazorb.archiveflow.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val LightColors = lightColorScheme(
    primary = Color(0xFF1E3A5F),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFD6E4F5),
    onPrimaryContainer = Color(0xFF0C1D33),
    secondary = Color(0xFFD97706),
    onSecondary = Color.White,
    secondaryContainer = Color(0xFFFEF3C7),
    onSecondaryContainer = Color(0xFF451A03),
    background = Color(0xFFF8FAFC),
    onBackground = Color(0xFF0F172A),
    surface = Color.White,
    onSurface = Color(0xFF0F172A),
    surfaceVariant = Color(0xFFF1F5F9),
    onSurfaceVariant = Color(0xFF475569),
    outline = Color(0xFFCBD5E1)
)

private val DarkColors = darkColorScheme(
    primary = Color(0xFF93C5FD),
    onPrimary = Color(0xFF0C1D33),
    primaryContainer = Color(0xFF1E3A5F),
    onPrimaryContainer = Color(0xFFD6E4F5),
    secondary = Color(0xFFFBBF24),
    onSecondary = Color(0xFF451A03),
    secondaryContainer = Color(0xFF78350F),
    onSecondaryContainer = Color(0xFFFEF3C7),
    background = Color(0xFF0B1120),
    onBackground = Color(0xFFF1F5F9),
    surface = Color(0xFF111827),
    onSurface = Color(0xFFF1F5F9),
    surfaceVariant = Color(0xFF1E293B),
    onSurfaceVariant = Color(0xFF94A3B8),
    outline = Color(0xFF334155)
)

private val OledColors = darkColorScheme(
    primary = Color(0xFF93C5FD),
    onPrimary = Color(0xFF001429),
    primaryContainer = Color(0xFF102A43),
    onPrimaryContainer = Color(0xFFD6E4F5),
    secondary = Color(0xFFFBBF24),
    onSecondary = Color(0xFF2B1100),
    secondaryContainer = Color(0xFF451A03),
    onSecondaryContainer = Color(0xFFFEF3C7),
    background = Color(0xFF000000),
    onBackground = Color(0xFFF8FAFC),
    surface = Color(0xFF0A0A0A),
    onSurface = Color(0xFFF8FAFC),
    surfaceVariant = Color(0xFF161616),
    onSurfaceVariant = Color(0xFFA1A1AA),
    outline = Color(0xFF27272A)
)

@Composable
fun ArchiveFlowTheme(
    themeMode: com.mazokazorb.archiveflow.data.AppThemeMode = com.mazokazorb.archiveflow.data.AppThemeMode.DARK,
    content: @Composable () -> Unit
) {
    val scheme = when (themeMode) {
        com.mazokazorb.archiveflow.data.AppThemeMode.LIGHT -> LightColors
        com.mazokazorb.archiveflow.data.AppThemeMode.OLED -> OledColors
        com.mazokazorb.archiveflow.data.AppThemeMode.DARK -> DarkColors
    }
    MaterialTheme(
        colorScheme = scheme,
        content = content
    )
}
