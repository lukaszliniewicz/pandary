package io.github.lukaszliniewicz.pandary.ui

internal const val OWNER_SETUP_EMAIL_MAX_LENGTH = 320
internal const val OWNER_SETUP_PASSWORD_MIN_LENGTH = 10
internal const val OWNER_SETUP_PASSWORD_MAX_LENGTH = 1_024
internal const val OWNER_SETUP_TEXT_MAX_LENGTH = 160
internal const val OWNER_SETUP_CAPABILITY_MAX_LENGTH = 1_024

/**
 * A deliberately small client-side guard for the server's owner bootstrap
 * contract. The server remains authoritative; this only prevents an obvious
 * malformed submission from replacing an available setup state with a generic
 * terminal error.
 */
internal fun isValidOwnerSetupEmail(value: String): Boolean {
    val email = value.trim()
    if (email.isEmpty() || email.length > OWNER_SETUP_EMAIL_MAX_LENGTH ||
        email.any(Char::isWhitespace)
    ) {
        return false
    }
    if (email.count { it == '@' } != 1) return false
    val local = email.substringBefore('@')
    val domain = email.substringAfter('@')
    return local.isNotEmpty() &&
        domain.contains('.') &&
        !domain.startsWith('.') &&
        !domain.endsWith('.') &&
        domain.split('.').all(String::isNotEmpty)
}

internal fun isValidOwnerSetupPassword(value: String): Boolean =
    value.length in OWNER_SETUP_PASSWORD_MIN_LENGTH..OWNER_SETUP_PASSWORD_MAX_LENGTH

internal fun isValidOwnerSetupForm(
    email: String,
    password: String,
    displayName: String,
    workspaceName: String,
    bootstrapCapability: String?,
    setupCodeRequired: Boolean,
): Boolean = isValidOwnerSetupEmail(email) &&
    isValidOwnerSetupPassword(password) &&
    displayName.trim().length <= OWNER_SETUP_TEXT_MAX_LENGTH &&
    workspaceName.trim().length in 1..OWNER_SETUP_TEXT_MAX_LENGTH &&
    (
        !setupCodeRequired ||
            (bootstrapCapability?.trim()?.length ?: 0) in 1..OWNER_SETUP_CAPABILITY_MAX_LENGTH
        )
