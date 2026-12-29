package com.snaplink.companion.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Laptop
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.snaplink.companion.BuildConfig
import com.snaplink.companion.core.AppPreferences
import com.snaplink.companion.core.DeviceNamePolicy
import com.snaplink.companion.core.PairedReceiver
import com.snaplink.companion.core.ThemeMode
import com.snaplink.companion.ui.SnapLinkUiState
import com.snaplink.companion.ui.theme.SnapAccent
import com.snaplink.companion.ui.theme.SnapDanger

@Composable
fun SettingsScreen(
    state: SnapLinkUiState,
    onPairNew: () -> Unit,
    onSelectDevice: (String) -> Unit,
    onRenameDevice: (String, String) -> Unit,
    onForgetDevice: (String) -> Unit,
    onUpdatePrefs: ((AppPreferences) -> AppPreferences) -> Unit,
    onPushClipboard: () -> Unit,
    onManualHostApply: (String) -> Unit,
) {
    var showAdvanced by remember { mutableStateOf(false) }
    var renameTarget by remember { mutableStateOf<PairedReceiver?>(null) }
    var renameDraft by remember { mutableStateOf("") }
    var manualUrl by remember(state.activeReceiver?.baseUrl) { mutableStateOf(state.activeReceiver?.baseUrl.orEmpty()) }

    LazyColumn(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Spacer(Modifier.height(6.dp))
            Text("Settings", style = MaterialTheme.typography.headlineSmall)
        }

        // Paired Devices
        item {
            SettingsCard(title = "Paired Laptops") {
                if (state.pairedReceivers.isEmpty()) {
                    Text(
                        "No laptops paired yet.",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                } else {
                    state.pairedReceivers.forEach { rec ->
                        val active = rec.id == state.activeReceiver?.id
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable { onSelectDevice(rec.id) }
                                .padding(vertical = 6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Icon(Icons.Rounded.Laptop, contentDescription = null, tint = if (active) SnapAccent else MaterialTheme.colorScheme.onSurfaceVariant)
                            Spacer(Modifier.width(12.dp))
                            Column(modifier = Modifier.weight(1f)) {
                                Text(rec.serverName, fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal)
                                Text(
                                    if (active) "Active • ${rec.deviceName}" else rec.deviceName,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            IconButton(onClick = {
                                renameTarget = rec
                                renameDraft = rec.deviceName
                            }) {
                                Icon(Icons.Rounded.Edit, contentDescription = "Rename device")
                            }
                            IconButton(onClick = { onForgetDevice(rec.id) }) {
                                Icon(Icons.Rounded.DeleteOutline, contentDescription = "Forget", tint = SnapDanger)
                            }
                        }
                    }
                }
                Spacer(Modifier.height(8.dp))
                Button(
                    onClick = onPairNew,
                    modifier = Modifier.fillMaxWidth(),
                    colors = ButtonDefaults.buttonColors(containerColor = SnapAccent),
                ) {
                    Icon(Icons.Rounded.QrCodeScanner, contentDescription = null)
                    Spacer(Modifier.width(8.dp))
                    Text("Connect New Laptop")
                }
            }
        }

        // Connection & Clipboard
        item {
            SettingsCard(title = "Connection & Clipboard") {
                ToggleRow(
                    title = "Auto-reconnect",
                    subtitle = "Automatically reconnect when switching Wi-Fi or hotspot",
                    checked = state.preferences.autoReconnect,
                    onCheckedChange = { v -> onUpdatePrefs { it.copy(autoReconnect = v) } },
                )
                ToggleRow(
                    title = "Auto-copy incoming text",
                    subtitle = "Copy plain text & links received from laptop automatically when app is open",
                    checked = state.preferences.autoCopyIncomingText,
                    onCheckedChange = { v -> onUpdatePrefs { it.copy(autoCopyIncomingText = v) } },
                )
                ToggleRow(
                    title = "Foreground clipboard sync",
                    subtitle = "Opt-in sync while SnapLink is open (respects Android privacy limits)",
                    checked = state.preferences.clipboardSyncEnabled,
                    onCheckedChange = { v -> onUpdatePrefs { it.copy(clipboardSyncEnabled = v) } },
                )
                TextButton(onClick = onPushClipboard) {
                    Text("Send current phone clipboard now")
                }
            }
        }

        // Transfer Preferences
        item {
            SettingsCard(title = "Transfers") {
                ToggleRow(
                    title = "Preserve original photo quality",
                    subtitle = "Avoid recompression when sending unedited photos",
                    checked = state.preferences.preserveOriginalPhotos,
                    onCheckedChange = { v -> onUpdatePrefs { it.copy(preserveOriginalPhotos = v) } },
                )
                ToggleRow(
                    title = "Return to camera after send",
                    subtitle = "Keep shooting seamlessly after uploading a photo",
                    checked = state.preferences.autoReturnToCamera,
                    onCheckedChange = { v -> onUpdatePrefs { it.copy(autoReturnToCamera = v) } },
                )
            }
        }

        // Theme
        item {
            SettingsCard(title = "Appearance") {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    ThemeMode.entries.forEach { mode ->
                        FilterChip(
                            selected = state.preferences.themeMode == mode,
                            onClick = { onUpdatePrefs { it.copy(themeMode = mode) } },
                            label = { Text(mode.label) },
                        )
                    }
                }
            }
        }

        // Security & About
        item {
            SettingsCard(title = "Security & Privacy") {
                Text(
                    "All local transfers use encrypted HTTPS pinned to your paired laptop. Credentials are stored with Android Keystore AES-256-GCM encryption. Document scanning, PDF creation, annotation, and OCR run entirely on-device.",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    "SnapLink Android v${BuildConfig.VERSION_NAME}",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }

        // Advanced Troubleshooting (collapsed by default so primary UI stays clean)
        item {
            Card(
                modifier = Modifier.fillMaxWidth(),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
                shape = RoundedCornerShape(16.dp),
            ) {
                Column(modifier = Modifier.padding(16.dp)) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { showAdvanced = !showAdvanced },
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text("Advanced Troubleshooting", style = MaterialTheme.typography.titleMedium)
                        Icon(if (showAdvanced) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, contentDescription = null)
                    }
                    if (showAdvanced) {
                        Spacer(Modifier.height(10.dp))
                        Text(
                            "Server: ${state.diagnostics.serverBaseUrl.ifBlank { "—" }}\n" +
                                "Status: ${state.diagnostics.lastAuthMessage.ifBlank { "—" }}\n" +
                                "Last latency: ${state.diagnostics.lastLatencyMs?.let { "$it ms" } ?: "—"}\n" +
                                "Pinned CA: ${state.diagnostics.caFingerprintFormatted.ifBlank { "—" }}",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Spacer(Modifier.height(10.dp))
                        OutlinedTextField(
                            value = manualUrl,
                            onValueChange = { manualUrl = it },
                            label = { Text("Manual HTTPS receiver URL") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Spacer(Modifier.height(6.dp))
                        TextButton(onClick = { onManualHostApply(manualUrl) }) {
                            Text("Reconnect using URL")
                        }
                    }
                }
            }
        }

        item { Spacer(Modifier.height(16.dp)) }
    }

    renameTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { renameTarget = null },
            title = { Text("Rename This Device") },
            text = {
                OutlinedTextField(
                    value = renameDraft,
                    onValueChange = { if (it.length <= DeviceNamePolicy.MAX_LENGTH) renameDraft = it },
                    label = { Text("Friendly name for ${target.serverName}") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            },
            confirmButton = {
                Button(onClick = {
                    onRenameDevice(target.id, DeviceNamePolicy.normalize(renameDraft))
                    renameTarget = null
                }) { Text("Save") }
            },
            dismissButton = {
                TextButton(onClick = { renameTarget = null }) { Text("Cancel") }
            },
        )
    }
}

@Composable
private fun SettingsCard(title: String, content: @Composable () -> Unit) {
    Card(
        modifier = Modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outline),
        shape = RoundedCornerShape(16.dp),
    ) {
        Column(modifier = Modifier.padding(16.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            Spacer(Modifier.height(8.dp))
            content()
        }
    }
}

@Composable
private fun ToggleRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium)
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.width(10.dp))
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
