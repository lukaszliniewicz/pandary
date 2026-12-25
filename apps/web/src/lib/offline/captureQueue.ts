import { get, writable } from "svelte/store";
import { authState } from "$lib/stores/auth";
import { sessionIdentity } from "$lib/sessionScope";
import { api, ApiError } from "$lib/api/client";
import { newUuid, sha256Hex } from "$lib/browserCrypto";
import { t } from "$lib/i18n";

export interface QueuedCaptureInput {
  workspaceId: string;
  destinationNodeId: string | null;
  nodeKindKey: string;
  provisionalName: string | null;
  note: string | null;
  barcodeValue: string | null;
  quantity: number | null;
  processingIntent: "none" | "pinned" | "default";
  /** The words ask for something to be done. */
  isRequest?: boolean;
  processingProfileRevisionId: string | null;
  files: File[];
}

interface QueuedFile {
  name: string;
  type: string;
  lastModified: number;
  blob: Blob;
  uploadId: string;
}

interface QueuedCapture {
  id: string;
  workspaceId: string;
  operationId: string;
  entryId: string;
  nodeId: string;
  observationId: string;
  destinationNodeId: string | null;
  nodeKindKey: string;
  provisionalName: string | null;
  note: string | null;
  barcodeValue: string | null;
  quantity?: number | null;
  processingIntent?: "none" | "pinned" | "default";
  isRequest?: boolean;
  processingProfileRevisionId: string | null;
  files: QueuedFile[];
  state: "queued" | "sending" | "failed";
  attempts: number;
  lastError: string | null;
  createdAt: string;
  /** The server created the record before it refused one of the files. */
  accepted?: boolean;
}

export interface CaptureProcessingSelection {
  processingIntent?: "none" | "pinned" | "default";
  processingProfileRevisionId: string | null;
}

export interface FailedCapture {
  id: string;
  provisionalName: string | null;
  note: string | null;
  createdAt: string;
  lastError: string | null;
  attempts: number;
  fileCount: number;
  firstImage: Blob | null;
  /** The catalogue record, when the server created it before refusing a file. */
  acceptedNodeId: string | null;
}

/** `gone`: another tab sent or discarded it. `kept`: it is no longer refused. */
export type DiscardOutcome = "discarded" | "gone" | "kept";

interface CaptureQueueState {
  queued: number;
  failed: number;
  failures: FailedCapture[];
  draining: boolean;
  lastError: string | null;
}

interface IngestionResponse {
  id: string;
  client_operation_id: string;
  entries: Array<{ id: string; node_id: string }>;
}

interface UploadResponse {
  id: string;
  client_upload_id: string;
  ingestion_entry_id: string | null;
  expected_sha256: string;
  expected_size: number;
  committed_size: number;
  status: string;
  upload_url: string | null;
}

const DATABASE_NAME = "pandary-offline";
const STORE_NAME = "captures";
const queue = writable<CaptureQueueState>({
  queued: 0,
  failed: 0,
  failures: [],
  draining: false,
  lastError: null,
});
export const captureQueueState = { subscribe: queue.subscribe };

let databasePromise: Promise<IDBDatabase> | null = null;
interface QueueOwner {
  workspaceId: string;
  identity: string;
  summaryRead: number;
  timer: number | null;
  online: () => void;
  unsubscribe: (() => void) | null;
}

let activeOwner: QueueOwner | null = null;
let drainPromise: Promise<void> | null = null;
interface PendingRetry {
  owner: QueueOwner;
  promise: Promise<void>;
}
let pendingRetry: PendingRetry | null = null;

function current(owner: QueueOwner): boolean {
  return (
    activeOwner === owner && sessionIdentity(get(authState)) === owner.identity
  );
}

class QueueScopeEnded extends Error {
  constructor() {
    super(
      t("Capture synchronization paused because the browser session changed."),
    );
  }
}

function requireCurrent(owner: QueueOwner): void {
  if (!current(owner)) throw new QueueScopeEnded();
}

function reportFailure(owner: QueueOwner, error: unknown): void {
  if (!current(owner)) return;
  queue.update((state) => ({
    ...state,
    lastError:
      error instanceof Error
        ? error.message
        : t("The capture queue is unavailable."),
  }));
}

function stopOwner(owner: QueueOwner): void {
  if (owner.timer !== null) window.clearInterval(owner.timer);
  owner.timer = null;
  window.removeEventListener("online", owner.online);
  owner.unsubscribe?.();
  owner.unsubscribe = null;
  if (pendingRetry?.owner === owner) pendingRetry = null;
  if (activeOwner !== owner) return;
  activeOwner = null;
  queue.set({
    queued: 0,
    failed: 0,
    failures: [],
    draining: false,
    lastError: null,
  });
}

function database(): Promise<IDBDatabase> {
  if (databasePromise) return databasePromise;
  databasePromise = new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(DATABASE_NAME, 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        const store = db.createObjectStore(STORE_NAME, { keyPath: "id" });
        store.createIndex("workspaceId", "workspaceId");
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () =>
      reject(request.error ?? new Error(t("Could not open the offline queue")));
  }).catch((error: unknown) => {
    databasePromise = null;
    throw error;
  });
  return databasePromise;
}

async function allCaptures(workspaceId: string): Promise<QueuedCapture[]> {
  const db = await database();
  return await new Promise((resolve, reject) => {
    const transaction = db.transaction(STORE_NAME, "readonly");
    const request = transaction
      .objectStore(STORE_NAME)
      .index("workspaceId")
      .getAll(workspaceId);
    request.onsuccess = () =>
      resolve(
        (request.result as QueuedCapture[]).sort((a, b) =>
          a.createdAt.localeCompare(b.createdAt),
        ),
      );
    request.onerror = () =>
      reject(request.error ?? new Error(t("Could not read the offline queue")));
  });
}

async function putCapture(capture: QueuedCapture): Promise<void> {
  const db = await database();
  await new Promise<void>((resolve, reject) => {
    const transaction = db.transaction(STORE_NAME, "readwrite");
    transaction.objectStore(STORE_NAME).put(capture);
    transaction.oncomplete = () => resolve();
    transaction.onerror = () =>
      reject(transaction.error ?? new Error(t("Could not save the capture")));
    transaction.onabort = () =>
      reject(transaction.error ?? new Error(t("Could not save the capture")));
  });
}

async function removeCapture(id: string): Promise<void> {
  const db = await database();
  await new Promise<void>((resolve, reject) => {
    const transaction = db.transaction(STORE_NAME, "readwrite");
    transaction.objectStore(STORE_NAME).delete(id);
    transaction.oncomplete = () => resolve();
    transaction.onerror = () =>
      reject(transaction.error ?? new Error(t("Could not clear the capture")));
    transaction.onabort = () =>
      reject(transaction.error ?? new Error(t("Could not clear the capture")));
  });
}

async function claimCaptureForSending(
  id: string,
  workspaceId: string,
): Promise<QueuedCapture | null> {
  const db = await database();
  return await new Promise<QueuedCapture | null>((resolve, reject) => {
    const transaction = db.transaction(STORE_NAME, "readwrite");
    const store = transaction.objectStore(STORE_NAME);
    const request = store.get(id);
    let claimed: QueuedCapture | null = null;
    request.onsuccess = () => {
      const capture = request.result as QueuedCapture | undefined;
      if (
        !capture ||
        capture.workspaceId !== workspaceId ||
        capture.state === "failed"
      )
        return;
      capture.state = "sending";
      capture.attempts += 1;
      capture.lastError = null;
      store.put(capture);
      claimed = capture;
    };
    transaction.oncomplete = () => resolve(claimed);
    transaction.onerror = () =>
      reject(transaction.error ?? new Error(t("Could not claim the capture")));
    transaction.onabort = () =>
      reject(transaction.error ?? new Error(t("Could not claim the capture")));
  });
}

async function updateCaptureAfterFailure(
  { id, workspaceId, accepted }: QueuedCapture,
  state: "queued" | "failed",
  lastError: string,
): Promise<boolean> {
  const db = await database();
  return await new Promise<boolean>((resolve, reject) => {
    const transaction = db.transaction(STORE_NAME, "readwrite");
    const store = transaction.objectStore(STORE_NAME);
    const request = store.get(id);
    let updated = false;
    request.onsuccess = () => {
      const capture = request.result as QueuedCapture | undefined;
      if (!capture || capture.workspaceId !== workspaceId) return;
      capture.state = state;
      capture.lastError = lastError;
      if (accepted) capture.accepted = true;
      store.put(capture);
      updated = true;
    };
    transaction.oncomplete = () => resolve(updated);
    transaction.onerror = () =>
      reject(transaction.error ?? new Error(t("Could not update the capture")));
    transaction.onabort = () =>
      reject(transaction.error ?? new Error(t("Could not update the capture")));
  });
}

async function resetCaptureForRetry(id: string): Promise<void> {
  const db = await database();
  await new Promise<void>((resolve, reject) => {
    const transaction = db.transaction(STORE_NAME, "readwrite");
    const store = transaction.objectStore(STORE_NAME);
    const request = store.get(id);
    request.onsuccess = () => {
      const capture = request.result as QueuedCapture | undefined;
      if (!capture || capture.state === "sending") return;
      let changed = false;
      if (capture.state === "failed") {
        capture.state = "queued";
        changed = true;
      }
      if (capture.lastError !== null) {
        capture.lastError = null;
        changed = true;
      }
      if (changed) store.put(capture);
    };
    transaction.oncomplete = () => resolve();
    transaction.onerror = () =>
      reject(transaction.error ?? new Error(t("Could not reset the capture")));
    transaction.onabort = () =>
      reject(transaction.error ?? new Error(t("Could not reset the capture")));
  });
}

function failedCaptureSummary(capture: QueuedCapture): FailedCapture {
  const firstImage = capture.files.find((file) =>
    file.type.startsWith("image/"),
  );
  return {
    id: capture.id,
    provisionalName: capture.provisionalName,
    note: capture.note,
    createdAt: capture.createdAt,
    lastError: capture.lastError,
    attempts: capture.attempts,
    fileCount: capture.files.length,
    firstImage: firstImage?.blob ?? null,
    acceptedNodeId: capture.accepted ? capture.nodeId : null,
  };
}

async function updateSummary(
  owner: QueueOwner,
  lastError: string | null = null,
): Promise<void> {
  const read = ++owner.summaryRead;
  try {
    requireCurrent(owner);
    const captures = await allCaptures(owner.workspaceId);
    if (!current(owner) || read !== owner.summaryRead) return;
    const failedCaptures = captures.filter(
      (capture) => capture.state === "failed",
    );
    queue.update((state) => ({
      ...state,
      queued: captures.length,
      failed: failedCaptures.length,
      failures: failedCaptures.map(failedCaptureSummary),
      lastError,
    }));
  } catch (error) {
    if (read === owner.summaryRead) reportFailure(owner, error);
  }
}

/** Rejects when the browser's storage fails; the capture is then still there. */
export async function discardFailedCapture(
  id: string,
): Promise<DiscardOutcome> {
  const owner = activeOwner;
  if (!owner || !current(owner)) return "kept";
  const db = await database();
  if (!current(owner)) return "kept";
  const outcome = await new Promise<DiscardOutcome>((resolve, reject) => {
    const transaction = db.transaction(STORE_NAME, "readwrite");
    const store = transaction.objectStore(STORE_NAME);
    const request = store.get(id);
    let result: DiscardOutcome = "kept";
    request.onsuccess = () => {
      const capture = request.result as QueuedCapture | undefined;
      if (!capture) {
        result = "gone";
      } else if (
        current(owner) &&
        capture.state === "failed" &&
        capture.workspaceId === owner.workspaceId
      ) {
        store.delete(id);
        result = "discarded";
      }
    };
    transaction.oncomplete = () => resolve(result);
    transaction.onerror = () =>
      reject(
        transaction.error ?? new Error(t("Could not discard the capture")),
      );
    transaction.onabort = () =>
      reject(
        transaction.error ?? new Error(t("Could not discard the capture")),
      );
  });
  // Another tab may have changed the list, so it is read again whatever happened.
  if (current(owner)) await updateSummary(owner);
  return outcome;
}

function workspaceChanged(error: unknown): boolean {
  if (error instanceof QueueScopeEnded) return true;
  if (!(error instanceof ApiError) || error.status !== 409) return false;
  const outer = error.detail;
  const detail =
    outer && typeof outer === "object" && "detail" in outer
      ? outer.detail
      : outer;
  return Boolean(
    detail &&
    typeof detail === "object" &&
    "code" in detail &&
    detail.code === "workspace_context_mismatch",
  );
}

/**
 * Whether the server refused this capture. A lost connection, a server fault or an
 * answer about the session (401, 403) says nothing about the capture, so it waits.
 */
function refused(error: unknown, owner: QueueOwner): boolean {
  return (
    current(owner) &&
    error instanceof ApiError &&
    error.status < 500 &&
    ![401, 403, 408, 429].includes(error.status) &&
    !workspaceChanged(error)
  );
}

function captureKind(capture: QueuedCapture): string {
  const hasImages = capture.files.some((file) =>
    file.type.startsWith("image/"),
  );
  const hasAudio = capture.files.some((file) => file.type.startsWith("audio/"));
  const evidenceKinds =
    Number(hasImages) + Number(hasAudio) + Number(Boolean(capture.note));
  if (evidenceKinds > 1) return "mixed";
  if (hasImages) return "photo";
  if (hasAudio) return "audio";
  if (capture.barcodeValue) return "barcode";
  if (capture.note) return "note";
  return "import";
}

export function captureProcessingRequest(capture: CaptureProcessingSelection): {
  processing_intent?: "none" | "pinned" | "default";
  processing_profile_revision_id: string | null;
} {
  // Queue records written before explicit intent must retain their exact legacy wire
  // shape as well as their meaning. A prior request may have committed before its
  // acknowledgement was lost, so adding even an equivalent field would change the
  // server's idempotency digest on retry after upgrade.
  if (capture.processingIntent === undefined) {
    return {
      processing_profile_revision_id: capture.processingProfileRevisionId,
    };
  }
  const intent = capture.processingIntent;
  return {
    processing_intent: intent,
    processing_profile_revision_id:
      intent === "pinned" ? capture.processingProfileRevisionId : null,
  };
}

async function sendCapture(
  capture: QueuedCapture,
  owner: QueueOwner,
): Promise<void> {
  requireCurrent(owner);
  const headers = { "X-Pandary-Workspace-Id": capture.workspaceId };
  const processing = captureProcessingRequest(capture);
  const batch = await api<IngestionResponse>("/ingestion-batches", {
    method: "POST",
    headers: { ...headers, "Idempotency-Key": capture.operationId },
    json: {
      id: capture.id,
      client_operation_id: capture.operationId,
      destination_node_id: capture.destinationNodeId,
      ...processing,
      mode: capture.destinationNodeId ? "fill_destination" : "loose_item",
      entries: [
        {
          id: capture.entryId,
          client_entry_id: capture.entryId,
          node_id: capture.nodeId,
          observation_id: capture.observationId,
          kind: captureKind(capture),
          node_kind_key: capture.nodeKindKey,
          destination_node_id: capture.destinationNodeId,
          provisional_name: capture.provisionalName,
          note: capture.note,
          barcode_value: capture.barcodeValue,
          expected_upload_count: capture.files.length,
          ...(capture.isRequest ? { is_request: true } : {}),
          quantity: capture.quantity ?? null,
          captured_at: capture.createdAt,
          media_asset_ids: [],
        },
      ],
    },
  });
  requireCurrent(owner);
  if (
    batch.id !== capture.id ||
    batch.client_operation_id !== capture.operationId ||
    batch.entries?.length !== 1 ||
    batch.entries[0]?.id !== capture.entryId ||
    batch.entries[0]?.node_id !== capture.nodeId
  ) {
    throw new Error(
      t("The capture acceptance receipt could not be confirmed."),
    );
  }
  capture.accepted = true;
  const serverEntryId = capture.entryId;
  for (const file of capture.files) {
    requireCurrent(owner);
    const digest = await sha256Hex(file.blob);
    requireCurrent(owner);
    const manifest = await api<UploadResponse>("/media/uploads", {
      method: "POST",
      headers,
      json: {
        client_upload_id: file.uploadId,
        ingestion_entry_id: serverEntryId,
        expected_sha256: digest,
        expected_size: file.blob.size,
        mime_type: file.type || "application/octet-stream",
      },
    });
    requireCurrent(owner);
    if (
      typeof manifest.id !== "string" ||
      !/^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/i.test(
        manifest.id,
      ) ||
      manifest.client_upload_id !== file.uploadId ||
      manifest.ingestion_entry_id !== serverEntryId ||
      manifest.expected_sha256 !== digest ||
      manifest.expected_size !== file.blob.size ||
      !["pending", "committed"].includes(manifest.status) ||
      (manifest.status === "committed" &&
        manifest.committed_size !== file.blob.size)
    ) {
      throw new Error(
        t("The media acceptance receipt could not be confirmed."),
      );
    }
    if (manifest.status === "committed") continue;
    if (manifest.upload_url !== `/api/v1/media/uploads/${manifest.id}`) {
      throw new Error(
        t("The media upload destination could not be confirmed."),
      );
    }
    const committed = await api<UploadResponse>(manifest.upload_url, {
      method: "PUT",
      headers: { ...headers, "Content-Type": file.type },
      body: file.blob,
    });
    requireCurrent(owner);
    if (
      committed.id !== manifest.id ||
      committed.status !== "committed" ||
      committed.client_upload_id !== file.uploadId ||
      committed.ingestion_entry_id !== serverEntryId ||
      committed.expected_sha256 !== digest ||
      committed.expected_size !== file.blob.size ||
      committed.committed_size !== file.blob.size
    ) {
      throw new Error(t("The media upload receipt could not be confirmed."));
    }
  }
}

export async function enqueueCapture(
  input: QueuedCaptureInput,
): Promise<string> {
  const capture: QueuedCapture = {
    id: newUuid(),
    workspaceId: input.workspaceId,
    operationId: newUuid(),
    entryId: newUuid(),
    nodeId: newUuid(),
    observationId: newUuid(),
    destinationNodeId: input.destinationNodeId,
    nodeKindKey: input.nodeKindKey,
    provisionalName: input.provisionalName,
    note: input.note,
    barcodeValue: input.barcodeValue,
    quantity: input.quantity,
    processingIntent: input.processingIntent,
    ...(input.isRequest ? { isRequest: true } : {}),
    processingProfileRevisionId: input.processingProfileRevisionId,
    files: input.files.map((file) => ({
      name: file.name,
      type: file.type,
      lastModified: file.lastModified,
      blob: file,
      uploadId: newUuid(),
    })),
    state: "queued",
    attempts: 0,
    lastError: null,
    createdAt: new Date().toISOString(),
  };
  const owner = activeOwner;
  await putCapture(capture);
  // The local transaction is the receipt. Background summary/sync failures must
  // never turn an already-committed capture into a failed enqueue and a new ID.
  if (owner && owner.workspaceId === input.workspaceId && current(owner)) {
    void updateSummary(owner).then(() => drainCaptureQueue(owner));
  }
  return capture.nodeId;
}

async function drainCaptureQueue(
  owner = activeOwner,
  resetFailed = false,
): Promise<void> {
  if (
    !owner ||
    !current(owner) ||
    drainPromise ||
    (!navigator.onLine && !resetFailed)
  )
    return drainPromise ?? Promise.resolve();
  const flight = (async () => {
    queue.update((state) => ({ ...state, draining: true, lastError: null }));
    try {
      const captures = await allCaptures(owner.workspaceId);
      requireCurrent(owner);
      if (resetFailed) {
        for (const capture of captures) {
          requireCurrent(owner);
          await resetCaptureForRetry(capture.id);
        }
        await updateSummary(owner);
      }
      if (!navigator.onLine) return;
      const waiting = (
        resetFailed ? await allCaptures(owner.workspaceId) : captures
      ).filter((record) => record.state !== "failed");
      // Least tried first, so one that keeps failing cannot hold up the others.
      waiting.sort((a, b) => a.attempts - b.attempts);
      requireCurrent(owner);
      let problem: string | null = null;
      for (const capture of waiting) {
        requireCurrent(owner);
        const claimed = await claimCaptureForSending(
          capture.id,
          owner.workspaceId,
        );
        if (!claimed) continue;
        try {
          requireCurrent(owner);
          await sendCapture(claimed, owner);
          requireCurrent(owner);
          await removeCapture(claimed.id);
        } catch (error) {
          const message =
            error instanceof Error
              ? error.message
              : t("Capture could not be sent");
          const isRefused = refused(error, owner);
          if (
            await updateCaptureAfterFailure(
              claimed,
              isRefused ? "failed" : "queued",
              message,
            )
          )
            problem = message;
          await updateSummary(owner, problem);
          if (isRefused) continue;
          break;
        }
        await updateSummary(owner, problem);
      }
    } catch (error) {
      reportFailure(owner, error);
    }
  })().finally(() => {
    if (drainPromise === flight) drainPromise = null;
    if (current(owner))
      queue.update((state) => ({ ...state, draining: false }));
    // A replacement scope may have tried to start while the old flight was
    // settling. Its original records can now drain under its own authority.
    if (activeOwner && activeOwner !== owner && current(activeOwner)) {
      void drainCaptureQueue(activeOwner);
    }
  });
  drainPromise = flight;
  return flight;
}

export async function retryCaptureQueue(
  workspaceId = activeOwner?.workspaceId,
): Promise<void> {
  const owner = activeOwner;
  if (!owner || owner.workspaceId !== workspaceId || !current(owner)) return;
  if (!drainPromise) {
    await drainCaptureQueue(owner, true);
    return;
  }
  if (pendingRetry?.owner === owner) {
    await pendingRetry.promise;
    return;
  }
  const entry: PendingRetry = { owner, promise: Promise.resolve() };
  entry.promise = (async () => {
    try {
      while (drainPromise !== null) {
        if (!current(owner)) return;
        await drainPromise;
      }
      if (!current(owner)) return;
      if (pendingRetry === entry) pendingRetry = null;
      await drainCaptureQueue(owner, true);
    } finally {
      if (pendingRetry === entry) pendingRetry = null;
    }
  })();
  pendingRetry = entry;
  await entry.promise;
}

export function initializeCaptureQueue(workspaceId: string): () => void {
  if (activeOwner) stopOwner(activeOwner);
  const state = get(authState);
  const identity = sessionIdentity(state);
  if (
    state.status !== "authenticated" ||
    state.session.workspace_id !== workspaceId ||
    !identity
  )
    return () => {};
  const owner: QueueOwner = {
    workspaceId,
    identity,
    summaryRead: 0,
    timer: null,
    unsubscribe: null,
    online: () => {
      void drainCaptureQueue(owner);
    },
  };
  activeOwner = owner;
  owner.unsubscribe = authState.subscribe((value) => {
    if (sessionIdentity(value) !== identity) stopOwner(owner);
  });
  window.addEventListener("online", owner.online);
  owner.timer = window.setInterval(owner.online, 12_000);
  void updateSummary(owner).then(() => drainCaptureQueue(owner));
  return () => stopOwner(owner);
}
