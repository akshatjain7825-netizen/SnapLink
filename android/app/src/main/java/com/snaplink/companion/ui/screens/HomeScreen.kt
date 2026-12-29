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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CameraAlt
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.ContentPaste
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Laptop
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Security
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material.icons.rounded.SwapHoriz
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.snaplink.companion.core.ConnectionStatus
import com.snaplink.companion.core.InboxOffer
import com.snaplink.companion.core.formatByteSize
import com.snaplink.companion.core.formatDurationMs
import com.snaplink.companion.ui.SnapLinkUiState
import com.snaplink.companion.ui.theme.SnapAccent
import com.snaplink.companion.ui.theme.SnapAccentBlue
import com.snaplink.companion.ui.theme.SnapDanger
import com.snaplink.companion.ui.theme.SnapSuccess
import com.snaplink.companion.ui.theme.SnapWarning

@Composable
fun HomeScreen(
    state: SnapLinkUiState,
    onConnectQr: () -> Unit,
    onReconnect: () -> Unit,
    onSwitchDevice: (String) -> Unit,
    onOpenCamera: () -> Unit,
    onPickGallery: () -> Unit,
    onPickFiles: () -> Unit,
    onSendText: (String, Boolean) -> Unit,
    onReadClipboard: () -> String?,
    onCopyReceivedText: (String) -> Unit,
    onDismissReceivedText: () -> Unit,
    onAcceptOffer: (InboxOffer) -> Unit,
    onDeclineOffer: (InboxOffer) -> Unit,
    onAcceptAllOffers: () -> Unit,
    onDeclineAllOffers: () -> Unit,
    onViewAllTransfers: () -> Unit,
) {
    var showTextDialog by remember { mutableStateOf(false) }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        item {
            Spacer(Modifier.height(6.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Box(
                        modifier = Modifier
                            .size(36.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(SnapAccent),
                        contentAlignment = Alignment.Center,
                    ) {
                        Icon(
                            Icons.Rounded.SwapHoriz,
                            contentDescription = null,
                            tint = Color.White,
                            modifier = Modifier.size(22.dp),
                        )
                    }
                    Spacer(Modifier.width(10.dp))
                    Column {
                        Text("SnapLink", style = MaterialTheme.typography.titleLarge)
                        Text(
                            "Local workspace sync",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
                IconButton(onClick = onReconnect) {
                    Icon(Icons.Rounded.Refresh, contentDescription = "Reconnect")
                }
            }
        }

        // Connection hero card
        item {
            ConnectionHeroCard(
                state = state,
                onConnectQr = onConnectQr,
                onReconnect = onReconnect,
                onSwitchDevice = onSwitchDevice,
            )
        }

        // Automatically received plain-text / link banner (never auto-opens URLs)
        state.receivedTextAlert?.let { alert ->
            item {
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.55f)),
                    border = BorderStroke(1.dp, SnapAccent.copy(alpha = 0.6f)),
                    shape = RoundedCornerShape(14.dp),
                ) {
                    Column(modifier = Modifier.padding(14.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(alert.title, style = MaterialTheme.typography.labelLarge, color = SnapAccent)
                            val chipLabel = when {
                                alert.clipboardCopied -> "Copied to clipboard"
                                alert.clipboardPending -> "Copy pending"
                                else -> "Received"
                            }
                            Text(
                                chipLabel,
                                style = MaterialTheme.typography.labelSmall,
                                color = if (alert.clipboardCopied) SnapSuccess else MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Spacer(Modifier.height(4.dp))
                        Text(alert.text, style = MaterialTheme.typography.bodyMedium, maxLines = 4, overflow = TextOverflow.Ellipsis)
                        Spacer(Modifier.height(6.dp))
                        Row(horizontalArrangement = Arrangement.End, modifier = Modifier.fillMaxWidth()) {
                            TextButton(onClick = onDismissReceivedText) { Text("Dismiss") }
                            FilledTonalButton(onClick = { onCopyReceivedText(alert.text) }) { Text("Copy") }
                        }
                    }
                }
            }
        }

        // Incoming file offers banner (explicit acceptance preserved; consolidated batch actions)
        if (state.inboxOffers.isNotEmpty()) {
            item {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        if (state.inboxOffers.size > 1) "Incoming Files (${state.inboxOffers.size})" else "Incoming from laptop",
                        style = MaterialTheme.typography.titleMedium,
                    )
                    if (state.inboxOffers.size > 1) {
                        Row {
                            TextButton(onClick = onDeclineAllOffers) { Text("Skip All") }
                            TextButton(onClick = onAcceptAllOffers) { Text("Save All") }
                        }
                    }
                }
            }
            items(state.inboxOffers, key = { it.offerId }) { offer ->
                IncomingOfferCard(
                    offer = offer,
                    onAccept = { onAcceptOffer(offer) },
                    onDecline = { onDeclineOffer(offer) },
                )
            }
        }

        // Quick actions 2x2 grid
        item {
            Text("Quick Share", style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.fillMaxWidth()) {
                QuickActionTile(
                    icon = Icons.Rounded.CameraAlt,
                    label = "Camera",
                    subtitle = "Capture & send",
                    accent = SnapAccent,
                    modifier = Modifier.weight(1f),
                    onClick = onOpenCamera,
                )
                QuickActionTile(
                    icon = Icons.Rounded.PhotoLibrary,
                    label = "Gallery",
                    subtitle = "Original photos",
                    accent = SnapAccentBlue,
                    modifier = Modifier.weight(1f),
                    onClick = onPickGallery,
                )
            }
            Spacer(Modifier.height(12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.fillMaxWidth()) {
                QuickActionTile(
                    icon = Icons.Rounded.FolderOpen,
                    label = "Files",
                    subtitle = "Docs, media & more",
                    accent = Color(0xFF14B8A6),
                    modifier = Modifier.weight(1f),
                    onClick = onPickFiles,
                )
                QuickActionTile(
                    icon = Icons.Rounded.Send,
                    label = "Text & Link",
                    subtitle = "Send to clipboard",
                    accent = Color(0xFFF59E0B),
                    modifier = Modifier.weight(1f),
                    onClick = { showTextDialog = true },
                )
            }
        }

        // Recent activity
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Recent Activity", style = MaterialTheme.typography.titleMedium)
                if (state.transfers.isNotEmpty()) {
                    TextButton(onClick = onViewAllTransfers) {
                        Text("See all")
                    }
                }
            }
        }

        if (state.transfers.isEmpty() && state.history.isEmpty()) {
            item {
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
                ) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(20.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Text(
                            "Ready when you are",
                            style = MaterialTheme.typography.titleMedium,
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            "Photos, files, and links you share appear here.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        } else {
            val recent = state.transfers.take(4)
            items(recent, key = { it.id }) { item ->
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(
                            when {
                                item.status == com.snaplink.companion.core.TransferStatus.COMPLETED -> Icons.Rounded.CheckCircle
                                item.status == com.snaplink.companion.core.TransferStatus.FAILED -> Icons.Rounded.ErrorOutline
                                else -> Icons.Rounded.SwapHoriz
                            },
                            contentDescription = null,
                            tint = when {
                                item.status == com.snaplink.companion.core.TransferStatus.COMPLETED -> SnapSuccess
                                item.status == com.snaplink.companion.core.TransferStatus.FAILED -> SnapDanger
                                else -> SnapAccent
                            },
                        )
                        Spacer(Modifier.width(12.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                item.title,
                                style = MaterialTheme.typography.bodyMedium,
                                fontWeight = FontWeight.Medium,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Text(
                                "${formatByteSize(item.totalBytes)} • ${item.status.name.lowercase().replaceFirstChar { it.uppercase() }}",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Text(
                            formatDurationMs(item.durationMs),
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }

        item { Spacer(Modifier.height(12.dp)) }
    }

    if (showTextDialog) {
        SendTextDialog(
            onDismiss = { showTextDialog = false },
            onReadClipboard = onReadClipboard,
            onSend = { text, copyClip ->
                onSendText(text, copyClip)
                showTextDialog = false
            },
        )
    }
}

@Composable
private fun ConnectionHeroCard(
    state: SnapLinkUiState,
    onConnectQr: () -> Unit,
    onReconnect: () -> Unit,
    onSwitchDevice: (String) -> Unit,
) {
    val (pillText, pillColor, icon) = when (state.connectionStatus) {
        ConnectionStatus.CONNECTED -> Triple("Connected", SnapSuccess, Icons.Rounded.Laptop)
        ConnectionStatus.CONNECTING -> Triple("Connecting", SnapWarning, Icons.Rounded.Laptop)
        ConnectionStatus.CERT_CHANGED -> Triple("Verify", SnapWarning, Icons.Rounded.Security)
        ConnectionStatus.AUTH_ERROR -> Triple("Re-pair", SnapDanger, Icons.Rounded.ErrorOutline)
        ConnectionStatus.OFFLINE -> Triple("Offline", SnapDanger, Icons.Rounded.CloudOff)
        ConnectionStatus.DISCONNECTED -> Triple("Not paired", MaterialTheme.colorScheme.onSurfaceVariant, Icons.Rounded.QrCodeScanner)
    }

    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
        shape = RoundedCornerShape(18.dp),
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                Box(
                    modifier = Modifier
                        .size(44.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(pillColor.copy(alpha = 0.14f)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(icon, contentDescription = null, tint = pillColor, modifier = Modifier.size(24.dp))
                }
                Spacer(Modifier.width(12.dp))
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        state.activeReceiver?.serverName ?: "Connect your laptop",
                        style = MaterialTheme.typography.titleMedium,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Text(
                        state.connectionMessage,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                Surface(
                    shape = CircleShape,
                    color = pillColor.copy(alpha = 0.16f),
                ) {
                    Text(
                        pillText,
                        style = MaterialTheme.typography.labelSmall,
                        color = pillColor,
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                    )
                }
            }

            if (state.pairedReceivers.size > 1) {
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    state.pairedReceivers.take(3).forEach { rec ->
                        val selected = rec.id == state.activeReceiver?.id
                        Surface(
                            shape = RoundedCornerShape(20.dp),
                            color = if (selected) SnapAccent.copy(alpha = 0.2f) else MaterialTheme.colorScheme.surfaceVariant,
                            border = if (selected) BorderStroke(1.dp, SnapAccent) else null,
                            modifier = Modifier.clickable { onSwitchDevice(rec.id) },
                        ) {
                            Text(
                                rec.serverName,
                                style = MaterialTheme.typography.labelSmall,
                                color = if (selected) SnapAccent else MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                                maxLines = 1,
                            )
                        }
                    }
                }
            }

            Spacer(Modifier.height(14.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                Button(
                    onClick = onConnectQr,
                    modifier = Modifier.weight(1f),
                    colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                    shape = RoundedCornerShape(12.dp),
                ) {
                    Icon(Icons.Rounded.QrCodeScanner, contentDescription = null, modifier = Modifier.size(18.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(if (state.activeReceiver == null) "Connect Device" else "Pair New")
                }
                if (state.activeReceiver != null) {
                    OutlinedButton(
                        onClick = onReconnect,
                        shape = RoundedCornerShape(12.dp),
                    ) {
                        Text("Retry")
                    }
                }
            }
        }
    }
}

@Composable
private fun QuickActionTile(
    icon: ImageVector,
    label: String,
    subtitle: String,
    accent: Color,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    Card(
        modifier = modifier.clickable(onClick = onClick),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
        shape = RoundedCornerShape(16.dp),
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Box(
                modifier = Modifier
                    .size(40.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(accent.copy(alpha = 0.16f)),
                contentAlignment = Alignment.Center,
            ) {
                Icon(icon, contentDescription = null, tint = accent, modifier = Modifier.size(22.dp))
            }
            Spacer(Modifier.height(12.dp))
            Text(label, style = MaterialTheme.typography.titleMedium)
            Text(
                subtitle,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun IncomingOfferCard(
    offer: InboxOffer,
    onAccept: () -> Unit,
    onDecline: () -> Unit,
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.45f)),
        border = BorderStroke(1.dp, SnapAccent.copy(alpha = 0.5f)),
        shape = RoundedCornerShape(14.dp),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(14.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.Download, contentDescription = null, tint = SnapAccent)
            Spacer(Modifier.width(12.dp))
            Column(modifier = Modifier.weight(1f)) {
                Text(offer.filename, style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(formatByteSize(offer.fileSize), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            TextButton(onClick = onDecline) { Text("Skip") }
            FilledTonalButton(onClick = onAccept) { Text("Save") }
        }
    }
}

@Composable
private fun SendTextDialog(
    onDismiss: () -> Unit,
    onReadClipboard: () -> String?,
    onSend: (String, Boolean) -> Unit,
) {
    var value by remember { mutableStateOf("") }
    androidx.compose.material3.AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Send Text or Link") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedTextField(
                    value = value,
                    onValueChange = { value = it },
                    placeholder = { Text("Type text or paste a link") },
                    minLines = 3,
                    maxLines = 6,
                    modifier = Modifier.fillMaxWidth(),
                )
                TextButton(onClick = { onReadClipboard()?.let { value = it } }) {
                    Icon(Icons.Rounded.ContentPaste, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("Paste from clipboard")
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onSend(value, true) },
                enabled = value.isNotBlank(),
            ) { Text("Send to Clipboard") }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("Cancel") }
        },
    )
}
