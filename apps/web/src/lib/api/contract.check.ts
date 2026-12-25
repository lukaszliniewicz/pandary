// Compile-time drift check between the hand-written web types and the server
// contract. svelte-check fails when a type here no longer matches openapi.gen.ts.
//
// Responses: what the server sends must fit what the web expects.
// Requests: what the web sends must fit what the server accepts.
// The web may narrow a plain `string` to a union of the values it handles, and give
// an untyped server value (`unknown` or a plain dict) a shape; any other mismatch
// is drift.
import type { components } from "./openapi.gen";
import type {
  ActivityEvent,
  ActivityFeed,
  AttributeDefinition,
  AuthResponse,
  BreadcrumbPart,
  Capability,
  CatalogueCommandReceipt,
  CatalogueCommandResult,
  CatalogueRequestList,
  CatalogueResponse,
  CatalogueResult,
  CatalogueValues,
  Category,
  CategoryPack,
  CategoryPackImportResult,
  CategoryPackPreview,
  Collection,
  CropDerivativeStatus,
  CustomPrinterMedia,
  DeferredReviewCapture,
  DeferredReviewCaptureInbox,
  DeliveryAttempt,
  DeviceInput,
  DiscoveredProviderModel,
  DocumentRevision,
  EmbeddingModelRevision,
  FocusReviewDecompositionProposal,
  FocusReviewEvidenceUploadManifest,
  FocusReviewEvidenceUploadSession,
  FocusReviewInbox,
  FocusReviewSlide,
  IdentityAuditEvent,
  IdentityDevice,
  IdentityDevicePage,
  IdentitySession,
  IdentitySessionPage,
  ImagePolicyDescriptor,
  Job,
  JobList,
  JobSummary,
  LabelTemplateRevision,
  LabelTemplateSpecification,
  LocationNode,
  LocationTree,
  MediaAssetView,
  ModelDiscoveryResult,
  ModelEndpoint,
  ModelPreset,
  ModelRole,
  NodeCollection,
  NodeCollectionsView,
  NodeDetail,
  NodeKind,
  NodeLineageResult,
  NodeListItem,
  NodeParts,
  NodeProcessResult,
  NodeReclassificationList,
  NodeReclassificationView,
  ObservationMedia,
  OperationalLogEntry,
  OperationalLogFeed,
  PrintAgent,
  PrintJob,
  PrinterCatalogue,
  PrinterMediaCatalogue,
  PrinterModel,
  PrinterProfile,
  PrintingPolicy,
  ProcessingProfile,
  Provider,
  ProviderBudgetPolicy,
  ProviderBudgetUsage,
  ProviderBudgetView,
  ReclassificationDecisionOverrides,
  RecordCodeSettings,
  ReviewBatchResult,
  ReviewInbox,
  ReviewProposal,
  RoleRevision,
  Session,
  TaskContract,
  ToolConnection,
  ToolPolicy,
  TranscriptHistoryEntry,
  ValuedRecordPage,
  DueList,
  LoanList,
  StockList,
  ShareLinkCreate,
  ShareLinkCreated,
  ShareLinkList,
  SharedRecord,
  ShareOptions,
  WorkspaceMember,
  WorkspaceExportSummary,
  WorkspaceMembership,
} from "./types";
import type {
  RecordsImportInspection,
  RecordsImportReport,
} from "../recordsImport";
import type { SavedView, SavedViewQuery } from "$lib/savedViews";
import type { DeletedPage } from "$lib/trash";
import type { TranscriptionJobPage } from "$lib/transcription";

type Schema = components["schemas"];
type Expect<T extends true> = T;
type AllTrue<T> = false extends T[keyof T] ? false : true;
type IsUntypedObject<T> = string extends keyof T ? true : false;

/** True when a value of type `From` is acceptable where `To` is expected. */
type Fits<From, To> = [From] extends [To]
  ? true
  : unknown extends From
    ? true
    : [From] extends [null | undefined]
      ? false
      : null extends From
        ? null extends To
          ? Fits<NonNullable<From>, NonNullable<To>>
          : false
        : undefined extends From
          ? undefined extends To
            ? Fits<NonNullable<From>, NonNullable<To>>
            : false
          : string extends From
            ? [To] extends [string]
              ? true
              : false
            : [From] extends [readonly (infer FromItem)[]]
              ? [To] extends [readonly (infer ToItem)[]]
                ? Fits<FromItem, ToItem>
                : false
              : [From] extends [object]
                ? [To] extends [object]
                  ? IsUntypedObject<From> extends true
                    ? true
                    : AllTrue<{
                        [K in keyof To]-?: K extends keyof From
                          ? Fits<From[K], To[K]>
                          : undefined extends To[K]
                            ? true
                            : false;
                      }>
                  : false
                : false;

export type ResponseChecks = [
  Expect<Fits<Schema["ActivityEventView"], ActivityEvent>>,
  Expect<Fits<Schema["ActivityFeed"], ActivityFeed>>,
  Expect<Fits<Schema["AttributeDefinitionView"], AttributeDefinition>>,
  Expect<Fits<Schema["AuthResponse"], AuthResponse>>,
  Expect<Fits<Schema["BreadcrumbPart"], BreadcrumbPart>>,
  Expect<Fits<Schema["CapabilityView"], Capability>>,
  Expect<Fits<Schema["CatalogueCommandReceipt"], CatalogueCommandReceipt>>,
  Expect<Fits<Schema["CommandResult"], CatalogueCommandResult>>,
  Expect<Fits<Schema["CatalogueSearchResponse"], CatalogueResponse>>,
  Expect<Fits<Schema["CatalogueSearchResult"], CatalogueResult>>,
  Expect<Fits<Schema["CatalogueValuesResponse"], CatalogueValues>>,
  Expect<Fits<Schema["ValuedRecordsResponse"], ValuedRecordPage>>,
  Expect<Fits<Schema["DueCatalogueResponse"], DueList>>,
  Expect<Fits<Schema["LoanListResponse"], LoanList>>,
  Expect<Fits<Schema["StockListResponse"], StockList>>,
  Expect<Fits<Schema["ShareOptions"], ShareOptions>>,
  Expect<Fits<Schema["ShareLinkCreated"], ShareLinkCreated>>,
  Expect<Fits<Schema["ShareLinkList"], ShareLinkList>>,
  Expect<Fits<Schema["SharedRecord"], SharedRecord>>,
  Expect<Fits<Schema["CategoryView"], Category>>,
  Expect<Fits<Schema["CategoryPackView"], CategoryPack>>,
  Expect<Fits<Schema["CategoryPackImportResult"], CategoryPackImportResult>>,
  Expect<Fits<Schema["CategoryPackPreviewView"], CategoryPackPreview>>,
  Expect<Fits<Schema["CollectionView"], Collection>>,
  Expect<Fits<Schema["CropDerivativeStatusView"], CropDerivativeStatus>>,
  Expect<Fits<Schema["PrinterMediaView"], CustomPrinterMedia>>,
  Expect<Fits<Schema["DeferredReviewCaptureView"], DeferredReviewCapture>>,
  Expect<
    Fits<Schema["DeferredReviewCaptureInbox"], DeferredReviewCaptureInbox>
  >,
  Expect<Fits<Schema["DeliveryAttemptView"], DeliveryAttempt>>,
  Expect<Fits<Schema["DiscoveredModelView"], DiscoveredProviderModel>>,
  Expect<Fits<Schema["DocumentRevisionView"], DocumentRevision>>,
  Expect<Fits<Schema["EmbeddingModelView"], EmbeddingModelRevision>>,
  Expect<
    Fits<
      Schema["FocusReviewDecompositionProposalView"],
      FocusReviewDecompositionProposal
    >
  >,
  Expect<Fits<Schema["UploadSessionView"], FocusReviewEvidenceUploadSession>>,
  Expect<Fits<Schema["FocusReviewInbox"], FocusReviewInbox>>,
  Expect<Fits<Schema["FocusReviewSlideView"], FocusReviewSlide>>,
  Expect<Fits<Schema["AuditEventView"], IdentityAuditEvent>>,
  Expect<Fits<Schema["DeviceListItem"], IdentityDevice>>,
  Expect<Fits<Schema["SessionListItem"], IdentitySession>>,
  Expect<Fits<Schema["SessionPage"], IdentitySessionPage>>,
  Expect<Fits<Schema["DevicePage"], IdentityDevicePage>>,
  Expect<Fits<Schema["DeletedNodePage"], DeletedPage>>,
  Expect<Fits<Schema["JobList"], JobList>>,
  Expect<Fits<Schema["TranscriptionJobsView"], TranscriptionJobPage>>,
  Expect<Fits<Schema["ImagePolicyDescriptorView"], ImagePolicyDescriptor>>,
  Expect<Fits<Schema["JobView"], Job>>,
  Expect<Fits<Schema["JobSummary"], JobSummary>>,
  Expect<Fits<Schema["LabelTemplateView"], LabelTemplateRevision>>,
  Expect<Fits<Schema["LocationTreeNode"], LocationNode>>,
  Expect<Fits<Schema["LocationTree"], LocationTree>>,
  Expect<Fits<Schema["MediaAssetView"], MediaAssetView>>,
  Expect<Fits<Schema["ModelDiscoveryView"], ModelDiscoveryResult>>,
  Expect<Fits<Schema["ModelEndpointView"], ModelEndpoint>>,
  Expect<Fits<Schema["ModelPresetView"], ModelPreset>>,
  Expect<Fits<Schema["ModelRoleView"], ModelRole>>,
  Expect<Fits<Schema["NodeCollectionView"], NodeCollection>>,
  Expect<Fits<Schema["NodeCollectionsView"], NodeCollectionsView>>,
  Expect<Fits<Schema["NodeDetail"], NodeDetail>>,
  Expect<Fits<Schema["NodeKindView"], NodeKind>>,
  Expect<Fits<Schema["NodeLineageResult"], NodeLineageResult>>,
  Expect<Fits<Schema["NodeListItem"], NodeListItem>>,
  Expect<Fits<Schema["NodeParts"], NodeParts>>,
  Expect<Fits<Schema["NodeProcessView"], NodeProcessResult>>,
  Expect<Fits<Schema["NodeReclassificationList"], NodeReclassificationList>>,
  Expect<Fits<Schema["NodeReclassificationView"], NodeReclassificationView>>,
  Expect<Fits<Schema["ObservationMediaView"], ObservationMedia>>,
  Expect<Fits<Schema["OperationalLogView"], OperationalLogEntry>>,
  Expect<Fits<Schema["OperationalLogFeed"], OperationalLogFeed>>,
  Expect<Fits<Schema["PrintAgentView"], PrintAgent>>,
  Expect<Fits<Schema["PrintJobView"], PrintJob>>,
  Expect<Fits<Schema["PrinterCatalogueView"], PrinterCatalogue>>,
  Expect<Fits<Schema["PrinterMediaCatalogue"], PrinterMediaCatalogue>>,
  Expect<Fits<Schema["PrinterModelView"], PrinterModel>>,
  Expect<Fits<Schema["PrinterProfileView"], PrinterProfile>>,
  Expect<Fits<Schema["PrintingPolicyView"], PrintingPolicy>>,
  Expect<Fits<Schema["ProcessingProfileView"], ProcessingProfile>>,
  Expect<Fits<Schema["ProviderView"], Provider>>,
  Expect<Fits<Schema["ProviderBudgetUsageView"], ProviderBudgetUsage>>,
  Expect<Fits<Schema["ProviderBudgetView"], ProviderBudgetView>>,
  Expect<Fits<Schema["RecordCodeSettingsView"], RecordCodeSettings>>,
  Expect<Fits<Schema["ReviewBatchResult"], ReviewBatchResult>>,
  Expect<Fits<Schema["RequestList"], CatalogueRequestList>>,
  Expect<Fits<Schema["ReviewInbox"], ReviewInbox>>,
  Expect<Fits<Schema["ImportInspection"], RecordsImportInspection>>,
  Expect<Fits<Schema["ImportReportView"], RecordsImportReport>>,
  Expect<Fits<Schema["ReviewProposalView"], ReviewProposal>>,
  Expect<Fits<Schema["RoleRevisionView"], RoleRevision>>,
  Expect<Fits<Schema["SavedViewView"], SavedView>>,
  Expect<Fits<Schema["SessionView"], Session>>,
  Expect<Fits<Schema["TaskContractView"], TaskContract>>,
  Expect<Fits<Schema["ToolConnectionView"], ToolConnection>>,
  Expect<Fits<Schema["ToolPolicyView"], ToolPolicy>>,
  Expect<Fits<Schema["TranscriptHistoryEntryView"], TranscriptHistoryEntry>>,
  Expect<Fits<Schema["MemberView"], WorkspaceMember>>,
  Expect<Fits<Schema["WorkspaceExportSummary"], WorkspaceExportSummary>>,
  Expect<Fits<Schema["WorkspaceMembershipView"], WorkspaceMembership>>,
  Expect<Fits<Schema["ProviderBudgetPolicy-Output"], ProviderBudgetPolicy>>,
];

export type RequestChecks = [
  Expect<Fits<DeviceInput, Schema["DeviceInput"]>>,
  Expect<
    Fits<
      FocusReviewEvidenceUploadManifest,
      Schema["FocusReviewEvidenceUploadCreate"]
    >
  >,
  Expect<
    Fits<LabelTemplateSpecification, Schema["LabelTemplateSpecification"]>
  >,
  Expect<
    Fits<ReclassificationDecisionOverrides, Schema["ReclassificationOverrides"]>
  >,
  Expect<Fits<ProviderBudgetPolicy, Schema["ProviderBudgetPolicy-Input"]>>,
  Expect<Fits<SavedViewQuery, Schema["SavedViewQuery"]>>,
  Expect<Fits<ShareLinkCreate, Schema["ShareLinkCreate"]>>,
];
