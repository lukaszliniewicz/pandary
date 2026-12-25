import type { FocusReviewSlide, NodeDetail } from "$lib/api/types";
import { t } from "$lib/i18n";

/**
 * The description an editor opens on: the record's own, or else the
 * unreviewed suggestion shown in its place, so saving it accepts it.
 */
export function focusEditableDescription(detail: NodeDetail): string {
  if (detail.description) return detail.description;
  return detail.display_description_suggested
    ? (detail.display_description ?? "")
    : "";
}

export type FocusCanonicalField = "title" | "description";

export interface FocusEditDraft {
  title: string;
  description: string;
  parentId: string | null;
  fieldOperationIds: Partial<Record<FocusCanonicalField, string>>;
  moveOperationId: string | null;
  createNodeId: string | null;
  createOperationId: string | null;
  createdPlaceId: string | null;
  createName: string;
  createKindKey: string;
  createParentId: string | null;
  tagInput: string;
  tagAddOperationId: string | null;
  tagAddOperationValue: string | null;
  attributeDrafts: Record<string, string>;
  attributeOperationIds: Record<string, string>;
}

export type FocusMetadataAction =
  | { kind: "add-tag"; tagName: string }
  | { kind: "remove-tag"; tagId: string }
  | { kind: "set-attribute"; key: string }
  | { kind: "clear-attribute"; key: string };

interface FocusEditsOptions {
  request: (path: string) => Promise<NodeDetail>;
  isUnavailable: (slide: FocusReviewSlide, detail: NodeDetail) => boolean;
  errorIsUnavailable: (error: unknown) => boolean;
  onUnavailable: (slide: FocusReviewSlide) => Promise<void>;
  onDetailMerged: (slideId: string, detail: NodeDetail) => void;
}

function withoutRecordKeys<T>(
  source: Readonly<Record<string, T>>,
  ...keys: string[]
): Record<string, T> {
  const remaining = { ...source };
  for (const key of keys) delete remaining[key];
  return remaining;
}

/** One route instance owns its edit drafts, detail reads and mutation ordering. */
export function createFocusEdits(options: FocusEditsOptions) {
  let focusNodeDetails = $state<Record<string, NodeDetail>>({});
  let focusEditDrafts = $state<Record<string, FocusEditDraft>>({});
  let focusEditorErrors = $state<Record<string, string>>({});
  let focusEditorConflicts = $state<Record<string, string>>({});
  let focusMetadataErrors = $state<Record<string, string>>({});
  let focusMetadataConflicts = $state<Record<string, string>>({});
  let focusMetadataRetryActions = $state<Record<string, FocusMetadataAction>>(
    {},
  );
  let focusEditorSuccesses = $state<Record<string, string>>({});
  let focusMutatingSlideKeys = $state<string[]>([]);
  let focusDetailLoadingKey = $state<string | null>(null);
  let disposed = false;
  let nextReadToken = 0;
  let detailLoadingToken: number | null = null;
  /* eslint-disable svelte/prefer-svelte-reactivity -- Request ownership and write chains are nonreactive; rendered state is stored separately. */
  const detailReadTokens = new Map<string, number>();
  const focusDetailRequests = new Map<
    string,
    { token: number; promise: Promise<NodeDetail | null> }
  >();
  const focusWriteChains = new Map<string, Promise<void>>();
  /* eslint-enable svelte/prefer-svelte-reactivity */

  function focusDraft(slide: FocusReviewSlide): FocusEditDraft | null {
    return focusEditDrafts[slide.slide_id] ?? null;
  }

  function ensureFocusDraft(
    slide: FocusReviewSlide,
    detail: NodeDetail,
  ): FocusEditDraft | null {
    if (disposed) return null;
    const existing = focusEditDrafts[slide.slide_id];
    if (existing) return existing;
    const draft: FocusEditDraft = {
      title: detail.provisional_name ?? "",
      description: focusEditableDescription(detail),
      parentId: detail.parent_id,
      fieldOperationIds: {},
      moveOperationId: null,
      createNodeId: null,
      createOperationId: null,
      createdPlaceId: null,
      createName: "",
      createKindKey: "",
      createParentId: detail.parent_id,
      tagInput: "",
      tagAddOperationId: null,
      tagAddOperationValue: null,
      attributeDrafts: {},
      attributeOperationIds: {},
    };
    focusEditDrafts = { ...focusEditDrafts, [slide.slide_id]: draft };
    return draft;
  }

  function updateFocusDraft(
    slideId: string,
    update: Partial<FocusEditDraft>,
  ): void {
    if (disposed) return;
    const draft = focusEditDrafts[slideId];
    if (!draft) return;
    focusEditDrafts = {
      ...focusEditDrafts,
      [slideId]: { ...draft, ...update },
    };
  }

  function setFocusFieldOperation(
    slideId: string,
    field: FocusCanonicalField,
    operationId: string | null,
  ): void {
    const draft = focusEditDrafts[slideId];
    if (!draft) return;
    const remaining = withoutRecordKeys(draft.fieldOperationIds, field);
    updateFocusDraft(slideId, {
      fieldOperationIds: operationId
        ? { ...draft.fieldOperationIds, [field]: operationId }
        : remaining,
    });
  }

  function focusEditorError(slide: FocusReviewSlide): string {
    return focusEditorErrors[slide.slide_id] ?? "";
  }

  function focusEditorConflict(slide: FocusReviewSlide): string {
    return focusEditorConflicts[slide.slide_id] ?? "";
  }

  function setFocusEditorError(slideId: string, message: string): void {
    if (disposed) return;
    focusEditorErrors = { ...focusEditorErrors, [slideId]: message };
  }

  function clearFocusEditorError(slideId: string): void {
    if (!(slideId in focusEditorErrors)) return;
    const remaining = withoutRecordKeys(focusEditorErrors, slideId);
    focusEditorErrors = remaining;
  }

  function setFocusEditorConflict(slideId: string, message: string): void {
    if (disposed) return;
    focusEditorConflicts = { ...focusEditorConflicts, [slideId]: message };
  }

  function clearFocusEditorConflict(slideId: string): void {
    if (!(slideId in focusEditorConflicts)) return;
    const remaining = withoutRecordKeys(focusEditorConflicts, slideId);
    focusEditorConflicts = remaining;
  }

  function focusEditorSuccess(slide: FocusReviewSlide): string {
    return focusEditorSuccesses[slide.slide_id] ?? "";
  }

  function setFocusEditorSuccess(slideId: string, message: string): void {
    if (disposed) return;
    focusEditorSuccesses = { ...focusEditorSuccesses, [slideId]: message };
  }

  function clearFocusEditorSuccess(slideId: string): void {
    if (!(slideId in focusEditorSuccesses)) return;
    const remaining = withoutRecordKeys(focusEditorSuccesses, slideId);
    focusEditorSuccesses = remaining;
  }

  function focusIsMutating(slide: FocusReviewSlide): boolean {
    return focusMutatingSlideKeys.includes(slide.slide_id);
  }

  function focusAttributeOperationKey(
    intent: "set" | "clear",
    key: string,
  ): string {
    return `${intent}:${key}`;
  }

  function setFocusAttributeOperation(
    slideId: string,
    intent: "set" | "clear",
    key: string,
    operationId: string | null,
  ): void {
    const draft = focusEditDrafts[slideId];
    if (!draft) return;
    const operationKey = focusAttributeOperationKey(intent, key);
    const remaining = withoutRecordKeys(
      draft.attributeOperationIds,
      operationKey,
    );
    updateFocusDraft(slideId, {
      attributeOperationIds: operationId
        ? { ...draft.attributeOperationIds, [operationKey]: operationId }
        : remaining,
    });
  }

  function focusMetadataError(slide: FocusReviewSlide): string {
    return focusMetadataErrors[slide.slide_id] ?? "";
  }

  function focusMetadataConflict(slide: FocusReviewSlide): string {
    return focusMetadataConflicts[slide.slide_id] ?? "";
  }

  function setFocusMetadataError(slideId: string, message: string): void {
    if (disposed) return;
    focusMetadataErrors = { ...focusMetadataErrors, [slideId]: message };
  }

  function setFocusMetadataConflict(slideId: string, message: string): void {
    if (disposed) return;
    focusMetadataConflicts = { ...focusMetadataConflicts, [slideId]: message };
  }

  function clearFocusMetadataFeedback(slideId: string): void {
    if (slideId in focusMetadataErrors) {
      const remaining = withoutRecordKeys(focusMetadataErrors, slideId);
      focusMetadataErrors = remaining;
    }
    if (slideId in focusMetadataConflicts) {
      const remaining = withoutRecordKeys(focusMetadataConflicts, slideId);
      focusMetadataConflicts = remaining;
    }
    if (slideId in focusMetadataRetryActions) {
      const remaining = withoutRecordKeys(focusMetadataRetryActions, slideId);
      focusMetadataRetryActions = remaining;
    }
  }

  function rememberFocusMetadataRetry(
    slideId: string,
    action: FocusMetadataAction,
  ): void {
    if (disposed) return;
    focusMetadataRetryActions = {
      ...focusMetadataRetryActions,
      [slideId]: action,
    };
  }

  function invalidateDetailRead(slideId: string): void {
    detailReadTokens.set(slideId, ++nextReadToken);
    focusDetailRequests.delete(slideId);
    if (focusDetailLoadingKey === slideId) {
      focusDetailLoadingKey = null;
      detailLoadingToken = null;
    }
  }

  function forgetDetail(slideId: string): void {
    if (disposed) return;
    invalidateDetailRead(slideId);
    focusNodeDetails = withoutRecordKeys(focusNodeDetails, slideId);
  }

  function mergeFocusNodeDetail(slideId: string, detail: NodeDetail): void {
    if (disposed) return;
    invalidateDetailRead(slideId);
    focusNodeDetails = { ...focusNodeDetails, [slideId]: detail };
    options.onDetailMerged(slideId, detail);
  }

  function discardSlide(slideId: string): void {
    if (disposed) return;
    forgetDetail(slideId);
    focusEditDrafts = withoutRecordKeys(focusEditDrafts, slideId);
    focusEditorSuccesses = withoutRecordKeys(focusEditorSuccesses, slideId);
  }

  async function loadFocusNodeDetail(
    slide: FocusReviewSlide,
    force = false,
  ): Promise<NodeDetail | null> {
    if (disposed) return null;
    if (!force && focusNodeDetails[slide.slide_id])
      return focusNodeDetails[slide.slide_id];
    const existing = focusDetailRequests.get(slide.slide_id);
    if (existing && !force) return await existing.promise;
    const token = ++nextReadToken;
    detailReadTokens.set(slide.slide_id, token);
    const isCurrent = () =>
      !disposed && detailReadTokens.get(slide.slide_id) === token;
    focusDetailLoadingKey = slide.slide_id;
    detailLoadingToken = token;
    const request = (async (): Promise<NodeDetail | null> => {
      try {
        const detail = await options.request(`/nodes/${slide.node_id}`);
        if (!isCurrent()) return null;
        if (options.isUnavailable(slide, detail)) {
          await options.onUnavailable(slide);
          return null;
        }
        mergeFocusNodeDetail(slide.slide_id, detail);
        return detail;
      } catch (error) {
        if (!isCurrent()) return null;
        if (options.errorIsUnavailable(error)) {
          await options.onUnavailable(slide);
          return null;
        }
        setFocusEditorError(
          slide.slide_id,
          error instanceof Error
            ? error.message
            : t("Could not load this record for editing."),
        );
        return null;
      } finally {
        if (detailLoadingToken === token) {
          focusDetailLoadingKey = null;
          detailLoadingToken = null;
        }
      }
    })();
    focusDetailRequests.set(slide.slide_id, { token, promise: request });
    try {
      return await request;
    } finally {
      if (focusDetailRequests.get(slide.slide_id)?.token === token)
        focusDetailRequests.delete(slide.slide_id);
    }
  }

  function serializeFocusWrite<T>(
    slideId: string,
    write: () => Promise<T>,
  ): Promise<T | null> {
    const previous = focusWriteChains.get(slideId) ?? Promise.resolve();
    const next = previous
      .catch(() => undefined)
      .then(() => (disposed ? null : write()));
    const tracked = next.then(
      () => undefined,
      () => undefined,
    );
    focusWriteChains.set(slideId, tracked);
    return next.finally(() => {
      if (focusWriteChains.get(slideId) === tracked)
        focusWriteChains.delete(slideId);
    });
  }

  async function runFocusMutation<T>(
    slide: FocusReviewSlide,
    mutation: () => Promise<T>,
  ): Promise<T | null> {
    if (disposed || focusIsMutating(slide)) return null;
    focusMutatingSlideKeys = [...focusMutatingSlideKeys, slide.slide_id];
    try {
      const result = await serializeFocusWrite(slide.slide_id, mutation);
      return disposed ? null : result;
    } finally {
      focusMutatingSlideKeys = focusMutatingSlideKeys.filter(
        (key) => key !== slide.slide_id,
      );
    }
  }

  return {
    get nodeDetails(): Readonly<Record<string, NodeDetail>> {
      return focusNodeDetails;
    },
    get metadataRetryActions(): Readonly<Record<string, FocusMetadataAction>> {
      return focusMetadataRetryActions;
    },
    get detailLoadingKey(): string | null {
      return focusDetailLoadingKey;
    },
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
    forgetDetail,
    mergeFocusNodeDetail,
    discardSlide,
    loadFocusNodeDetail,
    runFocusMutation,
    dispose(): void {
      disposed = true;
      detailReadTokens.clear();
      focusDetailRequests.clear();
      focusWriteChains.clear();
      detailLoadingToken = null;
      focusDetailLoadingKey = null;
      focusNodeDetails = {};
      focusEditDrafts = {};
      focusEditorErrors = {};
      focusEditorConflicts = {};
      focusEditorSuccesses = {};
      focusMetadataErrors = {};
      focusMetadataConflicts = {};
      focusMetadataRetryActions = {};
      focusMutatingSlideKeys = [];
    },
  };
}
