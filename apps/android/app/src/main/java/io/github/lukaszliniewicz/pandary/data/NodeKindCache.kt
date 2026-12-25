package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.domain.isValidNodeKindKey
import java.io.ByteArrayOutputStream
import java.io.DataOutputStream
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** Encoding and validation for the authority/workspace-scoped node-kind setting. */
internal object NodeKindCache {
    private const val MAX_DEFINITIONS = 1_000
    private const val SETTING_PREFIX = "active_node_kinds:v1:"

    private val json = Json {
        encodeDefaults = true
        ignoreUnknownKeys = true
    }

    fun settingKey(authorityKey: String, workspaceId: String): String {
        val authority = authorityKey.trim()
        val workspace = workspaceId.trim()
        require(authority.isNotEmpty()) { "An authority identity is required for node kinds." }
        require(workspace.isNotEmpty()) { "A workspace identity is required for node kinds." }
        val authorityBytes = authority.toByteArray(StandardCharsets.UTF_8)
        val workspaceBytes = workspace.toByteArray(StandardCharsets.UTF_8)
        val encoded = ByteArrayOutputStream().use { bytes ->
            DataOutputStream(bytes).use { output ->
                output.writeInt(authorityBytes.size)
                output.write(authorityBytes)
                output.writeInt(workspaceBytes.size)
                output.write(workspaceBytes)
            }
            bytes.toByteArray()
        }
        val digest = MessageDigest.getInstance("SHA-256").digest(encoded)
            .joinToString(separator = "") { byte -> "%02x".format(byte.toInt() and 0xff) }
        return "$SETTING_PREFIX$digest"
    }

    fun validate(definitions: List<NodeKindDefinition>): List<NodeKindDefinition> {
        require(definitions.size <= MAX_DEFINITIONS) {
            "Pandary returned too many node kinds."
        }
        require(
            definitions.all { definition ->
                definition.id.isNotBlank() &&
                    definition.displayName.isNotBlank() &&
                    isValidNodeKindKey(definition.key) &&
                    definition.version >= 1
            },
        ) {
            "Pandary returned an invalid node kind."
        }
        require(definitions.map(NodeKindDefinition::key).distinct().size == definitions.size) {
            "Pandary returned duplicate active node kinds."
        }
        return definitions
    }

    fun encode(definitions: List<NodeKindDefinition>): String =
        json.encodeToString(validate(definitions))

    fun decodeOrEmpty(value: String?): List<NodeKindDefinition> {
        if (value == null) return emptyList()
        return runCatching {
            validate(json.decodeFromString<List<NodeKindDefinition>>(value))
        }.getOrDefault(emptyList())
    }
}
