package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.category.RemoteCategory
import io.github.lukaszliniewicz.pandary.data.search.CatalogueImageSearchPayload
import io.github.lukaszliniewicz.pandary.data.search.RemoteCatalogueBreadcrumb
import io.github.lukaszliniewicz.pandary.data.search.RemoteCatalogueCollection
import io.github.lukaszliniewicz.pandary.data.search.RemoteCatalogueSearchResponse
import io.github.lukaszliniewicz.pandary.data.search.RemoteCatalogueSearchResult
import io.github.lukaszliniewicz.pandary.discovery.PandaryServiceMetadata
import io.github.lukaszliniewicz.pandary.printing.LabelCodeSpecification
import io.github.lukaszliniewicz.pandary.printing.LabelFieldSpecification
import io.github.lukaszliniewicz.pandary.printing.LabelTemplateSpecification
import io.github.lukaszliniewicz.pandary.printing.PrinterCatalogue
import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import java.io.File
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Checks the app's wire classes against the server's OpenAPI contract, so a server
 * change that would stop the app decoding a response, or a request field the server
 * would reject or ignore, fails here instead of on a phone.
 */
class ApiContractTest {
    private enum class Direction { Request, Response, Both }

    private class Contract(
        val descriptor: SerialDescriptor,
        val schema: String,
        val direction: Direction,
    )

    private val contracts = listOf(
        Contract(
            AttributeDefinitionCreateRequest.serializer().descriptor,
            "AttributeDefinitionCreate",
            Direction.Request,
        ),
        Contract(
            AttributeDefinitionLifecycleRequest.serializer().descriptor,
            "AttributeDefinitionLifecycleUpdate",
            Direction.Request,
        ),
        Contract(
            AttributeDefinitionRevisionRequest.serializer().descriptor,
            "AttributeDefinitionRevisionCreate",
            Direction.Request,
        ),
        Contract(
            CaptureRecoveryCreateRequest.serializer().descriptor,
            "CaptureRecoveryCreate",
            Direction.Request,
        ),
        Contract(
            CaptureRecoveryMediaRequest.serializer().descriptor,
            "CaptureRecoveryMediaManifest",
            Direction.Both,
        ),
        Contract(
            CatalogueImageSearchPayload.serializer().descriptor,
            "ImageSearchRequest",
            Direction.Request,
        ),
        Contract(
            IngestionBatchRequest.serializer().descriptor,
            "IngestionBatchCreate",
            Direction.Request,
        ),
        Contract(
            IngestionEntryRequest.serializer().descriptor,
            "IngestionEntryCreate",
            Direction.Request,
        ),
        Contract(
            LabelCodeSpecification.serializer().descriptor,
            "LabelCodeSpecification",
            Direction.Request,
        ),
        Contract(LabelCreateRequest.serializer().descriptor, "LabelCreate", Direction.Request),
        Contract(
            LabelFieldSpecification.serializer().descriptor,
            "LabelFieldSpecification",
            Direction.Request,
        ),
        Contract(
            LabelTemplateSpecification.serializer().descriptor,
            "LabelTemplateSpecification",
            Direction.Request,
        ),
        Contract(
            MobileBootstrapRequest.serializer().descriptor,
            "BootstrapRequest",
            Direction.Request,
        ),
        Contract(MobileDeviceRequest.serializer().descriptor, "DeviceInput", Direction.Request),
        Contract(MobileLoginRequest.serializer().descriptor, "LoginRequest", Direction.Request),
        Contract(
            MobilePairingGrantRedeemRequest.serializer().descriptor,
            "PairingGrantRedeemRequest",
            Direction.Request,
        ),
        Contract(MobileSessionView.serializer().descriptor, "SessionView", Direction.Response),
        Contract(CatalogueRequestList.serializer().descriptor, "RequestList", Direction.Response),
        Contract(CatalogueRequest.serializer().descriptor, "RequestView", Direction.Response),
        Contract(RequestPlan.serializer().descriptor, "RequestPlanView", Direction.Response),
        Contract(RequestPart.serializer().descriptor, "RequestPartView", Direction.Response),
        Contract(RequestRecord.serializer().descriptor, "RequestRecord", Direction.Response),
        Contract(RequestAnswer.serializer().descriptor, "RequestAnswer", Direction.Request),
        Contract(RequestRun.serializer().descriptor, "RequestRun", Direction.Request),
        Contract(RequestReturn.serializer().descriptor, "RequestReturn", Direction.Request),
        Contract(
            MobileWorkspaceMembership.serializer().descriptor,
            "WorkspaceMembershipView",
            Direction.Response,
        ),
        Contract(
            NodeAttributeClearRequest.serializer().descriptor,
            "AttributeClear",
            Direction.Request,
        ),
        Contract(
            NodeCollectionsReplaceRequest.serializer().descriptor,
            "NodeCollectionsReplace",
            Direction.Request,
        ),
        Contract(
            NodeCollectionsResponse.serializer().descriptor,
            "NodeCollectionsView",
            Direction.Response,
        ),
        Contract(NodeCreateRequest.serializer().descriptor, "NodeCreate", Direction.Request),
        Contract(NodeMoveRequest.serializer().descriptor, "NodeMove", Direction.Request),
        Contract(
            NodeObservationAppendRequest.serializer().descriptor,
            "NodeObservationAppend",
            Direction.Request,
        ),
        Contract(
            NodeRepresentativeMediaRequest.serializer().descriptor,
            "NodeRepresentativeMediaUpdate",
            Direction.Request,
        ),
        Contract(NodeSplitCrop.serializer().descriptor, "SplitPartCropInput", Direction.Request),
        Contract(NodeSplitCropRect.serializer().descriptor, "CropRectInput", Direction.Request),
        Contract(NodeSplitPartRequest.serializer().descriptor, "SplitPartInput", Direction.Request),
        Contract(NodeSplitRequest.serializer().descriptor, "NodeSplitRequest", Direction.Request),
        Contract(NodeUpdateRequest.serializer().descriptor, "NodeUpdate", Direction.Request),
        Contract(
            PandaryServiceMetadata.serializer().descriptor,
            "ServiceMetadata",
            Direction.Response,
        ),
        Contract(
            PrintAgentRegisterRequest.serializer().descriptor,
            "PrintAgentRegister",
            Direction.Request,
        ),
        Contract(
            PrintAttemptFinishRequest.serializer().descriptor,
            "PrintAttemptFinish",
            Direction.Request,
        ),
        Contract(
            PrintAttemptStartRequest.serializer().descriptor,
            "PrintAttemptStart",
            Direction.Request,
        ),
        Contract(
            PrintAttemptTransitionRequest.serializer().descriptor,
            "PrintAttemptTransition",
            Direction.Request,
        ),
        Contract(
            PrintJobClaimRequest.serializer().descriptor,
            "PrintJobClaimRequest",
            Direction.Request,
        ),
        Contract(
            PrinterCatalogue.serializer().descriptor,
            "PrinterCatalogueView",
            Direction.Response,
        ),
        Contract(
            PrinterGeometry.serializer().descriptor,
            "PrinterGeometryView",
            Direction.Response,
        ),
        Contract(PrinterModel.serializer().descriptor, "PrinterModelView", Direction.Response),
        Contract(RemoteAccount.serializer().descriptor, "AccountView", Direction.Response),
        Contract(
            RemoteAttributeDefinition.serializer().descriptor,
            "AttributeDefinitionView",
            Direction.Response,
        ),
        Contract(
            RemoteCaptureRecoveryMedia.serializer().descriptor,
            "CaptureRecoveryMediaManifest",
            Direction.Both,
        ),
        Contract(
            RemoteCaptureRecoveryView.serializer().descriptor,
            "CaptureRecoveryView",
            Direction.Response,
        ),
        Contract(
            RemoteCatalogueBreadcrumb.serializer().descriptor,
            "BreadcrumbPart",
            Direction.Response,
        ),
        Contract(
            RemoteCatalogueCollection.serializer().descriptor,
            "NodeCollectionView",
            Direction.Response,
        ),
        Contract(
            RemoteCatalogueSearchResponse.serializer().descriptor,
            "CatalogueSearchResponse",
            Direction.Response,
        ),
        Contract(
            RemoteCatalogueSearchResult.serializer().descriptor,
            "CatalogueSearchResult",
            Direction.Response,
        ),
        Contract(RemoteCategory.serializer().descriptor, "CategoryView", Direction.Response),
        Contract(RemoteChange.serializer().descriptor, "ChangeView", Direction.Response),
        Contract(RemoteChangePage.serializer().descriptor, "ChangePage", Direction.Response),
        Contract(
            RemoteClaimedPrintJob.serializer().descriptor,
            "ClaimedPrintJob",
            Direction.Response,
        ),
        Contract(RemoteCollection.serializer().descriptor, "CollectionView", Direction.Response),
        Contract(
            RemoteIdentityDevice.serializer().descriptor,
            "DeviceListItem",
            Direction.Response,
        ),
        Contract(
            RemoteIdentitySession.serializer().descriptor,
            "SessionListItem",
            Direction.Response,
        ),
        Contract(
            RemoteIdentitySessionPage.serializer().descriptor,
            "SessionPage",
            Direction.Response,
        ),
        Contract(
            RemoteIdentityDevicePage.serializer().descriptor,
            "DevicePage",
            Direction.Response,
        ),
        Contract(
            RemoteIngestionBatch.serializer().descriptor,
            "IngestionBatchView",
            Direction.Response,
        ),
        Contract(
            RemoteIngestionEntry.serializer().descriptor,
            "IngestionEntryView",
            Direction.Response,
        ),
        Contract(
            RemoteLabel.serializer().descriptor,
            "pandary__api__labels__LabelView",
            Direction.Response,
        ),
        Contract(
            RemoteLabelLookup.serializer().descriptor,
            "pandary__api__nodes__LabelView",
            Direction.Response,
        ),
        Contract(
            RemoteLabelTemplate.serializer().descriptor,
            "LabelTemplateView",
            Direction.Response,
        ),
        Contract(RemoteManagedNodeKind.serializer().descriptor, "NodeKindView", Direction.Response),
        Contract(RemoteMediaAsset.serializer().descriptor, "MediaAssetView", Direction.Response),
        Contract(
            RemoteNodeCollection.serializer().descriptor,
            "NodeCollectionView",
            Direction.Response,
        ),
        Contract(RemoteNodeDetail.serializer().descriptor, "NodeDetail", Direction.Response),
        Contract(
            RemoteNodeLineageResult.serializer().descriptor,
            "NodeLineageResult",
            Direction.Response,
        ),
        Contract(RemoteNodeProcess.serializer().descriptor, "NodeProcessView", Direction.Response),
        Contract(
            RemoteNodeReclassification.serializer().descriptor,
            "NodeReclassificationView",
            Direction.Response,
        ),
        Contract(
            RemoteNodeReclassificationList.serializer().descriptor,
            "NodeReclassificationList",
            Direction.Response,
        ),
        Contract(RemotePrintAgent.serializer().descriptor, "PrintAgentView", Direction.Response),
        Contract(
            RemotePrintAttempt.serializer().descriptor,
            "PrintAttemptView",
            Direction.Response,
        ),
        Contract(RemotePrintJob.serializer().descriptor, "PrintJobView", Direction.Response),
        Contract(
            RemotePrinterMedia.serializer().descriptor,
            "PrinterMediaView",
            Direction.Response,
        ),
        Contract(
            RemotePrinterProfile.serializer().descriptor,
            "PrinterProfileView",
            Direction.Response,
        ),
        Contract(
            RemotePrinterProfileCreate.serializer().descriptor,
            "PrinterProfileCreate",
            Direction.Request,
        ),
        Contract(
            RemotePrinterProfilePatch.serializer().descriptor,
            "PrinterProfilePatch",
            Direction.Request,
        ),
        Contract(
            RemotePrintingConfiguration.serializer().descriptor,
            "PrintingConfigurationView",
            Direction.Response,
        ),
        Contract(
            RemotePrintingPolicy.serializer().descriptor,
            "PrintingPolicyView",
            Direction.Response,
        ),
        Contract(
            RemoteProcessingRun.serializer().descriptor,
            "ProcessingRunView",
            Direction.Response,
        ),
        Contract(
            RemoteProcessingSummary.serializer().descriptor,
            "NodeProcessingSummary",
            Direction.Response,
        ),
        Contract(
            RemoteProcessingSummaryRun.serializer().descriptor,
            "NodeProcessingRunView",
            Direction.Response,
        ),
        Contract(
            RemoteUploadSession.serializer().descriptor,
            "UploadSessionView",
            Direction.Response,
        ),
        Contract(
            ReviewDecisionBatchRequest.serializer().descriptor,
            "ReviewBatchAction",
            Direction.Request,
        ),
        Contract(
            ReviewDecisionBatchResult.serializer().descriptor,
            "ReviewBatchResult",
            Direction.Response,
        ),
        Contract(
            ReviewDecisionRequest.serializer().descriptor,
            "ReviewBatchDecision",
            Direction.Request,
        ),
        Contract(
            ReviewEvidenceMediaWire.serializer().descriptor,
            "ReviewEvidenceMediaView",
            Direction.Response,
        ),
        Contract(ReviewInboxWire.serializer().descriptor, "ReviewInbox", Direction.Response),
        Contract(
            ReviewProposalWire.serializer().descriptor,
            "ReviewProposalView",
            Direction.Response,
        ),
    )

    private val schemas: JsonObject by lazy {
        val path = requireNotNull(System.getProperty("pandary.openapi")) {
            "The pandary.openapi system property must point at packages/contracts/openapi.json."
        }
        Json.parseToJsonElement(File(path).readText()).jsonObject
            .getValue("components").jsonObject
            .getValue("schemas").jsonObject
    }

    @Test
    fun wireClassesMatchTheServerContract() {
        val problems = contracts.flatMap { contract ->
            val schema = requireNotNull(schemas[contract.schema]?.jsonObject) {
                "${contract.schema} is no longer in the contract"
            }
            when (contract.direction) {
                Direction.Request -> requestProblems(contract.descriptor, schema)

                Direction.Response -> responseProblems(contract.descriptor, schema)

                Direction.Both ->
                    requestProblems(contract.descriptor, schema) +
                        responseProblems(contract.descriptor, schema)
            }.map {
                "${contract.descriptor.serialName.substringAfterLast(
                    '.',
                )} / ${contract.schema}: $it"
            }
        }
        assertEquals("", problems.joinToString("\n"))
    }

    /** What the app reads: a required field must exist, and must accept null if the server sends it. */
    private fun responseProblems(descriptor: SerialDescriptor, schema: JsonObject): List<String> {
        val properties = schema.properties()
        return (0 until descriptor.elementsCount).mapNotNull { index ->
            val name = descriptor.getElementName(index)
            val property = properties[name]?.jsonObject
            when {
                property == null && !descriptor.isElementOptional(index) ->
                    "the app requires $name, which the server does not send"

                property != null && property.allowsNull() &&
                    !descriptor.getElementDescriptor(index).acceptsNull() ->
                    "the server may send null for $name, which the app cannot decode"

                else -> null
            }
        }
    }

    /** What the app sends: every field must be known, and every required field present. */
    private fun requestProblems(descriptor: SerialDescriptor, schema: JsonObject): List<String> {
        val properties = schema.properties()
        val sent = (0 until descriptor.elementsCount).map(descriptor::getElementName).toSet()
        val unknown = sent.filterNot(properties::containsKey).map {
            "the app sends $it, which the server does not accept"
        }
        val required = (schema["required"] as? JsonArray).orEmpty()
            .map { it.jsonPrimitive.content }
            .filterNot(sent::contains)
            .map { "the server requires $it, which the app never sends" }
        return unknown + required
    }

    /** A raw JsonElement reads null as JsonNull. */
    private fun SerialDescriptor.acceptsNull(): Boolean =
        isNullable || serialName.startsWith("kotlinx.serialization.json.Json")

    private fun JsonObject.properties(): JsonObject =
        this["properties"]?.jsonObject ?: JsonObject(emptyMap())

    private fun JsonObject.allowsNull(): Boolean {
        val type = this["type"]
        if (type is JsonPrimitive && type.content == "null") return true
        if (type is JsonArray && type.any { it.jsonPrimitive.content == "null" }) return true
        return listOf("anyOf", "oneOf").any { key ->
            (this[key] as? JsonArray).orEmpty().any { (it as? JsonObject)?.allowsNull() == true }
        }
    }
}
