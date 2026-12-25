package io.github.lukaszliniewicz.pandary.printing

import android.content.Context
import java.security.MessageDigest
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement

@Serializable
data class PrinterCatalogue(
    @SerialName("schema_version") val schemaVersion: Int,
    @SerialName("catalog_revision") val catalogRevision: String,
    val models: List<PrinterModel>,
    @SerialName("media_presets") val mediaPresets: List<PrinterMediaPreset>,
    @SerialName("transport_policies")
    val transportPolicies: Map<String, PrinterTransportPolicy> = emptyMap(),
)

@Serializable
data class PrinterModel(
    val key: String,
    @SerialName("display_name") val displayName: String,
    val vendor: String,
    @SerialName("android_support") val androidSupport: String,
    val protocol: PrinterProtocol,
    val transport: PrinterTransport,
    val geometry: PrinterGeometry,
    @SerialName("image_pipeline") val imagePipeline: PrinterImagePipeline,
    val capabilities: Map<String, PrinterCapability> = emptyMap(),
    @SerialName("media_preset_keys") val mediaPresetKeys: List<String> = emptyList(),
    @SerialName("detection_rules") val detectionRules: List<PrinterDetectionRule> = emptyList(),
) {
    val driverKey: String
        get() = protocol.variant?.takeIf(String::isNotBlank)?.let { "${protocol.family}:$it" }
            ?: protocol.family
}

@Serializable
data class PrinterDetectionRule(
    @SerialName("display_name") val displayName: String? = null,
    @SerialName("exact_names") val exactNames: List<String> = emptyList(),
    val prefixes: List<String> = emptyList(),
    @SerialName("mac_suffixes") val macSuffixes: List<String> = emptyList(),
    @SerialName("service_uuids") val serviceUuids: List<String> = emptyList(),
)

@Serializable
data class PrinterProtocol(val family: String, val variant: String? = null)

@Serializable
data class PrinterTransport(
    val kind: String,
    @SerialName("chunk_size") val chunkSize: Int? = null,
    @SerialName("delay_ms") val delayMs: Int? = null,
)

@Serializable
data class PrinterTransportPolicy(
    @SerialName("standard_chunk_cap") val standardChunkCap: Int = 20,
    @SerialName("standard_write_delay_ms") val standardWriteDelayMs: Int = 0,
    @SerialName("preferred_service_uuid") val preferredServiceUuid: String = "",
    @SerialName("preferred_write_characteristic_uuid")
    val preferredWriteCharacteristicUuid: String = "",
    @SerialName("notify_characteristic_uuid") val notifyCharacteristicUuid: String = "",
    @SerialName("prefer_generic_notify") val preferGenericNotify: Boolean = false,
    @SerialName("flow_controlled_standard_write")
    val flowControlledStandardWrite: Boolean = false,
    @SerialName("write_without_response_payload_reserve")
    val writeWithoutResponsePayloadReserve: Int = 0,
    @SerialName("bulk_write") val bulkWrite: PrinterBulkWritePolicy? = null,
)

@Serializable
data class PrinterBulkWritePolicy(
    @SerialName("char_uuid") val characteristicUuid: String,
    @SerialName("chunk_cap") val chunkCap: Int = 20,
    @SerialName("write_delay_ms") val writeDelayMs: Int = 0,
    @SerialName("flow_controlled") val flowControlled: Boolean = false,
)

@Serializable
data class PrinterGeometry(
    val dpi: Int,
    @SerialName("head_width_dots") val headWidthDots: Int,
    @SerialName("printable_width_dots") val printableWidthDots: Int,
    @SerialName("left_offset_dots") val leftOffsetDots: Int,
    @SerialName("max_feed_dots") val maxFeedDots: Int? = null,
)

@Serializable
data class PrinterImagePipeline(val encoding: String, val formats: List<String> = emptyList())

@Serializable
data class PrinterCapability(
    val available: Boolean,
    @SerialName("default") val defaultValue: JsonElement? = null,
    val min: Double? = null,
    val max: Double? = null,
    val values: List<String> = emptyList(),
)

@Serializable
data class PrinterMediaPreset(
    val key: String,
    val name: String,
    val description: String? = null,
    val vendor: String,
    @SerialName("media_type") val mediaType: String,
    val shape: String,
    @SerialName("width_mm") val widthMm: Double,
    @SerialName("height_mm") val heightMm: Double? = null,
    val rotation: String,
    @SerialName("validation_by_model")
    val validationByModel: Map<String, PrinterMediaValidation> = emptyMap(),
)

@Serializable
data class PrinterMediaValidation(
    val status: String,
    val note: String,
    @SerialName("source_url") val sourceUrl: String? = null,
)

@Serializable
data class LabelTemplateSpecification(
    @SerialName("schema_version") val schemaVersion: Int = 1,
    val layout: String = "adaptive",
    val code: LabelCodeSpecification = LabelCodeSpecification(),
    val fields: LabelFieldSpecification = LabelFieldSpecification(),
    @SerialName("margins_mm") val marginsMm: Double = 1.0,
    val orientation: String = "auto",
)

@Serializable
data class LabelCodeSpecification(
    val format: String = "qr",
    val payload: String = "label_token",
    @SerialName("error_correction") val errorCorrection: String = "Q",
    @SerialName("quiet_zone_modules") val quietZoneModules: Int = 4,
    @SerialName("minimum_module_dots") val minimumModuleDots: Int = 2,
    @SerialName("preferred_module_dots") val preferredModuleDots: Int = 4,
)

@Serializable
data class LabelFieldSpecification(
    @SerialName("human_code") val humanCode: Boolean = true,
    /** ADR 0020 record code; absent in a stored template means the field still prints. */
    val code: Boolean = true,
    val name: Boolean = true,
    val kind: Boolean = true,
    val breadcrumb: Boolean = false,
)

@Serializable
data class LabelDocument(
    @SerialName("schema_version") val schemaVersion: Int = 1,
    @SerialName("label_id") val labelId: String?,
    val payload: String,
    @SerialName("human_code") val humanCode: String,
    /** Server-assigned record code; older servers and local locations omit it. */
    val code: String? = null,
    val name: String?,
    val kind: String?,
    val breadcrumb: List<String> = emptyList(),
)

object PrinterJson {
    val format = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
        explicitNulls = true
    }
}

class PrinterCatalogueStore(private val context: Context) {
    val catalogue: PrinterCatalogue by lazy {
        val bytes = context.assets.open(CATALOGUE_FILE).use { it.readBytes() }
        val expected = context.assets.open(CATALOGUE_CHECKSUM_FILE)
            .bufferedReader()
            .use { it.readText() }
            .substringBefore(' ')
            .trim()
        val actual = MessageDigest.getInstance("SHA-256")
            .digest(bytes)
            .joinToString(separator = "") { "%02x".format(it) }
        check(actual == expected) { "Bundled printer catalogue checksum does not match." }
        PrinterJson.format.decodeFromString<PrinterCatalogue>(bytes.decodeToString())
    }

    companion object {
        private const val CATALOGUE_FILE = "catalog-v1.json"
        private const val CATALOGUE_CHECKSUM_FILE = "catalog-v1.sha256"
    }
}
