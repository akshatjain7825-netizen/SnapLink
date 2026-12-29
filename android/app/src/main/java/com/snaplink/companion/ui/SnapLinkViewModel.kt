package com.snaplink.companion.ui

import android.app.Application
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentResolver
import android.content.Context
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import androidx.core.content.FileProvider
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.snaplink.companion.core.AppPreferences
import com.snaplink.companion.core.ConnectionStatus
import com.snaplink.companion.core.DeviceNamePolicy
import com.snaplink.companion.core.DiagnosticsSnapshot
import com.snaplink.companion.core.DiscoveredReceiver
import com.snaplink.companion.core.HistoryEntry
import com.snaplink.companion.core.InboxOffer
import com.snaplink.companion.core.PairedReceiver
import com.snaplink.companion.core.QrPairingPayload
import com.snaplink.companion.core.ReceivedTextAlert
import com.snaplink.companion.core.ThemeMode
import com.snaplink.companion.core.TransferDirection
import com.snaplink.companion.core.TransferItem
import com.snaplink.companion.core.TransferStatus
import com.snaplink.companion.discovery.ReceiverDiscovery
import com.snaplink.companion.network.SnapLinkApiClient
import com.snaplink.companion.security.SecureStore
import com.snaplink.companion.security.TlsPinning
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

data class SnapLinkUiState(
    val preferences: AppPreferences = AppPreferences(),
    val pairedReceivers: List<PairedReceiver> = emptyList(),
    val activeReceiver: PairedReceiver? = null,
    val discoveredReceivers: List<DiscoveredReceiver> = emptyList(),
    val connectionStatus: ConnectionStatus = ConnectionStatus.DISCONNECTED,
    val connectionMessage: String = "Not connected",
    val transfers: List<TransferItem> = emptyList(),
    val inboxOffers: List<InboxOffer> = emptyList(),
    val history: List<HistoryEntry> = emptyList(),
    val historyQuery: String = "",
    val historyKindFilter: String = "all",
    val historyDirectionFilter: String = "all",
    val isPairing: Boolean = false,
    val pairingError: String? = null,
    val lastClipboardEventId: String? = null,
    val receivedTextAlert: ReceivedTextAlert? = null,
    val statusBanner: String? = null,
    val diagnostics: DiagnosticsSnapshot = DiagnosticsSnapshot(),
)

class SnapLinkViewModel(application: Application) : AndroidViewModel(application) {
    private val appContext = application.applicationContext
    private val secureStore = SecureStore(appContext)
    val apiClient = SnapLinkApiClient()
    private val cancelFlags = ConcurrentHashMap<String, Boolean>()
    private val retryFiles = ConcurrentHashMap<String, Triple<File, String, String>>()
    private val autoAcceptedTextIds = ConcurrentHashMap.newKeySet<String>()
    private var isForeground: Boolean = true
    private var pendingClipboardText: Pair<String, Long>? = null
    private var clipboardSyncJob: Job? = null
    private var lastClipboardTextHash: Int? = null
    private var inboxRefreshJob: Job? = null

    private val _uiState = MutableStateFlow(SnapLinkUiState())
    val uiState: StateFlow<SnapLinkUiState> = _uiState.asStateFlow()

    private val discovery = ReceiverDiscovery(appContext) {
        if (_uiState.value.preferences.autoReconnect) {
            viewModelScope.launch {
                delay(800)
                attemptAutoReconnect()
            }
        }
    }

    init {
        val prefs = secureStore.loadPreferences()
        val receivers = secureStore.listReceivers()
        val active = receivers.firstOrNull { it.id == prefs.activeReceiverId } ?: receivers.firstOrNull()
        _uiState.update {
            it.copy(
                preferences = prefs.copy(activeReceiverId = active?.id),
                pairedReceivers = receivers,
                activeReceiver = active,
                diagnostics = DiagnosticsSnapshot(
                    serverBaseUrl = active?.baseUrl.orEmpty(),
                    caFingerprintFormatted = active?.caFingerprintHex?.let(TlsPinning::formatFingerprint).orEmpty(),
                ),
            )
        }
        viewModelScope.launch {
            discovery.receivers.collect { found ->
                val paired = _uiState.value.pairedReceivers
                val annotated = found.map { d ->
                    val match = paired.firstOrNull { p ->
                        (d.instanceId.isNotBlank() && d.instanceId == p.mdnsInstanceId) ||
                            p.serverHost.equals(d.host, ignoreCase = true) ||
                            p.serverName.equals(d.serviceName, ignoreCase = true)
                    }
                    d.copy(pairedReceiverId = match?.id)
                }
                _uiState.update { it.copy(discoveredReceivers = annotated) }
                // Handle DHCP/hotspot IP change for already-paired laptop automatically
                val activeRec = _uiState.value.activeReceiver
                if (activeRec != null && _uiState.value.connectionStatus != ConnectionStatus.CONNECTED) {
                    val moved = annotated.firstOrNull {
                        it.pairedReceiverId == activeRec.id && it.isHttps && it.baseUrl != activeRec.baseUrl
                    }
                    if (moved != null && _uiState.value.preferences.autoReconnect) {
                        val updated = activeRec.copy(baseUrl = moved.baseUrl, serverHost = moved.host)
                        secureStore.upsertReceiver(updated)
                        _uiState.update {
                            it.copy(
                                activeReceiver = updated,
                                pairedReceivers = secureStore.listReceivers(),
                            )
                        }
                        verifyActiveConnection()
                    }
                }
            }
        }
        discovery.start()
        if (active != null && prefs.autoReconnect) {
            verifyActiveConnection()
        }
        startForegroundSyncLoop()
    }

    private fun startForegroundSyncLoop() {
        inboxRefreshJob?.cancel()
        inboxRefreshJob = viewModelScope.launch {
            while (true) {
                delay(8000)
                val state = _uiState.value
                if (state.connectionStatus == ConnectionStatus.CONNECTED) {
                    refreshInboxOffers()
                    if (state.preferences.clipboardSyncEnabled) {
                        pullRemoteClipboardIfNew()
                    }
                }
            }
        }
    }

    fun onForegroundResumed() {
        isForeground = true
        discovery.refresh()
        if (_uiState.value.preferences.autoReconnect && _uiState.value.activeReceiver != null) {
            verifyActiveConnection()
        }
        // Apply any unexpired pending incoming text if automatic copying is enabled
        val pending = pendingClipboardText
        if (pending != null && _uiState.value.preferences.autoCopyIncomingText) {
            val (text, ts) = pending
            if (System.currentTimeMillis() - ts <= 10 * 60 * 1000L && text.hashCode() != lastClipboardTextHash) {
                val copied = tryCopyToAndroidClipboard(text, label = "SnapLink")
                if (copied) {
                    pendingClipboardText = null
                    _uiState.update { st ->
                        st.copy(
                            receivedTextAlert = st.receivedTextAlert?.takeIf { it.text == text }?.copy(
                                clipboardCopied = true,
                                clipboardPending = false,
                            ) ?: st.receivedTextAlert,
                        )
                    }
                }
            } else {
                pendingClipboardText = null
            }
        }
    }

    fun onBackgroundPaused() {
        isForeground = false
    }

    fun clearBanner() {
        _uiState.update { it.copy(statusBanner = null, pairingError = null) }
    }

    fun showBanner(message: String) {
        _uiState.update { it.copy(statusBanner = message) }
    }

    fun dismissReceivedTextAlert() {
        _uiState.update { it.copy(receivedTextAlert = null) }
    }

    fun pairFromScannedQr(rawQr: String, deviceName: String? = null, onSuccess: () -> Unit = {}) {
        if (_uiState.value.isPairing) return
        val parsed = QrPairingPayload.parse(rawQr)
        if (parsed == null) {
            _uiState.update {
                it.copy(
                    pairingError = "Not a valid SnapLink HTTPS pairing QR code. Click 'New QR' on your laptop.",
                    isPairing = false,
                )
            }
            return
        }
        val cleanName = DeviceNamePolicy.normalize(deviceName)

        viewModelScope.launch {
            _uiState.update {
                it.copy(
                    isPairing = true,
                    pairingError = null,
                    connectionStatus = ConnectionStatus.CONNECTING,
                    connectionMessage = "Approve on ${parsed.serverName}...",
                )
            }
            runCatching {
                apiClient.pairFromQr(parsed, cleanName)
            }.onSuccess { result ->
                secureStore.upsertReceiver(result.receiver)
                secureStore.saveCredential(result.receiver.id, result.rawCredential)
                val nextPrefs = _uiState.value.preferences.copy(activeReceiverId = result.receiver.id)
                secureStore.savePreferences(nextPrefs)
                _uiState.update {
                    it.copy(
                        isPairing = false,
                        preferences = nextPrefs,
                        pairedReceivers = secureStore.listReceivers(),
                        activeReceiver = result.receiver,
                        connectionStatus = ConnectionStatus.CONNECTED,
                        connectionMessage = "Connected to ${result.receiver.serverName}",
                        statusBanner = "Paired with ${result.receiver.serverName}",
                        diagnostics = DiagnosticsSnapshot(
                            serverBaseUrl = result.receiver.baseUrl,
                            caFingerprintFormatted = TlsPinning.formatFingerprint(result.receiver.caFingerprintHex),
                            lastAuthMessage = "Paired & verified",
                        ),
                    )
                }
                refreshHistory()
                refreshInboxOffers()
                onSuccess()
            }.onFailure { exc ->
                _uiState.update {
                    it.copy(
                        isPairing = false,
                        connectionStatus = ConnectionStatus.DISCONNECTED,
                        connectionMessage = "Pairing failed",
                        pairingError = exc.message ?: "Pairing failed.",
                    )
                }
            }
        }
    }

    fun selectReceiver(receiverId: String) {
        val target = _uiState.value.pairedReceivers.firstOrNull { it.id == receiverId } ?: return
        val nextPrefs = _uiState.value.preferences.copy(activeReceiverId = target.id)
        secureStore.savePreferences(nextPrefs)
        _uiState.update {
            it.copy(
                preferences = nextPrefs,
                activeReceiver = target,
                connectionStatus = ConnectionStatus.CONNECTING,
                connectionMessage = "Connecting to ${target.serverName}...",
            )
        }
        verifyActiveConnection()
    }

    fun renameReceiverDevice(receiverId: String, newRawName: String) {
        val target = _uiState.value.pairedReceivers.firstOrNull { it.id == receiverId } ?: return
        val cleanName = DeviceNamePolicy.normalize(newRawName)
        val updated = target.copy(deviceName = cleanName)
        secureStore.upsertReceiver(updated)
        _uiState.update {
            it.copy(
                pairedReceivers = secureStore.listReceivers(),
                activeReceiver = if (it.activeReceiver?.id == receiverId) updated else it.activeReceiver,
                statusBanner = "Device renamed to '$cleanName'",
            )
        }
        val cred = secureStore.loadCredential(receiverId) ?: return
        viewModelScope.launch {
            apiClient.renameSelf(updated, cred, cleanName)
        }
    }

    fun forgetReceiver(receiverId: String) {
        secureStore.removeReceiver(receiverId)
        val remaining = secureStore.listReceivers()
        val prefs = secureStore.loadPreferences()
        val nextActive = remaining.firstOrNull { it.id == prefs.activeReceiverId } ?: remaining.firstOrNull()
        _uiState.update {
            it.copy(
                pairedReceivers = remaining,
                activeReceiver = nextActive,
                preferences = prefs,
                connectionStatus = if (nextActive == null) ConnectionStatus.DISCONNECTED else ConnectionStatus.CONNECTING,
                connectionMessage = if (nextActive == null) "Not connected" else "Switching to ${nextActive.serverName}...",
                statusBanner = "Device removed",
            )
        }
        if (nextActive != null) verifyActiveConnection()
    }

    fun attemptAutoReconnect() {
        val rec = _uiState.value.activeReceiver ?: return
        if (_uiState.value.connectionStatus == ConnectionStatus.CONNECTING) return
        verifyActiveConnection()
    }

    fun verifyActiveConnection() {
        val rec = _uiState.value.activeReceiver ?: run {
            _uiState.update { it.copy(connectionStatus = ConnectionStatus.DISCONNECTED, connectionMessage = "Not connected") }
            return
        }
        val cred = secureStore.loadCredential(rec.id) ?: run {
            _uiState.update {
                it.copy(
                    connectionStatus = ConnectionStatus.AUTH_ERROR,
                    connectionMessage = "Re-pair required",
                    diagnostics = it.diagnostics.copy(lastAuthMessage = "Credential missing — please re-pair."),
                )
            }
            return
        }
        viewModelScope.launch {
            _uiState.update { it.copy(connectionStatus = ConnectionStatus.CONNECTING, connectionMessage = "Connecting to ${rec.serverName}...") }
            val res = apiClient.verifyAuthStatus(rec, cred)
            when {
                res.certChanged -> _uiState.update {
                    it.copy(
                        connectionStatus = ConnectionStatus.CERT_CHANGED,
                        connectionMessage = "Security check required — certificate changed",
                        diagnostics = DiagnosticsSnapshot(
                            serverBaseUrl = rec.baseUrl,
                            caFingerprintFormatted = TlsPinning.formatFingerprint(rec.caFingerprintHex),
                            lastAuthMessage = res.errorMessage ?: "Certificate mismatch",
                        ),
                    )
                }
                res.authenticated -> {
                    val updated = rec.copy(lastConnectedMs = System.currentTimeMillis())
                    secureStore.upsertReceiver(updated)
                    _uiState.update {
                        it.copy(
                            activeReceiver = updated,
                            pairedReceivers = secureStore.listReceivers(),
                            connectionStatus = ConnectionStatus.CONNECTED,
                            connectionMessage = "Connected to ${updated.serverName}",
                            diagnostics = DiagnosticsSnapshot(
                                serverBaseUrl = updated.baseUrl,
                                caFingerprintFormatted = TlsPinning.formatFingerprint(updated.caFingerprintHex),
                                lastAuthMessage = "Authenticated",
                                lastLatencyMs = res.latencyMs,
                            ),
                        )
                    }
                    refreshHistory()
                    refreshInboxOffers()
                }
                res.errorMessage?.startsWith("HTTP") == true -> _uiState.update {
                    it.copy(
                        connectionStatus = ConnectionStatus.AUTH_ERROR,
                        connectionMessage = "Device access revoked — re-pair needed",
                        diagnostics = it.diagnostics.copy(lastAuthMessage = res.errorMessage.orEmpty()),
                    )
                }
                else -> _uiState.update {
                    it.copy(
                        connectionStatus = ConnectionStatus.OFFLINE,
                        connectionMessage = "${rec.serverName} unreachable on local network",
                        diagnostics = it.diagnostics.copy(
                            serverBaseUrl = rec.baseUrl,
                            lastAuthMessage = res.errorMessage ?: "Offline",
                        ),
                    )
                }
            }
        }
    }

    fun updatePreferences(transform: (AppPreferences) -> AppPreferences) {
        val updated = transform(_uiState.value.preferences)
        secureStore.savePreferences(updated)
        _uiState.update { it.copy(preferences = updated) }
    }

    fun setThemeMode(mode: ThemeMode) = updatePreferences { it.copy(themeMode = mode) }

    fun sendManualHostCheck(url: String) {
        val rec = _uiState.value.activeReceiver ?: run {
            showBanner("Pair a laptop first via QR.")
            return
        }
        val cleaned = url.trim().trimEnd('/')
        if (!cleaned.startsWith("https://")) {
            showBanner("Manual address must use https://")
            return
        }
        val updated = rec.copy(baseUrl = cleaned)
        secureStore.upsertReceiver(updated)
        _uiState.update { it.copy(activeReceiver = updated, pairedReceivers = secureStore.listReceivers()) }
        verifyActiveConnection()
    }

    fun refreshDiscovery() {
        discovery.refresh()
        showBanner("Scanning local network...")
    }

    private suspend fun stageContentUri(
        uri: Uri,
        fallbackName: String,
        fallbackMime: String,
    ): Triple<File, String, String> = withContext(Dispatchers.IO) {
        val (rawName, _, detectedMime) = queryMeta(uri, fallbackName, fallbackMime)
        val mime = detectedMime.ifBlank { fallbackMime }
        val extFromMime = MimeTypeMap.getSingleton().getExtensionFromMimeType(mime)?.let { ".$it" }.orEmpty()
        val hasExt = rawName.contains('.') && rawName.substringAfterLast('.').length in 1..6
        val finalName = if (hasExt) rawName else rawName + extFromMime.ifEmpty { ".bin" }
        val safeDiskName = "stage_${UUID.randomUUID().toString().take(8)}_${finalName.replace(Regex("[^a-zA-Z0-9._-]"), "_")}"
        val dir = File(appContext.cacheDir, "staging").apply { mkdirs() }
        val stagedFile = File(dir, safeDiskName)
        appContext.contentResolver.openInputStream(uri)?.use { inp ->
            FileOutputStream(stagedFile).use { out ->
                inp.copyTo(out, bufferSize = 64 * 1024)
                out.flush()
            }
        } ?: error("Cannot read selected file from gallery or provider.")
        if (stagedFile.length() <= 0L) {
            stagedFile.delete()
            error("Selected file is empty or inaccessible.")
        }
        Triple(stagedFile, finalName, mime)
    }

    fun sendPhotoUri(uri: Uri, edited: Boolean = false, onDone: (Boolean, Long?) -> Unit = { _, _ -> }) {
        viewModelScope.launch {
            runCatching {
                stageContentUri(uri, "photo_${System.currentTimeMillis()}.jpg", "image/jpeg")
            }.onSuccess { (staged, name, mime) ->
                val stagedUri = FileProvider.getUriForFile(appContext, "${appContext.packageName}.fileprovider", staged)
                enqueueUriTransfer(
                    stagedUri, name, mime, staged.length(), kind = "image", edited = edited,
                    batchId = null, stagedFile = staged, deleteOnSuccess = true, onDone = onDone,
                )
            }.onFailure { exc ->
                showBanner("Could not read image: ${exc.message}")
                onDone(false, null)
            }
        }
    }

    fun sendLocalFile(file: File, mimeType: String, kind: String = "file", edited: Boolean = false, onDone: (Boolean, Long?) -> Unit = { _, _ -> }) {
        val uri = FileProvider.getUriForFile(appContext, "${appContext.packageName}.fileprovider", file)
        enqueueUriTransfer(
            uri, file.name, mimeType, file.length(), kind = kind, edited = edited,
            batchId = null, stagedFile = file, deleteOnSuccess = false, onDone = onDone,
        )
    }

    fun retryTransfer(transferId: String) {
        val saved = retryFiles[transferId] ?: run {
            showBanner("Original temporary file is no longer available.")
            return
        }
        val (file, name, mime) = saved
        if (!file.exists()) {
            retryFiles.remove(transferId)
            showBanner("Temporary file missing — please re-select.")
            return
        }
        val kind = if (mime.startsWith("image/")) "image" else "file"
        val uri = FileProvider.getUriForFile(appContext, "${appContext.packageName}.fileprovider", file)
        _uiState.update { st -> st.copy(transfers = st.transfers.filterNot { it.id == transferId }) }
        retryFiles.remove(transferId)
        enqueueUriTransfer(uri, name, mime, file.length(), kind = kind, edited = false, batchId = null, stagedFile = file, deleteOnSuccess = false)
    }

    fun sendMultipleUris(uris: List<Uri>, kind: String = "file") {
        if (uris.isEmpty()) return
        val rec = _uiState.value.activeReceiver
        val cred = rec?.let { secureStore.loadCredential(it.id) }
        if (rec == null || cred == null) {
            showBanner("Connect to a paired laptop first.")
            return
        }
        viewModelScope.launch {
            val fallbackName = if (kind == "image") "gallery_photo" else "shared_file"
            val fallbackMime = if (kind == "image") "image/jpeg" else "application/octet-stream"
            val stagedList = mutableListOf<Triple<File, String, String>>()
            for (uri in uris) {
                runCatching { stageContentUri(uri, "${fallbackName}_${System.currentTimeMillis()}", fallbackMime) }
                    .onSuccess { stagedList.add(it) }
                    .onFailure { exc -> showBanner("Skipped unreadable item: ${exc.message}") }
            }
            if (stagedList.isEmpty()) return@launch

            val batchId = if (stagedList.size > 1) UUID.randomUUID().toString() else null
            if (batchId != null) {
                runCatching {
                    apiClient.createBatch(
                        rec, cred, batchId, stagedList.size,
                        stagedList.sumOf { it.first.length() },
                        mode = if (kind == "image") "gallery" else "files",
                    )
                }
            }
            val doneSignals = stagedList.map { (file, name, mime) ->
                val done = CompletableDeferred<Boolean>()
                val stagedUri = FileProvider.getUriForFile(appContext, "${appContext.packageName}.fileprovider", file)
                enqueueUriTransfer(
                    stagedUri, name, mime, file.length(), kind = kind, edited = false,
                    batchId = batchId, stagedFile = file, deleteOnSuccess = true,
                ) { ok, _ -> done.complete(ok) }
                done
            }
            if (batchId != null) {
                doneSignals.awaitAll()
                runCatching { apiClient.completeBatch(rec, cred, batchId) }
            }
        }
    }

    private fun enqueueUriTransfer(
        uri: Uri,
        filename: String,
        mimeType: String,
        totalBytes: Long,
        kind: String,
        edited: Boolean,
        batchId: String?,
        stagedFile: File? = null,
        deleteOnSuccess: Boolean = false,
        onDone: (Boolean, Long?) -> Unit = { _, _ -> },
    ) {
        val rec = _uiState.value.activeReceiver
        val cred = rec?.let { secureStore.loadCredential(it.id) }
        if (rec == null || cred == null) {
            showBanner("Connect to a paired laptop before sending.")
            onDone(false, null)
            return
        }
        val transferId = UUID.randomUUID().toString()
        val item = TransferItem(
            id = transferId,
            title = filename,
            kind = kind,
            direction = TransferDirection.OUTGOING,
            status = TransferStatus.ACTIVE,
            totalBytes = totalBytes.coerceAtLeast(0L),
            batchId = batchId,
            mimeType = mimeType,
        )
        cancelFlags[transferId] = false
        if (stagedFile != null) {
            retryFiles[transferId] = Triple(stagedFile, filename, mimeType)
        }
        _uiState.update { it.copy(transfers = listOf(item) + it.transfers) }

        viewModelScope.launch {
            runCatching {
                val progressCb: (Long, Long) -> Unit = { sent, total ->
                    val frac = if (total > 0) (sent.toFloat() / total.toFloat()).coerceIn(0f, 1f) else 0f
                    updateTransfer(transferId) {
                        it.copy(bytesTransferred = sent, totalBytes = total, progress = frac)
                    }
                }
                if (kind == "image" && totalBytes < SnapLinkApiClient.RESUMABLE_THRESHOLD_BYTES) {
                    apiClient.sendImageStreaming(
                        appContext.contentResolver, rec, cred, uri, filename, mimeType, totalBytes,
                        edited = edited, transferId = transferId, batchId = batchId, onProgress = progressCb,
                    )
                } else {
                    apiClient.sendFileOrResumable(
                        appContext.contentResolver, rec, cred, uri, filename, mimeType, totalBytes,
                        kind = kind, transferId = transferId, batchId = batchId,
                        isCancelled = { cancelFlags[transferId] == true }, onProgress = progressCb,
                    )
                }
            }.onSuccess { res ->
                cancelFlags.remove(transferId)
                retryFiles.remove(transferId)
                if (deleteOnSuccess && stagedFile != null) {
                    runCatching { stagedFile.delete() }
                }
                updateTransfer(transferId) {
                    it.copy(
                        status = TransferStatus.COMPLETED,
                        progress = 1f,
                        durationMs = res.durationMs,
                        title = res.savedFilename ?: filename,
                    )
                }
                val clipNote = if (kind == "image" && res.clipboardStatus == "failed") " (saved; clipboard skipped)" else ""
                showBanner("Sent $filename (${res.durationMs} ms)$clipNote")
                refreshHistory()
                onDone(true, res.durationMs)
            }.onFailure { exc ->
                val canceled = cancelFlags.remove(transferId) == true
                updateTransfer(transferId) {
                    it.copy(
                        status = if (canceled) TransferStatus.CANCELED else TransferStatus.FAILED,
                        errorMessage = exc.message ?: "Transfer failed",
                    )
                }
                showBanner(if (canceled) "Canceled $filename" else "Failed: ${exc.message}")
                onDone(false, null)
            }
        }
    }

    fun sendTextOrLink(text: String, copyToClipboard: Boolean = true, saveToFile: Boolean = false) {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return
        val rec = _uiState.value.activeReceiver
        val cred = rec?.let { secureStore.loadCredential(it.id) }
        if (rec == null || cred == null) {
            showBanner("Connect to a paired laptop first.")
            return
        }
        val kind = if (cleaned.startsWith("http://") || cleaned.startsWith("https://")) "url" else "text"
        val tid = UUID.randomUUID().toString()
        val item = TransferItem(
            id = tid,
            title = if (kind == "url") "Link" else cleaned.take(48),
            kind = kind,
            direction = TransferDirection.OUTGOING,
            status = TransferStatus.ACTIVE,
            totalBytes = cleaned.toByteArray().size.toLong(),
        )
        _uiState.update { it.copy(transfers = listOf(item) + it.transfers) }
        viewModelScope.launch {
            runCatching {
                apiClient.sendText(rec, cred, cleaned, kind = kind, copyToClipboard = copyToClipboard, saveToFile = saveToFile, transferId = tid)
            }.onSuccess { res ->
                updateTransfer(tid) { it.copy(status = TransferStatus.COMPLETED, progress = 1f, durationMs = res.durationMs) }
                showBanner(if (copyToClipboard) "Sent to laptop clipboard (${res.durationMs} ms)" else "Text sent")
                refreshHistory()
            }.onFailure { exc ->
                updateTransfer(tid) { it.copy(status = TransferStatus.FAILED, errorMessage = exc.message) }
                showBanner("Send failed: ${exc.message}")
            }
        }
    }

    fun cancelTransfer(id: String) {
        cancelFlags[id] = true
    }

    fun refreshInboxOffers() {
        val rec = _uiState.value.activeReceiver ?: return
        val cred = secureStore.loadCredential(rec.id) ?: return
        viewModelScope.launch {
            val pending = runCatching { apiClient.listInboxOffers(rec, cred) }
                .getOrDefault(emptyList())
                .filter { it.status == "pending" }

            // Automatically accept authenticated plain-text/link offers (max 256 KiB),
            // while preserving explicit acceptance for all files/images/videos/audio/PDFs.
            val textOffers = pending.filter {
                (it.kind == "text" || it.kind == "url") &&
                    it.fileSize in 0..(256L * 1024L) &&
                    !it.textContent.isNullOrEmpty()
            }
            val fileOffers = pending.filterNot { it.kind == "text" || it.kind == "url" }
            _uiState.update { it.copy(inboxOffers = fileOffers) }

            for (offer in textOffers) {
                if (!autoAcceptedTextIds.add(offer.offerId)) continue
                val textBody = offer.textContent ?: continue
                val isUrl = offer.kind == "url" || textBody.startsWith("http://") || textBody.startsWith("https://")
                val tid = "in-txt-${offer.offerId}"
                val item = TransferItem(
                    id = tid,
                    title = textBody.take(64),
                    kind = if (isUrl) "url" else "text",
                    direction = TransferDirection.INCOMING,
                    status = TransferStatus.COMPLETED,
                    progress = 1f,
                    bytesTransferred = offer.fileSize,
                    totalBytes = offer.fileSize,
                    durationMs = 0L,
                )
                val wantAutoCopy = _uiState.value.preferences.autoCopyIncomingText || _uiState.value.preferences.clipboardSyncEnabled
                var copiedNow = false
                var pendingNow = false
                if (wantAutoCopy) {
                    if (isForeground) {
                        copiedNow = tryCopyToAndroidClipboard(textBody, label = "SnapLink")
                        if (!copiedNow) {
                            pendingClipboardText = textBody to System.currentTimeMillis()
                            pendingNow = true
                        }
                    } else {
                        pendingClipboardText = textBody to System.currentTimeMillis()
                        pendingNow = true
                    }
                }
                _uiState.update { st ->
                    st.copy(
                        transfers = listOf(item) + st.transfers.filterNot { t -> t.id == tid },
                        receivedTextAlert = ReceivedTextAlert(
                            offerId = offer.offerId,
                            title = if (isUrl) "Link received" else "Text received",
                            text = textBody,
                            isUrl = isUrl,
                            clipboardCopied = copiedNow,
                            clipboardPending = pendingNow,
                        ),
                        statusBanner = when {
                            copiedNow -> if (isUrl) "Link received & copied to clipboard" else "Text received & copied to clipboard"
                            pendingNow -> "Text received (clipboard copy pending)"
                            else -> "Text received"
                        },
                    )
                }
                runCatching { apiClient.ackOffer(rec, cred, offer.offerId, "acknowledged") }
                refreshHistory()
            }
        }
    }

    fun acceptAllFileOffers() {
        val snapshot = _uiState.value.inboxOffers.toList()
        snapshot.forEach { acceptInboxOffer(it) }
    }

    fun declineAllFileOffers() {
        val snapshot = _uiState.value.inboxOffers.toList()
        snapshot.forEach { declineInboxOffer(it) }
    }

    fun acceptInboxOffer(offer: InboxOffer) {
        val rec = _uiState.value.activeReceiver ?: return
        val cred = secureStore.loadCredential(rec.id) ?: return
        val tid = "in-${offer.offerId}"
        val item = TransferItem(
            id = tid,
            title = offer.filename,
            kind = offer.kind,
            direction = TransferDirection.INCOMING,
            status = TransferStatus.ACTIVE,
            totalBytes = offer.fileSize,
            mimeType = offer.mimeType,
        )
        _uiState.update { it.copy(transfers = listOf(item) + it.transfers) }
        viewModelScope.launch {
            val start = System.currentTimeMillis()
            val outDir = File(appContext.filesDir, "received").apply { mkdirs() }
            val outFile = File(outDir, offer.filename.replace(Regex("[^a-zA-Z0-9._-]"), "_"))
            runCatching {
                FileOutputStream(outFile).use { fos ->
                    apiClient.downloadOffer(rec, cred, offer, fos) { got, total ->
                        val frac = if (total > 0) (got.toFloat() / total).coerceIn(0f, 1f) else 0f
                        updateTransfer(tid) { it.copy(bytesTransferred = got, totalBytes = total, progress = frac) }
                    }
                }
                apiClient.ackOffer(rec, cred, offer.offerId, "downloaded")
            }.onSuccess {
                val dur = System.currentTimeMillis() - start
                updateTransfer(tid) { it.copy(status = TransferStatus.COMPLETED, progress = 1f, durationMs = dur, savedPath = outFile.absolutePath) }
                refreshInboxOffers()
                showBanner("Received ${offer.filename} ($dur ms)")
            }.onFailure { exc ->
                updateTransfer(tid) { it.copy(status = TransferStatus.FAILED, errorMessage = exc.message) }
                showBanner("Receive failed: ${exc.message}")
            }
        }
    }

    fun declineInboxOffer(offer: InboxOffer) {
        val rec = _uiState.value.activeReceiver ?: return
        val cred = secureStore.loadCredential(rec.id) ?: return
        viewModelScope.launch {
            runCatching { apiClient.ackOffer(rec, cred, offer.offerId, "declined") }
            refreshInboxOffers()
        }
    }

    fun refreshHistory(query: String = _uiState.value.historyQuery, kind: String = _uiState.value.historyKindFilter, direction: String = _uiState.value.historyDirectionFilter) {
        _uiState.update { it.copy(historyQuery = query, historyKindFilter = kind, historyDirectionFilter = direction) }
        val rec = _uiState.value.activeReceiver ?: return
        val cred = secureStore.loadCredential(rec.id) ?: return
        viewModelScope.launch {
            val items = runCatching { apiClient.listHistory(rec, cred, query, kind, direction) }.getOrDefault(emptyList())
            _uiState.update { it.copy(history = items) }
        }
    }

    fun deleteHistoryEntry(transferId: String) {
        val rec = _uiState.value.activeReceiver ?: return
        val cred = secureStore.loadCredential(rec.id) ?: return
        viewModelScope.launch {
            if (apiClient.deleteHistoryItem(rec, cred, transferId)) {
                _uiState.update { it.copy(history = it.history.filterNot { h -> h.transferId == transferId }) }
                showBanner("Removed from history")
            }
        }
    }

    fun tryCopyToAndroidClipboard(text: String, label: String = "SnapLink"): Boolean {
        return runCatching {
            val cm = appContext.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            cm.setPrimaryClip(ClipData.newPlainText(label, text))
            lastClipboardTextHash = text.hashCode()
            true
        }.getOrDefault(false)
    }

    fun copyToAndroidClipboard(text: String, label: String = "SnapLink") {
        val ok = tryCopyToAndroidClipboard(text, label)
        showBanner(if (ok) "Copied to clipboard" else "Unable to access clipboard right now")
    }

    fun readAndroidClipboardText(): String? {
        val cm = appContext.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        return cm.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(appContext)?.toString()
    }

    fun pushCurrentClipboardToLaptop() {
        val text = readAndroidClipboardText()?.takeIf { it.isNotBlank() } ?: run {
            showBanner("Clipboard is empty")
            return
        }
        val rec = _uiState.value.activeReceiver ?: return
        val cred = secureStore.loadCredential(rec.id) ?: return
        lastClipboardTextHash = text.hashCode()
        viewModelScope.launch {
            val ok = runCatching { apiClient.pushClipboard(rec, cred, text, UUID.randomUUID().toString()) }.getOrDefault(false)
            showBanner(if (ok) "Clipboard pushed to ${rec.serverName}" else "Clipboard sync unavailable")
        }
    }

    private suspend fun pullRemoteClipboardIfNew() {
        val rec = _uiState.value.activeReceiver ?: return
        val cred = secureStore.loadCredential(rec.id) ?: return
        val (eventId, text) = apiClient.getLatestClipboard(rec, cred) ?: return
        if (eventId == _uiState.value.lastClipboardEventId || text.hashCode() == lastClipboardTextHash) return
        _uiState.update { it.copy(lastClipboardEventId = eventId) }
        copyToAndroidClipboard(text, label = "SnapLink Sync")
    }

    private fun updateTransfer(id: String, transform: (TransferItem) -> TransferItem) {
        _uiState.update { st ->
            st.copy(transfers = st.transfers.map { if (it.id == id) transform(it) else it })
        }
    }

    private fun queryMeta(uri: Uri, fallbackName: String, fallbackMime: String): Triple<String, Long, String> {
        val resolver: ContentResolver = appContext.contentResolver
        var name = fallbackName
        var size = -1L
        resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (c.moveToFirst()) {
                val nIdx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                val sIdx = c.getColumnIndex(OpenableColumns.SIZE)
                if (nIdx >= 0 && !c.isNull(nIdx)) name = c.getString(nIdx)
                if (sIdx >= 0 && !c.isNull(sIdx)) size = c.getLong(sIdx)
            }
        }
        val mime = resolver.getType(uri) ?: fallbackMime
        return Triple(name, size, mime)
    }

    override fun onCleared() {
        super.onCleared()
        discovery.stop()
        inboxRefreshJob?.cancel()
        clipboardSyncJob?.cancel()
    }
}
