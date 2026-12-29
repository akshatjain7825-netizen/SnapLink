package com.snaplink.companion.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDownward
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Cancel
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.snaplink.companion.core.InboxOffer
import com.snaplink.companion.core.TransferDirection
import com.snaplink.companion.core.TransferItem
import com.snaplink.companion.core.TransferStatus
import com.snaplink.companion.core.formatByteSize
import com.snaplink.companion.core.formatDurationMs
import com.snaplink.companion.ui.SnapLinkUiState
import com.snaplink.companion.ui.theme.SnapAccent
import com.snaplink.companion.ui.theme.SnapDanger
import com.snaplink.companion.ui.theme.SnapSuccess

@Composable
fun TransfersScreen(
    state: SnapLinkUiState,
    onCancel: (String) -> Unit,
    onRetry: (String) -> Unit,
    onRefreshOffers: () -> Unit,
    onAcceptOffer: (InboxOffer) -> Unit,
    onDeclineOffer: (InboxOffer) -> Unit,
) {
    val active = state.transfers.filter { it.status == TransferStatus.ACTIVE || it.status == TransferStatus.QUEUED }
    val outgoing = state.transfers.filter { it.direction == TransferDirection.OUTGOING && it.status != TransferStatus.ACTIVE }
    val incoming = state.transfers.filter { it.direction == TransferDirection.INCOMING && it.status != TransferStatus.ACTIVE }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Spacer(Modifier.height(6.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text("Transfers", style = MaterialTheme.typography.headlineSmall)
                IconButton(onClick = onRefreshOffers) {
                    Icon(Icons.Rounded.Refresh, contentDescription = "Refresh incoming")
                }
            }
        }

        if (state.inboxOffers.isNotEmpty()) {
            item { Text("Incoming Offers", style = MaterialTheme.typography.titleMedium) }
            items(state.inboxOffers, key = { it.offerId }) { offer ->
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, SnapAccent.copy(alpha = 0.5f)),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(14.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Icon(Icons.Rounded.Download, contentDescription = null, tint = SnapAccent)
                        Spacer(Modifier.width(10.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(offer.filename, fontWeight = FontWeight.Medium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(formatByteSize(offer.fileSize), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                        TextButton(onClick = { onDeclineOffer(offer) }) { Text("Skip") }
                        FilledTonalButton(onClick = { onAcceptOffer(offer) }) { Text("Receive") }
                    }
                }
            }
        }

        if (active.isNotEmpty()) {
            item { Text("Active", style = MaterialTheme.typography.titleMedium) }
            items(active, key = { it.id }) { item ->
                TransferRowCard(item = item, onCancel = { onCancel(item.id) }, onRetry = null)
            }
        }

        if (outgoing.isNotEmpty()) {
            item { Text("Outgoing", style = MaterialTheme.typography.titleMedium) }
            items(outgoing, key = { it.id }) { item -> TransferRowCard(item = item, onCancel = null, onRetry = { onRetry(item.id) }) }
        }

        if (incoming.isNotEmpty()) {
            item { Text("Incoming", style = MaterialTheme.typography.titleMedium) }
            items(incoming, key = { it.id }) { item -> TransferRowCard(item = item, onCancel = null, onRetry = null) }
        }

        if (state.transfers.isEmpty() && state.inboxOffers.isEmpty()) {
            item {
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                    border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
                ) {
                    Column(
                        modifier = Modifier.fillMaxWidth().padding(24.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                    ) {
                        Text("No transfers yet", style = MaterialTheme.typography.titleMedium)
                        Spacer(Modifier.height(4.dp))
                        Text(
                            "Send a photo, file, or link from Home or Tools to see live progress here.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }

        item { Spacer(Modifier.height(12.dp)) }
    }
}

@Composable
private fun TransferRowCard(
    item: TransferItem,
    onCancel: (() -> Unit)?,
    onRetry: (() -> Unit)?,
) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
        shape = RoundedCornerShape(14.dp),
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                val tint = when (item.status) {
                    TransferStatus.COMPLETED -> SnapSuccess
                    TransferStatus.FAILED, TransferStatus.CANCELED -> SnapDanger
                    else -> SnapAccent
                }
                Icon(
                    when (item.direction) {
                        TransferDirection.OUTGOING -> Icons.Rounded.ArrowUpward
                        TransferDirection.INCOMING -> Icons.Rounded.ArrowDownward
                    },
                    contentDescription = null,
                    tint = tint,
                    modifier = Modifier.size(20.dp),
                )
                Spacer(Modifier.width(10.dp))
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        item.title,
                        style = MaterialTheme.typography.bodyMedium,
                        fontWeight = FontWeight.Medium,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    val metaText = when (item.status) {
                        TransferStatus.COMPLETED -> "${formatByteSize(item.totalBytes)} • ${formatDurationMs(item.durationMs)}"
                        TransferStatus.FAILED -> item.errorMessage ?: "Failed"
                        TransferStatus.CANCELED -> "Canceled"
                        else -> "${(item.progress * 100).toInt()}% • ${formatByteSize(item.bytesTransferred)} / ${formatByteSize(item.totalBytes)}"
                    }
                    Text(
                        metaText,
                        style = MaterialTheme.typography.bodySmall,
                        color = if (item.status == TransferStatus.FAILED) SnapDanger else MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                if (item.status == TransferStatus.ACTIVE && onCancel != null) {
                    IconButton(onClick = onCancel) {
                        Icon(Icons.Rounded.Cancel, contentDescription = "Cancel", tint = SnapDanger)
                    }
                } else if (item.status == TransferStatus.COMPLETED) {
                    Icon(Icons.Rounded.CheckCircle, contentDescription = null, tint = SnapSuccess, modifier = Modifier.size(20.dp))
                } else if (item.status == TransferStatus.FAILED) {
                    if (onRetry != null) {
                        TextButton(onClick = onRetry) { Text("Retry") }
                    } else {
                        Icon(Icons.Rounded.ErrorOutline, contentDescription = null, tint = SnapDanger, modifier = Modifier.size(20.dp))
                    }
                }
            }
            if (item.status == TransferStatus.ACTIVE) {
                Spacer(Modifier.height(8.dp))
                LinearProgressIndicator(
                    progress = { item.progress.coerceIn(0f, 1f) },
                    modifier = Modifier.fillMaxWidth(),
                    color = SnapAccent,
                )
            }
        }
    }
}
