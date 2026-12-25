<script lang="ts">
  import Dialog from "$lib/components/Dialog.svelte";
  import { recordTitle } from "$lib/recordTitle";
  import { printLabel as printLabelInBrowser } from "$lib/labelPrint";
  import { page } from "$app/stores";
  import { afterNavigate, goto } from "$app/navigation";
  import { confirmDiscard } from "$lib/confirm.svelte";
  import {
    allowNextNavigation,
    guardUnsavedChanges,
  } from "$lib/unsavedChanges";
  import { resolve } from "$app/paths";
  import Archive from "@lucide/svelte/icons/archive";
  import ArrowLeft from "@lucide/svelte/icons/arrow-left";
  import ArrowUpDown from "@lucide/svelte/icons/arrow-up-down";
  import BookOpen from "@lucide/svelte/icons/book-open";
  import Box from "@lucide/svelte/icons/box";
  import Check from "@lucide/svelte/icons/check";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import FileText from "@lucide/svelte/icons/file-text";
  import HandHelping from "@lucide/svelte/icons/hand-helping";
  import Link2 from "@lucide/svelte/icons/link-2";
  import ShoppingCart from "@lucide/svelte/icons/shopping-cart";
  import Minus from "@lucide/svelte/icons/minus";
  import GitFork from "@lucide/svelte/icons/git-fork";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import Hash from "@lucide/svelte/icons/hash";
  import History from "@lucide/svelte/icons/history";
  import ImageIcon from "@lucide/svelte/icons/image";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import MapPin from "@lucide/svelte/icons/map-pin";
  import PackageOpen from "@lucide/svelte/icons/package-open";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Plus from "@lucide/svelte/icons/plus";
  import Printer from "@lucide/svelte/icons/printer";
  import RotateCcw from "@lucide/svelte/icons/rotate-ccw";
  import Save from "@lucide/svelte/icons/save";
  import Search from "@lucide/svelte/icons/search";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import Star from "@lucide/svelte/icons/star";
  import Tag from "@lucide/svelte/icons/tag";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import Undo2 from "@lucide/svelte/icons/undo-2";
  import Wrench from "@lucide/svelte/icons/wrench";
  import X from "@lucide/svelte/icons/x";
  import Crop from "@lucide/svelte/icons/crop";
  import { onMount, tick } from "svelte";
  import { api, ApiError, mediaUrl } from "$lib/api/client";
  import type { Snapshot } from "./$types";
  import { appendPage } from "$lib/api/paging";
  import { referenceData } from "$lib/api/referenceData";
  import {
    repeatableCommands,
    runCatalogueCommands,
  } from "$lib/api/catalogueCommands";
  import {
    attributeDraftText,
    attributeIsEditable,
    attributeValue,
    propertyDefaultUnit,
  } from "$lib/attributeDefinitions";
  import {
    suggestedDefinitions,
    type CategoryProperties,
  } from "$lib/categoryProperties";
  import { newUuid, sha256Hex } from "$lib/browserCrypto";
  import {
    canRecordService,
    dueWhen,
    localToday,
    longDate,
    nextService,
  } from "$lib/dueDates";
  import type {
    AttributeDefinition,
    Category,
    CatalogueCommand,
    CatalogueCommandResult,
    CatalogueResponse,
    CatalogueResult,
    LeftAs,
    LocationTree,
    NodeDetail,
    NodeCollectionsView,
    NodeKind,
    NodeLineageResult,
    NodeContents,
    NodeReclassificationView,
    ObservationMedia,
    ProcessingProfile,
    TranscriptHistoryEntry,
  } from "$lib/api/types";
  import BookPanel from "$lib/components/BookPanel.svelte";
  import CollectionMembershipEditor from "$lib/components/CollectionMembershipEditor.svelte";
  import { representativeCoverCopy } from "$lib/representativeMedia";
  import CropDerivativeStatus from "$lib/components/CropDerivativeStatus.svelte";
  import CropPhotoDialog from "$lib/components/CropPhotoDialog.svelte";
  import EvidenceLightbox from "$lib/components/EvidenceLightbox.svelte";
  import LoadMore from "$lib/components/LoadMore.svelte";
  import PhotoOrderEditor from "$lib/components/PhotoOrderEditor.svelte";
  import { recordPhotos } from "$lib/photoOrder";
  import type { EvidenceLightboxImage } from "$lib/evidenceLightbox";
  import SplitEditor from "$lib/components/SplitEditor.svelte";
  import type { SplitPartSeed } from "$lib/splitEditor";
  import {
    splitSuccessSummary,
    type SplitSubmissionMetadata,
    type SplitSuccessSummary,
  } from "$lib/splitSuccess";
  import SplitSuccessNotice from "$lib/components/SplitSuccessNotice.svelte";
  import { normalizeTranscriptHistory } from "$lib/transcriptHistory";
  import TranscriptHistory from "$lib/components/catalogue/TranscriptHistory.svelte";
  import DocumentPanel from "$lib/components/catalogue/DocumentPanel.svelte";
  import PropertyValueInput from "$lib/components/catalogue/PropertyValueInput.svelte";
  import {
    canLend,
    changedMeanwhile,
    isLoanKey,
    loanOf,
    returnLoans,
    withoutLoan,
  } from "$lib/loans";
  import {
    formatMoneyValue,
    isMoneyDefinition,
    parseMoneyDraft,
  } from "$lib/money";
  import {
    buyCount,
    canStock,
    changeCount,
    isStocked,
    isStockValue,
    stockOf,
    stockText,
    type StockedRecord,
  } from "$lib/stock";
  import AddStockDialog from "$lib/components/catalogue/AddStockDialog.svelte";
  import LendDialog from "$lib/components/catalogue/LendDialog.svelte";
  import StockDialog from "$lib/components/catalogue/StockDialog.svelte";
  import ShareDialog from "$lib/components/sharing/ShareDialog.svelte";
  import ShareLinks from "$lib/components/sharing/ShareLinks.svelte";
  import LeftAsDialog from "$lib/components/parts/LeftAsDialog.svelte";
  import PartsCard from "$lib/components/parts/PartsCard.svelte";
  import RequestList from "$lib/components/requests/RequestList.svelte";
  import PickRecordDialog from "$lib/components/parts/PickRecordDialog.svelte";
  import TakeDialog from "$lib/components/parts/TakeDialog.svelte";
  import { fitCommand, LEFT_AS, type PickedRecord } from "$lib/parts";
  import LineageHistory from "$lib/components/catalogue/LineageHistory.svelte";
  import { moveDestinations } from "$lib/places";
  import {
    codeSubstitutionNotice,
    formatBreadcrumb,
    formatCode,
    withCode,
  } from "$lib/recordCodes";
  import { authState } from "$lib/stores/auth";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { locale, rich, t } from "$lib/i18n";
  import { categoryName, kindName, propertyName } from "$lib/i18n/builtInNames";

  interface NodeProcessView {
    run_id: string;
    state: string;
    profile_revision_id: string;
    observation_id: string;
    reused: boolean;
  }

  interface TranscriptionJobView {
    id: string;
    observation_id: string;
    media_asset_id: string;
    state: "queued" | "running" | "retry_wait" | "succeeded" | "failed";
    failure_code: string | null;
  }

  interface UploadSessionView {
    status: string;
    upload_url: string | null;
    media: { id: string } | null;
  }

  const RECORD_STATES: Record<string, string> = {
    captured: t("captured"),
    enriching: t("enriching"),
    ready: t("ready"),
    needs_review: t("needs review"),
    archived: t("archived"),
    active: t("active"),
    deleted: t("deleted"),
  };
  const REVIEW_STATES: Record<string, string> = {
    proposed: t("proposed"),
    accepted: t("accepted"),
    edited: t("edited"),
    rejected: t("rejected"),
    superseded: t("superseded"),
  };
  const SOURCE_KINDS: Record<string, string> = {
    capture: t("capture"),
    model: t("model"),
    user: t("user"),
    lineage: t("lineage"),
  };
  const OBSERVATION_KINDS: Record<string, string> = {
    photo: t("photo"),
    audio: t("audio"),
    note: t("note"),
    barcode: t("barcode"),
    scan: t("scan"),
    import: t("import"),
    mixed: t("mixed"),
  };
  const FIELD_LABELS: Record<string, string> = {
    title: t("Title"),
    description: t("Description"),
    search_description: t("Search description"),
  };
  const KIND_KEY_NAMES: Record<string, string> = {
    place: "Place",
    room: "Room",
    shelf: "Shelf",
    cabinet: "Cabinet",
    drawer: "Drawer",
    box: "Box",
    item: "Item",
    book: "Book",
    document: "Document",
  };
  const COVER_BADGES: Record<string, string> = {
    manual: t("manual"),
    automatic: t("automatic"),
  };
  function recordStateLabel(state: string): string {
    return RECORD_STATES[state] ?? state.replaceAll("_", " ");
  }
  function reviewStateLabel(state: string): string {
    return REVIEW_STATES[state] ?? state;
  }
  function sourceKindLabel(kind: string | undefined): string {
    return kind ? (SOURCE_KINDS[kind] ?? kind.replaceAll("_", " ")) : "";
  }
  function observationKindLabel(kind: string | undefined): string {
    return kind ? (OBSERVATION_KINDS[kind] ?? kind.replaceAll("_", " ")) : "";
  }
  function fieldLabel(key: string): string {
    const builtIn = FIELD_LABELS[key];
    if (builtIn) return builtIn;
    const text = key.replaceAll("_", " ");
    return propertyName(text.charAt(0).toUpperCase() + text.slice(1));
  }
  function kindKeyLabel(key: string): string {
    return kindName(KIND_KEY_NAMES[key] ?? key);
  }
  function coverBadgeLabel(badge: string): string {
    return COVER_BADGES[badge] ?? badge;
  }

  let node: NodeDetail | null = $state(null);
  let cameFromCatalogue = false;

  afterNavigate(({ from }) => {
    cameFromCatalogue = from?.route.id === "/catalogue";
  });

  // Going back keeps Find's loaded rows and scroll position; a new visit to
  // Find would start again from the first page.
  function backToFind(event: MouseEvent): void {
    if (
      !cameFromCatalogue ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    event.preventDefault();
    history.back();
  }
  const CONTENTS_PAGE = 50;
  let contents = $state<NodeContents | null>(null);
  /** How far into the contents this page has read. */
  let contentsEnd = CONTENTS_PAGE;
  let contentsLoading = $state(false);
  const children = $derived(contents?.nodes ?? []);
  let locations: LocationTree["nodes"] = $state([]);
  let attributeDefinitions: AttributeDefinition[] = $state([]);
  let categoryOptions: Category[] = $state([]);
  let loading = $state(true);
  let editing = $state(false);
  let saving = $state(false);
  let representativeBusyId = $state("");
  let cropTarget = $state<{
    media: ObservationMedia;
    trigger: HTMLElement | null;
  } | null>(null);

  function openCrop(event: MouseEvent, media: ObservationMedia): void {
    if (!node || node.archived_at) return;
    cropTarget = {
      media,
      trigger:
        event.currentTarget instanceof HTMLElement ? event.currentTarget : null,
    };
  }

  function cropSaved(detail: NodeDetail): void {
    node = normalizeNodeDetail(detail);
    notify(
      t(
        "Crop saved. It becomes the cover in a moment; the original photo is unchanged.",
      ),
      "positive",
    );
  }
  let labelMarkingBusy = $state(false);
  const activeLabel = $derived.by(
    () => node?.labels.find((label) => label.status === "active") ?? null,
  );
  let name = $state("");
  let description = $state("");
  // The thing it is fitted in can also be a place to put it, such as a drawer.
  const FITTED = "fitted";
  const placeValue = (record: NodeDetail | null | undefined): string =>
    record?.is_part ? FITTED : (record?.parent_id ?? "");
  let parentId = $state("");
  let kindDraft = $state("");
  let codeEditing = $state(false);
  let codeDraft = $state("");
  let codeInput: HTMLInputElement | undefined = $state();
  let codeBusy = $state<"" | "assign" | "set" | "clear">("");
  let codeRemoveConfirm = $state(false);
  let keepCodeButton: HTMLButtonElement | undefined = $state();
  let commandIntent: { signature: string; operationId: string } | null = null;
  let containerBusy = $state(false);
  let attributeDrafts: Record<string, string> = $state({});
  let attributeUnits: Record<string, string> = $state({});
  let originalAttributeUnits: Record<string, string> = $state({});
  let suggestedKeys = $state<string[]>([]);
  let showAllProperties = $state(false);
  const formDefinitions = $derived.by(() =>
    node
      ? withoutLoan(attributeDefinitions, [node.kind.key], !!loan?.lentTo)
      : attributeDefinitions,
  );
  const orderedDefinitions = $derived(
    suggestedDefinitions(formDefinitions, new Set(suggestedKeys)),
  );
  const displayedDefinitions = $derived(
    showAllProperties || !suggestedKeys.length
      ? orderedDefinitions
      : orderedDefinitions.filter(
          (definition) =>
            suggestedKeys.includes(definition.key) ||
            isMoneyDefinition(
              definition.key,
              definition.value_type,
              definition.value_schema,
            ) ||
            attributeDrafts[definition.key]?.trim(),
        ),
  );
  let originalAttributeDrafts: Record<string, string> = $state({});
  let classificationDraft = $state("");
  let tagsDraft = $state("");
  let activeTab = $state<
    | "overview"
    | "book"
    | "document"
    | "evidence"
    | "metadata"
    | "contents"
    | "history"
  >("overview");
  let lineageAction: "manual-split" | "quantity-split" | "merge" | null =
    $state(null);
  let lineageBusy = $state(false);
  let cropDerivativeRefreshing = $state(false);
  let splitSuccess = $state<SplitSuccessSummary | null>(null);
  let nodeKinds: NodeKind[] = $state([]);
  let mergeQuery = $state("");
  let mergeResults: CatalogueResult[] = $state([]);
  let mergeSelected: CatalogueResult[] = $state([]);
  let mergeSearching = $state(false);
  let combineMergeQuantity = $state(true);
  let lightboxInitialIndex = $state(0);
  let lightboxAlt = $state(t("Evidence image"));
  let lightboxOpen = $state(false);
  let lightboxTrigger = $state<HTMLElement | null>(null);
  let photoOrderOpen = $state(false);
  let photoOrderTrigger = $state<HTMLElement | null>(null);
  let processDialogOpen = $state(false);
  let processSubmitting = $state(false);
  let processSelectedObservationId = $state("");
  let processContextNote = $state("");
  let processProfileRevisionId = $state("");
  let processProfiles: ProcessingProfile[] = $state([]);
  let processError = $state("");
  let processStatus: NodeProcessView | null = $state(null);
  let processTrigger = $state<HTMLButtonElement | null>(null);
  let reclassificationDialogOpen = $state(false);
  let reclassificationSubmitting = $state(false);
  let reclassificationSelectedObservationId = $state("");
  let reclassificationNote = $state("");
  let reclassificationError = $state("");
  let reclassificationStatus: NodeReclassificationView | null = $state(null);
  let reclassificationRefreshing = $state(false);
  let reclassificationTrigger = $state<HTMLButtonElement | null>(null);
  let transcriptHistoryPartial = $state(false);
  let transcriptionJobs: TranscriptionJobView[] = $state([]);
  let transcriptionBusyId = $state("");
  let deleteDialogOpen = $state(false);
  let deleting = $state(false);
  let deleteError = $state("");
  let deleteTrigger = $state<HTMLButtonElement | null>(null);
  let evidenceInput: HTMLInputElement | undefined = $state();
  let evidenceUploading = $state(false);
  let evidenceRemovingId = $state("");
  let removeCandidateId = $state("");

  const nodeId = $derived($page.params.id);
  let documentDirty = $state(false);
  const editDirty = $derived.by(
    () =>
      editing &&
      node !== null &&
      (name !== (node.provisional_name ?? "") ||
        description !== (node.description ?? "") ||
        parentId !== placeValue(node) ||
        kindDraft !== node.kind.key ||
        attributeEditsDiffer() ||
        classificationDraft !== "" ||
        tagsDraft.trim() !== ""),
  );
  guardUnsavedChanges(
    () => editDirty,
    t("If you leave now, your edits to this record will be lost."),
  );

  /** Closes the edit form, asking first if it holds unsaved edits. */
  async function cancelEdit(): Promise<void> {
    if (
      editDirty &&
      !(await confirmDiscard(
        t("If you leave now, your edits to this record will be lost."),
      ))
    )
      return;
    closeEditForm();
  }

  /** Closes the edit form and puts every draft back to the record's values. */
  function closeEditForm(): void {
    editing = false;
    if (!node) return;
    name = node.provisional_name ?? "";
    description = node.description ?? "";
    parentId = placeValue(node);
    kindDraft = node.kind.key;
    attributeDrafts = { ...originalAttributeDrafts };
    attributeUnits = { ...originalAttributeUnits };
    classificationDraft = "";
    tagsDraft = "";
  }

  // Compared the way Save compares them, so a cleared number or "5.0" for 5
  // does not count as an edit when Save would send nothing.
  function attributeEditsDiffer(): boolean {
    const keys = new Set([
      ...Object.keys(attributeDrafts),
      ...Object.keys(originalAttributeDrafts),
    ]);
    for (const key of keys) {
      if (
        attributeDraftText(attributeDrafts[key]) !==
          attributeDraftText(originalAttributeDrafts[key]) ||
        (attributeUnits[key] ?? "") !== (originalAttributeUnits[key] ?? "")
      )
        return true;
    }
    return false;
  }

  /** Leaving the document tab unmounts its editor; ask before losing work. */
  async function selectTab(tab: typeof activeTab): Promise<void> {
    if (
      activeTab === "document" &&
      tab !== "document" &&
      documentDirty &&
      !(await confirmDiscard(
        t("If you leave now, your document corrections will be lost."),
      ))
    )
      return;
    activeTab = tab;
  }
  // Kind changes to and from books and documents go through review.
  const reviewOnlyKinds = ["book", "document"];
  const kindLockedByReview = $derived.by(() =>
    node ? reviewOnlyKinds.includes(node.kind.key) : false,
  );
  const kindOptions = $derived.by((): NodeKind[] => {
    if (!node) return [];
    const current = node.kind;
    const options = nodeKinds.filter(
      (kind) => kind.key === current.key || !reviewOnlyKinds.includes(kind.key),
    );
    return options.some((kind) => kind.key === current.key)
      ? options
      : [current, ...options];
  });
  /** What is kept in it. Fitted parts are listed on their own. */
  const storedCount = $derived.by(
    () => contents?.total ?? node?.direct_child_count ?? 0,
  );
  /** The thing this record is fitted in. */
  const whole = $derived.by(() =>
    node?.is_part ? (node.breadcrumb.at(-2) ?? null) : null,
  );
  let addingPart = $state(false);
  let takingApart = $state(false);
  let fitting = $state(false);
  let takingSome = $state(false);
  let archiving = $state(false);
  let archiveBusy = $state(false);
  let archiveProblem = $state("");
  let takingOut = $state(false);
  const kindIsContainer = $derived.by(() =>
    node ? node.kind.suggests_children || node.kind.is_structural : false,
  );
  const isContainer = $derived.by(() =>
    node
      ? (node.is_container ?? (Boolean(node.holds_items) || kindIsContainer))
      : false,
  );
  const containerNote = $derived.by(() => {
    if (!node) return "";
    if (kindIsContainer)
      return t("Every {kind} record can hold things.", {
        kind: kindName(node.kind.display_name),
      });
    if (isContainer && storedCount > 0)
      return t(
        "Move its {storedCount, plural, one {# record} other {# records}} out first.",
        { storedCount },
      );
    return "";
  });
  const media = $derived.by((): ObservationMedia[] =>
    node ? node.observations.flatMap((observation) => observation.media) : [],
  );
  const imageMedia = $derived(node ? recordPhotos(node) : []);
  const coverCopy = $derived.by(() =>
    representativeCoverCopy(
      node?.representative_media_source ?? null,
      imageMedia.some((image) => image.id === node?.representative_media_id),
    ),
  );
  const lightboxImages = $derived.by((): EvidenceLightboxImage[] =>
    imageMedia.map((item, index) => ({
      id: item.id,
      url: mediaUrl(item.id, "preview"),
      thumbUrl: mediaUrl(item.id, "thumbnail"),
      alt:
        index === lightboxInitialIndex
          ? lightboxAlt
          : t("Evidence image {index}", { index: index + 1 }),
      label: t("Evidence image {index} of {count}", {
        index: index + 1,
        count: imageMedia.length,
      }),
    })),
  );
  const acceptedAttributes = $derived.by(() =>
    node
      ? node.attributes.filter((item) => item.review_state !== "rejected")
      : [],
  );
  const loan = $derived.by(() => (node ? loanOf(node.attributes) : null));
  const stock = $derived.by(() =>
    stockOf(node ? node.attributes : [], attributeDefinitions),
  );
  /** Without the loan and the stock, which are shown in full above the tabs. */
  const overviewAttributes = $derived(
    acceptedAttributes.filter(
      (item) =>
        !(loan && isLoanKey(item.key)) &&
        !(isStocked(stock) && isStockValue(item.key, item.value)),
    ),
  );
  const lendable = $derived.by(() =>
    node ? canLend(attributeDefinitions, [node.kind.key]) : false,
  );
  const stockable = $derived.by(() =>
    node ? canStock(attributeDefinitions, node.kind.key) : false,
  );
  const service = $derived.by(() =>
    node ? nextService(node.attributes, attributeDefinitions) : null,
  );
  let markingServiced = $state(false);
  let lending = $state(false);
  let returning = $state(false);
  let stocking = $state(false);
  // The record the dialog was opened for. It closes when the page moves to another.
  let sharing = $state<string | null>(null);
  $effect(() => {
    if (sharing !== nodeId) sharing = null;
  });
  let sharedCount = $state(0);
  const canShare = $derived(
    $authState.status === "authenticated" &&
      $authState.session.role !== "member",
  );
  let addingStock = $state(false);
  let counting = $state(false);
  const recordQuantity = $derived.by(() =>
    node ? quantityOf(node.attributes) : 1,
  );
  const reclassifiableObservations = $derived.by(() =>
    node
      ? node.observations.filter((observation) => observation.media.length > 0)
      : [],
  );
  const activeProcessProfiles = $derived(
    processProfiles.flatMap((profile) =>
      profile.revisions
        .filter((revision) => revision.lifecycle_state === "active")
        .map((revision) => {
          const passive = revision.execution_mode === "passive";
          const profileName = profile.display_name;
          const isDefault = profile.is_capture_default;
          const label = isDefault
            ? passive
              ? t("{name} · Passive · default", { name: profileName })
              : t("{name} · Connected model · default", { name: profileName })
            : passive
              ? t("{name} · Passive", { name: profileName })
              : t("{name} · Connected model", { name: profileName });
          return { id: revision.id, label };
        }),
    ),
  );
  const unmatchedTranscriptHistory = $derived.by(() => {
    const detail = node;
    if (!detail) return [];
    return detail.transcript_history.filter(
      (entry) =>
        !entry.observation_id ||
        !detail.observations.some(
          (observation) => observation.id === entry.observation_id,
        ),
    );
  });
  let disposed = false;
  let loadGeneration = 0;
  onMount(() => {
    void load();
    return () => {
      disposed = true;
      loadGeneration += 1;
    };
  });

  function normalizeNodeDetail(detail: NodeDetail): NodeDetail {
    const rawDetail = detail as unknown as Record<string, unknown>;
    const transcriptHistory = normalizeTranscriptHistory(
      rawDetail.transcript_history,
      rawDetail.transcript_history_count,
      rawDetail.transcript_history_truncated,
    );
    transcriptHistoryPartial = transcriptHistory.partial;
    return {
      ...detail,
      transcript_history: transcriptHistory.entries,
      transcript_history_count: transcriptHistory.count,
      transcript_history_truncated: transcriptHistory.serverTruncated,
    };
  }

  /** Reads the contents up to `end`, in as many requests as that takes. */
  async function readContents(
    id: string | undefined,
    end: number,
    before: NodeContents | null = null,
  ): Promise<NodeContents> {
    let read = before;
    do {
      const offset = read ? read.offset + read.limit : 0;
      const limit = Math.min(200, end - offset);
      const page = await api<NodeContents>(
        `/nodes/${id}/contents?include_archived=true&limit=${limit}&offset=${offset}`,
      );
      read = {
        ...page,
        nodes: appendPage(read?.nodes ?? [], page.nodes, (child) => child.id),
      };
    } while (read.has_more && read.offset + read.limit < end);
    return read;
  }

  // Back returns to as many of the contents as were loaded before.
  export const snapshot: Snapshot<number> = {
    capture: () => contentsEnd,
    restore: (end) => (contentsEnd = Math.max(contentsEnd, end)),
  };

  async function loadMoreContents(): Promise<void> {
    if (!node || !contents?.has_more || contentsLoading) return;
    const generation = loadGeneration;
    const isCurrent = () => !disposed && generation === loadGeneration;
    const { id } = node;
    const { total } = contents;
    const end = contents.offset + contents.limit + CONTENTS_PAGE;
    contentsLoading = true;
    try {
      let read = await readContents(id, end, contents);
      // Something was added, moved or renamed in between, so a row may have
      // slipped past the page boundary: read them all again.
      if (
        read.total !== total ||
        (!read.has_more && read.nodes.length < read.total)
      )
        read = await readContents(id, end);
      if (isCurrent()) {
        contents = read;
        contentsEnd = end;
      }
    } catch (error) {
      if (isCurrent())
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load more of the contents."),
          "danger",
        );
    } finally {
      contentsLoading = false;
    }
  }

  async function load(): Promise<void> {
    const generation = ++loadGeneration;
    const requestedNodeId = nodeId;
    const isCurrent = () => !disposed && generation === loadGeneration;
    loading = true;
    try {
      const detail = await api<NodeDetail>(`/nodes/${requestedNodeId}`);
      if (!isCurrent()) return;
      const [tree, inside, definitions, categories, kinds] = await Promise.all([
        api<LocationTree>("/locations/tree"),
        // A reload keeps as many rows as were shown.
        readContents(requestedNodeId, contentsEnd),
        referenceData<AttributeDefinition[]>(
          `/metadata/attribute-definitions?kind_key=${encodeURIComponent(detail.kind.key)}`,
        ),
        referenceData<Category[]>("/metadata/categories?include_legacy=false"),
        referenceData<NodeKind[]>("/nodes/kinds"),
      ]);
      if (!isCurrent()) return;
      const normalizedDetail = normalizeNodeDetail(detail);
      if (
        node?.id !== normalizedDetail.id &&
        (normalizedDetail.document?.current ||
          $page.url.searchParams.has("document_revision"))
      ) {
        activeTab = "document";
      }
      const previous = node;
      if (previous?.id !== normalizedDetail.id) {
        codeEditing = false;
        codeRemoveConfirm = false;
        editing = false;
      }
      const keepDrafts = editing && previous !== null;
      const kept = <T,>(draft: T, before: T, after: T): T =>
        keptDraft(keepDrafts, draft, before, after);
      adoptRecordFields(previous, normalizedDetail, keepDrafts);
      node = normalizedDetail;
      locations = moveDestinations(
        tree.nodes,
        normalizedDetail.id,
        normalizedDetail.parent_id,
      );
      contents = inside;
      attributeDefinitions = definitions;
      categoryOptions = categories;
      nodeKinds = kinds;
      const serverDrafts: Record<string, string> = Object.fromEntries(
        definitions.map((definition) => [
          definition.key,
          attributeDraftValue(
            definition,
            normalizedDetail.attributes.find(
              (item) =>
                item.key === definition.key && item.review_state !== "rejected",
            )?.value,
          ),
        ]),
      );
      const serverUnits: Record<string, string> = Object.fromEntries(
        definitions.map((definition) => [
          definition.key,
          normalizedDetail.attributes.find(
            (item) =>
              item.key === definition.key && item.review_state !== "rejected",
          )?.unit ?? propertyDefaultUnit(definition),
        ]),
      );
      attributeDrafts = Object.fromEntries(
        Object.entries(serverDrafts).map(([key, value]) => [
          key,
          kept(attributeDrafts[key], originalAttributeDrafts[key], value),
        ]),
      );
      attributeUnits = Object.fromEntries(
        Object.entries(serverUnits).map(([key, value]) => [
          key,
          kept(attributeUnits[key], originalAttributeUnits[key], value),
        ]),
      );
      originalAttributeDrafts = { ...serverDrafts };
      originalAttributeUnits = { ...serverUnits };
      const fieldSets = await Promise.all(
        normalizedDetail.taxons
          .filter(
            (taxon) =>
              taxon.governance_state === "governed" &&
              !taxon.archived_at &&
              taxon.review_state !== "rejected",
          )
          .map((taxon) =>
            api<CategoryProperties>(
              `/metadata/categories/${taxon.taxon_id}/properties`,
            ).catch(() => null),
          ),
      );
      if (!isCurrent()) return;
      suggestedKeys = [
        ...new Set(
          fieldSets.flatMap(
            (fields) => fields?.properties.map((field) => field.key) ?? [],
          ),
        ),
      ];
      if (!keepDrafts) {
        showAllProperties = false;
        classificationDraft = "";
        tagsDraft = "";
      }
      await refreshTranscriptionJobs();
    } catch (error) {
      if (isCurrent())
        notify(
          error instanceof Error
            ? error.message
            : t("Could not load this record"),
          "danger",
        );
    } finally {
      if (isCurrent()) loading = false;
    }
  }

  async function refreshTranscriptionJobs(): Promise<void> {
    if (!node) return;
    try {
      transcriptionJobs = (
        await api<{ items: TranscriptionJobView[] }>(
          `/transcription/jobs?node_id=${encodeURIComponent(node.id)}`,
        )
      ).items;
    } catch {
      transcriptionJobs = [];
    }
  }

  async function refreshRecord(): Promise<void> {
    const requestedNodeId = nodeId;
    const generation = loadGeneration;
    const detail = await api<NodeDetail>(`/nodes/${requestedNodeId}`);
    if (
      !disposed &&
      generation === loadGeneration &&
      requestedNodeId === nodeId
    ) {
      const next = normalizeNodeDetail(detail);
      adoptRecordFields(node, next, editing && node !== null);
      node = next;
    }
  }

  /** A draft the user changed survives a reload; an untouched one follows the server. */
  function keptDraft<T>(keep: boolean, draft: T, before: T, after: T): T {
    return keep && draft !== before ? draft : after;
  }

  // Every refresh, full or partial, moves the untouched name, description,
  // place and kind drafts to the server's values, so the form only ever differs
  // from the record where the user typed, and Save cannot send a stale value.
  function adoptRecordFields(
    previous: NodeDetail | null,
    next: NodeDetail,
    keep: boolean,
  ): void {
    name = keptDraft(
      keep,
      name,
      previous?.provisional_name ?? "",
      next.provisional_name ?? "",
    );
    description = keptDraft(
      keep,
      description,
      previous?.description ?? "",
      next.description ?? "",
    );
    parentId = keptDraft(
      keep,
      parentId,
      placeValue(previous),
      placeValue(next),
    );
    kindDraft = keptDraft(
      keep,
      kindDraft,
      previous?.kind.key ?? "",
      next.kind.key,
    );
  }

  function transcriptionJob(
    observationId: string,
    mediaAssetId: string,
  ): TranscriptionJobView | undefined {
    return transcriptionJobs.find(
      (job) =>
        job.observation_id === observationId &&
        job.media_asset_id === mediaAssetId,
    );
  }

  async function transcribeAudio(
    observationId: string,
    mediaAssetId: string,
  ): Promise<void> {
    if (!node || transcriptionBusyId) return;
    transcriptionBusyId = mediaAssetId;
    try {
      const existing = transcriptionJob(observationId, mediaAssetId);
      const job =
        existing?.state === "failed"
          ? await api<TranscriptionJobView>(
              `/transcription/jobs/${existing.id}/retry`,
              { method: "POST" },
            )
          : await api<TranscriptionJobView>("/transcription/jobs", {
              method: "POST",
              json: {
                node_id: node.id,
                observation_id: observationId,
                media_asset_id: mediaAssetId,
              },
            });
      transcriptionJobs = [
        job,
        ...transcriptionJobs.filter((item) => item.id !== job.id),
      ];
      notify(
        job.state === "succeeded"
          ? t("This recording was already transcribed.")
          : t("Transcription queued."),
        "positive",
      );
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not queue transcription"),
        "danger",
      );
    } finally {
      transcriptionBusyId = "";
    }
  }

  async function addEvidence(file: File | undefined): Promise<void> {
    if (!node || !file || evidenceUploading) return;
    evidenceUploading = true;
    try {
      if (
        !file.type ||
        !/^(image\/(jpeg|png|webp|avif|heic|heif)|audio\/(mpeg|mp4|ogg|wav|webm|flac|3gpp)|application\/pdf|text\/plain)$/.test(
          file.type,
        )
      ) {
        throw new Error(
          t("Choose a supported photo, audio recording, PDF, or text file."),
        );
      }
      const upload = await api<UploadSessionView>("/media/uploads", {
        method: "POST",
        json: {
          client_upload_id: newUuid(),
          expected_sha256: await sha256Hex(file),
          expected_size: file.size,
          mime_type: file.type,
        },
      });
      const completed =
        upload.status === "committed"
          ? upload
          : upload.upload_url
            ? await api<UploadSessionView>(upload.upload_url, {
                method: "PUT",
                headers: { "Content-Type": file.type },
                body: file,
              })
            : null;
      if (!completed?.media?.id)
        throw new Error(
          t("The upload did not return an available media asset."),
        );
      node = normalizeNodeDetail(
        await api<NodeDetail>(`/nodes/${node.id}/evidence`, {
          method: "POST",
          json: {
            expected_version: node.version,
            media_asset_id: completed.media.id,
            client_operation_id: newUuid(),
          },
        }),
      );
      await refreshTranscriptionJobs();
      notify(t("Evidence added to this item."), "positive");
    } catch (error) {
      notify(
        error instanceof Error ? error.message : t("Could not add evidence"),
        "danger",
      );
      if (error instanceof ApiError && error.status === 409) await load();
    } finally {
      evidenceUploading = false;
      if (evidenceInput) evidenceInput.value = "";
    }
  }

  async function removeEvidence(
    observationId: string,
    mediaAssetId: string,
  ): Promise<void> {
    if (!node || evidenceRemovingId) return;
    evidenceRemovingId = mediaAssetId;
    try {
      node = normalizeNodeDetail(
        await api<NodeDetail>(
          `/nodes/${node.id}/evidence/${observationId}/media/${mediaAssetId}/remove?expected_version=${node.version}`,
          {
            method: "POST",
            headers: { "Idempotency-Key": newUuid() },
          },
        ),
      );
      await refreshTranscriptionJobs();
      removeCandidateId = "";
      notify(t("Evidence removed from this item."), "positive");
    } catch (error) {
      notify(
        error instanceof Error ? error.message : t("Could not remove evidence"),
        "danger",
      );
      if (error instanceof ApiError && error.status === 409) await load();
    } finally {
      evidenceRemovingId = "";
    }
  }

  function transcriptsForObservation(
    observationId: string,
  ): TranscriptHistoryEntry[] {
    return (
      node?.transcript_history.filter(
        (entry) => entry.observation_id === observationId,
      ) ?? []
    );
  }

  function fieldValueProvenance(
    item: NodeDetail["field_values"][number],
  ): string {
    const details = [sourceKindLabel(item.source_kind)];
    if (item.evidence_observation_id) details.push(t("original capture"));
    if (item.stage_run_id) details.push(t("processing run"));
    if (item.supersedes_id) details.push(t("supersedes earlier value"));
    return details.join(" · ");
  }

  function attributeDraftValue(
    definition: AttributeDefinition,
    value: unknown,
  ): string {
    if (value === undefined || value === null) return "";
    if (
      isMoneyDefinition(
        definition.key,
        definition.value_type,
        definition.value_schema,
      )
    ) {
      return JSON.stringify(value);
    }
    if (definition.value_type === "boolean" && typeof value === "boolean") {
      return value ? "true" : "false";
    }
    if (definition.value_type === "number" && typeof value === "number") {
      return String(value);
    }
    return typeof value === "string" ? value : display(value);
  }

  async function returned(): Promise<void> {
    if (!node || !loan || returning) return;
    returning = true;
    await returnLoans(
      [{ ...loan, id: node.id, title: shownTitle, version: node.version }],
      () => void load(),
    );
    returning = false;
  }

  async function usedOne(): Promise<void> {
    if (!node || counting) return;
    counting = true;
    await changeCount(stockedRecord(node), -1, load);
    counting = false;
  }

  function stockedRecord(record: NodeDetail): StockedRecord {
    return {
      id: record.id,
      title: shownTitle,
      version: record.version,
      toBuy: stock.toBuy,
    };
  }

  async function markServiced(): Promise<void> {
    if (!node || markingServiced) return;
    markingServiced = true;
    try {
      await runCatalogueCommands([
        {
          op: "set_property",
          node: node.id,
          key: "last_serviced",
          value: localToday(),
          expected_version: node.version,
        },
      ]);
      notify(t("Serviced today."), "positive");
      await load();
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not save the service"),
        "danger",
      );
    } finally {
      markingServiced = false;
    }
  }

  async function save(): Promise<void> {
    if (!node) return;
    // Validate complete money objects before even the first record mutation.
    try {
      for (const definition of attributeDefinitions) {
        const draft = attributeDraftText(attributeDrafts[definition.key]);
        if (
          draft &&
          isMoneyDefinition(
            definition.key,
            definition.value_type,
            definition.value_schema,
          )
        ) {
          parseMoneyDraft(draft, definition.key === "resale_value");
        }
      }
    } catch (error) {
      notify(
        error instanceof Error ? error.message : t("Check the recorded value."),
        "warning",
      );
      return;
    }
    const selectedCategory = classificationDraft
      ? categoryOptions.find((entry) => entry.id === classificationDraft)
      : null;
    if (classificationDraft && !selectedCategory) {
      notify(
        t("Choose an existing governed Category from the list before saving."),
        "danger",
      );
      return;
    }
    const kindChanged =
      !kindLockedByReview && Boolean(kindDraft) && kindDraft !== node.kind.key;
    const nextName = name.trim();
    if (!nextName && (node.provisional_name ?? "").trim()) {
      notify(t("Give the record a name before saving."), "warning");
      return;
    }
    // One atomic batch: either every edit applies or none does, so a refused
    // step can never leave the record half-saved.
    const target = { node: node.id };
    const commands: Exclude<CatalogueCommand, { op: "create" }>[] = [];
    if (nextName && nextName !== (node.provisional_name ?? "").trim()) {
      commands.push({ ...target, op: "rename", name: nextName });
    }
    const nextDescription = description.trim() || null;
    if (nextDescription !== ((node.description ?? "").trim() || null)) {
      commands.push({
        ...target,
        op: "describe",
        description: nextDescription,
      });
    }
    // Properties are edited against the current kind's definitions, so they
    // apply before any kind change.
    for (const definition of attributeDefinitions) {
      const value = attributeDraftText(attributeDrafts[definition.key]);
      const originalValue = attributeDraftText(
        originalAttributeDrafts[definition.key],
      );
      if (
        !attributeIsEditable(definition) ||
        (value === originalValue &&
          attributeUnits[definition.key] ===
            originalAttributeUnits[definition.key])
      )
        continue;
      commands.push(
        value
          ? {
              ...target,
              op: "set_property",
              key: definition.key,
              value: attributeValue(definition, value),
              unit: attributeUnits[definition.key] || null,
              expected_definition_revision: definition.revision,
            }
          : { ...target, op: "clear_property", key: definition.key },
      );
    }
    if (
      selectedCategory &&
      !node.taxons.some(
        (item) =>
          item.taxon_id === selectedCategory.id &&
          item.review_state !== "rejected",
      )
    ) {
      commands.push({
        ...target,
        op: "add_category",
        category: selectedCategory.id,
      });
    }
    // New tags only, each once, in the spelling first typed.
    const seenTags = node.tags.map((item) => item.name.toLocaleLowerCase());
    const newTags: string[] = [];
    for (const tag of tagsDraft.split(",").map((item) => item.trim())) {
      const identity = tag.toLocaleLowerCase();
      if (!tag || seenTags.includes(identity)) continue;
      seenTags.push(identity);
      newTags.push(tag);
    }
    if (newTags.length)
      commands.push({ ...target, op: "add_tags", tags: newTags });
    if (placeValue(node) !== parentId) {
      commands.push({
        ...target,
        op: "move",
        to: parentId || null,
        reason: "Moved in web catalogue editor",
      });
    }
    if (kindChanged)
      commands.push({ ...target, op: "set_kind", kind: kindDraft });
    if (!commands.length) {
      closeEditForm();
      return;
    }
    commands[0] = { ...commands[0], expected_version: node.version };
    saving = true;
    try {
      await runCatalogueCommands(commands);
      editing = false;
      notify(t("Record updated."), "positive");
      await load();
    } catch (error) {
      // Nothing was applied; keep every draft so the edit can be corrected.
      notify(
        error instanceof Error ? error.message : t("Could not save changes"),
        "danger",
      );
    } finally {
      saving = false;
    }
  }

  function applyCollectionMembership(result: NodeCollectionsView): void {
    if (!node || result.node_id !== node.id) return;
    const archived = (node.collections ?? []).filter((item) =>
      Boolean(item.archived_at),
    );
    node = normalizeNodeDetail({
      ...node,
      collection_membership_version: result.collection_membership_version,
      collections: [...result.collections, ...archived],
    });
  }

  function applyCollectionServerRefresh(detail: NodeDetail): void {
    if (node?.id !== detail.id) return;
    node = normalizeNodeDetail(detail);
  }

  /** Archiving asks what became of it; restoring needs no question. */
  function toggleArchive(): void {
    if (!node) return;
    if (node.archived_at) void setArchived(false);
    else {
      archiveProblem = "";
      archiving = true;
    }
  }

  /** The search for parts belongs to the parts card, on the overview. */
  async function startAddingPart(): Promise<void> {
    await selectTab("overview");
    addingPart = activeTab === "overview";
  }

  async function setArchived(
    archived: boolean,
    reason: LeftAs | null = null,
  ): Promise<void> {
    if (!node || archiveBusy) return;
    archiveBusy = true;
    archiveProblem = "";
    try {
      node = normalizeNodeDetail(
        await api<NodeDetail>(
          `/nodes/${node.id}/${archived ? "archive" : "restore"}?expected_version=${node.version}${reason ? `&reason=${reason}` : ""}`,
          { method: "POST" },
        ),
      );
      archiving = false;
      notify(
        archived ? t("Record archived.") : t("Record restored."),
        "positive",
      );
    } catch (error) {
      const reasonGiven =
        error instanceof Error
          ? error.message
          : t("Could not change archive state");
      if (archiving) archiveProblem = reasonGiven;
      else notify(reasonGiven, "danger");
    } finally {
      archiveBusy = false;
    }
  }

  const sendFitting = repeatableCommands();
  async function fitInto([thing]: PickedRecord[]): Promise<string | null> {
    if (!node || !thing) return null;
    const fromLot = (stock.quantity ?? 1) > 1;
    try {
      await sendFitting([
        fitCommand(
          {
            id: node.id,
            quantity: stock.quantity ?? 1,
            version: node.version,
          },
          thing.id,
        ),
      ]);
    } catch (error) {
      return changedMeanwhile(error);
    }
    fitting = false;
    notify(
      fromLot
        ? t("One of them is a part of “{title}” now.", { title: thing.title })
        : t("It is a part of “{title}” now.", { title: thing.title }),
      "positive",
    );
    await load();
    return null;
  }

  /** Back to where it was kept. A part that never had a place becomes loose. */
  async function takeOut(): Promise<void> {
    if (!node || takingOut) return;
    takingOut = true;
    const place = locations.find(({ id }) => id === node?.kept_before_id);
    await runRecordCommand(
      {
        op: "move",
        node: node.id,
        to: node.kept_before_id ?? null,
        expected_version: node.version,
        reason: "Taken out",
      },
      t("Could not take it out"),
    ).then((result) => {
      if (result)
        notify(
          place?.name
            ? t("Back in {name}.", { name: place.name })
            : t("Taken out."),
          "positive",
        );
    });
    takingOut = false;
  }

  async function deleteItem(): Promise<void> {
    if (!node || deleting) return;
    deleting = true;
    deleteError = "";
    try {
      await api(
        `/nodes/${node.id}/tombstone?expected_version=${node.version}`,
        {
          method: "POST",
          headers: { "Idempotency-Key": newUuid() },
        },
      );
      notify(t("Item moved to Trash."), "positive");
      // The record is gone; there is nothing left to keep editing.
      allowNextNavigation();
      await goto(resolve("/catalogue/deleted"));
    } catch (error) {
      deleteError =
        error instanceof Error
          ? error.message
          : t("Could not delete this item");
      if (error instanceof ApiError && error.status === 409) await load();
    } finally {
      deleting = false;
    }
  }

  function openDeleteDialog(event: MouseEvent): void {
    deleteTrigger = event.currentTarget as HTMLButtonElement;
    deleteError = "";
    deleteDialogOpen = true;
  }

  function closeDeleteDialog(): void {
    if (deleting) return;
    deleteDialogOpen = false;
    deleteError = "";
  }

  async function changeLabelMarking(
    markingMethod: "unrecorded" | "printed" | "handwritten",
    control?: HTMLSelectElement,
  ): Promise<void> {
    if (!node || !activeLabel || labelMarkingBusy) return;
    if (activeLabel.marking_method === markingMethod) return;
    labelMarkingBusy = true;
    try {
      await api(`/labels/${activeLabel.id}/marking`, {
        method: "PATCH",
        json: {
          operation_id: newUuid(),
          expected_version: activeLabel.version,
          marking_method: markingMethod,
        },
      });
      await load();
      notify(t("Physical label type updated."), "positive");
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not update the physical label type"),
        "danger",
      );
      await load();
      // A one-way value binding is not reapplied when the server value is
      // unchanged, so put the failed choice back explicitly.
      if (control && activeLabel) control.value = activeLabel.marking_method;
    } finally {
      labelMarkingBusy = false;
    }
  }

  async function reloadRecord(): Promise<void> {
    try {
      await refreshRecord();
    } catch {
      await load();
    }
  }

  /**
   * Runs one command against this record and reloads it afterwards. Returns
   * the command's result, or null after reporting a failure.
   */
  async function runRecordCommand(
    command: CatalogueCommand,
    fallbackError: string,
  ): Promise<Pick<CatalogueCommandResult, "code"> | null> {
    // Retrying the same command after a lost response reuses its operation ID,
    // so the server replays the first result instead of reporting a conflict.
    const signature = JSON.stringify(command);
    if (commandIntent?.signature !== signature)
      commandIntent = { signature, operationId: newUuid() };
    const operationId = commandIntent.operationId;
    try {
      const receipt = await runCatalogueCommands([command], { operationId });
      commandIntent = null;
      await reloadRecord();
      return receipt.results[0] ?? {};
    } catch (error) {
      // A server answer is final for this intent; a network failure is not.
      if (error instanceof ApiError) commandIntent = null;
      notify(error instanceof Error ? error.message : fallbackError, "danger");
      if (error instanceof ApiError && error.status === 409)
        await reloadRecord();
      return null;
    }
  }

  function confirmCodeRemoval(): void {
    codeRemoveConfirm = true;
    void tick().then(() => keepCodeButton?.focus());
  }

  function openCodeEditor(): void {
    if (codeBusy) return;
    codeDraft = "";
    codeRemoveConfirm = false;
    codeEditing = true;
    void tick().then(() => codeInput?.focus());
  }

  function closeCodeEditor(): void {
    if (codeBusy) return;
    codeEditing = false;
    codeDraft = "";
  }

  async function assignNextCode(): Promise<void> {
    if (!node || codeBusy) return;
    codeBusy = "assign";
    const result = await runRecordCommand(
      { op: "assign_code", node: node.id, expected_version: node.version },
      t("Could not assign a code"),
    );
    codeBusy = "";
    if (result)
      notify(
        result.code
          ? t("Code {code} assigned.", { code: result.code })
          : t("Code assigned."),
        "positive",
      );
  }

  async function saveCode(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    const requested = codeDraft.trim();
    if (!node || codeBusy || !requested) return;
    codeBusy = "set";
    const result = await runRecordCommand(
      {
        op: "set_code",
        node: node.id,
        code: requested,
        expected_version: node.version,
      },
      t("Could not save the code"),
    );
    codeBusy = "";
    if (!result) return;
    codeEditing = false;
    codeDraft = "";
    const substitution = codeSubstitutionNotice(requested, result.code);
    if (substitution) notify(substitution, "warning");
    else
      notify(
        t("Code {code} saved.", { code: result.code ?? requested }),
        "positive",
      );
  }

  async function removeCode(): Promise<void> {
    if (!node?.code || codeBusy) return;
    const previous = node.code;
    codeBusy = "clear";
    const result = await runRecordCommand(
      { op: "clear_code", node: node.id, expected_version: node.version },
      t("Could not remove the code"),
    );
    codeBusy = "";
    if (!result) return;
    codeRemoveConfirm = false;
    notify(
      t("Code removed. {previous} still finds this record.", { previous }),
      "positive",
    );
  }

  async function setContainer(value: boolean): Promise<void> {
    if (!node || containerBusy || containerNote) return;
    containerBusy = true;
    const result = await runRecordCommand(
      {
        op: "set_container",
        node: node.id,
        value,
        expected_version: node.version,
      },
      t("Could not change whether this record holds things"),
    );
    containerBusy = false;
    if (!result) return;
    notify(
      value
        ? t("Now a container. It appears in Places and as a destination.")
        : t("No longer a container. It no longer appears in Places."),
      "positive",
    );
  }

  async function createLabel(): Promise<void> {
    if (!node) return;
    try {
      const labels = await api<Array<{ human_code: string; payload: string }>>(
        "/labels",
        {
          method: "POST",
          json: {
            node_id: node.id,
            count: 1,
            template_revision: "standard-v1",
          },
        },
      );
      await load();
      notify(
        t("Label {code} is ready.", {
          code: labels[0]?.human_code ?? "",
        }),
        "positive",
      );
    } catch (error) {
      notify(
        error instanceof Error ? error.message : t("Could not create a label"),
        "danger",
      );
    }
  }

  async function setRepresentative(mediaAssetId: string | null): Promise<void> {
    if (!node || representativeBusyId) return;
    representativeBusyId = mediaAssetId ?? "automatic";
    try {
      node = normalizeNodeDetail(
        await api<NodeDetail>(`/nodes/${node.id}/representative-media`, {
          method: "PUT",
          json: {
            operation_id: newUuid(),
            expected_version: node.version,
            media_asset_id: mediaAssetId,
          },
        }),
      );
      notify(
        mediaAssetId
          ? t("Cover photo selected.")
          : t("Automatic cover selection restored."),
        "positive",
      );
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not change the cover photo"),
        "danger",
      );
      await load();
    } finally {
      representativeBusyId = "";
    }
  }

  function openLightbox(
    event: MouseEvent,
    item: ObservationMedia,
    alt: string,
  ): void {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey
    )
      return;
    event.preventDefault();
    lightboxTrigger =
      event.currentTarget instanceof HTMLElement ? event.currentTarget : null;
    lightboxInitialIndex = Math.max(
      0,
      imageMedia.findIndex((candidate) => candidate.id === item.id),
    );
    lightboxAlt = alt;
    lightboxOpen = true;
  }

  function closeLightbox(): void {
    lightboxOpen = false;
  }

  function openPhotoOrder(event: MouseEvent): void {
    if (!node || node.archived_at || imageMedia.length < 2) return;
    photoOrderTrigger =
      event.currentTarget instanceof HTMLElement ? event.currentTarget : null;
    photoOrderOpen = true;
  }

  function quantityOf(
    attributes: Array<{ key: string; value: unknown; review_state?: string }>,
  ): number {
    const raw = attributes.find(
      (attribute) =>
        attribute.key === "quantity" && attribute.review_state !== "rejected",
    )?.value;
    const value = typeof raw === "number" ? raw : Number(raw);
    return Number.isInteger(value) && value > 0 ? value : 1;
  }

  function beginQuantitySplit(): void {
    if (!node || node.direct_child_count > 0 || node.archived_at) return;
    if (recordQuantity < 2) {
      notify(
        t("Quantity splitting needs a current quantity of at least two."),
        "warning",
      );
      return;
    }
    lineageAction = "quantity-split";
  }

  function beginManualSplit(): void {
    if (!node || node.direct_child_count > 0 || node.archived_at) return;
    lineageAction = "manual-split";
  }

  /** What Find, the places tree and Review call this record. */
  const shownTitle = $derived.by(() => {
    const current: NodeDetail | null = node;
    return current
      ? recordTitle(
          current.display_title ?? current.provisional_name,
          kindName(current.kind.display_name),
        )
      : "";
  });

  function quantitySplitSeeds(): SplitPartSeed[] {
    if (!node) return [];
    const baseName = node.provisional_name || shownTitle;
    return [
      { name: `${baseName} · 1`, quantity: 1 },
      { name: `${baseName} · 2`, quantity: recordQuantity - 1 },
    ];
  }

  function cancelLineageAction(): void {
    lineageAction = null;
    mergeResults = [];
    mergeSelected = [];
    mergeQuery = "";
  }

  async function handleSplitSuccess(
    result: NodeLineageResult,
    submission: SplitSubmissionMetadata,
  ): Promise<void> {
    cancelLineageAction();
    splitSuccess = splitSuccessSummary(result, submission);
    activeTab = "history";
    await load();
    notify(
      t(
        "Created {count} records; the original is now in its lineage history.",
        { count: result.result_node_ids.length },
      ),
      "positive",
    );
  }

  async function refreshCropDerivativeStatus(): Promise<void> {
    if (!node || cropDerivativeRefreshing || disposed) return;
    const requestedNodeId = node.id;
    const generation = loadGeneration;
    const isCurrent = () =>
      !disposed &&
      generation === loadGeneration &&
      node?.id === requestedNodeId &&
      nodeId === requestedNodeId;
    cropDerivativeRefreshing = true;
    try {
      const refreshed = await api<NodeDetail>(`/nodes/${requestedNodeId}`);
      if (!isCurrent() || !node) return;
      const status = refreshed.crop_derivative_status;
      // Applying a ready crop is exactly one version step that changes only
      // the cover. Adopt it, so the next edit is not refused as stale; any
      // other change still goes through the usual conflict handling.
      const cropJustApplied =
        status?.state === "ready" &&
        status.active_representative &&
        refreshed.version === node.version + 1;
      node = {
        ...node,
        crop_derivative_status: status,
        ...(cropJustApplied
          ? {
              version: refreshed.version,
              representative_media_id: refreshed.representative_media_id,
              representative_media_source:
                refreshed.representative_media_source,
            }
          : {}),
      };
    } catch (error) {
      if (isCurrent())
        notify(
          error instanceof Error
            ? error.message
            : t("Could not refresh crop preparation status."),
          "warning",
        );
    } finally {
      if (!disposed) cropDerivativeRefreshing = false;
    }
  }

  async function handleSplitVersionConflict(): Promise<void> {
    await load();
  }

  async function searchMergeCandidates(): Promise<void> {
    if (!node || mergeSearching) return;
    mergeSearching = true;
    try {
      // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Request-local query builder; no rendered state observes its mutations.
      const params = new URLSearchParams({
        kind: node.kind.key,
        limit: "20",
        search_mode: "lexical",
      });
      if (mergeQuery.trim()) params.set("q", mergeQuery.trim());
      const response = await api<CatalogueResponse>(`/catalogue?${params}`);
      const selectedIds = new Set(mergeSelected.map((result) => result.id));
      mergeResults = response.results.filter(
        (result) => result.id !== node?.id && !selectedIds.has(result.id),
      );
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not search merge candidates"),
        "danger",
      );
    } finally {
      mergeSearching = false;
    }
  }

  function beginMerge(): void {
    if (!node || node.direct_child_count > 0 || node.archived_at) return;
    lineageAction = "merge";
    mergeSelected = [];
    mergeResults = [];
    mergeQuery = node.provisional_name ?? "";
    combineMergeQuantity = true;
    void searchMergeCandidates();
  }

  function selectMergeCandidate(candidate: CatalogueResult): void {
    mergeSelected = [...mergeSelected, candidate];
    mergeResults = mergeResults.filter((result) => result.id !== candidate.id);
  }

  function removeMergeCandidate(candidate: CatalogueResult): void {
    mergeSelected = mergeSelected.filter(
      (result) => result.id !== candidate.id,
    );
    if (!mergeResults.some((result) => result.id === candidate.id)) {
      mergeResults = [candidate, ...mergeResults];
    }
  }

  async function confirmMerge(): Promise<void> {
    if (!node || !mergeSelected.length || lineageBusy) return;
    lineageBusy = true;
    try {
      const [current, ...sources] = await Promise.all([
        api<NodeDetail>(`/nodes/${node.id}`),
        ...mergeSelected.map((candidate) =>
          api<NodeDetail>(`/nodes/${candidate.id}`),
        ),
      ]);
      if (
        [current, ...sources].some((record) => record.direct_child_count > 0)
      ) {
        throw new Error(
          t(
            "Containers with contents cannot be merged. Move their contents first.",
          ),
        );
      }
      const operationId = newUuid();
      const result = await api<NodeLineageResult>(
        `/nodes/${current.id}/merge`,
        {
          method: "POST",
          headers: { "Idempotency-Key": operationId },
          json: {
            operation_id: operationId,
            expected_version: current.version,
            sources: sources.map((source) => ({
              id: source.id,
              expected_version: source.version,
            })),
            combine_quantity: combineMergeQuantity,
            note: "Duplicates merged from the web catalogue",
          },
        },
      );
      cancelLineageAction();
      activeTab = "history";
      await load();
      notify(
        t(
          "Merged {count, plural, one {# duplicate record} other {# duplicate records}} into this one.",
          { count: result.source_node_ids.length },
        ),
        "positive",
      );
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not merge these records"),
        "danger",
      );
      await load();
    } finally {
      lineageBusy = false;
    }
  }

  function openProcessDialog(event: MouseEvent): void {
    if (
      !node ||
      node.record_state !== "captured" ||
      node.archived_at !== null ||
      !node.observations.length
    )
      return;
    processTrigger = event.currentTarget as HTMLButtonElement;
    processSelectedObservationId =
      node.observations.length === 1 ? node.observations[0].id : "";
    processContextNote = "";
    processProfileRevisionId = "";
    void loadProcessProfiles();
    processError = "";
    processDialogOpen = true;
  }

  async function loadProcessProfiles(): Promise<void> {
    try {
      processProfiles = await api<ProcessingProfile[]>("/processing-profiles");
    } catch {
      processProfiles = [];
    }
  }

  function closeProcessDialog(): void {
    if (processSubmitting) return;
    processDialogOpen = false;
    processError = "";
  }

  function processObservationLabel(
    observation: NodeDetail["observations"][number],
  ): string {
    const capturedAt = new Date(
      observation.captured_at ?? observation.received_at,
    ).toLocaleString(locale());
    const note = observation.raw_user_text?.trim().replace(/\s+/g, " ");
    const noteLabel = note
      ? ` · “${note.slice(0, 96)}${note.length > 96 ? "…" : ""}”`
      : "";
    const label = t(
      "{kind} · {capturedAt} · {count, plural, one {# original} other {# originals}}",
      {
        kind: observationKindLabel(observation.kind),
        capturedAt,
        count: observation.media.length,
      },
    );
    return `${label}${noteLabel}`;
  }

  function processFailureCopy(error: unknown): string {
    if (error instanceof ApiError && error.status === 409) {
      return t(
        "This capture is still uploading or is already being processed. Wait for uploads to finish, then try again.",
      );
    }
    if (error instanceof ApiError && error.status === 422) {
      return t(
        "Choose an active processing profile here, or set a capture default in Settings.",
      );
    }
    return t(
      "Processing could not start. Your note is still here, so you can try again.",
    );
  }

  async function requestProcessing(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!node || processSubmitting) return;
    const observation = node.observations.find(
      (candidate) => candidate.id === processSelectedObservationId,
    );
    if (!observation) {
      processError = t("Choose the original capture to process.");
      return;
    }
    processSubmitting = true;
    processError = "";
    try {
      const response = await api<NodeProcessView>(`/nodes/${node.id}/process`, {
        method: "POST",
        json: {
          idempotency_key: newUuid(),
          observation_id: observation.id,
          context_note: processContextNote.trim() || null,
          profile_revision_id: processProfileRevisionId || null,
        },
      });
      processStatus = response;
      processContextNote = "";
      processDialogOpen = false;
      notify(
        response.reused
          ? t("Processing was already underway for this capture.")
          : t("Processing is queued in the background."),
        "positive",
      );
    } catch (error) {
      processError = processFailureCopy(error);
    } finally {
      processSubmitting = false;
    }
  }

  function openReclassificationDialog(event: MouseEvent): void {
    if (
      !node ||
      node.record_state !== "ready" ||
      node.archived_at !== null ||
      !reclassifiableObservations.length
    )
      return;
    reclassificationTrigger = event.currentTarget as HTMLButtonElement;
    reclassificationSelectedObservationId =
      reclassifiableObservations.length === 1
        ? reclassifiableObservations[0].id
        : "";
    reclassificationNote = "";
    reclassificationError = "";
    reclassificationDialogOpen = true;
  }

  function closeReclassificationDialog(): void {
    if (reclassificationSubmitting) return;
    reclassificationDialogOpen = false;
    reclassificationError = "";
  }

  function reclassificationFailureCopy(error: unknown): string {
    if (error instanceof ApiError && error.status === 409) {
      return t(
        "This record changed, still has review suggestions, or already has a correction running. Refresh the record and try again when it is ready.",
      );
    }
    if (error instanceof ApiError && error.status === 422) {
      // Anything else, such as a missing profile, is not the capture's fault.
      const body = error.detail as { detail?: { code?: string } } | null;
      if (body?.detail?.code !== "source_unusable") return error.message;
      return t(
        "That original capture cannot be used for a correction right now. Choose another original capture, or finish any pending uploads first.",
      );
    }
    return t(
      "Pandary could not prepare this correction. Your note is still here, so you can try again.",
    );
  }

  function reclassificationStateTitle(
    state: NodeReclassificationView["state"],
  ): string {
    switch (state) {
      case "generating":
        return t("Correction candidate is being generated");
      case "proposed":
        return t("Correction candidate is ready for review");
      case "accepted":
        return t("Correction was accepted");
      case "rejected":
        return t("Correction was rejected");
      case "stale":
        return t("Correction needs a fresh baseline");
      case "failed":
        return t("Correction could not be generated");
    }
  }

  function reclassificationStateCopy(status: NodeReclassificationView): string {
    switch (status.state) {
      case "generating":
        return t(
          "The original evidence and your note are unchanged while Pandary prepares a review candidate. Refresh when you want the latest status.",
        );
      case "proposed":
        return t(
          "Review the proposed changes before accepting them. Nothing on the current record has changed yet.",
        );
      case "accepted":
        return t(
          "The accepted correction is now part of this record’s history.",
        );
      case "rejected":
        return t(
          "This candidate was kept only as review history. You can start a new correction from the original evidence.",
        );
      case "stale":
        return t(
          "This record changed while the candidate was waiting. Start a new correction from the current record before accepting anything.",
        );
      case "failed":
        return t(
          "The current record was not changed. You can try a fresh correction after checking the original evidence and processing setup.",
        );
    }
  }

  async function requestReclassification(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    if (!node || reclassificationSubmitting) return;
    const observation = reclassifiableObservations.find(
      (candidate) => candidate.id === reclassificationSelectedObservationId,
    );
    if (!observation) {
      reclassificationError = t(
        "Choose an original capture with evidence to reclassify this record.",
      );
      return;
    }
    reclassificationSubmitting = true;
    reclassificationError = "";
    try {
      const response = await api<NodeReclassificationView>(
        `/nodes/${node.id}/reclassifications`,
        {
          method: "POST",
          json: {
            idempotency_key: newUuid(),
            observation_id: observation.id,
            correction_note: reclassificationNote.trim() || null,
          },
        },
      );
      reclassificationStatus = response;
      reclassificationNote = "";
      reclassificationDialogOpen = false;
      notify(
        response.reused
          ? t(
              "A correction candidate was already being prepared for this record.",
            )
          : t("A correction candidate is being prepared for review."),
        "positive",
      );
    } catch (error) {
      reclassificationError = reclassificationFailureCopy(error);
    } finally {
      reclassificationSubmitting = false;
    }
  }

  async function refreshReclassificationStatus(): Promise<void> {
    if (!reclassificationStatus || reclassificationRefreshing) return;
    reclassificationRefreshing = true;
    try {
      reclassificationStatus = await api<NodeReclassificationView>(
        `/reclassifications/${reclassificationStatus.id}`,
      );
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not refresh this correction status"),
        "danger",
      );
    } finally {
      reclassificationRefreshing = false;
    }
  }

  function printLabel(): void {
    if (!node || !activeLabel) return;
    // The record code leads when there is one; the permanent label code stays beneath it.
    const opened = printLabelInBrowser({
      title: shownTitle,
      code: node.code ? formatCode(node.code) : null,
      human_code: activeLabel.human_code,
      payload: activeLabel.payload,
    });
    if (!opened)
      notify(t("Allow pop-ups for Pandary to print labels."), "warning");
  }

  function display(value: unknown): string {
    const money = formatMoneyValue(value);
    if (money !== null) return money;
    if (typeof value === "string") return value;
    if (value === null || value === undefined) return "—";
    return JSON.stringify(value);
  }

  function categoryPath(taxon: NodeDetail["taxons"][number]): string {
    return taxon.full_path.length
      ? taxon.full_path.map(categoryName).join(" / ")
      : categoryName(taxon.display_name);
  }
</script>

<!-- A reload of the same record keeps it on screen, with any open edits. -->
{#if loading && node?.id !== nodeId}
  <section class="card detail-loading">
    <LoaderCircle class="spin" size={24} />
    {t("Opening record…")}
  </section>
{:else if !node}
  <section class="card empty-state">
    <div class="empty-state-copy">
      <span class="empty-state-icon"><Archive size={24} /></span>
      <h2>{t("Record unavailable")}</h2>
      <p>
        {t("It may have moved, been deleted, or belong to another workspace.")}
      </p>
      <a class="button" href={resolve("/catalogue")}>{t("Back to Find")}</a>
    </div>
  </section>
{:else}
  <div class="catalogue-detail">
    <nav class="breadcrumb" aria-label={t("Breadcrumb")}>
      <a href={resolve("/catalogue")} onclick={backToFind}
        ><ArrowLeft size={15} /> {t("Find")}</a
      >{#each node.breadcrumb as part (part.id)}<ChevronRight size={13} /><a
          href={resolve("/catalogue/[id]", { id: part.id })}
          >{recordTitle(part.name, kindKeyLabel(part.kind_key))}</a
        >{/each}
    </nav>

    <header class="detail-header">
      <div class="detail-title">
        <span class="detail-kind"
          >{#if node.kind.key === "book"}<BookOpen
              size={22}
            />{:else if node.kind.key === "document"}<FileText
              size={22}
            />{:else if isContainer}<Box size={22} />{:else}<PackageOpen
              size={22}
            />{/if}</span
        >
        <div>
          <div class="title-line">
            <h1>{shownTitle}</h1>
            {#if loading}<span class="refreshing" role="status"
                ><LoaderCircle class="spin" size={15} /><span
                  class="visually-hidden">{t("Refreshing this record")}</span
                ></span
              >{/if}
            {#if node.display_title_suggested}<span
                class="chip suggested-title"
                title={t(
                  "Processing suggested this name. Edit the record to accept or change it.",
                )}>{t("Suggested name")}</span
              >{/if}
            {#if node.code}<span
                class="chip record-code"
                title={t("Record code")}>{formatCode(node.code)}</span
              >{/if}
          </div>
          <p class="location">
            <MapPin size={14} />
            {formatBreadcrumb(node.breadcrumb.slice(0, -1))}
          </p>
        </div>
      </div>
      <div class="page-actions">
        <span
          class:warning={node.record_state === "needs_review"}
          class="status-pill">{recordStateLabel(node.record_state)}</span
        >{#if node.record_state === "captured" && node.archived_at === null}<button
            class="button primary"
            type="button"
            disabled={!node.observations.length}
            title={node.observations.length
              ? t("Start background classification from an original capture")
              : t("This captured record has no original capture to process")}
            onclick={openProcessDialog}
            ><Sparkles size={16} /> {t("Process")}</button
          >{/if}{#if node.record_state === "ready" && node.archived_at === null && reclassifiableObservations.length}<button
            class="button"
            type="button"
            title={t("Prepare a reviewable correction from original evidence")}
            onclick={openReclassificationDialog}
            ><Sparkles size={16} /> {t("Reclassify")}</button
          >{/if}<button
          class="button"
          type="button"
          onclick={() => (editing ? void cancelEdit() : (editing = true))}
          ><Pencil size={16} /> {t("Edit")}</button
        >{#if lendable && !loan && !node.archived_at}<button
            class="button"
            type="button"
            onclick={() => (lending = true)}
            ><HandHelping size={16} /> {t("Lend")}</button
          >{/if}{#if stockable && !isStocked(stock) && !node.archived_at}<button
            class="button"
            type="button"
            title={t("Say how many to keep, or put it on the shopping list")}
            onclick={() => (stocking = true)}
            ><ShoppingCart size={16} /> {t("Stock")}</button
          >{/if}{#if canShare && !node.archived_at}<button
            class="button"
            type="button"
            title={t("Make a link for somebody without an account")}
            onclick={() => (sharing = node?.id ?? null)}
            ><Link2 size={16} /> {t("Share")}</button
          >{/if}<button
          class="button primary"
          type="button"
          onclick={activeLabel ? printLabel : createLabel}
          ><Printer size={16} /> {t("Label")}</button
        >
      </div>
    </header>

    {#if !node.archived_at}
      {#key `${node.id} ${sharedCount}`}
        <ShareLinks recordId={node.id} canStop={canShare} />
      {/key}
    {/if}

    {#if node.archived_at && node.left_as}
      <section class="card record-line" aria-label={t("What happened to it")}>
        <Archive size={18} />
        <p>
          {t("{leftAs}, archived on {date}", {
            leftAs: LEFT_AS[node.left_as],
            date: longDate(node.archived_at.slice(0, 10)),
          })}
        </p>
      </section>
    {/if}

    {#if whole}
      <section class="card record-line" aria-label={t("Part of")}>
        <Wrench size={18} />
        <p>
          {#if whole.name}
            <Rich
              parts={rich("Part of <link>{name}</link>", { name: whole.name })}
              >{#snippet link(text)}<a
                  href={resolve("/catalogue/[id]", { id: whole.id })}>{text}</a
                >{/snippet}</Rich
            >
          {:else}
            <Rich parts={rich("Part of <link>an unnamed record</link>")}
              >{#snippet link(text)}<a
                  href={resolve("/catalogue/[id]", { id: whole.id })}>{text}</a
                >{/snippet}</Rich
            >
          {/if}
        </p>
        {#if !node.archived_at}<div class="line-actions">
            <button
              class="button small"
              type="button"
              disabled={takingOut}
              title={node.kept_before_id
                ? locations.find(({ id }) => id === node?.kept_before_id)?.name
                  ? t("Back to {name}", {
                      name: locations.find(
                        ({ id }) => id === node?.kept_before_id,
                      )!.name,
                    })
                  : t("Back to its old place")
                : t("It has no earlier place, so it will be loose")}
              onclick={() => void takeOut()}
              ><Undo2 size={15} /> {t("Take out")}</button
            >
          </div>{/if}
      </section>
    {/if}

    {#if isStocked(stock)}
      {@const buy = node.archived_at ? 0 : buyCount(stock)}
      <section class="card record-line" aria-label={t("Stock")}>
        <ShoppingCart size={18} />
        <p>
          {stockText(stock)}{#if buy}.
            <a href={resolve("/shopping")}>{t("Buy {buy}", { buy })}</a>{/if}
        </p>
        {#if !node.archived_at}<div class="line-actions">
            <button
              class="button small"
              type="button"
              disabled={counting || stock.quantity === 0}
              onclick={() => void usedOne()}
              ><Minus size={15} /> {t("Used one")}</button
            >
            <button
              class="button small"
              type="button"
              disabled={counting}
              onclick={() => (addingStock = true)}
              ><Plus size={15} /> {t("Add")}</button
            >
            {#if stockable}<button
                class="button ghost small"
                type="button"
                disabled={counting}
                onclick={() => (stocking = true)}>{t("Change")}</button
              >{/if}
          </div>{/if}
      </section>
    {/if}

    {#if loan}
      {@const today = localToday()}
      <section class="card record-line" aria-label={t("Loan")}>
        <HandHelping size={18} />
        <p>
          {#if loan.lentTo}<Rich
              parts={loan.lentOn
                ? rich("Lent to <person>{person}</person> since {lentOn}", {
                    person: loan.lentTo,
                    lentOn: longDate(loan.lentOn),
                  })
                : rich("Lent to <person>{person}</person>", {
                    person: loan.lentTo,
                  })}
              >{#snippet person(text)}<a href={resolve("/loans")}>{text}</a
                >{/snippet}</Rich
            >{#if loan.dueBack},&nbsp;{/if}{/if}{#if loan.dueBack}<span
              class:late={loan.dueBack < today}
              >{loan.lentTo
                ? t("due back {date}", { date: longDate(loan.dueBack) })
                : t("Due back {date}", { date: longDate(loan.dueBack) })} · {dueWhen(
                loan.dueBack,
                today,
              )}</span
            >{/if}
        </p>
        {#if !node.archived_at}<div class="line-actions">
            <button
              class="button small"
              type="button"
              disabled={returning}
              onclick={() => void returned()}
              ><Undo2 size={15} /> {t("Returned")}</button
            >
            {#if lendable}<button
                class="button ghost small"
                type="button"
                disabled={returning}
                onclick={() => (lending = true)}>{t("Change")}</button
              >{/if}
          </div>{/if}
      </section>
    {/if}

    {#if node.record_state === "captured" && node.archived_at === null && !node.observations.length}
      <p class="process-unavailable" role="status">
        {t(
          "This captured record has no original capture to send for processing.",
        )}
      </p>
    {/if}

    {#if processStatus}
      <section class="card process-status" role="status">
        <div>
          <p class="eyebrow">{t("Last processing request")}</p>
          <h2>
            {processStatus.reused
              ? t("Existing run reused")
              : t("Processing queued")}
          </h2>
          <p class="muted small-copy">
            {processStatus.reused
              ? t(
                  "The server reused an existing run for this original capture. You can request processing again if that run later stops or fails.",
                )
              : t(
                  "The original photo and note stay unchanged while Pandary prepares suggestions in the background. You can request processing again if it later stops or fails.",
                )}
          </p>
        </div>
        <div class="card-actions">
          <a class="button small" href={resolve("/activity")}
            >{t("Open Activity")}</a
          ><a class="button small ghost" href={resolve("/review")}
            >{t("Open Review")}</a
          >
        </div>
      </section>
    {/if}

    {#if reclassificationStatus}
      <section class="card reclassification-status" role="status">
        <div>
          <p class="eyebrow">{t("Correction candidate")}</p>
          <h2>{reclassificationStateTitle(reclassificationStatus.state)}</h2>
          <p class="muted small-copy">
            {reclassificationStateCopy(reclassificationStatus)}
          </p>
        </div>
        <div class="card-actions">
          <button
            class="button small ghost"
            type="button"
            disabled={reclassificationRefreshing}
            onclick={refreshReclassificationStatus}
            >{#if reclassificationRefreshing}<LoaderCircle
                class="spin"
                size={15}
              />{:else}<RotateCcw size={15} />{/if}
            {t("Refresh")}</button
          >
          {#if reclassificationStatus.state === "proposed"}<a
              class="button small"
              href={resolve("/review?queue=corrections")}
              >{t("Review correction")}</a
            >{/if}
        </div>
      </section>
    {/if}

    {#if editing}
      <section class="card edit-panel">
        <label class="field"
          ><span>{t("Name")}</span><input
            class="input"
            bind:value={name}
            placeholder={node.display_title ?? ""}
            maxlength="320"
          /></label
        >
        <label class="field"
          ><span>{t("Kind")}</span><select
            class="select"
            bind:value={kindDraft}
            disabled={kindLockedByReview}
            aria-describedby={kindLockedByReview
              ? "kind-review-note"
              : undefined}
            >{#each kindOptions as option (option.key)}<option
                value={option.key}>{kindName(option.display_name)}</option
              >{/each}</select
          >{#if kindLockedByReview}<small
              id="kind-review-note"
              class="kind-note"
              >{t("Books and documents change kind through review.")}</small
            >{/if}</label
        >
        <label class="field location-field"
          ><span>{t("Location")}</span><select
            class="select"
            bind:value={parentId}
            ><option value="">{t("Loose / unassigned")}</option
            >{#if whole}<option value={FITTED}
                >{whole.name
                  ? t("Part of {name}", { name: whole.name })
                  : t("Part of an unnamed record")}</option
              >{/if}{#each locations as location (location.id)}<option
                value={location.id}
                >{withCode(
                  location.name ||
                    t("Unnamed ({kind})", {
                      kind: kindName(location.kind.display_name),
                    }),
                  location.code,
                )}</option
              >{/each}</select
          ></label
        >
        <label class="field description-field"
          ><span>{t("Description")}</span><textarea
            class="textarea"
            bind:value={description}></textarea></label
        >
        <div class="attribute-editor">
          <div>
            <strong>{t("Searchable properties")}</strong><small
              >{t("User values take priority over later AI proposals.")}</small
            >
          </div>
          <div class="attribute-fields">
            {#each displayedDefinitions as definition (definition.id)}
              <PropertyValueInput
                {definition}
                bind:value={attributeDrafts[definition.key]}
                bind:unit={attributeUnits[definition.key]}
                suggested={suggestedKeys.includes(definition.key)}
                disabled={saving}
              />
            {/each}
          </div>
          {#if suggestedKeys.length && orderedDefinitions.length > displayedDefinitions.length}
            <button
              class="button ghost small"
              type="button"
              onclick={() => (showAllProperties = true)}
            >
              {t("More properties · {count}", {
                count: orderedDefinitions.length - displayedDefinitions.length,
              })}
            </button>
          {:else if suggestedKeys.length && showAllProperties}
            <button
              class="button ghost small"
              type="button"
              onclick={() => (showAllProperties = false)}
            >
              {t("Show suggested and populated properties")}
            </button>
          {/if}
        </div>
        <div class="two-column metadata-edit-row">
          <label class="field"
            ><span>{t("Add a Category")}</span><select
              class="select"
              bind:value={classificationDraft}
              aria-describedby="category-assignment-help"
              ><option value="">{t("Choose an existing Category")}</option
              >{#each categoryOptions as option (option.id)}<option
                  value={option.id}
                  >{option.full_path.map(categoryName).join(" / ")}</option
                >{/each}</select
            ><small id="category-assignment-help"
              >{t(
                "Categories are managed in Settings. Existing legacy or archived assignments remain readable below and cannot be selected here.",
              )}</small
            ></label
          >
          <label class="field"
            ><span>{t("Add tags")} <small>{t("comma-separated")}</small></span
            ><input
              class="input"
              bind:value={tagsDraft}
              placeholder={t("repair, workshop, metric")}
            /></label
          >
        </div>
        <CollectionMembershipEditor
          nodeId={node.id}
          membershipVersion={node.collection_membership_version}
          acceptedCollections={node.collections}
          onupdated={applyCollectionMembership}
          onserverrefresh={applyCollectionServerRefresh}
        />
        <div class="edit-actions">
          <button
            class="button ghost"
            type="button"
            onclick={() => void cancelEdit()}>{t("Cancel")}</button
          ><button
            class="button primary"
            type="button"
            disabled={saving}
            onclick={save}
            >{#if saving}<LoaderCircle class="spin" size={16} />{:else}<Save
                size={16}
              />{/if}
            {t("Save changes")}</button
          >
        </div>
      </section>
    {/if}

    {#if lineageAction === "manual-split" || lineageAction === "quantity-split"}
      <section class="card lineage-action-panel">
        {#key `${node.id}:${lineageAction}`}
          <SplitEditor
            source={node}
            activeKinds={nodeKinds}
            initialParts={lineageAction === "quantity-split"
              ? quantitySplitSeeds()
              : undefined}
            initialInheritSourceFacts={lineageAction === "quantity-split"}
            conservedQuantity={lineageAction === "quantity-split"
              ? recordQuantity
              : null}
            note={lineageAction === "quantity-split"
              ? "Quantity-preserving split from the web catalogue"
              : "Manual split from the web catalogue"}
            oncancel={cancelLineageAction}
            onsuccess={handleSplitSuccess}
            onversionconflict={handleSplitVersionConflict}
          />
        {/key}
      </section>
    {:else if lineageAction === "merge"}
      <section class="card lineage-action-panel">
        <div class="card-header">
          <div>
            <p class="eyebrow">{t("Merge duplicates")}</p>
            <h2>{t("Keep this record, archive the duplicates")}</h2>
            <p class="muted small-copy">
              {t(
                "Evidence is combined. This record’s current facts win; conflicting source facts remain visible in history.",
              )}
            </p>
          </div>
          <button
            class="button ghost small"
            type="button"
            disabled={lineageBusy}
            onclick={cancelLineageAction}>{t("Cancel")}</button
          >
        </div>
        <form
          class="merge-search"
          onsubmit={(event) => {
            event.preventDefault();
            void searchMergeCandidates();
          }}
        >
          <label class="field"
            ><span>{t("Find records of the same kind")}</span><input
              class="input"
              bind:value={mergeQuery}
              placeholder={t("Name, note, property, or label")}
            /></label
          >
          <button class="button" type="submit" disabled={mergeSearching}
            >{#if mergeSearching}<LoaderCircle
                class="spin"
                size={16}
              />{:else}<Search size={16} />{/if}
            {t("Search")}</button
          >
        </form>
        {#if mergeSelected.length}
          <div class="merge-selected">
            <strong>{t("Will be archived after merge")}</strong
            >{#each mergeSelected as candidate (candidate.id)}<button
                type="button"
                onclick={() => removeMergeCandidate(candidate)}
                ><span
                  >{candidate.title ||
                    t("Unnamed ({kind})", {
                      kind: kindName(candidate.kind.display_name),
                    })}</span
                ><small
                  >{t("version {version} · remove", {
                    version: candidate.version,
                  })}</small
                ></button
              >{/each}
          </div>
        {/if}
        <div class="merge-results">
          {#each mergeResults as candidate (candidate.id)}
            <button
              type="button"
              onclick={() => selectMergeCandidate(candidate)}
            >
              <span class="merge-thumb"
                >{#if candidate.representative_media_id}<img
                    src={mediaUrl(
                      candidate.representative_media_id,
                      "thumbnail",
                    )}
                    alt=""
                  />{:else}<PackageOpen size={18} />{/if}</span
              >
              <span
                ><strong
                  >{candidate.title ||
                    t("Unnamed ({kind})", {
                      kind: kindName(candidate.kind.display_name),
                    })}</strong
                ><small
                  >{t("{breadcrumb} · version {version}", {
                    breadcrumb:
                      candidate.breadcrumb
                        .map((part) => part.name || kindKeyLabel(part.kind_key))
                        .join(" / ") || t("Loose / unassigned"),
                    version: candidate.version,
                  })}</small
                ></span
              >
              <Plus size={16} />
            </button>
          {:else}{#if !mergeSearching}<p class="muted small-copy">
                {t(
                  "No additional matching records are shown. Try a broader name or an empty search.",
                )}
              </p>{/if}{/each}
        </div>
        <div class="lineage-action-footer">
          <label class="check-row"
            ><input type="checkbox" bind:checked={combineMergeQuantity} /><span
              ><strong>{t("Combine quantities")}</strong><small
                >{t("Missing quantities count as one unit.")}</small
              ></span
            ></label
          >
          <button
            class="button primary"
            type="button"
            disabled={lineageBusy || !mergeSelected.length}
            onclick={confirmMerge}
            >{#if lineageBusy}<LoaderCircle
                class="spin"
                size={16}
              />{:else}<GitMerge size={16} />{/if}
            {t(
              "{count, plural, one {Merge # record} other {Merge # records}}",
              {
                count: mergeSelected.length,
              },
            )}</button
          >
        </div>
      </section>
    {/if}

    {#if splitSuccess}
      <SplitSuccessNotice
        summary={splitSuccess}
        ondismiss={() => (splitSuccess = null)}
      />
    {/if}

    {#if node.crop_derivative_status}
      <CropDerivativeStatus
        status={node.crop_derivative_status}
        refreshing={cropDerivativeRefreshing}
        onrefresh={refreshCropDerivativeStatus}
      />
    {/if}

    <nav class="tabs detail-tabs" aria-label={t("Record sections")}>
      {#if node.document || node.kind.key === "document"}<button
          class:active={activeTab === "document"}
          class="tab"
          type="button"
          onclick={() => void selectTab("document")}>{t("Document")}</button
        >{/if}
      {#if node.kind.key === "book"}<button
          class:active={activeTab === "book"}
          class="tab"
          type="button"
          onclick={() => void selectTab("book")}
          ><BookOpen size={15} /> {t("Book metadata")}</button
        >{/if}
      {#each [["overview", t("Overview")], ["evidence", t( "Evidence · {count}", { count: media.length } )], ["metadata", t( "Metadata · {count}", { count: acceptedAttributes.length + node.field_values.length + node.taxons.length + node.tags.length } )], ["history", t( "History · {count}", { count: node.lineage_events.length } )], ["contents", t( "Contents · {storedCount}", { storedCount } )]] as tab (tab[0])}
        <button
          class:active={activeTab === tab[0]}
          class="tab"
          type="button"
          onclick={() => void selectTab(tab[0] as typeof activeTab)}
          >{tab[1]}</button
        >
      {/each}
    </nav>

    {#if activeTab === "document"}
      {#key node.id}<DocumentPanel
          {node}
          ondirty={(dirty) => (documentDirty = dirty)}
          onchanged={refreshRecord}
          selectedRevision={$page.url.searchParams.get("document_revision") ??
            ""}
        />{/key}
    {:else if activeTab === "book"}
      <BookPanel {node} onchanged={load} />
    {:else if activeTab === "overview"}
      <RequestList record={node} onanswer={load} />
      <PartsCard
        whole={{
          id: node.id,
          title: shownTitle,
          version: node.version,
          archived: Boolean(node.archived_at),
          hadParts: node.had_parts ?? false,
        }}
        places={locations}
        bind:adding={addingPart}
        bind:takingApart
        onchange={load}
      />
      <div class="split-grid">
        <section class="card overview-card">
          {#if imageMedia.length}<div class="hero-media">
              {#each imageMedia.slice(0, 4) as item (item.id)}<div
                  class="hero-image"
                >
                  <a
                    href={mediaUrl(item.id, "original")}
                    rel="external"
                    onclick={(event) =>
                      openLightbox(event, item, t("Evidence for this record"))}
                    ><img
                      src={mediaUrl(item.id, "preview")}
                      alt={t("Evidence for this record")}
                    /></a
                  >
                  <div class="image-actions">
                    {#if !node.archived_at}<button
                        type="button"
                        aria-label={t("Crop this photo")}
                        onclick={(event) => openCrop(event, item)}
                        ><Crop size={13} /> {t("Crop")}</button
                      >{/if}<button
                      type="button"
                      disabled={Boolean(representativeBusyId) ||
                        (node.representative_media_id === item.id &&
                          node.representative_media_source === "manual")}
                      onclick={() => setRepresentative(item.id)}
                      >{#if representativeBusyId === item.id}<LoaderCircle
                          class="spin"
                          size={13}
                        />{:else}<Star
                          size={13}
                          fill={node.representative_media_id === item.id
                            ? "currentColor"
                            : "none"}
                        />{/if}
                      {node.representative_media_id === item.id
                        ? t("Cover · {badge}", {
                            badge: coverBadgeLabel(coverCopy.badge),
                          })
                        : t("Use as cover")}</button
                    >
                  </div>
                </div>{/each}
            </div>
            {#if imageMedia.length > 1}<div class="photo-toolbar">
                <span class="muted small-copy"
                  >{t("{count, plural, one {# photo} other {# photos}}", {
                    count: imageMedia.length,
                  })}</span
                >
                {#if imageMedia.length > 4}<a
                    href={mediaUrl(imageMedia[0]!.id, "original")}
                    class="button small"
                    rel="external"
                    onclick={(event) =>
                      openLightbox(
                        event,
                        imageMedia[0]!,
                        t("Photos for this record"),
                      )}>{t("View all photos")}</a
                  >{/if}
                <button
                  class="button small"
                  type="button"
                  disabled={Boolean(node.archived_at) ||
                    evidenceUploading ||
                    Boolean(evidenceRemovingId)}
                  onclick={openPhotoOrder}
                  ><ArrowUpDown size={15} /> {t("Reorder photos")}</button
                >
              </div>{/if}
          {/if}
          <div class="overview-copy">
            <h2>
              {t("Description")}{#if node.display_description_suggested}<span
                  class="chip suggested-title"
                  title={t(
                    "Processing suggested this description. Accept or change it under Metadata.",
                  )}>{t("Suggested")}</span
                >{/if}
            </h2>
            <p>
              {node.display_description ||
                node.description ||
                node.observations.find((item) => item.raw_user_text)
                  ?.raw_user_text ||
                t(
                  "No description yet. The record is still useful through its location, media, and label.",
                )}
            </p>
          </div>
          {#if overviewAttributes.length || node.taxons.length || node.tags.length}<div
              class="overview-copy"
            >
              <h2>{t("Searchable properties")}</h2>
              {#if service}
                <p class="service-line">
                  {#if service.on}
                    <span
                      >{t("Next service {date}", {
                        date: longDate(service.on),
                      })} · {dueWhen(service.on, localToday())}</span
                    >
                  {:else}
                    <span
                      >{t(
                        "Add when it was last serviced to see the date.",
                      )}</span
                    >
                  {/if}
                  {#if !node.archived_at && canRecordService(attributeDefinitions)}
                    <button
                      class="button small"
                      type="button"
                      disabled={markingServiced}
                      onclick={() => void markServiced()}
                      ><Check size={15} /> {t("Serviced today")}</button
                    >
                  {/if}
                </p>
              {/if}
              <div class="property-grid">
                {#each overviewAttributes as attribute (attribute.id)}<div>
                    <span>{propertyName(attribute.display_name)}</span><strong
                      >{display(attribute.value)}{attribute.unit
                        ? ` ${attribute.unit}`
                        : ""}</strong
                    ><small
                      >{sourceKindLabel(
                        attribute.source_kind,
                      )}{attribute.confidence !== null
                        ? ` · ${Math.round(attribute.confidence * 100)}%`
                        : ""}</small
                    >
                  </div>{/each}{#each node.taxons.filter((taxon) => taxon.review_state !== "rejected") as taxon (taxon.id)}<div
                  >
                    <span>{t("Category")}</span><strong
                      >{categoryPath(taxon)}</strong
                    ><small
                      >{taxon.governance_state === "governed" &&
                      !taxon.archived_at
                        ? sourceKindLabel(taxon.source_kind)
                        : taxon.governance_state === "governed"
                          ? t("Archived · {source}", {
                              source: sourceKindLabel(taxon.source_kind),
                            })
                          : t("Legacy · {source}", {
                              source: sourceKindLabel(taxon.source_kind),
                            })}</small
                    >
                  </div>{/each}{#each node.tags.filter((tag) => tag.review_state !== "rejected") as tag (tag.id)}<div
                  >
                    <span>{t("Tag")}</span><strong>{tag.name}</strong><small
                      >{sourceKindLabel(tag.source_kind)}</small
                    >
                  </div>{/each}
              </div>
            </div>{/if}
          {#if node.collections?.length}
            <div class="overview-copy collection-summary">
              <div class="collection-summary-heading">
                <h2>{t("Collections")}</h2>
                <small>{t("Virtual groupings · location unchanged")}</small>
              </div>
              <div class="result-facets">
                {#each node.collections as collection (collection.id)}<span
                    class:archived={Boolean(collection.archived_at)}
                    class="chip active"
                    >{collection.archived_at
                      ? t("{name} · archived", {
                          name: collection.display_name,
                        })
                      : collection.display_name}</span
                  >{/each}
              </div>
            </div>
          {/if}
        </section>
        <aside class="detail-aside">
          <section class="card info-card">
            <h2>{t("Record")}</h2>
            <dl>
              <div>
                <dt>{t("Kind")}</dt>
                <dd>{kindName(node.kind.display_name)}</dd>
              </div>
              <div class="container-row">
                <dt id="holds-things-label">{t("Holds other things")}</dt>
                <dd class="container-control">
                  {#if containerBusy}<LoaderCircle
                      class="spin"
                      size={14}
                    />{/if}<button
                    class="switch"
                    class:on={isContainer}
                    type="button"
                    role="switch"
                    aria-checked={isContainer}
                    aria-labelledby="holds-things-label"
                    aria-describedby={containerNote
                      ? "holds-things-note"
                      : undefined}
                    disabled={Boolean(containerNote) || containerBusy}
                    onclick={() => setContainer(!isContainer)}
                  ></button>
                </dd>
                {#if containerNote}<dd
                    id="holds-things-note"
                    class="container-note"
                  >
                    {containerNote}
                  </dd>{/if}
              </div>
              <div>
                <dt>{t("Version")}</dt>
                <dd>{node.version}</dd>
              </div>
              <div>
                <dt>{t("Created")}</dt>
                <dd>{new Date(node.created_at).toLocaleString(locale())}</dd>
              </div>
              <div>
                <dt>{t("Updated")}</dt>
                <dd>{new Date(node.updated_at).toLocaleString(locale())}</dd>
              </div>
            </dl>
          </section>
          <section class="card info-card">
            <div class="aside-heading">
              <h2>{t("Cover photo")}</h2>
              <Star size={17} />
            </div>
            {#if node.representative_media_id}<p class="muted small-copy">
                {coverCopy.detail}
              </p>
              {#if coverCopy.canReset}<div class="card-actions">
                  <button
                    class="button small"
                    type="button"
                    disabled={Boolean(representativeBusyId)}
                    onclick={() => setRepresentative(null)}
                    >{#if representativeBusyId === "automatic"}<LoaderCircle
                        class="spin"
                        size={15}
                      />{:else}<RotateCcw size={15} />{/if}
                    {coverCopy.resetLabel}</button
                  >
                </div>{/if}{:else}<p class="muted small-copy">
                {t("Attach an image to give this record a visual cover.")}
              </p>{/if}
          </section>
          <section class="card info-card code-card">
            <div class="aside-heading">
              <h2>{t("Code")}</h2>
              <Hash size={17} />
            </div>
            {#if codeEditing}<form class="code-form" onsubmit={saveCode}>
                <label class="field"
                  ><span>{node.code ? t("New code") : t("Code")}</span><input
                    class="input"
                    bind:this={codeInput}
                    bind:value={codeDraft}
                    maxlength="40"
                    required
                    autocomplete="off"
                    spellcheck="false"
                    placeholder={t("12, box_3 or spare_cables")}
                    disabled={Boolean(codeBusy)}
                    onkeydown={(event) => {
                      if (event.key === "Escape") {
                        event.preventDefault();
                        closeCodeEditor();
                      }
                    }}
                  /></label
                >
                <div class="card-actions">
                  <button
                    class="button small ghost"
                    type="button"
                    disabled={Boolean(codeBusy)}
                    onclick={closeCodeEditor}>{t("Cancel")}</button
                  ><button
                    class="button small primary"
                    type="submit"
                    disabled={Boolean(codeBusy) || !codeDraft.trim()}
                    >{#if codeBusy === "set"}<LoaderCircle
                        class="spin"
                        size={15}
                      />{:else}<Save size={15} />{/if}
                    {t("Save")}</button
                  >
                </div>
              </form>{:else if node.code}<strong class="label-code"
                >{formatCode(node.code)}</strong
              >
              {#if node.former_codes?.length}<p class="muted small-copy">
                  {t("Also found by: {codes}", {
                    codes: node.former_codes.join(", "),
                  })}
                </p>{/if}
              {#if codeRemoveConfirm}<p
                  class="muted small-copy code-confirm"
                  role="status"
                >
                  {t(
                    "Remove {code}? Searching for {code} will still find this record.",
                    { code: node.code },
                  )}
                </p>
                <div class="card-actions">
                  <button
                    bind:this={keepCodeButton}
                    class="button small ghost"
                    type="button"
                    disabled={Boolean(codeBusy)}
                    onclick={() => (codeRemoveConfirm = false)}
                    >{t("Keep code")}</button
                  ><button
                    class="button small remove-confirm"
                    type="button"
                    disabled={Boolean(codeBusy)}
                    onclick={removeCode}
                    >{#if codeBusy === "clear"}<LoaderCircle
                        class="spin"
                        size={15}
                      />{:else}<Trash2 size={15} />{/if}
                    {t("Remove code")}</button
                  >
                </div>{:else}<div class="card-actions">
                  <button
                    class="button small"
                    type="button"
                    disabled={Boolean(codeBusy)}
                    onclick={openCodeEditor}
                    ><Pencil size={15} /> {t("Change")}</button
                  ><button
                    class="button small ghost"
                    type="button"
                    disabled={Boolean(codeBusy)}
                    onclick={confirmCodeRemoval}
                    ><X size={15} /> {t("Remove")}</button
                  >
                </div>{/if}{:else}<p class="muted small-copy">
                {t("A short code you can write on it or say aloud.")}
              </p>
              <div class="card-actions">
                <button
                  class="button small"
                  type="button"
                  disabled={Boolean(codeBusy)}
                  onclick={assignNextCode}
                  >{#if codeBusy === "assign"}<LoaderCircle
                      class="spin"
                      size={15}
                    />{:else}<Hash size={15} />{/if}
                  {t("Assign next code")}</button
                ><button
                  class="button small ghost"
                  type="button"
                  disabled={Boolean(codeBusy)}
                  onclick={openCodeEditor}>{t("Choose code")}</button
                >
              </div>{/if}
          </section>
          <section class="card info-card">
            <div class="aside-heading">
              <h2>{t("Label")}</h2>
              <Tag size={17} />
            </div>
            {#if activeLabel}<strong class="label-code"
                >{activeLabel.human_code}</strong
              >
              <p class="muted small-copy">
                {#if node.code}{t(
                    "Labels print the record code {code}, with this permanent code underneath.",
                    { code: formatCode(node.code) },
                  )}{:else}{t(
                    "Permanent label code. A printed label and a handwritten label can refer to the same item.",
                  )}{/if}
              </p>
              <label class="field label-marking-field">
                <span>{t("Physical label")}</span>
                <select
                  class="select"
                  aria-label={t("Physical label type")}
                  value={activeLabel.marking_method}
                  disabled={labelMarkingBusy}
                  onchange={(event) =>
                    void changeLabelMarking(
                      event.currentTarget.value as
                        "unrecorded" | "printed" | "handwritten",
                      event.currentTarget,
                    )}
                >
                  <option value="unrecorded">{t("Not recorded")}</option>
                  <option value="printed">{t("Printed")}</option>
                  <option value="handwritten">{t("Handwritten")}</option>
                </select>
              </label>
              <div class="card-actions">
                <button class="button small" type="button" onclick={printLabel}
                  ><Printer size={15} /> {t("Print")}</button
                >
              </div>{:else}<p class="muted small-copy">
                {t("A UUID-backed label can be created at any time.")}
              </p>
              <div class="card-actions">
                <button class="button small" type="button" onclick={createLabel}
                  >{t("Create label")}</button
                >
              </div>{/if}
          </section>
          <section class="card info-card">
            <div class="aside-heading">
              <h2>{t("Record structure")}</h2>
              <History size={17} />
            </div>
            {#if node.archived_at}<p class="muted small-copy">
                {t(
                  "This record is historical. Its split and merge lineage remains available.",
                )}
              </p>{:else if node.direct_child_count > 0}<p
                class="muted small-copy"
              >
                {#if storedCount > 0}{t(
                    "Move this container’s contents before splitting or merging the container itself.",
                  )}{:else}{t(
                    "Take its parts out before splitting or merging it.",
                  )}{/if}
              </p>{:else}<p class="muted small-copy">
                {t(
                  "Separate multiple items from one capture, preserve a bundled quantity, or consolidate duplicate captures without deleting evidence.",
                )}
              </p>
              <div class="organize-actions">
                <button
                  class="button small"
                  type="button"
                  disabled={lineageBusy}
                  onclick={beginManualSplit}
                  ><GitFork size={15} /> {t("Split into items")}</button
                >{#if recordQuantity > 1}<button
                    class="button small"
                    type="button"
                    disabled={lineageBusy}
                    onclick={beginQuantitySplit}
                    ><GitFork size={15} />
                    {t("Split {count, plural, one {# unit} other {# units}}", {
                      count: recordQuantity,
                    })}</button
                  >{/if}<button
                  class="button small"
                  type="button"
                  disabled={lineageBusy}
                  onclick={beginMerge}
                  ><GitMerge size={15} /> {t("Merge duplicates")}</button
                >
              </div>{/if}{#if !node.archived_at && !node.kind.is_structural}<p
                class="muted small-copy structure-parts"
              >
                {node.part_count
                  ? t("Say what else it is made of, or what it is a part of.")
                  : t(
                      "If it is made of other things, or fitted in one, say so here. Each part keeps its own record.",
                    )}
              </p>
              <div class="organize-actions">
                <button
                  class="button small"
                  type="button"
                  onclick={() => void startAddingPart()}
                  ><Plus size={15} /> {t("Add a part")}</button
                >{#if !whole}<button
                    class="button small"
                    type="button"
                    onclick={() => (fitting = true)}
                    ><Wrench size={15} /> {t("Fit into…")}</button
                  >{/if}{#if (stock.quantity ?? 1) > 1 && node.direct_child_count === 0}<button
                    class="button small"
                    type="button"
                    onclick={() => (takingSome = true)}
                    ><Minus size={15} /> {t("Take some out…")}</button
                  >{/if}
              </div>{/if}{#if node.lineage_events.length}<button
                class="button small ghost history-link"
                type="button"
                onclick={() => (activeTab = "history")}
                >{t(
                  "{count, plural, one {View # lineage event} other {View # lineage events}}",
                  { count: node.lineage_events.length },
                )}</button
              >{/if}
          </section>
          <button
            class="button archive-button"
            type="button"
            onclick={toggleArchive}
            >{#if node.archived_at}<RotateCcw size={16} />
              {t("Restore record")}{:else}<Archive size={16} />
              {t("Archive record")}{/if}</button
          >
          <button
            class="button archive-button delete-button"
            type="button"
            onclick={openDeleteDialog}
            ><Trash2 size={16} /> {t("Delete item")}</button
          >
        </aside>
      </div>
    {:else if activeTab === "evidence"}
      <div class="evidence-section-header">
        <div>
          <h2>{t("Original evidence")}</h2>
          <p>{t("Photos, recordings, and files attached to this item.")}</p>
        </div>
        <div class="evidence-header-actions">
          {#if imageMedia.length > 1}<button
              class="button small"
              type="button"
              disabled={Boolean(node.archived_at) ||
                evidenceUploading ||
                Boolean(evidenceRemovingId)}
              onclick={openPhotoOrder}
              ><ArrowUpDown size={15} /> {t("Reorder photos")}</button
            >{/if}
          <button
            class="button small"
            type="button"
            disabled={evidenceUploading || Boolean(node.archived_at)}
            onclick={() => evidenceInput?.click()}
            >{#if evidenceUploading}<LoaderCircle
                class="spin"
                size={15}
              />{:else}<Plus size={15} />{/if}
            {t("Add evidence")}</button
          ><input
            class="visually-hidden"
            type="file"
            aria-label={t("Add evidence")}
            accept="image/jpeg,image/png,image/webp,image/avif,image/heic,image/heif,audio/mpeg,audio/mp4,audio/ogg,audio/wav,audio/webm,audio/flac,audio/3gpp,application/pdf,text/plain"
            bind:this={evidenceInput}
            onchange={(event) =>
              void addEvidence(event.currentTarget.files?.[0])}
          />
        </div>
      </div>
      {#if node.observations.length}
        <section class="evidence-grid" aria-label={t("Original evidence")}>
          {#each node.observations as observation (observation.id)}
            <article class="card evidence-card">
              <div class="card-header">
                <div>
                  <h2>{observationKindLabel(observation.kind)}</h2>
                  <p class="muted small-copy">
                    {new Date(
                      observation.captured_at || observation.received_at,
                    ).toLocaleString(locale())}
                  </p>
                </div>
                <span class="status-pill">{t("Original")}</span>
              </div>
              {#if observation.media.length}
                <div class="media-grid">
                  {#each observation.media as item (item.id)}
                    <div class="evidence-media">
                      {#if item.mime_type.startsWith("image/")}
                        <div class="evidence-image">
                          <a
                            href={mediaUrl(item.id, "original")}
                            rel="external"
                            onclick={(event) =>
                              openLightbox(event, item, t("Original evidence"))}
                            ><img
                              src={mediaUrl(item.id, "preview")}
                              alt={t("Original evidence")}
                            /></a
                          >
                          <div class="image-actions">
                            {#if !node.archived_at}<button
                                type="button"
                                aria-label={t("Crop this photo")}
                                onclick={(event) => openCrop(event, item)}
                                ><Crop size={13} /> {t("Crop")}</button
                              >{/if}<button
                              type="button"
                              disabled={Boolean(representativeBusyId) ||
                                (node.representative_media_id === item.id &&
                                  node.representative_media_source ===
                                    "manual")}
                              onclick={() => setRepresentative(item.id)}
                              ><Star
                                size={13}
                                fill={node.representative_media_id === item.id
                                  ? "currentColor"
                                  : "none"}
                              />
                              {node.representative_media_id === item.id
                                ? t("Cover")
                                : t("Use as cover")}</button
                            >
                          </div>
                        </div>
                      {:else if item.mime_type.startsWith("audio/")}
                        {@const asrJob = transcriptionJob(
                          observation.id,
                          item.id,
                        )}
                        <figure class="evidence-audio">
                          <figcaption>
                            <strong>{t("Audio evidence")}</strong><small
                              >{t("Original recording · {mimeType}", {
                                mimeType: item.mime_type,
                              })}</small
                            >
                          </figcaption>
                          <audio
                            controls
                            preload="metadata"
                            src={mediaUrl(item.id, "preview")}
                            aria-label={t("Original audio evidence")}
                          ></audio><a
                            class="evidence-audio-link"
                            href={mediaUrl(item.id, "original")}
                            target="_blank"
                            rel="external noreferrer"
                            >{t("Open original audio")}</a
                          >
                          <div class="audio-transcription">
                            {#if asrJob?.state === "succeeded"}<span
                                class="status-pill positive"
                                >{t("Transcribed")}</span
                              >{:else if asrJob?.state === "queued" || asrJob?.state === "running" || asrJob?.state === "retry_wait"}<span
                                class="status-pill"
                                >{asrJob.state === "running"
                                  ? t("Transcribing")
                                  : t("Transcription queued")}</span
                              ><button
                                class="button small ghost"
                                type="button"
                                onclick={refreshTranscriptionJobs}
                                >{t("Refresh")}</button
                              >{:else}<button
                                class="button small"
                                type="button"
                                disabled={Boolean(transcriptionBusyId)}
                                onclick={() =>
                                  transcribeAudio(observation.id, item.id)}
                                >{#if transcriptionBusyId === item.id}<LoaderCircle
                                    class="spin"
                                    size={15}
                                  />{:else}<Sparkles size={15} />{/if}
                                {asrJob?.state === "failed"
                                  ? t("Retry transcription")
                                  : t("Transcribe")}</button
                              >{/if}
                          </div>
                        </figure>
                      {:else}
                        <a
                          class="button small"
                          href={mediaUrl(item.id, "original")}
                          target="_blank"
                          rel="external noreferrer"
                          >{t("Open {mimeType}", {
                            mimeType: item.mime_type,
                          })}</a
                        >
                      {/if}
                      <div class="evidence-media-controls">
                        {#if removeCandidateId === item.id}<span
                            >{t("Remove from this item?")}</span
                          ><button
                            class="button small ghost"
                            type="button"
                            onclick={() => (removeCandidateId = "")}
                            >{t("Cancel")}</button
                          ><button
                            class="button small remove-confirm"
                            type="button"
                            disabled={Boolean(evidenceRemovingId)}
                            onclick={() =>
                              removeEvidence(observation.id, item.id)}
                            >{#if evidenceRemovingId === item.id}<LoaderCircle
                                class="spin"
                                size={14}
                              />{/if}
                            {t("Remove")}</button
                          >{:else}<button
                            class="button small ghost"
                            type="button"
                            disabled={Boolean(evidenceRemovingId) ||
                              Boolean(node.archived_at)}
                            onclick={() => (removeCandidateId = item.id)}
                            ><Trash2 size={14} /> {t("Remove")}</button
                          >{/if}
                      </div>
                    </div>
                  {/each}
                </div>
              {/if}
              {#if !node.archived_at && node.direct_child_count === 0 && observation.media.some( (item) => item.mime_type.startsWith("image/") )}
                <div class="evidence-actions">
                  <button
                    class="button small"
                    type="button"
                    disabled={lineageBusy}
                    onclick={beginManualSplit}
                  >
                    <GitFork size={15} />
                    {t("Split or crop this record")}
                  </button>
                </div>
              {/if}
              {#if observation.raw_user_text}
                <section class="evidence-note" aria-label={t("Captured note")}>
                  <h3>{t("Captured note")}</h3>
                  <p>{observation.raw_user_text}</p>
                </section>
              {/if}
              {#if transcriptsForObservation(observation.id).length}
                <TranscriptHistory
                  entries={transcriptsForObservation(observation.id)}
                  history={node.transcript_history}
                  observationId={observation.id}
                />
              {/if}
            </article>
          {/each}
        </section>
      {:else if !node.transcript_history.length}
        <section class="card empty-state">
          <div class="empty-state-copy">
            <span class="empty-state-icon"><ImageIcon size={24} /></span>
            <h2>{t("No evidence attached")}</h2>
            <p>{t("This may have been created manually.")}</p>
          </div>
        </section>
      {/if}
      {#if unmatchedTranscriptHistory.length}
        <TranscriptHistory
          entries={unmatchedTranscriptHistory}
          history={node.transcript_history}
        />
      {/if}
      {#if transcriptHistoryPartial}
        <p class="transcript-history-notice" role="status">
          {t("Transcript provenance is partial.")}
          {#if node.transcript_history_truncated}
            {t(
              "The server returned a bounded history: showing the latest {count} of {total} transcript entries.",
              {
                count: node.transcript_history.length,
                total: node.transcript_history_count,
              },
            )}
          {:else}
            {t(
              "Malformed, duplicate, or excess entries were omitted; only verified entries are shown.",
            )}
          {/if}
        </p>
      {/if}
    {:else if activeTab === "metadata"}
      <section class="card metadata-table">
        <div class="card-header">
          <div>
            <h2>{t("Attributed metadata")}</h2>
            <p class="muted small-copy">
              {t("Source and review state stay visible.")}
            </p>
          </div>
          <Sparkles size={18} class="muted" />
        </div>
        {#each node.field_values as item (item.id)}<div class="metadata-row">
            <span
              ><strong>{fieldLabel(item.field_key)}</strong><small
                >{t("Field")}</small
              ></span
            ><span>{display(item.value)}</span><span class="status-pill"
              >{reviewStateLabel(item.review_state)}</span
            ><small>{fieldValueProvenance(item)}</small>
          </div>{/each}{#each node.attributes as item (item.id)}<div
            class="metadata-row"
          >
            <span
              ><strong>{propertyName(item.display_name)}</strong><small
                >{t("Property")}</small
              ></span
            ><span>{display(item.value)}{item.unit ? ` ${item.unit}` : ""}</span
            ><span class="status-pill"
              >{reviewStateLabel(item.review_state)}</span
            ><small>{sourceKindLabel(item.source_kind)}</small>
          </div>{/each}{#each node.taxons as item (item.id)}<div
            class="metadata-row"
          >
            <span
              ><strong>{t("Category")}</strong><small
                >{t("Governed taxonomy")}</small
              ></span
            ><span>{categoryPath(item)}</span><span class="status-pill"
              >{reviewStateLabel(item.review_state)}</span
            ><small
              >{item.governance_state === "governed" && !item.archived_at
                ? sourceKindLabel(item.source_kind)
                : item.governance_state === "governed"
                  ? t("Archived · {source}", {
                      source: sourceKindLabel(item.source_kind),
                    })
                  : t("Legacy · {source}", {
                      source: sourceKindLabel(item.source_kind),
                    })}</small
            >
          </div>{/each}{#each node.tags as item (item.id)}<div
            class="metadata-row"
          >
            <span><strong>{t("Tag")}</strong><small>{t("Keyword")}</small></span
            ><span>{item.name}</span><span class="status-pill"
              >{reviewStateLabel(item.review_state)}</span
            ><small>{sourceKindLabel(item.source_kind)}</small>
          </div>{/each}{#if !node.field_values.length && !node.attributes.length && !node.taxons.length && !node.tags.length}<div
            class="empty-state"
          >
            <div class="empty-state-copy">
              <h2>{t("No metadata proposals yet")}</h2>
              <p>
                {t("The original capture remains searchable and editable.")}
              </p>
            </div>
          </div>{/if}
      </section>
    {:else if activeTab === "history"}
      <LineageHistory events={node.lineage_events} nodeId={node.id} {display} />
    {:else}
      {#if children.length}<section class="card">
          {#each children as child (child.id)}<a
              class="list-row"
              href={resolve("/catalogue/[id]", { id: child.id })}
              ><span class="row-icon"
                >{#if child.kind.suggests_children}<Box
                    size={18}
                  />{:else}<PackageOpen size={18} />{/if}</span
              ><span class="row-copy"
                ><strong
                  >{recordTitle(
                    child.title,
                    kindName(child.kind.display_name),
                  )}</strong
                ><small
                  >{t("{kind} · {state}", {
                    kind: kindName(child.kind.display_name),
                    state: recordStateLabel(child.record_state),
                  })}</small
                ></span
              >{#if child.record_state === "archived"}<span class="status-pill"
                  >{t("Archived")}</span
                >{/if}<ChevronRight size={17} class="muted" /></a
            >{/each}
        </section>
        <LoadMore
          shown={children.length}
          total={contents?.total}
          hasMore={contents?.has_more ?? false}
          loading={contentsLoading}
          onmore={() => void loadMoreContents()}
        />{:else}<section class="card empty-state">
          <div class="empty-state-copy">
            <span class="empty-state-icon"><Check size={24} /></span>
            <h2>{t("Nothing directly inside")}</h2>
            <p>
              {t(
                "Capture an item into this location, or move an existing record here.",
              )}
            </p>
            <a
              class="button primary"
              href={resolve(`/capture?destination=${node.id}`)}
              >{t("Capture here")}</a
            >
          </div>
        </section>{/if}
    {/if}
    {#if cropTarget}
      {@const target = cropTarget}
      <CropPhotoDialog
        nodeId={node.id}
        nodeVersion={node.version}
        media={target.media}
        returnFocus={target.trigger}
        onclose={() => (cropTarget = null)}
        oncropped={cropSaved}
        onrefreshed={(detail) => (node = normalizeNodeDetail(detail))}
      />
    {/if}
    {#if lightboxOpen && lightboxImages.length}
      <EvidenceLightbox
        images={lightboxImages}
        initialIndex={lightboxInitialIndex}
        returnFocus={lightboxTrigger}
        onclose={closeLightbox}
      />
    {/if}
    {#if reclassificationDialogOpen}
      <Dialog
        labelledby="reclassification-dialog-title"
        busy={reclassificationSubmitting}
        returnFocus={reclassificationTrigger}
        onclose={closeReclassificationDialog}
      >
        <div class="process-dialog card">
          <div class="card-header">
            <div>
              <p class="eyebrow">{t("Correction candidate")}</p>
              <h2 id="reclassification-dialog-title">
                {t("Reclassify this record")}
              </h2>
              <p class="muted small-copy">
                {t(
                  "Pandary will compare original evidence with your note and prepare a candidate for review. The current record remains unchanged until you explicitly accept it.",
                )}
              </p>
            </div>
            <button
              class="icon-button"
              type="button"
              aria-label={t("Close reclassification dialog")}
              data-autofocus
              disabled={reclassificationSubmitting}
              onclick={closeReclassificationDialog}><X size={18} /></button
            >
          </div>
          <form class="process-dialog-form" onsubmit={requestReclassification}>
            {#if reclassifiableObservations.length === 1}
              <p class="process-source">
                <strong>{t("Original capture")}</strong><span
                  >{processObservationLabel(
                    reclassifiableObservations[0],
                  )}</span
                >
              </p>
            {:else}
              <label class="field"
                ><span>{t("Original capture")}</span><select
                  class="select"
                  bind:value={reclassificationSelectedObservationId}
                  required
                  aria-describedby="reclassification-source-help"
                  ><option value="" disabled
                    >{t("Select original evidence")}</option
                  >{#each reclassifiableObservations as observation (observation.id)}<option
                      value={observation.id}
                      >{processObservationLabel(observation)}</option
                    >{/each}</select
                ><small id="reclassification-source-help"
                  >{t(
                    "Choose the original capture that best shows what needs correcting.",
                  )}</small
                ></label
              >
            {/if}
            <label class="field"
              ><span
                >{t("What should Pandary reconsider?")}
                <small>{t("optional")}</small></span
              ><textarea
                class="textarea"
                bind:value={reclassificationNote}
                maxlength="2000"
                placeholder={t(
                  "For example: this is a Bluetooth printer, not a power bank.",
                )}
                aria-describedby="reclassification-note-help"></textarea><small
                id="reclassification-note-help"
                >{t(
                  "This is context for the correction candidate, not an edit to the original capture. {count}/2000",
                  { count: reclassificationNote.length },
                )}</small
              ></label
            >
            {#if reclassificationError}<p class="process-error" role="alert">
                {reclassificationError}
              </p>{/if}
            <div class="process-dialog-actions">
              <button
                class="button ghost"
                type="button"
                disabled={reclassificationSubmitting}
                onclick={closeReclassificationDialog}>{t("Cancel")}</button
              ><button
                class="button primary"
                type="submit"
                disabled={reclassificationSubmitting ||
                  !reclassificationSelectedObservationId}
                >{#if reclassificationSubmitting}<LoaderCircle
                    class="spin"
                    size={16}
                  />{/if}
                {t("Prepare correction")}</button
              >
            </div>
          </form>
        </div>
      </Dialog>
    {/if}
    {#if processDialogOpen}
      <Dialog
        labelledby="process-dialog-title"
        busy={processSubmitting}
        returnFocus={processTrigger}
        onclose={closeProcessDialog}
      >
        <div class="process-dialog card">
          <div class="card-header">
            <div>
              <p class="eyebrow">{t("Background processing")}</p>
              <h2 id="process-dialog-title">{t("Process this capture")}</h2>
              <p class="muted small-copy">
                {t(
                  "The original photo and note stay unchanged. Pandary will prepare reviewable suggestions in the background.",
                )}
              </p>
            </div>
            <button
              class="icon-button"
              type="button"
              aria-label={t("Close process dialog")}
              data-autofocus
              disabled={processSubmitting}
              onclick={closeProcessDialog}><X size={18} /></button
            >
          </div>
          <form class="process-dialog-form" onsubmit={requestProcessing}>
            {#if node.observations.length === 1}
              <p class="process-source">
                <strong>{t("Original capture")}</strong><span
                  >{processObservationLabel(node.observations[0])}</span
                >
              </p>
            {:else}
              <label class="field"
                ><span>{t("Original capture")}</span><select
                  class="select"
                  bind:value={processSelectedObservationId}
                  required
                  aria-describedby="process-source-help"
                  ><option value="" disabled>{t("Select a capture")}</option
                  >{#each node.observations as observation (observation.id)}<option
                      value={observation.id}
                      >{processObservationLabel(observation)}</option
                    >{/each}</select
                ><small id="process-source-help"
                  >{t(
                    "Choose the original capture you want Pandary to classify. This avoids accidentally processing a different observation.",
                  )}</small
                ></label
              >
            {/if}
            <label class="field"
              ><span
                >{t("Context for classification")}
                <small>{t("optional")}</small></span
              ><textarea
                class="textarea"
                bind:value={processContextNote}
                maxlength="2000"
                placeholder={t(
                  "For example: this is a Bluetooth printer, not a power bank.",
                )}
                aria-describedby="process-context-help"></textarea><small
                id="process-context-help"
                >{t(
                  "Attached only to this processing run; it does not edit the original capture. {count}/2000",
                  { count: processContextNote.length },
                )}</small
              ></label
            >
            {#if activeProcessProfiles.length}<label class="field"
                ><span>{t("Processing profile")}</span><select
                  class="select"
                  bind:value={processProfileRevisionId}
                  ><option value="">{t("Workspace capture default")}</option
                  >{#each activeProcessProfiles as profile (profile.id)}<option
                      value={profile.id}>{profile.label}</option
                    >{/each}</select
                ><small
                  >{t(
                    "Choose passive processing for this item while keeping a connected model as the capture default.",
                  )}</small
                ></label
              >{/if}
            {#if processError}<p class="process-error" role="alert">
                {processError}
              </p>{/if}
            <div class="process-dialog-actions">
              <button
                class="button ghost"
                type="button"
                disabled={processSubmitting}
                onclick={closeProcessDialog}>{t("Cancel")}</button
              ><button
                class="button primary"
                type="submit"
                disabled={processSubmitting || !processSelectedObservationId}
                >{#if processSubmitting}<LoaderCircle
                    class="spin"
                    size={16}
                  />{/if}
                {t("Process in background")}</button
              >
            </div>
          </form>
        </div>
      </Dialog>
    {/if}
    {#if deleteDialogOpen}
      <Dialog
        labelledby="delete-dialog-title"
        busy={deleting}
        returnFocus={deleteTrigger}
        onclose={closeDeleteDialog}
      >
        <div class="process-dialog card">
          <div class="card-header">
            <div>
              <h2 id="delete-dialog-title">{t("Delete this item?")}</h2>
              <p class="muted small-copy">
                {t(
                  "It will leave the catalogue and any active work will stop. You can restore it from Trash during the recovery period.",
                )}
              </p>
            </div>
            <button
              class="icon-button"
              type="button"
              aria-label={t("Close delete dialog")}
              data-autofocus
              disabled={deleting}
              onclick={closeDeleteDialog}><X size={18} /></button
            >
          </div>
          {#if deleteError}<p class="process-error" role="alert">
              {deleteError}
            </p>{/if}
          <div class="process-dialog-actions">
            <button
              class="button ghost"
              type="button"
              disabled={deleting}
              onclick={closeDeleteDialog}>{t("Cancel")}</button
            ><button
              class="button danger"
              type="button"
              disabled={deleting}
              onclick={deleteItem}
              >{#if deleting}<LoaderCircle
                  class="spin"
                  size={16}
                />{:else}<Trash2 size={16} />{/if}
              {t("Delete item")}</button
            >
          </div>
        </div>
      </Dialog>
    {/if}
    {#if lending}
      <LendDialog
        records={[{ id: node.id, title: shownTitle, version: node.version }]}
        {loan}
        onclose={() => (lending = false)}
        onlent={(person) => {
          lending = false;
          notify(t("Lent to {person}.", { person }), "positive");
          void load();
        }}
        onstale={() => {
          lending = false;
          void load();
        }}
      />
    {/if}
    {#if sharing === node.id}
      <ShareDialog
        recordId={sharing}
        onclose={() => (sharing = null)}
        onshared={() => (sharedCount += 1)}
      />
    {/if}
    {#if archiving}
      <LeftAsDialog
        title={shownTitle}
        partCount={node.part_count ?? 0}
        busy={archiveBusy}
        problem={archiveProblem}
        onclose={() => (archiving = false)}
        onarchive={(reason) => void setArchived(true, reason)}
        ontakeapart={() => {
          archiving = false;
          void selectTab("overview").then(() => (takingApart = true));
        }}
      />
    {/if}
    {#if fitting}
      <PickRecordDialog
        title={(stock.quantity ?? 1) > 1
          ? t("Fit one of “{shownTitle}” into…", { shownTitle })
          : t("Fit “{shownTitle}” into…", { shownTitle })}
        hint={t(
          "It leaves its place and becomes a part. It keeps its own record.",
        )}
        exclude={[node.id]}
        action={() => t("Fit it in")}
        onclose={() => (fitting = false)}
        onpick={fitInto}
      />
    {/if}
    {#if takingSome}
      <TakeDialog
        lot={{
          id: node.id,
          title: shownTitle,
          version: node.version,
          quantity: stock.quantity ?? 1,
        }}
        parentId={node.is_part ? (node.kept_before_id ?? null) : node.parent_id}
        places={locations}
        onclose={() => (takingSome = false)}
        ontaken={(id) => {
          takingSome = false;
          notify(t("Taken out. This is the new record."), "positive");
          void goto(resolve("/catalogue/[id]", { id }));
        }}
      />
    {/if}
    {#if stocking}
      <StockDialog
        record={{ id: node.id, title: shownTitle, version: node.version }}
        {stock}
        onclose={() => (stocking = false)}
        onsaved={() => {
          stocking = false;
          notify(t("Stock saved."), "positive");
          void load();
        }}
        onstale={() => {
          stocking = false;
          void load();
        }}
      />
    {/if}
    {#if addingStock}
      <AddStockDialog
        record={stockedRecord(node)}
        suggested={buyCount(stock)}
        onclose={() => (addingStock = false)}
        onchange={load}
      />
    {/if}
    {#if photoOrderOpen}
      {#key node.id}
        <PhotoOrderEditor
          source={node}
          returnFocus={photoOrderTrigger}
          onclose={() => {
            photoOrderOpen = false;
          }}
          onrefresh={(detail) => {
            node = normalizeNodeDetail(detail);
          }}
          onsaved={(detail) => {
            node = normalizeNodeDetail(detail);
            notify(t("Photo order saved."), "positive");
          }}
        />
      {/key}
    {/if}
  </div>
{/if}

<style>
  .label-marking-field {
    margin-top: 0.75rem;
  }

  .catalogue-detail {
    min-width: 0;
    container-type: inline-size;
  }
  .detail-loading {
    display: flex;
    min-height: 20rem;
    align-items: center;
    justify-content: center;
    gap: 0.7rem;
    color: var(--muted);
  }
  .breadcrumb {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    margin-bottom: 1.2rem;
    overflow: hidden;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .breadcrumb a {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    white-space: nowrap;
  }
  .detail-header {
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    gap: 1.5rem;
    margin-bottom: 1.4rem;
  }
  .detail-title {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 1rem;
  }
  .detail-title > div {
    min-width: 0;
  }
  .title-line {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.6rem;
  }
  .refreshing {
    display: inline-flex;
    flex: none;
    color: var(--muted);
  }
  .overview-copy h2 .suggested-title {
    margin-inline-start: 0.5rem;
    vertical-align: 0.15em;
  }
  /* Same pill as Focus review's "Suggested name". */
  .suggested-title {
    padding: 0.08rem 0.5rem;
    border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--line));
    border-radius: 999px;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.66rem;
    font-weight: 700;
    white-space: nowrap;
  }
  .title-line h1 {
    min-width: 0;
  }
  .record-code {
    flex: 0 0 auto;
  }
  .detail-title h1 {
    font-size: clamp(1.4rem, 2.5vw, 2rem);
    letter-spacing: -0.035em;
    line-height: 1.15;
    overflow-wrap: anywhere;
  }
  .detail-kind {
    display: grid;
    flex: 0 0 3.4rem;
    width: 3.4rem;
    height: 3.4rem;
    place-items: center;
    border-radius: 1rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .location {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    margin: 0.35rem 0 0;
    color: var(--muted);
    font-size: 0.78rem;
  }
  .record-line {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr) auto;
    align-items: center;
    gap: 0.6rem 0.75rem;
    margin-bottom: 1.2rem;
    padding: 0.7rem 0.9rem;
  }
  .record-line p {
    margin: 0;
  }
  .line-actions {
    display: flex;
    gap: 0.4rem;
  }
  .record-line a {
    font-weight: 600;
    text-decoration: underline;
    text-underline-offset: 0.18em;
  }
  .record-line .late {
    color: var(--danger);
    font-weight: 600;
  }
  .process-unavailable {
    margin: -0.7rem 0 1.1rem;
    color: var(--muted);
    font-size: 0.74rem;
  }
  .process-status {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    margin: 0 0 1rem;
    padding: 1rem;
  }
  .process-status h2 {
    margin: 0.15rem 0;
    font-size: 0.95rem;
  }
  .process-status .card-actions {
    flex: 0 0 auto;
    margin-top: 0;
  }
  .reclassification-status {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    margin: 0 0 1rem;
    padding: 1rem;
    border-color: color-mix(in srgb, var(--accent) 50%, var(--line));
  }
  .reclassification-status h2 {
    margin: 0.15rem 0;
    font-size: 0.95rem;
  }
  .reclassification-status .card-actions {
    flex: 0 0 auto;
    margin-top: 0;
  }
  .process-dialog {
    width: min(100%, 38rem);
    max-height: calc(100vh - 2rem);
    overflow: auto;
    box-shadow: var(--shadow-md);
  }
  .process-dialog-form {
    display: grid;
    gap: 1rem;
    padding: 1rem;
  }
  .process-dialog-form > .field {
    display: grid;
    gap: 0.4rem;
  }
  .process-dialog-form small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .process-source {
    display: grid;
    gap: 0.3rem;
    margin: 0;
    padding: 0.75rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .process-source strong {
    font-size: 0.74rem;
  }
  .process-source span {
    color: var(--muted);
    font-size: 0.7rem;
    overflow-wrap: anywhere;
  }
  .process-error {
    margin: 0;
    padding: 0.7rem;
    border: 1px solid var(--danger);
    border-radius: 0.6rem;
    background: var(--danger-wash);
    color: var(--danger);
    font-size: 0.74rem;
  }
  .process-dialog-actions {
    display: flex;
    justify-content: flex-end;
    gap: 0.6rem;
  }
  .edit-panel {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 1rem;
    margin-bottom: 1rem;
    padding: 1rem;
  }
  .description-field,
  .location-field {
    grid-column: 1 / -1;
  }
  .kind-note {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .attribute-editor {
    display: grid;
    grid-column: 1 / -1;
    gap: 0.6rem;
    padding-top: 0.8rem;
    border-top: 1px solid var(--line);
  }
  .attribute-editor > div:first-child {
    display: grid;
  }
  .attribute-editor small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .attribute-fields {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 0.65rem;
  }
  .metadata-edit-row {
    grid-column: 1 / -1;
  }
  .edit-panel :global(.collection-editor) {
    grid-column: 1 / -1;
  }
  .edit-actions {
    display: flex;
    grid-column: 1 / -1;
    justify-content: flex-end;
    gap: 0.6rem;
  }
  .lineage-action-panel {
    display: grid;
    gap: 0.85rem;
    margin-bottom: 1rem;
    padding: 1rem;
  }
  .lineage-action-panel .card-header {
    padding: 0 0 0.75rem;
  }
  .lineage-action-panel h2 {
    margin-top: 0.15rem;
  }
  .lineage-action-footer {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 0.55rem;
    padding-top: 0.75rem;
    border-top: 1px solid var(--line);
  }
  .merge-search {
    display: grid;
    grid-template-columns: 1fr auto;
    align-items: end;
    gap: 0.55rem;
  }
  .merge-results,
  .merge-selected {
    display: grid;
    gap: 0.4rem;
  }
  .merge-results > button {
    display: grid;
    grid-template-columns: 2.5rem 1fr auto;
    align-items: center;
    gap: 0.6rem;
    width: 100%;
    padding: 0.5rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
    color: var(--ink);
    text-align: left;
  }
  .merge-results > button > span:nth-child(2) {
    display: grid;
    min-width: 0;
  }
  .merge-results small,
  .merge-selected small {
    overflow: hidden;
    color: var(--muted);
    font-size: 0.65rem;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .merge-thumb {
    display: grid;
    width: 2.5rem;
    height: 2.5rem;
    overflow: hidden;
    place-items: center;
    border-radius: 0.55rem;
    background: var(--accent-wash);
    color: var(--accent);
  }
  .merge-thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .merge-selected {
    padding: 0.65rem;
    border: 1px solid var(--accent);
    border-radius: 0.7rem;
    background: var(--accent-wash);
  }
  .merge-selected > strong {
    font-size: 0.7rem;
  }
  .merge-selected button {
    display: flex;
    justify-content: space-between;
    gap: 1rem;
    padding: 0.35rem 0;
    border: 0;
    border-top: 1px solid var(--line);
    background: transparent;
    color: var(--ink);
    text-align: left;
  }
  .check-row {
    display: flex;
    align-items: center;
    gap: 0.45rem;
  }
  .check-row span {
    display: grid;
    font-size: 0.7rem;
  }
  .check-row small {
    color: var(--muted);
    font-size: 0.62rem;
  }
  .detail-tabs {
    margin-top: 0.7rem;
  }
  .overview-card {
    overflow: hidden;
  }
  .hero-media {
    display: grid;
    height: min(44vw, 27rem);
    grid-template-columns: repeat(2, 1fr);
    gap: 2px;
    background: var(--line);
  }
  .photo-toolbar {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    flex-wrap: wrap;
    gap: 0.65rem;
    padding: 0.75rem 1rem;
    border-bottom: 1px solid var(--line);
  }
  .photo-toolbar > span {
    margin-right: auto;
  }
  .evidence-header-actions {
    display: flex;
    gap: 0.5rem;
    flex-wrap: wrap;
    justify-content: flex-end;
  }
  .hero-image,
  .evidence-image {
    position: relative;
    min-width: 0;
    overflow: hidden;
  }
  .hero-image {
    min-height: 0;
  }
  .hero-image:only-child {
    grid-column: 1 / -1;
  }
  .hero-image > a {
    display: block;
    height: 100%;
  }
  .hero-image img {
    width: 100%;
    height: 100%;
    min-height: 0;
    object-fit: cover;
  }
  .image-actions {
    position: absolute;
    right: 0.45rem;
    bottom: 0.45rem;
    display: flex;
    flex-wrap: wrap;
    gap: 0.3rem;
    justify-content: flex-end;
  }
  .image-actions button {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    min-height: 2rem;
    padding: 0 0.55rem;
    border: 1px solid rgb(255 255 255 / 0.5);
    border-radius: 0.55rem;
    background: rgb(28 25 31 / 0.82);
    color: white;
    font-size: 0.63rem;
    backdrop-filter: blur(8px);
  }
  .overview-copy {
    padding: 1.2rem;
  }
  .overview-copy + .overview-copy {
    border-top: 1px solid var(--line);
  }
  .overview-copy > p {
    margin: 0.55rem 0 0;
    color: var(--muted);
  }
  .service-line {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem 0.9rem;
    margin: 0.6rem 0 0;
  }
  .property-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.6rem;
    margin-top: 0.8rem;
  }
  .property-grid > div {
    display: grid;
    padding: 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .property-grid span,
  .property-grid small {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .property-grid strong {
    overflow-wrap: anywhere;
    font-size: 0.82rem;
  }
  .collection-summary-heading {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 0.6rem;
  }
  .collection-summary-heading small {
    color: var(--muted);
    font-size: 0.67rem;
  }
  .collection-summary .chip.archived {
    opacity: 0.65;
  }
  .detail-aside {
    display: grid;
    align-content: start;
    gap: 0.8rem;
  }
  .info-card {
    padding: 1rem;
  }
  .info-card dl {
    display: grid;
    gap: 0.6rem;
    margin: 0.8rem 0 0;
  }
  .info-card dl div {
    display: flex;
    justify-content: space-between;
    gap: 1rem;
    padding-top: 0.55rem;
    border-top: 1px solid var(--line);
  }
  .info-card dt {
    color: var(--muted);
    font-size: 0.72rem;
  }
  .info-card dd {
    margin: 0;
    font-size: 0.75rem;
  }
  .info-card dl .container-row {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    gap: 0.35rem 1rem;
  }
  .container-control {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
  }
  .info-card .container-note {
    grid-column: 1 / -1;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .switch:disabled {
    cursor: not-allowed;
    opacity: 0.56;
  }
  .code-form {
    display: grid;
    gap: 0.2rem;
    margin-top: 0.8rem;
  }
  .code-confirm {
    margin: 0.55rem 0 0;
  }
  .code-card .remove-confirm {
    color: var(--danger);
  }
  .aside-heading {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .label-code {
    display: block;
    margin: 0.9rem 0 0.2rem;
    color: var(--accent-ink);
    font-size: 1.35rem;
    letter-spacing: 0.08em;
  }
  .organize-actions {
    display: grid;
    gap: 0.4rem;
    margin-top: 0.7rem;
  }
  .organize-actions .button {
    justify-content: flex-start;
  }
  .history-link {
    width: 100%;
    margin-top: 0.55rem;
  }
  .archive-button {
    width: 100%;
    color: var(--muted);
  }
  .delete-button {
    color: var(--danger);
  }
  .process-dialog .button.danger {
    border-color: var(--danger);
    background: var(--danger-wash);
    color: var(--danger);
  }
  .evidence-section-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    margin-bottom: 0.8rem;
  }
  .evidence-section-header h2 {
    font-size: 1rem;
  }
  .evidence-section-header p {
    margin: 0.25rem 0 0;
    color: var(--muted);
    font-size: 0.72rem;
  }
  .evidence-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 0.8rem;
  }
  .evidence-card {
    min-width: 0;
    overflow: hidden;
  }
  .media-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr));
    gap: 2px;
    padding: 2px;
  }
  .evidence-media {
    display: grid;
    min-width: 0;
    grid-template-rows: minmax(15rem, 1fr) auto;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    overflow: hidden;
  }
  .evidence-media-controls {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 0.45rem;
    min-height: 2.7rem;
    padding: 0.35rem 0.55rem;
    background: var(--raised);
  }
  .evidence-media-controls span {
    margin-right: auto;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .evidence-media-controls .remove-confirm {
    color: var(--danger);
  }
  .evidence-actions {
    display: flex;
    justify-content: flex-end;
    padding: 0.65rem 0.7rem;
  }
  .media-grid > * {
    min-width: 0;
  }
  .media-grid img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .evidence-image a {
    position: absolute;
    inset: 0;
    display: block;
    height: 100%;
  }
  .evidence-audio {
    display: grid;
    align-content: center;
    gap: 0.7rem;
    min-width: 0;
    margin: 0;
    padding: 1rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--raised);
  }
  .evidence-audio figcaption {
    display: grid;
    gap: 0.15rem;
  }
  .evidence-audio strong {
    font-size: 0.78rem;
  }
  .evidence-audio small {
    color: var(--muted);
    font-size: 0.65rem;
    overflow-wrap: anywhere;
  }
  .evidence-audio audio {
    display: block;
    width: 100%;
    min-width: 0;
    max-width: 100%;
  }
  .evidence-audio-link {
    width: fit-content;
    color: var(--accent-ink);
    font-size: 0.7rem;
    font-weight: 700;
  }
  .audio-transcription {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem;
  }
  .evidence-note {
    margin: 0;
    padding: 1rem;
    border-top: 1px solid var(--line);
    color: var(--muted);
  }
  .evidence-note h3 {
    margin: 0 0 0.35rem;
    color: var(--ink);
    font-size: 0.78rem;
  }
  .evidence-note p {
    margin: 0;
    white-space: pre-wrap;
  }
  .transcript-history-notice {
    margin: 0.8rem 0 0;
    padding: 0.7rem 0.85rem;
    border: 1px solid var(--warning);
    border-radius: 0.6rem;
    background: var(--warning-wash);
    color: var(--warning);
    font-size: 0.72rem;
  }
  .metadata-row {
    display: grid;
    grid-template-columns:
      minmax(10rem, 0.7fr) minmax(15rem, 1.3fr)
      auto minmax(6rem, 0.4fr);
    align-items: center;
    gap: 1rem;
    padding: 0.8rem 1rem;
    border-bottom: 1px solid var(--line);
  }
  .metadata-row > span:first-child {
    display: grid;
  }
  .metadata-row small {
    color: var(--muted);
    font-size: 0.7rem;
  }
  .metadata-row > small {
    text-align: right;
  }
  @container (max-width: 52rem) {
    .detail-header {
      align-items: flex-start;
      flex-direction: column;
      gap: 0.9rem;
    }
    .line-actions {
      grid-column: 2 / -1;
    }
    .detail-header .page-actions {
      width: 100%;
      justify-content: flex-start;
    }
    .detail-title h1 {
      overflow-wrap: anywhere;
      white-space: normal;
    }
    .split-grid,
    .edit-panel {
      grid-template-columns: 1fr;
    }
    .description-field,
    .location-field,
    .attribute-editor,
    .metadata-edit-row,
    .edit-actions {
      grid-column: auto;
    }
    .attribute-fields {
      grid-template-columns: 1fr 1fr;
    }
    .metadata-row {
      grid-template-columns: 1fr auto;
    }
    .metadata-row > span:nth-child(2),
    .metadata-row > small {
      grid-column: 1 / -1;
      text-align: left;
    }
    .lineage-action-footer {
      align-items: stretch;
      flex-direction: column;
    }
  }
  @container (max-width: 38rem) {
    .detail-kind {
      display: none;
    }
    .property-grid,
    .attribute-fields,
    .merge-search {
      grid-template-columns: 1fr;
    }
    .lineage-action-footer .button {
      width: 100%;
    }
    .process-status {
      align-items: stretch;
      flex-direction: column;
    }
    .process-status .card-actions {
      margin-top: 0;
    }
    .reclassification-status {
      align-items: stretch;
      flex-direction: column;
    }
    .reclassification-status .card-actions {
      margin-top: 0;
    }
  }
</style>
