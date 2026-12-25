package com.snaplink.companion

import org.json.JSONObject
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.zip.CRC32

object ProtocolFrame {
    private val MAGIC = byteArrayOf('S'.code.toByte(), 'L'.code.toByte(), 'U'.code.toByte(), '2'.code.toByte())
    const val VERSION: Int = 2
    const val MAX_META_BYTES: Int = 64 * 1024
    const val MAX_PAYLOAD_BYTES: Int = 2 * 1024 * 1024
    const val DEFAULT_CHUNK_BYTES: Int = 512 * 1024

    const val MSG_HELLO: Int = 0x01
    const val MSG_HELLO_ACK: Int = 0x02
    const val MSG_PING: Int = 0x03
    const val MSG_PONG: Int = 0x04
    const val MSG_SEND_IMAGE: Int = 0x10
    const val MSG_SEND_FILE_CHUNK: Int = 0x11
    const val MSG_SEND_TEXT: Int = 0x12
    const val MSG_TRANSFER_ACK: Int = 0x13
    const val MSG_CANCEL: Int = 0x14
    const val MSG_UPLOAD_INIT: Int = 0x15
    const val MSG_UPLOAD_ACK: Int = 0x16
    const val MSG_UPLOAD_COMMIT: Int = 0x17
    const val MSG_UPLOAD_STATUS: Int = 0x18
    const val MSG_ERROR: Int = 0x7F

    data class Frame(
        val msgType: Int,
        val flags: Int,
        val seqId: Int,
        val meta: JSONObject,
        val payload: ByteArray,
    )

    fun encode(
        msgType: Int,
        seqId: Int = 0,
        flags: Int = 0,
        meta: JSONObject = JSONObject(),
        payload: ByteArray = ByteArray(0),
    ): ByteArray {
        val metaBytes = meta.toString().toByteArray(Charsets.UTF_8)
        require(metaBytes.size <= MAX_META_BYTES) { "Metadata exceeds 64 KiB limit" }
        require(payload.size <= MAX_PAYLOAD_BYTES) { "Payload exceeds 2 MiB limit" }

        val crc = CRC32()
        crc.update(metaBytes)
        crc.update(payload)

        val buf = ByteBuffer.allocate(24 + metaBytes.size + payload.size)
            .order(ByteOrder.BIG_ENDIAN)
        buf.put(MAGIC)
        buf.put(VERSION.toByte())
        buf.put(msgType.toByte())
        buf.putShort(flags.toShort())
        buf.putInt(seqId)
        buf.putInt(metaBytes.size)
        buf.putInt(payload.size)
        buf.putInt(crc.value.toInt())
        buf.put(metaBytes)
        buf.put(payload)
        return buf.array()
    }

    @Throws(IOException::class)
    fun readExact(input: InputStream, count: Int): ByteArray {
        val out = ByteArray(count)
        var offset = 0
        while (offset < count) {
            val read = input.read(out, offset, count - offset)
            if (read <= 0) {
                throw EOFException("USB stream ended prematurely ($offset/$count bytes read)")
            }
            offset += read
        }
        return out
    }

    @Throws(IOException::class)
    fun writeAll(output: OutputStream, data: ByteArray) {
        output.write(data)
        output.flush()
    }

    @Throws(IOException::class)
    fun decode(input: InputStream): Frame {
        val hdr = ByteBuffer.wrap(readExact(input, 24)).order(ByteOrder.BIG_ENDIAN)
        val magic = ByteArray(4)
        hdr.get(magic)
        if (!magic.contentEquals(MAGIC)) {
            throw IOException("Invalid USB frame magic header")
        }
        val ver = hdr.get().toInt() and 0xFF
        if (ver != VERSION) {
            throw IOException("Unsupported SLU2 protocol version: $ver")
        }
        val msgType = hdr.get().toInt() and 0xFF
        val flags = hdr.getShort().toInt() and 0xFFFF
        val seqId = hdr.getInt()
        val metaLen = hdr.getInt()
        val payloadLen = hdr.getInt()
        val expectedCrc = hdr.getInt().toLong() and 0xFFFFFFFFL

        if (metaLen < 0 || metaLen > MAX_META_BYTES || payloadLen < 0 || payloadLen > MAX_PAYLOAD_BYTES) {
            throw IOException("USB frame length out of bounds: meta=$metaLen payload=$payloadLen")
        }

        val body = readExact(input, metaLen + payloadLen)
        val crc = CRC32()
        crc.update(body)
        if (crc.value != expectedCrc) {
            throw IOException("USB frame CRC32 mismatch")
        }

        val metaJson = if (metaLen > 0) {
            JSONObject(String(body, 0, metaLen, Charsets.UTF_8))
        } else {
            JSONObject()
        }
        val payload = body.copyOfRange(metaLen, metaLen + payloadLen)
        return Frame(msgType, flags, seqId, metaJson, payload)
    }
}
