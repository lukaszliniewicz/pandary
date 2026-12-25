import type {
  FocusReviewFilter,
  FocusReviewInbox,
  FocusReviewSlide,
} from "$lib/api/types";
import { t } from "$lib/i18n";

interface FocusTraversalOptions {
  /** Loads one page of slides; a null cursor asks for the first page. */
  loadPage: (
    filter: FocusReviewFilter,
    cursor: string | null,
  ) => Promise<FocusReviewInbox>;
  onSelectionLoaded: () => Promise<void>;
}

const RAIL_WINDOW = 9;

/** The path of one page of a review queue. */
export function focusInboxPath(
  filter: FocusReviewFilter,
  cursor: string | null,
): string {
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Request-local builder; no rendered state observes its mutations.
  const params = new URLSearchParams({ filter, limit: "20" });
  if (cursor) params.set("cursor", cursor);
  return `/review/focus?${params}`;
}

/** "87", "20+" or "20": what the counter shows after "of". */
export function focusTotalLabel(
  loadedCount: number,
  total: number | null,
  hasMore: boolean,
): string {
  if (total !== null) return String(Math.max(total, loadedCount));
  return hasMore ? `${loadedCount}+` : String(loadedCount);
}

function deduplicate(slides: FocusReviewSlide[]): FocusReviewSlide[] {
  // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Local first-wins deduplication scratch space; only the returned array is observed.
  const seen = new Set<string>();
  return slides.filter((slide) => {
    if (seen.has(slide.slide_id)) return false;
    seen.add(slide.slide_id);
    return true;
  });
}

function loadErrorMessage(error: unknown): string {
  return error instanceof Error
    ? error.message
    : t("Could not load the Focus Review queue");
}

/** One route instance owns one traversal, independently of edit drafts and writes. */
export function createFocusTraversal(options: FocusTraversalOptions) {
  let slides = $state<FocusReviewSlide[]>([]);
  let filter = $state<FocusReviewFilter>("later");
  let loaded = $state(false);
  let loading = $state(false);
  let loadingMore = $state(false);
  let nextCursor = $state<string | null>(null);
  let total = $state<number | null>(null);
  let loadError = $state("");
  let currentKey = $state<string | null>(null);
  let generation = 0;
  let disposed = false;
  let moreRequest: Promise<FocusReviewSlide[] | null> | null = null;

  const currentIndex = $derived(
    currentKey
      ? slides.findIndex((slide) => slide.slide_id === currentKey)
      : -1,
  );
  const currentSlide = $derived(
    currentIndex >= 0 ? slides[currentIndex] : (slides[0] ?? null),
  );
  const railSlides = $derived.by(() => {
    const index = Math.max(0, currentIndex);
    const start = Math.max(
      0,
      Math.min(
        index - Math.floor(RAIL_WINDOW / 2),
        slides.length - RAIL_WINDOW,
      ),
    );
    return slides.slice(start, start + RAIL_WINDOW);
  });

  function isCurrent(
    token: number,
    requestedFilter: FocusReviewFilter,
  ): boolean {
    return !disposed && token === generation && requestedFilter === filter;
  }

  async function reload(preserveCurrent = true): Promise<void> {
    if (disposed) return;
    const token = ++generation;
    const requestedFilter = filter;
    const previousKey = preserveCurrent ? currentKey : null;
    loading = true;
    loadingMore = false;
    moreRequest = null;
    loaded = false;
    loadError = "";
    nextCursor = null;
    total = null;
    slides = [];
    currentKey = null;
    try {
      const inbox = await options.loadPage(requestedFilter, null);
      if (!isCurrent(token, requestedFilter)) return;
      slides = deduplicate(inbox.slides);
      nextCursor = inbox.next_cursor;
      total = inbox.total ?? null;
      currentKey = slides.some((slide) => slide.slide_id === previousKey)
        ? previousKey
        : (slides[0]?.slide_id ?? null);
      loaded = true;
    } catch (error) {
      if (!isCurrent(token, requestedFilter)) return;
      loadError = loadErrorMessage(error);
      loaded = true;
    } finally {
      if (isCurrent(token, requestedFilter)) loading = false;
    }
    if (isCurrent(token, requestedFilter) && !loadError) {
      await options.onSelectionLoaded();
    }
  }

  async function loadMore(): Promise<FocusReviewSlide[] | null> {
    if (disposed) return null;
    if (moreRequest) return moreRequest;
    const cursor = nextCursor;
    const token = generation;
    const requestedFilter = filter;
    if (!cursor || loading) return null;
    const acceptsPage = () =>
      isCurrent(token, requestedFilter) && cursor === nextCursor;
    const request = (async (): Promise<FocusReviewSlide[] | null> => {
      loadingMore = true;
      loadError = "";
      try {
        const inbox = await options.loadPage(requestedFilter, cursor);
        if (!acceptsPage()) return null;
        // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Read-only membership snapshot for this response; its Set is never mutated or rendered.
        const knownSlideIds = new Set(slides.map((slide) => slide.slide_id));
        const mergedSlides = deduplicate([...slides, ...inbox.slides]);
        const appendedSlides = mergedSlides.filter(
          (slide) => !knownSlideIds.has(slide.slide_id),
        );
        slides = mergedSlides;
        nextCursor = inbox.next_cursor;
        if (!currentKey && appendedSlides[0]) {
          currentKey = appendedSlides[0].slide_id;
          void options.onSelectionLoaded();
        }
        return appendedSlides;
      } catch (error) {
        if (!acceptsPage()) return null;
        loadError = loadErrorMessage(error);
        return null;
      } finally {
        if (isCurrent(token, requestedFilter)) loadingMore = false;
      }
    })();
    moreRequest = request;
    try {
      return await request;
    } finally {
      if (moreRequest === request) moreRequest = null;
    }
  }

  function prefetch(): void {
    if (currentIndex >= 0 && slides.length - currentIndex <= 4 && nextCursor) {
      void loadMore();
    }
  }

  async function nextUnseen(): Promise<FocusReviewSlide | null> {
    const token = generation;
    const requestedFilter = filter;
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- Local loop guard; queue and cursor changes live in the instance's rune state.
    const attemptedCursors = new Set<string>();
    while (isCurrent(token, requestedFilter) && nextCursor) {
      const cursor = nextCursor;
      if (attemptedCursors.has(cursor)) return null;
      attemptedCursors.add(cursor);
      const appendedSlides = await loadMore();
      if (!isCurrent(token, requestedFilter) || appendedSlides === null)
        return null;
      if (appendedSlides[0]) return appendedSlides[0];
      if (nextCursor === cursor) return null;
    }
    return null;
  }

  return {
    get slides(): readonly FocusReviewSlide[] {
      return slides;
    },
    get filter() {
      return filter;
    },
    get loaded() {
      return loaded;
    },
    get loading() {
      return loading;
    },
    get loadingMore() {
      return loadingMore;
    },
    get nextCursor() {
      return nextCursor;
    },
    /** Every slide in the queue when the server reports it, else null. */
    get total() {
      return total;
    },
    get loadError() {
      return loadError;
    },
    get currentKey() {
      return currentKey;
    },
    get currentIndex() {
      return currentIndex;
    },
    get currentSlide() {
      return currentSlide;
    },
    get railSlides(): readonly FocusReviewSlide[] {
      return railSlides;
    },
    setFilter(value: FocusReviewFilter): void {
      if (!disposed) filter = value;
    },
    select(slideId: string | null): boolean {
      if (
        disposed ||
        (slideId !== null &&
          !slides.some((slide) => slide.slide_id === slideId))
      )
        return false;
      currentKey = slideId;
      return true;
    },
    remove(slideId: string): void {
      if (disposed || !slides.some((slide) => slide.slide_id === slideId))
        return;
      slides = slides.filter((slide) => slide.slide_id !== slideId);
      if (total !== null) total = Math.max(0, total - 1);
    },
    updateSlide(
      slideId: string,
      update: (slide: FocusReviewSlide) => FocusReviewSlide,
    ): void {
      if (!disposed)
        slides = slides.map((slide) =>
          slide.slide_id === slideId ? update(slide) : slide,
        );
    },
    reload,
    loadMore,
    prefetch,
    nextUnseen,
    dispose(): void {
      disposed = true;
      generation += 1;
      moreRequest = null;
      loading = false;
      loadingMore = false;
    },
  };
}
