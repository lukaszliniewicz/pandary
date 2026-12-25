package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

data class StoredServerSession(
    val serverUrl: String,
    val accessToken: String,
    val expiresAt: Long,
    val accountEmail: String,
    val workspaceName: String,
    val accountId: String = "",
    val workspaceId: String = "",
    val deviceId: String = "",
    val refreshToken: String? = null,
    val refreshExpiresAt: Long? = null,
    val role: String = "member",
    val mustChangePassword: Boolean = false,
    val serverInstanceId: String? = null,
    /** Non-secret TLS policy; legacy sessions retain the pairing-aware default. */
    val trust: MobileLoginTrust = MobileLoginTrust.ExistingPairingOrPlatform,
)

internal fun mobileLoginTrustFromStoredValue(value: String?): MobileLoginTrust = when (value) {
    null -> MobileLoginTrust.ExistingPairingOrPlatform

    else -> MobileLoginTrust.entries.firstOrNull { it.name == value }
        ?: throw IllegalArgumentException("Stored mobile trust policy is not recognized")
}

private data class EncryptedValue(val ciphertext: String, val iv: String)

class SecureSessionStore(context: Context) {
    private val preferences = context.applicationContext.getSharedPreferences(
        "pandary_secure_session",
        Context.MODE_PRIVATE,
    )

    fun save(value: StoredServerSession) {
        val access = encrypt(value.accessToken)
        val editor = preferences.edit()
            .putString(SERVER_URL, value.serverUrl)
            .putString(TOKEN_CIPHERTEXT, access.ciphertext)
            .putString(TOKEN_IV, access.iv)
            .putLong(EXPIRES_AT, value.expiresAt)
            .putString(ACCOUNT_EMAIL, value.accountEmail)
            .putString(WORKSPACE_NAME, value.workspaceName)
            .putString(ACCOUNT_ID, value.accountId)
            .putString(WORKSPACE_ID, value.workspaceId)
            .putString(DEVICE_ID, value.deviceId)
            .putString(ROLE, value.role)
            .putBoolean(MUST_CHANGE_PASSWORD, value.mustChangePassword)
            .putString(TRUST, value.trust.name)
        if (value.serverInstanceId == null) {
            editor.remove(SERVER_INSTANCE_ID)
        } else {
            editor.putString(SERVER_INSTANCE_ID, value.serverInstanceId)
        }
        if (value.refreshToken == null || value.refreshExpiresAt == null) {
            editor
                .remove(REFRESH_CIPHERTEXT)
                .remove(REFRESH_IV)
                .remove(REFRESH_EXPIRES_AT)
        } else {
            val refresh = encrypt(value.refreshToken)
            editor
                .putString(REFRESH_CIPHERTEXT, refresh.ciphertext)
                .putString(REFRESH_IV, refresh.iv)
                .putLong(REFRESH_EXPIRES_AT, value.refreshExpiresAt)
        }
        if (!editor.commit()) {
            throw IOException(t("Could not persist the mobile session"))
        }
    }

    fun load(): StoredServerSession? = runCatching {
        val serverUrl = preferences.getString(SERVER_URL, null) ?: return null
        val refreshCiphertext = preferences.getString(REFRESH_CIPHERTEXT, null)
        val refreshIv = preferences.getString(REFRESH_IV, null)
        StoredServerSession(
            serverUrl = serverUrl,
            accessToken = decrypt(TOKEN_CIPHERTEXT, TOKEN_IV) ?: return null,
            expiresAt = preferences.getLong(EXPIRES_AT, 0),
            accountEmail = preferences.getString(ACCOUNT_EMAIL, "").orEmpty(),
            workspaceName = preferences.getString(WORKSPACE_NAME, "").orEmpty(),
            accountId = preferences.getString(ACCOUNT_ID, "").orEmpty(),
            workspaceId = preferences.getString(WORKSPACE_ID, "").orEmpty(),
            deviceId = preferences.getString(DEVICE_ID, "").orEmpty(),
            refreshToken = if (refreshCiphertext != null && refreshIv != null) {
                decrypt(REFRESH_CIPHERTEXT, REFRESH_IV)
            } else {
                null
            },
            refreshExpiresAt = preferences.getLong(REFRESH_EXPIRES_AT, 0)
                .takeIf { it > 0 },
            role = preferences.getString(ROLE, "member").orEmpty().ifBlank { "member" },
            mustChangePassword = preferences.getBoolean(MUST_CHANGE_PASSWORD, false),
            serverInstanceId = preferences.getString(SERVER_INSTANCE_ID, null),
            trust = mobileLoginTrustFromStoredValue(preferences.getString(TRUST, null)),
        )
    }.getOrElse {
        clear()
        null
    }

    fun clear() {
        if (!preferences.edit().clear().commit()) {
            throw IOException(t("Could not clear the mobile session"))
        }
    }

    private fun encrypt(value: String): EncryptedValue {
        val cipher = Cipher.getInstance(CIPHER_TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, encryptionKey())
        val encrypted = cipher.doFinal(value.encodeToByteArray())
        return EncryptedValue(
            ciphertext = Base64.encodeToString(encrypted, Base64.NO_WRAP),
            iv = Base64.encodeToString(cipher.iv, Base64.NO_WRAP),
        )
    }

    private fun decrypt(ciphertextKey: String, ivKey: String): String? {
        val ciphertext = preferences.getString(ciphertextKey, null) ?: return null
        val iv = preferences.getString(ivKey, null) ?: return null
        val cipher = Cipher.getInstance(CIPHER_TRANSFORMATION)
        cipher.init(
            Cipher.DECRYPT_MODE,
            encryptionKey(),
            GCMParameterSpec(128, Base64.decode(iv, Base64.NO_WRAP)),
        )
        return cipher.doFinal(Base64.decode(ciphertext, Base64.NO_WRAP)).decodeToString()
    }

    private fun encryptionKey(): SecretKey {
        val keyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setUserAuthenticationRequired(false)
                .build(),
        )
        return generator.generateKey()
    }

    companion object {
        private const val KEYSTORE = "AndroidKeyStore"
        private const val KEY_ALIAS = "pandary.mobile.session.v1"
        private const val CIPHER_TRANSFORMATION = "AES/GCM/NoPadding"
        private const val SERVER_URL = "server_url"
        private const val TOKEN_CIPHERTEXT = "token_ciphertext"
        private const val TOKEN_IV = "token_iv"
        private const val REFRESH_CIPHERTEXT = "refresh_ciphertext"
        private const val REFRESH_IV = "refresh_iv"
        private const val EXPIRES_AT = "expires_at"
        private const val REFRESH_EXPIRES_AT = "refresh_expires_at"
        private const val ACCOUNT_EMAIL = "account_email"
        private const val WORKSPACE_NAME = "workspace_name"
        private const val ACCOUNT_ID = "account_id"
        private const val WORKSPACE_ID = "workspace_id"
        private const val DEVICE_ID = "device_id"
        private const val ROLE = "role"
        private const val MUST_CHANGE_PASSWORD = "must_change_password"
        private const val SERVER_INSTANCE_ID = "server_instance_id"
        private const val TRUST = "trust"
    }
}
