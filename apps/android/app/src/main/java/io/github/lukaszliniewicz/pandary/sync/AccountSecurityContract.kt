package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.text.t
import java.time.Instant
import java.util.UUID
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class RemoteIdentitySession(
    val id: String,
    @SerialName("account_id") val accountId: String,
    @SerialName("account_email") val accountEmail: String,
    @SerialName("device_id") val deviceId: String?,
    @SerialName("device_name") val deviceName: String?,
    @SerialName("client_kind") val clientKind: String,
    @SerialName("created_at") val createdAt: String,
    @SerialName("last_used_at") val lastUsedAt: String?,
    @SerialName("expires_at") val expiresAt: String,
    @SerialName("refresh_expires_at") val refreshExpiresAt: String?,
    @SerialName("revoked_at") val revokedAt: String?,
    val current: Boolean,
)

@Serializable
data class RemoteIdentityDevice(
    val id: String,
    @SerialName("account_id") val accountId: String,
    @SerialName("account_email") val accountEmail: String,
    @SerialName("display_name") val displayName: String,
    val platform: String,
    @SerialName("app_version") val appVersion: String?,
    @SerialName("api_version") val apiVersion: String?,
    @SerialName("last_seen_at") val lastSeenAt: String?,
    @SerialName("revoked_at") val revokedAt: String?,
    @SerialName("created_at") val createdAt: String,
    val current: Boolean,
)

@Serializable
data class RemoteIdentitySessionPage(
    val items: List<RemoteIdentitySession>,
    val total: Int,
    @SerialName("next_cursor") val nextCursor: String?,
    @SerialName("has_more") val hasMore: Boolean,
)

@Serializable
data class RemoteIdentityDevicePage(
    val items: List<RemoteIdentityDevice>,
    val total: Int,
    @SerialName("next_cursor") val nextCursor: String?,
    @SerialName("has_more") val hasMore: Boolean,
)

/** Rows a page asks for, and pages the phone reads: the newest 1,000 of each register. */
internal const val ACCOUNT_SECURITY_PAGE_SIZE = 200
internal const val ACCOUNT_SECURITY_MAX_PAGES = 5

data class AccountSession(
    val id: String,
    val deviceName: String?,
    val clientKind: String,
    val createdAt: Long,
    val lastUsedAt: Long?,
    val expiresAt: Long,
    val refreshExpiresAt: Long?,
    val revokedAt: Long?,
    val current: Boolean,
)

data class AccountDevice(
    val id: String,
    val displayName: String,
    val platform: String,
    val appVersion: String?,
    val lastSeenAt: Long?,
    val revokedAt: Long?,
    val createdAt: Long,
    val current: Boolean,
)

data class AccountSecuritySnapshot(
    val sessions: List<AccountSession> = emptyList(),
    val devices: List<AccountDevice> = emptyList(),
)

internal fun accountSecuritySnapshot(
    accountId: String,
    sessions: List<RemoteIdentitySession>,
    devices: List<RemoteIdentityDevice>,
): AccountSecuritySnapshot {
    val canonicalAccountId = canonicalUuid(accountId, "account")
    val recordLimit = ACCOUNT_SECURITY_PAGE_SIZE * ACCOUNT_SECURITY_MAX_PAGES
    require(sessions.size <= recordLimit) { "The server returned too many sessions" }
    require(devices.size <= recordLimit) { "The server returned too many devices" }
    return AccountSecuritySnapshot(
        sessions = sessions.map { remote ->
            require(canonicalUuid(remote.accountId, "session account") == canonicalAccountId) {
                "The server returned another account's session"
            }
            require(remote.clientKind in setOf("web", "mobile")) {
                "The server returned an unsupported session kind"
            }
            AccountSession(
                id = canonicalUuid(remote.id, "session"),
                deviceName = remote.deviceName?.boundedLabel("device name"),
                clientKind = remote.clientKind,
                createdAt = instantMillis(remote.createdAt, "session creation time"),
                lastUsedAt = remote.lastUsedAt?.let { instantMillis(it, "session use time") },
                expiresAt = instantMillis(remote.expiresAt, "session expiry"),
                refreshExpiresAt = remote.refreshExpiresAt?.let {
                    instantMillis(it, "session refresh expiry")
                },
                revokedAt = remote.revokedAt?.let { instantMillis(it, "session revocation time") },
                current = remote.current,
            )
        },
        devices = devices.map { remote ->
            require(canonicalUuid(remote.accountId, "device account") == canonicalAccountId) {
                "The server returned another account's device"
            }
            AccountDevice(
                id = canonicalUuid(remote.id, "device"),
                displayName = remote.displayName.boundedLabel("device name"),
                platform = remote.platform.boundedLabel("device platform"),
                appVersion = remote.appVersion?.boundedLabel("app version"),
                lastSeenAt = remote.lastSeenAt?.let { instantMillis(it, "device seen time") },
                revokedAt = remote.revokedAt?.let { instantMillis(it, "device revocation time") },
                createdAt = instantMillis(remote.createdAt, "device creation time"),
                current = remote.current,
            )
        },
    )
}

internal fun canonicalIdentityId(value: String): String = canonicalUuid(value, "identity record")

internal fun revocableAccountSession(
    snapshot: AccountSecuritySnapshot,
    sessionId: String,
): AccountSession {
    val canonicalId = canonicalIdentityId(sessionId)
    val target = snapshot.sessions.singleOrNull { it.id == canonicalId }
        ?: throw IllegalArgumentException(t("That session is no longer available"))
    require(!target.current) { t("Sign out to end this phone's current session") }
    require(target.revokedAt == null) { t("That session is already revoked") }
    return target
}

internal fun revocableAccountDevice(
    snapshot: AccountSecuritySnapshot,
    deviceId: String,
    currentDeviceId: String,
): AccountDevice {
    val canonicalId = canonicalIdentityId(deviceId)
    val target = snapshot.devices.singleOrNull { it.id == canonicalId }
        ?: throw IllegalArgumentException(t("That device is no longer available"))
    require(!target.current && currentDeviceId != canonicalId) {
        t("Sign out to revoke this phone")
    }
    require(target.revokedAt == null) { t("That device is already revoked") }
    return target
}

private fun canonicalUuid(value: String, label: String): String {
    val parsed = runCatching { UUID.fromString(value) }
        .getOrElse { throw IllegalArgumentException("The server returned an invalid $label ID") }
        .toString()
    require(parsed == value) { "The server returned a non-canonical $label ID" }
    return parsed
}

private fun instantMillis(value: String, label: String): Long = runCatching {
    Instant.parse(value).toEpochMilli()
}.getOrElse { throw IllegalArgumentException("The server returned an invalid $label") }

private fun String.boundedLabel(label: String): String {
    val normalized = trim()
    require(normalized.isNotEmpty() && normalized.length <= MAX_ACCOUNT_SECURITY_LABEL_CHARS) {
        "The server returned an invalid $label"
    }
    return normalized
}

private const val MAX_ACCOUNT_SECURITY_LABEL_CHARS = 200
