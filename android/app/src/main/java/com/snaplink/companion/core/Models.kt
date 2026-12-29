package com.snaplink.companion.core

import java.net.URI
import java.net.URLDecoder
import java.nio.charset.StandardCharsets

enum class ThemeMode(val label: String) {
    DARK("Dark"),
    SYSTEM("System"),
    LIGHT("Light"),
}

enum class ConnectionStatus {
    DISCONNECTED,
    CONNECTING,
    CONNECTED,
    OFFLINE,
    AUTH_ERROR,
    CERT_CHANGED,
}

enum class TransferDirection {
    OUTGOING,
    INCOMING,
}

enum class TransferStatus {
    QUEUED,
    ACTIVE,
    COMPLETED,
    FAILED,
    CANCELED,
}

data class QrPairingPayload(
    val baseUrl: String,
    val host: String,
    val port: Int,
    val token: String,
    val protocolVersion: String,
    val serverName: String,
    val serverId: String,
    val caFingerprintHex: String?,
    val leafFingerprintHex: String?,
) {
    companion object {
        fun parse(raw: String): QrPairingPayload? {
            val trimmed = raw.trim()
            if (!trimmed.startsWith("https://", ignoreCase = true)) return null
            return try {
                val uri = URI(trimmed)
                val host = uri.host ?: return null
                val port = if (uri.port > 0) uri.port else 443
                val rawQuery = uri.rawQuery ?: return null
                val params = mutableMapOf<String, String>()
                for (pair in rawQuery.split("&")) {
                    val idx = pair.indexOf('=')
                    if (idx <= 0) continue
                    val key = URLDecoder.decode(pair.substring(0, idx), StandardCharsets.UTF_8.name())
                    val value = URLDecoder.decode(pair.substring(idx + 1), StandardCharsets.UTF_8.name())
                    params[key] = value
                }
                val token = params["token"]?.takeIf { it.length >= 8 } ?: return null
                val fp = params["fp"]?.lowercase()?.replace(":", "")?.takeIf { it.length == 64 && it.all(::isHexChar) }
                val lfp = params["lfp"]?.lowercase()?.replace(":", "")?.takeIf { it.length == 64 && it.all(::isHexChar) }
                val baseUrl = "https://$host:$port"
                QrPairingPayload(
                    baseUrl = baseUrl,
                    host = host,
                    port = port,
                    token = token,
                    protocolVersion = params["v"] ?: "1",
                    serverName = params["name"]?.takeIf { it.isNotBlank() } ?: host,
                    serverId = params["id"]?.takeIf { it.isNotBlank() } ?: "",
                    caFingerprintHex = fp,
                    leafFingerprintHex = lfp,
                )
            } catch (_: Exception) {
                null
            }
        }

        private fun isHexChar(c: Char): Boolean =
            c in '0'..'9' || c in 'a'..'f' || c in 'A'..'F'
    }
}

data class PairedReceiver(
    val id: String,
    val serverName: String,
    val serverHost: String,
    val baseUrl: String,
    val deviceId: String,
    val deviceName: String,
    val caPem: String,
    val caFingerprintHex: String,
    val lastConnectedMs: Long,
    val mdnsInstanceId: String = "",
)

data class DiscoveredReceiver(
    val serviceName: String,
    val host: String,
    val port: Int,
    val isHttps: Boolean,
    val instanceId: String,
    val pairedReceiverId: String? = null,
) {
    val baseUrl: String get() = "${if (isHttps) "https" else "http"}://$host:$port"
}

data class TransferItem(
    val id: String,
    val title: String,
    val kind: String,
    val direction: TransferDirection,
    val status: TransferStatus,
    val progress: Float = 0f,
    val bytesTransferred: Long = 0L,
    val totalBytes: Long = 0L,
    val durationMs: Long? = null,
    val errorMessage: String? = null,
    val savedPath: String? = null,
    val batchId: String? = null,
    val createdAtMs: Long = System.currentTimeMillis(),
    val mimeType: String? = null,
)

data class InboxOffer(
    val offerId: String,
    val filename: String,
    val kind: String,
    val mimeType: String,
    val fileSize: Long,
    val sha256: String?,
    val createdAt: String,
    val status: String,
    val textContent: String? = null,
    val transferId: String = "",
)

data class ReceivedTextAlert(
    val offerId: String,
    val title: String,
    val text: String,
    val isUrl: Boolean,
    val clipboardCopied: Boolean = false,
    val clipboardPending: Boolean = false,
    val receivedAtMs: Long = System.currentTimeMillis(),
)

object DeviceNamePolicy {
    const val DEFAULT_NAME = "User"
    const val MAX_LENGTH = 48

    fun normalize(raw: String?): String {
        val cleaned = raw?.trim()?.replace(Regex("\\s+"), " ").orEmpty()
        if (cleaned.isEmpty()) return DEFAULT_NAME
        return cleaned.take(MAX_LENGTH).trim().ifEmpty { DEFAULT_NAME }
    }
}

data class HistoryEntry(
    val transferId: String,
    val direction: String,
    val kind: String,
    val filename: String,
    val mimeType: String,
    val fileSize: Long,
    val status: String,
    val createdAt: String,
    val durationMs: Double,
    val textPreview: String?,
    val savedPath: String?,
)

data class AppPreferences(
    val themeMode: ThemeMode = ThemeMode.DARK,
    val autoReconnect: Boolean = true,
    val autoCopyIncomingText: Boolean = true,
    val clipboardSyncEnabled: Boolean = false,
    val preserveOriginalPhotos: Boolean = true,
    val autoReturnToCamera: Boolean = true,
    val activeReceiverId: String? = null,
)

data class DiagnosticsSnapshot(
    val serverBaseUrl: String = "",
    val protocolVersion: String = "2.0",
    val caFingerprintFormatted: String = "",
    val lastAuthMessage: String = "",
    val lastLatencyMs: Long? = null,
)

fun formatByteSize(bytes: Long): String {
    if (bytes < 1024) return "$bytes B"
    val kb = bytes / 1024.0
    if (kb < 1024) return "%.1f KB".format(kb)
    val mb = kb / 1024.0
    if (mb < 1024) return "%.1f MB".format(mb)
    return "%.2f GB".format(mb / 1024.0)
}

fun formatDurationMs(ms: Long?): String {
    if (ms == null) return "—"
    if (ms < 1000) return "${ms} ms"
    return "%.2f s".format(ms / 1000.0)
}
