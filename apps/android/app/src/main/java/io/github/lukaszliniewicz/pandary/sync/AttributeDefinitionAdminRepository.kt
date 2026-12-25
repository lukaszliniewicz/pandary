package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.data.collectionAuthorityKey
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.text.t
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

/**
 * Online-only administrator operations for property schema.  This deliberately
 * has no outbox: unlike a node value, a definition changes the validation contract
 * for every client and cannot be merged safely after an offline interval.
 */
class AttributeDefinitionAdminRepository(
    private val database: PandaryDatabase,
    private val repository: PandaryRepository,
    private val sessionManager: MobileSessionManager,
    private val attributeDefinitionCacheCoordinator: AttributeDefinitionCacheCoordinator =
        AttributeDefinitionCacheCoordinator(database),
    private val apiFactory: (StoredServerSession) -> AttributeDefinitionAdminApi = { session ->
        PandaryPrinterApi(
            session.serverUrl,
            session.accessToken,
            client = clientForStoredServerSession(session),
            serverInstanceId = session.serverInstanceId,
        )
    },
) {
    private val mutex = Mutex()
    private val mutableState = MutableStateFlow(AttributeDefinitionAdminState())
    val state = mutableState.asStateFlow()

    /** Reloads lifecycle history, active kind choices, and the active Room cache. */
    suspend fun refresh() = mutex.withLock {
        mutableState.value = mutableState.value.copy(loading = true, error = null, busy = false)
        val session = sessionOrPublishFailure() ?: return@withLock
        try {
            executeWithSessionRetry(session) { api, currentSession ->
                refreshAuthoritativeState(api, currentSession)
            }.value
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            publishFailure(error)
            throw error
        }
    }

    suspend fun create(request: AttributeDefinitionCreateRequest): RemoteAttributeDefinition =
        mutate {
                api,
                _,
            ->
            validateCreate(request, mutableState.value.nodeKinds)
            api.createAttributeDefinition(request)
        }

    suspend fun revise(
        definitionId: String,
        request: AttributeDefinitionRevisionRequest,
    ): RemoteAttributeDefinition = mutate { api, _ ->
        validateCanonicalId(definitionId)
        val current = mutableState.value.definitions.firstOrNull { it.id == definitionId }
            ?: throw AttributeDefinitionAdministrationException(
                t("Refresh properties before revising a definition."),
            )
        validateRevisionRequest(request, current, mutableState.value.nodeKinds)
        api.createAttributeDefinitionRevision(definitionId, request)
    }

    suspend fun retire(definitionId: String, expectedRevision: Int): RemoteAttributeDefinition =
        mutate { api, _ ->
            validateCanonicalId(definitionId)
            require(expectedRevision >= 1) { t("Property revision is invalid.") }
            api.retireAttributeDefinition(
                definitionId,
                AttributeDefinitionLifecycleRequest(expectedRevision),
            )
        }

    suspend fun restore(definitionId: String, expectedRevision: Int): RemoteAttributeDefinition =
        mutate { api, _ ->
            validateCanonicalId(definitionId)
            require(expectedRevision >= 1) { t("Property revision is invalid.") }
            api.restoreAttributeDefinition(
                definitionId,
                AttributeDefinitionLifecycleRequest(expectedRevision),
            )
        }

    private suspend fun mutate(
        action: suspend (
            AttributeDefinitionAdminApi,
            StoredServerSession,
        ) -> RemoteAttributeDefinition,
    ): RemoteAttributeDefinition = mutex.withLock {
        val session = sessionOrPublishFailure() ?: throw AttributeDefinitionAdministrationException(
            mutableState.value.error ?: t("Property administration is unavailable."),
        )
        mutableState.value = mutableState.value.copy(loading = false, busy = true, error = null)
        try {
            val mutation = executeWithSessionRetry(session) { api, currentSession ->
                action(api, currentSession)
            }
            // Do not wrap mutation + refresh in one credential retry. A POST can
            // commit successfully just before the following GET receives 401; in
            // that case replaying the POST would manufacture a false conflict.
            try {
                executeWithSessionRetry(mutation.session) { api, currentSession ->
                    // The mutation response is not a cache substitute and may
                    // legitimately reference an archived archetype in historical
                    // lifecycle data. Refresh and validate both authoritative views
                    // before publishing or returning it.
                    refreshAuthoritativeState(api, currentSession)
                }.value
            } catch (refreshError: Throwable) {
                refreshError.rethrowIfCancellation()
                // The server already acknowledged the mutation. Report that fact
                // instead of making the person retry a committed, non-idempotent
                // lifecycle request. A later explicit refresh repairs the cache.
                publishFailure(refreshError, duringMutation = true)
                mutableState.value = mutableState.value.copy(
                    error = t(
                        "The property change was accepted, but Pandary could not refresh the latest definitions. Reconnect and refresh before making another change.",
                    ),
                )
            }
            mutation.value
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409) {
                // Keep the UI's draft untouched; only replace authoritative
                // generations so the person can deliberately retry.
                val refreshAttempt = runCatching {
                    executeWithSessionRetry(session) { api, currentSession ->
                        refreshAuthoritativeState(api, currentSession)
                    }.value
                }
                refreshAttempt.exceptionOrNull()?.rethrowIfCancellation()
                mutableState.value = mutableState.value.copy(
                    loading = false,
                    busy = false,
                    error = t(
                        "Pandary changed this property. Review the current revision and retry.",
                    ),
                )
                throw AttributeDefinitionConflictException()
            }
            publishFailure(error, duringMutation = true)
            throw error
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            publishFailure(error, duringMutation = true)
            throw error
        }
    }

    private suspend fun <T> executeWithSessionRetry(
        source: StoredServerSession,
        action: suspend (AttributeDefinitionAdminApi, StoredServerSession) -> T,
    ): SessionActionResult<T> {
        try {
            return SessionActionResult(action(apiFactory(source), source), source)
        } catch (error: PandaryApiException) {
            if (error.statusCode != 401) throw error
            val refreshed = sessionManager.refreshAfterUnauthorized(source.accessToken)
                ?: throw error
            if (refreshed.mustChangePassword) {
                throw AttributeDefinitionPasswordChangeRequiredException()
            }
            if (!refreshed.role.isPropertyAdministrator()) {
                throw PandaryApiException(
                    403,
                    t("An owner or administrator must manage shared properties."),
                )
            }
            return SessionActionResult(action(apiFactory(refreshed), refreshed), refreshed)
        }
    }

    private suspend fun sessionOrPublishFailure(): StoredServerSession? {
        val session = try {
            sessionManager.activeSession()
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            publishFailure(error)
            return null
        }
        if (session == null) {
            mutableState.value = mutableState.value.copy(
                access = AttributeDefinitionAdminAccess.SignInRequired,
                loading = false,
                busy = false,
                error = t("Sign in to manage shared properties."),
            )
            return null
        }
        if (session.mustChangePassword) {
            mutableState.value = mutableState.value.copy(
                access = AttributeDefinitionAdminAccess.SignInRequired,
                loading = false,
                busy = false,
                error = t("Change the temporary account password before managing properties."),
            )
            return null
        }
        if (!session.role.isPropertyAdministrator()) {
            mutableState.value = mutableState.value.copy(
                access = AttributeDefinitionAdminAccess.AdministratorRequired,
                loading = false,
                busy = false,
                error = null,
            )
            return null
        }
        if (session.workspaceId.isBlank()) {
            mutableState.value = mutableState.value.copy(
                access = AttributeDefinitionAdminAccess.Offline,
                loading = false,
                busy = false,
                error = t(
                    "The active server session has no workspace identity. Reconnect and try again.",
                ),
            )
            return null
        }
        return session
    }

    private suspend fun refreshAuthoritativeState(
        api: AttributeDefinitionAdminApi,
        session: StoredServerSession,
    ) {
        val managedNodeKinds = api.managedNodeKinds().also(::validateManagedNodeKinds)
        val activeNodeKinds = api.nodeKinds().also { active ->
            validateActiveNodeKinds(active, managedNodeKinds)
        }
        val managed = api.managedAttributeDefinitions().also { definitions ->
            validateManagedDefinitions(definitions, managedNodeKinds)
        }
        // Only now replace Room. A malformed response leaves the last safe active
        // generation available to ordinary offline-first editors. The coordinator
        // also holds the lock across this fetch so background sync cannot write an
        // older response after this administration refresh.
        repository.activateWorkspace(session.workspaceId, session.collectionAuthorityKey())
        attributeDefinitionCacheCoordinator.refresh(session.workspaceId) {
            api.attributeDefinitions().also { definitions ->
                validateActiveDefinitions(definitions, managedNodeKinds)
            }
        }
        mutableState.value = AttributeDefinitionAdminState(
            access = AttributeDefinitionAdminAccess.Allowed,
            definitions = managed,
            nodeKinds = activeNodeKinds,
        )
    }

    /**
     * A failed change in a session already allowed to administer keeps the editor
     * open with the real message (a validation error, a 422, a dropped connection);
     * only loading failures fall back to the offline card.
     */
    private fun publishFailure(error: Throwable, duringMutation: Boolean = false) {
        val current = mutableState.value.access
        val access = when {
            error is AttributeDefinitionPasswordChangeRequiredException ->
                AttributeDefinitionAdminAccess.SignInRequired

            error is PandaryApiException && error.statusCode == 401 ->
                AttributeDefinitionAdminAccess.SignInRequired

            error is PandaryApiException && error.statusCode == 403 ->
                AttributeDefinitionAdminAccess.AdministratorRequired

            duringMutation && current == AttributeDefinitionAdminAccess.Allowed -> current

            else -> AttributeDefinitionAdminAccess.Offline
        }
        mutableState.value = mutableState.value.copy(
            access = access,
            loading = false,
            busy = false,
            error = error.adminMessage(),
        )
    }
}

private data class SessionActionResult<T>(val value: T, val session: StoredServerSession)

data class AttributeDefinitionAdminState(
    val access: AttributeDefinitionAdminAccess = AttributeDefinitionAdminAccess.Loading,
    val definitions: List<RemoteAttributeDefinition> = emptyList(),
    val nodeKinds: List<RemoteManagedNodeKind> = emptyList(),
    val loading: Boolean = false,
    val busy: Boolean = false,
    val error: String? = null,
)

enum class AttributeDefinitionAdminAccess {
    Loading,
    Allowed,
    SignInRequired,
    AdministratorRequired,
    Offline,
}

class AttributeDefinitionAdministrationException(message: String) : IllegalStateException(message)

class AttributeDefinitionConflictException :
    IllegalStateException(
        t("Pandary changed this property. Review the current revision and retry."),
    )

class AttributeDefinitionPasswordChangeRequiredException :
    IllegalStateException(
        t("Change the temporary account password before managing properties."),
    )

internal fun String.isPropertyAdministrator(): Boolean = lowercase() in setOf("owner", "admin")

private fun validateManagedDefinitions(
    definitions: List<RemoteAttributeDefinition>,
    nodeKinds: List<RemoteManagedNodeKind>,
) {
    definitions.forEach { validateDefinition(it, nodeKinds) }
    definitions.groupBy(RemoteAttributeDefinition::key).forEach { (key, revisions) ->
        require(
            revisions.map(RemoteAttributeDefinition::revision).distinct().size == revisions.size,
        ) {
            "Pandary returned duplicate revisions for $key."
        }
        require(revisions.count { it.retiredAt == null } <= 1) {
            "Pandary returned more than one active revision for $key."
        }
    }
}

private fun validateActiveDefinitions(
    definitions: List<RemoteAttributeDefinition>,
    nodeKinds: List<RemoteManagedNodeKind>,
) {
    definitions.forEach {
        validateDefinition(it, nodeKinds)
        require(it.retiredAt == null) { "Pandary returned a retired property as active." }
    }
    require(definitions.map(RemoteAttributeDefinition::key).distinct().size == definitions.size) {
        "Pandary returned duplicate active property definitions."
    }
}

private fun validateManagedNodeKinds(nodeKinds: List<RemoteManagedNodeKind>) {
    require(nodeKinds.isNotEmpty()) { "Pandary returned no active archetypes." }
    require(nodeKinds.map(RemoteManagedNodeKind::key).distinct().size == nodeKinds.size) {
        "Pandary returned duplicate archetype keys."
    }
    nodeKinds.forEach { kind ->
        validateCanonicalId(kind.id)
        require(kind.key.matches(STABLE_KEY_PATTERN)) {
            "Pandary returned an invalid archetype key."
        }
        require(kind.displayName.isNotBlank() && kind.version >= 1) {
            "Pandary returned an invalid archetype."
        }
    }
}

private fun validateActiveNodeKinds(
    nodeKinds: List<RemoteManagedNodeKind>,
    managedNodeKinds: List<RemoteManagedNodeKind>,
) {
    require(nodeKinds.isNotEmpty()) { "Pandary returned no active archetypes." }
    require(
        nodeKinds.all {
            it.archivedAt == null
        },
    ) { "Pandary returned an archived archetype as active." }
    val managedById = managedNodeKinds.associateBy(RemoteManagedNodeKind::id)
    require(nodeKinds.all { active -> managedById[active.id] == active }) {
        "Pandary returned inconsistent archetype lifecycle views."
    }
}

internal fun validateDefinition(
    definition: RemoteAttributeDefinition,
    nodeKinds: List<RemoteManagedNodeKind>,
) {
    validateCanonicalId(definition.id)
    require(definition.key.matches(STABLE_KEY_PATTERN) && definition.revision >= 1) {
        "Pandary returned an invalid property definition."
    }
    require(definition.displayName.isNotBlank() && definition.displayName.length <= 240) {
        "Pandary returned an invalid property name."
    }
    // The server may add value types and schema members before this phone knows
    // them. Reading stays tolerant; strict schema checks apply only to requests.
    require(definition.valueType.isNotBlank()) {
        "Pandary returned an unsupported property type."
    }
    require(definition.mutationPinSupported) {
        "Pandary did not advertise revision-pinned property mutation support."
    }
    require(
        definition.displayPriority in -1_000..1_000 &&
            definition.searchWeight.isFinite() && definition.searchWeight in 0.0..10.0,
    ) { "Pandary returned invalid property ordering." }
    val validKinds = nodeKinds.map(RemoteManagedNodeKind::key).toSet()
    require(
        definition.applicableKindKeys.isNotEmpty() &&
            definition.applicableKindKeys.size == definition.applicableKindKeys.distinct().size &&
            definition.applicableKindKeys.all { it in validKinds },
    ) { "Pandary returned invalid property archetypes." }
}

private fun validateCreate(
    request: AttributeDefinitionCreateRequest,
    nodeKinds: List<RemoteManagedNodeKind>,
) {
    require(request.stableKey.matches(STABLE_KEY_PATTERN)) {
        t("Use lowercase letters, numbers, dashes, or underscores for the key.")
    }
    require(request.displayName.trim().isNotEmpty() && request.displayName.length <= 240) {
        t("Enter a property name.")
    }
    require(request.valueType in EDITABLE_ATTRIBUTE_VALUE_TYPES) {
        t("Choose a supported property type.")
    }
    validateValueSchema(request.valueType, request.valueSchema)
    validateSharedFields(
        request.displayPriority,
        request.searchWeight,
        request.applicableKindKeys,
        nodeKinds,
    )
}

internal fun validateRevisionRequest(
    request: AttributeDefinitionRevisionRequest,
    current: RemoteAttributeDefinition,
    nodeKinds: List<RemoteManagedNodeKind>,
) {
    require(request.expectedRevision >= 1) { t("Property revision is invalid.") }
    require(
        request.displayName != null || request.valueSchema != null || request.facetable != null ||
            request.searchable != null || request.displayPriority != null ||
            request.searchWeight != null ||
            request.applicableKindKeys != null,
    ) { t("Choose at least one property change.") }
    request.displayName?.let {
        require(it.trim().isNotEmpty() && it.length <= 240) { t("Enter a property name.") }
    }
    request.valueSchema?.let { schema ->
        require(current.supportsPhoneSchemaEditing()) { t("Edit this property in the web app.") }
        validateValueSchema(current.valueType, schema)
    }
    request.displayPriority?.let {
        require(it in -1_000..1_000) { t("Display priority must be between -1000 and 1000.") }
    }
    request.searchWeight?.let {
        require(it.isFinite() && it in 0.0..10.0) {
            t("Search weight must be between 0 and 10.")
        }
    }
    request.applicableKindKeys?.let { kinds ->
        validateApplicableKinds(kinds, nodeKinds)
    }
}

private fun validateSharedFields(
    displayPriority: Int,
    searchWeight: Double,
    applicableKindKeys: List<String>,
    nodeKinds: List<RemoteManagedNodeKind>,
) {
    require(displayPriority in -1_000..1_000) {
        t("Display priority must be between -1000 and 1000.")
    }
    require(searchWeight.isFinite() && searchWeight in 0.0..10.0) {
        t("Search weight must be between 0 and 10.")
    }
    validateApplicableKinds(applicableKindKeys, nodeKinds)
}

private fun validateApplicableKinds(
    requested: List<String>,
    nodeKinds: List<RemoteManagedNodeKind>,
) {
    require(requested.isNotEmpty() && requested.size <= 50) {
        t("Choose at least one archetype.")
    }
    require(
        requested.all { it.matches(STABLE_KEY_PATTERN) } &&
            requested.distinct().size == requested.size,
    ) {
        t("Property archetypes are invalid.")
    }
    require(requested.all { key -> nodeKinds.any { it.key == key } }) {
        t("Choose only active archetypes from Pandary.")
    }
}

/**
 * True when the phone's editor models every schema member it would submit.
 * Anything else stays read-only so an edit cannot silently drop server keys.
 */
internal fun RemoteAttributeDefinition.supportsPhoneSchemaEditing(): Boolean {
    if (valueType !in EDITABLE_ATTRIBUTE_VALUE_TYPES) return false
    val modeledKeys = when (valueType) {
        "number" -> NUMBER_SCHEMA_KEYS
        "enum" -> ENUM_SCHEMA_KEYS
        else -> emptySet()
    }
    return valueSchema.keys.all { it in modeledKeys }
}

private fun validateValueSchema(valueType: String, schema: JsonObject) {
    val allowed = when (valueType) {
        "number" -> NUMBER_SCHEMA_KEYS
        "enum" -> ENUM_SCHEMA_KEYS
        else -> emptySet()
    }
    require(schema.keys.all { it in allowed }) { t("This property schema is not supported.") }
    when (valueType) {
        "enum" -> {
            val options = (schema["enum"] as? JsonArray)
                ?.mapNotNull { (it as? JsonPrimitive)?.contentOrNull }
                ?: emptyList()
            require(
                options.size in 1..100 && options.all { it.isNotBlank() && it.length <= 160 } &&
                    options.distinct().size == options.size,
            ) { t("Enum properties need 1 to 100 distinct options.") }
        }

        "number" -> {
            val minimum = schema["minimum"]?.jsonPrimitive?.contentOrNull?.toDoubleOrNull()
            val maximum = schema["maximum"]?.jsonPrimitive?.contentOrNull?.toDoubleOrNull()
            require(
                minimum?.isFinite() != false && maximum?.isFinite() != false &&
                    (minimum == null || maximum == null || minimum <= maximum),
            ) { t("Number bounds are invalid.") }
            schema["integer"]?.jsonPrimitive?.booleanOrNull?.let { }
                ?: require(schema["integer"] == null) { t("Whole-number setting is invalid.") }
        }
    }
}

private fun validateCanonicalId(value: String) {
    require(runCatching { UUID.fromString(value) }.getOrNull()?.toString() == value.lowercase()) {
        t("Property identity is invalid.")
    }
}

private fun Throwable.rethrowIfCancellation() {
    if (this is CancellationException) throw this
}

private fun Throwable.adminMessage(): String = when (this) {
    is AttributeDefinitionConflictException -> message.orEmpty()

    is AttributeDefinitionPasswordChangeRequiredException -> message.orEmpty()

    is PandaryApiException -> when (statusCode) {
        401 -> t("Your server session expired. Sign in again.")

        403 -> t("An owner or administrator must manage shared properties.")

        else -> message?.takeIf(String::isNotBlank)?.take(300)
            ?: t("Pandary could not manage properties.")
    }

    else -> message?.takeIf(String::isNotBlank)?.take(300) ?: t("Could not reach Pandary.")
}

private val EDITABLE_ATTRIBUTE_VALUE_TYPES =
    setOf("text", "number", "boolean", "enum", "date", "identifier")
private val STABLE_KEY_PATTERN = Regex("^[a-z0-9][a-z0-9_-]*$")
private val NUMBER_SCHEMA_KEYS = setOf("minimum", "maximum", "integer")
private val ENUM_SCHEMA_KEYS = setOf("enum")
