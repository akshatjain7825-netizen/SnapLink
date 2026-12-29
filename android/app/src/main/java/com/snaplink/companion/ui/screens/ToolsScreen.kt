package com.snaplink.companion.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Brush
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.DocumentScanner
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.TextSnippet
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import com.snaplink.companion.ui.theme.SnapAccent
import com.snaplink.companion.ui.theme.SnapAccentBlue

@Composable
fun ToolsScreen(
    onOpenScanner: () -> Unit,
    onOpenOcr: () -> Unit,
    onOpenPdfCreator: () -> Unit,
    onOpenAnnotator: () -> Unit,
    onOpenBarcodeScanner: () -> Unit,
) {
    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Spacer(Modifier.height(6.dp))
            Text("Tools", style = MaterialTheme.typography.headlineSmall)
            Text(
                "All document and image processing runs privately on your device.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        item {
            ToolCard(
                icon = Icons.Rounded.DocumentScanner,
                accent = SnapAccent,
                title = "Document Scanner",
                subtitle = "Corner adjustment, perspective fix, grayscale & B&W filters",
                onClick = onOpenScanner,
            )
        }
        item {
            ToolCard(
                icon = Icons.Rounded.TextSnippet,
                accent = SnapAccentBlue,
                title = "Offline Text Recognition (OCR)",
                subtitle = "Extract text locally without internet, copy or send to laptop",
                onClick = onOpenOcr,
            )
        }
        item {
            ToolCard(
                icon = Icons.Rounded.PictureAsPdf,
                accent = Color(0xFFEF4444),
                title = "Multi-page PDF Creator",
                subtitle = "Combine photos or scans, reorder, rotate, and export locally",
                onClick = onOpenPdfCreator,
            )
        }
        item {
            ToolCard(
                icon = Icons.Rounded.Brush,
                accent = Color(0xFFF59E0B),
                title = "Image Annotate & Blur",
                subtitle = "Draw, highlight, box, add text, or permanently blur sensitive areas",
                onClick = onOpenAnnotator,
            )
        }
        item {
            ToolCard(
                icon = Icons.Rounded.QrCodeScanner,
                accent = Color(0xFF14B8A6),
                title = "QR & Barcode Scanner",
                subtitle = "Pair with SnapLink or scan codes to copy, share, or open safely",
                onClick = onOpenBarcodeScanner,
            )
        }
        item { Spacer(Modifier.height(12.dp)) }
    }
}

@Composable
private fun ToolCard(
    icon: ImageVector,
    accent: Color,
    title: String,
    subtitle: String,
    onClick: () -> Unit,
) {
    Card(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
        shape = RoundedCornerShape(16.dp),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Box(
                modifier = Modifier
                    .size(46.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(accent.copy(alpha = 0.16f)),
                contentAlignment = Alignment.Center,
            ) {
                Icon(icon, contentDescription = null, tint = accent, modifier = Modifier.size(24.dp))
            }
            Spacer(Modifier.width(14.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.titleMedium)
                Spacer(Modifier.height(2.dp))
                Text(
                    subtitle,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Icon(Icons.Rounded.ChevronRight, contentDescription = null, tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}
