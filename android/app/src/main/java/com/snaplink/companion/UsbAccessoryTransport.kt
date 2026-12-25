package com.snaplink.companion

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.hardware.usb.UsbAccessory
import android.hardware.usb.UsbManager
import android.os.Build
import android.os.ParcelFileDescriptor
import org.json.JSONObject
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.security.MessageDigest

/**
 * Direct Android Open Accessory (AOA) USB bulk stream transport using SLU2 binary framing.
 * - Requires explicit UsbManager permission (Android 15 / targetSdk 35 compliant PendingIntent)
 * - Requires paired device credential from AndroidKeyStore (never treats USB as implicit auth)
 * - Supports chunked streaming uploads preserving original file quality with bounded memory
 */
class UsbAccessoryTransport(private val context: Context) {
    companion object {
        const val ACTION_USB_PERMISSION = "com.snaplink.companion.USB_PERMISSION"
        private const val MAX_CHUNKS_RETRY_SYNC = 3
    }

    private val usbManager = context.getSystemService(Context.USB_SERVICE) as UsbManager
    private var pfd: ParcelFileDescriptor? = null
    private var input: FileInputStream? = null
    private var output: FileOutputStream? = null
    private var seqCounter = 1

    @Volatile
    private var activeAccessory: UsbAccessory? = null

    fun isOpen(): Boolean = pfd != null && input != null && output != null

    fun findAttachedAccessory(): UsbAccessory? {
        return usbManager.accessoryList?.firstOrNull {
            it.manufacturer == "SnapLink" && it.model == "SnapLinkBridge"
        }
    }

    fun hasPermission(accessory: UsbAccessory): Boolean = usbManager.hasPermission(accessory)

    fun requestPermission(accessory: UsbAccessory) {
        // Android 14+/15 (targetSdk 35): explicit package-scoped Intent + FLAG_MUTABLE so
        // UsbManager can populate EXTRA_ACCESSORY and EXTRA_PERMISSION_GRANTED safely.
        val intent = Intent(ACTION_USB_PERMISSION).setPackage(context.packageName)
        val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_MUTABLE
        } else {
            PendingIntent.FLAG_UPDATE_CURRENT
        }
        val pending = PendingIntent.getBroadcast(context, 0, intent, flags)
        usbManager.requestPermission(accessory, pending)
    }

    @Throws(IOException::class)
    fun openAndAuthenticate(accessory: UsbAccessory, credential: String): JSONObject {
        close()
        val opened = usbManager.openAccessory(accessory)
            ?: throw IOException("Failed to open USB accessory file descriptor (check permission/cable)")
        val fd = opened.fileDescriptor
        pfd = opened
        activeAccessory = accessory
        val inStream = FileInputStream(fd)
        val outStream = FileOutputStream(fd)
        input = inStream
        output = outStream

        val hello = ProtocolFrame.encode(
            msgType = ProtocolFrame.MSG_HELLO,
            seqId = seqCounter++,
            meta = JSONObject().put("credential", credential),
        )
        ProtocolFrame.writeAll(outStream, hello)
        val ack = ProtocolFrame.decode(inStream)
        if (ack.msgType == ProtocolFrame.MSG_ERROR) {
            close()
            throw IOException(ack.meta.optString("error_message", "USB authentication rejected"))
        }
        if (ack.msgType != ProtocolFrame.MSG_HELLO_ACK) {
            close()
            throw IOException("Unexpected USB auth response type: ${ack.msgType}")
        }
        return ack.meta
    }

    @Throws(IOException::class)
    fun sendText(transferId: String, text: String): JSONObject {
        val out = output ?: throw IOException("USB accessory stream not open")
        val inp = input ?: throw IOException("USB accessory stream not open")
        val pkt = ProtocolFrame.encode(
            msgType = ProtocolFrame.MSG_SEND_TEXT,
            seqId = seqCounter++,
            meta = JSONObject()
                .put("transfer_id", transferId)
                .put("kind", "text")
                .put("copy_to_clipboard", true),
            payload = text.toByteArray(Charsets.UTF_8),
        )
        ProtocolFrame.writeAll(out, pkt)
        val resp = ProtocolFrame.decode(inp)
        if (resp.msgType == ProtocolFrame.MSG_ERROR) {
            throw IOException(resp.meta.optString("error_message", "USB text transfer failed"))
        }
        return resp.meta
    }

    @Throws(IOException::class)
    fun sendImage(transferId: String, filename: String, jpegBytes: ByteArray): JSONObject {
        val out = output ?: throw IOException("USB accessory stream not open")
        val inp = input ?: throw IOException("USB accessory stream not open")
        val pkt = ProtocolFrame.encode(
            msgType = ProtocolFrame.MSG_SEND_IMAGE,
            seqId = seqCounter++,
            meta = JSONObject()
                .put("transfer_id", transferId)
                .put("filename", filename)
                .put("mime_type", "image/jpeg"),
            payload = jpegBytes,
        )
        ProtocolFrame.writeAll(out, pkt)
        val resp = ProtocolFrame.decode(inp)
        if (resp.msgType == ProtocolFrame.MSG_ERROR) {
            throw IOException(resp.meta.optString("error_message", "USB image transfer failed"))
        }
        return resp.meta
    }

    /**
     * Streams a file/image of any size over SLU2 chunked upload frames (bounded 512 KiB chunks)
     * without buffering the whole file in RAM or resizing/recompressing image bytes.
     */
    @Throws(IOException::class)
    fun sendStreamChunked(
        openStream: () -> InputStream,
        transferId: String,
        filename: String,
        mimeType: String,
        totalSize: Long,
        kind: String,
        chunkSize: Int = ProtocolFrame.DEFAULT_CHUNK_BYTES,
        expectedSha256: String? = null,
        isCancelled: () -> Boolean = { false },
        onProgress: (sentBytes: Long, totalBytes: Long) -> Unit = { _, _ -> },
    ): JSONObject {
        val out = output ?: throw IOException("USB accessory stream not open")
        val inp = input ?: throw IOException("USB accessory stream not open")
        require(totalSize > 0) { "File is empty or size unavailable." }

        val safeChunk = chunkSize.coerceIn(64 * 1024, ProtocolFrame.MAX_PAYLOAD_BYTES)
        val initMeta = JSONObject()
            .put("transfer_id", transferId)
            .put("filename", filename)
            .put("mime_type", mimeType)
            .put("total_size", totalSize)
            .put("kind", kind)
            .put("chunk_size", safeChunk)
        if (!expectedSha256.isNullOrBlank()) {
            initMeta.put("sha256", expectedSha256.trim().lowercase())
        }

        ProtocolFrame.writeAll(
            out,
            ProtocolFrame.encode(msgType = ProtocolFrame.MSG_UPLOAD_INIT, seqId = seqCounter++, meta = initMeta),
        )
        val initResp = ProtocolFrame.decode(inp)
        if (initResp.msgType == ProtocolFrame.MSG_ERROR) {
            throw IOException(initResp.meta.optString("error_message", "Upload init failed"))
        }
        if (initResp.meta.optString("status") == "completed") {
            onProgress(totalSize, totalSize)
            return initResp.meta
        }

        val sessionId = initResp.meta.getString("session_id")
        val negotiatedChunk = initResp.meta.optInt("chunk_size", safeChunk)
            .coerceIn(64 * 1024, ProtocolFrame.MAX_PAYLOAD_BYTES)
        var offset = initResp.meta.optLong("acknowledged_offset", 0L)
        onProgress(offset, totalSize)

        var syncAttempts = 0
        while (offset < totalSize) {
            if (isCancelled()) {
                cancelUpload(sessionId)
                throw IOException("Transfer canceled by user.")
            }

            val stream = openStream()
            stream.use { src ->
                skipExact(src, offset)
                val buf = ByteArray(negotiatedChunk)
                var resynced = false
                while (offset < totalSize && !resynced) {
                    if (isCancelled()) {
                        cancelUpload(sessionId)
                        throw IOException("Transfer canceled by user.")
                    }
                    val toRead = minOf(buf.size.toLong(), totalSize - offset).toInt()
                    var filled = 0
                    while (filled < toRead) {
                        val n = src.read(buf, filled, toRead - filled)
                        if (n < 0) break
                        filled += n
                    }
                    if (filled <= 0) {
                        throw IOException("Source stream ended early at offset $offset/$totalSize.")
                    }
                    val chunkBytes = if (filled == buf.size) buf else buf.copyOf(filled)
                    val chunkSha = sha256Hex(chunkBytes)

                    val pkt = ProtocolFrame.encode(
                        msgType = ProtocolFrame.MSG_SEND_FILE_CHUNK,
                        seqId = seqCounter++,
                        meta = JSONObject()
                            .put("session_id", sessionId)
                            .put("offset", offset)
                            .put("chunk_sha256", chunkSha),
                        payload = chunkBytes,
                    )
                    ProtocolFrame.writeAll(out, pkt)
                    val ack = ProtocolFrame.decode(inp)
                    if (ack.msgType == ProtocolFrame.MSG_ERROR) {
                        if (ack.meta.has("expected_offset") && syncAttempts < MAX_CHUNKS_RETRY_SYNC) {
                            syncAttempts++
                            offset = ack.meta.getLong("expected_offset")
                            resynced = true
                            continue
                        }
                        throw IOException(ack.meta.optString("error_message", "Chunk rejected"))
                    }
                    syncAttempts = 0
                    offset = ack.meta.optLong("acknowledged_offset", offset + filled)
                    onProgress(offset, totalSize)
                }
            }
        }

        val commitPkt = ProtocolFrame.encode(
            msgType = ProtocolFrame.MSG_UPLOAD_COMMIT,
            seqId = seqCounter++,
            meta = JSONObject().put("session_id", sessionId),
        )
        ProtocolFrame.writeAll(out, commitPkt)
        val commitResp = ProtocolFrame.decode(inp)
        if (commitResp.msgType == ProtocolFrame.MSG_ERROR) {
            throw IOException(commitResp.meta.optString("error_message", "Upload finalization failed"))
        }
        return commitResp.meta
    }

    private fun cancelUpload(sessionId: String) {
        val out = output ?: return
        val inp = input ?: return
        try {
            ProtocolFrame.writeAll(
                out,
                ProtocolFrame.encode(
                    msgType = ProtocolFrame.MSG_CANCEL,
                    seqId = seqCounter++,
                    meta = JSONObject().put("session_id", sessionId),
                ),
            )
            ProtocolFrame.decode(inp)
        } catch (_: Exception) {
            // Best-effort cancellation
        }
    }

    fun computeSha256Streaming(openStream: () -> InputStream): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buf = ByteArray(64 * 1024)
        openStream().use { src ->
            while (true) {
                val n = src.read(buf)
                if (n <= 0) break
                digest.update(buf, 0, n)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    private fun sha256Hex(bytes: ByteArray): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
        return digest.joinToString("") { "%02x".format(it) }
    }

    @Throws(IOException::class)
    private fun skipExact(stream: InputStream, bytesToSkip: Long) {
        var remaining = bytesToSkip
        val scratch = ByteArray(16 * 1024)
        while (remaining > 0) {
            val skipped = stream.skip(remaining)
            if (skipped > 0) {
                remaining -= skipped
            } else {
                val read = stream.read(scratch, 0, minOf(scratch.size.toLong(), remaining).toInt())
                if (read < 0) throw IOException("Unable to seek to resume offset $bytesToSkip.")
                remaining -= read
            }
        }
    }

    fun close() {
        try { input?.close() } catch (_: Exception) {}
        try { output?.close() } catch (_: Exception) {}
        try { pfd?.close() } catch (_: Exception) {}
        input = null
        output = null
        pfd = null
        activeAccessory = null
    }
}
