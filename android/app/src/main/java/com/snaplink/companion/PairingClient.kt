package com.snaplink.companion

import org.json.JSONObject
import java.io.ByteArrayInputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * HTTPS pairing client integrating with SnapLink's existing /api/v1/pair/info and
 * /api/v1/pair/complete endpoints using a strictly pinned local Root CA certificate.
 * Never disables TLS verification or hostname checks.
 */
class PairingClient {
    data class ParsedQrUrl(
        val baseUrl: String,
        val token: String,
        val isHttps: Boolean,
    )

    data class PairResult(
        val deviceId: String,
        val deviceName: String,
        val serverName: String,
        val baseUrl: String,
        val rawCredential: String,
        val caFingerprintSha256: String,
    )

    fun parsePairingUrl(rawInput: String): ParsedQrUrl {
        val trimmed = rawInput.trim()
        require(trimmed.isNotEmpty()) { "Pairing URL is empty." }
        val url = URL(trimmed)
        val scheme = url.protocol.lowercase()
        require(scheme == "https") {
            "Only HTTPS pairing URLs are permitted (got '$scheme')."
        }
        val query = url.query ?: throw IllegalArgumentException("Pairing URL is missing ?token= parameter.")
        val token = query.split("&")
            .mapNotNull { part ->
                val kv = part.split("=", limit = 2)
                if (kv.size == 2 && kv[0] == "token" && kv[1].isNotBlank()) kv[1] else null
            }
            .firstOrNull()
            ?: throw IllegalArgumentException("Pairing URL is missing a valid token.")
        val portPart = if (url.port > 0) ":${url.port}" else ""
        val baseUrl = "$scheme://${url.host}$portPart"
        return ParsedQrUrl(baseUrl = baseUrl, token = token, isHttps = true)
    }

    fun parseAndFingerprintCa(pemBytes: ByteArray): Pair<X509Certificate, String> {
        val factory = CertificateFactory.getInstance("X.509")
        val cert = factory.generateCertificate(ByteArrayInputStream(pemBytes)) as? X509Certificate
            ?: throw IllegalArgumentException("Selected file is not a valid X.509 CA certificate.")
        val digest = MessageDigest.getInstance("SHA-256").digest(cert.encoded)
        val fp = digest.joinToString(":") { "%02X".format(it) }
        return cert to fp
    }

    private fun buildPinnedSslContext(caCert: X509Certificate): Pair<SSLContext, X509TrustManager> {
        val ks = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null, null)
            setCertificateEntry("snaplink-local-ca", caCert)
        }
        val tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply {
            init(ks)
        }
        val trustManager = tmf.trustManagers.filterIsInstance<X509TrustManager>().firstOrNull()
            ?: throw IOException("No X509TrustManager available for pinned CA.")
        val sslContext = SSLContext.getInstance("TLS").apply {
            init(null, arrayOf(trustManager), null)
        }
        return sslContext to trustManager
    }

    @Throws(IOException::class)
    fun pairWithPinnedCa(
        qrUrl: String,
        caPemBytes: ByteArray,
        deviceName: String,
    ): PairResult {
        val parsed = parsePairingUrl(qrUrl)
        val (caCert, fingerprint) = parseAndFingerprintCa(caPemBytes)
        val (sslContext, _) = buildPinnedSslContext(caCert)

        // 1. Validate token and inspect receiver identity over verified HTTPS
        val infoConn = (URL("${parsed.baseUrl}/api/v1/pair/info?token=${parsed.token}").openConnection() as HttpsURLConnection).apply {
            sslSocketFactory = sslContext.socketFactory
            connectTimeout = 8000
            readTimeout = 8000
            requestMethod = "GET"
            setRequestProperty("X-SnapLink-Protocol", "1.0")
        }
        val serverName: String
        try {
            val code = infoConn.responseCode
            val body = (if (code in 200..299) infoConn.inputStream else infoConn.errorStream)
                ?.bufferedReader()?.use { it.readText() } ?: "{}"
            val json = JSONObject(body)
            if (code !in 200..299 || !json.optBoolean("valid", false)) {
                throw IOException(json.optString("error", "Pairing token invalid or expired (HTTP $code)."))
            }
            serverName = json.optString("server_name", parsed.baseUrl)
        } finally {
            infoConn.disconnect()
        }

        // 2. Complete pairing (blocks until approved on Windows receiver dialog)
        val completeConn = (URL("${parsed.baseUrl}/api/v1/pair/complete").openConnection() as HttpsURLConnection).apply {
            sslSocketFactory = sslContext.socketFactory
            connectTimeout = 10000
            readTimeout = 65000 // matches Windows 60s approval timeout
            requestMethod = "POST"
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("X-SnapLink-Protocol", "1.0")
        }
        try {
            val reqBody = JSONObject()
                .put("token", parsed.token)
                .put("device_name", deviceName.trim().ifEmpty { "Android Phone" })
                .toString()
                .toByteArray(Charsets.UTF_8)
            completeConn.outputStream.use { it.write(reqBody) }

            val code = completeConn.responseCode
            val body = (if (code in 200..299) completeConn.inputStream else completeConn.errorStream)
                ?.bufferedReader()?.use { it.readText() } ?: "{}"
            val json = JSONObject(body)
            if (code !in 200..299) {
                throw IOException(json.optString("error_message", "Pairing rejected (HTTP $code)."))
            }

            val rawCredential = extractDeviceCookie(completeConn)
                ?: throw IOException("Receiver did not return the snaplink_device credential cookie.")

            return PairResult(
                deviceId = json.getString("device_id"),
                deviceName = json.optString("device_name", deviceName),
                serverName = serverName,
                baseUrl = parsed.baseUrl,
                rawCredential = rawCredential,
                caFingerprintSha256 = fingerprint,
            )
        } finally {
            completeConn.disconnect()
        }
    }

    private fun extractDeviceCookie(conn: HttpURLConnection): String? {
        val setCookies = conn.headerFields["Set-Cookie"] ?: conn.headerFields["set-cookie"] ?: return null
        for (header in setCookies) {
            val firstPair = header.substringBefore(";").trim()
            if (firstPair.startsWith("snaplink_device=")) {
                val value = firstPair.removePrefix("snaplink_device=").trim()
                if (value.isNotEmpty()) return value
            }
        }
        return null
    }
}
