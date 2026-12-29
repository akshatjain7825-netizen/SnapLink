package com.snaplink.companion

import com.snaplink.companion.core.QrPairingPayload
import com.snaplink.companion.core.formatByteSize
import com.snaplink.companion.core.formatDurationMs
import com.snaplink.companion.security.TlsPinning
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class QrPairingPayloadTest {
    @Test
    fun parsesValidV2BootstrapQr() {
        val fp = "ab".repeat(32)
        val lfp = "cd".repeat(32)
        val url = "https://10.35.183.84:5050/pair?token=tok_1234567890&v=2&name=DEV-LAPTOP&id=inst-1&fp=$fp&lfp=$lfp"
        val parsed = QrPairingPayload.parse(url)
        assertNotNull(parsed)
        assertEquals("https://10.35.183.84:5050", parsed!!.baseUrl)
        assertEquals("10.35.183.84", parsed.host)
        assertEquals(5050, parsed.port)
        assertEquals("tok_1234567890", parsed.token)
        assertEquals("2", parsed.protocolVersion)
        assertEquals("DEV-LAPTOP", parsed.serverName)
        assertEquals("inst-1", parsed.serverId)
        assertEquals(fp, parsed.caFingerprintHex)
        assertEquals(lfp, parsed.leafFingerprintHex)
    }

    @Test
    fun rejectsHttpOrInvalidToken() {
        assertNull(QrPairingPayload.parse("http://10.35.183.84:5050/pair?token=tok_1234567890"))
        assertNull(QrPairingPayload.parse("https://10.35.183.84:5050/pair?token=short"))
        assertNull(QrPairingPayload.parse("not-a-url"))
    }

    @Test
    fun ignoresMalformedFingerprints() {
        val parsed = QrPairingPayload.parse("https://10.0.0.2:5050/pair?token=tok_1234567890&fp=zzzz&lfp=1234")
        assertNotNull(parsed)
        assertNull(parsed!!.caFingerprintHex)
        assertNull(parsed.leafFingerprintHex)
    }

    @Test
    fun formatsFingerprintAndMetrics() {
        assertEquals("AA:BB:CC", TlsPinning.formatFingerprint("aabbcc"))
        assertEquals("512 B", formatByteSize(512))
        assertEquals("2.0 MB", formatByteSize(2L * 1024L * 1024L))
        assertEquals("245 ms", formatDurationMs(245))
        assertEquals("1.50 s", formatDurationMs(1500))
    }
}
