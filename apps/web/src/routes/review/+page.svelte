<script lang="ts">
  import LoadError, { failureReason } from "$lib/components/LoadError.svelte";
  import {
    afterNavigate,
    goto,
    replaceState as replaceNavigationState,
  } from "$app/navigation";
  import { resolve } from "$app/paths";
  import Check from "@lucide/svelte/icons/check";
  import CheckCircle2 from "@lucide/svelte/icons/check-circle-2";
  import Crop from "@lucide/svelte/icons/crop";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import Filter from "@lucide/svelte/icons/filter";
  import GitFork from "@lucide/svelte/icons/git-fork";
  import ImageIcon from "@lucide/svelte/icons/image";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Mic from "@lucide/svelte/icons/mic";
  import RefreshCw from "@lucide/svelte/icons/refresh-cw";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import Square from "@lucide/svelte/icons/square";
  import ThumbsDown from "@lucide/svelte/icons/thumbs-down";
  import X from "@lucide/svelte/icons/x";
  import { onMount, tick, untrack } from "svelte";
  import { api, ApiError, mediaUrl } from "$lib/api/client";
  import { referenceData } from "$lib/api/referenceData";
  import { submitReviewDecisions } from "$lib/api/reviewDecisions";
  import type {
    DeferredReviewCapture,
    DeferredReviewCaptureInbox,
    FocusReviewEvidenceUploadManifest,
    FocusReviewEvidenceUploadSession,
    FocusReviewFilter,
    FocusReviewInbox,
    CatalogueResponse,
    FocusReviewDecompositionProposal,
    FocusReviewSlide,
    AttributeDefinition,
    LocationNode,
    LocationTree,
    NodeDetail,
    NodeKind,
    NodeLineageResult,
    NodeProcessResult,
    NodeReclassificationList,
    NodeReclassificationView,
    ReclassificationDecisionOverrides,
    ReviewInbox,
    ReviewProposal,
  } from "$lib/api/types";
  import {
    createFocusEdits,
    focusEditableDescription,
    type FocusCanonicalField,
    type FocusEditDraft,
    type FocusMetadataAction,
  } from "$lib/review/focusEdits.svelte";
  import {
    createFocusTraversal,
    focusInboxPath,
    focusTotalLabel as formatFocusTotal,
  } from "$lib/review/focusTraversal.svelte";
  import { newUuid, sha256Hex } from "$lib/browserCrypto";
  import {
    FocusVoiceRecorder,
    isFocusVoiceRecorderCancelled,
    type FocusVoiceRecorderOutcome,
    type FocusVoiceRecording,
  } from "$lib/focusVoiceRecorder";
  import type {
    ReviewGroup,
    ProposalFamily,
    ActiveReviewSplit,
    CorrectionDraft,
  } from "$lib/review/presentation";
  import RequestList from "$lib/components/requests/RequestList.svelte";
  import ProposalReviewGroup from "$lib/components/review/ProposalReviewGroup.svelte";
  import FocusSuggestions from "$lib/components/review/FocusSuggestions.svelte";
  import DeferredCaptureCard from "$lib/components/review/DeferredCaptureCard.svelte";
  import CorrectionReviewCard from "$lib/components/review/CorrectionReviewCard.svelte";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import LoadMore from "$lib/components/LoadMore.svelte";
  import { appendPage, nextPagePath } from "$lib/api/paging";
  import FocusReviewHeader from "$lib/components/review/FocusReviewHeader.svelte";
  import FocusReviewRail from "$lib/components/review/FocusReviewRail.svelte";
  import CropPhotoDialog from "$lib/components/CropPhotoDialog.svelte";
  import EvidenceLightbox from "$lib/components/EvidenceLightbox.svelte";
  import type { EvidenceLightboxImage } from "$lib/evidenceLightbox";
  import { formatProposalValue } from "$lib/proposalValue";
  import { isMoneyDefinition, parseMoneyDraft } from "$lib/money";
  import MoneyValueInput from "$lib/components/catalogue/MoneyValueInput.svelte";
  import { reclassificationDiff } from "$lib/reclassification";
  import { loanOf, withoutLoan } from "$lib/loans";
  import { moveDestinations } from "$lib/places";
  import SplitEditor from "$lib/components/SplitEditor.svelte";
  import SplitSuccessNotice from "$lib/components/SplitSuccessNotice.svelte";
  import {
    SPLIT_CROP_COORDINATE_SPACE,
    SPLIT_CROP_PRECISION,
    isCanonicalSplitCropRect,
    splitEligibility,
    type SplitPartCrop,
    type SplitPartSeed,
  } from "$lib/splitEditor";
  import {
    splitSuccessSummary,
    type SplitSubmissionMetadata,
    type SplitSuccessSummary,
  } from "$lib/splitSuccess";
  import { notify } from "$lib/stores/toasts";
  import Rich from "$lib/components/Rich.svelte";
  import { locale, rich, t } from "$lib/i18n";
  import { kindName, propertyName } from "$lib/i18n/builtInNames";

  function withoutRecordKeys<T>(
    source: Readonly<Record<string, T>>,
    ...keys: string[]
  ): Record<string, T> {
    const remaining = { ...source };
    for (const key of keys) delete remaining[key];
    return remaining;
  }

  type Decision = "accept" | "edit" | "reject";
  type ReviewMode = "proposals" | "captures" | "corrections";
  const MAX_BULK_ACTIONS = 100;
  const RECORD_STATES: Record<string, string> = {
    captured: t("Captured"),
    enriching: t("Enriching"),
    ready: t("Ready"),
    needs_review: t("Needs review"),
    archived: t("Archived"),
    active: t("Active"),
    deleted: t("Deleted"),
  };
  const PROCESSING_RUN_STATES: Record<string, string> = {
    queued: t("queued"),
    pending: t("pending"),
    running: t("running"),
    completed: t("completed"),
    succeeded: t("succeeded"),
    failed: t("failed"),
    failed_permanent: t("failed permanently"),
    cancelled: t("cancelled"),
  };

  interface ActiveFocusSplit {
    slide: FocusReviewSlide;
    source: NodeDetail;
    proposal: FocusReviewDecompositionProposal | null;
    initialParts?: SplitPartSeed[];
  }

  interface FocusAudioDraft {
    blob: Blob;
    previewUrl: string;
    mimeType: string;
    durationMs: number;
    size: number;
    clientUploadId: string;
    stoppedByLimit: boolean;
  }

  interface ReviewLightboxState {
    images: EvidenceLightboxImage[];
    initialIndex: number;
    trigger: HTMLElement | null;
  }

  type FocusInlineEditor =
    FocusCanonicalField | "placement" | "tags" | "properties";

  let proposals: ReviewProposal[] = $state([]);
  let inboxCursor: string | null = $state(null);
  let inboxLoadingMore = $state(false);
  let affectedRecordCount = $state(0);
  /** The open slide's suggestions panel, so Accept all & next can drive it. */
  let focusSuggestionPanel = $state<FocusSuggestions>();
  let focusSuggestionCount = $state(0);
  /** Every pending suggestion, which can exceed the 500 the inbox returns. */
  let pendingCount = $state(0);
  /** Records render in pages, so hundreds of suggestions stay quick to scroll. */
  const RECORDS_PER_PAGE = 20;
  const INBOX_PAGE_SIZE = 200;
  let shownRecordCount = $state(RECORDS_PER_PAGE);
  let loading = $state(true);
  let inboxLoaded = $state(false);
  let inboxError = $state("");
  let deferredError = $state("");
  let correctionsError = $state("");
  let busy = $state(false);
  let selectedIds: string[] = $state([]);
  let selectionAnchorId: string | null = $state(null);
  let pendingSelectionPointer: { id: string; pointerType: string } | null =
    $state(null);
  let typeFilter = $state("");
  let confidenceFilter = $state<"all" | "low" | "unknown">("all");
  let editingId = $state("");
  let editDraft = $state("");
  let reviewNodeDetails = $state<Record<string, NodeDetail>>({});
  let reviewSplitKinds = $state<NodeKind[]>([]);
  let activeReviewSplit = $state<ActiveReviewSplit | null>(null);
  let reviewSplitOpening = $state<number | null>(null);
  let reviewSplitSubmitting = $state(false);
  let reviewSplitSuccess = $state<SplitSuccessSummary | null>(null);
  let nextReviewSplitOpening = 0;
  let reviewMode = $state<ReviewMode>("proposals");
  let deferredCaptures = $state<DeferredReviewCapture[]>([]);
  let deferredLoaded = $state(false);
  let deferredLoading = $state(false);
  let deferredBusy = $state(false);
  let deferredContextNote = $state("");
  let deferredStatus = $state("");
  let completedDeferredCaptureKeys = $state<string[]>([]);
  let deferredCardHeading: HTMLHeadingElement | undefined = $state();
  let deferredStatusElement: HTMLElement | undefined = $state();
  let focusReview = $state(false);
  let focusViewport = $state(false);
  let focusShortcutHelpOpen = $state(false);
  let reviewLightbox = $state<ReviewLightboxState | null>(null);
  const FOCUS_VIEWPORT_KEY = "pandary-focus-viewport";
  const FOCUS_FILTER_KEY = "pandary-focus-filter";
  /** Find's query string when Focus browses Find results, else null. */
  let focusFindSearch = $state<string | null>(null);
  const focusFindSource = $derived.by(() => {
    if (focusFindSearch === null) return null;
    const query = new URLSearchParams(focusFindSearch).get("q")?.trim();
    return {
      label: query ? t("Results for “{query}”", { query }) : t("Find results"),
      search: focusFindSearch,
      href: resolve(`/catalogue?${focusFindSearch}`),
    };
  });
  const FOCUS_FIND_PAGE = 20;
  const FOCUS_FIND_ID_PAGE = 200;
  const FOCUS_FIND_MAX_RECORDS = 1000;
  const focusTraversal = createFocusTraversal({
    loadPage: (filter, cursor) =>
      focusFindSearch === null
        ? api<FocusReviewInbox>(focusInboxPath(filter, cursor))
        : loadFindFocusPage(focusFindSearch, cursor),
    onSelectionLoaded: focusCurrentSlide,
  });

  /**
   * The Find results, frozen when Focus opens. Edits made in Focus can move a
   * record out of the search, which would shift later offsets and skip
   * records; an index into this list cannot.
   */
  let focusFindIds: string[] | null = null;

  async function loadFindIds(search: string): Promise<string[]> {
    const ids: string[] = [];
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Request-local de-duplication; nothing renders from it.
    const seen = new Set<string>();
    let offset = 0;
    while (ids.length < FOCUS_FIND_MAX_RECORDS) {
      // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Request-local builder; no rendered state observes it.
      const params = new URLSearchParams(search);
      params.set("offset", String(offset));
      params.set("limit", String(FOCUS_FIND_ID_PAGE));
      const page = await api<CatalogueResponse>(`/catalogue?${params}`);
      for (const result of page.results) {
        if (seen.has(result.id)) continue;
        seen.add(result.id);
        ids.push(result.id);
      }
      if (!page.has_more || !page.results.length) break;
      offset += page.results.length;
    }
    return ids.slice(0, FOCUS_FIND_MAX_RECORDS);
  }

  /**
   * The next slides from the frozen Find results. Records without a photo or
   * note have no slide, so read on until one turns up or the list ends.
   */
  async function loadFindFocusPage(
    search: string,
    cursor: string | null,
  ): Promise<FocusReviewInbox> {
    if (cursor === null || focusFindIds === null)
      focusFindIds = await loadFindIds(search);
    const ids = focusFindIds;
    let index = cursor === null ? 0 : Number(cursor) || 0;
    while (index < ids.length) {
      const batch = ids.slice(index, index + FOCUS_FIND_PAGE);
      index += batch.length;
      const query = batch
        .map((id) => `node_id=${encodeURIComponent(id)}`)
        .join("&");
      const { slides } = await api<FocusReviewInbox>(
        `/review/focus/nodes?${query}`,
      );
      if (slides.length)
        return {
          slides,
          next_cursor: index < ids.length ? String(index) : null,
        };
    }
    return { slides: [], next_cursor: null };
  }
  const focusSlides = $derived(focusTraversal.slides);
  const focusFilter = $derived(focusTraversal.filter);
  const focusLoaded = $derived(focusTraversal.loaded);
  const focusLoading = $derived(focusTraversal.loading);
  const focusLoadingMore = $derived(focusTraversal.loadingMore);
  const focusNextCursor = $derived(focusTraversal.nextCursor);
  const focusLoadError = $derived(focusTraversal.loadError);
  const focusCurrentKey = $derived(focusTraversal.currentKey);
  const focusTotalLabel = $derived(
    formatFocusTotal(
      focusTraversal.slides.length,
      focusTraversal.total,
      Boolean(focusTraversal.nextCursor),
    ),
  );
  let focusHeroLink: HTMLAnchorElement | undefined = $state();
  let focusPanel: HTMLDivElement | undefined = $state();
  let focusForwardPending = $state(false);
  let focusForwardOperation = 0;
  let focusContextNotes = $state<Record<string, string>>({});
  let focusAudioDrafts = $state<Record<string, FocusAudioDraft>>({});
  let focusVoiceErrors = $state<Record<string, string>>({});
  let focusVoiceRecorder: FocusVoiceRecorder | null = null;
  let focusRecordingSlideKey = $state<string | null>(null);
  let focusVoiceStarting = $state(false);
  let focusVoiceStartGeneration = 0;
  let focusVoiceDisposed = false;
  let focusProcessingKey = $state<string | null>(null);
  let focusSplitKinds = $state<NodeKind[]>([]);
  let activeFocusSplit = $state<ActiveFocusSplit | null>(null);
  let focusSplitOpening = $state<number | null>(null);
  let focusSplitSubmitting = $state(false);
  let nextFocusSplitOpening = 0;

  const focusEdits = createFocusEdits({
    request: (path) => api<NodeDetail>(path),
    isUnavailable: focusDetailIsUnavailable,
    errorIsUnavailable: focusDetailFailureIsUnavailable,
    onUnavailable: invalidateFocusDetail,
    onDetailMerged: projectFocusNodeDetail,
  });
  const focusNodeDetails = $derived(focusEdits.nodeDetails);
  const focusMetadataRetryActions = $derived(focusEdits.metadataRetryActions);
  const focusDetailLoadingKey = $derived(focusEdits.detailLoadingKey);
  const {
    focusDraft,
    ensureFocusDraft,
    updateFocusDraft,
    setFocusFieldOperation,
    focusEditorError,
    focusEditorConflict,
    setFocusEditorError,
    clearFocusEditorError,
    setFocusEditorConflict,
    clearFocusEditorConflict,
    focusEditorSuccess,
    setFocusEditorSuccess,
    clearFocusEditorSuccess,
    focusIsMutating,
    focusAttributeOperationKey,
    setFocusAttributeOperation,
    focusMetadataError,
    focusMetadataConflict,
    setFocusMetadataError,
    setFocusMetadataConflict,
    clearFocusMetadataFeedback,
    rememberFocusMetadataRetry,
    mergeFocusNodeDetail,
    loadFocusNodeDetail,
    runFocusMutation,
  } = focusEdits;
  let focusEditingField = $state<{
    slideId: string;
    field: FocusCanonicalField;
  } | null>(null);
  let focusPlacementOpenKey = $state<string | null>(null);
  let focusCreatePlaceOpenKey = $state<string | null>(null);
  let focusTagsOpenKey = $state<string | null>(null);
  let focusPropertiesOpenKey = $state<string | null>(null);

  let focusLocations = $state<LocationTree>({ nodes: [], roots: [] });
  let focusLocationsLoaded = false;
  let focusLocationsRequest = 0;
  let focusLocationsLoading = $state(false);
  let focusPlaceKinds = $state<NodeKind[]>([]);
  let focusPlaceKindsLoaded = false;
  let focusPlaceKindsLoading = $state(false);
  let focusAttributeDefinitionsByKind = $state<
    Record<string, AttributeDefinition[]>
  >({});
  let focusAttributeDefinitionLoadingKinds = $state<string[]>([]);
  let focusStatus = $state("");
  let focusSplitSuccess = $state<SplitSuccessSummary | null>(null);
  let focusCaptureHeading: HTMLHeadingElement | undefined = $state();
  let focusNoteInput: HTMLTextAreaElement | undefined = $state();
  let focusTitleInput: HTMLInputElement | undefined = $state();
  let focusDescriptionInput: HTMLTextAreaElement | undefined = $state();
  let focusTagInput: HTMLInputElement | undefined = $state();
  let focusTitleTrigger: HTMLButtonElement | undefined = $state();
  let focusDescriptionTrigger: HTMLButtonElement | undefined = $state();
  let focusPlacementTrigger: HTMLButtonElement | undefined = $state();
  let focusTagsTrigger: HTMLButtonElement | undefined = $state();
  let focusPropertiesTrigger: HTMLButtonElement | undefined = $state();
  let focusPlaceCreateButton: HTMLButtonElement | undefined = $state();
  let focusPlaceCreateNameInput: HTMLInputElement | undefined = $state();
  let focusEntryButton: HTMLButtonElement | undefined = $state();
  let focusSplitTrigger: HTMLButtonElement | undefined = $state();
  let reclassifications: NodeReclassificationView[] = $state([]);
  let correctionsTotal = $state(0);
  let correctionsCursor: string | null = $state(null);
  let correctionsLoadingMore = $state(false);
  let correctionsLoaded = $state(false);
  // Waiting is the default: finished corrections are history and, being newer, can
  // push one that still needs a decision off the first page.
  let correctionsScope: "waiting" | "all" = $state("waiting");
  const correctionsPath = $derived(
    correctionsScope === "waiting"
      ? "/reclassifications?limit=50&state=generating&state=proposed"
      : "/reclassifications?limit=50",
  );
  let correctionsLoading = $state(false);
  let correctionActionId = $state("");
  let correctionDrafts: Record<string, CorrectionDraft> = $state({});
  let correctionErrors: Record<string, string> = $state({});
  let expandedEvidenceNodeIds = $state<string[]>([]);
  /* eslint-disable svelte/prefer-svelte-reactivity -- Nonreactive request caches and write queues; rendered status lives in separate $state fields. */

  const focusAttributeDefinitionRequests = new Map<
    string,
    Promise<AttributeDefinition[] | null>
  >();
  const focusAttributeDefinitionRequestGenerations = new Map<string, number>();
  /* eslint-enable svelte/prefer-svelte-reactivity */

  const visible = $derived(
    proposals.filter((proposal) => {
      if (typeFilter && proposal.subject_type !== typeFilter) return false;
      if (
        confidenceFilter === "low" &&
        (proposal.confidence === null || proposal.confidence >= 0.7)
      )
        return false;
      if (confidenceFilter === "unknown" && proposal.confidence !== null)
        return false;
      return true;
    }),
  );
  const groups = $derived.by((): ReviewGroup[] => {
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Scratch lookup rebuilt by $derived; only the returned groups are rendered.
    const byNode = new Map<string, ReviewGroup>();
    for (const proposal of visible) {
      let group = byNode.get(proposal.node_id);
      if (!group) {
        group = {
          nodeId: proposal.node_id,
          title: proposal.node_title,
          kind: proposal.node_kind,
          representativeMediaId: proposal.representative_media_id,
          proposals: [],
        };
        byNode.set(proposal.node_id, group);
      }
      group.proposals.push(proposal);
    }
    return [...byNode.values()];
  });
  const shownGroups = $derived(groups.slice(0, shownRecordCount));
  // A new filter starts again from the top; deciding suggestions does not.
  $effect(() => {
    void typeFilter;
    void confidenceFilter;
    untrack(() => (shownRecordCount = RECORDS_PER_PAGE));
  });
  const selected = $derived(new Set(selectedIds));
  const reviewSplitBusy = $derived(
    activeReviewSplit !== null || reviewSplitOpening !== null,
  );
  const focusSplitBusy = $derived(
    activeFocusSplit !== null || focusSplitOpening !== null,
  );
  const selectedProposals = $derived(
    proposals.filter((proposal) => selected.has(proposal.id)),
  );
  const selectedCompatible = $derived(compatible(selectedProposals));
  const exceedsBulkActionLimit = $derived(
    selectedProposals.length > MAX_BULK_ACTIONS,
  );
  const allVisibleSelected = $derived(
    visible.length > 0 &&
      visible.every((proposal) => selected.has(proposal.id)),
  );
  const lowConfidence = $derived(
    proposals.filter(
      (proposal) => proposal.confidence !== null && proposal.confidence < 0.7,
    ).length,
  );
  const currentDeferredCapture = $derived(deferredCaptures[0] ?? null);
  const focusCurrentIndex = $derived(focusTraversal.currentIndex);
  const focusCurrentSlideData = $derived(focusTraversal.currentSlide);
  $effect(() => {
    void focusCurrentSlideData?.node_id;
    untrack(() => (focusSuggestionCount = 0));
  });
  const focusCurrentSlideKey = $derived(
    focusCurrentSlideData ? focusCurrentSlideData.slide_id : null,
  );
  const focusRailSlides = $derived(focusTraversal.railSlides);
  let focusHeroMediaId = $state<string | null>(null);
  const focusSlideImages = $derived(
    (focusCurrentSlideData?.media ?? [])
      .filter((media) => media.mime_type.startsWith("image/"))
      .map((media, index) => ({
        id: media.media_asset_id,
        width: media.width,
        height: media.height,
        url: media.content_url,
        preview: mediaUrl(media.media_asset_id, "preview"),
        thumbnail: mediaUrl(media.media_asset_id, "thumbnail"),
        alt: t("Captured evidence {position}", {
          position: media.position + 1,
        }),
        label: t("Captured evidence {index}", { index: index + 1 }),
      })),
  );
  const focusSlideOtherMedia = $derived(
    (focusCurrentSlideData?.media ?? []).filter(
      (media) => !media.mime_type.startsWith("image/"),
    ),
  );
  // The photo chosen in the thumbnail strip; any other slide falls back to its first.
  // A new record starts at the top of its panel.
  $effect(() => {
    void focusCurrentSlideKey;
    if (focusPanel) focusPanel.scrollTop = 0;
  });

  // The neighbouring records' photos are fetched ahead, so moving is instant.
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- A fire-and-forget preload guard; nothing renders from it.
  const preloadedFocusImages = new Set<string>();
  $effect(() => {
    const index = focusTraversal.currentIndex;
    const slides = focusTraversal.slides;
    for (const neighbour of [slides[index + 1], slides[index - 1]]) {
      const image = neighbour?.media.find((media) =>
        media.mime_type.startsWith("image/"),
      );
      if (!image) continue;
      const url = mediaUrl(image.media_asset_id, "preview");
      if (preloadedFocusImages.has(url)) continue;
      preloadedFocusImages.add(url);
      const preload = new Image();
      preload.decoding = "async";
      preload.src = url;
    }
  });
  const focusHeroImage = $derived(
    focusSlideImages.find((image) => image.id === focusHeroMediaId) ??
      focusSlideImages[0] ??
      null,
  );
  const focusStructuralLocations = $derived.by(
    (): Array<LocationNode & { depth: number }> => {
      // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Scratch lookup rebuilt by $derived; only the returned locations are rendered.
      const byParent = new Map<string | null, LocationNode[]>();
      for (const location of focusLocations.nodes) {
        if (!isFocusContainer(location)) continue;
        byParent.set(location.parent_id, [
          ...(byParent.get(location.parent_id) ?? []),
          location,
        ]);
      }
      const flattened: Array<LocationNode & { depth: number }> = [];
      const visit = (id: string, depth: number) => {
        const location = focusLocations.nodes.find(
          (candidate) => candidate.id === id,
        );
        if (!location || flattened.some((candidate) => candidate.id === id))
          return;
        if (!isFocusContainer(location)) return;
        flattened.push({ ...location, depth });
        for (const child of byParent.get(id) ?? []) visit(child.id, depth + 1);
      };
      for (const root of focusLocations.roots) visit(root, 0);
      for (const location of focusLocations.nodes) visit(location.id, 0);
      return flattened;
    },
  );
  // Destinations for the current record: never itself or anything inside it.
  const focusPlacementOptions = $derived.by(() => {
    const slide = focusCurrentSlideData;
    if (!slide) return focusStructuralLocations;
    const allowed = new Set(
      moveDestinations(
        focusLocations.nodes,
        slide.node_id,
        slide.parent_id,
      ).map((location) => location.id),
    );
    return focusStructuralLocations.filter((location) =>
      allowed.has(location.id),
    );
  });
  const focusUsablePlaceKinds = $derived(
    focusPlaceKinds.filter(
      (kind) => kind.is_structural || kind.suggests_children,
    ),
  );
  const correctionDiffs = $derived.by(
    () =>
      new Map(
        reclassifications.map((candidate) => [
          candidate.id,
          reclassificationDiff(candidate),
        ]),
      ),
  );

  /** Focus Review as the address describes it (filter, source, window). */
  function enterFocusFromAddress(params: URLSearchParams): void {
    reviewMode = "captures";
    const focusFilterParam = params.get("focus_filter");
    if (params.get("focus_source") === "find") {
      focusFindSearch = params.get("find") ?? "";
      // Find results are catalogued records, never the Later queue.
      focusTraversal.setFilter("all_editable");
    } else
      focusTraversal.setFilter(
        focusFilterParam === null
          ? storedFocusFilter()
          : focusFilterFromUrl(focusFilterParam),
      );
    const viewportParam = params.get("focus_viewport");
    focusViewport =
      viewportParam === null ? storedFocusViewport() : viewportParam === "1";
    enterFocusReview();
  }

  function queueFromAddress(params: URLSearchParams): ReviewMode {
    const queue = params.get("queue");
    return queue === "corrections" || queue === "captures"
      ? queue
      : "proposals";
  }

  let addressGeneration = 0;

  // The page stays mounted when only its address changes (the sidebar's Review
  // link, a link to another queue, Back and Forward), so it follows the address
  // itself. It reads the browser's address: the queue and Focus are written
  // with shallow replaceState, which leaves the router's copy of the URL, and
  // the one it saves for Back and Forward, out of date.
  async function followAddress(): Promise<void> {
    const generation = ++addressGeneration;
    const params = new URL(window.location.href).searchParams;
    if (params.get("focus") === "1") {
      if (!focusReview) enterFocusFromAddress(params);
      return;
    }
    if (focusReview) {
      if (focusVoiceRecorder) await stopFocusVoiceRecording();
      // A later navigation decides while the recording was being kept.
      if (generation !== addressGeneration) return;
      leaveFocusState();
    }
    showReviewMode(queueFromAddress(params));
  }

  afterNavigate(({ from, to, type }) => {
    // Arriving from elsewhere, the page reads its address once it mounts.
    if (type === "enter" || !to || from?.route.id !== to.route.id) return;
    void followAddress();
  });

  let requests = $state<RequestList>();
  onMount(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("focus") === "1") enterFocusFromAddress(params);
    else showReviewMode(queueFromAddress(params));
    void load();
    window.addEventListener("keydown", handleFocusShortcut);
    const finalizeHiddenRecording = () => {
      if (document.visibilityState === "hidden") void stopFocusVoiceRecording();
    };
    document.addEventListener("visibilitychange", finalizeHiddenRecording);
    window.addEventListener("pagehide", finalizeHiddenRecording);
    return () => {
      window.removeEventListener("keydown", handleFocusShortcut);
      document.removeEventListener("visibilitychange", finalizeHiddenRecording);
      window.removeEventListener("pagehide", finalizeHiddenRecording);
      focusTraversal.dispose();
      focusEdits.dispose();
      resetFocusForward();
      focusVoiceDisposed = true;
      focusVoiceRecorder?.dispose();
      focusVoiceRecorder = null;
      focusRecordingSlideKey = null;
      focusVoiceStarting = false;
      for (const draft of Object.values(focusAudioDrafts))
        URL.revokeObjectURL(draft.previewUrl);
    };
  });

  function focusFilterFromUrl(value: string | null): FocusReviewFilter {
    return value === "needs_review" || value === "all_editable"
      ? value
      : "later";
  }

  function readFocusPreference(key: string): string | null {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function writeFocusPreference(key: string, value: string): void {
    try {
      localStorage.setItem(key, value);
    } catch {
      // Private browsing may refuse storage; Focus still works without it.
    }
  }

  /** Focus fills the window unless the person chose the sidebar last time. */
  function storedFocusViewport(): boolean {
    return readFocusPreference(FOCUS_VIEWPORT_KEY) !== "0";
  }

  /** The filter Focus was left on, or the queue most likely to have work. */
  function storedFocusFilter(): FocusReviewFilter {
    const stored = readFocusPreference(FOCUS_FILTER_KEY);
    return stored === null ? "later" : focusFilterFromUrl(stored);
  }

  function showMoreRecords(): void {
    shownRecordCount = Math.min(
      groups.length,
      shownRecordCount + RECORDS_PER_PAGE,
    );
  }

  /** Calls `onnear` whenever the element scrolls within a screen of view. */
  function nearViewport(element: HTMLElement, onnear: () => void) {
    if (typeof IntersectionObserver === "undefined") return {};
    let callback = onnear;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) callback();
      },
      { rootMargin: "0px 0px 100% 0px" },
    );
    observer.observe(element);
    return {
      update(next: () => void) {
        callback = next;
      },
      destroy() {
        observer.disconnect();
      },
    };
  }

  /**
   * Drops decided suggestions and re-reads the server's counts, which cover
   * more than the loaded page; when the page runs out, loads the next one.
   */
  async function forgetDecided(ids: readonly string[]): Promise<void> {
    proposals = proposals.filter((proposal) => !ids.includes(proposal.id));
    selectedIds = selectedIds.filter((id) => !ids.includes(id));
    try {
      const inbox = await api<ReviewInbox>("/review?limit=1");
      pendingCount = inbox.pending_count;
      affectedRecordCount = inbox.affected_record_count;
    } catch {
      // The counts are refreshed on the next full load.
    }
    if (!proposals.length && pendingCount > 0) await load();
  }

  async function load(): Promise<void> {
    loading = true;
    try {
      const inbox = await api<ReviewInbox>(`/review?limit=${INBOX_PAGE_SIZE}`);
      proposals = inbox.proposals;
      inboxCursor = inbox.next_cursor;
      pendingCount = inbox.pending_count;
      affectedRecordCount = inbox.affected_record_count;
      selectedIds = selectedIds.filter((id) =>
        proposals.some((proposal) => proposal.id === id),
      );
      if (
        selectionAnchorId &&
        !proposals.some((proposal) => proposal.id === selectionAnchorId)
      ) {
        selectionAnchorId = null;
      }
      pendingSelectionPointer = null;
      inboxLoaded = true;
      inboxError = "";
    } catch (error) {
      inboxError = failureReason(error);
    } finally {
      loading = false;
    }
  }

  async function loadMoreProposals(): Promise<void> {
    if (!inboxCursor || inboxLoadingMore) return;
    inboxLoadingMore = true;
    try {
      const inbox = await api<ReviewInbox>(
        nextPagePath(`/review?limit=${INBOX_PAGE_SIZE}`, inboxCursor),
      );
      proposals = appendPage(proposals, inbox.proposals, (row) => row.id);
      inboxCursor = inbox.next_cursor;
      pendingCount = inbox.pending_count;
      affectedRecordCount = inbox.affected_record_count;
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not load more review suggestions"),
        "danger",
      );
    } finally {
      inboxLoadingMore = false;
    }
  }

  function deferredCaptureKey(capture: DeferredReviewCapture): string {
    return `${capture.node_id}:${capture.observation_id}`;
  }

  async function loadDeferredCaptures(): Promise<void> {
    const previousCaptureKey = currentDeferredCapture
      ? deferredCaptureKey(currentDeferredCapture)
      : null;
    deferredLoading = true;
    try {
      const inbox = await api<DeferredReviewCaptureInbox>(
        "/review/captures?limit=20",
      );
      deferredCaptures = inbox.captures.filter(
        (capture) =>
          !completedDeferredCaptureKeys.includes(deferredCaptureKey(capture)),
      );
      const nextCaptureKey = currentDeferredCapture
        ? deferredCaptureKey(currentDeferredCapture)
        : null;
      if (nextCaptureKey !== previousCaptureKey) deferredContextNote = "";
      deferredLoaded = true;
      deferredError = "";
    } catch (error) {
      deferredError = failureReason(error);
    } finally {
      deferredLoading = false;
    }
  }

  function showReviewMode(mode: ReviewMode): void {
    reviewMode = mode;
    if (mode === "captures" && !deferredLoaded) void loadDeferredCaptures();
    if (mode === "corrections" && !correctionsLoaded) void loadCorrections();
  }

  /** A queue chosen on the page is written to the address, so reload keeps it. */
  function chooseReviewMode(mode: ReviewMode): void {
    showReviewMode(mode);
    const url = new URL(window.location.href);
    if (mode === "proposals") url.searchParams.delete("queue");
    else url.searchParams.set("queue", mode);
    const query = url.searchParams.toString();
    replaceNavigationState(
      query ? resolve(`/review?${query}${url.hash}`) : resolve("/review"),
      {},
    );
  }

  function editableText(value: unknown): string {
    if (typeof value === "string") return value;
    if (value === null || value === undefined) return "";
    return String(value);
  }

  function editableTags(value: unknown): string {
    return Array.isArray(value)
      ? value
          .filter((item): item is string => typeof item === "string")
          .join(", ")
      : "";
  }

  function newCorrectionDraft(
    candidate: NodeReclassificationView,
  ): CorrectionDraft {
    const diff = reclassificationDiff(candidate);
    const title = editableText(
      diff.fields.find((entry) => entry.key === "title")?.candidate,
    );
    const description = editableText(
      diff.fields.find((entry) => entry.key === "description")?.candidate,
    );
    const tags = editableTags(diff.tags.candidate);
    return {
      title,
      initialTitle: title,
      description,
      initialDescription: description,
      tags,
      initialTags: tags,
      note: "",
    };
  }

  function correctionTitle(candidate: NodeReclassificationView): string {
    if (candidate.node_title?.trim()) return candidate.node_title;
    const node = objectValue(candidate.baseline_snapshot.node);
    if (
      typeof node?.provisional_name === "string" &&
      node.provisional_name.trim()
    ) {
      return node.provisional_name;
    }
    return t("Correction candidate");
  }

  function correctionKind(candidate: NodeReclassificationView): string {
    if (candidate.node_kind?.trim())
      return kindName(sentenceCase(candidate.node_kind));
    return t("catalogue record");
  }

  function correctionMediaUrl(
    _candidate: NodeReclassificationView,
    media: NodeReclassificationView["evidence_media"][number],
  ): string {
    return mediaUrl(media.media_asset_id, "original");
  }

  function showCorrections(scope: "waiting" | "all"): void {
    if (scope === correctionsScope) return;
    correctionsScope = scope;
    correctionsLoaded = false;
    void loadCorrections();
  }

  async function loadCorrections(): Promise<void> {
    correctionsLoading = true;
    try {
      const response = await api<NodeReclassificationList>(correctionsPath);
      reclassifications = response.reclassifications;
      correctionsTotal = response.total;
      correctionsCursor = response.next_cursor;
      addCorrectionDrafts(response.reclassifications);
      correctionsLoaded = true;
      correctionsError = "";
    } catch (error) {
      correctionsError = failureReason(error);
    } finally {
      correctionsLoading = false;
    }
  }

  function addCorrectionDrafts(
    candidates: readonly NodeReclassificationView[],
  ): void {
    const nextDrafts = { ...correctionDrafts };
    for (const candidate of candidates) {
      if (!nextDrafts[candidate.id])
        nextDrafts[candidate.id] = newCorrectionDraft(candidate);
    }
    correctionDrafts = nextDrafts;
  }

  async function loadMoreCorrections(): Promise<void> {
    if (!correctionsCursor || correctionsLoadingMore) return;
    correctionsLoadingMore = true;
    try {
      const response = await api<NodeReclassificationList>(
        nextPagePath(correctionsPath, correctionsCursor),
      );
      reclassifications = appendPage(
        reclassifications,
        response.reclassifications,
        (candidate) => candidate.id,
      );
      correctionsTotal = response.total;
      correctionsCursor = response.next_cursor;
      addCorrectionDrafts(response.reclassifications);
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not load more correction candidates"),
        "danger",
      );
    } finally {
      correctionsLoadingMore = false;
    }
  }

  function correctionDecisionError(error: unknown): string {
    if (error instanceof ApiError && error.status === 409) {
      return t(
        "This candidate is no longer based on the current record. Your edits are still here; refresh, then start a new correction if it is stale.",
      );
    }
    return error instanceof Error
      ? error.message
      : t("Could not record this correction decision");
  }

  function normalisedTags(source: string): string[] {
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Local deduplication scratch space; only the returned array is observed.
    const seen = new Set<string>();
    return source
      .split(",")
      .map((tag) => tag.trim())
      .filter((tag) => {
        if (!tag || seen.has(tag.toLocaleLowerCase())) return false;
        seen.add(tag.toLocaleLowerCase());
        return true;
      });
  }

  function correctionOverrides(
    candidate: NodeReclassificationView,
  ): ReclassificationDecisionOverrides | undefined {
    const draft = correctionDrafts[candidate.id];
    if (!draft) return undefined;
    const fields: Record<string, string | null> = {};
    if (draft.title !== draft.initialTitle)
      fields.title = draft.title.trim() || null;
    if (draft.description !== draft.initialDescription) {
      fields.description = draft.description.trim() || null;
    }
    const overrides: ReclassificationDecisionOverrides = {};
    if (Object.keys(fields).length) overrides.fields = fields;
    if (draft.tags !== draft.initialTags)
      overrides.tags = normalisedTags(draft.tags);
    return Object.keys(overrides).length ? overrides : undefined;
  }

  async function decideCorrection(
    candidate: NodeReclassificationView,
    decision: "accept" | "reject",
  ): Promise<void> {
    if (correctionActionId || candidate.state !== "proposed") return;
    const confirmation =
      decision === "accept"
        ? t("Accept this correction candidate?")
        : t("Reject this correction candidate?");
    if (!window.confirm(confirmation)) return;
    correctionActionId = candidate.id;
    correctionErrors = { ...correctionErrors, [candidate.id]: "" };
    const draft = correctionDrafts[candidate.id];
    try {
      const updated = await api<NodeReclassificationView>(
        `/reclassifications/${candidate.id}/decision`,
        {
          method: "POST",
          json: {
            operation_id: newUuid(),
            expected_version: candidate.version,
            decision,
            ...(decision === "accept" && correctionOverrides(candidate)
              ? { overrides: correctionOverrides(candidate) }
              : {}),
            note: draft?.note.trim() || null,
          },
        },
      );
      reclassifications = reclassifications.map((entry) =>
        entry.id === updated.id ? updated : entry,
      );
      notify(
        decision === "accept"
          ? t("The reviewed correction was accepted.")
          : t("The correction candidate was rejected."),
        "positive",
      );
      window.dispatchEvent(new CustomEvent("pandary:review-changed"));
    } catch (error) {
      correctionErrors = {
        ...correctionErrors,
        [candidate.id]: correctionDecisionError(error),
      };
    } finally {
      correctionActionId = "";
    }
  }

  function correctionStateCopy(candidate: NodeReclassificationView): string {
    switch (candidate.state) {
      case "generating":
        return t(
          "Pandary is preparing a review candidate from the original evidence. Refresh when you want the latest state.",
        );
      case "proposed":
        return t(
          "Compare the candidate with the preserved baseline. It cannot change the record until you accept it.",
        );
      case "failed":
        return t(
          "The current record was not changed. Open the record to start a fresh correction after checking its original evidence.",
        );
      case "stale":
        return t(
          "The record changed after this candidate was made. Keep any useful note, then start a fresh correction from the current record.",
        );
      case "accepted":
        return t("Accepted corrections stay under All as review history.");
      case "rejected":
        return t("Rejected corrections stay under All as review history.");
    }
  }

  async function focusDeferredSurface(): Promise<void> {
    await tick();
    if (currentDeferredCapture) {
      deferredCardHeading?.focus();
    } else {
      deferredStatusElement?.focus();
    }
  }

  function capturedAt(
    capture: Pick<FocusReviewSlide, "observed_at" | "received_at">,
  ): string {
    return new Date(capture.observed_at || capture.received_at).toLocaleString(
      locale(),
    );
  }

  function skipDeferredCapture(): void {
    if (!currentDeferredCapture || deferredBusy) return;
    deferredCaptures = [...deferredCaptures.slice(1), currentDeferredCapture];
    deferredContextNote = "";
    deferredStatus = "";
    void focusDeferredSurface();
  }

  function deferredProcessError(error: unknown): string {
    const status =
      error && typeof error === "object" && "status" in error
        ? Number((error as { status: unknown }).status)
        : null;
    if (status === 409) {
      return t(
        "This capture is still uploading or is already processing. Wait for the queue, then refresh this list.",
      );
    }
    if (status === 422) {
      return t(
        "This server has no capture-processing default yet. Choose one in Settings → Processing, then try again.",
      );
    }
    return error instanceof Error
      ? error.message
      : t("Could not request classification for this capture");
  }

  async function processDeferredCapture(): Promise<void> {
    const capture = currentDeferredCapture;
    if (!capture || capture.processing_run?.active || deferredBusy) return;
    deferredBusy = true;
    try {
      const result = await api<NodeProcessResult>(
        `/nodes/${capture.node_id}/process`,
        {
          method: "POST",
          json: {
            idempotency_key: newUuid(),
            observation_id: capture.observation_id,
            context_note: deferredContextNote.trim() || null,
          },
        },
      );
      completedDeferredCaptureKeys = [
        ...completedDeferredCaptureKeys,
        deferredCaptureKey(capture),
      ];
      deferredCaptures = deferredCaptures.slice(1);
      deferredContextNote = "";
      deferredStatus = result.reused
        ? t(
            "This capture is already in the processing queue. It will appear in ordinary review when suggestions are ready.",
          )
        : t(
            "Classification is running in the background. You can keep working while its suggestions are prepared.",
          );
      if (deferredCaptures.length === 0) await loadDeferredCaptures();
      window.dispatchEvent(new CustomEvent("pandary:review-changed"));
      await focusDeferredSurface();
    } catch (error) {
      notify(deferredProcessError(error), "danger");
    } finally {
      deferredBusy = false;
    }
  }

  async function focusCurrentSlide(): Promise<void> {
    await tick();
    focusCaptureHeading?.focus();
  }

  async function loadFocusTraversal(preserveCurrent = true): Promise<void> {
    if (focusVoiceRecorder) await stopFocusVoiceRecording();
    resetFocusForward();
    // The placement chip names the place, so the tree loads with the queue.
    void loadFocusLocations(true, true);
    await focusTraversal.reload(preserveCurrent);
  }

  function resetFocusForward(): void {
    focusForwardOperation += 1;
    focusForwardPending = false;
  }

  async function withFocusForward<T>(operation: () => Promise<T>): Promise<T> {
    const token = ++focusForwardOperation;
    focusForwardPending = true;
    try {
      return await operation();
    } finally {
      if (token === focusForwardOperation) focusForwardPending = false;
    }
  }

  const loadMoreFocusSlides = focusTraversal.loadMore;
  const maybeLoadMoreFocusSlides = focusTraversal.prefetch;
  const loadNextUnseenFocusSlide = focusTraversal.nextUnseen;

  function setFocusUrl(enabled: boolean): void {
    const url = new URL(window.location.href);
    url.searchParams.set("queue", "captures");
    if (enabled) {
      url.searchParams.set("focus", "1");
      if (focusFindSearch === null)
        url.searchParams.set("focus_filter", focusFilter);
      if (focusViewport) url.searchParams.set("focus_viewport", "1");
      else url.searchParams.delete("focus_viewport");
    } else {
      for (const key of [
        "focus",
        "focus_filter",
        "focus_viewport",
        "focus_source",
        "find",
      ])
        url.searchParams.delete(key);
    }
    replaceNavigationState(
      resolve(`/review?${url.searchParams}${url.hash}`),
      {},
    );
  }

  function enterFocusReview(): void {
    reviewMode = "captures";
    focusReview = true;
    setFocusUrl(true);
    void loadFocusTraversal(false);
  }

  /** Entry from the Review page: the remembered filter and window mode. */
  function openFocusReview(): void {
    focusTraversal.setFilter(storedFocusFilter());
    focusViewport = storedFocusViewport();
    enterFocusReview();
  }

  function toggleFocusViewport(): void {
    focusViewport = !focusViewport;
    writeFocusPreference(FOCUS_VIEWPORT_KEY, focusViewport ? "1" : "0");
    setFocusUrl(true);
  }

  /** Leaves Focus; from Find results, Esc and Leave go back to Find. */
  async function exitFocusReview(returnToFind = true): Promise<void> {
    focusCrop = null;
    if (activeFocusSplit) {
      closeFocusSplit();
      return;
    }
    if (focusSplitOpening !== null) {
      cancelFocusSplitOpening();
      return;
    }
    if (focusVoiceRecorder) await stopFocusVoiceRecording();
    if (focusFindSource && returnToFind) {
      await goto(focusFindSource.href);
      return;
    }
    closeFocusState();
    setFocusUrl(false);
    void tick().then(() => focusEntryButton?.focus());
  }

  function closeFocusState(): void {
    focusFindSearch = null;
    focusFindIds = null;
    focusReview = false;
    focusViewport = false;
    focusShortcutHelpOpen = false;
  }

  /**
   * Leaves Focus Review because the address no longer asks for it. Unlike
   * Escape, which steps back one layer at a time, this closes every layer.
   */
  function leaveFocusState(): void {
    focusCrop = null;
    if (activeFocusSplit) closeFocusSplit();
    if (focusSplitOpening !== null) cancelFocusSplitOpening();
    closeFocusState();
  }

  function handleFocusExitLinkClick(event: MouseEvent): void {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey
    ) {
      return;
    }
    event.preventDefault();
    void exitFocusReview(false);
  }

  async function changeFocusFilter(filter: FocusReviewFilter): Promise<void> {
    if (focusSplitBusy) return;
    if (focusFilter === filter && focusLoaded) return;
    if (focusVoiceRecorder) await stopFocusVoiceRecording();
    focusTraversal.setFilter(filter);
    writeFocusPreference(FOCUS_FILTER_KEY, filter);
    focusStatus = "";
    setFocusUrl(true);
    void loadFocusTraversal(false);
  }

  function focusSlideIndex(slide: FocusReviewSlide): number {
    return focusSlides.findIndex(
      (candidate) => candidate.slide_id === slide.slide_id,
    );
  }

  async function selectFocusSlide(slide: FocusReviewSlide): Promise<void> {
    if (focusSplitBusy) return;
    if (focusCurrentSlideKey !== slide.slide_id && focusVoiceRecorder) {
      await stopFocusVoiceRecording();
    }
    if (focusCurrentSlideKey && focusCurrentSlideKey !== slide.slide_id) {
      clearFocusEditorSuccess(focusCurrentSlideKey);
    }
    if (!focusTraversal.select(slide.slide_id)) return;
    focusStatus = "";
    void focusCurrentSlide();
    maybeLoadMoreFocusSlides();
  }

  async function moveFocusSlide(direction: -1 | 1): Promise<boolean> {
    if (focusSplitBusy) return false;
    const index = focusCurrentIndex;
    if (index < 0) return false;
    const next = focusSlides[index + direction];
    if (next) {
      await selectFocusSlide(next);
      return true;
    }
    if (direction === -1 || !focusNextCursor || focusForwardPending)
      return false;
    return withFocusForward(async () => {
      const appendedSlide = await loadNextUnseenFocusSlide();
      if (!appendedSlide) return false;
      await selectFocusSlide(appendedSlide);
      return true;
    });
  }

  function canShowFocusSplit(slide: FocusReviewSlide): boolean {
    return focusFilter !== "later" && slide.node_state !== "captured";
  }

  function canReviewFocusSplit(slide: FocusReviewSlide): boolean {
    return canShowFocusSplit(slide) && slide.decomposition_proposal !== null;
  }

  function canManuallySplitFocus(slide: FocusReviewSlide): boolean {
    return canShowFocusSplit(slide) && slide.manual_split_allowed;
  }

  function focusProposalRecord(value: unknown): Record<string, unknown> | null {
    return value !== null && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  }

  function focusProposalValue(value: unknown): unknown {
    const record = focusProposalRecord(value);
    return record && "value" in record ? record.value : value;
  }

  function focusProposalText(value: unknown): string | null {
    const unwrapped = focusProposalValue(value);
    return typeof unwrapped === "string" && unwrapped.trim()
      ? unwrapped.trim()
      : null;
  }

  function focusProposalQuantity(item: Record<string, unknown>): number | null {
    const direct = focusProposalValue(item.quantity);
    if (typeof direct === "number" && Number.isInteger(direct) && direct > 0)
      return direct;
    if (!Array.isArray(item.attributes)) return null;
    for (const rawAttribute of item.attributes) {
      const attribute = focusProposalRecord(rawAttribute);
      if (!attribute || attribute.key !== "quantity") continue;
      const value = focusProposalValue(attribute.value);
      if (typeof value === "number" && Number.isInteger(value) && value > 0)
        return value;
    }
    return null;
  }

  function focusProposalMediaIds(value: unknown): string[] {
    return Array.isArray(value)
      ? value.filter(
          (mediaId): mediaId is string => typeof mediaId === "string",
        )
      : [];
  }

  function focusProposalSplitSeeds(
    proposal: FocusReviewDecompositionProposal,
    source: NodeDetail,
    activeKinds: NodeKind[],
  ): SplitPartSeed[] {
    const activeKindKeys = new Set(activeKinds.map((kind) => kind.key));
    const imageMediaIds = new Set(
      source.observations
        .flatMap((observation) => observation.media)
        .filter((media) => media.mime_type.startsWith("image/"))
        .map((media) => media.id),
    );
    const proposalImageIds = proposal.evidence_media_ids.filter((mediaId) =>
      imageMediaIds.has(mediaId),
    );

    return proposal.items.map((item, position) => {
      const kindKey = focusProposalText(item.kind_key);
      const itemMediaIds = focusProposalMediaIds(item.media_asset_ids);
      const assignedImageIds = itemMediaIds.filter(
        (mediaId) =>
          imageMediaIds.has(mediaId) &&
          (proposalImageIds.length === 0 || proposalImageIds.includes(mediaId)),
      );
      const crop = proposalItemCrop(item, source, assignedImageIds);
      const representativeMediaId = crop ? null : (assignedImageIds[0] ?? null);
      return {
        proposalPosition: position,
        name:
          focusProposalText(item.title) ??
          t("Item group {position}", { position: position + 1 }),
        description: focusProposalText(item.description),
        quantity: focusProposalQuantity(item),
        kindKey: kindKey && activeKindKeys.has(kindKey) ? kindKey : null,
        representativeMediaId,
        crop,
        allowedImageMediaIds: assignedImageIds,
      };
    });
  }

  async function openFocusSplit(
    slide: FocusReviewSlide,
    proposal: FocusReviewDecompositionProposal | null,
    trigger: HTMLButtonElement,
  ): Promise<void> {
    if (
      focusSplitBusy ||
      !canShowFocusSplit(slide) ||
      (!proposal && !slide.manual_split_allowed)
    ) {
      return;
    }
    const openingToken = ++nextFocusSplitOpening;
    focusSplitOpening = openingToken;
    focusSplitTrigger = trigger;
    try {
      const [source, kinds] = await Promise.all([
        loadFocusNodeDetail(slide, true),
        referenceData<NodeKind[]>("/nodes/kinds"),
      ]);
      if (focusSplitOpening !== openingToken || !source) return;
      const ineligible = splitEligibility(source);
      if (ineligible) {
        notify(ineligible, "warning");
        return;
      }
      focusSplitKinds = kinds;
      activeFocusSplit = {
        slide,
        source,
        proposal,
        initialParts: proposal
          ? focusProposalSplitSeeds(proposal, source, kinds)
          : undefined,
      };
    } catch (error) {
      if (focusSplitOpening === openingToken) {
        notify(
          error instanceof Error
            ? error.message
            : t("This record is unavailable for splitting."),
          "warning",
        );
      }
    } finally {
      if (focusSplitOpening === openingToken) focusSplitOpening = null;
    }
  }

  function returnFocusToSplitTrigger(): void {
    const trigger = focusSplitTrigger;
    focusSplitTrigger = undefined;
    void tick().then(() => trigger?.focus());
  }

  function cancelFocusSplitOpening(): void {
    if (focusSplitOpening === null) return;
    nextFocusSplitOpening += 1;
    focusSplitOpening = null;
    returnFocusToSplitTrigger();
  }

  function closeFocusSplit(): void {
    if (!activeFocusSplit || focusSplitSubmitting) return;
    activeFocusSplit = null;
    returnFocusToSplitTrigger();
  }

  function discardFocusSplitSource(slideId: string): void {
    focusEdits.discardSlide(slideId);
    const remainingNotes = withoutRecordKeys(focusContextNotes, slideId);
    focusContextNotes = remainingNotes;
  }

  async function advanceAfterFocusSplit(
    slide: FocusReviewSlide,
  ): Promise<void> {
    const currentIndex = focusSlideIndex(slide);
    const wasCurrent = focusCurrentSlideKey === slide.slide_id;
    focusTraversal.remove(slide.slide_id);
    discardFocusSplitSource(slide.slide_id);
    if (!wasCurrent) return;

    const nextLoaded = currentIndex >= 0 ? focusSlides[currentIndex] : null;
    const previousLoaded =
      currentIndex > 0
        ? focusSlides[Math.min(currentIndex - 1, focusSlides.length - 1)]
        : null;
    focusTraversal.select(nextLoaded?.slide_id ?? null);

    if (!nextLoaded && focusNextCursor) {
      await withFocusForward(async () => {
        const appended = await loadNextUnseenFocusSlide();
        if (
          appended &&
          focusSlides.some(
            (candidate) => candidate.slide_id === appended.slide_id,
          )
        ) {
          focusTraversal.select(appended.slide_id);
        }
      });
    }
    if (!focusCurrentKey)
      focusTraversal.select(previousLoaded?.slide_id ?? null);
    await focusCurrentSlide();
    if (!focusLoadError) maybeLoadMoreFocusSlides();
  }

  async function handleFocusSplitSuccess(
    result: NodeLineageResult,
    submission: SplitSubmissionMetadata,
  ): Promise<void> {
    const active = activeFocusSplit;
    if (!active) return;
    focusSplitSubmitting = false;
    activeFocusSplit = null;
    focusSplitTrigger = undefined;
    focusSplitSuccess = splitSuccessSummary(result, submission);
    focusStatus = t(
      "Created {count, plural, one {# catalogue record} other {# catalogue records}} from the original capture.",
      { count: result.result_node_ids.length },
    );
    window.dispatchEvent(new CustomEvent("pandary:review-changed"));
    await advanceAfterFocusSplit(active.slide);
  }

  async function handleFocusSplitConflict(
    refreshed: NodeDetail,
  ): Promise<void> {
    const active = activeFocusSplit;
    if (!active || active.source.id !== refreshed.id) return;
    mergeFocusNodeDetail(active.slide.slide_id, refreshed);
    activeFocusSplit = { ...active, source: refreshed };
  }

  function focusContextNote(slide: FocusReviewSlide): string {
    return focusContextNotes[slide.slide_id] ?? "";
  }

  function updateFocusContextNote(
    slide: FocusReviewSlide,
    value: string,
  ): void {
    focusContextNotes = {
      ...focusContextNotes,
      [slide.slide_id]: value,
    };
  }

  function canRecordFocusVoice(slide: FocusReviewSlide | null): boolean {
    return focusFilter === "later" && canProcessFocusSlide(slide);
  }

  function focusAudioDraft(slide: FocusReviewSlide): FocusAudioDraft | null {
    return focusAudioDrafts[slide.slide_id] ?? null;
  }

  function focusAudioError(slide: FocusReviewSlide): string {
    return focusVoiceErrors[slide.slide_id] ?? "";
  }

  function clearFocusVoiceError(slideId: string): void {
    if (!(slideId in focusVoiceErrors)) return;
    const remaining = withoutRecordKeys(focusVoiceErrors, slideId);
    focusVoiceErrors = remaining;
  }

  function setFocusVoiceError(slideId: string, message: string): void {
    focusVoiceErrors = { ...focusVoiceErrors, [slideId]: message };
  }

  function replaceFocusAudioDraft(
    slideId: string,
    recording: FocusVoiceRecording,
  ): void {
    const existing = focusAudioDrafts[slideId];
    if (existing) URL.revokeObjectURL(existing.previewUrl);
    if (focusVoiceDisposed) return;
    focusAudioDrafts = {
      ...focusAudioDrafts,
      [slideId]: {
        blob: recording.blob,
        previewUrl: URL.createObjectURL(recording.blob),
        mimeType: recording.mimeType,
        durationMs: recording.durationMs,
        size: recording.blob.size,
        clientUploadId: newUuid(),
        stoppedByLimit: recording.stoppedByLimit,
      },
    };
    clearFocusVoiceError(slideId);
    if (recording.stoppedByLimit) {
      setFocusVoiceError(
        slideId,
        t(
          "Voice note saved at the quick-note limit. Replace it if you need a longer explanation.",
        ),
      );
    }
  }

  async function stopFocusVoiceRecording(): Promise<void> {
    const recorder = focusVoiceRecorder;
    if (!recorder) return;
    focusVoiceStartGeneration += 1;
    focusVoiceRecorder = null;
    focusRecordingSlideKey = null;
    focusVoiceStarting = false;
    await recorder.stop();
  }

  function handleFocusVoiceOutcome(
    recorder: FocusVoiceRecorder,
    slideId: string,
    outcome: FocusVoiceRecorderOutcome,
  ): void {
    if (focusVoiceRecorder === recorder) {
      focusVoiceRecorder = null;
      focusRecordingSlideKey = null;
      focusVoiceStarting = false;
    }
    if (focusVoiceDisposed) return;
    if (outcome.kind === "recorded") {
      replaceFocusAudioDraft(slideId, outcome.recording);
      return;
    }
    if (outcome.failure.code !== "cancelled") {
      setFocusVoiceError(slideId, outcome.failure.message);
      notify(outcome.failure.message, "warning");
    }
  }

  async function toggleFocusVoiceRecording(
    slide: FocusReviewSlide,
  ): Promise<void> {
    if (focusVoiceRecorder) {
      if (focusRecordingSlideKey === slide.slide_id)
        await stopFocusVoiceRecording();
      return;
    }
    if (!canRecordFocusVoice(slide) || focusVoiceStarting || focusProcessingKey)
      return;
    const slideId = slide.slide_id;
    const startGeneration = focusVoiceStartGeneration + 1;
    focusVoiceStartGeneration = startGeneration;
    focusVoiceStarting = true;
    clearFocusVoiceError(slideId);
    const recorder = new FocusVoiceRecorder({
      onFinalized: (outcome) =>
        handleFocusVoiceOutcome(recorder, slideId, outcome),
    });
    focusVoiceRecorder = recorder;
    focusRecordingSlideKey = slideId;
    try {
      await recorder.start();
    } catch (error) {
      if (!isFocusVoiceRecorderCancelled(error) && !focusVoiceDisposed) {
        const message =
          error instanceof Error
            ? error.message
            : t("Could not start a voice note.");
        setFocusVoiceError(slideId, message);
        notify(message, "warning");
      }
    } finally {
      if (focusVoiceStartGeneration === startGeneration)
        focusVoiceStarting = false;
    }
  }

  function discardFocusAudioDraft(slideId: string): void {
    const draft = focusAudioDrafts[slideId];
    if (draft) URL.revokeObjectURL(draft.previewUrl);
    const remaining = withoutRecordKeys(focusAudioDrafts, slideId);
    focusAudioDrafts = remaining;
    clearFocusVoiceError(slideId);
  }

  function focusAudioSummary(draft: FocusAudioDraft): string {
    const seconds = Math.max(1, Math.round(draft.durationMs / 1000));
    const kilobytes = Math.max(1, Math.round(draft.size / 1024));
    return t("{seconds}s · {kilobytes} KB · {mimeType}", {
      seconds,
      kilobytes,
      mimeType: draft.mimeType,
    });
  }

  async function uploadFocusAudioDraft(
    slide: FocusReviewSlide,
    draft: FocusAudioDraft,
  ): Promise<void> {
    const manifest: FocusReviewEvidenceUploadManifest = {
      client_upload_id: draft.clientUploadId,
      expected_sha256: await sha256Hex(draft.blob),
      expected_size: draft.size,
      mime_type: draft.mimeType,
      node_id: slide.node_id,
      observation_id: slide.observation_id,
    };
    const upload = await api<FocusReviewEvidenceUploadSession>(
      "/review/focus/evidence/uploads",
      {
        method: "POST",
        json: manifest,
      },
    );
    if (upload.status === "committed") return;
    if (!upload.upload_url) {
      throw new Error(
        t(
          "The server did not provide a voice-note upload URL. Your recording is still saved here.",
        ),
      );
    }
    await api<FocusReviewEvidenceUploadSession>(upload.upload_url, {
      method: "PUT",
      headers: { "Content-Type": draft.mimeType },
      body: draft.blob,
    });
  }

  async function returnFocusToInlineEditor(
    editor: FocusInlineEditor,
  ): Promise<void> {
    await tick();
    const target =
      editor === "title"
        ? focusTitleTrigger
        : editor === "description"
          ? focusDescriptionTrigger
          : editor === "placement"
            ? focusPlacementTrigger
            : editor === "tags"
              ? focusTagsTrigger
              : focusPropertiesTrigger;
    target?.focus();
  }

  let focusCrop = $state<{
    slideId: string;
    nodeId: string;
    nodeVersion: number;
    media: { id: string; width: number | null; height: number | null };
    trigger: HTMLElement | null;
  } | null>(null);

  function openFocusCrop(event: MouseEvent): void {
    const slide = focusCurrentSlideData;
    const image = focusHeroImage;
    if (!slide || !image) return;
    focusCrop = {
      slideId: slide.slide_id,
      nodeId: slide.node_id,
      nodeVersion: slide.node_version,
      media: { id: image.id, width: image.width, height: image.height },
      trigger:
        event.currentTarget instanceof HTMLElement ? event.currentTarget : null,
    };
  }

  function focusCropSaved(slideId: string, detail: NodeDetail): void {
    mergeFocusNodeDetail(slideId, detail);
    focusStatus = t(
      "Crop saved. It becomes this record's cover in a moment; the original photo is unchanged.",
    );
  }

  function projectFocusNodeDetail(slideId: string, detail: NodeDetail): void {
    const name = detail.provisional_name?.trim();
    focusTraversal.updateSlide(slideId, (slide) => ({
      ...slide,
      node_version: detail.version,
      node_kind: detail.kind.key,
      // The queue sends the catalogue title, which a suggestion can outrank;
      // a detail read only knows the accepted name, so it may refresh an
      // accepted title but never replace a suggestion or an empty fallback.
      node_title: name && !slide.node_title_suggested ? name : slide.node_title,
      node_description: detail.display_description ?? detail.description,
      node_description_suggested: detail.display_description_suggested ?? false,
      node_description_truncated: false,
      node_properties: focusPropertiesFromNodeDetail(detail),
      node_properties_truncated: false,
      parent_id: detail.parent_id,
    }));
  }

  function closeFocusEditor(slideId: string): void {
    if (focusEditingField?.slideId === slideId) focusEditingField = null;
    if (focusPlacementOpenKey === slideId) focusPlacementOpenKey = null;
    if (focusCreatePlaceOpenKey === slideId) focusCreatePlaceOpenKey = null;
    if (focusTagsOpenKey === slideId) focusTagsOpenKey = null;
    if (focusPropertiesOpenKey === slideId) focusPropertiesOpenKey = null;
  }

  function focusDetailIsUnavailable(
    slide: FocusReviewSlide,
    detail: NodeDetail,
  ): boolean {
    return (
      detail.id !== slide.node_id ||
      Boolean(detail.archived_at) ||
      detail.record_state === "archived" ||
      detail.record_state === "deleted"
    );
  }

  async function invalidateFocusDetail(slide: FocusReviewSlide): Promise<void> {
    closeFocusEditor(slide.slide_id);
    setFocusEditorError(
      slide.slide_id,
      t(
        "This record is no longer editable. The Focus queue has been refreshed.",
      ),
    );
    focusEdits.forgetDetail(slide.slide_id);
    await loadFocusTraversal(true);
  }

  function focusDetailFailureIsUnavailable(error: unknown): boolean {
    return (
      error instanceof ApiError &&
      (error.status === 404 || error.status === 410)
    );
  }

  async function openFocusCanonicalField(
    slide: FocusReviewSlide,
    field: FocusCanonicalField,
  ): Promise<void> {
    if (focusIsMutating(slide)) return;
    const detail = await loadFocusNodeDetail(slide);
    if (!detail) return;
    ensureFocusDraft(slide, detail);
    focusPlacementOpenKey = null;
    focusCreatePlaceOpenKey = null;
    focusTagsOpenKey = null;
    focusPropertiesOpenKey = null;
    clearFocusEditorSuccess(slide.slide_id);
    focusEditingField = { slideId: slide.slide_id, field };
    await tick();
    const input = field === "title" ? focusTitleInput : focusDescriptionInput;
    input?.focus();
    input?.select();
  }

  function focusFieldIsEditing(
    slide: FocusReviewSlide,
    field: FocusCanonicalField,
  ): boolean {
    return (
      focusEditingField?.slideId === slide.slide_id &&
      focusEditingField.field === field
    );
  }

  function cancelFocusCanonicalField(
    slide: FocusReviewSlide,
    field: FocusCanonicalField,
  ): void {
    const draft = focusDraft(slide);
    const detail = focusNodeDetails[slide.slide_id];
    if (draft && detail) {
      updateFocusDraft(slide.slide_id, {
        [field]:
          field === "title"
            ? (detail.provisional_name ?? "")
            : focusEditableDescription(detail),
      });
      setFocusFieldOperation(slide.slide_id, field, null);
    }
    clearFocusEditorError(slide.slide_id);
    clearFocusEditorSuccess(slide.slide_id);
    if (focusFieldIsEditing(slide, field)) focusEditingField = null;
    void returnFocusToInlineEditor(field);
  }

  function focusCanonicalValue(
    detail: NodeDetail,
    field: FocusCanonicalField,
  ): string {
    return field === "title"
      ? (detail.provisional_name ?? "")
      : (detail.description ?? "");
  }

  function focusDraftCanonicalValue(
    draft: FocusEditDraft,
    field: FocusCanonicalField,
  ): string | null {
    const value =
      field === "title" ? draft.title.trim() : draft.description.trim();
    return value || null;
  }

  function updateFocusCanonicalDraft(
    slide: FocusReviewSlide,
    field: FocusCanonicalField,
    value: string,
  ): void {
    const draft = focusDraft(slide);
    if (draft && draft[field] !== value) {
      setFocusFieldOperation(slide.slide_id, field, null);
    }
    updateFocusDraft(slide.slide_id, { [field]: value });
    clearFocusEditorError(slide.slide_id);
    clearFocusEditorSuccess(slide.slide_id);
  }

  function updateFocusCreateDraft(
    slide: FocusReviewSlide,
    update: Partial<
      Pick<FocusEditDraft, "createName" | "createKindKey" | "createParentId">
    >,
  ): void {
    const draft = focusDraft(slide);
    if (!draft) return;
    const changed = Object.entries(update).some(
      ([key, value]) => draft[key as keyof typeof update] !== value,
    );
    updateFocusDraft(slide.slide_id, {
      ...update,
      ...(changed && !draft.createdPlaceId
        ? { createNodeId: null, createOperationId: null }
        : {}),
    });
    clearFocusEditorError(slide.slide_id);
  }

  function handleFocusTitleKeydown(
    slide: FocusReviewSlide,
    event: KeyboardEvent,
  ): void {
    if (event.key === "Escape") {
      event.preventDefault();
      cancelFocusCanonicalField(slide, "title");
      return;
    }
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      void saveFocusCanonicalField(slide, "title");
    }
  }

  function handleFocusDescriptionKeydown(
    slide: FocusReviewSlide,
    event: KeyboardEvent,
  ): void {
    if (event.key === "Escape") {
      event.preventDefault();
      cancelFocusCanonicalField(slide, "description");
      return;
    }
    if (
      event.key === "Enter" &&
      (event.ctrlKey || event.metaKey) &&
      !event.isComposing
    ) {
      event.preventDefault();
      void saveFocusCanonicalField(slide, "description");
    }
  }

  async function reloadFocusAfterConflict(
    slide: FocusReviewSlide,
    message: string,
  ): Promise<void> {
    await loadFocusNodeDetail(slide, true);
    setFocusEditorConflict(slide.slide_id, message);
  }

  async function saveFocusCanonicalField(
    slide: FocusReviewSlide,
    field: FocusCanonicalField,
  ): Promise<void> {
    if (focusEditorConflict(slide) || focusIsMutating(slide)) return;
    let shouldReturnFocus = false;
    await runFocusMutation(slide, async () => {
      const detail =
        focusNodeDetails[slide.slide_id] ?? (await loadFocusNodeDetail(slide));
      const draft = focusDraft(slide);
      if (!detail || !draft) return;
      const value = focusDraftCanonicalValue(draft, field);
      if ((value ?? "") === focusCanonicalValue(detail, field)) {
        if (focusFieldIsEditing(slide, field)) {
          focusEditingField = null;
          shouldReturnFocus = true;
        }
        return;
      }
      const operationId = draft.fieldOperationIds[field] ?? newUuid();
      setFocusFieldOperation(slide.slide_id, field, operationId);
      try {
        const updated = await api<NodeDetail>(`/nodes/${slide.node_id}`, {
          method: "PATCH",
          json: {
            operation_id: operationId,
            expected_version: detail.version,
            ...(field === "title"
              ? { provisional_name: value }
              : { description: value }),
          },
        });
        if (focusDetailIsUnavailable(slide, updated)) {
          await invalidateFocusDetail(slide);
          return;
        }
        mergeFocusNodeDetail(slide.slide_id, updated);
        const savedName = updated.provisional_name?.trim();
        if (field === "title" && savedName)
          // A saved name is the user's own, so it replaces any suggestion.
          focusTraversal.updateSlide(slide.slide_id, (current) => ({
            ...current,
            node_title: savedName,
            node_title_suggested: false,
          }));
        updateFocusDraft(slide.slide_id, {
          [field]: focusCanonicalValue(updated, field),
        });
        setFocusFieldOperation(slide.slide_id, field, null);
        clearFocusEditorError(slide.slide_id);
        clearFocusEditorConflict(slide.slide_id);
        if (focusFieldIsEditing(slide, field)) {
          focusEditingField = null;
          setFocusEditorSuccess(
            slide.slide_id,
            field === "title" ? t("Title saved.") : t("Description saved."),
          );
          shouldReturnFocus = true;
        }
      } catch (error) {
        if (error instanceof ApiError && error.status === 409) {
          setFocusFieldOperation(slide.slide_id, field, null);
          await reloadFocusAfterConflict(
            slide,
            t(
              "This record changed on the server. Your draft is retained; review the refreshed value, then explicitly retry.",
            ),
          );
          return;
        }
        setFocusEditorError(
          slide.slide_id,
          error instanceof Error
            ? error.message
            : t("Could not save this field. Your draft is retained."),
        );
      }
    });
    if (shouldReturnFocus) await returnFocusToInlineEditor(field);
  }

  function retryFocusCanonicalField(
    slide: FocusReviewSlide,
    field: FocusCanonicalField,
  ): void {
    setFocusFieldOperation(slide.slide_id, field, null);
    clearFocusEditorConflict(slide.slide_id);
    void saveFocusCanonicalField(slide, field);
  }

  // Places and containers a record can sit in, including records promoted to hold things.
  function isFocusContainer(location: LocationNode): boolean {
    return (
      location.is_container ??
      (location.kind.is_structural || location.kind.suggests_children)
    );
  }

  /** Loads the place tree once; `force` re-reads it after something moved. */
  async function loadFocusLocations(
    quiet = false,
    force = false,
  ): Promise<void> {
    if (!force && (focusLocationsLoaded || focusLocationsLoading)) return;
    const request = ++focusLocationsRequest;
    focusLocationsLoading = true;
    try {
      const tree = await api<LocationTree>(
        "/locations/tree?include_items=false",
      );
      if (request !== focusLocationsRequest) return;
      focusLocations = tree;
      focusLocationsLoaded = true;
    } catch (error) {
      if (quiet || request !== focusLocationsRequest) return;
      setFocusEditorError(
        focusCurrentSlideKey ?? "focus-locations",
        error instanceof Error
          ? error.message
          : t("Could not load available places."),
      );
    } finally {
      if (request === focusLocationsRequest) focusLocationsLoading = false;
    }
  }

  async function loadFocusPlaceKinds(): Promise<void> {
    if (focusPlaceKindsLoaded || focusPlaceKindsLoading) return;
    focusPlaceKindsLoading = true;
    try {
      focusPlaceKinds = await referenceData<NodeKind[]>("/nodes/kinds");
      focusPlaceKindsLoaded = true;
    } catch (error) {
      setFocusEditorError(
        focusCurrentSlideKey ?? "focus-place-kinds",
        error instanceof Error
          ? error.message
          : t("Could not load place types."),
      );
    } finally {
      focusPlaceKindsLoading = false;
    }
  }

  function focusLocationLabel(parentId: string | null): string {
    if (!parentId) return t("Loose / unassigned");
    const names: string[] = [];
    const seen: string[] = [];
    let id: string | null = parentId;
    while (id && !seen.includes(id) && names.length < 6) {
      seen.push(id);
      const location = focusLocations.nodes.find(
        (candidate) => candidate.id === id,
      );
      if (!location) break;
      names.unshift(
        location.name?.trim() || kindName(location.kind.display_name),
      );
      id = location.parent_id;
    }
    if (names.length) return names.join(" › ");
    return focusLocationsLoading ? t("Loading…") : t("Existing place");
  }

  function focusPlacementValue(slide: FocusReviewSlide): string {
    const draft = focusDraft(slide);
    return draft ? (draft.parentId ?? "") : (slide.parent_id ?? "");
  }

  async function openFocusPlacement(slide: FocusReviewSlide): Promise<void> {
    if (focusIsMutating(slide)) return;
    const [detail] = await Promise.all([
      loadFocusNodeDetail(slide),
      loadFocusLocations(),
    ]);
    if (!detail) return;
    ensureFocusDraft(slide, detail);
    focusEditingField = null;
    focusTagsOpenKey = null;
    focusPropertiesOpenKey = null;
    clearFocusEditorSuccess(slide.slide_id);
    focusPlacementOpenKey = slide.slide_id;
  }

  function closeFocusPlacement(slide: FocusReviewSlide): void {
    if (focusPlacementOpenKey !== slide.slide_id) return;
    focusPlacementOpenKey = null;
    focusCreatePlaceOpenKey = null;
    clearFocusEditorError(slide.slide_id);
    void returnFocusToInlineEditor("placement");
  }

  function focusPlacementIsOpen(slide: FocusReviewSlide): boolean {
    return focusPlacementOpenKey === slide.slide_id;
  }

  function updateFocusPlacement(
    slide: FocusReviewSlide,
    parentId: string,
  ): void {
    updateFocusDraft(slide.slide_id, {
      parentId: parentId || null,
      moveOperationId: null,
    });
    clearFocusEditorError(slide.slide_id);
    clearFocusEditorSuccess(slide.slide_id);
  }

  async function submitFocusPlacementMove(
    slide: FocusReviewSlide,
  ): Promise<boolean> {
    const detail =
      focusNodeDetails[slide.slide_id] ?? (await loadFocusNodeDetail(slide));
    const draft = focusDraft(slide);
    if (!detail || !draft) return false;
    if (draft.parentId === detail.parent_id) {
      closeFocusPlacement(slide);
      return true;
    }
    const operationId = draft.moveOperationId ?? newUuid();
    updateFocusDraft(slide.slide_id, { moveOperationId: operationId });
    try {
      const updated = await api<NodeDetail>(`/nodes/${slide.node_id}/move`, {
        method: "POST",
        json: {
          operation_id: operationId,
          expected_version: detail.version,
          new_parent_id: draft.parentId,
        },
      });
      if (focusDetailIsUnavailable(slide, updated)) {
        await invalidateFocusDetail(slide);
        return false;
      }
      mergeFocusNodeDetail(slide.slide_id, updated);
      updateFocusDraft(slide.slide_id, {
        parentId: updated.parent_id,
        moveOperationId: null,
      });
      clearFocusEditorError(slide.slide_id);
      clearFocusEditorConflict(slide.slide_id);
      setFocusEditorSuccess(slide.slide_id, t("Placement saved."));
      closeFocusPlacement(slide);
      // Moving a place changes every path below it, and the cycle guard.
      void loadFocusLocations(true, true);
      return true;
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        updateFocusDraft(slide.slide_id, { moveOperationId: null });
        await reloadFocusAfterConflict(
          slide,
          t(
            "This record changed on the server. The intended placement is retained; explicitly retry to move it with the refreshed version.",
          ),
        );
        return false;
      }
      setFocusEditorError(
        slide.slide_id,
        error instanceof Error
          ? error.message
          : t(
              "Could not move this record. Retry to replay the same move safely.",
            ),
      );
      return false;
    }
  }

  async function moveFocusPlacement(slide: FocusReviewSlide): Promise<void> {
    if (focusEditorConflict(slide) || focusIsMutating(slide)) return;
    await runFocusMutation(slide, () => submitFocusPlacementMove(slide));
  }

  function retryFocusPlacement(slide: FocusReviewSlide): void {
    updateFocusDraft(slide.slide_id, { moveOperationId: null });
    clearFocusEditorConflict(slide.slide_id);
    void moveFocusPlacement(slide);
  }

  async function openFocusPlaceCreate(slide: FocusReviewSlide): Promise<void> {
    await openFocusPlacement(slide);
    if (!focusPlacementIsOpen(slide)) return;
    await loadFocusPlaceKinds();
    const draft = focusDraft(slide);
    if (!draft) return;
    if (draft.createdPlaceId) {
      setFocusEditorError(
        slide.slide_id,
        t(
          "A place was already created for this draft. Retry the retained placement instead of creating a duplicate.",
        ),
      );
      return;
    }
    if (!draft.createKindKey && focusUsablePlaceKinds[0]) {
      updateFocusDraft(slide.slide_id, {
        createKindKey: focusUsablePlaceKinds[0].key,
      });
    }
    focusCreatePlaceOpenKey = slide.slide_id;
    await tick();
    focusPlaceCreateNameInput?.focus();
  }

  function closeFocusPlaceCreate(slide: FocusReviewSlide): void {
    if (focusCreatePlaceOpenKey !== slide.slide_id) return;
    focusCreatePlaceOpenKey = null;
    void tick().then(() => focusPlaceCreateButton?.focus());
  }

  async function createFocusPlaceAndMove(
    slide: FocusReviewSlide,
  ): Promise<void> {
    const draft = focusDraft(slide);
    if (
      !draft ||
      !draft.createName.trim() ||
      !draft.createKindKey ||
      focusIsMutating(slide)
    )
      return;
    await runFocusMutation(slide, async () => {
      const current =
        focusNodeDetails[slide.slide_id] ?? (await loadFocusNodeDetail(slide));
      let latestDraft = focusDraft(slide);
      if (!current || !latestDraft) return;
      const createNodeId = latestDraft.createNodeId ?? newUuid();
      const createOperationId = latestDraft.createOperationId ?? newUuid();
      updateFocusDraft(slide.slide_id, { createNodeId, createOperationId });
      try {
        const created = latestDraft.createdPlaceId
          ? null
          : await api<NodeDetail>("/nodes", {
              method: "POST",
              headers: { "Idempotency-Key": createOperationId },
              json: {
                id: createNodeId,
                operation_id: createOperationId,
                parent_id: latestDraft.createParentId,
                kind_key: latestDraft.createKindKey,
                provisional_name: latestDraft.createName.trim(),
                description: null,
                properties: {},
              },
            });
        if (created && !created.id)
          throw new Error(t("The server did not return the new place."));
        if (created) {
          updateFocusDraft(slide.slide_id, {
            createdPlaceId: created.id,
            parentId: created.id,
            moveOperationId: null,
          });
          if (
            !focusLocations.nodes.some((location) => location.id === created.id)
          ) {
            focusLocations = {
              ...focusLocations,
              nodes: [
                ...focusLocations.nodes,
                {
                  id: created.id,
                  parent_id: created.parent_id,
                  name: created.provisional_name,
                  kind: created.kind,
                  record_state: created.record_state,
                  version: created.version,
                  direct_child_count: created.direct_child_count,
                },
              ],
            };
          }
        }
        latestDraft = focusDraft(slide);
        if (!latestDraft?.createdPlaceId) return;
        focusCreatePlaceOpenKey = null;
        const moved = await submitFocusPlacementMove(slide);
        if (!moved) {
          setFocusEditorError(
            slide.slide_id,
            t(
              "The place was created, but this record was not moved. Its selected destination is retained; retry placement without creating another place.",
            ),
          );
        }
      } catch (error) {
        setFocusEditorError(
          slide.slide_id,
          error instanceof Error
            ? error.message
            : t(
                "Could not create this place. Your entered details are retained.",
              ),
        );
      }
    });
  }

  function focusPropertiesFromNodeDetail(
    detail: NodeDetail,
  ): Record<string, unknown> {
    const properties = { ...detail.properties };
    for (const attribute of detail.attributes) {
      if (attribute.review_state !== "rejected")
        properties[attribute.key] = attribute.value;
    }
    return properties;
  }

  function focusTagsAreOpen(slide: FocusReviewSlide): boolean {
    return focusTagsOpenKey === slide.slide_id;
  }

  function focusPropertiesAreOpen(slide: FocusReviewSlide): boolean {
    return focusPropertiesOpenKey === slide.slide_id;
  }

  function focusActiveTags(slide: FocusReviewSlide): NodeDetail["tags"] {
    return (focusNodeDetails[slide.slide_id]?.tags ?? []).filter(
      (tag) => tag.review_state !== "rejected",
    );
  }

  function focusAttributeDefinitionsFor(
    slide: FocusReviewSlide,
  ): AttributeDefinition[] {
    const kindKey =
      focusNodeDetails[slide.slide_id]?.kind.key ?? slide.node_kind;
    return withoutLoan(
      focusAttributeDefinitionsByKind[kindKey] ?? [],
      [kindKey],
      !!loanOf(focusNodeDetails[slide.slide_id]?.attributes ?? [])?.lentTo,
    );
  }

  function focusVisibleAttributeDefinitions(
    slide: FocusReviewSlide,
  ): AttributeDefinition[] {
    return focusAttributeDefinitionsFor(slide).slice(0, 24);
  }

  function focusAttributeValueForDetail(
    detail: NodeDetail,
    key: string,
  ): unknown {
    return detail.attributes.find(
      (attribute) =>
        attribute.key === key && attribute.review_state !== "rejected",
    )?.value;
  }

  function focusAttributeDraftText(value: unknown): string {
    return value === undefined || value === null ? "" : String(value).trim();
  }

  function focusAttributeDraftValue(
    definition: AttributeDefinition,
    value: unknown,
  ): string {
    if (value === undefined || value === null) return "";
    if (definition.value_type === "boolean" && typeof value === "boolean") {
      return value ? "true" : "false";
    }
    if (definition.value_type === "number" && typeof value === "number")
      return String(value);
    return typeof value === "string" ? value : JSON.stringify(value);
  }

  function focusAttributeValue(
    definition: AttributeDefinition,
    draftValue: unknown,
  ): unknown {
    const normalized = focusAttributeDraftText(draftValue);
    if (
      isMoneyDefinition(
        definition.key,
        definition.value_type,
        definition.value_schema,
      )
    ) {
      return parseMoneyDraft(normalized, definition.key === "resale_value");
    }
    if (definition.value_type === "number") return Number(normalized);
    if (definition.value_type === "boolean") return normalized === "true";
    return normalized;
  }

  function focusAttributeIsEditable(definition: AttributeDefinition): boolean {
    return (
      definition.mutation_pin_supported === true &&
      (isMoneyDefinition(
        definition.key,
        definition.value_type,
        definition.value_schema,
      ) ||
        ["text", "number", "boolean", "enum", "date", "identifier"].includes(
          definition.value_type,
        ))
    );
  }

  function focusAttributeIsCurrent(
    slide: FocusReviewSlide,
    definition: AttributeDefinition,
  ): boolean {
    const detail = focusNodeDetails[slide.slide_id];
    const draft = focusDraft(slide);
    if (!detail || !draft) return true;
    return (
      focusAttributeDraftText(draft.attributeDrafts[definition.key]) ===
      focusAttributeDraftText(
        focusAttributeDraftValue(
          definition,
          focusAttributeValueForDetail(detail, definition.key),
        ),
      )
    );
  }

  function ensureFocusAttributeDrafts(
    slide: FocusReviewSlide,
    detail: NodeDetail,
    definitions: AttributeDefinition[],
  ): void {
    const draft = ensureFocusDraft(slide, detail);
    if (!draft) return;
    const attributeDrafts = { ...draft.attributeDrafts };
    let changed = false;
    for (const definition of definitions) {
      if (Object.hasOwn(attributeDrafts, definition.key)) continue;
      attributeDrafts[definition.key] = focusAttributeDraftValue(
        definition,
        focusAttributeValueForDetail(detail, definition.key),
      );
      changed = true;
    }
    if (changed) updateFocusDraft(slide.slide_id, { attributeDrafts });
  }

  function updateFocusTagInput(slide: FocusReviewSlide, value: string): void {
    const draft = focusDraft(slide);
    if (!draft) return;
    const changed = draft.tagInput !== value;
    updateFocusDraft(slide.slide_id, {
      tagInput: value,
      ...(changed
        ? { tagAddOperationId: null, tagAddOperationValue: null }
        : {}),
    });
    clearFocusMetadataFeedback(slide.slide_id);
    clearFocusEditorSuccess(slide.slide_id);
  }

  function updateFocusAttributeDraft(
    slide: FocusReviewSlide,
    key: string,
    value: string,
  ): void {
    const draft = focusDraft(slide);
    if (!draft || draft.attributeDrafts[key] === value) return;
    const remaining = withoutRecordKeys(
      draft.attributeOperationIds,
      focusAttributeOperationKey("set", key),
      focusAttributeOperationKey("clear", key),
    );
    updateFocusDraft(slide.slide_id, {
      attributeDrafts: { ...draft.attributeDrafts, [key]: value },
      attributeOperationIds: remaining,
    });
    clearFocusMetadataFeedback(slide.slide_id);
    clearFocusEditorSuccess(slide.slide_id);
  }

  async function loadFocusAttributeDefinitions(
    kindKey: string,
    force = false,
  ): Promise<AttributeDefinition[] | null> {
    if (!force && focusAttributeDefinitionsByKind[kindKey]) {
      return focusAttributeDefinitionsByKind[kindKey];
    }
    const existing = focusAttributeDefinitionRequests.get(kindKey);
    if (existing && !force) return await existing;
    const generation =
      (focusAttributeDefinitionRequestGenerations.get(kindKey) ?? 0) + 1;
    focusAttributeDefinitionRequestGenerations.set(kindKey, generation);
    focusAttributeDefinitionLoadingKinds = [
      ...new Set([...focusAttributeDefinitionLoadingKinds, kindKey]),
    ];
    const request = (async (): Promise<AttributeDefinition[] | null> => {
      try {
        // A forced read follows a conflict: another client changed them.
        const definitions = await referenceData<AttributeDefinition[]>(
          `/metadata/attribute-definitions?kind_key=${encodeURIComponent(kindKey)}`,
          { fresh: force },
        );
        if (
          focusAttributeDefinitionRequestGenerations.get(kindKey) === generation
        ) {
          focusAttributeDefinitionsByKind = {
            ...focusAttributeDefinitionsByKind,
            [kindKey]: definitions,
          };
        }
        return definitions;
      } catch (error) {
        setFocusMetadataError(
          focusCurrentSlideKey ?? "focus-properties",
          error instanceof Error
            ? error.message
            : t("Could not load editable properties."),
        );
        return null;
      } finally {
        focusAttributeDefinitionLoadingKinds =
          focusAttributeDefinitionLoadingKinds.filter(
            (candidate) => candidate !== kindKey,
          );
      }
    })();
    focusAttributeDefinitionRequests.set(kindKey, request);
    try {
      return await request;
    } finally {
      if (focusAttributeDefinitionRequests.get(kindKey) === request) {
        focusAttributeDefinitionRequests.delete(kindKey);
      }
    }
  }

  async function openFocusTags(slide: FocusReviewSlide): Promise<void> {
    if (focusIsMutating(slide)) return;
    const detail = await loadFocusNodeDetail(slide);
    if (!detail) return;
    ensureFocusDraft(slide, detail);
    focusEditingField = null;
    focusPlacementOpenKey = null;
    focusCreatePlaceOpenKey = null;
    focusPropertiesOpenKey = null;
    clearFocusEditorSuccess(slide.slide_id);
    focusTagsOpenKey = slide.slide_id;
    await tick();
    focusTagInput?.focus();
  }

  function closeFocusTags(slide: FocusReviewSlide): void {
    const draft = focusDraft(slide);
    if (draft) {
      updateFocusDraft(slide.slide_id, {
        tagInput: "",
        tagAddOperationId: null,
        tagAddOperationValue: null,
      });
    }
    clearFocusMetadataFeedback(slide.slide_id);
    if (focusTagsOpenKey === slide.slide_id) {
      focusTagsOpenKey = null;
      void returnFocusToInlineEditor("tags");
    }
  }

  async function openFocusProperties(slide: FocusReviewSlide): Promise<void> {
    if (focusIsMutating(slide)) return;
    const detail = await loadFocusNodeDetail(slide);
    if (!detail) return;
    const definitions = await loadFocusAttributeDefinitions(detail.kind.key);
    if (!definitions) return;
    ensureFocusAttributeDrafts(slide, detail, definitions);
    focusEditingField = null;
    focusPlacementOpenKey = null;
    focusCreatePlaceOpenKey = null;
    focusTagsOpenKey = null;
    clearFocusEditorSuccess(slide.slide_id);
    focusPropertiesOpenKey = slide.slide_id;
  }

  function closeFocusProperties(slide: FocusReviewSlide): void {
    clearFocusMetadataFeedback(slide.slide_id);
    if (focusPropertiesOpenKey === slide.slide_id) {
      focusPropertiesOpenKey = null;
      void returnFocusToInlineEditor("properties");
    }
  }

  function focusTagName(value: string): string {
    return value.trim();
  }

  function focusTagExists(slide: FocusReviewSlide, name: string): boolean {
    return focusActiveTags(slide).some(
      (tag) =>
        tag.name.localeCompare(name, locale(), { sensitivity: "accent" }) === 0,
    );
  }

  async function addFocusTag(slide: FocusReviewSlide): Promise<void> {
    const detail =
      focusNodeDetails[slide.slide_id] ?? (await loadFocusNodeDetail(slide));
    const draft = focusDraft(slide);
    const tagName = focusTagName(draft?.tagInput ?? "");
    if (
      !detail ||
      !draft ||
      !tagName ||
      tagName.length > 160 ||
      focusIsMutating(slide)
    )
      return;
    if (focusTagExists(slide, tagName)) {
      updateFocusTagInput(slide, "");
      return;
    }
    const operationId =
      draft.tagAddOperationValue === tagName && draft.tagAddOperationId
        ? draft.tagAddOperationId
        : newUuid();
    updateFocusDraft(slide.slide_id, {
      tagAddOperationId: operationId,
      tagAddOperationValue: tagName,
    });
    await runFocusMutation(slide, async () => {
      try {
        const updated = await api<NodeDetail>(
          `/nodes/${slide.node_id}/tags/${encodeURIComponent(tagName)}`,
          {
            method: "PUT",
            headers: { "Idempotency-Key": operationId },
            json: {
              expected_version: detail.version,
              operation_id: operationId,
            },
          },
        );
        if (focusDetailIsUnavailable(slide, updated)) {
          await invalidateFocusDetail(slide);
          return;
        }
        mergeFocusNodeDetail(slide.slide_id, updated);
        updateFocusDraft(slide.slide_id, {
          tagInput: "",
          tagAddOperationId: null,
          tagAddOperationValue: null,
        });
        clearFocusMetadataFeedback(slide.slide_id);
        setFocusEditorSuccess(
          slide.slide_id,
          t("Tag “{tagName}” added.", { tagName }),
        );
      } catch (error) {
        await handleFocusMetadataMutationFailure(
          slide,
          { kind: "add-tag", tagName },
          error,
        );
      }
    });
  }

  async function removeFocusTag(
    slide: FocusReviewSlide,
    tagId: string,
  ): Promise<void> {
    const detail =
      focusNodeDetails[slide.slide_id] ?? (await loadFocusNodeDetail(slide));
    const draft = focusDraft(slide);
    if (!detail || !draft || focusIsMutating(slide)) return;
    const operationKey = `remove-tag:${tagId}`;
    const operationId = draft.attributeOperationIds[operationKey] ?? newUuid();
    updateFocusDraft(slide.slide_id, {
      attributeOperationIds: {
        ...draft.attributeOperationIds,
        [operationKey]: operationId,
      },
    });
    await runFocusMutation(slide, async () => {
      try {
        const updated = await api<NodeDetail>(
          `/nodes/${slide.node_id}/tags/${tagId}`,
          {
            method: "DELETE",
            headers: { "Idempotency-Key": operationId },
            json: {
              expected_version: detail.version,
              operation_id: operationId,
            },
          },
        );
        if (focusDetailIsUnavailable(slide, updated)) {
          await invalidateFocusDetail(slide);
          return;
        }
        mergeFocusNodeDetail(slide.slide_id, updated);
        const remaining = withoutRecordKeys(
          focusDraft(slide)?.attributeOperationIds ?? {},
          operationKey,
        );
        updateFocusDraft(slide.slide_id, { attributeOperationIds: remaining });
        clearFocusMetadataFeedback(slide.slide_id);
        setFocusEditorSuccess(slide.slide_id, t("Tag removed."));
      } catch (error) {
        await handleFocusMetadataMutationFailure(
          slide,
          { kind: "remove-tag", tagId },
          error,
        );
      }
    });
  }

  async function saveFocusAttribute(
    slide: FocusReviewSlide,
    key: string,
  ): Promise<void> {
    const detail =
      focusNodeDetails[slide.slide_id] ?? (await loadFocusNodeDetail(slide));
    if (!detail || focusIsMutating(slide)) return;
    const definition = focusAttributeDefinitionsFor(slide).find(
      (candidate) => candidate.key === key,
    );
    const draft = focusDraft(slide);
    if (!definition || !draft || !focusAttributeIsEditable(definition)) return;
    const value = focusAttributeDraftText(draft.attributeDrafts[key]);
    if (!value) {
      await clearFocusAttribute(slide, key);
      return;
    }
    if (focusAttributeIsCurrent(slide, definition)) return;
    const operationId =
      draft.attributeOperationIds[focusAttributeOperationKey("set", key)] ??
      newUuid();
    setFocusAttributeOperation(slide.slide_id, "set", key, operationId);
    await runFocusMutation(slide, async () => {
      try {
        const updated = await api<NodeDetail>(
          `/nodes/${slide.node_id}/attributes/${encodeURIComponent(key)}`,
          {
            method: "PUT",
            headers: { "Idempotency-Key": operationId },
            json: {
              expected_version: detail.version,
              expected_definition_id: definition.id,
              expected_definition_revision: definition.revision,
              operation_id: operationId,
              value: focusAttributeValue(definition, value),
            },
          },
        );
        if (focusDetailIsUnavailable(slide, updated)) {
          await invalidateFocusDetail(slide);
          return;
        }
        mergeFocusNodeDetail(slide.slide_id, updated);
        setFocusAttributeOperation(slide.slide_id, "set", key, null);
        clearFocusMetadataFeedback(slide.slide_id);
        setFocusEditorSuccess(
          slide.slide_id,
          t("{property} saved.", {
            property: propertyName(definition.display_name),
          }),
        );
      } catch (error) {
        await handleFocusMetadataMutationFailure(
          slide,
          { kind: "set-attribute", key },
          error,
        );
      }
    });
  }

  async function clearFocusAttribute(
    slide: FocusReviewSlide,
    key: string,
  ): Promise<void> {
    const detail =
      focusNodeDetails[slide.slide_id] ?? (await loadFocusNodeDetail(slide));
    if (!detail || focusIsMutating(slide)) return;
    const definition = focusAttributeDefinitionsFor(slide).find(
      (candidate) => candidate.key === key,
    );
    const draft = focusDraft(slide);
    if (!definition || !draft || !focusAttributeIsEditable(definition)) return;
    const operationId =
      draft.attributeOperationIds[focusAttributeOperationKey("clear", key)] ??
      newUuid();
    setFocusAttributeOperation(slide.slide_id, "clear", key, operationId);
    await runFocusMutation(slide, async () => {
      try {
        const updated = await api<NodeDetail>(
          `/nodes/${slide.node_id}/attributes/${encodeURIComponent(key)}/clear`,
          {
            method: "POST",
            headers: { "Idempotency-Key": operationId },
            json: {
              expected_version: detail.version,
              expected_definition_id: definition.id,
              expected_definition_revision: definition.revision,
              operation_id: operationId,
            },
          },
        );
        if (focusDetailIsUnavailable(slide, updated)) {
          await invalidateFocusDetail(slide);
          return;
        }
        mergeFocusNodeDetail(slide.slide_id, updated);
        updateFocusAttributeDraft(slide, key, "");
        setFocusAttributeOperation(slide.slide_id, "clear", key, null);
        clearFocusMetadataFeedback(slide.slide_id);
        setFocusEditorSuccess(
          slide.slide_id,
          t("{property} cleared.", {
            property: propertyName(definition.display_name),
          }),
        );
      } catch (error) {
        await handleFocusMetadataMutationFailure(
          slide,
          { kind: "clear-attribute", key },
          error,
        );
      }
    });
  }

  async function handleFocusMetadataMutationFailure(
    slide: FocusReviewSlide,
    action: FocusMetadataAction,
    error: unknown,
  ): Promise<void> {
    rememberFocusMetadataRetry(slide.slide_id, action);
    if (error instanceof ApiError && error.status === 409) {
      if (
        action.kind === "set-attribute" ||
        action.kind === "clear-attribute"
      ) {
        setFocusAttributeOperation(
          slide.slide_id,
          action.kind === "set-attribute" ? "set" : "clear",
          action.key,
          null,
        );
      } else if (action.kind === "add-tag") {
        updateFocusDraft(slide.slide_id, {
          tagAddOperationId: null,
          tagAddOperationValue: null,
        });
      } else {
        const draft = focusDraft(slide);
        if (draft) {
          const operationKey = `remove-tag:${action.tagId}`;
          const remaining = withoutRecordKeys(
            draft.attributeOperationIds,
            operationKey,
          );
          updateFocusDraft(slide.slide_id, {
            attributeOperationIds: remaining,
          });
        }
      }
      await loadFocusNodeDetail(slide, true);
      if (
        action.kind === "set-attribute" ||
        action.kind === "clear-attribute"
      ) {
        const detail = focusNodeDetails[slide.slide_id];
        if (detail) {
          const definitions = await loadFocusAttributeDefinitions(
            detail.kind.key,
            true,
          );
          if (definitions)
            ensureFocusAttributeDrafts(slide, detail, definitions);
        }
        setFocusMetadataConflict(
          slide.slide_id,
          t(
            "This property definition or record changed on the server. Your draft is retained; review the refreshed definition, then explicitly retry.",
          ),
        );
      } else {
        setFocusMetadataConflict(
          slide.slide_id,
          t(
            "This record changed on the server. Your tag change is retained; explicitly retry it against the refreshed record.",
          ),
        );
      }
      return;
    }
    setFocusMetadataError(
      slide.slide_id,
      error instanceof Error
        ? error.message
        : t("Could not save this metadata change. It is safe to retry."),
    );
  }

  async function retryFocusMetadataMutation(
    slide: FocusReviewSlide,
  ): Promise<void> {
    const action = focusMetadataRetryActions[slide.slide_id];
    if (!action || focusIsMutating(slide)) return;
    clearFocusMetadataFeedback(slide.slide_id);
    if (action.kind === "add-tag") {
      const draft = focusDraft(slide);
      if (draft && draft.tagInput !== action.tagName)
        updateFocusTagInput(slide, action.tagName);
      await addFocusTag(slide);
      return;
    }
    if (action.kind === "remove-tag") {
      await removeFocusTag(slide, action.tagId);
      return;
    }
    if (action.kind === "set-attribute") {
      await saveFocusAttribute(slide, action.key);
      return;
    }
    await clearFocusAttribute(slide, action.key);
  }

  function handleFocusTagInputKeydown(
    slide: FocusReviewSlide,
    event: KeyboardEvent,
  ): void {
    if (event.key === "Escape") {
      event.preventDefault();
      closeFocusTags(slide);
      return;
    }
    if (event.key === "Enter" && !event.isComposing) {
      event.preventDefault();
      void addFocusTag(slide);
    }
  }

  function shortcutTargetElement(target: EventTarget | null): Element | null {
    if (!target || typeof target !== "object" || !("closest" in target))
      return null;
    const element = target as Element;
    return typeof element.closest === "function" ? element : null;
  }

  function isTextEntryShortcutTarget(target: EventTarget | null): boolean {
    return Boolean(
      shortcutTargetElement(target)?.closest(
        "input, textarea, select, [contenteditable]",
      ),
    );
  }

  function isNativeActivationTarget(target: EventTarget | null): boolean {
    return Boolean(
      shortcutTargetElement(target)?.closest(
        "button, a, summary, audio, video, [role='button'], [role='link'], [role='slider'], [role='checkbox'], [role='switch']",
      ),
    );
  }

  /** Players and sliders use the arrow keys themselves, to seek or adjust. */
  function ownsArrowKeys(target: EventTarget | null): boolean {
    return Boolean(
      shortcutTargetElement(target)?.closest(
        "audio, video, input[type='range'], [role='slider']",
      ),
    );
  }

  function handleFocusShortcut(event: KeyboardEvent): void {
    if (
      !focusReview ||
      event.defaultPrevented ||
      event.isComposing ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey
    ) {
      return;
    }

    // The crop dialog owns the keyboard while it is open, even when focus
    // has slipped outside it.
    if (focusCrop || reviewLightbox) return;

    const openHelp = document.querySelector<HTMLDetailsElement>(
      ".focus-shortcuts[open]",
    );
    if (focusShortcutHelpOpen || openHelp) {
      if (event.key === "Escape") {
        event.preventDefault();
        focusShortcutHelpOpen = false;
        // The panel reports that it opened a moment later than it opens.
        if (openHelp) openHelp.open = false;
      }
      return;
    }

    if (focusSplitBusy) {
      if (event.key === "Escape") {
        event.preventDefault();
        if (focusSplitSubmitting) return;
        if (activeFocusSplit) closeFocusSplit();
        else cancelFocusSplitOpening();
        return;
      }
      if (
        isTextEntryShortcutTarget(event.target) ||
        isNativeActivationTarget(event.target)
      )
        return;
      if (
        event.key === "ArrowLeft" ||
        event.key === "ArrowRight" ||
        event.key === "Enter" ||
        event.key === " " ||
        ["n", "r", "e", "a", "j", "k"].includes(event.key.toLowerCase())
      ) {
        event.preventDefault();
      }
      return;
    }

    if (isTextEntryShortcutTarget(event.target)) return;
    // J and K still move between records from a focused player.
    if (
      (event.key === "ArrowLeft" || event.key === "ArrowRight") &&
      ownsArrowKeys(event.target)
    )
      return;

    if (event.key === "ArrowLeft" || event.key.toLowerCase() === "k") {
      event.preventDefault();
      void moveFocusSlide(-1);
      return;
    }
    if (event.key === "ArrowRight" || event.key.toLowerCase() === "j") {
      event.preventDefault();
      void moveFocusSlide(1);
      return;
    }
    if (event.key === " ") {
      if (!focusHeroLink) return;
      // A link ignores Space, so the photo's own link still enlarges it.
      if (
        shortcutTargetElement(event.target) !== focusHeroLink &&
        isNativeActivationTarget(event.target)
      )
        return;
      event.preventDefault();
      focusHeroLink.click();
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      const editing = focusEditingField;
      const slide = focusCurrentSlideData;
      if (editing && slide && editing.slideId === slide.slide_id) {
        cancelFocusCanonicalField(slide, editing.field);
        return;
      }
      void exitFocusReview();
      return;
    }
    if (event.key.toLowerCase() === "n") {
      event.preventDefault();
      focusNoteInput?.focus();
      focusNoteInput?.select();
      return;
    }
    if (event.key.toLowerCase() === "e") {
      if (isNativeActivationTarget(event.target)) return;
      const slide = focusCurrentSlideData;
      if (!slide) return;
      event.preventDefault();
      if (focusEditingField?.slideId === slide.slide_id) {
        cancelFocusCanonicalField(slide, focusEditingField.field);
      } else {
        void openFocusCanonicalField(slide, "title");
      }
      return;
    }
    if (event.key.toLowerCase() === "r") {
      if (isNativeActivationTarget(event.target)) return;
      const slide = focusCurrentSlideData;
      if (!canRecordFocusVoice(slide)) return;
      event.preventDefault();
      void toggleFocusVoiceRecording(slide);
      return;
    }
    if (event.key.toLowerCase() === "a") {
      if (isNativeActivationTarget(event.target)) return;
      if (
        focusCurrentSlideData?.node_state !== "needs_review" ||
        !focusSuggestionCount
      )
        return;
      event.preventDefault();
      void acceptFocusSuggestionsAndAdvance();
      return;
    }
    if (event.key === "Enter") {
      if (isNativeActivationTarget(event.target)) return;
      const slide = focusCurrentSlideData;
      if (!canProcessFocusSlide(slide) || focusProcessingKey) return;
      event.preventDefault();
      void processFocusSlide(slide);
    }
  }

  async function acceptFocusSuggestionsAndAdvance(): Promise<void> {
    if (!focusSuggestionPanel || focusSplitBusy || focusForwardPending) return;
    if (await focusSuggestionPanel.acceptAll()) await moveFocusSlide(1);
  }

  function canProcessFocusSlide(slide: FocusReviewSlide | null): boolean {
    return Boolean(
      slide && slide.node_state === "captured" && !slide.processing_run?.active,
    );
  }

  async function processFocusSlide(slide: FocusReviewSlide): Promise<void> {
    const slideId = slide.slide_id;
    if (
      !canProcessFocusSlide(slide) ||
      focusProcessingKey ||
      focusForwardPending ||
      focusSplitBusy
    ) {
      return;
    }
    focusProcessingKey = slideId;
    try {
      if (focusRecordingSlideKey === slideId) await stopFocusVoiceRecording();
      const audioDraft = focusAudioDraft(slide);
      if (audioDraft) await uploadFocusAudioDraft(slide, audioDraft);
      const result = await api<NodeProcessResult>(
        `/nodes/${slide.node_id}/process`,
        {
          method: "POST",
          json: {
            idempotency_key: newUuid(),
            observation_id: slide.observation_id,
            context_note: focusContextNote(slide).trim() || null,
          },
        },
      );
      const currentIndex = focusSlideIndex(slide);
      const wasCurrent = focusCurrentSlideKey === slideId;
      let appendedNext: FocusReviewSlide | null = null;
      if (
        wasCurrent &&
        currentIndex === focusSlides.length - 1 &&
        focusNextCursor
      ) {
        appendedNext = await withFocusForward(loadNextUnseenFocusSlide);
      }
      const deferredKey = `${slide.node_id}:${slide.observation_id}`;
      completedDeferredCaptureKeys = [
        ...completedDeferredCaptureKeys,
        deferredKey,
      ];
      deferredCaptures = deferredCaptures.filter(
        (capture) => deferredCaptureKey(capture) !== deferredKey,
      );
      focusTraversal.remove(slideId);
      if (wasCurrent) {
        const appendedSlideIsLoaded = appendedNext
          ? focusSlides.some(
              (candidate) => candidate.slide_id === appendedNext.slide_id,
            )
          : false;
        const next = appendedSlideIsLoaded
          ? appendedNext
          : focusSlides[
              Math.min(Math.max(0, currentIndex), focusSlides.length - 1)
            ];
        focusTraversal.select(next?.slide_id ?? null);
      }
      focusStatus = result.reused
        ? t(
            "This capture is already in the processing queue. It will appear in ordinary review when suggestions are ready.",
          )
        : t(
            "Classification is running in the background. You can keep reviewing while its suggestions are prepared.",
          );
      if (audioDraft) discardFocusAudioDraft(slideId);
      window.dispatchEvent(new CustomEvent("pandary:review-changed"));
      await focusCurrentSlide();
      if (!focusLoadError) maybeLoadMoreFocusSlides();
    } catch (error) {
      const message = deferredProcessError(error);
      if (focusAudioDrafts[slideId]) {
        setFocusVoiceError(
          slideId,
          [
            t("Voice note kept."),
            message,
            t("You can retry classification without recording it again."),
          ].join(" "),
        );
      }
      notify(message, "danger");
    } finally {
      focusProcessingKey = null;
    }
  }

  function terminalFocusRunCopy(slide: FocusReviewSlide): string | null {
    const run = slide.processing_run;
    if (!run || !run.terminal) return null;
    if (run.state === "failed_permanent")
      return t(
        "The last classification run failed. Add context if it helps, then classify again.",
      );
    if (run.state === "cancelled")
      return t(
        "The last classification run was cancelled. Classify again when ready.",
      );
    if (slide.node_state === "captured")
      return t(
        "The last classification run ended {state} without classifying this capture. Add context, then classify again.",
        {
          state:
            PROCESSING_RUN_STATES[run.state] ?? run.state.replaceAll("_", " "),
        },
      );
    return null;
  }

  function focusFilterLabel(filter: FocusReviewFilter): string {
    if (filter === "needs_review") return t("Needs review");
    if (filter === "all_editable") return t("All editable");
    return t("Later");
  }

  function sentenceCase(value: string): string {
    const text = value.replaceAll("_", " ");
    return text.charAt(0).toLocaleUpperCase() + text.slice(1);
  }

  function focusStateLabel(slide: FocusReviewSlide): string {
    return RECORD_STATES[slide.node_state] ?? sentenceCase(slide.node_state);
  }

  function focusKindLabel(slide: FocusReviewSlide): string {
    return kindName(sentenceCase(slide.node_kind));
  }

  function focusPropertyEntries(
    slide: FocusReviewSlide,
  ): Array<[string, unknown]> {
    return Object.entries(slide.node_properties).slice(0, 8);
  }

  function focusPropertyValue(value: unknown): string {
    if (
      typeof value === "string" ||
      typeof value === "number" ||
      typeof value === "boolean"
    ) {
      return String(value);
    }
    return JSON.stringify(value);
  }

  function toggleSelection(id: string): void {
    if (reviewSplitSubmitting) return;
    selectedIds = selected.has(id)
      ? selectedIds.filter((selectedId) => selectedId !== id)
      : [...selectedIds, id];
  }

  function beginSelectionPointer(id: string, event: PointerEvent): void {
    if (reviewSplitSubmitting) return;
    pendingSelectionPointer = { id, pointerType: event.pointerType };
  }

  function selectVisibleRange(id: string): boolean {
    if (!selectionAnchorId) return false;
    const anchorIndex = visible.findIndex(
      (proposal) => proposal.id === selectionAnchorId,
    );
    const targetIndex = visible.findIndex((proposal) => proposal.id === id);
    if (anchorIndex < 0 || targetIndex < 0) return false;
    const [start, end] = [anchorIndex, targetIndex].sort(
      (left, right) => left - right,
    );
    selectedIds = [
      ...new Set([
        ...selectedIds,
        ...visible.slice(start, end + 1).map((proposal) => proposal.id),
      ]),
    ];
    return true;
  }

  function chooseSelection(id: string, event: MouseEvent): void {
    if (reviewSplitSubmitting) return;
    const pointer = pendingSelectionPointer;
    pendingSelectionPointer = null;
    const isRangePointerClick =
      event.shiftKey &&
      event.detail > 0 &&
      pointer?.id === id &&
      ["mouse", "pen"].includes(pointer.pointerType);
    if (isRangePointerClick && selectVisibleRange(id)) return;
    toggleSelection(id);
    selectionAnchorId = id;
  }

  function clearSelection(): void {
    if (reviewSplitSubmitting) return;
    selectedIds = [];
    selectionAnchorId = null;
    pendingSelectionPointer = null;
  }

  function toggleVisibleSelection(): void {
    if (reviewSplitSubmitting) return;
    if (allVisibleSelected) {
      const visibleIds = new Set(visible.map((proposal) => proposal.id));
      selectedIds = selectedIds.filter((id) => !visibleIds.has(id));
      if (selectionAnchorId && visibleIds.has(selectionAnchorId))
        selectionAnchorId = null;
    } else {
      selectedIds = [
        ...new Set([...selectedIds, ...visible.map((proposal) => proposal.id)]),
      ];
    }
  }

  function actionFor(
    proposal: ReviewProposal,
    decision: Decision,
    editedValue?: unknown,
  ): Record<string, unknown> {
    return {
      proposal_id: proposal.id,
      subject_type: proposal.subject_type,
      decision,
      edited_value: decision === "edit" ? editedValue : undefined,
      note: null,
    };
  }

  async function submit(
    items: ReviewProposal[],
    decision: Exclude<Decision, "edit">,
  ): Promise<void> {
    const actionable =
      decision === "reject"
        ? items
        : items.filter((proposal) => proposal.subject_type !== "decomposition");
    if (!actionable.length || busy || reviewSplitSubmitting) return;
    if (actionable.length > MAX_BULK_ACTIONS) {
      notify(
        t(
          "The server can decide up to {limit} suggestions per action. Narrow this selection and try again.",
          { limit: MAX_BULK_ACTIONS },
        ),
        "warning",
      );
      return;
    }
    if (
      decision === "reject" &&
      !window.confirm(
        t(
          "Reject {count, plural, one {# selected suggestion} other {# selected suggestions}}?",
          { count: actionable.length },
        ),
      )
    )
      return;
    busy = true;
    try {
      const result = await submitReviewDecisions(
        actionable.map((proposal) => actionFor(proposal, decision)),
      );
      await forgetDecided(actionable.map((proposal) => proposal.id));
      notify(
        decision === "accept"
          ? t(
              "Accepted {decided, plural, one {# suggestion} other {# suggestions}}.",
              { decided: result.decided },
            )
          : t(
              "Rejected {decided, plural, one {# suggestion} other {# suggestions}}.",
              { decided: result.decided },
            ),
        "positive",
      );
      window.dispatchEvent(new CustomEvent("pandary:review-changed"));
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not record the review decision"),
        "danger",
      );
      await load();
    } finally {
      busy = false;
    }
  }

  function beginEdit(proposal: ReviewProposal): void {
    if (reviewSplitSubmitting) return;
    editingId = proposal.id;
    editDraft =
      proposal.value !== null && typeof proposal.value === "object"
        ? JSON.stringify(proposal.value, null, 2)
        : display(proposal.value);
  }

  function parsedEdit(proposal: ReviewProposal): unknown {
    if (
      isMoneyDefinition(
        proposal.field_key,
        proposal.value_type,
        proposal.value_schema,
      )
    ) {
      return parseMoneyDraft(editDraft, proposal.field_key === "resale_value");
    }
    if (proposal.value_type === "number") {
      const draft = editDraft.trim();
      if (!draft) throw new Error(t("Enter a number."));
      const value = Number(draft);
      if (!Number.isFinite(value)) throw new Error(t("Enter a valid number."));
      if (proposal.value_schema.integer === true && !Number.isInteger(value)) {
        throw new Error(t("Enter a whole number."));
      }
      const minimum = schemaNumber(proposal, "minimum");
      const maximum = schemaNumber(proposal, "maximum");
      if (minimum !== undefined && value < minimum)
        throw new Error(t("Enter {minimum} or more.", { minimum }));
      if (maximum !== undefined && value > maximum)
        throw new Error(t("Enter {maximum} or less.", { maximum }));
      return value;
    }
    if (proposal.value_type === "boolean") {
      if (!["true", "false"].includes(editDraft.trim().toLowerCase())) {
        throw new Error(t("Enter true or false."));
      }
      return editDraft.trim().toLowerCase() === "true";
    }
    if (proposal.value_type === "date") {
      const value = editDraft.trim();
      if (
        !/^\d{4}-\d{2}-\d{2}$/.test(value) ||
        Number.isNaN(Date.parse(`${value}T00:00:00Z`))
      ) {
        throw new Error(t("Enter a valid date."));
      }
      return value;
    }
    if (["json", "interval", "measurement"].includes(proposal.value_type)) {
      try {
        return JSON.parse(editDraft) as unknown;
      } catch {
        throw new Error(t("Enter valid JSON for this structured value."));
      }
    }
    return editDraft.trim();
  }

  async function saveEdit(proposal: ReviewProposal): Promise<void> {
    if (busy || reviewSplitSubmitting) return;
    let editedValue: unknown;
    try {
      editedValue = parsedEdit(proposal);
      if (editedValue === "")
        throw new Error(t("The edited value cannot be empty."));
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("The edited value is invalid"),
        "warning",
      );
      return;
    }
    busy = true;
    try {
      await submitReviewDecisions([actionFor(proposal, "edit", editedValue)]);
      editingId = "";
      await forgetDecided([proposal.id]);
      notify(t("Edited value accepted as a user-confirmed fact."), "positive");
      window.dispatchEvent(new CustomEvent("pandary:review-changed"));
    } catch (error) {
      notify(
        error instanceof Error
          ? error.message
          : t("Could not save the edited value"),
        "danger",
      );
      await load();
    } finally {
      busy = false;
    }
  }

  function editable(proposal: ReviewProposal): boolean {
    return ["field", "attribute", "tag"].includes(proposal.subject_type);
  }

  function schemaNumber(
    proposal: ReviewProposal,
    key: string,
  ): number | undefined {
    const value = proposal.value_schema[key];
    return typeof value === "number" ? value : undefined;
  }

  function enumStringOptions(schema: Record<string, unknown>): string[] {
    const values = schema.enum;
    return Array.isArray(values)
      ? [
          ...new Set(
            values.filter(
              (value): value is string => typeof value === "string",
            ),
          ),
        ]
      : [];
  }

  function enumOptions(proposal: ReviewProposal): string[] {
    return enumStringOptions(proposal.value_schema);
  }

  function display(value: unknown): string {
    return formatProposalValue(value).text;
  }

  function objectValue(value: unknown): Record<string, unknown> | null {
    return value !== null && typeof value === "object" && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  }

  function unwrapped(value: unknown): unknown {
    const record = objectValue(value);
    return record && "value" in record ? record.value : value;
  }

  function decompositionItems(
    proposal: ReviewProposal,
  ): Record<string, unknown>[] {
    return Array.isArray(proposal.value)
      ? proposal.value
          .map(objectValue)
          .filter((value): value is Record<string, unknown> => value !== null)
      : [];
  }

  function itemTitle(item: Record<string, unknown>, position: number): string {
    const title = unwrapped(item.title);
    return typeof title === "string" && title.trim()
      ? title.trim()
      : t("Item group {position}", { position: position + 1 });
  }

  function itemDescription(item: Record<string, unknown>): string {
    const description = unwrapped(item.description);
    return typeof description === "string" ? description : "";
  }

  function itemQuantity(item: Record<string, unknown>): number {
    const direct = unwrapped(item.quantity);
    if (typeof direct === "number" && Number.isInteger(direct) && direct > 0)
      return direct;
    if (!Array.isArray(item.attributes)) return 1;
    for (const rawAttribute of item.attributes) {
      const attribute = objectValue(rawAttribute);
      if (!attribute || attribute.key !== "quantity") continue;
      const value = unwrapped(attribute.value);
      if (typeof value === "number" && Number.isInteger(value) && value > 0)
        return value;
    }
    return 1;
  }

  /**
   * Model crops are advisory. A crop is seeded only when it names a locally
   * loaded original assigned to that item and carries canonical normalized
   * coordinates. Otherwise the item proposal remains reviewable without it.
   */
  function proposalItemCrop(
    item: Record<string, unknown>,
    source: NodeDetail,
    allowedMediaIds: readonly string[],
  ): SplitPartCrop | null {
    const rawCrop = objectValue(unwrapped(item.crop));
    const rawRect = rawCrop ? objectValue(rawCrop.rect) : null;
    if (
      !rawCrop ||
      !rawRect ||
      rawCrop.coordinate_space !== SPLIT_CROP_COORDINATE_SPACE ||
      typeof rawCrop.source_media_id !== "string" ||
      !allowedMediaIds.includes(rawCrop.source_media_id) ||
      proposalCropDecimal(rawRect.x) === null ||
      proposalCropDecimal(rawRect.y) === null ||
      proposalCropDecimal(rawRect.width) === null ||
      proposalCropDecimal(rawRect.height) === null
    ) {
      return null;
    }
    const media = source.observations
      .flatMap((observation) => observation.media)
      .find((candidate) => candidate.id === rawCrop.source_media_id);
    if (!media || !media.mime_type.startsWith("image/")) {
      return null;
    }
    const crop: SplitPartCrop = {
      source_media_id: rawCrop.source_media_id,
      rect: {
        x: proposalCropDecimal(rawRect.x)!,
        y: proposalCropDecimal(rawRect.y)!,
        width: proposalCropDecimal(rawRect.width)!,
        height: proposalCropDecimal(rawRect.height)!,
      },
      coordinate_space: SPLIT_CROP_COORDINATE_SPACE,
    };
    return isCanonicalSplitCropRect(crop.rect) ? crop : null;
  }

  function canonicalCropDecimalString(value: number): string {
    if (Number.isInteger(value)) return String(value);
    const digits = String(SPLIT_CROP_PRECISION).length - 1;
    return value.toFixed(digits).replace(/0+$/, "").replace(/\.$/, "");
  }

  /** Accept persisted canonical decimal strings and numeric test/API adapters. */
  function proposalCropDecimal(value: unknown): number | null {
    if (typeof value === "number") {
      if (!Number.isFinite(value)) return null;
      const canonical =
        Math.round(value * SPLIT_CROP_PRECISION) / SPLIT_CROP_PRECISION;
      return canonical === value ? value : null;
    }
    if (typeof value !== "string" || !/^(?:0|1|0\.\d{1,8})$/.test(value)) {
      return null;
    }
    const parsed = Number(value);
    return Number.isFinite(parsed) &&
      canonicalCropDecimalString(parsed) === value
      ? parsed
      : null;
  }

  function proposalSplitSeeds(
    proposal: ReviewProposal,
    source: NodeDetail,
  ): SplitPartSeed[] {
    const availableImageIds = new Set(
      source.observations
        .flatMap((observation) => observation.media)
        .filter((media) => media.mime_type.startsWith("image/"))
        .map((media) => media.id),
    );
    return decompositionItems(proposal).map((item, position) => {
      const assignedImageIds = Array.isArray(item.media_asset_ids)
        ? item.media_asset_ids.filter(
            (mediaId): mediaId is string =>
              typeof mediaId === "string" && availableImageIds.has(mediaId),
          )
        : [];
      const crop = proposalItemCrop(item, source, assignedImageIds);
      return {
        proposalPosition: position,
        name: itemTitle(item, position),
        description: itemDescription(item),
        quantity: itemQuantity(item),
        kindKey:
          typeof item.kind_key === "string" && item.kind_key.trim()
            ? item.kind_key.trim()
            : null,
        representativeMediaId: crop ? null : (assignedImageIds[0] ?? null),
        crop,
        allowedImageMediaIds: assignedImageIds,
      };
    });
  }

  async function openReviewSplit(
    group: ReviewGroup,
    proposal: ReviewProposal | null = null,
  ): Promise<void> {
    if (reviewSplitBusy) return;
    const openingToken = ++nextReviewSplitOpening;
    reviewSplitOpening = openingToken;
    try {
      let source = reviewNodeDetails[group.nodeId];
      if (!source) {
        const [detail, kinds] = await Promise.all([
          api<NodeDetail>(`/nodes/${group.nodeId}`),
          referenceData<NodeKind[]>("/nodes/kinds"),
        ]);
        if (reviewSplitOpening !== openingToken) return;
        source = detail;
        reviewSplitKinds = kinds;
        reviewNodeDetails = { ...reviewNodeDetails, [source.id]: source };
      }
      if (!reviewSplitKinds.length) {
        const kinds = await referenceData<NodeKind[]>("/nodes/kinds", {
          fresh: true,
        });
        if (reviewSplitOpening !== openingToken) return;
        reviewSplitKinds = kinds;
      }
      const ineligible = splitEligibility(source);
      if (ineligible) {
        notify(ineligible, "warning");
        return;
      }
      if (reviewSplitOpening !== openingToken) return;
      activeReviewSplit = {
        source,
        proposal,
        initialParts: proposal
          ? proposalSplitSeeds(proposal, source)
          : undefined,
      };
    } catch (error) {
      if (reviewSplitOpening === openingToken) {
        notify(
          error instanceof Error
            ? error.message
            : t("This record is unavailable for splitting."),
          "warning",
        );
      }
    } finally {
      if (reviewSplitOpening === openingToken) reviewSplitOpening = null;
    }
  }

  function closeReviewSplit(): void {
    reviewSplitSubmitting = false;
    activeReviewSplit = null;
  }

  function handleReviewSplitBusyChange(isBusy: boolean): void {
    reviewSplitSubmitting = isBusy;
  }

  async function handleReviewSplitSuccess(
    result: NodeLineageResult,
    submission: SplitSubmissionMetadata,
  ): Promise<void> {
    try {
      const proposal = activeReviewSplit?.proposal;
      activeReviewSplit = null;
      reviewSplitSuccess = splitSuccessSummary(result, submission);
      if (proposal)
        selectedIds = selectedIds.filter((id) => id !== proposal.id);
      notify(
        t(
          "Created {count, plural, one {# catalogue record} other {# catalogue records}} from the original capture.",
          { count: result.result_node_ids.length },
        ),
        "positive",
      );
      window.dispatchEvent(new CustomEvent("pandary:review-changed"));
      await load();
    } finally {
      reviewSplitSubmitting = false;
    }
  }

  async function handleReviewSplitConflict(
    refreshed: NodeDetail,
  ): Promise<void> {
    try {
      reviewNodeDetails = { ...reviewNodeDetails, [refreshed.id]: refreshed };
      if (activeReviewSplit?.source.id === refreshed.id) {
        activeReviewSplit = { ...activeReviewSplit, source: refreshed };
      }
    } finally {
      reviewSplitSubmitting = false;
    }
  }

  function compatible(proposals: ReviewProposal[]): ReviewProposal[] {
    return proposals.filter(
      (proposal) =>
        !["decomposition", "document"].includes(proposal.subject_type),
    );
  }

  function proposalFamilies(group: ReviewGroup): ProposalFamily[] {
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Local grouping lookup; only the returned family array is rendered.
    const families = new Map<string, ProposalFamily>();
    for (const proposal of group.proposals) {
      const family =
        proposal.subject_type === "tag"
          ? { key: "tags", title: t("Tags") }
          : proposal.subject_type === "attribute"
            ? { key: "properties", title: t("Properties") }
            : proposal.subject_type === "taxon"
              ? { key: "classification", title: t("Classification") }
              : proposal.subject_type === "book_binding"
                ? { key: "book-matches", title: t("Book matches") }
                : proposal.subject_type === "decomposition"
                  ? { key: "item-groups", title: t("Item groups") }
                  : proposal.subject_type === "document"
                    ? { key: "documents", title: t("Documents") }
                    : { key: "details", title: t("Details") };
      const existing = families.get(family.key);
      if (existing) existing.proposals.push(proposal);
      else families.set(family.key, { ...family, proposals: [proposal] });
    }
    return [...families.values()];
  }

  function groupEvidence(group: ReviewGroup): ReviewProposal["evidence_media"] {
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Local deduplication scratch space; only the returned array is observed.
    const seen = new Set<string>();
    return group.proposals
      .flatMap((proposal) => proposal.evidence_media)
      .filter((media) => media.mime_type.startsWith("image/"))
      .filter((media) => {
        if (seen.has(media.id)) return false;
        seen.add(media.id);
        return true;
      });
  }

  function groupEvidenceNotes(group: ReviewGroup): string[] {
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Local deduplication scratch space; only the returned array is observed.
    const seen = new Set<string>();
    return group.proposals
      .map((proposal) => proposal.evidence_note?.trim() ?? "")
      .filter((note) => {
        if (!note || seen.has(note)) return false;
        seen.add(note);
        return true;
      });
  }

  function evidenceExpanded(nodeId: string): boolean {
    return expandedEvidenceNodeIds.includes(nodeId);
  }

  function toggleEvidenceExpanded(nodeId: string): void {
    expandedEvidenceNodeIds = evidenceExpanded(nodeId)
      ? expandedEvidenceNodeIds.filter((id) => id !== nodeId)
      : [...expandedEvidenceNodeIds, nodeId];
  }

  function previewEvidenceNote(note: string): string {
    return note.length > 800 ? `${note.slice(0, 800)}…` : note;
  }

  function proposalEvidenceSummary(proposal: ReviewProposal): string {
    const photoCount = proposal.evidence_media.filter((media) =>
      media.mime_type.startsWith("image/"),
    ).length;
    const note = proposal.evidence_note?.trim();
    if (photoCount && note)
      return t("{photoCount, plural, one {# photo} other {# photos}} + note", {
        photoCount,
      });
    if (photoCount)
      return t("{photoCount, plural, one {# photo} other {# photos}}", {
        photoCount,
      });
    return note ? t("Note evidence") : t("No attached evidence");
  }

  function openReviewLightbox(
    event: MouseEvent,
    images: EvidenceLightboxImage[],
    activeId: string,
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
    const initialIndex = images.findIndex((image) => image.id === activeId);
    if (initialIndex < 0) return;
    event.preventDefault();
    reviewLightbox = {
      images,
      initialIndex,
      trigger:
        event.currentTarget instanceof HTMLElement ? event.currentTarget : null,
    };
  }
</script>

{#if focusReview}
  <section class="focus-review" aria-label={t("Focus review")}>
    <FocusReviewHeader
      filter={focusFilter}
      filterLabel={focusFilterLabel}
      findSource={focusFindSource}
      loading={focusLoading}
      busy={focusSplitBusy}
      viewport={focusViewport}
      helpOpen={focusShortcutHelpOpen}
      position={focusCurrentSlideData ? Math.max(0, focusCurrentIndex) + 1 : 0}
      totalLabel={focusTotalLabel}
      canPrevious={focusCurrentIndex > 0}
      canNext={!focusForwardPending &&
        (focusCurrentIndex < focusSlides.length - 1 ||
          Boolean(focusNextCursor))}
      onprevious={() => void moveFocusSlide(-1)}
      onnext={() => void moveFocusSlide(1)}
      onrefresh={() => void loadFocusTraversal()}
      onviewporttoggle={toggleFocusViewport}
      onexit={() => void exitFocusReview()}
      onfilterchange={(filter) => void changeFocusFilter(filter)}
      onhelptoggle={(open) => (focusShortcutHelpOpen = open)}
    >
      {#snippet primary()}
        {#if focusCurrentSlideData && canProcessFocusSlide(focusCurrentSlideData)}
          <button
            class="button primary focus-primary"
            type="button"
            onclick={() => processFocusSlide(focusCurrentSlideData)}
            disabled={focusSplitBusy ||
              Boolean(focusProcessingKey) ||
              focusForwardPending}
            aria-keyshortcuts="Enter"
            aria-label={focusCurrentSlideData.processing_run
              ? t("Classify again & next")
              : t("Classify & next")}
          >
            {#if focusProcessingKey === focusCurrentSlideKey}<LoaderCircle
                class="spin"
                size={16}
              />{:else}<Sparkles size={16} />{/if}
            <span
              >{#if focusCurrentSlideData.processing_run}<Rich
                  parts={rich("Classify again <next>& next</next>")}
                  >{#snippet next(text)}<span class="focus-and-next"
                      >{text}</span
                    >{/snippet}</Rich
                >{:else}<Rich parts={rich("Classify <next>& next</next>")}
                  >{#snippet next(text)}<span class="focus-and-next"
                      >{text}</span
                    >{/snippet}</Rich
                >{/if}</span
            >
          </button>
        {:else if focusCurrentSlideData?.node_state === "needs_review" && focusSuggestionCount > 0}
          <button
            class="button primary focus-primary"
            type="button"
            onclick={() => void acceptFocusSuggestionsAndAdvance()}
            disabled={focusSplitBusy || focusForwardPending}
            aria-keyshortcuts="A"
            aria-label={t("Accept all & next")}
            ><Check size={16} /><span
              ><Rich parts={rich("Accept all <next>& next</next>")}
                >{#snippet next(text)}<span class="focus-and-next">{text}</span
                  >{/snippet}</Rich
              ></span
            ></button
          >
        {/if}
        {#if focusCurrentSlideData}
          {#if focusSplitBusy}
            <button class="button focus-open-record" type="button" disabled
              ><ExternalLink size={15} /><span>{t("Open record")}</span></button
            >
          {:else}
            <a
              class="button focus-open-record"
              href={resolve("/catalogue/[id]", {
                id: focusCurrentSlideData.node_id,
              })}><ExternalLink size={15} /><span>{t("Open record")}</span></a
            >
          {/if}
        {/if}
      {/snippet}
    </FocusReviewHeader>

    {#if focusStatus}
      <p
        class="focus-status"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        {focusStatus}
      </p>
    {/if}

    {#if focusSplitSuccess}
      <SplitSuccessNotice
        summary={focusSplitSuccess}
        ondismiss={() => (focusSplitSuccess = null)}
      />
    {/if}

    {#if focusLoading}
      <section
        class="focus-loading"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        <LoaderCircle class="spin" size={23} />
        {focusFindSource
          ? t("Loading these results…")
          : t("Loading the {focusFilter} queue…", {
              focusFilter: focusFilterLabel(focusFilter),
            })}
      </section>
    {:else if focusLoadError && !focusCurrentSlideData}
      <section class="focus-empty focus-error" role="alert">
        <X size={24} />
        <h2>{t("Could not load Focus Review")}</h2>
        <p>{focusLoadError}</p>
        <button
          class="button"
          type="button"
          onclick={() => loadFocusTraversal()}
          ><RefreshCw size={16} /> {t("Retry")}</button
        >
      </section>
    {:else if !focusLoaded || !focusCurrentSlideData}
      <section class="focus-empty">
        <CheckCircle2 size={24} />
        {#if focusFindSource}
          <h2>{t("Nothing to show from these results")}</h2>
          <p>
            {t(
              "Focus shows records with a photo or note. Go back to Find to change the search.",
            )}
          </p>
        {:else}
          <h2>
            {t("Nothing is waiting in the {focusFilter} queue", {
              focusFilter: focusFilterLabel(focusFilter),
            })}
          </h2>
          <p>
            {focusFilter === "later"
              ? t(
                  "Quick captures saved for Later will appear here. You can refresh after another device uploads one.",
                )
              : t(
                  "Refresh after another device changes a record or processing run.",
                )}
          </p>
        {/if}
        <button
          class="button"
          type="button"
          onclick={() => loadFocusTraversal()}
          ><RefreshCw size={16} /> {t("Refresh queue")}</button
        >
      </section>
    {:else}
      <article class="focus-slide" data-focus-slide-key={focusCurrentSlideKey}>
        <div class="focus-stage" aria-label={t("Original captured evidence")}>
          <div class="focus-media">
            {#if focusHeroImage}
              <a
                class="focus-hero"
                href={focusHeroImage.url}
                rel="external"
                title={t("Enlarge (Space)")}
                bind:this={focusHeroLink}
                onclick={(event) =>
                  openReviewLightbox(
                    event,
                    focusSlideImages.map((image) => ({
                      id: image.id,
                      url: image.preview,
                      thumbUrl: image.thumbnail,
                      alt: image.alt,
                      label: image.label,
                    })),
                    focusHeroImage.id,
                  )}
                ><img
                  src={focusHeroImage.preview}
                  alt={focusHeroImage.alt}
                  decoding="async"
                /></a
              >
              <button
                class="focus-crop"
                type="button"
                aria-label={t("Crop this photo")}
                title={t("Crop this photo for the record's cover")}
                onclick={openFocusCrop}><Crop size={16} /> {t("Crop")}</button
              >
              {#if focusSlideImages.length > 1}
                <div
                  class="focus-thumbs"
                  role="group"
                  aria-label={t("Photos in this capture")}
                >
                  {#each focusSlideImages as image, index (image.id)}
                    <button
                      type="button"
                      class:current={image.id === focusHeroImage.id}
                      aria-pressed={image.id === focusHeroImage.id}
                      aria-label={t("Show photo {index} of {count}", {
                        index: index + 1,
                        count: focusSlideImages.length,
                      })}
                      onclick={() => (focusHeroMediaId = image.id)}
                      ><img
                        src={image.thumbnail}
                        alt=""
                        loading="lazy"
                      /></button
                    >
                  {/each}
                </div>
              {/if}
            {:else}
              <div class="focus-hero empty">
                <ImageIcon size={22} />
                <span>{t("No photo in this capture")}</span>
              </div>
            {/if}
          </div>
        </div>
        <div class="focus-record" bind:this={focusPanel}>
          <header class="focus-slide-heading">
            <div>
              <h2
                tabindex="-1"
                aria-label={focusCurrentSlideData.node_title}
                bind:this={focusCaptureHeading}
              >
                {#if focusFieldIsEditing(focusCurrentSlideData, "title")}
                  <input
                    class="focus-inline-input focus-title-input"
                    aria-label={t("Title")}
                    bind:this={focusTitleInput}
                    value={focusDraft(focusCurrentSlideData)?.title ??
                      focusCurrentSlideData.node_title}
                    placeholder={focusCurrentSlideData.node_title_suggested
                      ? t("Suggested: {nodeTitle}", {
                          nodeTitle: focusCurrentSlideData.node_title,
                        })
                      : t("Name this record")}
                    disabled={focusIsMutating(focusCurrentSlideData)}
                    oninput={(event) =>
                      updateFocusCanonicalDraft(
                        focusCurrentSlideData,
                        "title",
                        event.currentTarget.value,
                      )}
                    onkeydown={(event) =>
                      handleFocusTitleKeydown(focusCurrentSlideData, event)}
                  />
                  <span class="focus-inline-actions">
                    <button
                      class="button small"
                      type="button"
                      onclick={() =>
                        void saveFocusCanonicalField(
                          focusCurrentSlideData,
                          "title",
                        )}
                      disabled={focusIsMutating(focusCurrentSlideData)}
                      >{t("Save")}</button
                    >
                    <button
                      class="button small ghost"
                      type="button"
                      onclick={() =>
                        cancelFocusCanonicalField(
                          focusCurrentSlideData,
                          "title",
                        )}
                      disabled={focusIsMutating(focusCurrentSlideData)}
                      >{t("Cancel")}</button
                    >
                  </span>
                {:else}
                  <button
                    class="focus-inline-trigger focus-title-trigger"
                    type="button"
                    aria-label={t("Edit title: {nodeTitle}", {
                      nodeTitle: focusCurrentSlideData.node_title,
                    })}
                    aria-keyshortcuts="E"
                    bind:this={focusTitleTrigger}
                    disabled={focusIsMutating(focusCurrentSlideData)}
                    onclick={() =>
                      void openFocusCanonicalField(
                        focusCurrentSlideData,
                        "title",
                      )}
                  >
                    {focusCurrentSlideData.node_title}
                  </button>
                {/if}
              </h2>
              {#if focusEditorConflict(focusCurrentSlideData) && focusFieldIsEditing(focusCurrentSlideData, "title")}
                <p
                  class="focus-editor-conflict"
                  role="alert"
                  aria-atomic="true"
                >
                  {focusEditorConflict(focusCurrentSlideData)}
                  <button
                    class="button small"
                    type="button"
                    disabled={focusIsMutating(focusCurrentSlideData)}
                    onclick={() =>
                      retryFocusCanonicalField(focusCurrentSlideData, "title")}
                    >{t("Retry title")}</button
                  >
                </p>
              {/if}
              <p class="focus-slide-meta">
                {#if focusCurrentSlideData.node_title_suggested}<span
                    class="focus-suggested-pill">{t("Suggested name")}</span
                  >{/if}
                <span
                  >{focusKindLabel(focusCurrentSlideData)} · {focusStateLabel(
                    focusCurrentSlideData,
                  )}</span
                >
                <span
                  >{t("Captured {capturedAt}", {
                    capturedAt: capturedAt(focusCurrentSlideData),
                  })}</span
                >
              </p>
            </div>
          </header>
          {#if focusSlideOtherMedia.length || focusCurrentSlideData.available_media_truncated || focusCurrentSlideData.raw_user_text || focusCurrentSlideData.barcode_value}
            <div class="focus-evidence-notes">
              {#each focusSlideOtherMedia as media (media.media_asset_id)}
                {#if media.mime_type.startsWith("audio/")}
                  <audio
                    class="focus-audio"
                    controls
                    preload="metadata"
                    src={media.content_url}
                    aria-label={t("Original audio evidence")}
                  ></audio>
                {:else}
                  <a
                    class="button small"
                    href={media.content_url}
                    target="_blank"
                    rel="external noreferrer"
                    >{t("Open {mediaType}", { mediaType: media.mime_type })}</a
                  >
                {/if}
              {/each}
              {#if focusCurrentSlideData.available_media_truncated}<p
                  class="focus-evidence-summary"
                >
                  {t(
                    "Showing {count} of {availableCount} original files. Open item for the rest.",
                    {
                      count: focusCurrentSlideData.media.length,
                      availableCount:
                        focusCurrentSlideData.available_media_count,
                    },
                  )}
                </p>{/if}
              {#if focusCurrentSlideData.raw_user_text}
                <section
                  class="focus-captured-note"
                  aria-label={t("Captured note")}
                >
                  <strong>{t("Captured note")}</strong>
                  <p>{focusCurrentSlideData.raw_user_text}</p>
                  {#if focusCurrentSlideData.raw_user_text_truncated}<small
                      >{t(
                        "Captured note preview shortened; open item for the complete text.",
                      )}</small
                    >{/if}
                </section>
              {/if}
              {#if focusCurrentSlideData.barcode_value}
                <p class="focus-barcode">
                  <strong>{t("Scanned code:")}</strong>
                  {focusCurrentSlideData.barcode_value}
                </p>
              {/if}
            </div>
          {/if}
          {#if terminalFocusRunCopy(focusCurrentSlideData)}
            <p class="focus-processing terminal" role="status">
              {terminalFocusRunCopy(focusCurrentSlideData)}
            </p>
          {/if}
          {#if (focusCurrentSlideData.pending_document_revision_count ?? 0) > 0 && focusCurrentSlideData.latest_document_revision_id}
            {@const revisionId =
              focusCurrentSlideData.latest_document_revision_id}
            <p class="focus-processing">
              <Rich
                parts={rich(
                  "A document extract is waiting for review. <link>Read and check the extract</link>",
                )}
                >{#snippet link(text)}<a
                    href={resolve(
                      `/catalogue/${focusCurrentSlideData.node_id}?document_revision=${encodeURIComponent(revisionId)}`,
                    )}>{text}</a
                  >{/snippet}</Rich
              >
            </p>
          {/if}
          <section
            class="focus-description"
            aria-label={t("Current description")}
          >
            {#if focusFieldIsEditing(focusCurrentSlideData, "description")}
              <label for="focus-description-input"
                ><strong>{t("Current description")}</strong></label
              >
              <textarea
                id="focus-description-input"
                class="textarea focus-description-input"
                aria-label={t("Description")}
                bind:this={focusDescriptionInput}
                rows="5"
                maxlength="100000"
                value={focusDraft(focusCurrentSlideData)?.description ??
                  focusCurrentSlideData.node_description ??
                  ""}
                disabled={focusIsMutating(focusCurrentSlideData)}
                oninput={(event) =>
                  updateFocusCanonicalDraft(
                    focusCurrentSlideData,
                    "description",
                    event.currentTarget.value,
                  )}
                onkeydown={(event) =>
                  handleFocusDescriptionKeydown(focusCurrentSlideData, event)}
              ></textarea>
              <p class="focus-edit-help">
                {t("Ctrl/Cmd + Enter saves; Enter adds a new line.")}
              </p>
              <div class="focus-inline-actions">
                <button
                  class="button small"
                  type="button"
                  onclick={() =>
                    void saveFocusCanonicalField(
                      focusCurrentSlideData,
                      "description",
                    )}
                  disabled={focusIsMutating(focusCurrentSlideData)}
                  >{t("Save description")}</button
                >
                <button
                  class="button small ghost"
                  type="button"
                  onclick={() =>
                    cancelFocusCanonicalField(
                      focusCurrentSlideData,
                      "description",
                    )}
                  disabled={focusIsMutating(focusCurrentSlideData)}
                  >{t("Cancel")}</button
                >
              </div>
            {:else}
              <button
                class="focus-inline-trigger focus-description-trigger"
                type="button"
                aria-label={focusCurrentSlideData.node_description_suggested
                  ? focusCurrentSlideData.node_description
                    ? t("Edit current description (suggested): {description}", {
                        description: focusCurrentSlideData.node_description,
                      })
                    : t(
                        "Edit current description (suggested): Add a description",
                      )
                  : focusCurrentSlideData.node_description
                    ? t("Edit current description: {description}", {
                        description: focusCurrentSlideData.node_description,
                      })
                    : t("Edit current description: Add a description")}
                bind:this={focusDescriptionTrigger}
                disabled={focusIsMutating(focusCurrentSlideData)}
                onclick={() =>
                  void openFocusCanonicalField(
                    focusCurrentSlideData,
                    "description",
                  )}
              >
                <strong
                  >{t(
                    "Current description",
                  )}{#if focusCurrentSlideData.node_description_suggested}<span
                      class="focus-suggested-pill"
                      title={t(
                        "Processing suggested this description. Edit it, or accept it under Suggestions.",
                      )}>{t("Suggested")}</span
                    >{/if}</strong
                >
                <span
                  >{focusCurrentSlideData.node_description ||
                    t("Add a description")}</span
                >
              </button>
              {#if focusCurrentSlideData.node_description_truncated}<small
                  >{t(
                    "Preview shortened; open item for the full description.",
                  )}</small
                >{/if}
            {/if}
            {#if focusEditorConflict(focusCurrentSlideData) && focusFieldIsEditing(focusCurrentSlideData, "description")}
              <p class="focus-editor-conflict" role="alert" aria-atomic="true">
                {focusEditorConflict(focusCurrentSlideData)}
                <button
                  class="button small"
                  type="button"
                  disabled={focusIsMutating(focusCurrentSlideData)}
                  onclick={() =>
                    retryFocusCanonicalField(
                      focusCurrentSlideData,
                      "description",
                    )}>{t("Retry description")}</button
                >
              </p>
            {/if}
          </section>
          <section
            class="focus-metadata"
            aria-label={t("Current record metadata")}
          >
            <button
              class="focus-placement-trigger"
              type="button"
              aria-controls="focus-placement-editor"
              aria-expanded={focusPlacementIsOpen(focusCurrentSlideData)}
              bind:this={focusPlacementTrigger}
              disabled={focusIsMutating(focusCurrentSlideData)}
              onclick={() => void openFocusPlacement(focusCurrentSlideData)}
            >
              <strong>{t("Placement")}</strong>
              {focusLocationLabel(
                focusPlacementValue(focusCurrentSlideData) || null,
              )}
            </button>
            <button
              class="focus-metadata-trigger"
              type="button"
              aria-controls="focus-tags-editor"
              aria-expanded={focusTagsAreOpen(focusCurrentSlideData)}
              bind:this={focusTagsTrigger}
              disabled={focusIsMutating(focusCurrentSlideData)}
              onclick={() => void openFocusTags(focusCurrentSlideData)}
            >
              <Rich parts={rich("<mark>Tags</mark> Edit tags")}
                >{#snippet mark(text)}<strong aria-hidden="true">{text}</strong
                  >{/snippet}</Rich
              >
            </button>
            <button
              class="focus-metadata-trigger"
              type="button"
              aria-controls="focus-properties-editor"
              aria-expanded={focusPropertiesAreOpen(focusCurrentSlideData)}
              bind:this={focusPropertiesTrigger}
              disabled={focusIsMutating(focusCurrentSlideData)}
              onclick={() => void openFocusProperties(focusCurrentSlideData)}
            >
              <Rich parts={rich("<mark>Properties</mark> Edit properties")}
                >{#snippet mark(text)}<strong aria-hidden="true">{text}</strong
                  >{/snippet}</Rich
              >
            </button>
            {#each focusPropertyEntries(focusCurrentSlideData) as [key, value] (key)}<span
                ><strong>{propertyName(sentenceCase(key))}</strong>
                {focusPropertyValue(value)}</span
              >{/each}
            {#if focusCurrentSlideData.node_properties_truncated}<span
                >{t("More properties are available on the item.")}</span
              >{/if}
          </section>
          {#if focusTagsAreOpen(focusCurrentSlideData)}
            <section
              id="focus-tags-editor"
              class="focus-metadata-editor"
              aria-labelledby="focus-tags-heading"
              aria-busy={focusDetailLoadingKey === focusCurrentSlideKey}
            >
              <div>
                <strong id="focus-tags-heading">{t("Tags")}</strong>
                <p>
                  {t(
                    "Keep useful labels together. Press Enter to add a tag or Escape to close this editor.",
                  )}
                </p>
              </div>
              {#if focusDetailLoadingKey === focusCurrentSlideKey}
                <p
                  class="focus-edit-help"
                  role="status"
                  aria-live="polite"
                  aria-atomic="true"
                >
                  <LoaderCircle class="spin" size={15} />
                  {t("Loading current tags…")}
                </p>
              {:else}
                <div class="focus-tag-chips" aria-label={t("Current tags")}>
                  {#each focusActiveTags(focusCurrentSlideData) as tag (tag.id)}
                    <span class="focus-tag-chip"
                      >{tag.name}<button
                        type="button"
                        aria-label={t("Remove tag {name}", { name: tag.name })}
                        disabled={focusIsMutating(focusCurrentSlideData) ||
                          Boolean(focusMetadataConflict(focusCurrentSlideData))}
                        onclick={() =>
                          void removeFocusTag(focusCurrentSlideData, tag.id)}
                        ><X size={13} /></button
                      ></span
                    >
                  {:else}
                    <span class="focus-edit-help">{t("No tags yet.")}</span>
                  {/each}
                </div>
                <div class="focus-tag-add">
                  <label for="focus-tag-input">{t("Add tag")}</label>
                  <input
                    id="focus-tag-input"
                    class="input"
                    aria-label={t("Add tag")}
                    aria-keyshortcuts="Enter Escape"
                    bind:this={focusTagInput}
                    maxlength="160"
                    value={focusDraft(focusCurrentSlideData)?.tagInput ?? ""}
                    disabled={focusIsMutating(focusCurrentSlideData) ||
                      Boolean(focusMetadataConflict(focusCurrentSlideData))}
                    placeholder={t("repair")}
                    oninput={(event) =>
                      updateFocusTagInput(
                        focusCurrentSlideData,
                        event.currentTarget.value,
                      )}
                    onkeydown={(event) =>
                      handleFocusTagInputKeydown(focusCurrentSlideData, event)}
                  />
                  <button
                    class="button small"
                    type="button"
                    disabled={focusIsMutating(focusCurrentSlideData) ||
                      Boolean(focusMetadataConflict(focusCurrentSlideData)) ||
                      !focusDraft(focusCurrentSlideData)?.tagInput.trim()}
                    onclick={() => void addFocusTag(focusCurrentSlideData)}
                    >{t("Add tag")}</button
                  >
                  <button
                    class="button small ghost"
                    type="button"
                    disabled={focusIsMutating(focusCurrentSlideData)}
                    onclick={() => closeFocusTags(focusCurrentSlideData)}
                    >{t("Done")}</button
                  >
                </div>
              {/if}
              {#if focusMetadataConflict(focusCurrentSlideData) || focusMetadataError(focusCurrentSlideData)}
                <p
                  class:focus-editor-conflict={Boolean(
                    focusMetadataConflict(focusCurrentSlideData),
                  )}
                  class="focus-metadata-feedback"
                  role="alert"
                  aria-atomic="true"
                >
                  {focusMetadataConflict(focusCurrentSlideData) ||
                    focusMetadataError(focusCurrentSlideData)}
                  {#if focusMetadataRetryActions[focusCurrentSlideData.slide_id]}<button
                      class="button small"
                      type="button"
                      disabled={focusIsMutating(focusCurrentSlideData)}
                      onclick={() =>
                        void retryFocusMetadataMutation(focusCurrentSlideData)}
                      >{t("Retry metadata change")}</button
                    >{/if}
                </p>
              {/if}
            </section>
          {/if}
          {#if focusPropertiesAreOpen(focusCurrentSlideData)}
            <section
              id="focus-properties-editor"
              class="focus-metadata-editor"
              aria-labelledby="focus-properties-heading"
              aria-busy={focusAttributeDefinitionLoadingKinds.includes(
                focusCurrentSlideData.node_kind,
              ) || focusDetailLoadingKey === focusCurrentSlideKey}
            >
              <div>
                <strong id="focus-properties-heading"
                  >{t("Searchable properties")}</strong
                >
                <p>
                  {t(
                    "Values are pinned to the exact active definition revision you opened.",
                  )}
                </p>
              </div>
              {#if focusAttributeDefinitionLoadingKinds.includes(focusCurrentSlideData.node_kind) || focusDetailLoadingKey === focusCurrentSlideKey}
                <p
                  class="focus-edit-help"
                  role="status"
                  aria-live="polite"
                  aria-atomic="true"
                >
                  <LoaderCircle class="spin" size={15} />
                  {t("Loading editable properties…")}
                </p>
              {:else}
                <div class="focus-property-fields">
                  {#each focusVisibleAttributeDefinitions(focusCurrentSlideData) as definition (definition.id)}
                    <div class="field">
                      {#if !isMoneyDefinition(definition.key, definition.value_type, definition.value_schema) || !focusAttributeIsEditable(definition)}
                        <span>{propertyName(definition.display_name)}</span>
                      {/if}
                      {#if isMoneyDefinition(definition.key, definition.value_type, definition.value_schema) && focusAttributeIsEditable(definition)}
                        <MoneyValueInput
                          label={propertyName(definition.display_name)}
                          value={focusDraft(focusCurrentSlideData)
                            ?.attributeDrafts[definition.key] ?? ""}
                          allowEstimate={definition.key === "resale_value"}
                          offerDate={definition.key !== "purchase_price"}
                          disabled={focusIsMutating(focusCurrentSlideData) ||
                            Boolean(
                              focusMetadataConflict(focusCurrentSlideData),
                            )}
                          onChange={(value) =>
                            updateFocusAttributeDraft(
                              focusCurrentSlideData,
                              definition.key,
                              value,
                            )}
                        />
                      {:else if definition.value_type === "boolean"}
                        <select
                          class="select"
                          aria-label={propertyName(definition.display_name)}
                          value={focusDraft(focusCurrentSlideData)
                            ?.attributeDrafts[definition.key] ?? ""}
                          disabled={focusIsMutating(focusCurrentSlideData) ||
                            Boolean(
                              focusMetadataConflict(focusCurrentSlideData),
                            )}
                          oninput={(event) =>
                            updateFocusAttributeDraft(
                              focusCurrentSlideData,
                              definition.key,
                              event.currentTarget.value,
                            )}
                        >
                          <option value="">{t("Not set")}</option><option
                            value="true">{t("Yes")}</option
                          ><option value="false">{t("No")}</option>
                        </select>
                      {:else if definition.value_type === "enum"}
                        <select
                          class="select"
                          aria-label={propertyName(definition.display_name)}
                          value={focusDraft(focusCurrentSlideData)
                            ?.attributeDrafts[definition.key] ?? ""}
                          disabled={focusIsMutating(focusCurrentSlideData) ||
                            Boolean(
                              focusMetadataConflict(focusCurrentSlideData),
                            )}
                          oninput={(event) =>
                            updateFocusAttributeDraft(
                              focusCurrentSlideData,
                              definition.key,
                              event.currentTarget.value,
                            )}
                        >
                          <option value="">{t("Not set")}</option
                          >{#each enumStringOptions(definition.value_schema) as option (option)}<option
                              value={option}>{option}</option
                            >{/each}
                        </select>
                      {:else if definition.value_type === "number"}
                        <input
                          class="input"
                          aria-label={propertyName(definition.display_name)}
                          type="number"
                          min={typeof definition.value_schema.minimum ===
                          "number"
                            ? definition.value_schema.minimum
                            : undefined}
                          max={typeof definition.value_schema.maximum ===
                          "number"
                            ? definition.value_schema.maximum
                            : undefined}
                          step={definition.value_schema.integer === true
                            ? 1
                            : "any"}
                          value={focusDraft(focusCurrentSlideData)
                            ?.attributeDrafts[definition.key] ?? ""}
                          disabled={focusIsMutating(focusCurrentSlideData) ||
                            Boolean(
                              focusMetadataConflict(focusCurrentSlideData),
                            )}
                          placeholder={t("Not set")}
                          oninput={(event) =>
                            updateFocusAttributeDraft(
                              focusCurrentSlideData,
                              definition.key,
                              event.currentTarget.value,
                            )}
                        />
                      {:else if definition.value_type === "date"}
                        <input
                          class="input"
                          aria-label={propertyName(definition.display_name)}
                          type="date"
                          value={focusDraft(focusCurrentSlideData)
                            ?.attributeDrafts[definition.key] ?? ""}
                          disabled={focusIsMutating(focusCurrentSlideData) ||
                            Boolean(
                              focusMetadataConflict(focusCurrentSlideData),
                            )}
                          oninput={(event) =>
                            updateFocusAttributeDraft(
                              focusCurrentSlideData,
                              definition.key,
                              event.currentTarget.value,
                            )}
                        />
                      {:else if focusAttributeIsEditable(definition)}
                        <input
                          class="input"
                          aria-label={propertyName(definition.display_name)}
                          maxlength={definition.value_type === "identifier"
                            ? 500
                            : undefined}
                          value={focusDraft(focusCurrentSlideData)
                            ?.attributeDrafts[definition.key] ?? ""}
                          disabled={focusIsMutating(focusCurrentSlideData) ||
                            Boolean(
                              focusMetadataConflict(focusCurrentSlideData),
                            )}
                          placeholder={definition.value_type === "identifier"
                            ? t("Identifier")
                            : t("Not set")}
                          oninput={(event) =>
                            updateFocusAttributeDraft(
                              focusCurrentSlideData,
                              definition.key,
                              event.currentTarget.value,
                            )}
                        />
                      {:else}
                        <input
                          class="input"
                          aria-label={propertyName(definition.display_name)}
                          value={focusDraft(focusCurrentSlideData)
                            ?.attributeDrafts[definition.key] ?? ""}
                          disabled
                        />
                        <small
                          >{definition.mutation_pin_supported === true
                            ? t(
                                "This specialised value stays visible here and is edited in its dedicated workflow.",
                              )
                            : t(
                                "This server does not advertise revision-pinned editing for this property.",
                              )}</small
                        >
                      {/if}
                      {#if focusAttributeIsEditable(definition)}
                        <span class="focus-property-actions"
                          ><button
                            class="button small"
                            type="button"
                            disabled={focusIsMutating(focusCurrentSlideData) ||
                              Boolean(
                                focusMetadataConflict(focusCurrentSlideData),
                              ) ||
                              focusAttributeIsCurrent(
                                focusCurrentSlideData,
                                definition,
                              )}
                            onclick={() =>
                              void saveFocusAttribute(
                                focusCurrentSlideData,
                                definition.key,
                              )}
                            >{t("Save {property}", {
                              property: propertyName(definition.display_name),
                            })}</button
                          ><button
                            class="button small ghost"
                            type="button"
                            disabled={focusIsMutating(focusCurrentSlideData) ||
                              Boolean(
                                focusMetadataConflict(focusCurrentSlideData),
                              ) ||
                              !focusAttributeDraftText(
                                focusDraft(focusCurrentSlideData)
                                  ?.attributeDrafts[definition.key],
                              )}
                            onclick={() =>
                              void clearFocusAttribute(
                                focusCurrentSlideData,
                                definition.key,
                              )}>{t("Clear")}</button
                          ></span
                        >
                      {/if}
                    </div>
                  {:else}
                    <p class="focus-edit-help">
                      {t(
                        "No editable property definitions apply to this record.",
                      )}
                    </p>
                  {/each}
                </div>
                {#if focusAttributeDefinitionsFor(focusCurrentSlideData).length > focusVisibleAttributeDefinitions(focusCurrentSlideData).length}
                  <p class="focus-edit-help">
                    {t(
                      "Showing the first {count} property definitions. Open the item for the rest.",
                      {
                        count: focusVisibleAttributeDefinitions(
                          focusCurrentSlideData,
                        ).length,
                      },
                    )}
                  </p>
                {/if}
              {/if}
              {#if focusMetadataConflict(focusCurrentSlideData) || focusMetadataError(focusCurrentSlideData)}
                <p
                  class:focus-editor-conflict={Boolean(
                    focusMetadataConflict(focusCurrentSlideData),
                  )}
                  class="focus-metadata-feedback"
                  role="alert"
                  aria-atomic="true"
                >
                  {focusMetadataConflict(focusCurrentSlideData) ||
                    focusMetadataError(focusCurrentSlideData)}
                  {#if focusMetadataRetryActions[focusCurrentSlideData.slide_id]}<button
                      class="button small"
                      type="button"
                      disabled={focusIsMutating(focusCurrentSlideData)}
                      onclick={() =>
                        void retryFocusMetadataMutation(focusCurrentSlideData)}
                      >{t("Retry metadata change")}</button
                    >{/if}
                </p>
              {/if}
              <button
                class="button small ghost"
                type="button"
                disabled={focusIsMutating(focusCurrentSlideData)}
                onclick={() => closeFocusProperties(focusCurrentSlideData)}
                >{t("Done")}</button
              >
            </section>
          {/if}
          {#if focusPlacementIsOpen(focusCurrentSlideData)}
            <section
              id="focus-placement-editor"
              class="focus-placement-editor"
              aria-label={t("Edit placement")}
              aria-busy={focusLocationsLoading ||
                focusDetailLoadingKey === focusCurrentSlideKey}
            >
              <div>
                <strong>{t("Placement")}</strong>
                <p>
                  {t(
                    "Choose a structural place, keep this item loose, or create a new place without leaving Focus.",
                  )}
                </p>
              </div>
              {#if focusLocationsLoading || focusDetailLoadingKey === focusCurrentSlideKey}
                <p
                  class="focus-edit-help"
                  role="status"
                  aria-live="polite"
                  aria-atomic="true"
                >
                  <LoaderCircle class="spin" size={15} />
                  {t("Loading current placement…")}
                </p>
              {:else}
                <label class="field" for="focus-placement-select"
                  ><span>{t("Put this item in")}</span><select
                    id="focus-placement-select"
                    class="select"
                    value={focusPlacementValue(focusCurrentSlideData)}
                    disabled={focusIsMutating(focusCurrentSlideData)}
                    oninput={(event) =>
                      updateFocusPlacement(
                        focusCurrentSlideData,
                        event.currentTarget.value,
                      )}
                    ><option value="">{t("Loose / unassigned")}</option
                    >{#each focusPlacementOptions as location (location.id)}<option
                        value={location.id}
                        >{"— ".repeat(location.depth)}{location.name ||
                          t("Unnamed ({kind})", {
                            kind: kindName(location.kind.display_name),
                          })}</option
                      >{/each}</select
                  ></label
                >
                <div class="focus-inline-actions">
                  <button
                    class="button small"
                    type="button"
                    onclick={() =>
                      void moveFocusPlacement(focusCurrentSlideData)}
                    disabled={focusIsMutating(focusCurrentSlideData) ||
                      Boolean(focusEditorConflict(focusCurrentSlideData))}
                    >{t("Save placement")}</button
                  >
                  <button
                    class="button small ghost"
                    type="button"
                    onclick={() => closeFocusPlacement(focusCurrentSlideData)}
                    disabled={focusIsMutating(focusCurrentSlideData)}
                    >{t("Cancel")}</button
                  >
                  <button
                    class="button small ghost"
                    type="button"
                    bind:this={focusPlaceCreateButton}
                    onclick={() =>
                      void openFocusPlaceCreate(focusCurrentSlideData)}
                    disabled={focusIsMutating(focusCurrentSlideData) ||
                      Boolean(
                        focusDraft(focusCurrentSlideData)?.createdPlaceId,
                      )}>{t("Create a place")}</button
                  >
                </div>
                {#if focusEditorConflict(focusCurrentSlideData)}
                  <p
                    class="focus-editor-conflict"
                    role="alert"
                    aria-atomic="true"
                  >
                    {focusEditorConflict(focusCurrentSlideData)}
                    <button
                      class="button small"
                      type="button"
                      disabled={focusIsMutating(focusCurrentSlideData)}
                      onclick={() => retryFocusPlacement(focusCurrentSlideData)}
                      >{t("Retry placement")}</button
                    >
                  </p>
                {/if}
                {#if focusCreatePlaceOpenKey === focusCurrentSlideKey}
                  <div class="focus-create-place">
                    <label class="field" for="focus-place-name"
                      ><span>{t("New place name")}</span><input
                        id="focus-place-name"
                        class="input"
                        bind:this={focusPlaceCreateNameInput}
                        maxlength="320"
                        value={focusDraft(focusCurrentSlideData)?.createName ??
                          ""}
                        disabled={focusIsMutating(focusCurrentSlideData)}
                        oninput={(event) =>
                          updateFocusCreateDraft(focusCurrentSlideData, {
                            createName: event.currentTarget.value,
                          })}
                      /></label
                    >
                    <label class="field" for="focus-place-kind"
                      ><span>{t("Type")}</span><select
                        id="focus-place-kind"
                        class="select"
                        value={focusDraft(focusCurrentSlideData)
                          ?.createKindKey ?? ""}
                        disabled={focusIsMutating(focusCurrentSlideData) ||
                          focusPlaceKindsLoading}
                        oninput={(event) =>
                          updateFocusCreateDraft(focusCurrentSlideData, {
                            createKindKey: event.currentTarget.value,
                          })}
                        ><option value="" disabled
                          >{t("Select a place type")}</option
                        >{#each focusUsablePlaceKinds as kind (kind.key)}<option
                            value={kind.key}
                            >{kindName(kind.display_name)}</option
                          >{/each}</select
                      ></label
                    >
                    <label class="field" for="focus-place-parent"
                      ><span
                        >{t("Place the new place inside")}
                        <small>{t("optional")}</small></span
                      ><select
                        id="focus-place-parent"
                        class="select"
                        value={focusDraft(focusCurrentSlideData)
                          ?.createParentId ?? ""}
                        disabled={focusIsMutating(focusCurrentSlideData)}
                        oninput={(event) =>
                          updateFocusCreateDraft(focusCurrentSlideData, {
                            createParentId: event.currentTarget.value || null,
                          })}
                        ><option value="">{t("No parent / top level")}</option
                        >{#each focusStructuralLocations as location (location.id)}<option
                            value={location.id}
                            >{"— ".repeat(location.depth)}{location.name ||
                              t("Unnamed ({kind})", {
                                kind: kindName(location.kind.display_name),
                              })}</option
                          >{/each}</select
                      ></label
                    >
                    <div class="focus-inline-actions">
                      <button
                        class="button small primary"
                        type="button"
                        onclick={() =>
                          void createFocusPlaceAndMove(focusCurrentSlideData)}
                        disabled={focusIsMutating(focusCurrentSlideData) ||
                          !focusDraft(
                            focusCurrentSlideData,
                          )?.createName.trim() ||
                          !focusDraft(focusCurrentSlideData)?.createKindKey}
                        >{t("Create place & move item")}</button
                      ><button
                        class="button small ghost"
                        type="button"
                        onclick={() =>
                          closeFocusPlaceCreate(focusCurrentSlideData)}
                        disabled={focusIsMutating(focusCurrentSlideData)}
                        >{t("Cancel")}</button
                      >
                    </div>
                  </div>
                {/if}
              {/if}
            </section>
          {/if}
          {#if focusEditorError(focusCurrentSlideData)}
            <p class="focus-editor-error" role="alert" aria-atomic="true">
              {focusEditorError(focusCurrentSlideData)}
            </p>
          {/if}
          {#if focusEditorSuccess(focusCurrentSlideData)}
            <p
              class="focus-editor-success"
              role="status"
              aria-live="polite"
              aria-atomic="true"
            >
              {focusEditorSuccess(focusCurrentSlideData)}
            </p>
          {/if}
          {#if canReviewFocusSplit(focusCurrentSlideData) || canManuallySplitFocus(focusCurrentSlideData)}
            <section
              class="focus-split-actions"
              class:proposed={canReviewFocusSplit(focusCurrentSlideData)}
              aria-label={t("Split this capture into items")}
            >
              <div>
                {#if canReviewFocusSplit(focusCurrentSlideData)}
                  <strong>{t("Several items found")}</strong>
                  <p>
                    {t(
                      "Review the split; each new record keeps the original evidence.",
                    )}
                  </p>
                {:else}
                  <p>{t("More than one thing in this capture?")}</p>
                {/if}
              </div>
              <div class="focus-inline-actions">
                {#if canReviewFocusSplit(focusCurrentSlideData)}
                  <button
                    class="button small primary"
                    type="button"
                    disabled={focusSplitBusy ||
                      focusIsMutating(focusCurrentSlideData)}
                    onclick={(event) =>
                      void openFocusSplit(
                        focusCurrentSlideData,
                        focusCurrentSlideData.decomposition_proposal,
                        event.currentTarget as HTMLButtonElement,
                      )}><GitFork size={15} /> {t("Review split")}</button
                  >
                {/if}
                {#if canManuallySplitFocus(focusCurrentSlideData)}
                  <button
                    class="button small"
                    type="button"
                    disabled={focusSplitBusy ||
                      focusIsMutating(focusCurrentSlideData)}
                    onclick={(event) =>
                      void openFocusSplit(
                        focusCurrentSlideData,
                        null,
                        event.currentTarget as HTMLButtonElement,
                      )}><GitFork size={15} /> {t("Split into items")}</button
                  >
                {/if}
              </div>
            </section>
          {/if}
          {#if canProcessFocusSlide(focusCurrentSlideData)}
            <div class="focus-context">
              <label for="focus-context-note"
                >{t("AI note")} <small>{t("optional")}</small></label
              >
              <textarea
                id="focus-context-note"
                class="textarea"
                rows="3"
                maxlength="2000"
                bind:this={focusNoteInput}
                value={focusContextNote(focusCurrentSlideData)}
                disabled={focusProcessingKey === focusCurrentSlideKey}
                aria-keyshortcuts="N"
                aria-describedby="focus-context-help"
                oninput={(event) =>
                  updateFocusContextNote(
                    focusCurrentSlideData,
                    event.currentTarget.value,
                  )}></textarea>
              <p id="focus-context-help">
                {t(
                  "Guides this classification only; it is not kept on the record. Press N to jump here.",
                )}
              </p>
            </div>
            {#if canRecordFocusVoice(focusCurrentSlideData)}
              {@const audioDraft = focusAudioDraft(focusCurrentSlideData)}
              <section
                class="focus-voice"
                aria-label={t("Voice note for classification")}
              >
                <div>
                  <strong
                    >{t("Voice note")} <small>{t("optional")}</small></strong
                  >
                  <p>
                    {t(
                      "Kept with the capture as evidence and used to classify it. Press R to record or stop.",
                    )}
                  </p>
                </div>
                {#if focusRecordingSlideKey === focusCurrentSlideKey}
                  <button
                    class="button danger"
                    type="button"
                    onclick={() =>
                      void toggleFocusVoiceRecording(focusCurrentSlideData)}
                    aria-keyshortcuts="R"
                  >
                    <Square size={15} />
                    {t("Stop recording")}
                  </button>
                {:else if audioDraft}
                  <div class="focus-voice-draft">
                    <audio
                      controls
                      preload="metadata"
                      src={audioDraft.previewUrl}
                      aria-label={t("Recorded voice note")}
                    ></audio>
                    <span>{focusAudioSummary(audioDraft)}</span>
                    <button
                      class="button small"
                      type="button"
                      onclick={() =>
                        void toggleFocusVoiceRecording(focusCurrentSlideData)}
                      disabled={focusVoiceStarting ||
                        Boolean(focusProcessingKey)}
                      aria-keyshortcuts="R"
                      ><Mic size={15} /> {t("Replace")}</button
                    >
                    <button
                      class="button small ghost"
                      type="button"
                      onclick={() =>
                        discardFocusAudioDraft(focusCurrentSlideKey!)}
                      disabled={Boolean(focusProcessingKey)}
                      >{t("Discard")}</button
                    >
                  </div>
                {:else}
                  <button
                    class="button"
                    type="button"
                    onclick={() =>
                      void toggleFocusVoiceRecording(focusCurrentSlideData)}
                    disabled={focusVoiceStarting || Boolean(focusProcessingKey)}
                    aria-keyshortcuts="R"
                    ><Mic size={16} /> {t("Record voice note")}</button
                  >
                {/if}
                {#if focusAudioError(focusCurrentSlideData)}
                  <p class="focus-voice-error" role="alert">
                    {focusAudioError(focusCurrentSlideData)}
                  </p>
                {/if}
              </section>
            {/if}
          {:else if focusCurrentSlideData.processing_run?.active}
            <p class="focus-processing" role="status">
              {t(
                "Classification is already running for this capture. You can keep moving through the queue; this slide will be available again when that run reaches a terminal state.",
              )}
            </p>
          {:else if focusCurrentSlideData.node_state === "needs_review"}
            {#key focusCurrentSlideData.node_id}
              <FocusSuggestions
                bind:this={focusSuggestionPanel}
                nodeId={focusCurrentSlideData.node_id}
                oncount={(remaining) => (focusSuggestionCount = remaining)}
                ondecided={(ids) => void forgetDecided(ids)}
                onexit={handleFocusExitLinkClick}
              />
            {/key}
          {/if}
        </div>
        {#if activeFocusSplit?.slide.slide_id === focusCurrentSlideKey}
          <div class="focus-split-editor">
            {#key `${activeFocusSplit.source.id}:${activeFocusSplit.proposal?.id ?? "manual"}`}
              <SplitEditor
                source={activeFocusSplit.source}
                activeKinds={focusSplitKinds}
                initialParts={activeFocusSplit.initialParts}
                proposalId={activeFocusSplit.proposal?.id ?? null}
                note={activeFocusSplit.proposal
                  ? "Confirmed from Focus Review"
                  : "Manual split from Focus Review"}
                oncancel={closeFocusSplit}
                onsuccess={handleFocusSplitSuccess}
                onversionconflict={handleFocusSplitConflict}
                onbusychange={(busy) => {
                  focusSplitSubmitting = busy;
                }}
              />
            {/key}
          </div>
        {/if}
      </article>

      <footer class="focus-footer">
        <FocusReviewRail
          slides={focusRailSlides}
          activeSlideId={focusCurrentSlideKey}
          busy={focusSplitBusy}
          onselect={(slide) => void selectFocusSlide(slide)}
        />
        {#if focusLoadingMore || focusNextCursor || focusLoadError}
          <div
            class="focus-load-more"
            role={focusLoadError
              ? "alert"
              : focusLoadingMore
                ? "status"
                : undefined}
            aria-live={focusLoadingMore ? "polite" : undefined}
            aria-atomic={focusLoadError || focusLoadingMore
              ? "true"
              : undefined}
          >
            {#if focusLoadError}<span>{focusLoadError}</span><button
                class="button small"
                type="button"
                onclick={loadMoreFocusSlides}>{t("Retry loading more")}</button
              >
            {:else if focusLoadingMore}<LoaderCircle class="spin" size={16} />
              {t("Loading more slides…")}
            {:else}<button
                class="button small"
                type="button"
                onclick={loadMoreFocusSlides}>{t("Load more")}</button
              >{/if}
          </div>
        {/if}
      </footer>
    {/if}
  </section>
{:else}
  <PageHeader title={t("Review")}>
    <button class="button primary" type="button" onclick={openFocusReview}>
      <Sparkles size={17} />
      {t("Focus review")}
    </button>
    <button
      class="button"
      type="button"
      disabled={reviewMode === "proposals"
        ? loading || busy || reviewSplitSubmitting
        : reviewMode === "captures"
          ? deferredLoading || deferredBusy
          : correctionsLoading || Boolean(correctionActionId)}
      onclick={() => {
        void requests?.load();
        void (reviewMode === "proposals"
          ? load()
          : reviewMode === "captures"
            ? loadDeferredCaptures()
            : loadCorrections());
      }}><RefreshCw size={17} /> {t("Refresh")}</button
    >
  </PageHeader>

  <RequestList bind:this={requests} />

  <nav class="tabs review-mode-tabs" aria-label={t("Review queues")}>
    <button
      class:active={reviewMode === "proposals"}
      class="tab"
      type="button"
      aria-pressed={reviewMode === "proposals"}
      disabled={reviewSplitSubmitting}
      onclick={() => chooseReviewMode("proposals")}
      ><CheckCircle2 size={16} /> {t("Suggestions")}</button
    >
    <button
      class:active={reviewMode === "captures"}
      class="tab"
      type="button"
      aria-pressed={reviewMode === "captures"}
      disabled={reviewSplitSubmitting}
      onclick={() => chooseReviewMode("captures")}
      ><ImageIcon size={16} /> {t("To classify")}</button
    >
    <button
      class:active={reviewMode === "corrections"}
      class="tab"
      type="button"
      aria-pressed={reviewMode === "corrections"}
      disabled={reviewSplitSubmitting}
      onclick={() => chooseReviewMode("corrections")}
      ><Sparkles size={16} /> {t("Corrections")}</button
    >
  </nav>

  {#if reviewMode === "proposals"}
    <div class="three-column" aria-label={t("Review summary")}>
      <div class="card stat">
        <span class="stat-label">{t("Records to review")}</span><strong
          class="stat-value">{affectedRecordCount}</strong
        ><span class="meta"
          >{t("Each record may contain several suggestions")}</span
        >
      </div>
      <div class="card stat">
        <span class="stat-label">{t("Low confidence")}</span><strong
          class="stat-value">{lowConfidence}</strong
        ><span class="meta">{t("Below 70% model confidence")}</span>
      </div>
      <div class="card stat">
        <span class="stat-label">{t("Loaded suggestions")}</span><strong
          class="stat-value">{proposals.length}</strong
        ><span class="meta">{t("Every suggestion remains attributable")}</span>
      </div>
    </div>

    {#if reviewSplitSuccess}
      <SplitSuccessNotice
        summary={reviewSplitSuccess}
        ondismiss={() => (reviewSplitSuccess = null)}
      />
    {/if}

    {#if proposals.length}
      <section
        class="review-toolbar"
        aria-label={t("Review filters and selection")}
      >
        <button
          class="select-all"
          type="button"
          disabled={reviewSplitSubmitting}
          onclick={toggleVisibleSelection}
          aria-pressed={allVisibleSelected}
        >
          {#if allVisibleSelected}<CheckCircle2 size={17} />{:else}<Square
              size={17}
            />{/if}
          {allVisibleSelected
            ? t("Clear selection")
            : t("Select all {count}", { count: visible.length })}
        </button>
        <span><Filter size={15} /> {t("Show")}</span>
        <select
          class="select compact-select"
          aria-label={t("Kind of suggestion")}
          bind:value={typeFilter}
          disabled={reviewSplitSubmitting}
          ><option value="">{t("Every proposal type")}</option><option
            value="field">{t("Fields")}</option
          ><option value="attribute">{t("Properties")}</option><option
            value="taxon">{t("Classifications")}</option
          ><option value="tag">{t("Tags")}</option><option value="book_binding"
            >{t("Book matches")}</option
          ><option value="decomposition">{t("Multi-item captures")}</option
          ><option value="document">{t("Documents")}</option></select
        >
        <select
          class="select compact-select"
          aria-label={t("Confidence")}
          bind:value={confidenceFilter}
          disabled={reviewSplitSubmitting}
          ><option value="all">{t("Any confidence")}</option><option value="low"
            >{t("Low confidence")}</option
          ><option value="unknown">{t("Unknown confidence")}</option></select
        >
        <span class="meta"
          >{t(
            "{suggestionCount, plural, one {# suggestion} other {# suggestions}} on {recordCount, plural, one {# record} other {# records}}",
            { suggestionCount: visible.length, recordCount: groups.length },
          )}</span
        >
      </section>
    {/if}

    {#if selectedProposals.length}
      <section class="bulk-bar" aria-label={t("Bulk review actions")}>
        <strong
          >{t("{count} selected", { count: selectedProposals.length })}</strong
        >
        {#if exceedsBulkActionLimit}<span
            class="bulk-limit"
            id="bulk-action-limit"
            role="status"
            >{t(
              "The server can decide up to {limit} suggestions per action. Narrow this selection before continuing.",
              { limit: MAX_BULK_ACTIONS },
            )}</span
          >{/if}
        <button
          class="button small"
          type="button"
          disabled={busy || reviewSplitSubmitting || exceedsBulkActionLimit}
          aria-describedby={exceedsBulkActionLimit
            ? "bulk-action-limit"
            : undefined}
          onclick={() => submit(selectedProposals, "reject")}
          ><ThumbsDown size={15} /> {t("Reject")}</button
        >
        <button
          class="button small primary"
          type="button"
          disabled={busy ||
            reviewSplitSubmitting ||
            exceedsBulkActionLimit ||
            !selectedCompatible.length}
          aria-describedby={exceedsBulkActionLimit
            ? "bulk-action-limit"
            : undefined}
          onclick={() => submit(selectedCompatible, "accept")}
          >{#if busy}<LoaderCircle class="spin" size={15} />{:else}<CheckCircle2
              size={15}
            />{/if}
          {t("Accept")}</button
        >
        <button
          class="icon-button"
          type="button"
          aria-label={t("Clear selection")}
          disabled={reviewSplitSubmitting}
          onclick={clearSelection}><X size={17} /></button
        >
      </section>
    {/if}

    {#if inboxError}
      <LoadError
        message={t("Could not load review suggestions.")}
        reason={inboxError}
        stale={inboxLoaded}
        retrying={loading}
        onretry={() => void load()}
      />
    {/if}
    {#if loading}
      <section class="card review-loading">
        <LoaderCircle class="spin" size={23} />
        {t("Loading attributable suggestions…")}
      </section>
    {:else if !inboxLoaded || (inboxError && proposals.length === 0)}
      <!-- The error above says why there is nothing to show; an empty list
           after a failed refresh is not proof that nothing is waiting. -->
    {:else if proposals.length === 0}
      {#if !requests?.readyCount()}<section
          class="card empty-state review-empty"
        >
          <div class="empty-state-copy">
            <span class="empty-state-icon"><CheckCircle2 size={24} /></span>
            <h2>{t("Nothing needs your attention")}</h2>
            <p>
              {t(
                "New identification, OCR, transcription, classification, and book suggestions will appear here.",
              )}
            </p>
            <span class="status-pill accent"
              ><Sparkles size={14} />
              {t("Confirmed facts stay protected")}</span
            >
          </div>
        </section>{/if}
    {:else if visible.length === 0}
      <section class="card empty-state review-empty">
        <div class="empty-state-copy">
          <span class="empty-state-icon"><Filter size={24} /></span>
          <h2>{t("No suggestions match these filters")}</h2>
          <p>{t("Clear one of the filters to return to the full queue.")}</p>
          <button
            class="button"
            type="button"
            onclick={() => {
              typeFilter = "";
              confidenceFilter = "all";
            }}>{t("Clear filters")}</button
          >
        </div>
      </section>
    {:else}
      <section class="record-list" aria-label={t("AI suggestions")}>
        {#each shownGroups as group (group.nodeId)}
          {@const evidence = groupEvidence(group)}
          {@const evidenceNotes = groupEvidenceNotes(group)}
          {@const expandedEvidence = evidenceExpanded(group.nodeId)}
          <ProposalReviewGroup
            {group}
            {evidence}
            {evidenceNotes}
            {expandedEvidence}
            {selected}
            {busy}
            {reviewSplitBusy}
            {reviewSplitSubmitting}
            {activeReviewSplit}
            {reviewSplitKinds}
            bind:editingId
            bind:editDraft
            {compatible}
            {openReviewSplit}
            {submit}
            {closeReviewSplit}
            {handleReviewSplitSuccess}
            {handleReviewSplitConflict}
            {handleReviewSplitBusyChange}
            {openReviewLightbox}
            {previewEvidenceNote}
            {toggleEvidenceExpanded}
            {proposalFamilies}
            {beginSelectionPointer}
            {chooseSelection}
            {decompositionItems}
            {itemQuantity}
            {itemTitle}
            {enumOptions}
            {saveEdit}
            {display}
            {proposalEvidenceSummary}
            {editable}
            {beginEdit}
          />
        {/each}
        {#if shownGroups.length < groups.length}
          <div class="record-list-more" use:nearViewport={showMoreRecords}>
            <span class="meta"
              >{t("Showing {shown, number} of {total, number}", {
                shown: shownGroups.length,
                total: groups.length,
              })}</span
            >
            <button class="button small" type="button" onclick={showMoreRecords}
              >{t("Show {count} more", {
                count: Math.min(
                  RECORDS_PER_PAGE,
                  groups.length - shownGroups.length,
                ),
              })}</button
            >
          </div>
        {:else}
          <LoadMore
            shown={proposals.length}
            total={pendingCount}
            hasMore={inboxCursor !== null}
            loading={inboxLoadingMore}
            onmore={loadMoreProposals}
          />
        {/if}
      </section>
    {/if}
  {:else if reviewMode === "captures"}
    <section class="deferred-focus-entry" aria-label={t("Focus review entry")}>
      <div>
        <strong>{t("Focus review")}</strong>
        <p>
          {t(
            "Work through up to 50 Later captures with keyboard navigation and one private AI note per capture.",
          )}
        </p>
      </div>
      <button
        class="button primary"
        type="button"
        bind:this={focusEntryButton}
        onclick={() => {
          focusTraversal.setFilter("later");
          focusViewport = storedFocusViewport();
          enterFocusReview();
        }}><Sparkles size={16} /> {t("Open Focus review")}</button
      >
    </section>
    {#if deferredStatus}
      <p
        class="deferred-status"
        role="status"
        aria-live="polite"
        tabindex="-1"
        bind:this={deferredStatusElement}
      >
        {deferredStatus} <a href={resolve("/activity")}>{t("Open Activity")}</a>
      </p>
    {/if}

    {#if deferredError}
      <LoadError
        message={t("Could not load captures waiting to classify.")}
        reason={deferredError}
        stale={deferredLoaded}
        retrying={deferredLoading}
        onretry={() => void loadDeferredCaptures()}
      />
    {/if}
    {#if deferredLoading}
      <section class="card review-loading">
        <LoaderCircle class="spin" size={23} />
        {t("Loading captures…")}
      </section>
    {:else if !deferredLoaded}
      <!-- The error above says why there is nothing to show. -->
    {:else if !currentDeferredCapture}
      <section class="card empty-state review-empty">
        <div class="empty-state-copy">
          <span class="empty-state-icon"><CheckCircle2 size={24} /></span>
          <h2>{t("No captures are waiting to classify")}</h2>
          <p>
            {t(
              "Quick captures will appear here when they were saved for later. Use Refresh if another device has just uploaded one.",
            )}
          </p>
          <button class="button" type="button" onclick={loadDeferredCaptures}
            ><RefreshCw size={16} /> {t("Refresh captures")}</button
          >
        </div>
      </section>
    {:else}
      <section
        class="deferred-review"
        aria-label={t("Captures waiting to classify")}
      >
        <p class="deferred-progress" aria-live="polite">
          {t("Capture 1 of {count} in this batch", {
            count: deferredCaptures.length,
          })}
        </p>
        <DeferredCaptureCard
          {currentDeferredCapture}
          {deferredBusy}
          bind:deferredContextNote
          bind:deferredCardHeading
          {capturedAt}
          {openReviewLightbox}
          {skipDeferredCapture}
          {processDeferredCapture}
        />
      </section>
    {/if}
  {:else}
    <div class="segmented correction-scope" role="group" aria-label={t("Show")}>
      {#each [{ scope: "waiting", label: t("Waiting") }, { scope: "all", label: t("All") }] as const as option (option.scope)}
        <button
          class:active={correctionsScope === option.scope}
          type="button"
          aria-pressed={correctionsScope === option.scope}
          disabled={correctionsLoading ||
            correctionsLoadingMore ||
            Boolean(correctionActionId)}
          onclick={() => showCorrections(option.scope)}>{option.label}</button
        >
      {/each}
    </div>
    {#if correctionsError}
      <LoadError
        message={t("Could not load correction candidates.")}
        reason={correctionsError}
        stale={correctionsLoaded}
        retrying={correctionsLoading}
        onretry={() => void loadCorrections()}
      />
    {/if}
    {#if correctionsLoading}
      <section class="card review-loading">
        <LoaderCircle class="spin" size={23} />
        {t("Loading correction candidates…")}
      </section>
    {:else if !correctionsLoaded}
      <!-- The error above says why there is nothing to show. -->
    {:else if !reclassifications.length}
      <section class="card empty-state review-empty">
        <div class="empty-state-copy">
          <span class="empty-state-icon"><Sparkles size={24} /></span>
          <h2>
            {correctionsScope === "waiting"
              ? t("No corrections are waiting")
              : t("No corrections yet")}
          </h2>
          <p>
            {t(
              "Reclassify a ready catalogue record when original evidence needs a second look. Candidates will appear here before anything changes.",
            )}
            {#if correctionsScope === "waiting"}{t(
                "Failed and finished corrections are under All.",
              )}{/if}
          </p>
          <button class="button" type="button" onclick={loadCorrections}
            ><RefreshCw size={16} /> {t("Refresh corrections")}</button
          >
        </div>
      </section>
    {:else}
      <section class="correction-list" aria-label={t("Correction candidates")}>
        {#each reclassifications as candidate (candidate.id)}
          {@const diff = correctionDiffs.get(candidate.id)}
          <CorrectionReviewCard
            {candidate}
            {diff}
            bind:draft={correctionDrafts[candidate.id]}
            {correctionActionId}
            {correctionErrors}
            {correctionTitle}
            {correctionKind}
            {correctionMediaUrl}
            {correctionStateCopy}
            {openReviewLightbox}
            {decideCorrection}
          />
        {/each}
        <LoadMore
          shown={reclassifications.length}
          total={correctionsTotal}
          hasMore={correctionsCursor !== null}
          loading={correctionsLoadingMore}
          onmore={loadMoreCorrections}
        />
      </section>
    {/if}
  {/if}
{/if}

{#if focusCrop}
  {@const crop = focusCrop}
  <CropPhotoDialog
    nodeId={crop.nodeId}
    nodeVersion={crop.nodeVersion}
    media={crop.media}
    returnFocus={crop.trigger}
    onclose={() => (focusCrop = null)}
    oncropped={(detail) => focusCropSaved(crop.slideId, detail)}
    onrefreshed={(detail) => mergeFocusNodeDetail(crop.slideId, detail)}
  />
{/if}

{#if reviewLightbox}
  <EvidenceLightbox
    images={reviewLightbox.images}
    initialIndex={reviewLightbox.initialIndex}
    returnFocus={reviewLightbox.trigger}
    onclose={() => (reviewLightbox = null)}
  />
{/if}

<style>
  .review-mode-tabs {
    margin: 1rem 0;
  }
  .review-toolbar {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    margin: 1rem 0 0.7rem;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .review-toolbar > span {
    display: inline-flex;
    align-items: center;
    gap: 0.35rem;
  }
  .review-toolbar > .meta {
    margin-left: auto;
  }
  .select-all {
    display: inline-flex;
    align-items: center;
    gap: 0.4rem;
    min-height: 2.25rem;
    padding: 0 0.6rem;
    border: 0;
    border-radius: 0.55rem;
    background: var(--raised);
    color: var(--ink);
    font: inherit;
  }
  .compact-select {
    width: auto;
    min-height: 2.25rem;
    padding-right: 2rem;
  }
  .bulk-bar {
    position: sticky;
    z-index: 10;
    top: 5rem;
    display: flex;
    align-items: center;
    gap: 0.5rem;
    margin: 0.7rem 0;
    padding: 0.65rem 0.75rem;
    border: 1px solid color-mix(in srgb, var(--accent) 48%, var(--line));
    border-radius: 0.8rem;
    background: var(--raised);
    box-shadow:
      var(--shadow-sm),
      0 0.65rem 1.5rem color-mix(in srgb, var(--ink) 10%, transparent);
  }
  .bulk-bar strong {
    margin-right: auto;
    font-size: 0.78rem;
  }
  .bulk-limit {
    width: 100%;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .review-empty {
    margin-top: 1rem;
  }
  .review-loading {
    display: flex;
    min-height: 18rem;
    align-items: center;
    justify-content: center;
    gap: 0.65rem;
    margin-top: 1rem;
    color: var(--muted);
  }
  .deferred-status {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
    margin: 0 0 1rem;
    padding: 0.75rem 0.85rem;
    border: 1px solid color-mix(in srgb, var(--positive) 42%, var(--line));
    border-radius: 0.7rem;
    background: color-mix(in srgb, var(--positive) 11%, var(--raised));
    color: var(--muted);
    font-size: 0.78rem;
  }
  .deferred-status a {
    color: var(--accent-ink);
    font-weight: 700;
  }
  .deferred-focus-entry {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 1rem;
    margin: 0 0 1rem;
    padding: 0.85rem 1rem;
    border: 1px solid var(--line);
    border-radius: 0.8rem;
    background: color-mix(in srgb, var(--accent-wash) 45%, var(--raised));
  }
  .deferred-focus-entry > div {
    min-width: 0;
  }
  .deferred-focus-entry strong {
    font-size: 0.82rem;
  }
  .deferred-focus-entry p {
    max-width: 40rem;
    margin: 0.2rem 0 0;
    color: var(--muted);
    font-size: 0.72rem;
  }
  .focus-review {
    display: flex;
    flex-direction: column;
    height: calc(100dvh - 4.35rem);
    min-height: 26rem;
    width: calc(100% + clamp(2.2rem, 6vw, 6.8rem));
    margin: -2.4rem 0 -4rem clamp(-3.4rem, -3vw, -1.1rem);
    overflow: hidden;
    container: focus-review / inline-size;
    background: var(--canvas);
  }
  :global(.focus-viewport-content) .focus-review {
    width: 100%;
    height: 100dvh;
    margin: 0;
  }
  .focus-review > .focus-status,
  .focus-review > :global(.split-success) {
    flex: 0 0 auto;
    margin: 0.5rem clamp(0.6rem, 1.4vw, 1.1rem) 0;
  }
  .focus-slide {
    position: relative;
    display: grid;
    flex: 1 1 auto;
    grid-template-columns: minmax(0, 1fr) clamp(22rem, 36%, 36rem);
    min-height: 0;
  }
  .focus-stage {
    display: grid;
    grid-template-rows: minmax(0, 1fr);
    min-width: 0;
    min-height: 0;
    padding: clamp(0.5rem, 1.2vw, 1rem);
    background: color-mix(in srgb, var(--canvas) 70%, #000);
  }
  .focus-media {
    position: relative;
    display: grid;
    grid-template-rows: minmax(0, 1fr);
    min-width: 0;
    min-height: 0;
  }
  .focus-hero {
    position: relative;
    display: grid;
    place-items: center;
    min-width: 0;
    min-height: 0;
    overflow: hidden;
    border-radius: 0.6rem;
    cursor: zoom-in;
  }
  .focus-hero img {
    position: absolute;
    inset: 0;
    display: block;
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
  .focus-hero:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .focus-crop {
    position: absolute;
    top: 0.6rem;
    right: 0.6rem;
    display: inline-flex;
    gap: 0.35rem;
    align-items: center;
    min-height: 2.25rem;
    padding: 0 0.75rem;
    border: 1px solid color-mix(in srgb, var(--line) 70%, transparent);
    border-radius: 999px;
    background: color-mix(in srgb, var(--paper) 82%, transparent);
    backdrop-filter: blur(10px);
    color: var(--ink);
    font: inherit;
    font-size: 0.85rem;
    cursor: pointer;
    opacity: 0;
    transition: opacity 120ms ease;
  }
  .focus-media:hover .focus-crop,
  .focus-crop:focus-visible {
    opacity: 1;
  }
  .focus-crop:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  @media (hover: none) {
    .focus-crop {
      opacity: 1;
    }
  }
  .focus-hero.empty {
    gap: 0.45rem;
    border: 1px dashed var(--line);
    color: var(--muted);
    cursor: default;
    font-size: 0.75rem;
  }
  .focus-thumbs {
    position: absolute;
    bottom: 0.6rem;
    left: 50%;
    display: flex;
    max-width: calc(100% - 1.2rem);
    gap: 0.35rem;
    padding: 0.3rem;
    overflow-x: auto;
    border-radius: 0.7rem;
    background: color-mix(in srgb, var(--paper) 78%, transparent);
    backdrop-filter: blur(10px);
    scrollbar-width: none;
    transform: translateX(-50%);
  }
  .focus-thumbs button {
    flex: 0 0 3.1rem;
    height: 3.1rem;
    padding: 0;
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: 0.45rem;
    background: var(--raised);
    cursor: pointer;
    opacity: 0.7;
  }
  .focus-thumbs button:hover,
  .focus-thumbs button.current {
    opacity: 1;
  }
  .focus-thumbs button.current {
    border-color: var(--accent);
    box-shadow: 0 0 0 1px var(--accent);
  }
  .focus-thumbs button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .focus-thumbs img {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .focus-record {
    display: flex;
    flex-direction: column;
    min-width: 0;
    min-height: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    border-left: 1px solid var(--line);
    background: var(--paper);
    scrollbar-color: transparent transparent;
    scrollbar-gutter: stable;
    scrollbar-width: thin;
  }
  .focus-record:hover {
    scrollbar-color: color-mix(in srgb, var(--muted) 55%, transparent)
      transparent;
  }
  .focus-evidence-notes {
    display: grid;
    gap: 0.5rem;
    padding: 0.75rem 1.2rem;
    border-top: 1px solid var(--line);
  }
  .focus-evidence-notes .focus-captured-note,
  .focus-evidence-notes .focus-barcode {
    padding: 0.6rem 0.75rem;
    border: 1px solid var(--line);
    border-radius: 0.6rem;
    background: var(--raised);
  }
  .focus-split-editor {
    position: absolute;
    z-index: 5;
    inset: 0;
    overflow-y: auto;
    background: var(--paper);
    scrollbar-width: thin;
  }
  .focus-footer {
    display: flex;
    flex: 0 0 auto;
    align-items: center;
    gap: 0.6rem;
    min-width: 0;
    padding: 0.4rem clamp(0.6rem, 1.4vw, 1.1rem);
    border-top: 1px solid var(--line);
    background: var(--paper);
  }
  .focus-load-more {
    display: flex;
    flex: 0 0 auto;
    align-items: center;
    gap: 0.5rem;
    color: var(--muted);
    font-size: 0.72rem;
  }
  .focus-review > .focus-loading,
  /* On a narrow bar the label gives way before anything overlaps. */
  .focus-primary {
    min-width: 0;
  }
  .focus-primary > span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .focus-review > .focus-empty {
    flex: 1 1 auto;
  }
  /* The bar's short form; the buttons keep their full accessible names. */
  @container focus-review (max-width: 66rem) {
    .focus-and-next {
      display: none;
    }
    .focus-open-record span {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
      white-space: nowrap;
    }
  }
  @container focus-review (max-width: 48rem) {
    .focus-slide {
      grid-template-columns: minmax(0, 1fr);
      grid-template-rows: minmax(14rem, 44dvh) auto;
      overflow-y: auto;
    }
    .focus-record {
      overflow: visible;
      border-top: 1px solid var(--line);
      border-left: 0;
    }
  }
  .focus-status {
    margin: 1rem 0 0;
    padding: 0.7rem 0.8rem;
    border: 1px solid color-mix(in srgb, var(--positive) 42%, var(--line));
    border-radius: 0.65rem;
    background: color-mix(in srgb, var(--positive) 11%, var(--raised));
    color: var(--muted);
    font-size: 0.75rem;
  }
  .focus-loading,
  .focus-empty {
    display: grid;
    place-items: center;
    align-content: center;
    gap: 0.65rem;
    min-height: 22rem;
    color: var(--muted);
    text-align: center;
  }
  .focus-empty h2 {
    margin: 0;
    color: var(--ink);
    font-size: 1.05rem;
  }
  .focus-empty p {
    max-width: 32rem;
    margin: 0;
  }
  .focus-slide-heading {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    padding: 1.1rem 1.2rem 0.95rem;
    border-bottom: 1px solid var(--line);
  }
  .focus-slide-heading h2 {
    font-size: 1.3rem;
    line-height: 1.2;
  }
  .focus-slide-meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.25rem 0.9rem;
  }
  .focus-description strong .focus-suggested-pill {
    margin-inline-start: 0.5rem;
    vertical-align: 0.08em;
  }
  .focus-suggested-pill {
    padding: 0.08rem 0.5rem;
    border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--line));
    border-radius: 999px;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.66rem;
    font-weight: 700;
  }
  .focus-slide-heading > div {
    min-width: 0;
  }
  .focus-slide-heading h2 {
    margin: 0;
    overflow-wrap: anywhere;
  }
  /* Focus moves here for screen readers on every record; no ring needed. */
  .focus-slide-heading h2:focus {
    outline: none;
  }
  .focus-slide-heading > div > p:not(.eyebrow) {
    margin: 0.28rem 0 0;
    color: var(--muted);
    font-size: 0.74rem;
  }
  .focus-inline-trigger {
    width: 100%;
    padding: 0;
    border: 0;
    background: transparent;
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  .focus-inline-trigger:focus-visible,
  .focus-placement-trigger:focus-visible,
  .focus-metadata-trigger:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 0.2rem;
    border-radius: 0.25rem;
  }
  .focus-title-trigger {
    color: var(--ink);
    font-weight: 760;
  }
  .focus-title-trigger:hover,
  .focus-description-trigger:hover {
    color: var(--accent-ink);
  }
  .focus-inline-input {
    width: min(100%, 42rem);
    padding: 0.28rem 0.42rem;
    border: 1px solid var(--accent);
    border-radius: 0.4rem;
    background: var(--paper);
    color: var(--ink);
    font: inherit;
  }
  .focus-title-input {
    font-size: inherit;
    font-weight: 760;
  }
  .focus-inline-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
    margin-top: 0.55rem;
  }
  .focus-edit-help {
    display: flex;
    align-items: center;
    gap: 0.35rem;
    margin: 0.45rem 0 0;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .focus-editor-error,
  .focus-editor-conflict,
  .focus-editor-success {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.45rem;
    margin: 0;
    padding: 0.65rem 0.75rem;
    border: 1px solid var(--danger);
    border-radius: 0.6rem;
    background: var(--danger-wash);
    color: var(--danger);
    font-size: 0.72rem;
    overflow-wrap: anywhere;
  }
  .focus-editor-error {
    margin: 0 1.2rem 0.9rem;
  }
  .focus-editor-conflict {
    margin-top: 0.65rem;
    border-color: var(--warning);
    background: color-mix(in srgb, var(--warning) 9%, var(--raised));
    color: var(--ink);
  }
  .focus-editor-success {
    margin: 0 1.2rem 0.9rem;
    border-color: color-mix(in srgb, var(--positive) 42%, var(--line));
    background: color-mix(in srgb, var(--positive) 11%, var(--raised));
    color: var(--ink);
  }
  .focus-processing {
    margin: 0;
    padding: 0.75rem 1.2rem;
    border-bottom: 1px solid var(--line);
    background: var(--accent-wash);
    color: var(--muted);
    font-size: 0.75rem;
  }
  .focus-processing.terminal {
    background: color-mix(in srgb, var(--warning) 10%, var(--raised));
  }
  .focus-split-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 0.5rem 0.75rem;
    padding: 0.55rem 1.2rem;
    border-top: 1px solid var(--line);
  }
  .focus-split-actions.proposed {
    padding-block: 0.85rem;
    background: color-mix(in srgb, var(--accent-wash) 28%, var(--paper));
  }
  .focus-split-actions > div:first-child {
    min-width: 0;
  }
  .focus-split-actions strong {
    color: var(--ink);
    font-size: 0.8rem;
  }
  .focus-split-actions p {
    max-width: 42rem;
    margin: 0;
    color: var(--muted);
    font-size: 0.72rem;
  }
  .focus-split-actions.proposed p {
    margin-top: 0.18rem;
  }
  .focus-split-actions .focus-inline-actions {
    margin-top: 0;
  }
  .focus-split-editor {
    border-bottom: 1px solid var(--line);
  }
  .focus-audio {
    width: 100%;
  }
  .focus-evidence-summary {
    margin: 0;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .focus-description,
  .focus-captured-note,
  .focus-barcode {
    margin: 0;
    padding: 0.85rem 1.2rem;
    border-top: 1px solid var(--line);
    color: var(--muted);
  }
  .focus-description {
    font-size: 0.8rem;
  }
  .focus-description p {
    margin: 0.35rem 0 0;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
  .focus-description-trigger {
    display: grid;
    gap: 0.35rem;
  }
  .focus-description-trigger strong {
    color: var(--ink);
    font-size: 0.72rem;
  }
  .focus-description-trigger span {
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
  .focus-description label {
    color: var(--ink);
    font-size: 0.72rem;
  }
  .focus-description-input {
    min-height: 7rem;
    resize: vertical;
    margin-top: 0.45rem;
  }
  .focus-description small,
  .focus-captured-note small {
    display: block;
    margin-top: 0.4rem;
    color: var(--muted);
    font-size: 0.68rem;
  }
  .focus-metadata {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
    padding: 0.75rem 1.2rem;
    border-top: 1px solid var(--line);
    background: color-mix(in srgb, var(--raised) 70%, var(--canvas));
    color: var(--muted);
    font-size: 0.66rem;
  }
  .focus-metadata span,
  .focus-placement-trigger,
  .focus-metadata-trigger {
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
    padding: 0.25rem 0.45rem;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: var(--raised);
  }
  .focus-placement-trigger,
  .focus-metadata-trigger {
    color: var(--muted);
    font: inherit;
    cursor: pointer;
  }
  .focus-metadata strong,
  .focus-placement-trigger strong,
  .focus-metadata-trigger strong {
    color: var(--ink);
    font-size: 0.62rem;
  }
  .focus-placement-editor {
    display: grid;
    gap: 0.7rem;
    padding: 0.9rem 1.2rem 1rem;
    border-top: 1px solid var(--line);
    background: color-mix(in srgb, var(--accent-wash) 28%, var(--paper));
  }
  .focus-placement-editor > div > strong {
    color: var(--ink);
    font-size: 0.8rem;
  }
  .focus-placement-editor > div > p {
    margin: 0.25rem 0 0;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .focus-placement-editor .field {
    display: grid;
    gap: 0.3rem;
    max-width: 30rem;
    color: var(--muted);
    font-size: 0.68rem;
    font-weight: 700;
  }
  .focus-placement-editor .field small {
    font-weight: 400;
  }
  .focus-create-place {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 0.6rem;
    padding: 0.7rem;
    border: 1px solid var(--line);
    border-radius: 0.65rem;
    background: var(--raised);
  }
  .focus-create-place .focus-inline-actions {
    grid-column: 1 / -1;
    margin-top: 0;
  }
  .focus-metadata-editor {
    display: grid;
    gap: 0.7rem;
    padding: 0.9rem 1.2rem 1rem;
    border-top: 1px solid var(--line);
    background: color-mix(in srgb, var(--accent-wash) 24%, var(--paper));
  }
  .focus-metadata-editor > div > strong {
    color: var(--ink);
    font-size: 0.8rem;
  }
  .focus-metadata-editor > div > p {
    margin: 0.25rem 0 0;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .focus-tag-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .focus-tag-chip {
    display: inline-flex;
    min-width: 0;
    align-items: center;
    gap: 0.18rem;
    max-width: 100%;
    padding: 0.26rem 0.32rem 0.26rem 0.55rem;
    border: 1px solid color-mix(in srgb, var(--accent) 42%, var(--line));
    border-radius: 999px;
    background: var(--accent-wash);
    color: var(--accent-ink);
    font-size: 0.72rem;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .focus-tag-chip button {
    display: grid;
    width: 1.25rem;
    height: 1.25rem;
    place-items: center;
    padding: 0;
    border: 0;
    border-radius: 999px;
    background: transparent;
    color: inherit;
    cursor: pointer;
  }
  .focus-tag-chip button:hover {
    background: color-mix(in srgb, var(--accent) 18%, transparent);
  }
  .focus-tag-chip button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  .focus-tag-add {
    display: grid;
    grid-template-columns: minmax(8rem, 1fr) auto auto;
    align-items: end;
    gap: 0.45rem;
    max-width: 36rem;
  }
  .focus-tag-add label {
    grid-column: 1 / -1;
    color: var(--muted);
    font-size: 0.68rem;
    font-weight: 700;
  }
  .focus-metadata-feedback {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.45rem;
    margin: 0;
    padding: 0.65rem 0.75rem;
    border: 1px solid var(--danger);
    border-radius: 0.6rem;
    background: var(--danger-wash);
    color: var(--danger);
    font-size: 0.72rem;
    overflow-wrap: anywhere;
  }
  .focus-property-fields {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.65rem;
  }
  .focus-property-fields .field {
    display: grid;
    gap: 0.32rem;
    min-width: 0;
    color: var(--muted);
    font-size: 0.68rem;
    font-weight: 700;
  }
  .focus-property-fields .field small {
    font-weight: 400;
  }
  .focus-property-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.35rem;
  }
  .focus-captured-note {
    font-size: 0.8rem;
  }
  .focus-captured-note strong,
  .focus-barcode strong {
    color: var(--ink);
    font-size: 0.72rem;
  }
  .focus-captured-note p {
    margin: 0.35rem 0 0;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }
  .focus-barcode {
    font-size: 0.74rem;
    overflow-wrap: anywhere;
  }
  .focus-context {
    display: grid;
    gap: 0.4rem;
    padding: 0.85rem 1.2rem;
    border-top: 1px solid var(--line);
  }
  .focus-context label {
    color: var(--ink);
    font-size: 0.8rem;
    font-weight: 720;
  }
  .focus-context label small,
  .focus-context p {
    color: var(--muted);
    font-weight: 400;
  }
  .focus-context p {
    margin: 0;
    font-size: 0.68rem;
  }
  .focus-context .textarea {
    min-height: 4.6rem;
    resize: vertical;
  }
  .focus-voice {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 0.7rem 1rem;
    align-items: center;
    padding: 0.85rem 1.2rem 1rem;
    border-top: 1px solid var(--line);
  }
  .focus-voice strong {
    color: var(--ink);
    font-size: 0.8rem;
  }
  .focus-voice strong small,
  .focus-voice p {
    color: var(--muted);
    font-weight: 400;
  }
  .focus-voice p {
    margin: 0.2rem 0 0;
    font-size: 0.68rem;
  }
  .focus-voice-draft {
    display: flex;
    grid-column: 1 / -1;
    align-items: center;
    gap: 0.5rem;
    min-width: 0;
  }
  .focus-voice-draft audio {
    width: min(100%, 18rem);
    height: 2rem;
  }
  .focus-voice-draft span {
    color: var(--muted);
    font-size: 0.68rem;
  }
  .focus-voice-error {
    grid-column: 1 / -1;
    margin: 0;
    padding: 0.55rem 0.65rem;
    border: 1px solid var(--warning);
    border-radius: 0.5rem;
    background: color-mix(in srgb, var(--warning) 9%, var(--raised));
    color: var(--ink) !important;
  }
  .deferred-review {
    display: grid;
    gap: 0.55rem;
    max-width: 64rem;
  }
  .deferred-progress {
    margin: 0;
    color: var(--muted);
    font-size: 0.75rem;
    font-weight: 700;
  }
  .correction-scope {
    margin-bottom: 0.85rem;
  }
  .correction-list {
    display: grid;
    gap: 0.85rem;
    max-width: 72rem;
  }
  .record-list {
    display: grid;
    gap: 0.85rem;
  }
  .record-list-more {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 0.8rem;
    margin: 0;
    padding: 0.6rem 0 1rem;
    text-align: center;
  }
  @media (max-width: 820px) {
    .review-toolbar {
      flex-wrap: wrap;
    }
    .review-toolbar > .meta {
      width: 100%;
      margin: 0;
    }
    .bulk-bar {
      flex-wrap: wrap;
    }
    .focus-slide-heading {
      align-items: stretch;
      flex-direction: column;
    }
    .focus-review {
      width: calc(100% + 2.2rem);
      margin: -1.8rem 0 -4rem -1.1rem;
    }
    :global(.focus-viewport-content) .focus-review {
      width: 100%;
      margin: 0;
    }
    .focus-create-place,
    .focus-property-fields {
      grid-template-columns: 1fr;
    }
  }
  @media (max-width: 760px) {
    .focus-metadata,
    .focus-tag-add,
    .focus-property-actions {
      align-items: stretch;
    }
  }
  @media (max-width: 680px) {
    .bulk-bar {
      top: 4.65rem;
    }
  }
  @media (max-width: 560px) {
    .compact-select {
      width: calc(50% - 0.3rem);
    }
    .review-toolbar > span:not(.meta) {
      display: none;
    }
    .bulk-bar strong {
      width: 100%;
    }
    .deferred-focus-entry {
      align-items: stretch;
      flex-direction: column;
    }
    .focus-review {
      width: auto;
      margin: -1.4rem -0.9rem -4rem;
    }
    :global(.focus-viewport-content) .focus-review {
      margin: 0;
    }
    .focus-slide-heading,
    .focus-media,
    .focus-description,
    .focus-metadata,
    .focus-metadata-editor,
    .focus-placement-editor,
    .focus-context,
    .focus-voice,
    .focus-evidence-notes {
      padding-right: 0.85rem;
      padding-left: 0.85rem;
    }
    .focus-editor-error {
      margin-right: 0.85rem;
      margin-left: 0.85rem;
    }
    .focus-tag-add {
      grid-template-columns: 1fr 1fr;
    }
    .focus-tag-add label {
      grid-column: 1 / -1;
    }
    .focus-tag-add .input {
      grid-column: 1 / -1;
    }
    .focus-voice {
      grid-template-columns: 1fr;
    }
    .focus-voice-draft {
      flex-wrap: wrap;
    }
    .focus-captured-note,
    .focus-barcode,
    .focus-processing {
      padding-right: 0.85rem;
      padding-left: 0.85rem;
    }
  }
</style>
