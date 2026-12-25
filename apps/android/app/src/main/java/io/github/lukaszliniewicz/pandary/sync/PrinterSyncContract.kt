package io.github.lukaszliniewicz.pandary.sync

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

@Serializable
data class MobileDeviceRequest(
    val id: String,
    @SerialName("display_name") val displayName: String,
    val platform: String = "android",
    @SerialName("app_version") val appVersion: String? = null,
    @SerialName("api_version") val apiVersion: String? = "v1",
)

@Serializable
data class MobileLoginRequest(
    val email: String,
    val password: String,
    @SerialName("workspace_slug") val workspaceSlug: String? = null,
    @SerialName("client_kind") val clientKind: String = "mobile",
    val device: MobileDeviceRequest,
)

/** The second step of a sign-in: a code from an authenticator app, or a recovery code. */
@Serializable
data class MobileSecondFactorRequest(
    val challenge: String,
    val code: String,
    @SerialName("workspace_slug") val workspaceSlug: String? = null,
    @SerialName("client_kind") val clientKind: String = "mobile",
    val device: MobileDeviceRequest,
)

/**
 * The grant is intentionally supplied only for this single request.  It is a
 * short-lived bearer capability from a QR code, not a durable credential.
 */
@Serializable
data class MobilePairingGrantRedeemRequest(
    val grant: String,
    @SerialName("installation_id") val installationId: String,
    val device: MobileDeviceRequest,
)

/**
 * The mobile form of the first-owner request.  The setup capability is
 * deliberately not a property here: the API accepts it only as a transient
 * request header.
 */
@Serializable
data class MobileBootstrapRequest(
    val email: String,
    val password: String,
    @SerialName("display_name") val displayName: String? = null,
    @SerialName("workspace_name") val workspaceName: String,
    @SerialName("client_kind") val clientKind: String = "mobile",
    val device: MobileDeviceRequest,
)

enum class MobileBootstrapState(val wireValue: String) {
    BOOTSTRAPPED("bootstrapped"),
    AVAILABLE("available"),
    EXPIRED("expired"),
    CONSUMED("consumed"),
    REVOKED("revoked"),
    UNAVAILABLE("unavailable"),
    ;

    companion object {
        fun fromWire(value: String?): MobileBootstrapState? = entries.firstOrNull {
            it.wireValue == value
        }
    }
}

/**
 * A fail-closed domain view of the complete non-secret owner-setup status.
 * It is constructed from a raw JSON object rather than a defaulting DTO, so
 * an older, truncated, or contradictory response can never enable no-code
 * owner creation.
 */
class MobileBootstrapStatus private constructor(
    val bootstrapped: Boolean,
    val bootstrapTokenRequired: Boolean,
    val bootstrapAvailable: Boolean,
    val state: MobileBootstrapState,
    val expiresAt: String?,
    val installationId: String?,
    val canonicalOrigin: String?,
) {
    val acceptsOwnerCreation: Boolean
        get() = !bootstrapped && bootstrapAvailable && state == MobileBootstrapState.AVAILABLE

    fun isBoundTo(origin: String, instanceId: String): Boolean =
        canonicalOrigin.equals(origin, ignoreCase = true) &&
            installationId.equals(instanceId, ignoreCase = true)

    companion object {
        fun fromRaw(raw: JsonObject): MobileBootstrapStatus {
            val bootstrapped = raw.boolean("bootstrapped")
            val tokenRequired = raw.boolean("bootstrap_token_required")
            val available = raw.boolean("bootstrap_available")
            val state = MobileBootstrapState.fromWire(raw.string("bootstrap_state"))
            val expiresAt = raw.nullableString("expires_at")
            val installationId = raw.nullableString("installation_id")
            val canonicalOrigin = raw.nullableString("canonical_origin")

            if (
                bootstrapped == null ||
                tokenRequired == null ||
                available == null ||
                state == null ||
                expiresAt === InvalidNullableString ||
                installationId === InvalidNullableString ||
                canonicalOrigin === InvalidNullableString
            ) {
                return unavailable()
            }

            val expiry = expiresAt as String?
            val installation = installationId as String?
            val origin = canonicalOrigin as String?
            val capabilityState = state in CAPABILITY_STATES
            val internallyConsistent = when {
                bootstrapped ->
                    state == MobileBootstrapState.BOOTSTRAPPED && !tokenRequired && !available

                state == MobileBootstrapState.BOOTSTRAPPED -> false

                available != (state == MobileBootstrapState.AVAILABLE) -> false

                state == MobileBootstrapState.UNAVAILABLE -> expiry == null

                capabilityState -> expiry != null && installation != null && origin != null

                else -> false
            }
            if (!internallyConsistent) return unavailable()

            return MobileBootstrapStatus(
                bootstrapped = bootstrapped,
                bootstrapTokenRequired = tokenRequired,
                bootstrapAvailable = available,
                state = state,
                expiresAt = expiry,
                installationId = installation,
                canonicalOrigin = origin,
            )
        }

        fun unavailable(): MobileBootstrapStatus = MobileBootstrapStatus(
            bootstrapped = false,
            bootstrapTokenRequired = false,
            bootstrapAvailable = false,
            state = MobileBootstrapState.UNAVAILABLE,
            expiresAt = null,
            installationId = null,
            canonicalOrigin = null,
        )

        private fun JsonObject.boolean(name: String): Boolean? = (get(name) as? JsonPrimitive)
            ?.takeUnless(JsonPrimitive::isString)
            ?.booleanOrNull

        private fun JsonObject.string(name: String): String? = (get(name) as? JsonPrimitive)
            ?.takeIf(JsonPrimitive::isString)
            ?.content

        /** Returns a String?, or a private sentinel when the JSON shape is invalid. */
        private fun JsonObject.nullableString(name: String): Any? {
            val value = get(name) ?: return InvalidNullableString
            if (value is JsonNull) return null
            return (value as? JsonPrimitive)
                ?.takeIf(JsonPrimitive::isString)
                ?.content
                ?: InvalidNullableString
        }

        private object InvalidNullableString

        private val CAPABILITY_STATES = setOf(
            MobileBootstrapState.AVAILABLE,
            MobileBootstrapState.EXPIRED,
            MobileBootstrapState.CONSUMED,
            MobileBootstrapState.REVOKED,
        )
    }
}

@Serializable
data class RemoteAccount(
    val id: String,
    val email: String,
    @SerialName("display_name") val displayName: String? = null,
    @SerialName("must_change_password") val mustChangePassword: Boolean = false,
)

@Serializable
data class RemoteWorkspace(val id: String, val name: String, val slug: String)

@Serializable
data class MobileAuthResponse(
    val account: RemoteAccount,
    val workspace: RemoteWorkspace,
    @SerialName("device_id") val deviceId: String? = null,
    @SerialName("expires_at") val expiresAt: String,
    @SerialName("refresh_expires_at") val refreshExpiresAt: String? = null,
    val role: String = "member",
    @SerialName("access_token") val accessToken: String,
    @SerialName("refresh_token") val refreshToken: String? = null,
    @SerialName("token_type") val tokenType: String,
)

@Serializable
data class MobileWorkspaceMembership(
    val id: String,
    val name: String,
    val slug: String,
    val role: String,
    @SerialName("membership_id") val membershipId: String,
    @SerialName("membership_version") val membershipVersion: Int,
    val current: Boolean,
)

@Serializable
data class MobileWorkspaceSwitchRequest(@SerialName("workspace_id") val workspaceId: String)

@Serializable
data class MobileRefreshRequest(@SerialName("refresh_token") val refreshToken: String)

@Serializable
data class MobilePasswordChangeRequest(
    @SerialName("current_password") val currentPassword: String,
    @SerialName("new_password") val newPassword: String,
)

interface MobileAuthenticationApi {
    suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse
}

@Serializable
data class MobileSessionView(
    @SerialName("account_id") val accountId: String,
    @SerialName("workspace_id") val workspaceId: String,
    @SerialName("session_id") val sessionId: String,
    @SerialName("device_id") val deviceId: String?,
    val role: String = "member",
    @SerialName("client_kind") val clientKind: String = "mobile",
    @SerialName("expires_at") val expiresAt: String,
    val account: RemoteAccount,
    val workspace: RemoteWorkspace,
)

@Serializable
data class RemotePrinterMedia(
    val id: String,
    @SerialName("stable_key") val stableKey: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("media_type") val mediaType: String,
    val shape: String,
    @SerialName("width_mm") val widthMm: Double,
    @SerialName("height_mm") val heightMm: Double?,
    @SerialName("gap_mm") val gapMm: Double,
    @SerialName("preferred_rotation") val preferredRotation: String,
    @SerialName("source_catalog_key") val sourceCatalogKey: String?,
    @SerialName("archived_at") val archivedAt: String?,
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
)

@Serializable
data class RemoteLabelTemplate(
    val id: String,
    @SerialName("stable_key") val stableKey: String,
    val revision: Int,
    @SerialName("display_name") val displayName: String,
    @SerialName("layout_family") val layoutFamily: String,
    val specification: JsonObject,
    @SerialName("lifecycle_state") val lifecycleState: String,
    @SerialName("activated_at") val activatedAt: String?,
    @SerialName("retired_at") val retiredAt: String?,
    @SerialName("created_at") val createdAt: String,
)

@Serializable
data class RemotePrinterProfile(
    val id: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("catalog_model_key") val catalogModelKey: String,
    @SerialName("catalog_revision") val catalogRevision: String,
    @SerialName("media_profile_id") val mediaProfileId: String?,
    @SerialName("catalog_media_key") val catalogMediaKey: String?,
    @SerialName("assigned_agent_id") val assignedAgentId: String?,
    @SerialName("default_template_key") val defaultTemplateKey: String,
    @SerialName("default_template_revision") val defaultTemplateRevision: Int,
    @SerialName("setting_overrides") val settingOverrides: JsonObject,
    val version: Int,
    @SerialName("lifecycle_state") val lifecycleState: String,
    @SerialName("last_test_status") val lastTestStatus: String,
    @SerialName("last_tested_at") val lastTestedAt: String?,
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
)

@Serializable
data class RemotePrintingPolicy(
    val id: String,
    @SerialName("default_profile_id") val defaultProfileId: String?,
    @SerialName("default_template_key") val defaultTemplateKey: String,
    @SerialName("default_template_revision") val defaultTemplateRevision: Int,
    @SerialName("on_label_create") val onLabelCreate: String,
    @SerialName("default_copies") val defaultCopies: Int,
    val version: Int,
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
)

@Serializable
data class RemotePrintingConfiguration(
    @SerialName("schema_version") val schemaVersion: Int,
    @SerialName("catalog_revision") val catalogRevision: String,
    @SerialName("custom_media") val customMedia: List<RemotePrinterMedia>,
    val templates: List<RemoteLabelTemplate>,
    val profiles: List<RemotePrinterProfile>,
    val policy: RemotePrintingPolicy,
)

@Serializable
data class PrintAgentRegisterRequest(
    val id: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("catalog_revision") val catalogRevision: String,
    @SerialName("supported_driver_keys") val supportedDriverKeys: List<String>,
    val capabilities: JsonObject,
)

@Serializable
data class RemotePrintAgent(
    val id: String,
    @SerialName("device_id") val deviceId: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("catalog_revision") val catalogRevision: String,
    @SerialName("supported_driver_keys") val supportedDriverKeys: List<String>,
    val capabilities: JsonObject,
    val status: String,
    @SerialName("last_seen_at") val lastSeenAt: String?,
    @SerialName("revoked_at") val revokedAt: String?,
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
)

@Serializable
data class RemotePrintJob(
    val id: String,
    @SerialName("label_id") val labelId: String?,
    @SerialName("printer_profile_id") val printerProfileId: String?,
    @SerialName("target_agent_id") val targetAgentId: String?,
    @SerialName("client_operation_id") val clientOperationId: String,
    val kind: String,
    val copies: Int,
    val state: String,
    @SerialName("document_snapshot") val documentSnapshot: JsonObject,
    @SerialName("template_snapshot") val templateSnapshot: JsonObject,
    @SerialName("media_snapshot") val mediaSnapshot: JsonObject,
    @SerialName("profile_snapshot") val profileSnapshot: JsonObject,
    @SerialName("content_sha256") val contentSha256: String,
    @SerialName("attempt_count") val attemptCount: Int,
    @SerialName("printed_at") val printedAt: String?,
    @SerialName("last_error_code") val lastErrorCode: String?,
    @SerialName("last_error_detail") val lastErrorDetail: String?,
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
)

@Serializable
data class RemoteClaimedPrintJob(
    val job: RemotePrintJob,
    @SerialName("lease_token") val leaseToken: String,
    @SerialName("lease_expires_at") val leaseExpiresAt: String,
)

@Serializable
data class PrintJobClaimRequest(
    val limit: Int = 1,
    @SerialName("lease_seconds") val leaseSeconds: Int = 300,
)

@Serializable
data class PrintAttemptStartRequest(
    val id: String,
    @SerialName("lease_token") val leaseToken: String,
    @SerialName("driver_key") val driverKey: String,
    @SerialName("driver_version") val driverVersion: String,
)

@Serializable
data class PrintAttemptTransitionRequest(
    @SerialName("lease_token") val leaseToken: String,
    val state: String,
)

@Serializable
data class PrintAttemptFinishRequest(
    @SerialName("lease_token") val leaseToken: String,
    val state: String,
    @SerialName("bytes_sent") val bytesSent: Int,
    @SerialName("completion_confidence") val completionConfidence: String,
    val retryable: Boolean = false,
    @SerialName("error_code") val errorCode: String? = null,
    @SerialName("error_detail") val errorDetail: String? = null,
    val diagnostics: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class RemotePrintAttempt(
    val id: String,
    @SerialName("job_id") val jobId: String,
    @SerialName("agent_id") val agentId: String?,
    val sequence: Int,
    val state: String,
    @SerialName("driver_key") val driverKey: String,
    @SerialName("driver_version") val driverVersion: String,
    @SerialName("started_at") val startedAt: String,
    @SerialName("finished_at") val finishedAt: String?,
    @SerialName("bytes_sent") val bytesSent: Int,
    @SerialName("completion_confidence") val completionConfidence: String,
    @SerialName("error_code") val errorCode: String?,
    @SerialName("error_detail") val errorDetail: String?,
    val diagnostics: JsonObject,
)

interface PrinterQueueApi {
    suspend fun heartbeatAgent(agentId: String): RemotePrintAgent

    suspend fun claimJobs(
        agentId: String,
        request: PrintJobClaimRequest,
    ): List<RemoteClaimedPrintJob>

    suspend fun startAttempt(jobId: String, request: PrintAttemptStartRequest): RemotePrintAttempt

    suspend fun transitionAttempt(
        jobId: String,
        attemptId: String,
        request: PrintAttemptTransitionRequest,
    ): RemotePrintJob

    suspend fun finishAttempt(
        jobId: String,
        attemptId: String,
        request: PrintAttemptFinishRequest,
    ): RemotePrintJob
}

@Serializable
data class RemotePrinterProfileCreate(
    val id: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("catalog_model_key") val catalogModelKey: String,
    @SerialName("media_profile_id") val mediaProfileId: String?,
    @SerialName("catalog_media_key") val catalogMediaKey: String?,
    @SerialName("assigned_agent_id") val assignedAgentId: String?,
    @SerialName("default_template_key") val defaultTemplateKey: String,
    @SerialName("default_template_revision") val defaultTemplateRevision: Int,
    @SerialName("setting_overrides") val settingOverrides: JsonObject,
)

@Serializable
data class RemotePrinterProfilePatch(
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("display_name") val displayName: String,
    @SerialName("catalog_model_key") val catalogModelKey: String,
    @SerialName("media_profile_id") val mediaProfileId: String?,
    @SerialName("catalog_media_key") val catalogMediaKey: String?,
    @SerialName("assigned_agent_id") val assignedAgentId: String?,
    @SerialName("default_template_key") val defaultTemplateKey: String,
    @SerialName("default_template_revision") val defaultTemplateRevision: Int,
    @SerialName("setting_overrides") val settingOverrides: JsonObject,
)
