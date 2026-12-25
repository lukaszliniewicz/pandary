import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IDBDatabase, IDBFactory, IDBObjectStore } from "fake-indexeddb";
import { get, writable } from "svelte/store";
import type { AuthState } from "$lib/stores/auth";
import type { ApiRequest } from "$lib/api/client";
import type { QueuedCaptureInput } from "./captureQueue";

const { apiMock, hashMock, uuidMock } = vi.hoisted(() => ({
  apiMock: vi.fn(),
  hashMock: vi.fn(),
  uuidMock: vi.fn(),
}));
vi.mock("$lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("$lib/api/client")>()),
  api: apiMock,
}));
vi.mock("$lib/browserCrypto", () => ({
  newUuid: uuidMock,
  sha256Hex: hashMock,
}));

let subject: typeof import("./captureQueue");
const session = (
  workspace = "a",
  id = `session-${workspace}`,
  role: "member" | "owner" = "member",
): AuthState => ({
  status: "authenticated",
  bootstrapped: true,
  bootstrapTokenRequired: false,
  bootstrapAvailable: false,
  bootstrapState: "bootstrapped",
  bootstrapExpiresAt: null,
  installationId: "test",
  canonicalOrigin: "http://test",
  session: {
    account_id: "account",
    workspace_id: workspace,
    session_id: id,
    device_id: `device-${workspace}`,
    role,
    client_kind: "web",
    expires_at: "2027-01-01",
    account: {
      id: "account",
      email: "test@example.test",
      display_name: "Test",
      must_change_password: false,
    },
    workspace: { id: workspace, name: workspace, slug: workspace },
  },
});
let auth = writable<AuthState>(session());
let online: { onLine: boolean };
let browser: EventTarget & {
  setInterval: ReturnType<typeof vi.fn>;
  clearInterval: ReturnType<typeof vi.fn>;
};
let cleanups: Array<() => void>;
const input = (workspaceId = "a", files: File[] = []): QueuedCaptureInput => ({
  workspaceId,
  destinationNodeId: null,
  nodeKindKey: "item",
  provisionalName: "Toolbox",
  note: "Captured note",
  barcodeValue: null,
  quantity: 2,
  processingIntent: "none",
  processingProfileRevisionId: null,
  files,
});
interface StoredCapture {
  id: string;
  nodeId: string;
  operationId: string;
  entryId: string;
  workspaceId: string;
  state: string;
  attempts: number;
  provisionalName?: string | null;
  note?: string | null;
  lastError?: string | null;
  createdAt?: string;
  processingIntent?: string;
  files: Array<{
    blob: Blob;
    uploadId: string;
    name?: string;
    type?: string;
    lastModified?: number;
  }>;
}
interface BatchPayload {
  id: string;
  client_operation_id: string;
  entries: Array<{ id: string; node_id: string }>;
}
interface ManifestPayload {
  client_upload_id: string;
  ingestion_entry_id: string;
  expected_sha256: string;
  expected_size: number;
}
const uploadId = "00000000-0000-4000-8000-000000000099";
let manifest: ManifestPayload | null;
const batchReceipt = (options: ApiRequest) => {
  const body = options.json as BatchPayload;
  return {
    id: body.id,
    client_operation_id: body.client_operation_id,
    entries: body.entries,
  };
};
const uploadReceipt = (status = "pending") => ({
  id: uploadId,
  ...manifest,
  status,
  upload_url:
    status === "committed" ? null : `/api/v1/media/uploads/${uploadId}`,
  committed_size: status === "committed" ? manifest?.expected_size : 0,
});
const state = () => get(subject.captureQueueState);
function start(workspace = "a") {
  const cleanup = subject.initializeCaptureQueue(workspace);
  cleanups.push(cleanup);
  return cleanup;
}
function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
async function records(): Promise<StoredCapture[]> {
  const request = indexedDB.open("pandary-offline", 1);
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    return await new Promise((resolve, reject) => {
      const read = db
        .transaction("captures", "readonly")
        .objectStore("captures")
        .getAll();
      read.onsuccess = () => resolve(read.result as StoredCapture[]);
      read.onerror = () => reject(read.error);
    });
  } finally {
    db.close();
  }
}
async function stage(files: File[] = []) {
  start();
  await vi.waitFor(() => expect(state().lastError).toBeNull());
  const id = await subject.enqueueCapture(input("a", files));
  await vi.waitFor(() => expect(state().queued).toBe(1));
  return id;
}
async function saveRecord(record: StoredCapture) {
  const request = indexedDB.open("pandary-offline", 1);
  const db = await new Promise<IDBDatabase>((resolve) => {
    request.onsuccess = () => resolve(request.result);
  });
  try {
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction("captures", "readwrite");
      tx.objectStore("captures").put(record);
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}
async function deleteRecord(id: string) {
  const request = indexedDB.open("pandary-offline", 1);
  const db = await new Promise<IDBDatabase>((resolve) => {
    request.onsuccess = () => resolve(request.result);
  });
  try {
    await new Promise<void>((resolve, reject) => {
      const tx = db.transaction("captures", "readwrite");
      tx.objectStore("captures").delete(id);
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}
function failedRecord(
  id: string,
  overrides: Partial<StoredCapture> = {},
): StoredCapture {
  return {
    id,
    nodeId: `node-${id}`,
    operationId: `operation-${id}`,
    entryId: `entry-${id}`,
    workspaceId: "a",
    state: "failed",
    attempts: 2,
    provisionalName: `Item ${id}`,
    note: `Note ${id}`,
    lastError: `Rejected ${id}`,
    createdAt: "2026-01-01T00:00:00.000Z",
    files: [],
    ...overrides,
  };
}
async function prepareQueue(): Promise<void> {
  start();
  await vi.waitFor(() => expect(state().lastError).toBeNull());
  await subject.enqueueCapture(input());
  await vi.waitFor(() => expect(state().queued).toBe(1));
}
beforeEach(async () => {
  vi.resetModules();
  apiMock.mockReset();
  hashMock.mockReset();
  uuidMock.mockReset();
  let id = 0;
  uuidMock.mockImplementation(
    () => `00000000-0000-4000-8000-${String(++id).padStart(12, "0")}`,
  );
  hashMock.mockResolvedValue("verified-hash");
  manifest = null;
  cleanups = [];
  auth = writable<AuthState>(session());
  vi.doMock("$lib/stores/auth", () => ({ authState: auth }));
  online = { onLine: false };
  browser = Object.assign(new EventTarget(), {
    setInterval: vi.fn(() => ++id),
    clearInterval: vi.fn(),
  });
  vi.stubGlobal("window", browser);
  vi.stubGlobal("navigator", online);
  vi.stubGlobal("indexedDB", new IDBFactory());
  apiMock.mockImplementation(async (path: string, options: ApiRequest) => {
    if (path === "/ingestion-batches") return batchReceipt(options);
    if (path === "/media/uploads") {
      manifest = options.json as ManifestPayload;
      return uploadReceipt();
    }
    return uploadReceipt("committed");
  });
  subject = await import("./captureQueue");
});
afterEach(() => {
  cleanups.forEach((cleanup) => cleanup());
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("capture processing request", () => {
  it("preserves no-AI, pinned, default and legacy wire shapes", () => {
    expect(
      subject.captureProcessingRequest({
        processingIntent: "none",
        processingProfileRevisionId: null,
      }),
    ).toEqual({
      processing_intent: "none",
      processing_profile_revision_id: null,
    });
    expect(
      subject.captureProcessingRequest({
        processingIntent: "pinned",
        processingProfileRevisionId: "revision-7",
      }),
    ).toEqual({
      processing_intent: "pinned",
      processing_profile_revision_id: "revision-7",
    });
    expect(
      subject.captureProcessingRequest({
        processingIntent: "default",
        processingProfileRevisionId: "discarded",
      }),
    ).toEqual({
      processing_intent: "default",
      processing_profile_revision_id: null,
    });
    expect(
      subject.captureProcessingRequest({
        processingProfileRevisionId: "legacy-revision",
      }),
    ).toEqual({ processing_profile_revision_id: "legacy-revision" });
  });
});
describe("durable staging and sync ownership", () => {
  it("returns the committed node receipt even when the later summary read fails", async () => {
    await stage();
    const transaction = IDBDatabase.prototype.transaction;
    vi.spyOn(IDBDatabase.prototype, "transaction").mockImplementation(function (
      this: IDBDatabase,
      ...args
    ) {
      if (args[1] === "readonly") throw new Error("Summary unavailable");
      return transaction.apply(this, args);
    });
    const id = await subject.enqueueCapture(input());
    await vi.waitFor(() =>
      expect(state().lastError).toBe("Summary unavailable"),
    );
    vi.restoreAllMocks();
    expect((await records()).map((row) => row.nodeId)).toContain(id);
    expect(await records()).toHaveLength(2);
    expect(apiMock).not.toHaveBeenCalled();
  });
  it("rejects before commit without leaving a new capture", async () => {
    await stage();
    const transaction = IDBDatabase.prototype.transaction;
    vi.spyOn(IDBDatabase.prototype, "transaction").mockImplementation(function (
      this: IDBDatabase,
      ...args
    ) {
      if (args[1] === "readwrite") throw new Error("Storage full");
      return transaction.apply(this, args);
    });
    await expect(subject.enqueueCapture(input())).rejects.toThrow(
      "Storage full",
    );
    vi.restoreAllMocks();
    expect(await records()).toHaveLength(1);
  });
  it("fences batch, manifest and binary requests and clears only a matching complete receipt", async () => {
    await stage([new File(["evidence"], "photo.jpg", { type: "image/jpeg" })]);
    online.onLine = true;
    await subject.retryCaptureQueue();
    expect(await records()).toHaveLength(0);
    expect(apiMock.mock.calls.map(([path]) => path)).toEqual([
      "/ingestion-batches",
      "/media/uploads",
      `/api/v1/media/uploads/${uploadId}`,
    ]);
    for (const [, options] of apiMock.mock.calls)
      expect(options.headers["X-Pandary-Workspace-Id"]).toBe("a");
    expect(state()).toEqual({
      queued: 0,
      failed: 0,
      failures: [],
      draining: false,
      lastError: null,
    });
  });
  it.each([408, 503, "network"])(
    "replays original IDs/key/body after unknown outcome %s",
    async (failure) => {
      await stage();
      const first = (await records())[0]!;
      delete first.processingIntent;
      await saveRecord(first);
      const { ApiError } = await import("$lib/api/client");
      apiMock.mockRejectedValueOnce(
        typeof failure === "number"
          ? new ApiError("Unknown", failure, null)
          : new Error("Lost response"),
      );
      online.onLine = true;
      await subject.retryCaptureQueue();
      expect((await records())[0]).toMatchObject({
        id: first.id,
        state: "queued",
      });
      const original = apiMock.mock.calls[0];
      expect(original?.[1].json).not.toHaveProperty("processing_intent");
      await subject.retryCaptureQueue();
      expect(apiMock.mock.calls[1]).toEqual(original);
      expect(await records()).toHaveLength(0);
    },
  );
  it("keeps workspace-context conflict queued and catches background/explicit retry I/O errors", async () => {
    await stage();
    online.onLine = true;
    const { ApiError } = await import("$lib/api/client");
    apiMock.mockRejectedValueOnce(
      new ApiError("Workspace changed", 409, {
        detail: { code: "workspace_context_mismatch" },
      }),
    );
    await subject.retryCaptureQueue();
    expect((await records())[0]).toMatchObject({ state: "queued" });
    const transaction = IDBDatabase.prototype.transaction;
    vi.spyOn(IDBDatabase.prototype, "transaction").mockImplementation(function (
      this: IDBDatabase,
      ...args
    ) {
      if (args[1] === "readonly") throw new Error("Queue read failed");
      return transaction.apply(this, args);
    });
    await expect(subject.retryCaptureQueue()).resolves.toBeUndefined();
    expect(state().lastError).toBe("Queue read failed");
    browser.dispatchEvent(new Event("online"));
    await vi.waitFor(() => expect(state().draining).toBe(false));
    vi.restoreAllMocks();
    await subject.retryCaptureQueue();
    expect(await records()).toHaveLength(0);
  });
  it("keeps ordinary rejected captures failed until an explicit retry, including offline retry", async () => {
    await stage();
    online.onLine = true;
    const { ApiError } = await import("$lib/api/client");
    apiMock.mockRejectedValueOnce(new ApiError("Bad destination", 422, null));
    await subject.retryCaptureQueue();
    expect((await records())[0]).toMatchObject({ state: "failed" });
    browser.dispatchEvent(new Event("online"));
    await vi.waitFor(() => expect(state().draining).toBe(false));
    expect(apiMock).toHaveBeenCalledTimes(1);
    online.onLine = false;
    await subject.retryCaptureQueue();
    expect((await records())[0]).toMatchObject({ state: "queued" });
    expect(apiMock).toHaveBeenCalledTimes(1);
  });
  it.each(["batch", "hash", "manifest", "put"])(
    "pauses original capture at a session change during %s",
    async (step) => {
      await stage([
        new File(["evidence"], "photo.jpg", { type: "image/jpeg" }),
      ]);
      const gate = deferred<unknown>();
      const original = apiMock.getMockImplementation()!;
      if (step === "hash") hashMock.mockReturnValueOnce(gate.promise);
      else
        apiMock.mockImplementation((path: string, options: ApiRequest) => {
          const target =
            step === "batch"
              ? "/ingestion-batches"
              : step === "manifest"
                ? "/media/uploads"
                : `/api/v1/media/uploads/${uploadId}`;
          if (path === target) {
            if (step === "manifest") manifest = options.json as ManifestPayload;
            return gate.promise;
          }
          return original(path, options);
        });
      online.onLine = true;
      const drain = subject.retryCaptureQueue();
      await vi.waitFor(() =>
        expect(step === "hash" ? hashMock : apiMock).toHaveBeenCalledTimes(
          step === "put" ? 3 : step === "manifest" ? 2 : 1,
        ),
      );
      auth.set(session("a", "replacement", "owner"));
      gate.resolve(
        step === "hash"
          ? "verified-hash"
          : step === "batch"
            ? batchReceipt(apiMock.mock.calls[0]![1])
            : uploadReceipt(step === "put" ? "committed" : "pending"),
      );
      await drain;
      expect(apiMock).toHaveBeenCalledTimes(
        step === "put" ? 3 : step === "manifest" ? 2 : 1,
      );
      expect((await records())[0]).toMatchObject({
        workspaceId: "a",
        state: "queued",
      });
      expect(state()).toEqual({
        queued: 0,
        failed: 0,
        failures: [],
        draining: false,
        lastError: null,
      });
    },
  );
  it("stops before any batch when scope changes during the queue read", async () => {
    await stage();
    online.onLine = true;
    const drain = subject.retryCaptureQueue();
    auth.set(session("b"));
    await drain;
    expect(apiMock).not.toHaveBeenCalled();
    expect(await records()).toHaveLength(1);
  });
  it("replays stable file IDs after a lost upload receipt and accepts committed deduplication", async () => {
    await stage([new File(["evidence"], "photo.jpg", { type: "image/jpeg" })]);
    let serverCommitted = false;
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options: ApiRequest) => {
      if (path.startsWith("/api/")) {
        serverCommitted = true;
        throw new Error("Upload receipt lost");
      }
      const result = await original(path, options);
      return path === "/media/uploads" && serverCommitted
        ? uploadReceipt("committed")
        : result;
    });
    online.onLine = true;
    await subject.retryCaptureQueue();
    expect((await records())[0]).toMatchObject({ state: "queued" });
    await subject.retryCaptureQueue();
    expect(apiMock.mock.calls[3]).toEqual(apiMock.mock.calls[0]);
    expect(apiMock.mock.calls[4]).toEqual(apiMock.mock.calls[1]);
    expect(
      apiMock.mock.calls.filter(([path]) => path.startsWith("/api/")),
    ).toHaveLength(1);
    expect(await records()).toHaveLength(0);
  });
  it.each(["resolve", "reject"])(
    "starts the new workspace after old flight %s without old publication",
    async (outcome) => {
      const oldCleanup = start();
      await subject.enqueueCapture(input());
      await subject.enqueueCapture(input("b"));
      await vi.waitFor(() => expect(state().queued).toBe(1));
      const gate = deferred<unknown>();
      apiMock.mockReturnValueOnce(gate.promise);
      online.onLine = true;
      const oldFlight = subject.retryCaptureQueue();
      await vi.waitFor(() => expect(apiMock).toHaveBeenCalledOnce());
      const oldRequest = apiMock.mock.calls[0]![1];
      auth.set(session("b"));
      start("b");
      oldCleanup();
      if (outcome === "resolve") gate.resolve(batchReceipt(oldRequest));
      else gate.reject(new Error("Old network error"));
      await oldFlight;
      await vi.waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
      await vi.waitFor(() =>
        expect(state()).toEqual({
          queued: 0,
          failed: 0,
          failures: [],
          draining: false,
          lastError: null,
        }),
      );
      expect((await records()).map((row) => row.workspaceId)).toEqual(["a"]);
      expect(apiMock.mock.calls[1]![1].headers["X-Pandary-Workspace-Id"]).toBe(
        "b",
      );
    },
  );
  it.each(["batch", "manifest", "destination", "commit", "upload-identity"])(
    "retains evidence for malformed %s success",
    async (step) => {
      await stage([
        new File(["evidence"], "photo.jpg", { type: "image/jpeg" }),
      ]);
      const original = apiMock.getMockImplementation()!;
      apiMock.mockImplementation(async (path: string, options: ApiRequest) => {
        const result = await original(path, options);
        if (path === "/ingestion-batches" && step === "batch")
          return { ...result, entries: [] };
        if (path === "/media/uploads" && step === "manifest")
          return { ...result, status: "missing" };
        if (path === "/media/uploads" && step === "destination")
          return { ...result, upload_url: "https://foreign.example/upload" };
        if (path === "/media/uploads" && step === "upload-identity")
          return { ...result, client_upload_id: "other-file" };
        if (path.startsWith("/api/") && step === "commit")
          return { ...result, status: "pending" };
        return result;
      });
      online.onLine = true;
      await subject.retryCaptureQueue();
      expect((await records())[0]).toMatchObject({ state: "queued" });
      expect(state().lastError).toMatch(/could not be confirmed/);
    },
  );
  it("owns cleanup, subscriptions and timers per initialization and emits no work after cleanup", async () => {
    const remove = vi.spyOn(browser, "removeEventListener");
    const first = start(),
      second = start();
    const secondTimer = browser.setInterval.mock.results[1]!.value;
    first();
    expect(browser.clearInterval).not.toHaveBeenCalledWith(secondTimer);
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().queued).toBe(1));
    second();
    online.onLine = true;
    browser.dispatchEvent(new Event("online"));
    await subject.retryCaptureQueue();
    expect(apiMock).not.toHaveBeenCalled();
    expect(browser.clearInterval).toHaveBeenCalledWith(secondTimer);
    expect(remove).toHaveBeenCalledTimes(3);
    expect(state()).toEqual({
      queued: 0,
      failed: 0,
      failures: [],
      draining: false,
      lastError: null,
    });
  });
});
describe("failed capture recovery", () => {
  it("lists failed captures with their error and clears them when the owner changes or signs out", async () => {
    const photo = new File(["photo"], "photo.jpg", { type: "image/jpeg" });
    await stage([photo]);
    const id = (await records())[0]!.id;
    online.onLine = true;
    const { ApiError } = await import("$lib/api/client");
    apiMock.mockRejectedValueOnce(new ApiError("Bad destination", 422, null));
    await subject.retryCaptureQueue();
    expect(state().failed).toBe(1);
    expect(state().failures).toHaveLength(1);
    expect(state().failures[0]).toMatchObject({
      id,
      provisionalName: "Toolbox",
      note: "Captured note",
      createdAt: expect.any(String),
      lastError: "Bad destination",
      attempts: 1,
      fileCount: 1,
    });
    expect(state().failures[0]!.firstImage).toBeInstanceOf(Blob);
    expect(state().failures[0]!.firstImage?.size).toBe(photo.size);

    auth.set(session("b"));
    expect(state()).toEqual({
      queued: 0,
      failed: 0,
      failures: [],
      draining: false,
      lastError: null,
    });

    start("b");
    await vi.waitFor(() => expect(state().lastError).toBeNull());
    await saveRecord(failedRecord("signed-out-failure", { workspaceId: "b" }));
    await subject.enqueueCapture(input("b"));
    await vi.waitFor(() => expect(state().failed).toBe(1));
    expect(state().failures).toHaveLength(1);
    auth.set({
      status: "anonymous",
      bootstrapped: true,
      bootstrapTokenRequired: false,
      bootstrapAvailable: false,
      bootstrapState: "bootstrapped",
      bootstrapExpiresAt: null,
      installationId: "test",
      canonicalOrigin: "http://test",
      session: null,
    });
    expect(state()).toEqual({
      queued: 0,
      failed: 0,
      failures: [],
      draining: false,
      lastError: null,
    });
  });

  it("discards only the named failed capture and updates the state", async () => {
    await prepareQueue();
    await saveRecord(
      failedRecord("failed-1", {
        createdAt: "2026-01-01T00:00:01.000Z",
        files: [
          {
            blob: new File(["photo"], "photo.jpg", { type: "image/jpeg" }),
            uploadId: "upload-1",
            name: "photo.jpg",
            type: "image/jpeg",
            lastModified: 0,
          },
        ],
      }),
    );
    await saveRecord(
      failedRecord("failed-2", { createdAt: "2026-01-01T00:00:02.000Z" }),
    );
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().failed).toBe(2));
    expect(state().failures.map((failure) => failure.id)).toEqual([
      "failed-1",
      "failed-2",
    ]);
    expect(state().failures[0]).toMatchObject({
      fileCount: 1,
      lastError: "Rejected failed-1",
    });
    expect(state().failures[0]!.firstImage).toBeInstanceOf(Blob);
    expect(state().failures[1]).toMatchObject({
      fileCount: 0,
      firstImage: null,
    });

    await expect(subject.discardFailedCapture("failed-1")).resolves.toBe(
      "discarded",
    );
    expect(state().failed).toBe(1);
    expect(state().failures.map((failure) => failure.id)).toEqual(["failed-2"]);
    expect((await records()).map((record) => record.id)).not.toContain(
      "failed-1",
    );
    expect((await records()).map((record) => record.id)).toContain("failed-2");
    await expect(subject.discardFailedCapture("failed-1")).resolves.toBe(
      "gone",
    );
  });

  it("refuses to discard a queued or sending capture", async () => {
    await stage();
    const queuedId = (await records())[0]!.id;
    await expect(subject.discardFailedCapture(queuedId)).resolves.toBe("kept");
    expect((await records())[0]).toMatchObject({
      id: queuedId,
      state: "queued",
    });

    online.onLine = true;
    const gate = deferred<unknown>();
    const original = apiMock.getMockImplementation()!;
    let request: ApiRequest | undefined;
    apiMock.mockImplementation((path: string, options: ApiRequest) => {
      if (path === "/ingestion-batches") {
        request = options;
        return gate.promise;
      }
      return original(path, options);
    });
    const drain = subject.retryCaptureQueue();
    await vi.waitFor(() => expect(apiMock).toHaveBeenCalledOnce());
    expect((await records())[0]).toMatchObject({
      id: queuedId,
      state: "sending",
    });
    await expect(subject.discardFailedCapture(queuedId)).resolves.toBe("kept");
    expect((await records())[0]).toMatchObject({
      id: queuedId,
      state: "sending",
    });
    gate.resolve(batchReceipt(request!));
    await drain;
    expect(await records()).toHaveLength(0);
  });

  it("refuses to discard a failed capture from another workspace", async () => {
    await prepareQueue();
    await saveRecord(failedRecord("other-workspace", { workspaceId: "a" }));
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().failed).toBe(1));
    auth.set(session("b"));
    start("b");
    await vi.waitFor(() => expect(state().failed).toBe(0));
    await expect(subject.discardFailedCapture("other-workspace")).resolves.toBe(
      "kept",
    );
    expect((await records()).map((record) => record.id)).toContain(
      "other-workspace",
    );
  });

  it("does not resurrect a failed capture discarded while a reset drain is starting", async () => {
    await prepareQueue();
    await saveRecord(failedRecord("race-discard"));
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().failed).toBe(1));

    const retry = subject.retryCaptureQueue();
    const discarded = await subject.discardFailedCapture("race-discard");
    expect(discarded).toBe("discarded");
    await retry;
    expect((await records()).map((record) => record.id)).not.toContain(
      "race-discard",
    );
    expect(await records()).toHaveLength(2);
    expect(state()).toEqual({
      queued: 2,
      failed: 0,
      failures: [],
      draining: false,
      lastError: null,
    });
  });

  it("resets failed captures once when retry is requested during a drain", async () => {
    await stage();
    online.onLine = true;
    const { ApiError } = await import("$lib/api/client");
    apiMock.mockRejectedValueOnce(new ApiError("Rejected", 422, null));
    await subject.retryCaptureQueue();
    const failedId = (await records())[0]!.id;
    expect((await records())[0]).toMatchObject({
      id: failedId,
      state: "failed",
    });

    online.onLine = false;
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().queued).toBe(2));
    online.onLine = true;
    const gate = deferred<unknown>();
    const original = apiMock.getMockImplementation()!;
    let request: ApiRequest | undefined;
    let gated = false;
    apiMock.mockImplementation((path: string, options: ApiRequest) => {
      if (path === "/ingestion-batches" && !gated) {
        gated = true;
        request = options;
        return gate.promise;
      }
      return original(path, options);
    });
    browser.dispatchEvent(new Event("online"));
    await vi.waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
    const retry = subject.retryCaptureQueue();
    gate.resolve(batchReceipt(request!));
    await retry;
    expect(apiMock).toHaveBeenCalledTimes(3);
    expect(await records()).toHaveLength(0);
    expect(state()).toEqual({
      queued: 0,
      failed: 0,
      failures: [],
      draining: false,
      lastError: null,
    });
  });

  it("does not carry a pending retry into a new owner", async () => {
    await stage();
    online.onLine = true;
    const { ApiError } = await import("$lib/api/client");
    apiMock.mockRejectedValueOnce(new ApiError("Rejected", 422, null));
    await subject.retryCaptureQueue();
    const failedId = (await records())[0]!.id;
    online.onLine = false;
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().queued).toBe(2));
    online.onLine = true;
    const gate = deferred<unknown>();
    const original = apiMock.getMockImplementation()!;
    let request: ApiRequest | undefined;
    let gated = false;
    apiMock.mockImplementation((path: string, options: ApiRequest) => {
      if (path === "/ingestion-batches" && !gated) {
        gated = true;
        request = options;
        return gate.promise;
      }
      return original(path, options);
    });
    browser.dispatchEvent(new Event("online"));
    await vi.waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
    const retry = subject.retryCaptureQueue();
    auth.set(session("b"));
    start("b");
    gate.resolve(batchReceipt(request!));
    await retry;
    expect(apiMock).toHaveBeenCalledTimes(2);
    expect(
      (await records()).find((record) => record.id === failedId),
    ).toMatchObject({ id: failedId, workspaceId: "a", state: "failed" });
  });

  it("skips a capture removed by another tab while an earlier one is being sent", async () => {
    await prepareQueue();
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().queued).toBe(2));
    const rows = await records();
    const first = rows[0]!;
    const second = rows[1]!;
    await saveRecord({ ...first, createdAt: "2026-01-01T00:00:01.000Z" });
    await saveRecord({ ...second, createdAt: "2026-01-01T00:00:02.000Z" });
    online.onLine = true;
    const gate = deferred<unknown>();
    const original = apiMock.getMockImplementation()!;
    let request: ApiRequest | undefined;
    let gated = false;
    apiMock.mockImplementation((path: string, options: ApiRequest) => {
      if (path === "/ingestion-batches" && !gated) {
        gated = true;
        request = options;
        return gate.promise;
      }
      return original(path, options);
    });
    const drain = subject.retryCaptureQueue();
    await vi.waitFor(() => expect(apiMock).toHaveBeenCalledOnce());
    expect(
      (await records()).find((record) => record.id === first.id),
    ).toMatchObject({ state: "sending" });
    await deleteRecord(second.id);
    gate.resolve(batchReceipt(request!));
    await drain;
    expect(apiMock).toHaveBeenCalledOnce();
    expect((request!.json as BatchPayload).id).toBe(first.id);
    expect((await records()).map((record) => record.id)).not.toContain(
      second.id,
    );
    expect(await records()).toHaveLength(0);
  });

  it("does not recreate a capture removed while its own send is failing", async () => {
    await stage();
    const id = (await records())[0]!.id;
    online.onLine = true;
    const gate = deferred<unknown>();
    const original = apiMock.getMockImplementation()!;
    let gated = false;
    apiMock.mockImplementation((path: string, options: ApiRequest) => {
      if (path === "/ingestion-batches" && !gated) {
        gated = true;
        return gate.promise;
      }
      return original(path, options);
    });
    const drain = subject.retryCaptureQueue();
    await vi.waitFor(() => expect(apiMock).toHaveBeenCalledOnce());
    await deleteRecord(id);
    const { ApiError } = await import("$lib/api/client");
    gate.reject(new ApiError("Rejected", 422, null));
    await drain;
    expect(await records()).toHaveLength(0);
    expect(apiMock).toHaveBeenCalledOnce();
  });

  it.each([401, 403, 429])(
    "keeps a capture waiting when the server answers %i about the session",
    async (status) => {
      await stage();
      online.onLine = true;
      const { ApiError } = await import("$lib/api/client");
      apiMock.mockRejectedValueOnce(
        new ApiError("Invalid session", status, null),
      );
      await subject.retryCaptureQueue();
      expect((await records())[0]).toMatchObject({
        state: "queued",
        lastError: "Invalid session",
      });
      expect(state()).toMatchObject({
        failed: 0,
        lastError: "Invalid session",
      });

      browser.dispatchEvent(new Event("online"));
      await vi.waitFor(async () => expect(await records()).toHaveLength(0));
    },
  );

  it("sends the captures behind one that keeps failing", async () => {
    await prepareQueue();
    const stuck = (await records())[0]!;
    await saveRecord({ ...stuck, createdAt: "2026-01-01T00:00:01.000Z" });
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().queued).toBe(2));
    const { ApiError } = await import("$lib/api/client");
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options: ApiRequest) => {
      if (
        path === "/ingestion-batches" &&
        (options.json as BatchPayload).id === stuck.id
      )
        throw new ApiError("Server fault", 500, null);
      return original(path, options);
    });
    online.onLine = true;
    await subject.retryCaptureQueue();
    expect(await records()).toHaveLength(2);
    await subject.retryCaptureQueue();
    expect((await records()).map((record) => record.id)).toEqual([stuck.id]);
    expect(state()).toMatchObject({ queued: 1, lastError: "Server fault" });
  });

  it("goes on to the next capture after one is refused", async () => {
    await prepareQueue();
    await subject.enqueueCapture(input());
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().queued).toBe(3));
    const { ApiError } = await import("$lib/api/client");
    apiMock
      .mockRejectedValueOnce(new ApiError("First refused", 422, null))
      .mockRejectedValueOnce(new ApiError("Second refused", 422, null));
    online.onLine = true;
    await subject.retryCaptureQueue();
    expect((await records()).map((record) => record.state)).toEqual([
      "failed",
      "failed",
    ]);
    expect(
      state()
        .failures.map((failure) => failure.lastError)
        .sort(),
    ).toEqual(["First refused", "Second refused"]);
  });

  it("remembers that the server created the record before refusing a file", async () => {
    const nodeId = await stage([
      new File(["evidence"], "photo.png", { type: "image/png" }),
    ]);
    const { ApiError } = await import("$lib/api/client");
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation(async (path: string, options: ApiRequest) => {
      if (path === "/media/uploads")
        throw new ApiError("Uploaded bytes do not match", 422, null);
      return original(path, options);
    });
    online.onLine = true;
    await subject.retryCaptureQueue();
    expect(state().failures).toMatchObject([{ acceptedNodeId: nodeId }]);

    apiMock.mockRejectedValue(new ApiError("Refused outright", 422, null));
    await subject.retryCaptureQueue();
    expect(state().failures).toMatchObject([
      { acceptedNodeId: nodeId, lastError: "Refused outright" },
    ]);
  });

  it("says when another tab already removed the capture and lists it no longer", async () => {
    await prepareQueue();
    await saveRecord(failedRecord("elsewhere"));
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().failed).toBe(1));
    await deleteRecord("elsewhere");
    expect(state().failed).toBe(1);
    await expect(subject.discardFailedCapture("elsewhere")).resolves.toBe(
      "gone",
    );
    expect(state()).toMatchObject({ failed: 0, failures: [] });
  });

  it("rejects a discard the browser's storage refuses and keeps the capture", async () => {
    await prepareQueue();
    await saveRecord(failedRecord("kept"));
    await subject.enqueueCapture(input());
    await vi.waitFor(() => expect(state().failed).toBe(1));
    const remove = vi
      .spyOn(IDBObjectStore.prototype, "delete")
      .mockImplementation(function (this: IDBObjectStore) {
        this.transaction.abort();
        throw new DOMException("Storage failed", "UnknownError");
      });
    await expect(subject.discardFailedCapture("kept")).rejects.toThrow();
    remove.mockRestore();
    expect((await records()).map((record) => record.id)).toContain("kept");
  });
});
