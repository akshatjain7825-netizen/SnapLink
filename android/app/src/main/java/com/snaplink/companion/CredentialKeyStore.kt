package com.snaplink.companion

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Encrypts paired SnapLink device credentials at rest using AndroidKeyStore AES-256-GCM,
 * and stores non-secret receiver metadata (CA cert, fingerprint, device ID/name, endpoint).
 */
class CredentialKeyStore(context: Context) {
    data class PairingMetadata(
        val deviceId: String,
        val deviceName: String,
        val serverName: String,
        val baseUrl: String,
        val caFingerprintSha256: String,
    )

    private val prefs = context.getSharedPreferences("snaplink_companion_secure", Context.MODE_PRIVATE)
    private val alias = "snaplink_device_cred_key"

    private fun getOrCreateKey(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = ks.getKey(alias, null) as? SecretKey
        if (existing != null) return existing

        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(
            KeyGenParameterSpec.Builder(
                alias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build()
        )
        return gen.generateKey()
    }

    fun saveCredential(rawCredential: String) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = cipher.iv
        val ct = cipher.doFinal(rawCredential.toByteArray(Charsets.UTF_8))
        prefs.edit()
            .putString("cred_iv", Base64.encodeToString(iv, Base64.NO_WRAP))
            .putString("cred_ct", Base64.encodeToString(ct, Base64.NO_WRAP))
            .apply()
    }

    fun loadCredential(): String? {
        val ivB64 = prefs.getString("cred_iv", null) ?: return null
        val ctB64 = prefs.getString("cred_ct", null) ?: return null
        return try {
            val iv = Base64.decode(ivB64, Base64.NO_WRAP)
            val ct = Base64.decode(ctB64, Base64.NO_WRAP)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(128, iv))
            String(cipher.doFinal(ct), Charsets.UTF_8)
        } catch (_: Exception) {
            null
        }
    }

    fun savePinnedCaPem(pem: String, fingerprintSha256: String) {
        prefs.edit()
            .putString("pinned_ca_pem", pem.trim())
            .putString("pinned_ca_fp", fingerprintSha256.trim())
            .apply()
    }

    fun loadPinnedCaPem(): String? = prefs.getString("pinned_ca_pem", null)?.takeIf { it.isNotBlank() }

    fun loadPinnedCaFingerprint(): String? = prefs.getString("pinned_ca_fp", null)?.takeIf { it.isNotBlank() }

    fun savePairingMetadata(meta: PairingMetadata) {
        prefs.edit()
            .putString("device_id", meta.deviceId)
            .putString("device_name", meta.deviceName)
            .putString("server_name", meta.serverName)
            .putString("base_url", meta.baseUrl)
            .putString("pinned_ca_fp", meta.caFingerprintSha256)
            .apply()
    }

    fun loadPairingMetadata(): PairingMetadata? {
        val id = prefs.getString("device_id", null) ?: return null
        return PairingMetadata(
            deviceId = id,
            deviceName = prefs.getString("device_name", "Android Phone") ?: "Android Phone",
            serverName = prefs.getString("server_name", "") ?: "",
            baseUrl = prefs.getString("base_url", "") ?: "",
            caFingerprintSha256 = prefs.getString("pinned_ca_fp", "") ?: "",
        )
    }

    fun clearCredential() {
        prefs.edit()
            .remove("cred_iv")
            .remove("cred_ct")
            .remove("device_id")
            .remove("device_name")
            .remove("server_name")
            .remove("base_url")
            .apply()
    }

    fun clearAll() {
        prefs.edit().clear().apply()
    }
}
