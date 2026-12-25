package io.github.lukaszliniewicz.pandary.domain

import kotlinx.serialization.Serializable

/** Active server metadata used to label and validate local location kinds. */
@Serializable
data class NodeKindDefinition(
    val id: String,
    val key: String,
    val displayName: String,
    val icon: String? = null,
    val suggestsChildren: Boolean = false,
    val labelByDefault: Boolean = false,
    val usuallyPortable: Boolean = false,
    val isStructural: Boolean = false,
    val version: Int = 1,
) {
    val isContainer: Boolean
        get() = suggestsChildren || isStructural
}
