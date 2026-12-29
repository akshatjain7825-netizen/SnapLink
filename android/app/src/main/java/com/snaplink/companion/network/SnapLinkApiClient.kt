package com.snaplink.companion.network

import android.content.ContentResolver
import android.net.Uri
import com.snaplink.companion.core.HistoryEntry
import com.snaplink.companion.core.InboxOffer
import com.snaplink.companion.core.PairedReceiver
import com.snaplink.companion.core.QrPairingPayload
import com.snaplink.companion.security.CertificateChangedException
import com.snaplink.companion.security.TlsPinning
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.BufferedSink
import okio.source
import org.json.JSONObject
import java.io.IOException
import java.io.OutputStream
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.TimeUnit

data class PairingBootstrapResult(
    val receiver: PairedReceiver,
    val rawCredential: String,
)

data class UploadResult(
    val transferId: String,
    val status: String,
    val savedFilename: String?,
    val durationMs: Long,
    val clipboardStatus: String?,
    val errorMessage: String? = null,
)

data class AuthCheckResult(
    val authenticated: Boolean,
    val serverName: String? = null,
    val deviceName: String? = null,
    val latencyMs: Long? = null,
    val certChanged: Boolean = false,
    val errorMessage: String? = null,
)

class SnapLinkApiClient {
    companion object {
        const val RESUMABLE_THRESHOLD_BYTES = 4L * 1024L * 1024L
        const val DEFAULT_CHUNK_BYTES = 1024 * 1024
        private val JSON_TYPE = "application/json; charset=utf-8".toMediaType()
        private val OCTET_TYPE = "application/octet-stream".toMediaType()
    }

    private var activeClient: OkHttpClient? = null
    private var activeClientKey: String? = null

    private fun getPinnedClient(receiver: PairedReceiver): OkHttpClient {
        val key = "${receiver.id}:${receiver.caFingerprintHex}"
        val existing = activeClient
        if (existing != null && activeClientKey == key) return existing
        val created = TlsPinning.buildCaPinnedClient(receiver.caPem, readTimeoutSeconds = 60)
        activeClient = created
        activeClientKey = key
        return created
    }

    fun getCoilClient(receiver: PairedReceiver): OkHttpClient = getPinnedClient(receiver)

    private fun baseRequestBuilder(url: String, credential: String?): Request.Builder {
        val b = Request.Builder()
            .url(url)
            .header("X-SnapLink-Protocol", "2.0")
        if (!credential.isNullOrBlank()) {
            b.header("Authorization", "Bearer $credential")
        }
        return b
    }

    /**
     * Seamless 1-scan QR-assisted trust bootstrap:
     * 1. Connects over TLS strictly pinned to the QR leaf/CA SHA-256 fingerprint.
     * 2. Downloads /api/v1/ca.crt over that pinned socket & cryptographically verifies its SHA-256.
     * 3. Validates the pairing token (/api/v1/pair/info).
     * 4. Completes pairing (/api/v1/pair/complete), awaiting Windows-side user approval.
     */
    suspend fun pairFromQr(
        qr: QrPairingPayload,
        deviceName: String,
        manualCaPemFallback: String? = null,
    ): PairingBootstrapResult = withContext(Dispatchers.IO) {
        val caPemBytes: ByteArray
        val verifiedCaFpHex: String

        if (!qr.leafFingerprintHex.isNullOrBlank() || !qr.caFingerprintHex.isNullOrBlank()) {
            val bootstrapClient = TlsPinning.buildBootstrapClient(
                expectedLeafFpHex = qr.leafFingerprintHex,
                expectedCaFpHex = qr.caFingerprintHex,
            )
            val caReq = Request.Builder().url("${qr.baseUrl}/api/v1/ca.crt").get().build()
            bootstrapClient.newCall(caReq).execute().use { resp ->
                if (!resp.isSuccessful) {
                    throw IOException("Could not retrieve laptop certificate (HTTP ${resp.code}).")
                }
                caPemBytes = resp.body?.bytes()
                    ?: throw IOException("Empty certificate response from receiver.")
            }
            val caCert = TlsPinning.parseX509Pem(caPemBytes)
            caCert.checkValidity()
            verifiedCaFpHex = TlsPinning.sha256Hex(caCert)
            if (!qr.caFingerprintHex.isNullOrBlank() && verifiedCaFpHex != qr.caFingerprintHex) {
                throw CertificateChangedException(
                    "Laptop CA fingerprint does not match the scanned QR code."
                )
            }
        } else if (!manualCaPemFallback.isNullOrBlank()) {
            caPemBytes = manualCaPemFallback.toByteArray(Charsets.UTF_8)
            val caCert = TlsPinning.parseX509Pem(caPemBytes)
            caCert.checkValidity()
            verifiedCaFpHex = TlsPinning.sha256Hex(caCert)
        } else {
            throw IOException(
                "This QR code does not include certificate trust data. Generate a fresh QR on SnapLink Windows."
            )
        }

        val caPem = String(caPemBytes, Charsets.UTF_8)
        val pinnedClient = TlsPinning.buildCaPinnedClient(caPem, readTimeoutSeconds = 70)
            .newBuilder()
            .connectTimeout(8, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build()

        // Step 2: verify token & laptop identity
        val infoReq = Request.Builder()
            .url("${qr.baseUrl}/api/v1/pair/info?token=${qr.token}")
            .header("X-SnapLink-Protocol", "1.0")
            .get()
            .build()
        val serverName = pinnedClient.newCall(infoReq).execute().use { resp ->
            val body = resp.body?.string().orEmpty()
            val json = JSONObject(body.ifBlank { "{}" })
            if (!resp.isSuccessful || !json.optBoolean("valid", false)) {
                throw IOException(json.optString("error", "Pairing code expired or already used."))
            }
            json.optString("server_name", qr.serverName)
        }

        // Step 3: complete pairing (awaits approval dialog on Windows)
        val payload = JSONObject()
            .put("token", qr.token)
            .put("device_name", deviceName.trim().ifEmpty { "Android Phone" })
            .toString()
            .toRequestBody(JSON_TYPE)
        val completeReq = Request.Builder()
            .url("${qr.baseUrl}/api/v1/pair/complete")
            .header("X-SnapLink-Protocol", "1.0")
            .post(payload)
            .build()

        pinnedClient.newCall(completeReq).execute().use { resp ->
            val body = resp.body?.string().orEmpty()
            val json = JSONObject(body.ifBlank { "{}" })
            if (!resp.isSuccessful) {
                throw IOException(json.optString("error_message", "Pairing was rejected on Windows."))
            }
            val rawCred = extractDeviceCookie(resp.headers("Set-Cookie"))
                ?: throw IOException("Receiver did not issue a device credential.")
            val deviceId = json.getString("device_id")
            val finalDevName = json.optString("device_name", deviceName)
            val recId = qr.serverId.ifBlank { "$verifiedCaFpHex-$deviceId".take(32) }
            PairingBootstrapResult(
                receiver = PairedReceiver(
                    id = recId,
                    serverName = serverName.ifBlank { qr.serverName },
                    serverHost = qr.host,
                    baseUrl = qr.baseUrl,
                    deviceId = deviceId,
                    deviceName = finalDevName,
                    caPem = caPem,
                    caFingerprintHex = verifiedCaFpHex,
                    lastConnectedMs = System.currentTimeMillis(),
                    mdnsInstanceId = qr.serverId,
                ),
                rawCredential = rawCred,
            )
        }
    }

    private fun extractDeviceCookie(headers: List<String>): String? {
        for (h in headers) {
            val pair = h.substringBefore(";").trim()
            if (pair.startsWith("snaplink_device=")) {
                val v = pair.removePrefix("snaplink_device=").trim()
                if (v.isNotEmpty()) return v
            }
        }
        return null
    }

    suspend fun verifyAuthStatus(receiver: PairedReceiver, credential: String): AuthCheckResult =
        withContext(Dispatchers.IO) {
            val start = System.nanoTime()
            try {
                val client = getPinnedClient(receiver)
                val req = baseRequestBuilder("${receiver.baseUrl}/api/v1/auth/status", credential).get().build()
                client.newCall(req).execute().use { resp ->
                    val latencyMs = (System.nanoTime() - start) / 1_000_000L
                    val body = resp.body?.string().orEmpty()
                    if (!resp.isSuccessful) {
                        return@withContext AuthCheckResult(
                            authenticated = false,
                            latencyMs = latencyMs,
                            errorMessage = "HTTP ${resp.code}",
                        )
                    }
                    val json = JSONObject(body)
                    AuthCheckResult(
                        authenticated = json.optBoolean("authenticated", false),
                        serverName = receiver.serverName,
                        deviceName = json.optString("device_name", receiver.deviceName),
                        latencyMs = latencyMs,
                    )
                }
            } catch (exc: javax.net.ssl.SSLHandshakeException) {
                AuthCheckResult(
                    authenticated = false,
                    certChanged = true,
                    errorMessage = "Receiver certificate changed or does not match trusted laptop identity.",
                )
            } catch (exc: CertificateChangedException) {
                AuthCheckResult(authenticated = false, certChanged = true, errorMessage = exc.message)
            } catch (exc: Exception) {
                AuthCheckResult(authenticated = false, errorMessage = exc.message ?: "Unreachable")
            }
        }

    suspend fun sendImageStreaming(
        resolver: ContentResolver,
        receiver: PairedReceiver,
        credential: String,
        uri: Uri,
        filename: String,
        mimeType: String,
        totalBytes: Long,
        edited: Boolean = false,
        transferId: String = UUID.randomUUID().toString(),
        batchId: String? = null,
        onProgress: (Long, Long) -> Unit = { _, _ -> },
    ): UploadResult = withContext(Dispatchers.IO) {
        val startMs = System.currentTimeMillis()
        val client = getPinnedClient(receiver)
        val fileBody = streamingUriBody(resolver, uri, mimeType, totalBytes, onProgress)
        val multi = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("transfer_id", transferId)
            .addFormDataPart("protocol_version", "2.0")
            .addFormDataPart("filename", filename)
            .addFormDataPart("mime_type", mimeType)
            .addFormDataPart("edited", edited.toString())
            .apply {
                if (totalBytes > 0) addFormDataPart("file_size", totalBytes.toString())
                if (!batchId.isNullOrBlank()) addFormDataPart("batch_id", batchId)
            }
            .addFormDataPart("file", filename, fileBody)
            .build()

        val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/transfers/image", credential)
            .post(multi)
            .build()
        client.newCall(req).execute().use { resp ->
            val json = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
            val elapsed = System.currentTimeMillis() - startMs
            if (!resp.isSuccessful && json.optString("status") != "partial_success") {
                throw IOException(json.optString("error_message", "Image transfer failed (HTTP ${resp.code})."))
            }
            UploadResult(
                transferId = json.optString("transfer_id", transferId),
                status = json.optString("status", "success"),
                savedFilename = json.optString("saved_filename", filename),
                durationMs = elapsed,
                clipboardStatus = json.optString("clipboard_status"),
                errorMessage = json.optString("error_message").takeIf { it.isNotBlank() },
            )
        }
    }

    suspend fun sendFileOrResumable(
        resolver: ContentResolver,
        receiver: PairedReceiver,
        credential: String,
        uri: Uri,
        filename: String,
        mimeType: String,
        totalBytes: Long,
        kind: String = "file",
        transferId: String = UUID.randomUUID().toString(),
        batchId: String? = null,
        isCancelled: () -> Boolean = { false },
        onProgress: (Long, Long) -> Unit = { _, _ -> },
    ): UploadResult {
        if (totalBytes >= RESUMABLE_THRESHOLD_BYTES) {
            return sendResumableChunked(
                resolver = resolver,
                receiver = receiver,
                credential = credential,
                uri = uri,
                filename = filename,
                mimeType = mimeType,
                totalBytes = totalBytes,
                kind = kind,
                transferId = transferId,
                batchId = batchId,
                isCancelled = isCancelled,
                onProgress = onProgress,
            )
        }
        return withContext(Dispatchers.IO) {
            val startMs = System.currentTimeMillis()
            val client = getPinnedClient(receiver)
            val fileBody = streamingUriBody(resolver, uri, mimeType, totalBytes, onProgress)
            val multi = MultipartBody.Builder().setType(MultipartBody.FORM)
                .addFormDataPart("transfer_id", transferId)
                .addFormDataPart("protocol_version", "2.0")
                .addFormDataPart("filename", filename)
                .addFormDataPart("mime_type", mimeType)
                .apply {
                    if (totalBytes > 0) addFormDataPart("file_size", totalBytes.toString())
                    if (!batchId.isNullOrBlank()) addFormDataPart("batch_id", batchId)
                }
                .addFormDataPart("file", filename, fileBody)
                .build()
            val endpoint = if (kind == "image") "/api/v2/transfers/image" else "/api/v2/transfers/file"
            val req = baseRequestBuilder("${receiver.baseUrl}$endpoint", credential).post(multi).build()
            client.newCall(req).execute().use { resp ->
                val json = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                val elapsed = System.currentTimeMillis() - startMs
                if (!resp.isSuccessful && json.optString("status") != "partial_success") {
                    throw IOException(json.optString("error_message", "File transfer failed (HTTP ${resp.code})."))
                }
                UploadResult(
                    transferId = json.optString("transfer_id", transferId),
                    status = json.optString("status", "success"),
                    savedFilename = json.optString("saved_filename", filename),
                    durationMs = elapsed,
                    clipboardStatus = json.optString("clipboard_status"),
                    errorMessage = json.optString("error_message").takeIf { it.isNotBlank() },
                )
            }
        }
    }

    private suspend fun sendResumableChunked(
        resolver: ContentResolver,
        receiver: PairedReceiver,
        credential: String,
        uri: Uri,
        filename: String,
        mimeType: String,
        totalBytes: Long,
        kind: String,
        transferId: String,
        batchId: String?,
        isCancelled: () -> Boolean,
        onProgress: (Long, Long) -> Unit,
    ): UploadResult = withContext(Dispatchers.IO) {
        val startMs = System.currentTimeMillis()
        val client = getPinnedClient(receiver)
        val fileSha = computeUriSha256(resolver, uri)

        val initJson = JSONObject()
            .put("transfer_id", transferId)
            .put("filename", filename)
            .put("mime_type", mimeType)
            .put("total_size", totalBytes)
            .put("sha256", fileSha)
            .put("kind", kind)
            .put("chunk_size", DEFAULT_CHUNK_BYTES)
            .apply { if (!batchId.isNullOrBlank()) put("batch_id", batchId) }

        val initReq = baseRequestBuilder("${receiver.baseUrl}/api/v2/uploads/sessions", credential)
            .post(initJson.toString().toRequestBody(JSON_TYPE))
            .build()

        val initResp = client.newCall(initReq).execute().use { resp ->
            val obj = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
            if (!resp.isSuccessful) {
                throw IOException(obj.optString("error_message", "Could not start resumable upload."))
            }
            obj
        }

        if (initResp.optString("status") == "completed" || initResp.optBoolean("already_completed", false)) {
            val txObj = initResp.optJSONObject("transfer") ?: initResp
            onProgress(totalBytes, totalBytes)
            return@withContext UploadResult(
                transferId = txObj.optString("transfer_id", transferId),
                status = txObj.optString("status", "success"),
                savedFilename = txObj.optString("saved_filename", filename),
                durationMs = System.currentTimeMillis() - startMs,
                clipboardStatus = txObj.optString("clipboard_status"),
            )
        }

        val sessObj = initResp.optJSONObject("session") ?: initResp
        val sessionId = sessObj.getString("session_id")
        val chunkSize = sessObj.optInt("chunk_size", DEFAULT_CHUNK_BYTES).coerceIn(64 * 1024, 4 * 1024 * 1024)
        var offset = sessObj.optLong("acknowledged_offset", 0L)
        onProgress(offset, totalBytes)

        while (offset < totalBytes) {
            if (isCancelled()) {
                runCatching {
                    val cancelReq = baseRequestBuilder("${receiver.baseUrl}/api/v2/uploads/sessions/$sessionId/cancel", credential)
                        .post("{}".toRequestBody(JSON_TYPE))
                        .build()
                    client.newCall(cancelReq).execute().close()
                }
                throw IOException("Transfer canceled.")
            }

            resolver.openInputStream(uri)?.use { stream ->
                skipFully(stream, offset)
                val buf = ByteArray(chunkSize)
                while (offset < totalBytes) {
                    if (isCancelled()) {
                        runCatching {
                            val cancelReq = baseRequestBuilder("${receiver.baseUrl}/api/v2/uploads/sessions/$sessionId/cancel", credential)
                                .post("{}".toRequestBody(JSON_TYPE))
                                .build()
                            client.newCall(cancelReq).execute().close()
                        }
                        throw IOException("Transfer canceled.")
                    }
                    val want = minOf(buf.size.toLong(), totalBytes - offset).toInt()
                    var filled = 0
                    while (filled < want) {
                        val n = stream.read(buf, filled, want - filled)
                        if (n < 0) break
                        filled += n
                    }
                    if (filled <= 0) throw IOException("File ended early at offset $offset.")
                    val slice = if (filled == buf.size) buf else buf.copyOf(filled)
                    val chunkSha = MessageDigest.getInstance("SHA-256").digest(slice)
                        .joinToString("") { "%02x".format(it) }

                    val chunkReq = baseRequestBuilder(
                        "${receiver.baseUrl}/api/v2/uploads/sessions/$sessionId/chunks",
                        credential,
                    )
                        .header("X-Chunk-Offset", offset.toString())
                        .header("X-Chunk-SHA256", chunkSha)
                        .put(slice.toRequestBody(OCTET_TYPE))
                        .build()

                    val nextOffset = client.newCall(chunkReq).execute().use { resp ->
                        val obj = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                        if (!resp.isSuccessful) {
                            if (obj.has("expected_offset")) {
                                return@use obj.getLong("expected_offset")
                            }
                            throw IOException(obj.optString("error_message", "Chunk failed (HTTP ${resp.code})."))
                        }
                        obj.optLong("acknowledged_offset", offset + filled)
                    }
                    if (nextOffset < offset) {
                        offset = nextOffset
                        break // re-seek cleanly
                    }
                    offset = nextOffset
                    onProgress(offset, totalBytes)
                }
            } ?: throw IOException("Unable to open selected file.")
        }

        val finReq = baseRequestBuilder(
            "${receiver.baseUrl}/api/v2/uploads/sessions/$sessionId/finalize",
            credential,
        ).post("{}".toRequestBody(JSON_TYPE)).build()

        client.newCall(finReq).execute().use { resp ->
            val obj = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
            if (!resp.isSuccessful && obj.optString("status") != "partial_success") {
                throw IOException(obj.optString("error_message", "Failed to finalize upload."))
            }
            UploadResult(
                transferId = obj.optString("transfer_id", transferId),
                status = obj.optString("status", "success"),
                savedFilename = obj.optString("saved_filename", filename),
                durationMs = System.currentTimeMillis() - startMs,
                clipboardStatus = obj.optString("clipboard_status"),
            )
        }
    }

    suspend fun sendText(
        receiver: PairedReceiver,
        credential: String,
        text: String,
        kind: String = "text",
        copyToClipboard: Boolean = true,
        saveToFile: Boolean = false,
        transferId: String = UUID.randomUUID().toString(),
    ): UploadResult = withContext(Dispatchers.IO) {
        val startMs = System.currentTimeMillis()
        val client = getPinnedClient(receiver)
        val body = JSONObject()
            .put("transfer_id", transferId)
            .put("text", text)
            .put("kind", kind)
            .put("copy_to_clipboard", copyToClipboard)
            .put("save_to_file", saveToFile)
            .toString()
            .toRequestBody(JSON_TYPE)
        val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/transfers/text", credential)
            .post(body)
            .build()
        client.newCall(req).execute().use { resp ->
            val json = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
            if (!resp.isSuccessful && json.optString("status") != "partial_success") {
                throw IOException(json.optString("error_message", "Text send failed (HTTP ${resp.code})."))
            }
            UploadResult(
                transferId = json.optString("transfer_id", transferId),
                status = json.optString("status", "success"),
                savedFilename = json.optString("saved_filename").takeIf { it.isNotBlank() },
                durationMs = System.currentTimeMillis() - startMs,
                clipboardStatus = json.optString("clipboard_status"),
            )
        }
    }

    suspend fun createBatch(
        receiver: PairedReceiver,
        credential: String,
        batchId: String,
        totalItems: Int,
        totalBytes: Long,
        mode: String = "files",
    ): Unit = withContext(Dispatchers.IO) {
        val client = getPinnedClient(receiver)
        val safeMode = if (mode == "gallery") "gallery" else "files"
        val body = JSONObject()
            .put("batch_id", batchId)
            .put("mode", safeMode)
            .put("total_items", totalItems)
            .put("declared_total_bytes", totalBytes)
            .toString()
            .toRequestBody(JSON_TYPE)
        val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/batches", credential).post(body).build()
        client.newCall(req).execute().close()
    }

    suspend fun completeBatch(receiver: PairedReceiver, credential: String, batchId: String): Unit =
        withContext(Dispatchers.IO) {
            val client = getPinnedClient(receiver)
            val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/batches/$batchId/complete", credential)
                .post("{}".toRequestBody(JSON_TYPE)).build()
            client.newCall(req).execute().close()
        }

    suspend fun listInboxOffers(receiver: PairedReceiver, credential: String): List<InboxOffer> =
        withContext(Dispatchers.IO) {
            val client = getPinnedClient(receiver)
            val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/inbox/offers", credential).get().build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return@withContext emptyList()
                val arr = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" }).optJSONArray("offers")
                    ?: return@withContext emptyList()
                buildList {
                    for (i in 0 until arr.length()) {
                        val o = arr.getJSONObject(i)
                        add(
                            InboxOffer(
                                offerId = o.getString("offer_id"),
                                filename = o.optString("title").ifBlank { o.optString("filename", "file") },
                                kind = o.optString("kind", "file"),
                                mimeType = o.optString("mime_type", "application/octet-stream"),
                                fileSize = o.optLong("file_size", 0L),
                                sha256 = o.optString("sha256").takeIf { it.isNotBlank() },
                                createdAt = o.optString("created_at", ""),
                                status = o.optString("status", "pending"),
                                textContent = o.optString("text_content").takeIf { !o.isNull("text_content") && it.isNotEmpty() },
                                transferId = o.optString("transfer_id", ""),
                            ),
                        )
                    }
                }
            }
        }

    suspend fun downloadOffer(
        receiver: PairedReceiver,
        credential: String,
        offer: InboxOffer,
        output: OutputStream,
        onProgress: (Long, Long) -> Unit = { _, _ -> },
    ): Unit = withContext(Dispatchers.IO) {
        val client = getPinnedClient(receiver)
        val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/inbox/offers/${offer.offerId}/download", credential)
            .get().build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw IOException("Download failed (HTTP ${resp.code}).")
            val body = resp.body ?: throw IOException("Empty download body.")
            val total = if (offer.fileSize > 0) offer.fileSize else body.contentLength()
            var copied = 0L
            val buf = ByteArray(64 * 1024)
            body.byteStream().use { inp ->
                while (true) {
                    val n = inp.read(buf)
                    if (n <= 0) break
                    output.write(buf, 0, n)
                    copied += n
                    if (total > 0) onProgress(copied, total)
                }
            }
            output.flush()
        }
    }

    suspend fun ackOffer(receiver: PairedReceiver, credential: String, offerId: String, action: String): Unit =
        withContext(Dispatchers.IO) {
            val client = getPinnedClient(receiver)
            val body = JSONObject().put("action", action).toString().toRequestBody(JSON_TYPE)
            val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/inbox/offers/$offerId/ack", credential)
                .post(body).build()
            client.newCall(req).execute().close()
        }

    suspend fun listHistory(
        receiver: PairedReceiver,
        credential: String,
        query: String = "",
        kind: String = "",
        direction: String = "",
    ): List<HistoryEntry> = withContext(Dispatchers.IO) {
        val client = getPinnedClient(receiver)
        val params = buildList {
            add("limit=80")
            if (query.isNotBlank()) add("q=${java.net.URLEncoder.encode(query, "UTF-8")}")
            if (kind.isNotBlank() && kind != "all") add("kind=$kind")
            if (direction.isNotBlank() && direction != "all") add("direction=$direction")
        }.joinToString("&")
        val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/history?$params", credential).get().build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) return@withContext emptyList()
            val arr = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" }).optJSONArray("items")
                ?: return@withContext emptyList()
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        HistoryEntry(
                            transferId = o.optString("transfer_id", ""),
                            direction = o.optString("direction", "inbound"),
                            kind = o.optString("kind", "file"),
                            filename = o.optString("title").ifBlank {
                                o.optString("original_filename").ifBlank { o.optString("saved_filename", "Item") }
                            },
                            mimeType = o.optString("mime_type", ""),
                            fileSize = o.optLong("file_size", 0L),
                            status = o.optString("status", ""),
                            createdAt = o.optString("created_at", ""),
                            durationMs = o.optDouble("total_ms", 0.0),
                            textPreview = o.optString("text_content").takeIf { !o.isNull("text_content") && it.isNotBlank() },
                            savedPath = o.optString("storage_relpath").takeIf { !o.isNull("storage_relpath") && it.isNotBlank() },
                        ),
                    )
                }
            }
        }
    }

    suspend fun deleteHistoryItem(receiver: PairedReceiver, credential: String, transferId: String): Boolean =
        withContext(Dispatchers.IO) {
            val client = getPinnedClient(receiver)
            val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/history/$transferId", credential)
                .delete().build()
            client.newCall(req).execute().use { it.isSuccessful }
        }

    suspend fun getLatestClipboard(receiver: PairedReceiver, credential: String): Pair<String, String>? =
        withContext(Dispatchers.IO) {
            val client = getPinnedClient(receiver)
            val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/clipboard/latest", credential).get().build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return@withContext null
                val json = JSONObject(resp.body?.string().orEmpty().ifBlank { "{}" })
                val text = json.optString("text").takeIf { it.isNotBlank() } ?: return@withContext null
                val eventId = json.optString("event_id", text.hashCode().toString())
                eventId to text
            }
        }

    suspend fun pushClipboard(receiver: PairedReceiver, credential: String, text: String, eventId: String): Boolean =
        withContext(Dispatchers.IO) {
            val client = getPinnedClient(receiver)
            val body = JSONObject().put("text", text).put("event_id", eventId).toString().toRequestBody(JSON_TYPE)
            val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/clipboard/push", credential).post(body).build()
            client.newCall(req).execute().use { it.isSuccessful }
        }

    suspend fun renameSelf(receiver: PairedReceiver, credential: String, newName: String): Boolean =
        withContext(Dispatchers.IO) {
            val client = getPinnedClient(receiver)
            val body = JSONObject().put("device_name", newName).toString().toRequestBody(JSON_TYPE)
            val req = baseRequestBuilder("${receiver.baseUrl}/api/v2/device/rename", credential).post(body).build()
            runCatching { client.newCall(req).execute().use { it.isSuccessful } }.getOrDefault(false)
        }

    private fun streamingUriBody(
        resolver: ContentResolver,
        uri: Uri,
        mimeType: String,
        totalBytes: Long,
        onProgress: (Long, Long) -> Unit,
    ): RequestBody {
        val mediaType = mimeType.toMediaTypeOrNull() ?: OCTET_TYPE
        return object : RequestBody() {
            override fun contentType() = mediaType
            override fun contentLength(): Long = if (totalBytes > 0) totalBytes else -1L
            override fun isOneShot(): Boolean = false
            override fun writeTo(sink: BufferedSink) {
                resolver.openInputStream(uri)?.source()?.use { src ->
                    val buffer = okio.Buffer()
                    var sent = 0L
                    while (true) {
                        val read = src.read(buffer, 64 * 1024L)
                        if (read == -1L) break
                        sink.write(buffer, read)
                        sent += read
                        if (totalBytes > 0) onProgress(sent, totalBytes)
                    }
                } ?: throw IOException("Unable to read selected file.")
            }
        }
    }

    private fun computeUriSha256(resolver: ContentResolver, uri: Uri): String {
        val md = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(64 * 1024)
        resolver.openInputStream(uri)?.use { inp ->
            while (true) {
                val n = inp.read(buf)
                if (n <= 0) break
                md.update(buf, 0, n)
            }
        } ?: throw IOException("Unable to open file for SHA-256 checksum.")
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    private fun skipFully(stream: java.io.InputStream, toSkip: Long) {
        var remaining = toSkip
        val scratch = ByteArray(16 * 1024)
        while (remaining > 0) {
            val s = stream.skip(remaining)
            if (s > 0) {
                remaining -= s
            } else {
                val r = stream.read(scratch, 0, minOf(scratch.size.toLong(), remaining).toInt())
                if (r < 0) throw IOException("Stream ended before offset $toSkip.")
                remaining -= r
            }
        }
    }
}
