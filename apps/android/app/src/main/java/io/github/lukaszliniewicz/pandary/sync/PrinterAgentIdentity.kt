package io.github.lukaszliniewicz.pandary.sync

/** The legacy setting was scoped only by workspace and is never copied across accounts. */
internal const val LEGACY_PRINT_AGENT_SETTING_KEY = "printing_local_agent_id"

private const val QUALIFIED_PRINT_AGENT_SETTING_PREFIX =
    "printing_local_agent_id/v2"

/**
 * Stable local namespace for one server installation, workspace and account.
 * The mobile installation/device identity is intentionally not included: the
 * server can rebind this stable agent when a device registration rotates.
 */
internal fun printAgentSettingBaseKey(
    serverInstanceId: String,
    workspaceId: String,
    accountId: String,
): String = listOf(
    serverInstanceId.trim(),
    workspaceId.trim(),
    accountId.trim(),
).also { values ->
    require(values.all(String::isNotEmpty)) {
        "A print-agent namespace requires server, workspace and account identity"
    }
}.joinToString(
    separator = ":",
    prefix = "$QUALIFIED_PRINT_AGENT_SETTING_PREFIX:",
)

internal fun StoredServerSession.printAgentSettingBaseKey(): String = printAgentSettingBaseKey(
    serverInstanceId = requireNotNull(serverInstanceId?.trim()?.takeIf(String::isNotEmpty)) {
        "A print-agent namespace requires the server installation identity"
    },
    workspaceId = workspaceId,
    accountId = accountId,
)

internal data class PrintAgentAuthority(val settingKey: String, val canonicalDeviceId: String)

internal fun StoredServerSession.printAgentAuthority(
    expectedWorkspaceId: String,
): PrintAgentAuthority {
    require(workspaceId.trim() == expectedWorkspaceId.trim()) {
        "The print-agent session belongs to another workspace"
    }
    val canonicalDeviceId = deviceId.trim()
    require(canonicalDeviceId.isNotEmpty()) {
        "A print-agent authority requires the canonical server device identity"
    }
    return PrintAgentAuthority(
        settingKey = printAgentSettingBaseKey(),
        canonicalDeviceId = canonicalDeviceId,
    )
}

internal data class PrinterQueueAuthority(
    val serverInstanceId: String,
    val serverUrl: String,
    val workspaceId: String,
    val accountId: String,
    val deviceId: String,
)

internal fun StoredServerSession.printerQueueAuthority(): PrinterQueueAuthority {
    val printAgent = printAgentAuthority(workspaceId)
    return PrinterQueueAuthority(
        serverInstanceId = requireNotNull(serverInstanceId?.trim()?.takeIf(String::isNotEmpty)),
        serverUrl = PandaryPrinterApi.normalizeServerUrl(serverUrl),
        workspaceId = workspaceId.trim(),
        accountId = accountId.trim(),
        deviceId = printAgent.canonicalDeviceId,
    )
}
