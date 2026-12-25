<script lang="ts">
  import { recordTitle } from "$lib/recordTitle";
  import { goto } from "$app/navigation";
  import { resolve } from "$app/paths";
  import { page } from "$app/stores";
  import Archive from "@lucide/svelte/icons/archive";
  import Camera from "@lucide/svelte/icons/camera";
  import Coins from "@lucide/svelte/icons/coins";
  import Download from "@lucide/svelte/icons/download";
  import FileText from "@lucide/svelte/icons/file-text";
  import FolderInput from "@lucide/svelte/icons/folder-input";
  import Focus from "@lucide/svelte/icons/focus";
  import Grid2X2 from "@lucide/svelte/icons/grid-2-x-2";
  import ImageIcon from "@lucide/svelte/icons/image";
  import List from "@lucide/svelte/icons/list";
  import Pencil from "@lucide/svelte/icons/pencil";
  import LoaderCircle from "@lucide/svelte/icons/loader-circle";
  import Plus from "@lucide/svelte/icons/plus";
  import ScanLine from "@lucide/svelte/icons/scan-line";
  import Search from "@lucide/svelte/icons/search";
  import Sparkles from "@lucide/svelte/icons/sparkles";
  import SlidersHorizontal from "@lucide/svelte/icons/sliders-horizontal";
  import SquareCheck from "@lucide/svelte/icons/square-check";
  import Trash2 from "@lucide/svelte/icons/trash-2";
  import Wrench from "@lucide/svelte/icons/wrench";
  import X from "@lucide/svelte/icons/x";
  import { onDestroy, onMount, tick } from "svelte";
  import { get } from "svelte/store";
  import { SvelteSet } from "svelte/reactivity";
  import type { Snapshot } from "./$types";
  import { authState } from "$lib/stores/auth";
  import { appendPage } from "$lib/api/paging";
  import { api, ApiError } from "$lib/api/client";
  import { PROVIDER_CALL_TIMEOUT_MS } from "$lib/api/timeouts";
  import { referenceData } from "$lib/api/referenceData";
  import type {
    AttributeDefinition,
    CatalogueResponse,
    CatalogueResult,
    Category,
    Collection,
    LocationTree,
    NodeKind,
  } from "$lib/api/types";
  import {
    activeSemanticSources,
    buildCatalogueSearchParams,
    catalogueSearchUrl,
    matchesWords,
    resolveCatalogueSearchScope,
    resolveCatalogueSearchPreferences,
    resolveCategoryState,
    type CatalogueCategoryState,
    type CatalogueSearchMode,
    type CatalogueSearchScope,
  } from "$lib/catalogueSearch";
  import {
    locationFilterOptions,
    parsePropertyFilters,
    propertyFilterValues,
    type PropertyFilterDraft,
  } from "$lib/catalogueFilters";
  import CataloguePropertyFilters from "$lib/components/catalogue/CataloguePropertyFilters.svelte";
  import CatalogueValueInput from "$lib/components/catalogue/CatalogueValueInput.svelte";
  import CatalogueResultCard from "$lib/components/catalogue/CatalogueResultCard.svelte";
  import PlaceTreeSidebar from "$lib/components/catalogue/PlaceTreeSidebar.svelte";
  import BulkEditDialog, {
    type BulkEditRecord,
  } from "$lib/components/catalogue/BulkEditDialog.svelte";
  import RecordDeleteDialog from "$lib/components/catalogue/RecordDeleteDialog.svelte";
  import RecordMoveDialog from "$lib/components/catalogue/RecordMoveDialog.svelte";
  import ScanDialog from "$lib/components/ScanDialog.svelte";
  import { findLabelled, isIsbn13, isLabelPayload, type Scan } from "$lib/scan";
  import RecordsCsvDialog from "$lib/components/catalogue/RecordsCsvDialog.svelte";
  import LendDialog from "$lib/components/catalogue/LendDialog.svelte";
  import BuildDialog from "$lib/components/parts/BuildDialog.svelte";
  import { pickedRecord, type PickedRecord } from "$lib/parts";
  import RecordRowMenu from "$lib/components/catalogue/RecordRowMenu.svelte";
  import SavedViews from "$lib/components/catalogue/SavedViews.svelte";
  import {
    savedViewParams,
    savedViewQuery,
    type SavedView,
  } from "$lib/savedViews";
  import {
    BULK_LIMIT,
    bulkErrorMessage,
    maybeSaved,
    undoBulkEdit,
    type BulkOutcome,
    type BulkUndo,
  } from "$lib/bulkEdit";
  import { canLend } from "$lib/loans";
  import {
    batchErrorMessage,
    deleteRecords,
    innermostFirst,
    moveErrorMessage,
    moveRecord,
    moveRecords,
    placePath,
    restoreRecords,
    returnRecords,
    topmostRecords,
    type MovableRecord,
    type RecordOutcome,
  } from "$lib/recordMoves";
  import PageHeader from "$lib/components/PageHeader.svelte";
  import { dismissToast, notify } from "$lib/stores/toasts";
  import { valueScope, valuesPath } from "$lib/values";
  import Rich from "$lib/components/Rich.svelte";
  import { rich, t } from "$lib/i18n";
  import { categoryName, kindName } from "$lib/i18n/builtInNames";

  let query = $state("");
  let view: "list" | "grid" = $state("list");
  let results: CatalogueResult[] = $state([]);
  let hasMore = $state(false);
  let loading = $state(true);
  let loadingMore = $state(false);
  let filtersOpen = $state(false);
  let kind = $state("");
  let recordState = $state("");
  let locationId = $state("");
  let collectionId = $state("");
  let categoryId = $state("");
  let categoryState = $state<CatalogueCategoryState | "">("");
  let material = $state("");
  let colour = $state("");
  let condition = $state("");
  let tag = $state("");
  let propertyDrafts: PropertyFilterDraft[] = $state([]);
  let definitions: AttributeDefinition[] = $state([]);
  let definitionsLoading = $state(true);
  // Set while the CSV dialog is open, to the search it was opened for.
  let csvParams = $state.raw<URLSearchParams | null>(null);
  let definitionsError = $state("");
  let filterLinkError = $state("");
  let searchError = $state("");
  let definitionsGeneration = 0;
  const propertyFilters = $derived(
    propertyFilterValues(propertyDrafts, definitions),
  );
  let looseOnly = $state(false);
  let includeArchived = $state(false);
  let scope = $state<CatalogueSearchScope>("items");
  let nodeKinds: NodeKind[] = $state([]);
  let locations: LocationTree["nodes"] = $state([]);
  let locationRoots: string[] = $state([]);
  let locationsLoading = $state(true);
  let placeTreeCollapsed = $state(false);
  let rowMenu = $state<{
    x: number;
    y: number;
    result: CatalogueResult;
  } | null>(null);
  let moveTargets = $state<MovableRecord[] | null>(null);
  let moveReturnFocus = $state.raw<HTMLElement | null>(null);
  let deleteTargets = $state<MovableRecord[] | null>(null);
  type LendTargets = { id: string; title: string; lentTo: string | null }[];
  let lendTargets = $state.raw<LendTargets | null>(null);
  let lendReturnFocus = $state.raw<HTMLElement | null>(null);
  let editTargets = $state.raw<BulkEditRecord[] | null>(null);
  let buildParts = $state.raw<PickedRecord[] | null>(null);
  let buildReturnFocus = $state.raw<HTMLElement | null>(null);
  let editReturnFocus = $state.raw<HTMLElement | null>(null);
  let resultList = $state<HTMLElement>();
  let deleteReturnFocus = $state.raw<HTMLElement | null>(null);
  let deleteBusy = $state(false);
  let deleteError = $state("");
  // Selected rows by ID. Shift-click extends from the anchor, the row last
  // ticked on its own; "Select" turns selecting on for touch screens.
  const selected = new SvelteSet<string>();
  let selectMode = $state(false);
  let selectionAnchor: string | null = null;
  const selecting = $derived(selectMode || selected.size > 0);
  const tooManySelected = $derived(selected.size > BULK_LIMIT);
  let selectingAll = $state(false);
  // The live Undo toast for each record, so a newer move replaces an older
  // Undo that would otherwise send the record to a stale place.
  const moveUndoToasts: Record<string, string> = {};
  const placeTreeKey = "pandary-catalogue-place-tree";
  let collections: Collection[] = $state([]);
  let collectionCapability: "loading" | "available" | "unavailable" =
    $state("loading");
  let collectionCapabilityMessage = $state("");
  // What is left of a search after an outage took its collection filter away.
  // Nobody asked for it, so it closes the view and is not offered as one until
  // the person changes it.
  let strippedSearch = $state("");
  let categories: Category[] = $state([]);
  let savedViews = $state.raw<SavedView[]>([]);
  const locationOptions = $derived(locationFilterOptions(locations));
  const effectiveIncludeArchived = $derived(
    includeArchived || recordState === "archived",
  );

  let searchInput: HTMLInputElement | undefined = $state();
  let searchGeneration = 0;
  let disposed = false;
  let collectionLoad: Promise<void> | undefined;

  onDestroy(() => {
    disposed = true;
    searchGeneration += 1;
    definitionsGeneration += 1;
  });
  let searchMode: CatalogueSearchMode = $state("lexical");
  let includeDescriptionSource = $state(true);
  let includePhotoSource = $state(true);
  let appliedMode: CatalogueResponse["applied_mode"] = $state("lexical");
  let semanticState: CatalogueResponse["semantic_state"] =
    $state("not_requested");
  let semanticDetail: string | null = $state(null);
  let imageMode = $state(false);
  let scanning = $state(false);
  // Only a Words search or plain filters have an end to select up to; matches
  // by meaning are a ranking of everything.
  const canLoadAll = $derived(
    hasMore &&
      !imageMode &&
      results.length < BULK_LIMIT &&
      (searchMode === "lexical" || !query.trim()),
  );
  // Words also finds titles that merely resemble them, "Ladder" for "lamp".
  // Nobody means those by "all matches"; they can still be ticked by hand.
  const selectable = $derived(
    query.trim() && !imageMode
      ? results.filter((result) => matchesWords(result, query))
      : results,
  );
  const similarOnly = $derived(results.length - selectable.length);
  const allSelected = $derived(
    results.length > 0 && selectable.every((result) => selected.has(result.id)),
  );
  // The address of a search whose loaded rows Back restored. While the
  // filters still produce it, automatic searches re-read those rows in place
  // instead of starting again from page one.
  let restoredLocation: string | null = null;
  let imageName = $state("");
  let imageQuery: { base64_data: string; media_type: string } | null =
    $state(null);
  let imageReadGeneration = 0;
  let imageSearching = $state(false);
  let imageInput: HTMLInputElement | undefined = $state();

  const specialScopeDescription = $derived(
    scope === "photos"
      ? t("Photo records only")
      : scope === "notes"
        ? t("Records with captured notes only")
        : null,
  );

  const activeFilterCount = $derived(
    [
      kind,
      recordState,
      locationId,
      collectionId,
      categoryId,
      categoryState,
      material,
      colour,
      condition,
      tag.trim(),
    ].filter(Boolean).length +
      Number(looseOnly) +
      Number(includeArchived && recordState !== "archived") +
      propertyFilters.length,
  );

  /** Takes every filter from an address: this page's own, or a saved view's. */
  function readSearch(params: URLSearchParams): void {
    filterLinkError = "";
    propertyDrafts = [];
    query = params.get("q") ?? "";
    kind = params.get("kind") ?? "";
    recordState = params.get("state") ?? "";
    locationId = params.get("location_id") ?? "";
    material = params.get("material") ?? "";
    colour = params.get("colour") ?? "";
    condition = params.get("condition") ?? "";
    tag = params.get("tag") ?? "";
    includeArchived = params.get("include_archived") === "true";
    try {
      propertyDrafts = parsePropertyFilters(params.get("property_filters"));
    } catch {
      filterLinkError = t(
        "This link contains invalid property filters. Clear filters to start a new search.",
      );
      filtersOpen = true;
    }
    collectionId = params.get("collection_id") ?? "";
    strippedSearch = "";
    chooseCategory(
      params.get("category_state") ?? params.get("category_id") ?? "",
    );
    looseOnly =
      params.get("loose") === "1" || params.get("loose_only") === "true";
    scope = resolveCatalogueSearchScope(params.get("scope"));
    const preferences = resolveCatalogueSearchPreferences(
      params.get("search_mode"),
      localStorage.getItem("pandary-catalogue-search-mode"),
      params.getAll("semantic_sources"),
      localStorage.getItem("pandary-catalogue-semantic-sources"),
    );
    searchMode = preferences.mode;
    includeDescriptionSource = preferences.sources.includes("description");
    includePhotoSource = preferences.sources.includes("image");
  }

  const collectionsReady = $derived.by(
    () => collectionCapability === "available",
  );

  let viewAttempts = 0;
  const searchBesidesCollection = () =>
    JSON.stringify({ ...currentSearch, collection_id: undefined });

  $effect(() => {
    if (
      strippedSearch &&
      (collectionId || searchBesidesCollection() !== strippedSearch)
    )
      strippedSearch = "";
  });

  /** Opens a view exactly as it was saved, or answers false and leaves it. */
  async function openView(saved: SavedView | null): Promise<boolean> {
    const attempt = ++viewAttempts;
    // Without the collections, their filter would silently fall away.
    if (saved?.query.collection_id && !collectionsReady) {
      const before = searchBesidesCollection();
      if (collectionCapability === "unavailable")
        collectionLoad = loadCollections();
      await collectionLoad;
      // Another view was opened or a filter changed in the meantime.
      if (
        disposed ||
        attempt !== viewAttempts ||
        before !== searchBesidesCollection()
      )
        return false;
      if (!collectionsReady) {
        notify(
          t(
            "“{name}” filters by a collection, and the collections could not be loaded. Try again in a moment.",
            { name: saved.name },
          ),
          "warning",
        );
        return false;
      }
    }
    imageMode = false;
    if (saved) readSearch(savedViewParams(saved.query));
    else {
      query = "";
      scope = "items";
      clearFilters();
    }
    return true;
  }

  /** What saving this search would store, its collection included. */
  const currentSearch = $derived.by(() => {
    const params = searchParams();
    if (collectionId) params.set("collection_id", collectionId);
    return savedViewQuery(params);
  });

  async function loadViews(): Promise<void> {
    try {
      const response = await api<{ views: SavedView[] }>("/catalogue/views");
      // Older servers and fixtures may not know views yet.
      if (!disposed) savedViews = response.views ?? [];
    } catch {
      if (!disposed) notify(t("Could not load your saved views."), "warning");
    }
  }

  onMount(() => {
    readSearch($page.url.searchParams);
    view =
      localStorage.getItem("pandary-catalogue-view") === "grid"
        ? "grid"
        : "list";
    try {
      placeTreeCollapsed = localStorage.getItem(placeTreeKey) === "collapsed";
    } catch {
      placeTreeCollapsed = false;
    }
    const focusTimer =
      $page.url.searchParams.get("focus") === "1"
        ? window.setTimeout(() => searchInput?.focus(), 0)
        : undefined;
    void Promise.all([
      referenceData<NodeKind[]>("/nodes/kinds").then((value) => {
        if (!disposed) nodeKinds = value;
      }),
      loadPlaceTree(),
      referenceData<Category[]>(
        "/metadata/categories?include_legacy=false",
      ).then((value) => {
        if (!disposed) categories = value;
      }),
    ]).catch(() => undefined);
    collectionLoad = loadCollections();
    void loadDefinitions();
    void loadViews();
    window.addEventListener("keydown", selectionKeys);
    return () => {
      if (focusTimer !== undefined) window.clearTimeout(focusTimer);
      window.removeEventListener("keydown", selectionKeys);
    };
  });

  /** Esc clears, Ctrl/⌘+A selects every loaded row, Delete offers Trash. */
  function selectionKeys(event: KeyboardEvent): void {
    if (
      moveTargets ||
      deleteTargets ||
      editTargets ||
      rowMenu ||
      event.defaultPrevented
    )
      return;
    const target = event.target as HTMLElement | null;
    if (
      target?.closest(
        'input:not([type="checkbox"]):not([type="radio"]), textarea, select, [contenteditable="true"], [role="dialog"], [role="menu"]',
      )
    )
      return;
    if (event.key === "Escape" && selecting) {
      event.preventDefault();
      clearSelection();
    } else if (
      (event.ctrlKey || event.metaKey) &&
      !event.altKey &&
      !event.shiftKey &&
      event.key.toLowerCase() === "a" &&
      results.length
    ) {
      event.preventDefault();
      void selectAll();
    } else if (event.key === "Delete" && selected.size && !tooManySelected) {
      event.preventDefault();
      openDelete(selectedRecords(), null);
    }
  }

  async function loadCollections(): Promise<void> {
    // A later refresh of the counts must not look like a new search, and must
    // not take the filter away when it fails.
    const refreshing = collectionCapability === "available";
    if (!refreshing) collectionCapability = "loading";
    collectionCapabilityMessage = "";
    try {
      const response = await api<Collection[]>("/collections");
      if (disposed) return;
      collections = response;
      collectionCapability = "available";
    } catch (error) {
      if (disposed || refreshing) return;
      collections = [];
      if (collectionId) strippedSearch = searchBesidesCollection();
      collectionId = "";
      collectionCapability = "unavailable";
      collectionCapabilityMessage =
        error instanceof ApiError && error.status === 404
          ? t(
              "Collections unavailable — server upgrade required. The collection filter was cleared; catalogue search still works.",
            )
          : t(
              "Collections unavailable. The collection filter was cleared; catalogue search still works.",
            );
    }
  }

  async function loadDefinitions(fresh = false): Promise<void> {
    const generation = ++definitionsGeneration;
    // Loading them again for the edit form must not start a new search.
    if (!fresh) definitionsLoading = true;
    definitionsError = "";
    try {
      const value = await referenceData<AttributeDefinition[]>(
        "/metadata/attribute-definitions",
        { fresh },
      );
      if (!disposed && generation === definitionsGeneration)
        definitions = value;
    } catch {
      if (!fresh && !disposed && generation === definitionsGeneration)
        definitionsError = t(
          "Property filters unavailable. Could not load metadata settings.",
        );
    } finally {
      if (!disposed && generation === definitionsGeneration)
        definitionsLoading = false;
    }
  }

  // A string, so that reloaded but equal filters do not start a new search.
  const searchSignature = $derived(
    `${query}|${searchMode}|${includeDescriptionSource}|${includePhotoSource}|${kind}|${recordState}|${locationId}|${collectionId}|${collectionCapability}|${categoryId}|${categoryState}|${material}|${colour}|${condition}|${tag}|${JSON.stringify(propertyFilters)}|${looseOnly}|${includeArchived}|${scope}|${imageMode}|${filterLinkError}|${definitionsLoading}|${definitionsError}`,
  );
  $effect(() => {
    void searchSignature;
    const currentImage = imageQuery;
    const generation = ++searchGeneration;
    imageSearching = false;
    loadingMore = false;
    if (
      filterLinkError ||
      (propertyDrafts.length && (definitionsLoading || definitionsError))
    ) {
      loading = definitionsLoading && !filterLinkError;
      return;
    }
    loading = true;
    if (imageMode && !currentImage) return;
    const timer = window.setTimeout(
      () =>
        void (imageMode
          ? runImageSearch(generation)
          : runSearch(false, generation)),
      280,
    );
    return () => window.clearTimeout(timer);
  });

  // Keep the uploaded query in memory only for as long as Photo search is active.
  $effect(() => {
    if (!imageMode) {
      imageQuery = null;
      imageName = "";
      imageReadGeneration += 1;
    }
  });

  /** Focus over these results: one large photo and its record at a time. */
  const focusHref = $derived.by(() => {
    const params = searchParams(0);
    params.delete("offset");
    params.delete("limit");
    const focus = new URLSearchParams({
      focus: "1",
      focus_source: "find",
      find: params.toString(),
    });
    return resolve(`/review?${focus}`);
  });

  function setView(next: "list" | "grid"): void {
    view = next;
    localStorage.setItem("pandary-catalogue-view", next);
  }

  function setSearchMode(next: typeof searchMode): void {
    imageMode = false;
    searchMode = next;
    localStorage.setItem("pandary-catalogue-search-mode", next);
  }

  /** How to open what a label is on, or in words why that is not possible. */
  async function openLabelled(code: string): Promise<string | (() => void)> {
    const found = await findLabelled(code);
    if ("problem" in found) return found.problem;
    return () => {
      scanning = false;
      void goto(resolve("/catalogue/[id]", { id: found.nodeId }));
    };
  }

  async function scanned(scan: Scan): Promise<string | (() => void)> {
    if (scan.kind === "label") return openLabelled(scan.code);
    if (scan.kind === "other")
      return t("That is neither a Pandary label nor a barcode.");
    return () => {
      // A leftover filter, or a search by meaning, would hide the match.
      clearFilters();
      imageMode = false;
      scope = "items";
      if (searchMode === "semantic") searchMode = "lexical";
      query = scan.digits;
      scanning = false;
    };
  }

  /** A hand-held scanner types the label into the search box, then Enter. */
  async function searchKeydown(event: KeyboardEvent): Promise<void> {
    const typed = query.trim();
    if (event.key !== "Enter" || !isLabelPayload(typed)) return;
    event.preventDefault();
    const answer = await openLabelled(typed);
    // Leaving, or typing something else, means it is no longer wanted.
    if (disposed || query.trim() !== typed) return;
    if (typeof answer === "string") notify(answer, "warning");
    else answer();
  }

  // An ISBN that nothing has: most likely a book to add. Only an answered
  // search that covers books and matches exact text can tell.
  const newIsbn = $derived.by(() => {
    if (activeFilterCount || imageMode || searchError || filterLinkError)
      return "";
    if (searchMode === "semantic") return "";
    if (scope !== "items" && scope !== "everything") return "";
    return isIsbn13(query.trim()) ? query.trim() : "";
  });

  function toggleSemanticSource(source: "description" | "image"): void {
    const nextDescription =
      source === "description"
        ? !includeDescriptionSource
        : includeDescriptionSource;
    const nextPhoto =
      source === "image" ? !includePhotoSource : includePhotoSource;
    if (!nextDescription && !nextPhoto) {
      notify(t("Keep at least one semantic source selected."), "warning");
      return;
    }
    includeDescriptionSource = nextDescription;
    includePhotoSource = nextPhoto;
    localStorage.setItem(
      "pandary-catalogue-semantic-sources",
      activeSemanticSources(includeDescriptionSource, includePhotoSource).join(
        ",",
      ),
    );
  }

  type CatalogueReturnState = {
    scope: string;
    location: string;
    results: CatalogueResult[];
    hasMore: boolean;
    appliedMode: CatalogueResponse["applied_mode"];
    semanticState: CatalogueResponse["semantic_state"];
    semanticDetail: string | null;
    scrollY: number;
  };

  // Deliberately broader than the live session identity: Find's history snapshot
  // may be restored across a fresh sign-in of the same account and workspace.
  function snapshotScope(): string {
    const state = get(authState);
    return state.status === "authenticated"
      ? `${state.session.account_id}:${state.session.workspace_id}`
      : "";
  }

  // SvelteKit keeps this per history entry, so Back (and the record page's
  // Find link, which goes back when it can) returns to the rows already
  // loaded, while a fresh visit starts anew. On wide screens AppShell puts
  // the scrolling column back once these rows are in place; on narrow ones
  // the window scrolls, and the router's own restore ran before the rows
  // came back, so it is repeated here.
  export const snapshot: Snapshot<CatalogueReturnState | null> = {
    capture: () => {
      // Rows that Back restored are complete even while their refresh is under way.
      const refreshing = loading && restoredLocation === window.location.search;
      if (
        imageMode ||
        (loading && !refreshing) ||
        searchError ||
        results.length === 0
      )
        return null;
      return {
        scope: snapshotScope(),
        location: window.location.search,
        results: $state.snapshot(results),
        hasMore,
        appliedMode,
        semanticState,
        semanticDetail,
        scrollY: window.scrollY,
      };
    },
    restore: (value) => {
      if (
        !value ||
        value.scope !== snapshotScope() ||
        value.location !== window.location.search
      )
        return;
      results = value.results;
      hasMore = value.hasMore;
      appliedMode = value.appliedMode;
      semanticState = value.semanticState;
      semanticDetail = value.semanticDetail;
      restoredLocation = value.location;
      if (value.scrollY > 0)
        void tick().then(() =>
          requestAnimationFrame(() =>
            window.scrollTo({ top: value.scrollY, behavior: "instant" }),
          ),
        );
    },
  };

  function searchParams(offset = 0): URLSearchParams {
    return buildCatalogueSearchParams({
      offset,
      mode: searchMode,
      sources: activeSemanticSources(
        includeDescriptionSource,
        includePhotoSource,
      ),
      query,
      kind,
      recordState,
      locationId,
      collectionId: collectionCapability === "available" ? collectionId : "",
      categoryId,
      categoryState,
      material,
      colour,
      condition,
      looseOnly,
      includeArchived,
      scope,
      propertyFilters,
      tag,
    });
  }

  async function runSearch(
    append: boolean,
    expectedGeneration?: number,
    keepLoaded = false,
    atLeast = 0,
  ): Promise<void> {
    if (disposed || (append && (loading || loadingMore || imageMode))) return;
    const generation = expectedGeneration ?? ++searchGeneration;
    if (generation !== searchGeneration) return;

    if (append) loadingMore = true;
    else loading = true;
    try {
      await collectionLoad;
      if (disposed || generation !== searchGeneration) return;
      searchError = "";
      if (!append && restoredLocation !== null) {
        const restored =
          catalogueSearchUrl(new URL(window.location.href), searchParams())
            .search === restoredLocation;
        if (!restored) restoredLocation = null;
        else if (results.length > 200) {
          // Past one request's limit, keep the restored rows as they were
          // rather than cut the list short.
          loading = false;
          return;
        } else keepLoaded = true;
      }
      const offset = append ? results.length : 0;
      const params = searchParams(offset);
      // A refresh after a move re-reads every row already loaded, so the
      // list does not fall back to its first page.
      if (keepLoaded && results.length > Number(params.get("limit") ?? 0))
        params.set("limit", String(Math.min(200, results.length)));
      if (atLeast) params.set("limit", String(atLeast));
      const loaded = keepLoaded ? results.length : 0;
      let response = await api<CatalogueResponse>(`/catalogue?${params}`);
      if (generation !== searchGeneration) return;
      let rows = response.results;
      // Counted apart from the rows: when the order shifts between two pages,
      // one of them repeats rows that are already here. "Load more" reads on
      // past a page that holds nothing else.
      let read = rows.length;
      const known = new Set(append ? results.map((row) => row.id) : []);
      while (
        response.has_more &&
        (read < loaded || (append && rows.every((row) => known.has(row.id))))
      ) {
        const next = searchParams(offset + read);
        if (read < loaded)
          next.set("limit", String(Math.min(200, loaded - read)));
        response = await api<CatalogueResponse>(`/catalogue?${next}`);
        if (generation !== searchGeneration) return;
        if (!response.results.length) break;
        read += response.results.length;
        rows = appendPage(rows, response.results, (row) => row.id);
      }
      results = append ? appendPage(results, rows, (row) => row.id) : rows;
      if (!append) pruneSelection();
      hasMore = response.has_more;
      appliedMode = response.applied_mode;
      semanticState = response.semantic_state;
      semanticDetail = response.semantic_detail;
      if (!append) {
        const url = catalogueSearchUrl(
          new URL(window.location.href),
          searchParams(),
        );
        history.replaceState(history.state, "", url);
      }
    } catch (error) {
      if (generation === searchGeneration) {
        searchError =
          error instanceof Error ? error.message : t("Search failed");
        notify(searchError, "danger");
      }
    } finally {
      if (generation === searchGeneration) {
        loading = false;
        loadingMore = false;
      }
    }
  }

  async function imageData(file: File): Promise<string> {
    return await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const value = typeof reader.result === "string" ? reader.result : "";
        resolve(value.includes(",") ? value.slice(value.indexOf(",") + 1) : "");
      };
      reader.onerror = () =>
        reject(reader.error ?? new Error(t("Could not read the image")));
      reader.readAsDataURL(file);
    });
  }

  async function searchImage(file: File | undefined): Promise<void> {
    if (!file) return;
    if (imageInput) imageInput.value = "";
    if (file.size > 10 * 1024 * 1024) {
      notify(t("Choose an image smaller than 10 MB."), "danger");
      return;
    }
    const readGeneration = ++imageReadGeneration;
    ++searchGeneration;
    restoredLocation = null;
    imageMode = true;
    imageName = file.name;
    imageQuery = null;
    loading = true;
    try {
      const base64Data = await imageData(file);
      if (disposed || readGeneration !== imageReadGeneration || !imageMode)
        return;
      imageQuery = {
        base64_data: base64Data,
        media_type: file.type || "image/jpeg",
      };
    } catch (error) {
      if (!disposed && readGeneration === imageReadGeneration) {
        imageMode = false;
        notify(
          error instanceof Error
            ? error.message
            : t("Could not read the image"),
          "danger",
        );
      }
    }
  }

  function suggestionContext(excludeKey?: string, excludeTag = false): string {
    const params = searchParams();
    for (const key of ["q", "offset", "search_mode", "semantic_sources"])
      params.delete(key);
    params.set("limit", "20");
    const remaining = propertyFilters.filter((row) => row.key !== excludeKey);
    if (remaining.length)
      params.set("property_filters", JSON.stringify(remaining));
    else params.delete("property_filters");
    if (excludeTag) params.delete("tag");
    return params.toString();
  }

  async function runImageSearch(generation: number): Promise<void> {
    if (!imageQuery || disposed || generation !== searchGeneration) return;
    imageSearching = true;
    searchError = "";
    try {
      await collectionLoad;
      if (!imageQuery || disposed || generation !== searchGeneration) return;
      const response = await api<CatalogueResponse>("/catalogue/image-search", {
        method: "POST",
        timeoutMs: PROVIDER_CALL_TIMEOUT_MS,
        json: {
          ...imageQuery,
          location_id: locationId || null,
          category_id: categoryId || null,
          category_state: categoryState || null,
          ...(collectionCapability === "available" && collectionId
            ? { collection_id: collectionId }
            : {}),
          kind: kind || null,
          state: recordState || null,
          include_archived: effectiveIncludeArchived,
          loose_only: looseOnly,
          material: material.trim() || null,
          colour: colour.trim() || null,
          condition: condition.trim() || null,
          tag: tag.trim() || null,
          property_filters: propertyFilters,
          scope,
          limit: 100,
        },
      });
      if (disposed || generation !== searchGeneration) return;
      results = response.results;
      pruneSelection();
      hasMore = false;
      appliedMode = response.applied_mode;
      semanticState = response.semantic_state;
      semanticDetail = response.semantic_detail;
      if (response.semantic_state !== "ready")
        notify(
          response.semantic_detail || t("Image search is unavailable."),
          "danger",
        );
    } catch (error) {
      if (!disposed && generation === searchGeneration) {
        searchError =
          error instanceof Error ? error.message : t("Image search failed");
        notify(searchError, "danger");
      }
    } finally {
      if (!disposed && generation === searchGeneration) {
        loading = false;
        imageSearching = false;
      }
    }
  }

  /** One control for two filters: a category, or the lack of a confirmed one. */
  function chooseCategory(value: string): void {
    categoryState = resolveCategoryState(value);
    categoryId = categoryState ? "" : value;
  }

  function clearFilters(): void {
    kind = "";
    recordState = "";
    locationId = "";
    collectionId = "";
    categoryId = "";
    categoryState = "";
    material = "";
    colour = "";
    condition = "";
    tag = "";
    propertyDrafts = [];
    filterLinkError = "";
    searchError = "";
    strippedSearch = "";
    looseOnly = false;
    includeArchived = false;
  }

  async function loadPlaceTree(): Promise<void> {
    try {
      const tree = await api<LocationTree>("/locations/tree");
      if (disposed) return;
      locations = tree.nodes ?? [];
      // Older servers and fixtures may omit roots; top-level places stand in.
      locationRoots =
        tree.roots ??
        locations.filter((node) => !node.parent_id).map((node) => node.id);
    } catch (error) {
      // Keep the places already shown; the next refresh can catch up.
      if (!disposed)
        notify(
          error instanceof Error
            ? t("Could not load places: {message}", { message: error.message })
            : t("Could not load places."),
          "warning",
        );
    } finally {
      locationsLoading = false;
    }
  }

  /** Re-runs whichever search is showing, keeping the rows already loaded. */
  function refreshResults(): void {
    if (imageMode) {
      if (imageQuery) void runImageSearch(++searchGeneration);
    } else {
      // Rows that Back restored are out of date now, however many there are.
      restoredLocation = null;
      void runSearch(false, undefined, true);
    }
  }

  function setPlaceTreeCollapsed(collapsed: boolean): void {
    placeTreeCollapsed = collapsed;
    try {
      localStorage.setItem(placeTreeKey, collapsed ? "collapsed" : "open");
    } catch {
      // The preference is a convenience; the tree still works without it.
    }
  }

  function movableRecord(result: CatalogueResult): MovableRecord {
    return {
      id: result.id,
      title: recordTitle(result.title, result.kind.display_name),
      parentId: result.parent_id,
    };
  }

  /**
   * Moves a record, refreshes the list and tree, and offers Undo. An Undo
   * carries the version the move left, so it refuses to override a later move.
   */
  async function performMove(
    record: MovableRecord,
    destinationId: string | null,
    undoOf: { version: number } | null = null,
  ): Promise<boolean> {
    const destination = placePath(locations, destinationId);
    const previousUndo = moveUndoToasts[record.id];
    if (previousUndo) dismissToast(previousUndo);
    delete moveUndoToasts[record.id];
    try {
      const outcome = await moveRecord(record, destinationId, undoOf?.version);
      // Patch the row at once, so a quick second drag or Undo starts from
      // where the record really is, not from the last search response.
      results = results.map((result) =>
        result.id === record.id
          ? {
              ...result,
              parent_id: outcome.parentId,
              version: outcome.version ?? result.version,
            }
          : result,
      );
      if (!outcome.changed) {
        notify(
          t("“{title}” is already in {destination}.", {
            title: record.title,
            destination,
          }),
        );
        return true;
      }
      if (undoOf) {
        notify(
          t("Moved “{title}” back to {destination}.", {
            title: record.title,
            destination,
          }),
          "positive",
        );
      } else {
        const version = outcome.version;
        moveUndoToasts[record.id] = notify(
          t("Moved “{title}” to {destination}.", {
            title: record.title,
            destination,
          }),
          "positive",
          10_000,
          version
            ? {
                label: t("Undo"),
                run: () =>
                  void performMove(
                    { ...record, parentId: outcome.parentId },
                    record.parentId,
                    { version },
                  ),
              }
            : undefined,
        );
      }
      void loadPlaceTree();
      refreshResults();
      return true;
    } catch (error) {
      notify(
        undoOf && error instanceof ApiError && error.status === 409
          ? t("“{title}” has changed since, so it stays where it is.", {
              title: record.title,
            })
          : moveErrorMessage(error),
        "danger",
      );
      return false;
    }
  }

  function selectedRecords(): MovableRecord[] {
    return results
      .filter((result) => selected.has(result.id))
      .map(movableRecord);
  }

  /** What an action on a row covers: the selection, when the row is in it. */
  function actionRecords(result: CatalogueResult): MovableRecord[] {
    return selected.has(result.id) && selected.size > 1
      ? selectedRecords()
      : [movableRecord(result)];
  }

  function selectRow(id: string, how: "toggle" | "range"): void {
    const ids = results.map((result) => result.id);
    const from = selectionAnchor ? ids.indexOf(selectionAnchor) : -1;
    const to = ids.indexOf(id);
    if (how === "range" && from >= 0 && to >= 0) {
      const [start, end] = from < to ? [from, to] : [to, from];
      for (const each of ids.slice(start, end + 1)) selected.add(each);
      return;
    }
    if (selected.has(id)) selected.delete(id);
    else selected.add(id);
    selectionAnchor = id;
  }

  /**
   * Selects everything the search matches, loading it first, as far as one
   * change can reach. Later matches stay out, and the message says so.
   */
  async function selectAll(): Promise<void> {
    if (selectingAll || loading) return;
    if (canLoadAll) {
      const generation = ++searchGeneration;
      selectingAll = true;
      try {
        await runSearch(false, generation, false, BULK_LIMIT);
      } finally {
        selectingAll = false;
      }
      if (disposed || searchError || generation !== searchGeneration) return;
    }
    selected.clear();
    for (const result of selectable.slice(0, BULK_LIMIT))
      selected.add(result.id);
    const notes: string[] = [];
    if (similarOnly && hasMore && selectable.length <= BULK_LIMIT)
      notes.push(
        t(
          "Selected {size} among the first {count} results. There may be more further down.",
          { size: selected.size, count: results.length },
        ),
      );
    else if (selectable.length > BULK_LIMIT || (hasMore && !imageMode))
      notes.push(
        t(
          "Selected the first {size, number} records. More match this search, and one change can reach {limit, number} at most.",
          { size: selected.size, limit: BULK_LIMIT },
        ),
      );
    if (similarOnly)
      notes.push(
        similarOnly === 1
          ? t(
              "One record was left out, because only its title looks similar to your words.",
            )
          : t(
              "{similarOnly} records were left out, because only their titles look similar to your words.",
              { similarOnly },
            ),
      );
    if (notes.length) notify(notes.join(" "));
  }

  function bulkEditRecord(result: CatalogueResult): BulkEditRecord {
    return {
      ...movableRecord(result),
      kindKey: result.kind.key,
      tags: result.tags.filter((tag): tag is string => typeof tag === "string"),
      categories: result.taxonomy_paths.flatMap((path) =>
        path.id && path.full_path?.length
          ? [
              {
                id: path.id,
                path: path.full_path.map(categoryName).join(" / "),
              },
            ]
          : [],
      ),
    };
  }

  function openEdit(returnFocus: HTMLElement | null): void {
    editReturnFocus = returnFocus;
    editTargets = results
      .filter((result) => selected.has(result.id))
      .map(bulkEditRecord);
  }

  /** The selection stays, so a second change can follow the first. */
  function edited({ changed, undo }: BulkOutcome): void {
    editTargets = null;
    notify(
      t("Changed {changed, plural, one {# record} other {# records}}.", {
        changed,
      }),
      "positive",
      undo ? 10_000 : undefined,
      undo ? { label: t("Undo"), run: () => void undoEdit(undo) } : undefined,
    );
    refreshResults();
    // A new tag, or a collection's member count.
    void loadCollections();
  }

  async function undoEdit(undo: BulkUndo): Promise<void> {
    try {
      await undoBulkEdit(undo);
      const count = undo.entries.length;
      notify(
        t("Changed {count, plural, one {# record} other {# records}} back.", {
          count,
        }),
        "positive",
      );
      refreshResults();
      void loadCollections();
    } catch (error) {
      notify(
        error instanceof ApiError && error.status === 409
          ? t("Some of them have changed since, so nothing was changed back.")
          : bulkErrorMessage(
              error,
              undo.entries.map((entry) => entry.record),
            ),
        "danger",
        10_000,
        maybeSaved(error)
          ? { label: t("Try again"), run: () => void undoEdit(undo) }
          : undefined,
      );
      refreshResults();
    }
  }

  function closeEdit(maybe: boolean): void {
    editTargets = null;
    if (!maybe) return;
    notify(
      t(
        "The last change got no answer. It may have been saved, or still be on its way, so check the list again in a moment.",
      ),
      "warning",
    );
    refreshResults();
    void loadCollections();
  }

  function clearSelection(): void {
    selected.clear();
    selectMode = false;
    selectionAnchor = null;
  }

  /** Forget selected rows a new search no longer shows. */
  function pruneSelection(): void {
    const present = new Set(results.map((result) => result.id));
    for (const id of [...selected]) if (!present.has(id)) selected.delete(id);
  }

  function openMove(
    records: MovableRecord[],
    returnFocus: HTMLElement | null,
  ): void {
    moveReturnFocus = returnFocus;
    moveTargets = topmostRecords(locations, records);
  }

  /** Places can't be parts, so with one of them ticked there is nothing to make. */
  const buildable = $derived(
    results.filter(
      (result) => selected.has(result.id) && !result.kind.is_structural,
    ).length === selected.size,
  );

  function openBuild(returnFocus: HTMLElement | null): void {
    buildReturnFocus = returnFocus;
    buildParts = results
      .filter((result) => selected.has(result.id))
      .map(pickedRecord);
  }

  /** The rows an action covers, as the lend dialog needs them. */
  function lendable(records: readonly MovableRecord[]): LendTargets | null {
    const ids = new Set(records.map((record) => record.id));
    const rows = results.filter((result) => ids.has(result.id));
    if (
      !canLend(
        definitions,
        rows.map((result) => result.kind.key),
      )
    )
      return null;
    return rows.map((result) => ({
      id: result.id,
      title: recordTitle(result.title, result.kind.display_name),
      lentTo:
        typeof result.attributes.lent_to === "string"
          ? result.attributes.lent_to
          : null,
    }));
  }

  function lent(name: string): void {
    const count = lendTargets?.length ?? 0;
    const title = lendTargets?.[0]?.title;
    lendTargets = null;
    notify(
      count === 1
        ? t("Lent “{title}” to {name}.", { title, name })
        : t(
            "Lent {count, plural, one {# record} other {# records}} to {name}.",
            { count, name },
          ),
      "positive",
    );
    refreshResults();
  }

  function openDelete(
    records: MovableRecord[],
    returnFocus: HTMLElement | null,
  ): void {
    deleteReturnFocus = returnFocus;
    deleteError = "";
    deleteTargets = records;
  }

  function patchRows(outcomes: readonly RecordOutcome[]): void {
    const byId = new Map(outcomes.map((entry) => [entry.record.id, entry]));
    results = results.map((result) => {
      const outcome = byId.get(result.id);
      return outcome
        ? {
            ...result,
            parent_id: outcome.parentId,
            version: outcome.version ?? result.version,
          }
        : result;
    });
  }

  /**
   * Moves several records into one place in a single batch and offers one
   * Undo for all of them. A lone record takes the single-record path.
   */
  async function performMoves(
    records: MovableRecord[],
    destinationId: string | null,
  ): Promise<boolean> {
    const moving = topmostRecords(locations, records).filter(
      (record) => record.parentId !== destinationId,
    );
    const destination = placePath(locations, destinationId);
    if (!moving.length) {
      notify(t("Already in {destination}.", { destination }));
      return true;
    }
    if (moving.length === 1) return performMove(moving[0]!, destinationId);
    for (const record of moving) {
      const previous = moveUndoToasts[record.id];
      if (previous) dismissToast(previous);
      delete moveUndoToasts[record.id];
    }
    try {
      const moved = await moveRecords(moving, destinationId);
      patchRows(moved);
      const changed = moved.filter((entry) => entry.changed);
      const undoable = changed.filter((entry) => entry.version);
      const toast = notify(
        t(
          "Moved {count, plural, one {# record} other {# records}} to {destination}.",
          {
            count: changed.length,
            destination,
          },
        ),
        "positive",
        10_000,
        undoable.length
          ? {
              label: t("Undo"),
              run: () =>
                void undoMoves(
                  undoable.map((entry) => ({
                    record: { ...entry.record, parentId: entry.parentId },
                    from: entry.record.parentId,
                    version: entry.version!,
                  })),
                ),
            }
          : undefined,
      );
      for (const entry of changed) moveUndoToasts[entry.record.id] = toast;
      clearSelection();
      void loadPlaceTree();
      refreshResults();
      return true;
    } catch (error) {
      notify(
        batchErrorMessage(error, moving, t("The records could not be moved.")),
        "danger",
      );
      return false;
    }
  }

  async function undoMoves(
    moves: { record: MovableRecord; from: string | null; version: number }[],
  ): Promise<void> {
    for (const move of moves) delete moveUndoToasts[move.record.id];
    try {
      patchRows(await returnRecords(moves));
      notify(
        t("Moved {count, plural, one {# record} other {# records}} back.", {
          count: moves.length,
        }),
        "positive",
      );
      void loadPlaceTree();
      refreshResults();
    } catch (error) {
      notify(
        error instanceof ApiError && error.status === 409
          ? t("Some of them have changed since, so they stay where they are.")
          : batchErrorMessage(
              error,
              moves.map((move) => move.record),
              t("The records could not be moved back."),
            ),
        "danger",
      );
    }
  }

  async function confirmDelete(): Promise<void> {
    const records = deleteTargets;
    if (!records?.length || deleteBusy) return;
    deleteBusy = true;
    deleteError = "";
    try {
      const deleted = await deleteRecords(locations, records);
      const gone = new Set(records.map((record) => record.id));
      const survivor = survivorAfter(gone);
      results = results.filter((result) => !gone.has(result.id));
      for (const id of gone) selected.delete(id);
      if (!selected.size) clearSelection();
      deleteTargets = null;
      notify(
        records.length === 1
          ? t("Moved “{title}” to Trash.", { title: records[0]!.title })
          : t(
              "Moved {count, plural, one {# record} other {# records}} to Trash.",
              { count: records.length },
            ),
        "positive",
        10_000,
        { label: t("Undo"), run: () => void undoDelete(deleted) },
      );
      void loadPlaceTree();
      refreshResults();
      void keepFocusAfterDelete(survivor);
    } catch (error) {
      deleteError = batchErrorMessage(
        error,
        innermostFirst(locations, records),
        t("The records could not be moved to Trash."),
      );
    } finally {
      deleteBusy = false;
    }
  }

  /** The record after the last deleted one, else the one before the first. */
  function survivorAfter(gone: ReadonlySet<string>): string | null {
    const last = results.findLastIndex((result) => gone.has(result.id));
    const after = results.slice(last + 1).find((r) => !gone.has(r.id));
    return after?.id ?? results.findLast((r) => !gone.has(r.id))?.id ?? null;
  }

  /**
   * The deleted row, its menu or the selection bar had focus and is gone; put
   * keyboard users on the neighbouring record instead of the top of the page.
   */
  async function keepFocusAfterDelete(survivor: string | null): Promise<void> {
    await tick();
    await tick();
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const href = survivor ? resolve("/catalogue/[id]", { id: survivor }) : "";
    const row = href
      ? resultList?.querySelector<HTMLElement>(
          `a.result-card[href="${CSS.escape(href)}"]`,
        )
      : null;
    // With nothing left the empty state replaces the list; start a new search.
    (row ?? searchInput)?.focus();
  }

  async function undoDelete(deleted: RecordOutcome[]): Promise<void> {
    try {
      await restoreRecords(deleted);
      notify(
        deleted.length === 1
          ? t("Restored “{title}”.", { title: deleted[0]!.record.title })
          : t("Restored {count, plural, one {# record} other {# records}}.", {
              count: deleted.length,
            }),
        "positive",
      );
      void loadPlaceTree();
      refreshResults();
    } catch (error) {
      notify(
        batchErrorMessage(
          error,
          [...deleted].reverse().map((entry) => entry.record),
          t("They could not be restored, so they are still in Trash."),
        ),
        "danger",
      );
    }
  }

  function filterByPlace(id: string | null): void {
    looseOnly = false;
    locationId = id ?? "";
  }

  function filterLoose(): void {
    locationId = "";
    looseOnly = !looseOnly;
  }
</script>

<div class:tree-collapsed={placeTreeCollapsed} class="catalogue-shell">
  <div class="catalogue-page">
    <PageHeader title={t("Find")}>
      {#snippet titleAction()}
        <a
          class="button small primary icon-only"
          href={resolve("/capture")}
          aria-label={t("Add a record")}
          title={t("Add a record")}><Plus size={17} /></a
        >
      {/snippet}
    </PageHeader>

    <section class="catalogue-tools" aria-label={t("Catalogue controls")}>
      <label class="catalogue-search"
        ><Search size={19} /><input
          id="catalogue-search-input"
          bind:this={searchInput}
          bind:value={query}
          oninput={() => (imageMode = false)}
          onkeydown={(event) => void searchKeydown(event)}
          placeholder={t("Try “red metal tool from the garage”")}
          aria-label={t("Search catalogue")}
          aria-keyshortcuts="/"
        />{#if !query}<kbd aria-hidden="true">/</kbd>{:else}<button
            type="button"
            aria-label={t("Clear search")}
            onclick={() => {
              query = "";
              imageMode = false;
            }}><X size={16} /></button
          >{/if}</label
      >
      <div class="segmented search-modes" aria-label={t("Search method")}>
        <button
          class:active={searchMode === "lexical"}
          class="search-mode-button"
          type="button"
          aria-label={t("Words")}
          aria-describedby="search-mode-words-description"
          onclick={() => setSearchMode("lexical")}
          ><Search size={15} /><span>{t("Words")}</span><span
            class="search-mode-tooltip"
            id="search-mode-words-description"
            role="tooltip"
            >{t(
              "Finds your words in names, notes and label text, even with a small typo in a name.",
            )}</span
          ></button
        ><button
          class:active={searchMode === "hybrid"}
          class="search-mode-button"
          type="button"
          aria-label={t("Smart")}
          aria-describedby="search-mode-smart-description"
          onclick={() => setSearchMode("hybrid")}
          ><Sparkles size={15} /><span>{t("Smart")}</span><span
            class="search-mode-tooltip"
            id="search-mode-smart-description"
            role="tooltip"
            >{t(
              "Finds your words, and also things described in other words where the server is set up for it.",
            )}</span
          ></button
        ><button
          class:active={searchMode === "semantic"}
          class="search-mode-button"
          type="button"
          aria-label={t("Meaning")}
          aria-describedby="search-mode-meaning-description"
          onclick={() => setSearchMode("semantic")}
          ><Sparkles size={15} /><span>{t("Meaning")}</span><span
            class="search-mode-tooltip"
            id="search-mode-meaning-description"
            role="tooltip"
            >{t(
              "Finds things by what they are, whatever words describe them. The server has to be set up for it.",
            )}</span
          ></button
        >
      </div>
      <div class="segmented catalogue-scope" aria-label={t("Catalogue scope")}>
        <button
          class:active={scope === "items"}
          type="button"
          aria-pressed={scope === "items"}
          onclick={() => {
            imageMode = false;
            scope = "items";
          }}>{t("Things")}</button
        ><button
          class:active={scope === "places"}
          type="button"
          aria-pressed={scope === "places"}
          onclick={() => {
            imageMode = false;
            scope = "places";
          }}>{t("Places")}</button
        ><button
          class:active={scope === "everything"}
          type="button"
          aria-pressed={scope === "everything"}
          onclick={() => {
            imageMode = false;
            scope = "everything";
          }}>{t("Everything")}</button
        >
      </div>
      {#if specialScopeDescription}<span class="scope-status" role="status"
          >{specialScopeDescription}</span
        >{/if}
      <button
        class="button image-search-button"
        aria-label={t("Photo")}
        type="button"
        disabled={imageSearching}
        onclick={() => imageInput?.click()}
        >{#if imageSearching}<LoaderCircle
            class="spin"
            size={17}
          />{:else}<Camera size={17} />{/if}<span>{t("Photo")}</span></button
      ><input
        class="visually-hidden"
        bind:this={imageInput}
        type="file"
        aria-label={t("Photo to search with")}
        accept="image/jpeg,image/png,image/webp,image/gif,image/heic,image/heif"
        onchange={(event) => void searchImage(event.currentTarget.files?.[0])}
      />
      <button
        class="button image-search-button"
        aria-label={t("Scan")}
        title={t("Scan a label or a book's barcode")}
        type="button"
        onclick={() => (scanning = true)}
        ><ScanLine size={17} /><span>{t("Scan")}</span></button
      >
      <button
        class:active-filter={activeFilterCount > 0}
        class="button"
        type="button"
        aria-expanded={filtersOpen}
        onclick={() => (filtersOpen = !filtersOpen)}
        ><SlidersHorizontal size={17} />
        {t("Filters")}
        {#if activeFilterCount}<span class="filter-count"
            >{activeFilterCount}</span
          >{/if}</button
      >
      <div class="segmented" aria-label={t("View")}>
        <button
          class:active={view === "list"}
          type="button"
          onclick={() => setView("list")}
          ><List size={16} /><span class="visually-hidden"
            >{t("List view")}</span
          ></button
        ><button
          class:active={view === "grid"}
          type="button"
          onclick={() => setView("grid")}
          ><Grid2X2 size={16} /><span class="visually-hidden"
            >{t("Grid view")}</span
          ></button
        >{#if imageMode}<button
            type="button"
            disabled
            title={t("Focus works with text searches and filters")}
            ><Focus size={16} /><span class="visually-hidden"
              >{t("Browse in Focus")}</span
            ></button
          >{:else}<a href={focusHref} title={t("Browse these results in Focus")}
            ><Focus size={16} /><span class="visually-hidden"
              >{t("Browse in Focus")}</span
            ></a
          >{/if}
      </div>
    </section>

    {#if searchMode !== "lexical" && !imageMode}
      <div
        class="semantic-source-bar"
        aria-label={t("Semantic search sources")}
      >
        <span>{t("Search meaning in")}</span>
        <button
          class:active={includeDescriptionSource}
          type="button"
          aria-pressed={includeDescriptionSource}
          title={t("Compare the query with indexed catalogue descriptions")}
          onclick={() => toggleSemanticSource("description")}
          ><FileText size={14} /> {t("Catalogue text")}</button
        >
        <button
          class:active={includePhotoSource}
          type="button"
          aria-pressed={includePhotoSource}
          title={t("Compare the text query directly with indexed photographs")}
          onclick={() => toggleSemanticSource("image")}
          ><ImageIcon size={14} /> {t("Photo content")}</button
        >
      </div>
    {/if}

    {#if collectionCapability === "unavailable"}
      <div
        class="collection-capability-status"
        role="status"
        aria-live="polite"
      >
        {collectionCapabilityMessage}
      </div>
    {/if}

    {#if filtersOpen}
      <section class="card filter-panel" aria-label={t("Catalogue filters")}>
        <label class="field"
          ><span>{t("Kind")}</span><select class="select" bind:value={kind}
            ><option value="">{t("Every kind")}</option
            >{#each nodeKinds as entry (entry.key)}<option value={entry.key}
                >{kindName(entry.display_name)}</option
              >{/each}</select
          ></label
        >
        <label class="field"
          ><span>{t("Inside")}</span><select
            class="select"
            bind:value={locationId}
            ><option value="">{t("Everywhere")}</option
            >{#each locationOptions as location (location.id)}<option
                value={location.id}>{location.label}</option
              >{/each}</select
          ></label
        >
        <label class="field"
          ><span>{t("Collection")}</span><select
            class="select"
            bind:value={collectionId}
            aria-label={t("Filter by collection")}
            disabled={collectionCapability !== "available"}
            ><option value="">{t("Every collection")}</option
            >{#each collections as collection (collection.id)}<option
                value={collection.id}>{collection.display_name}</option
              >{/each}</select
          ></label
        >
        <label class="field"
          ><span>{t("Category")}</span><select
            class="select"
            bind:value={() => categoryState || categoryId, chooseCategory}
            aria-label={t("Filter by category")}
            ><option value="">{t("Every category")}</option><option value="none"
              >{t("No category")}</option
            ><option value="suggested">{t("Only suggested")}</option
            >{#each categories as category (category.id)}<option
                value={category.id}
                >{category.full_path.map(categoryName).join(" / ")}</option
              >{/each}</select
          ></label
        >
        <div class="field">
          <span>{t("Tag")}</span>
          <CatalogueValueInput
            bind:value={tag}
            label={t("Filter by tag")}
            field="tag"
            context={suggestionContext(undefined, true)}
          />
        </div>
        {#if material || colour || condition}
          <div class="legacy-filters" role="status">
            {t("Text filters from this saved search:")}
            {#each [["material", t("Material"), material], ["colour", t("Colour"), colour], ["condition", t("Condition"), condition]] as [key, label, value] (key)}
              {#if value}<button
                  class="button ghost small"
                  type="button"
                  onclick={() => {
                    if (key === "material") material = "";
                    if (key === "colour") colour = "";
                    if (key === "condition") condition = "";
                  }}>{label}: {value} <X size={14} /></button
                >{/if}
            {/each}
          </div>
        {/if}
        <label class="field"
          ><span>{t("State")}</span><select
            class="select"
            bind:value={recordState}
            ><option value="">{t("Any state")}</option><option value="captured"
              >{t("Captured")}</option
            ><option value="ready">{t("Ready")}</option><option
              value="needs_review">{t("Needs review")}</option
            ><option value="enriching">{t("Processing")}</option><option
              value="archived">{t("Archived")}</option
            ></select
          ></label
        >
        <label class="check-field"
          ><input type="checkbox" bind:checked={looseOnly} /><span
            >{t("Loose / no parent")}</span
          ></label
        >
        <label class="check-field"
          ><input
            type="checkbox"
            checked={effectiveIncludeArchived}
            disabled={recordState === "archived"}
            onchange={(event) =>
              (includeArchived = event.currentTarget.checked)}
          /><span>{t("Include archived")}</span></label
        >
        <CataloguePropertyFilters
          bind:drafts={propertyDrafts}
          {definitions}
          {kind}
          contextFor={suggestionContext}
          loading={definitionsLoading}
          error={definitionsError}
          retry={() => void loadDefinitions()}
        />
        <button class="button ghost small" type="button" onclick={clearFilters}
          >{t("Clear filters")}</button
        >
      </section>
    {/if}

    {#if !imageMode && !filterLinkError}
      <SavedViews
        bind:views={savedViews}
        current={currentSearch}
        {collectionsReady}
        savable={!strippedSearch &&
          (Boolean(query.trim()) || activeFilterCount > 0 || scope !== "items")}
        onopen={openView}
        onstale={() => void loadViews()}
      />
    {/if}

    {#if filterLinkError || searchError}
      <div class="search-error" role="alert">
        {filterLinkError || searchError}
      </div>
    {/if}
    <div class="results-meta">
      <div class="results-summary">
        <span
          >{loading
            ? t("Searching…")
            : hasMore
              ? t("{count, plural, one {#+ record} other {#+ records}}", {
                  count: results.length,
                })
              : t("{count, plural, one {# record} other {# records}}", {
                  count: results.length,
                })}</span
        >{#if imageMode}<span class="search-state"
            ><Camera size={13} />
            <Rich
              parts={rich("Similar to <strong>{imageName}</strong>{detail}", {
                imageName,
                detail: semanticDetail ? ` · ${semanticDetail}` : "",
              })}
            /></span
          >{:else if query.trim()}<span
            class:warning={Boolean(semanticDetail) && semanticState !== "ready"}
            class="search-state"
            >{appliedMode === "lexical"
              ? t("Words")
              : appliedMode === "hybrid"
                ? t("Smart fusion")
                : t("Meaning")} ·
            <strong>“{query.trim()}”</strong>{semanticDetail
              ? ` · ${semanticDetail}`
              : ""}</span
          >{/if}
      </div>
      {#if results.length && !imageMode && !searchError}<button
          class="button ghost small csv-export"
          type="button"
          onclick={() => (csvParams = searchParams())}
          ><Download size={15} /> {t("Export CSV")}</button
        >{/if}
      {#if results.length && (locationId || categoryId || (collectionId && collectionCapability === "available"))}<a
          class="button ghost small"
          title={t(
            "What the things in this place, category or collection cost and would fetch",
          )}
          href={resolve(
            valuesPath("/values", valueScope(searchParams()), {
              by: locationId ? "place" : categoryId ? "category" : "place",
            }),
          )}><Coins size={15} /> {t("Values")}</a
        >{/if}
      {#if results.length}<button
          class="button ghost small select-toggle"
          type="button"
          aria-pressed={selecting}
          title={selecting
            ? t("Stop selecting (Esc)")
            : t("Select records. Ctrl/⌘-click or Shift-click a row works too.")}
          onclick={() => (selecting ? clearSelection() : (selectMode = true))}
          ><SquareCheck size={15} />
          {selecting ? t("Done") : t("Select")}</button
        >{/if}
    </div>

    {#if loading && results.length === 0}
      <section class="card loading-state">
        <LoaderCircle class="spin" size={24} /><span
          >{t("Searching your catalogue…")}</span
        >
      </section>
    {:else if results.length === 0}
      <section class="card empty-state">
        <div class="empty-state-copy">
          <span class="empty-state-icon"><Archive size={24} /></span>
          <h2>
            {newIsbn
              ? t("This book is not here yet")
              : query || activeFilterCount
                ? t("No matches")
                : t("Your catalogue starts with one thing")}
          </h2>
          <p>
            {newIsbn
              ? t("No active record has the ISBN {newIsbn}.", { newIsbn })
              : activeFilterCount
                ? t(
                    "Try broader words or clear a filter. Rough records become searchable as soon as they arrive.",
                  )
                : query
                  ? t(
                      "Try broader words or another search mode. Rough records become searchable as soon as they arrive.",
                    )
                  : t(
                      "It can be loose in a room, unnamed in a box, or only a photograph. You can improve it later.",
                    )}
          </p>
          {#if newIsbn}<a
              class="button primary"
              href={resolve(`/capture?mode=book&isbn=${newIsbn}`)}
              ><Plus size={17} /> {t("Add this book")}</a
            >{:else if activeFilterCount}<button
              class="button"
              type="button"
              onclick={clearFilters}>{t("Clear filters")}</button
            >{:else if query}<button
              class="button"
              type="button"
              onclick={() => (query = "")}>{t("Clear the search")}</button
            >{:else}<a class="button primary" href={resolve("/capture")}
              ><Plus size={17} /> {t("Capture the first thing")}</a
            >{/if}
        </div>
      </section>
    {:else}
      <section
        class:grid-view={view === "grid"}
        class="result-list"
        aria-label={t("Catalogue results")}
        bind:this={resultList}
      >
        {#each results as result (result.id)}
          <CatalogueResultCard
            {result}
            {view}
            {selecting}
            selected={selected.has(result.id)}
            onmenu={(x, y) => (rowMenu = { x, y, result })}
            onselect={(how) => selectRow(result.id, how)}
            dragSet={() => topmostRecords(locations, actionRecords(result))}
          />
        {/each}
      </section>
      {#if hasMore}<div class="load-more">
          <button
            class="button"
            type="button"
            disabled={loading || loadingMore}
            onclick={() => runSearch(true)}
            >{#if loadingMore}<LoaderCircle class="spin" size={16} />{/if}
            {t("Load more")}</button
          >
        </div>{/if}
    {/if}

    {#if selecting && results.length}
      <div
        class="selection-bar"
        role="toolbar"
        aria-label={t("Selected records")}
      >
        <button
          class="icon-button small"
          type="button"
          aria-label={t("Clear selection")}
          title={t("Clear selection (Esc)")}
          onclick={clearSelection}><X size={16} /></button
        >
        <span class="selection-count" aria-live="polite"
          >{tooManySelected
            ? t("{size, number} selected, {limit, number} at most", {
                size: selected.size,
                limit: BULK_LIMIT,
              })
            : selected.size
              ? t("{size, number} selected", { size: selected.size })
              : results.length && !selectable.length
                ? t("These titles only look similar. Tick the ones you want")
                : t("Tick the records you want")}</span
        >
        {#if !allSelected}<button
            class="button ghost small"
            type="button"
            title={t("Ctrl/⌘+A")}
            disabled={selectingAll || loading}
            onclick={() => void selectAll()}
            >{#if selectingAll}<LoaderCircle class="spin" size={15} />{/if}
            {canLoadAll
              ? t("Select all matches")
              : selectable.length > BULK_LIMIT
                ? t("Select the first {limit, number}", { limit: BULK_LIMIT })
                : similarOnly && selectable.length === 1
                  ? hasMore
                    ? t("Select the loaded match")
                    : t("Select the match")
                  : hasMore
                    ? similarOnly
                      ? t(
                          "Select all {count, plural, one {# loaded match} other {# loaded matches}}",
                          { count: selectable.length },
                        )
                      : t("Select all {count, number} loaded", {
                          count: selectable.length,
                        })
                    : similarOnly
                      ? t(
                          "Select all {count, plural, one {# match} other {# matches}}",
                          { count: selectable.length },
                        )
                      : t("Select all {count, number}", {
                          count: selectable.length,
                        })}</button
          >{/if}
        <span class="selection-actions">
          <button
            class="button small"
            type="button"
            disabled={!selected.size || tooManySelected}
            onclick={(event) => openEdit(event.currentTarget)}
            ><Pencil size={15} /> {t("Edit…")}</button
          >
          <button
            class="button small"
            type="button"
            disabled={!selected.size || tooManySelected}
            onclick={(event) =>
              openMove(selectedRecords(), event.currentTarget)}
            ><FolderInput size={15} /> {t("Move to…")}</button
          >
          <button
            class="button small"
            type="button"
            disabled={!selected.size || tooManySelected || !buildable}
            title={buildable
              ? undefined
              : t("A place can't be a part of something")}
            onclick={(event) => openBuild(event.currentTarget)}
            ><Wrench size={15} /> {t("Make something…")}</button
          >
          <button
            class="button small danger"
            type="button"
            disabled={!selected.size || tooManySelected}
            onclick={(event) =>
              openDelete(selectedRecords(), event.currentTarget)}
            ><Trash2 size={15} /> {t("Delete…")}</button
          >
        </span>
      </div>
    {/if}
  </div>
  <PlaceTreeSidebar
    nodes={locations}
    roots={locationRoots}
    loading={locationsLoading}
    collapsed={placeTreeCollapsed}
    activeId={locationId || null}
    looseActive={looseOnly}
    oncollapse={setPlaceTreeCollapsed}
    onselect={filterByPlace}
    onselectloose={filterLoose}
    ondrop={(records, destinationId) =>
      void performMoves(records, destinationId)}
  />
</div>

{#if rowMenu}
  {@const menuRecord = movableRecord(rowMenu.result)}
  {@const menuRecords = actionRecords(rowMenu.result)}
  {@const menuLoan = lendable(menuRecords)}
  <!-- A fresh menu per opening, so it always opens where it was asked. -->
  {#key rowMenu}
    <RecordRowMenu
      x={rowMenu.x}
      y={rowMenu.y}
      title={menuRecord.title}
      recordId={menuRecord.id}
      count={menuRecords.length}
      selected={selected.has(menuRecord.id)}
      ontoggleselect={() => selectRow(menuRecord.id, "toggle")}
      onclose={() => (rowMenu = null)}
      onmove={(returnFocus) => openMove(menuRecords, returnFocus)}
      onlend={menuLoan
        ? (returnFocus) => {
            lendReturnFocus = returnFocus;
            lendTargets = menuLoan;
          }
        : undefined}
      ondelete={(returnFocus) => openDelete(menuRecords, returnFocus)}
    />
  {/key}
{/if}

{#if scanning}
  <ScanDialog
    title={t("Scan a label or book")}
    hint={t("Point the camera at a Pandary label or a book's barcode.")}
    onclose={() => (scanning = false)}
    onscan={scanned}
  />
{/if}

{#if csvParams}
  <RecordsCsvDialog
    params={csvParams}
    filtered={activeFilterCount > 0}
    {definitions}
    onclose={() => (csvParams = null)}
    onstart={() => {
      csvParams = null;
      notify(t("Your browser is downloading the CSV."), "positive");
    }}
  />
{/if}
{#if moveTargets}
  <RecordMoveDialog
    records={moveTargets}
    nodes={locations}
    loading={locationsLoading}
    returnFocus={moveReturnFocus}
    onclose={() => (moveTargets = null)}
    onmove={(destinationId) => performMoves(moveTargets!, destinationId)}
  />
{/if}

{#if lendTargets}
  <LendDialog
    records={lendTargets}
    returnFocus={lendReturnFocus}
    onclose={() => (lendTargets = null)}
    onlent={lent}
    onstale={() => {
      lendTargets = null;
      refreshResults();
    }}
  />
{/if}

{#if buildParts}
  <BuildDialog
    parts={buildParts}
    places={locations}
    returnFocus={buildReturnFocus}
    onclose={() => (buildParts = null)}
    onbuilt={(id, name) => {
      buildParts = null;
      clearSelection();
      notify(t("“{name}” is made. This is its record.", { name }), "positive");
      void goto(resolve("/catalogue/[id]", { id }));
    }}
  />
{/if}

{#if editTargets}
  <BulkEditDialog
    records={editTargets}
    {categories}
    collections={collectionCapability === "available" ? collections : null}
    {definitions}
    returnFocus={editReturnFocus}
    onclose={closeEdit}
    onapplied={edited}
    onstale={() => loadDefinitions(true)}
  />
{/if}

{#if deleteTargets}
  <RecordDeleteDialog
    records={deleteTargets}
    busy={deleteBusy}
    error={deleteError}
    returnFocus={deleteReturnFocus}
    onclose={() => {
      deleteTargets = null;
      deleteError = "";
    }}
    onconfirm={() => void confirmDelete()}
  />
{/if}

<style>
  .catalogue-shell {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    align-items: start;
    gap: 1.25rem;
  }
  .catalogue-shell > :global(.place-tree) {
    display: none;
  }
  @media (min-width: 1180px) {
    .catalogue-shell {
      grid-template-columns: minmax(0, 1fr) auto;
    }
    .catalogue-shell > :global(.place-tree) {
      display: grid;
    }
  }
  .catalogue-page {
    min-width: 0;
    container-type: inline-size;
  }
  .catalogue-tools {
    display: flex;
    flex-wrap: wrap;
    gap: 0.65rem;
    margin-bottom: 0.75rem;
  }
  .search-modes {
    flex: 0 0 auto;
  }
  .catalogue-scope {
    flex: 0 0 auto;
  }
  .scope-status {
    display: inline-flex;
    align-items: center;
    padding: 0 0.25rem;
    color: var(--muted);
    font-size: 0.72rem;
    font-weight: 620;
  }
  .collection-capability-status {
    margin: -0.1rem 0 0.75rem;
    padding: 0.55rem 0.7rem;
    border: 1px solid color-mix(in srgb, var(--warning) 45%, var(--line));
    border-radius: 0.6rem;
    background: var(--raised);
    color: var(--warning-ink, var(--ink));
    font-size: 0.75rem;
    line-height: 1.4;
  }
  .search-modes button {
    gap: 0.3rem;
    padding: 0 0.55rem;
  }
  .search-modes span {
    font-size: 0.68rem;
  }
  .search-mode-button {
    position: relative;
  }
  /* Below the buttons, so it never covers the search box above them. */
  .search-mode-tooltip {
    position: absolute;
    z-index: 10;
    top: calc(100% + 0.55rem);
    left: 50%;
    width: min(18rem, calc(100vw - 2rem));
    padding: 0.6rem 0.7rem;
    border: 1px solid color-mix(in srgb, var(--line) 80%, var(--accent));
    border-radius: 0.65rem;
    background: var(--raised);
    box-shadow: var(--shadow-md);
    color: var(--ink);
    font-size: 0.68rem !important;
    font-weight: 500;
    line-height: 1.4;
    opacity: 0;
    pointer-events: none;
    text-align: left;
    transform: translate(-50%, -0.25rem);
    transition:
      opacity 140ms ease,
      transform 140ms ease;
  }
  .search-mode-button:hover .search-mode-tooltip,
  .search-mode-button:focus-visible .search-mode-tooltip {
    opacity: 1;
    transform: translate(-50%, 0);
  }
  .image-search-button {
    flex: 0 0 auto;
  }
  .semantic-source-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.4rem;
    margin: -0.15rem 0 0.75rem;
    color: var(--muted);
    font-size: 0.7rem;
  }
  .semantic-source-bar button {
    display: inline-flex;
    min-height: 1.9rem;
    align-items: center;
    gap: 0.3rem;
    padding: 0 0.6rem;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: var(--raised);
    color: var(--muted);
    cursor: pointer;
  }
  .semantic-source-bar button.active {
    border-color: color-mix(in srgb, var(--accent) 45%, var(--line));
    background: var(--accent-wash);
    color: var(--accent-ink);
  }
  .catalogue-search {
    display: flex;
    min-width: min(100%, 20rem);
    min-height: 2.8rem;
    flex: 1;
    align-items: center;
    gap: 0.7rem;
    padding: 0 0.85rem;
    border: 1px solid var(--line);
    border-radius: 0.75rem;
    background: var(--raised);
    box-shadow: var(--shadow-sm);
    color: var(--muted);
  }
  .catalogue-search:focus-within {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 14%, transparent);
  }
  /* The shortcut needs a keyboard, which narrow screens rarely have. */
  @media (max-width: 760px) {
    .catalogue-search kbd {
      display: none;
    }
  }
  .catalogue-search input {
    width: 100%;
    border: 0;
    outline: 0;
    background: transparent;
    color: var(--ink);
  }
  .catalogue-search input::placeholder {
    color: var(--faint);
  }
  .catalogue-search button {
    display: grid;
    padding: 0.2rem;
    border: 0;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .active-filter {
    border-color: var(--accent);
    color: var(--accent-ink);
  }
  .filter-count {
    display: grid;
    min-width: 1.25rem;
    height: 1.25rem;
    place-items: center;
    border-radius: 50%;
    background: var(--accent);
    color: white;
    font-size: 0.67rem;
  }
  .filter-panel {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 0.8rem;
    margin-bottom: 0.8rem;
    padding: 1rem;
  }
  .legacy-filters {
    grid-column: 1 / -1;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.5rem;
    font-size: 0.75rem;
    color: var(--muted);
  }
  .search-error {
    padding: 0.7rem;
    margin-bottom: 0.8rem;
    border: 1px solid var(--warning);
    border-radius: 0.6rem;
    color: var(--warning);
    font-size: 0.82rem;
  }
  .check-field {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    color: var(--muted);
    font-size: 0.8rem;
  }
  .check-field input {
    accent-color: var(--accent);
  }
  .filter-panel > .button {
    align-self: end;
    justify-self: start;
  }
  .results-meta {
    display: flex;
    min-height: 2.2rem;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    color: var(--muted);
    font-size: 0.75rem;
  }
  .results-summary {
    display: flex;
    min-width: 0;
    align-items: center;
    gap: 0.75rem;
  }
  .csv-export {
    flex-shrink: 0;
    min-height: 1.9rem;
    margin-left: auto;
    font-size: 0.75rem;
  }
  .select-toggle {
    flex-shrink: 0;
    min-height: 1.9rem;
    font-size: 0.75rem;
  }
  .select-toggle[aria-pressed="true"] {
    color: var(--accent-ink);
  }
  /* Floats at the bottom of the window while the list scrolls under it. */
  .selection-bar {
    position: sticky;
    bottom: 1rem;
    z-index: 15;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0.45rem;
    width: fit-content;
    max-width: 100%;
    margin: 0.9rem auto 0;
    padding: 0.4rem 0.45rem;
    border: 1px solid color-mix(in srgb, var(--accent) 35%, var(--line));
    border-radius: 0.95rem;
    background: var(--paper);
    box-shadow: var(--shadow-md);
  }
  .selection-count {
    padding-right: 0.25rem;
    color: var(--ink);
    font-size: 0.84rem;
    font-weight: 680;
  }
  .selection-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 0.4rem;
  }
  .search-state {
    display: flex;
    max-width: 70%;
    align-items: center;
    gap: 0.25rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .loading-state {
    display: flex;
    min-height: 16rem;
    align-items: center;
    justify-content: center;
    gap: 0.7rem;
    color: var(--muted);
  }
  .result-list {
    display: grid;
    gap: 0.55rem;
  }
  .grid-view {
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 15rem), 1fr));
    gap: 0.8rem;
  }
  .load-more {
    display: flex;
    justify-content: center;
    padding: 1.2rem;
  }
  @container (max-width: 70rem) {
    .catalogue-search {
      flex-basis: 100%;
    }
  }
  @container (max-width: 54rem) {
    .catalogue-page :global(.page-header) {
      align-items: flex-start;
      flex-direction: column;
      gap: 1rem;
    }
    .catalogue-page :global(.page-actions) {
      width: 100%;
      justify-content: flex-start;
    }
    .catalogue-tools {
      flex-wrap: wrap;
    }
    .catalogue-search {
      flex-basis: 100%;
    }
  }
  @container (max-width: 38rem) {
    .search-mode-button:first-child .search-mode-tooltip {
      left: 0;
      transform: translate(0, -0.25rem);
    }
    .search-mode-button:last-child .search-mode-tooltip {
      right: 0;
      left: auto;
      transform: translate(0, -0.25rem);
    }
    .search-mode-button:first-child:hover .search-mode-tooltip,
    .search-mode-button:first-child:focus-visible .search-mode-tooltip,
    .search-mode-button:last-child:hover .search-mode-tooltip,
    .search-mode-button:last-child:focus-visible .search-mode-tooltip {
      transform: translate(0, 0);
    }
    .search-modes {
      flex: 1 1 100%;
    }
    .search-modes button {
      flex: 1;
    }
    .image-search-button span {
      display: none;
    }
    .filter-panel {
      grid-template-columns: 1fr;
    }
    .results-meta {
      align-items: flex-start;
    }
    .results-summary {
      align-items: flex-start;
      gap: 0.3rem;
      flex-direction: column;
    }
    .selection-bar {
      width: 100%;
    }
    .selection-actions {
      display: grid;
      flex: 1 1 100%;
      grid-template-columns: 1fr 1fr;
    }
    .search-state {
      max-width: 100%;
    }
  }
</style>
