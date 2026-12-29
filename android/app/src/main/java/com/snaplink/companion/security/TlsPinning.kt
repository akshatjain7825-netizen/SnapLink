package com.snaplink.companion.security

import okhttp3.ConnectionPool
import okhttp3.OkHttpClient
import java.io.ByteArrayInputStream
import java.io.IOException
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

class CertificateChangedException(message: String) : IOException(message)

/**
 * Strict TLS pinning utilities for SnapLink local HTTPS:
 * - During QR pairing bootstrap, pins exact leaf certificate SHA-256 (from the scanned QR)
 *   before downloading /api/v1/ca.crt, then verifies CA SHA-256 and cryptographic signature.
 * - For all subsequent requests, pins strictly to the verified SnapLink Local Root CA with
 *   standard hostname/SAN verification enabled. Never disables TLS verification.
 */
object TlsPinning {

    fun parseX509Pem(pemBytes: ByteArray): X509Certificate {
        val factory = CertificateFactory.getInstance("X.509")
        return factory.generateCertificate(ByteArrayInputStream(pemBytes)) as? X509Certificate
            ?: throw IllegalArgumentException("Invalid X.509 certificate PEM.")
    }

    fun sha256Hex(cert: X509Certificate): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(cert.encoded)
        return digest.joinToString("") { "%02x".format(it) }
    }

    fun formatFingerprint(hex: String): String {
        val clean = hex.trim().uppercase().replace(":", "")
        return clean.chunked(2).joinToString(":")
    }

    /**
     * Build a one-shot OkHttpClient strictly pinned to the QR-authenticated leaf cert fingerprint
     * (or CA cert fingerprint if the server sends the full chain).
     */
    fun buildBootstrapClient(
        expectedLeafFpHex: String?,
        expectedCaFpHex: String?,
    ): OkHttpClient {
        require(!expectedLeafFpHex.isNullOrBlank() || !expectedCaFpHex.isNullOrBlank()) {
            "QR pairing code lacks certificate trust fingerprint."
        }
        val cleanLeaf = expectedLeafFpHex?.lowercase()?.replace(":", "")
        val cleanCa = expectedCaFpHex?.lowercase()?.replace(":", "")

        val trustManager = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String) = Unit

            override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String) {
                if (chain.isEmpty()) throw CertificateException("Server presented empty certificate chain.")
                val leaf = chain[0]
                leaf.checkValidity()
                if (cleanLeaf != null) {
                    val actualLeafFp = sha256Hex(leaf)
                    if (actualLeafFp != cleanLeaf) {
                        throw CertificateChangedException(
                            "Receiver TLS certificate does not match the scanned QR code."
                        )
                    }
                    return
                }
                if (cleanCa != null) {
                    val matchingCa = chain.firstOrNull { sha256Hex(it) == cleanCa }
                        ?: throw CertificateChangedException(
                            "Receiver CA certificate does not match the scanned QR code."
                        )
                    matchingCa.checkValidity()
                    leaf.verify(matchingCa.publicKey)
                }
            }

            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }

        val sslContext = SSLContext.getInstance("TLS").apply {
            init(null, arrayOf(trustManager), null)
        }
        return OkHttpClient.Builder()
            .sslSocketFactory(sslContext.socketFactory, trustManager)
            .connectTimeout(8, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .writeTimeout(15, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build()
    }

    /**
     * Build a persistent OkHttpClient strictly trusting ONLY the pinned SnapLink Local Root CA.
     * Standard hostname/SAN verification remains active on every request.
     */
    fun buildCaPinnedClient(
        caPem: String,
        pool: ConnectionPool = ConnectionPool(4, 2, TimeUnit.MINUTES),
        readTimeoutSeconds: Long = 30,
    ): OkHttpClient {
        val caCert = parseX509Pem(caPem.toByteArray(Charsets.UTF_8))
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
        return OkHttpClient.Builder()
            .connectionPool(pool)
            .sslSocketFactory(sslContext.socketFactory, trustManager)
            .connectTimeout(6, TimeUnit.SECONDS)
            .readTimeout(readTimeoutSeconds, TimeUnit.SECONDS)
            .writeTimeout(60, TimeUnit.SECONDS)
            .retryOnConnectionFailure(true)
            .build()
    }
}
