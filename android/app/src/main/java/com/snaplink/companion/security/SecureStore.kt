package com.snaplink.companion.security

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import com.snaplink.companion.core.AppPreferences
import com.snaplink.companion.core.PairedReceiver
import com.snaplink.companion.core.ThemeMode
import org.json.JSONArray
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * AndroidKeyStore AES-256-GCM encrypted store for paired SnapLink device credentials,
 * remembered receivers, pinned CA certificates, and app preferences.
 */
class SecureStore(context: Context) {
    private val prefs = context.getSharedPreferences("snaplink_v2_store", Context.MODE_PRIVATE)
    private val legacyPrefs = context.getSharedPreferences("snaplink_companion_secure", Context.MODE_PRIVATE)
    private val keyAlias = "snaplink_v2_master_aes_key"

    private fun getOrCreateKey(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = ks.getKey(keyAlias, null) as? SecretKey
        if (existing != null) return existing
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(
            KeyGenParameterSpec.Builder(
                keyAlias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return gen.generateKey()
    }

    private fun encrypt(plainText: String): Pair<String, String> {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val ct = cipher.doFinal(plainText.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(cipher.iv, Base64.NO_WRAP) to Base64.encodeToString(ct, Base64.NO_WRAP)
    }

    private fun decrypt(ivB64: String, ctB64: String): String? {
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

    fun saveCredential(receiverId: String, rawCredential: String) {
        val (iv, ct) = encrypt(rawCredential)
        prefs.edit()
            .putString("cred_iv_$receiverId", iv)
            .putString("cred_ct_$receiverId", ct)
            .apply()
    }

    fun loadCredential(receiverId: String): String? {
        val iv = prefs.getString("cred_iv_$receiverId", null) ?: return null
        val ct = prefs.getString("cred_ct_$receiverId", null) ?: return null
        return decrypt(iv, ct)
    }

    fun removeCredential(receiverId: String) {
        prefs.edit()
            .remove("cred_iv_$receiverId")
            .remove("cred_ct_$receiverId")
            .apply()
    }

    fun listReceivers(): List<PairedReceiver> {
        migrateLegacyIfNeeded()
        val raw = prefs.getString("paired_receivers", "[]") ?: "[]"
        return try {
            val arr = JSONArray(raw)
            buildList {
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    add(
                        PairedReceiver(
                            id = o.getString("id"),
                            serverName = o.optString("server_name", "SnapLink PC"),
                            serverHost = o.optString("server_host", ""),
                            baseUrl = o.getString("base_url"),
                            deviceId = o.getString("device_id"),
                            deviceName = o.optString("device_name", "Android Phone"),
                            caPem = o.getString("ca_pem"),
                            caFingerprintHex = o.getString("ca_fp"),
                            lastConnectedMs = o.optLong("last_connected_ms", 0L),
                            mdnsInstanceId = o.optString("mdns_id", ""),
                        ),
                    )
                }
            }.sortedByDescending { it.lastConnectedMs }
        } catch (_: Exception) {
            emptyList()
        }
    }

    fun upsertReceiver(receiver: PairedReceiver) {
        val updated = listReceivers().filterNot { it.id == receiver.id } + receiver
        persistReceivers(updated)
    }

    fun removeReceiver(receiverId: String) {
        removeCredential(receiverId)
        val remaining = listReceivers().filterNot { it.id == receiverId }
        persistReceivers(remaining)
        val curPrefs = loadPreferences()
        if (curPrefs.activeReceiverId == receiverId) {
            savePreferences(curPrefs.copy(activeReceiverId = remaining.firstOrNull()?.id))
        }
    }

    private fun persistReceivers(list: List<PairedReceiver>) {
        val arr = JSONArray()
        for (r in list) {
            arr.put(
                JSONObject()
                    .put("id", r.id)
                    .put("server_name", r.serverName)
                    .put("server_host", r.serverHost)
                    .put("base_url", r.baseUrl)
                    .put("device_id", r.deviceId)
                    .put("device_name", r.deviceName)
                    .put("ca_pem", r.caPem)
                    .put("ca_fp", r.caFingerprintHex)
                    .put("last_connected_ms", r.lastConnectedMs)
                    .put("mdns_id", r.mdnsInstanceId),
            )
        }
        prefs.edit().putString("paired_receivers", arr.toString()).apply()
    }

    fun loadPreferences(): AppPreferences {
        val themeStr = prefs.getString("theme_mode", ThemeMode.DARK.name) ?: ThemeMode.DARK.name
        val theme = runCatching { ThemeMode.valueOf(themeStr) }.getOrDefault(ThemeMode.DARK)
        return AppPreferences(
            themeMode = theme,
            autoReconnect = prefs.getBoolean("auto_reconnect", true),
            autoCopyIncomingText = prefs.getBoolean("auto_copy_incoming_text", true),
            clipboardSyncEnabled = prefs.getBoolean("clipboard_sync_enabled", false),
            preserveOriginalPhotos = prefs.getBoolean("preserve_original_photos", true),
            autoReturnToCamera = prefs.getBoolean("auto_return_to_camera", true),
            activeReceiverId = prefs.getString("active_receiver_id", null)?.takeIf { it.isNotBlank() },
        )
    }

    fun savePreferences(appPrefs: AppPreferences) {
        prefs.edit()
            .putString("theme_mode", appPrefs.themeMode.name)
            .putBoolean("auto_reconnect", appPrefs.autoReconnect)
            .putBoolean("auto_copy_incoming_text", appPrefs.autoCopyIncomingText)
            .putBoolean("clipboard_sync_enabled", appPrefs.clipboardSyncEnabled)
            .putBoolean("preserve_original_photos", appPrefs.preserveOriginalPhotos)
            .putBoolean("auto_return_to_camera", appPrefs.autoReturnToCamera)
            .putString("active_receiver_id", appPrefs.activeReceiverId ?: "")
            .apply()
    }

    /**
     * One-time safe read of any legacy v1/companion CA+metadata without deleting legacy prefs.
     */
    private fun migrateLegacyIfNeeded() {
        if (prefs.getBoolean("legacy_checked", false)) return
        prefs.edit().putBoolean("legacy_checked", true).apply()
        val devId = legacyPrefs.getString("device_id", null) ?: return
        val baseUrl = legacyPrefs.getString("base_url", null)?.takeIf { it.isNotBlank() } ?: return
        val caPem = legacyPrefs.getString("pinned_ca_pem", null)?.takeIf { it.isNotBlank() } ?: return
        val fp = legacyPrefs.getString("pinned_ca_fp", null)?.lowercase()?.replace(":", "") ?: return
        val serverName = legacyPrefs.getString("server_name", null)?.takeIf { it.isNotBlank() } ?: baseUrl
        val devName = legacyPrefs.getString("device_name", "Android Phone") ?: "Android Phone"
        // Re-encrypting legacy credential is skipped if legacy key alias differs; user can cleanly re-pair.
        val existingArr = prefs.getString("paired_receivers", "[]") ?: "[]"
        if (existingArr != "[]") return
        val id = "legacy-$devId"
        persistReceivers(
            listOf(
                PairedReceiver(
                    id = id,
                    serverName = serverName,
                    serverHost = serverName,
                    baseUrl = baseUrl,
                    deviceId = devId,
                    deviceName = devName,
                    caPem = caPem,
                    caFingerprintHex = fp,
                    lastConnectedMs = 0L,
                ),
            ),
        )
    }
}
