// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import CapturePage from "./+page.svelte";

const {
  apiMock,
  enqueueCaptureMock,
  notifyMock,
  auth,
  setSession,
  resetAuth,
  queueState,
  resetQueue,
} = vi.hoisted(() => {
  const listeners = new Set<(state: unknown) => void>();
  const initial = () => ({
    status: "authenticated",
    session: {
      account_id: "account-1",
      workspace_id: "workspace-1",
      session_id: "session-1",
      device_id: "device-1",
      role: "member",
    },
  });
  const initialQueue = () => ({
    queued: 0,
    failed: 0,
    failures: [],
    draining: false,
    lastError: null as string | null,
  });
  let state = initial();
  let queue = initialQueue();
  const queueListeners = new Set<(state: typeof queue) => void>();
  return {
    apiMock: vi.fn(),
    enqueueCaptureMock: vi.fn(),
    notifyMock: vi.fn(),
    auth: {
      subscribe(listener: (state: unknown) => void) {
        listeners.add(listener);
        listener(state);
        return () => listeners.delete(listener);
      },
    },
    setSession(values: Partial<typeof state.session>) {
      state = { ...state, session: { ...state.session, ...values } };
      listeners.forEach((listener) => listener(state));
    },
    resetAuth() {
      state = initial();
      listeners.clear();
    },
    queueState: {
      subscribe(listener: (state: typeof queue) => void) {
        queueListeners.add(listener);
        listener(queue);
        return () => queueListeners.delete(listener);
      },
      set(next: Partial<typeof queue>) {
        queue = { ...queue, ...next };
        queueListeners.forEach((listener) => listener(queue));
      },
    },
    resetQueue() {
      queue = initialQueue();
      queueListeners.clear();
    },
  };
});

vi.mock("$app/stores", async () => {
  const { readable } = await import("svelte/store");
  return { page: readable({ url: new URL("http://localhost/capture") }) };
});
vi.mock("$lib/api/client", () => ({ api: apiMock }));
vi.mock("$lib/offline/captureQueue", () => ({
  enqueueCapture: enqueueCaptureMock,
  captureQueueState: queueState,
  discardFailedCapture: vi.fn(),
  retryCaptureQueue: vi.fn(),
}));
vi.mock("$lib/stores/auth", () => ({ authState: auth }));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));

async function loadCapturePage(): Promise<void> {
  render(CapturePage);
  await waitFor(() =>
    expect(apiMock).toHaveBeenCalledWith("/locations/tree", {
      headers: { "X-Pandary-Workspace-Id": "workspace-1" },
    }),
  );
}

beforeEach(() => {
  resetAuth();
  resetQueue();
  vi.restoreAllMocks();
  localStorage.clear();
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: vi.fn(() => `blob:${Math.random()}`),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: vi.fn(),
  });
  apiMock.mockReset();
  enqueueCaptureMock.mockReset();
  notifyMock.mockReset();
  apiMock.mockImplementation(async (path: string) => {
    if (path === "/locations/tree") return { nodes: [] };
    throw new Error(`Unexpected API request: ${path}`);
  });
  enqueueCaptureMock.mockResolvedValue("node-1");
});

afterEach(() => cleanup());

describe("capture processing timing", () => {
  it("uses the server-resolved default without fetching or pinning an arbitrary profile", async () => {
    await loadCapturePage();

    expect(screen.queryByText("Saved before processing")).toBeNull();
    expect(screen.queryByText("Use workspace default.")).toBeNull();
    expect(screen.queryByText("Save without AI.")).toBeNull();
    expect(
      screen.getByText(
        "Now uses your workspace capture default when one is configured. Later saves without AI.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Now" }).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(screen.queryByLabelText("AI processing")).toBeNull();
    expect(apiMock).not.toHaveBeenCalledWith("/processing-profiles");

    await fireEvent.input(screen.getByLabelText("What do you know?"), {
      target: { value: "A capture using the workspace default" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save with default" }),
    );

    await waitFor(() =>
      expect(enqueueCaptureMock).toHaveBeenLastCalledWith({
        workspaceId: "workspace-1",
        destinationNodeId: null,
        nodeKindKey: "item",
        provisionalName: null,
        note: "A capture using the workspace default",
        barcodeValue: null,
        quantity: null,
        processingIntent: "default",
        isRequest: false,
        processingProfileRevisionId: null,
        files: [],
      }),
    );
    expect(notifyMock).toHaveBeenLastCalledWith(
      "Saved. Your workspace default will be used if configured.",
      "positive",
    );
  });

  it("keeps evidence mode independent while Later queues explicit no-AI", async () => {
    await loadCapturePage();

    const later = screen.getByRole("button", { name: "Later" });
    await fireEvent.click(later);
    await fireEvent.click(screen.getByRole("button", { name: "Voice" }));

    expect(later.getAttribute("aria-pressed")).toBe("true");
    expect(
      screen
        .getByRole("button", { name: "Voice" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    expect(localStorage.getItem("pandary-capture-processing-timing")).toBe(
      "later",
    );

    await fireEvent.input(screen.getByLabelText("What do you know?"), {
      target: { value: "Save this voice note without AI for now" },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save for later" }),
    );

    await waitFor(() =>
      expect(enqueueCaptureMock).toHaveBeenLastCalledWith(
        expect.objectContaining({
          processingIntent: "none",
          processingProfileRevisionId: null,
        }),
      ),
    );
    expect(notifyMock).toHaveBeenLastCalledWith(
      "Saved without AI. You can process it later.",
      "positive",
    );
  });

  it("saves a request without processing, once there are words", async () => {
    await loadCapturePage();
    const request = screen.getByRole<HTMLInputElement>("checkbox", {
      name: /This is a request/,
    });
    await fireEvent.click(request);
    expect(screen.queryByText("Processing timing")).toBeNull();
    await fireEvent.input(screen.getByLabelText(/Short name/), {
      target: { value: "Sensor" },
    });
    const save = screen.getByRole("button", { name: "Save request" });
    await fireEvent.click(save);
    expect(notifyMock).toHaveBeenLastCalledWith(
      "Say or write what you want done.",
      "warning",
    );
    expect(enqueueCaptureMock).not.toHaveBeenCalled();

    await fireEvent.input(screen.getByLabelText("What do you know?"), {
      target: { value: "Put it in the living room" },
    });
    await fireEvent.click(save);
    await waitFor(() =>
      expect(enqueueCaptureMock).toHaveBeenLastCalledWith(
        expect.objectContaining({ isRequest: true, processingIntent: "none" }),
      ),
    );
    // The next capture is an ordinary one again.
    await waitFor(() => expect(request.checked).toBe(false));
  });

  it("restores the last bounded processing choice", async () => {
    localStorage.setItem("pandary-capture-processing-timing", "later");

    await loadCapturePage();

    expect(
      screen
        .getByRole("button", { name: "Later" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    expect(screen.getByRole("button", { name: "Save for later" })).toBeTruthy();
  });

  it("shows the queue's last error where the capture page reports queue state", async () => {
    queueState.set({
      queued: 1,
      failed: 1,
      failures: [],
      lastError: "Upload exceeds the configured size limit",
    });
    await loadCapturePage();

    expect(screen.getByText("Local queue · 1")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain(
      "Upload exceeds the configured size limit",
    );
  });
});

function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
const tree = (id: string) => ({
  nodes: [{ id, parent_id: null, name: id, kind: { display_name: "Box" } }],
});
const fileInput = () => screen.getByLabelText("Choose evidence files");
const evidence = (name = "photo.png") =>
  new File(["picture"], name, { type: "image/png" });
const save = () => screen.getByRole("button", { name: "Save with default" });
async function draft(note = "current draft") {
  await fireEvent.input(screen.getByLabelText("What do you know?"), {
    target: { value: note },
  });
}

describe("Capture owned draft and local receipt", () => {
  it.each([
    "session_id",
    "device_id",
    "role",
    "account_id",
    "workspace_id",
  ] as const)(
    "fences obsolete options and clears private evidence when %s changes",
    async (key) => {
      const old = deferred<ReturnType<typeof tree>>();
      apiMock
        .mockReturnValueOnce(old.promise)
        .mockResolvedValue(tree("new-place"));
      await loadCapturePage();
      await draft("private old draft");
      await fireEvent.change(fileInput(), { target: { files: [evidence()] } });
      setSession({ [key]: "replacement" });
      await waitFor(() =>
        expect(screen.getByLabelText("What do you know?")).toHaveProperty(
          "value",
          "",
        ),
      );
      await waitFor(() => expect(screen.getByText("new-place")).toBeTruthy());
      old.resolve(tree("old-place"));
      await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
      expect(screen.queryByText("old-place")).toBeNull();
      expect(screen.queryByText("photo.png")).toBeNull();
      expect(URL.revokeObjectURL).toHaveBeenCalledOnce();
      expect(notifyMock).not.toHaveBeenCalled();
    },
  );
  it("ignores stale options rejection/finally while a newer request still loads and ignores unmounted completion", async () => {
    const old = deferred<ReturnType<typeof tree>>(),
      fresh = deferred<ReturnType<typeof tree>>();
    apiMock.mockReturnValueOnce(old.promise).mockReturnValueOnce(fresh.promise);
    const view = render(CapturePage);
    setSession({ session_id: "next" });
    old.reject(new Error("stale read"));
    await waitFor(() => expect(apiMock).toHaveBeenCalledTimes(2));
    expect(screen.getByLabelText("Destination")).toHaveProperty(
      "disabled",
      true,
    );
    expect(notifyMock).not.toHaveBeenCalled();
    view.unmount();
    fresh.reject(new Error("unmounted read"));
    await fresh.promise.catch(() => undefined);
    expect(notifyMock).not.toHaveBeenCalled();
  });
  it("validates legacy/current destinations and keeps loose capture available after a current options failure", async () => {
    localStorage.setItem("pandary-last-destination", "foreign-place");
    apiMock.mockResolvedValue(tree("place"));
    await loadCapturePage();
    await waitFor(() =>
      expect(screen.getByLabelText("Destination")).toHaveProperty(
        "disabled",
        false,
      ),
    );
    expect(screen.getByLabelText("Destination")).toHaveProperty("value", "");
    apiMock.mockRejectedValue(new Error("offline options"));
    setSession({ session_id: "next" });
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("offline options", "warning"),
    );
    await draft();
    await fireEvent.click(save());
    expect(enqueueCaptureMock).toHaveBeenCalledWith(
      expect.objectContaining({ destinationNodeId: null }),
    );
  });
  it("freezes one staging request, locks edits/paste/drop/removal and ignores a duplicate submission", async () => {
    const staged = deferred<string>();
    enqueueCaptureMock.mockReturnValue(staged.promise);
    await loadCapturePage();
    await draft("frozen");
    await fireEvent.input(screen.getByLabelText(/Physical units/), {
      target: { value: "3" },
    });
    await fireEvent.change(fileInput(), { target: { files: [evidence()] } });
    await fireEvent.click(save());
    await fireEvent.click(save());
    expect(enqueueCaptureMock).toHaveBeenCalledOnce();
    for (const name of [
      "What do you know?",
      /Short name/,
      /Physical units/,
      "Create as",
      "Choose evidence files",
    ])
      expect(screen.getByLabelText(name)).toHaveProperty("disabled", true);
    expect(
      screen.getByRole("button", { name: "Remove photo.png" }),
    ).toHaveProperty("disabled", true);
    await fireEvent(window, new Event("paste"));
    await fireEvent.drop(document.querySelector(".drop-zone")!, {
      dataTransfer: { files: [evidence("ignored.png")] },
    });
    expect(screen.queryByText("ignored.png")).toBeNull();
    expect(enqueueCaptureMock).toHaveBeenCalledWith(
      expect.objectContaining({
        note: "frozen",
        quantity: 3,
        files: [expect.any(File)],
      }),
    );
    staged.resolve("node");
    await waitFor(() => expect(save()).toHaveProperty("disabled", false));
    expect(URL.revokeObjectURL).toHaveBeenCalledOnce();
  });
  it("reports local success despite a throwing preference write and persists only the scoped destination", async () => {
    apiMock.mockResolvedValue(tree("place"));
    await loadCapturePage();
    await waitFor(() =>
      expect(screen.getByLabelText("Destination")).toHaveProperty(
        "disabled",
        false,
      ),
    );
    await fireEvent.change(screen.getByLabelText("Destination"), {
      target: { value: "place" },
    });
    await draft();
    const storage = vi
      .spyOn(Storage.prototype, "setItem")
      .mockImplementation(() => {
        throw new Error("quota");
      });
    await fireEvent.click(save());
    await waitFor(() =>
      expect(notifyMock).toHaveBeenLastCalledWith(
        expect.any(String),
        "positive",
      ),
    );
    expect(storage).toHaveBeenCalledWith(
      "pandary-last-destination:workspace-1",
      "place",
    );
    expect(screen.getByLabelText("What do you know?")).toHaveProperty(
      "value",
      "",
    );
    expect(notifyMock.mock.calls.some((call) => call[1] === "danger")).toBe(
      false,
    );
  });
  it("preserves evidence on precommit failure and prevents obsolete save settlement from clearing/unlocking a new save", async () => {
    enqueueCaptureMock.mockRejectedValueOnce(new Error("storage failed"));
    await loadCapturePage();
    await draft("preserved");
    await fireEvent.change(fileInput(), { target: { files: [evidence()] } });
    await fireEvent.click(save());
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith("storage failed", "danger"),
    );
    expect(screen.getByLabelText("What do you know?")).toHaveProperty(
      "value",
      "preserved",
    );
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    const old = deferred<string>(),
      fresh = deferred<string>();
    enqueueCaptureMock
      .mockReturnValueOnce(old.promise)
      .mockReturnValueOnce(fresh.promise);
    await fireEvent.click(save());
    setSession({ session_id: "next" });
    await waitFor(() => expect(save()).toHaveProperty("disabled", false));
    await draft("new private draft");
    await fireEvent.click(save());
    notifyMock.mockClear();
    old.resolve("old-node");
    await old.promise;
    expect(screen.getByLabelText("What do you know?")).toHaveProperty(
      "value",
      "new private draft",
    );
    expect(save()).toHaveProperty("disabled", true);
    expect(notifyMock).not.toHaveBeenCalled();
    fresh.resolve("new-node");
    await waitFor(() => expect(save()).toHaveProperty("disabled", false));
  });
  it("refuses evidence files above 64 MiB with a message naming the file and limit", async () => {
    await loadCapturePage();
    const oversized = evidence("oversized.pdf");
    Object.defineProperty(oversized, "size", {
      value: 64 * 1024 * 1024 + 1,
    });
    await fireEvent.change(fileInput(), {
      target: { files: [oversized, evidence("small.png")] },
    });

    expect(screen.queryByText("oversized.pdf")).toBeNull();
    expect(screen.getByText("small.png")).toBeTruthy();
    expect(notifyMock).toHaveBeenCalledWith(
      expect.stringMatching(/oversized\.pdf.*64 MiB/),
      "warning",
    );
    expect(URL.createObjectURL).toHaveBeenCalledTimes(1);
  });
  it("allocates only the accepted 32 previews and revokes each once on remove, scope replacement and teardown", async () => {
    const view = render(CapturePage);
    const input = fileInput();
    await fireEvent.change(input, {
      target: {
        files: Array.from({ length: 35 }, (_, i) => evidence(`${i}.png`)),
      },
    });
    expect(URL.createObjectURL).toHaveBeenCalledTimes(32);
    expect(screen.queryByText("32.png")).toBeNull();
    await fireEvent.click(screen.getByRole("button", { name: "Remove 0.png" }));
    setSession({ role: "owner" });
    await waitFor(() => expect(screen.queryByText("1.png")).toBeNull());
    view.unmount();
    expect(URL.revokeObjectURL).toHaveBeenCalledTimes(32);
    expect(
      new Set(vi.mocked(URL.revokeObjectURL).mock.calls.map((call) => call[0]))
        .size,
    ).toBe(32);
  });
  it("blocks saves/duplicate acquisition and stops a grant arriving after scope replacement", async () => {
    const grant = deferred<MediaStream>();
    const stop = vi.fn();
    const getUserMedia = vi.fn().mockReturnValue(grant.promise);
    Object.defineProperty(navigator, "mediaDevices", {
      configurable: true,
      value: { getUserMedia },
    });
    vi.stubGlobal("MediaRecorder", class {});
    await loadCapturePage();
    await draft();
    await fireEvent.click(screen.getByRole("button", { name: "Voice" }));
    const record = screen.getByRole("button", { name: "Record a spoken note" });
    await fireEvent.click(record);
    await fireEvent.click(record);
    expect(getUserMedia).toHaveBeenCalledOnce();
    expect(save()).toHaveProperty("disabled", true);
    setSession({ role: "owner" });
    grant.resolve({ getTracks: () => [{ stop }] } as unknown as MediaStream);
    await waitFor(() => expect(stop).toHaveBeenCalledOnce());
    expect(screen.queryByText(/spoken-note-.*webm/)).toBeNull();
    expect(notifyMock).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});

describe("Capture number input values", () => {
  it.each(["0", "1.5", "1000001"])(
    "rejects invalid physical quantity %s without a local write",
    async (value) => {
      await loadCapturePage();
      await draft();
      await fireEvent.input(screen.getByLabelText(/Physical units/), {
        target: { value },
      });
      await fireEvent.click(save());
      expect(enqueueCaptureMock).not.toHaveBeenCalled();
      expect(notifyMock).toHaveBeenCalledWith(
        "Physical units must be a whole number between 1 and 1,000,000.",
        "warning",
      );
    },
  );
  it("normalizes a cleared number input to an unspecified quantity", async () => {
    await loadCapturePage();
    await draft();
    await fireEvent.input(screen.getByLabelText(/Physical units/), {
      target: { value: "3" },
    });
    await fireEvent.input(screen.getByLabelText(/Physical units/), {
      target: { value: "" },
    });
    await fireEvent.click(save());
    expect(enqueueCaptureMock).toHaveBeenCalledWith(
      expect.objectContaining({ quantity: null }),
    );
  });
});
