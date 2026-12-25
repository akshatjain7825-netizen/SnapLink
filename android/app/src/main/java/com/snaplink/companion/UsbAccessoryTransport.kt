package com.snaplink.companion

import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.hardware.usb.UsbAccessory
import android.hardware.usb.UsbManager
import android.os.ParcelFileDescriptor
import org.json.JSONObject
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.IOException

/**
 * Direct Android Open Accessory (AOA) USB bulk stream transport using SLU2 binary framing.
 * Requires explicit UsbManager permission + paired device credential (never treats USB as implicit auth).
 */
class UsbAccessoryTransport(private val context: Context) {
    companion object {
        const val ACTION_USB_PERMISSION = "com.snaplink.companion.USB_PERMISSION"
    }

    private val usbManager = context.getSystemService(Context.USB_SERVICE) as UsbManager
    private var pfd: ParcelFileDescriptor? = null
    private var input: FileInputStream? = null
    private var output: FileOutputStream? = null
    private var seqCounter = 1

    fun findAttachedAccessory(): UsbAccessory? {
        return usbManager.accessoryList?.firstOrNull {
            it.manufacturer == "SnapLink" && it.model == "SnapLinkBridge"
        }
    }

    fun hasPermission(accessory: UsbAccessory): Boolean = usbManager.hasPermission(accessory)

    fun requestPermission(accessory: UsbAccessory) {
        val intent = PendingIntent.getBroadcast(
            context,
            0,
            Intent(ACTION_USB_PERMISSION),
            PendingIntent.FLAG_IMMUTABLE
        )
        usbManager.requestPermission(accessory, intent)
    }

    @Throws(IOException::class)
    fun openAndAuthenticate(accessory: UsbAccessory, credential: String): JSONObject {
        close()
        val opened = usbManager.openAccessory(accessory)
            ?: throw IOException("Failed to open USB accessory file descriptor")
        val fd = opened.fileDescriptor
        pfd = opened
        val inStream = FileInputStream(fd)
        val outStream = FileOutputStream(fd)
        input = inStream
        output = outStream

        val hello = ProtocolFrame.encode(
            msgType = ProtocolFrame.MSG_HELLO,
            seqId = seqCounter++,
            meta = JSONObject().put("credential", credential)
        )
        ProtocolFrame.writeAll(outStream, hello)
        val ack = ProtocolFrame.decode(inStream)
        if (ack.msgType == ProtocolFrame.MSG_ERROR) {
            close()
            throw IOException(ack.meta.optString("error_message", "USB authentication rejected"))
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
        return resp.meta
    }

    fun close() {
        try { input?.close() } catch (_: Exception) {}
        try { output?.close() } catch (_: Exception) {}
        try { pfd?.close() } catch (_: Exception) {}
        input = null
        output = null
        pfd = null
    }
}
