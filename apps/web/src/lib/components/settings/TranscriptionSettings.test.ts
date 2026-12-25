// @vitest-environment jsdom

import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/svelte";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  transcriptionDraftFor,
  transcriptionSettingsPayload,
  type TranscriptionJobView,
  type TranscriptionSettingsView,
} from "$lib/transcription";
import TranscriptionSettings from "./TranscriptionSettings.svelte";

const { apiMock, notifyMock, auth, setSession, resetAuth, ApiErrorMock } =
  vi.hoisted(() => {
    class ApiErrorMock extends Error {
      constructor(
        message: string,
        readonly status: number,
      ) {
        super(message);
      }
    }
    const listeners = new Set<(value: unknown) => void>();
    let state = {
      status: "authenticated",
      session: {
        account_id: "a",
        workspace_id: "w",
        session_id: "s",
        device_id: null,
        role: "admin",
      },
    };
    const setSession = (overrides: Partial<typeof state.session>) => {
      state = { ...state, session: { ...state.session, ...overrides } };
      for (const listener of listeners) listener(state);
    };
    return {
      apiMock: vi.fn(),
      notifyMock: vi.fn(),
      setSession,
      resetAuth: () => {
        listeners.clear();
        state = {
          status: "authenticated",
          session: {
            account_id: "a",
            workspace_id: "w",
            session_id: "s",
            device_id: null,
            role: "admin",
          },
        };
      },
      auth: {
        subscribe: (listener: (value: unknown) => void) => {
          listeners.add(listener);
          listener(state);
          return () => listeners.delete(listener);
        },
      },
      ApiErrorMock,
    };
  });
// Scenarios return the job history as one bare page; the client sees the envelope.
vi.mock("$lib/api/client", () => ({
  api: async (...args: [path: string, options?: unknown]) => {
    const [path] = args;
    const result: unknown = await apiMock(...args);
    return path === "/transcription/jobs" &&
      result !== null &&
      typeof result === "object" &&
      "items" in result &&
      Array.isArray(result.items)
      ? {
          total: result.items.length,
          next_cursor: null,
          has_more: false,
          ...result,
        }
      : result;
  },
  ApiError: ApiErrorMock,
}));
vi.mock("$lib/stores/toasts", () => ({ notify: notifyMock }));
vi.mock("$lib/stores/auth", () => ({ authState: auth }));

const initial: TranscriptionSettingsView = {
  mode: "off",
  model_id: null,
  provider_connection_id: null,
  local_model_id: "parakeet-tdt-0.6b-v3-q8_0",
  version: 1,
};

beforeEach(() => {
  resetAuth();
  apiMock.mockReset();
  notifyMock.mockReset();
  apiMock.mockImplementation(
    async (path: string, options?: { method?: string; json?: unknown }) => {
      if (path === "/transcription/settings" && options?.method === "PUT") {
        return { ...initial, ...(options.json as object), version: 2 };
      }
      if (path === "/transcription/settings") return initial;
      if (path === "/transcription/jobs") return { items: [] };
      if (path === "/providers")
        return [
          {
            id: "lan-provider",
            display_name: "LAN ASR",
            provider_type: "openai_compatible",
            lifecycle_state: "draft",
          },
          {
            id: "anthropic-provider",
            display_name: "Other model",
            provider_type: "anthropic",
            lifecycle_state: "active",
          },
        ];
      throw new Error(`Unexpected API request: ${path}`);
    },
  );
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("background transcription settings", () => {
  it("saves the local CPU model without a provider connection", async () => {
    render(TranscriptionSettings);
    const mode = await ready();
    await fireEvent.change(mode, { target: { value: "local" } });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save transcription settings" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/transcription/settings", {
        method: "PUT",
        json: {
          mode: "local",
          expected_version: 1,
          provider_connection_id: null,
          model_id: initial.local_model_id,
        },
      }),
    );
  });

  it("saves an OpenAI-compatible LAN model ID on the selected connection", async () => {
    render(TranscriptionSettings);
    const mode = await ready();
    await fireEvent.change(mode, { target: { value: "remote" } });
    const connection = screen.getByLabelText("Provider connection");
    expect(screen.queryByRole("option", { name: "Other model" })).toBeNull();
    await fireEvent.change(connection, { target: { value: "lan-provider" } });
    await fireEvent.input(screen.getByLabelText("Transcription model ID"), {
      target: { value: " my-asr-v2 " },
    });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save transcription settings" }),
    );
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/transcription/settings", {
        method: "PUT",
        json: {
          mode: "remote",
          expected_version: 1,
          provider_connection_id: "lan-provider",
          model_id: "my-asr-v2",
        },
      }),
    );
  });
});

function pending<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
async function ready() {
  const mode = await screen.findByLabelText("Transcription method");
  await waitFor(() =>
    expect(
      screen
        .getByRole("button", { name: "Save transcription settings" })
        .hasAttribute("disabled"),
    ).toBe(false),
  );
  return mode;
}
function writes() {
  return apiMock.mock.calls.filter(([, options]) => options?.method);
}
const failedJob: TranscriptionJobView = {
  id: "job-one",
  state: "failed",
  provider_mode: "remote",
  model_id: "speech-model",
  observation_id: "observation",
  media_asset_id: "media",
  attempts: 1,
  failure_code: "provider_outcome_unknown",
  created_at: "2026-10-06T10:00:00Z",
  completed_at: "2026-10-06T10:01:00Z",
};
function serveJobs() {
  const original = apiMock.getMockImplementation()!;
  apiMock.mockImplementation((path: string, options?: { method?: string }) =>
    path === "/transcription/jobs"
      ? Promise.resolve({ items: [failedJob] })
      : original(path, options),
  );
}

describe("transcription request lifetime and recovery", () => {
  it("snapshots versioned payloads and keeps the pinned local model", () => {
    const draft = transcriptionDraftFor(initial);
    draft.mode = "remote";
    draft.providerId = "lan";
    draft.modelId = " speech-v2 ";
    const body = transcriptionSettingsPayload(draft, initial);
    draft.modelId = "changed";
    expect(body).toEqual({
      mode: "remote",
      expected_version: 1,
      provider_connection_id: "lan",
      model_id: "speech-v2",
    });
    expect(
      transcriptionSettingsPayload({ ...draft, mode: "local" }, initial),
    ).toEqual({
      mode: "local",
      expected_version: 1,
      provider_connection_id: null,
      model_id: initial.local_model_id,
    });
    expect(
      transcriptionSettingsPayload({ ...draft, mode: "off" }, initial).model_id,
    ).toBeNull();
  });

  it("locks draft/save/retry while one snapshotted save is pending", async () => {
    serveJobs();
    const held = pending<typeof initial>();
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method === "PUT" ? held.promise : original(path, options),
    );
    render(TranscriptionSettings);
    const mode = await ready();
    await fireEvent.change(mode, { target: { value: "local" } });
    const save = screen.getByRole("button", {
      name: "Save transcription settings",
    });
    await fireEvent.click(save);
    await fireEvent.click(save);
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(writes()).toHaveLength(1);
    expect(mode.hasAttribute("disabled")).toBe(true);
    expect(writes()[0][1].json).toMatchObject({
      mode: "local",
      expected_version: 1,
    });
    held.resolve({ ...initial, version: 2 });
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Background transcription settings saved",
        "positive",
      ),
    );
  });

  it.each([409, 408, 503])(
    "requires explicit review after uncertain/conflicting settings status %s",
    async (status) => {
      const original = apiMock.getMockImplementation()!;
      let current = initial;
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) => {
          if (options?.method === "PUT") {
            current = { ...initial, mode: "off", version: 3 };
            return Promise.reject(new ApiErrorMock("Lost or changed", status));
          }
          if (path === "/transcription/settings")
            return Promise.resolve(current);
          return original(path, options);
        },
      );
      render(TranscriptionSettings);
      await fireEvent.change(await ready(), { target: { value: "local" } });
      await fireEvent.click(
        screen.getByRole("button", { name: "Save transcription settings" }),
      );
      const refresh = await screen.findByRole("button", {
        name: "Refresh settings",
      });
      await fireEvent.click(refresh);
      const newUpdate = await screen.findByRole("button", {
        name: "Use draft for a new update",
      });
      expect(
        screen.getByLabelText<HTMLSelectElement>("Transcription method").value,
      ).toBe("local");
      expect(
        screen
          .getByRole("button", { name: "Save transcription settings" })
          .hasAttribute("disabled"),
      ).toBe(true);
      expect(
        screen.getByText(/This does not confirm the earlier request/),
      ).toBeTruthy();
      expect(writes()).toHaveLength(1);
      expect(notifyMock).not.toHaveBeenCalled();
      await fireEvent.click(newUpdate);
      await fireEvent.click(
        screen.getByRole("button", { name: "Save transcription settings" }),
      );
      expect(writes()).toHaveLength(2);
      expect(writes()[1][1].json).toMatchObject({
        mode: "local",
        expected_version: 3,
      });
    },
  );

  it("can adopt read-back settings without resending an unknown update", async () => {
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method === "PUT"
        ? Promise.reject(new Error("Network lost"))
        : original(path, options),
    );
    render(TranscriptionSettings);
    await fireEvent.change(await ready(), { target: { value: "local" } });
    await fireEvent.click(
      screen.getByRole("button", { name: "Save transcription settings" }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Refresh settings" }),
    );
    await fireEvent.click(
      await screen.findByRole("button", { name: "Use current settings" }),
    );
    expect(
      screen.getByLabelText<HTMLSelectElement>("Transcription method").value,
    ).toBe("off");
    expect(writes()).toHaveLength(1);
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it("keeps definite validation failures correctable", async () => {
    apiMock.mockImplementation(
      async (path: string, options?: { method?: string }) => {
        if (options?.method === "PUT")
          throw new ApiErrorMock("Model unavailable", 422);
        if (path === "/transcription/settings") return initial;
        return path === "/transcription/jobs" ? { items: [] } : [];
      },
    );
    render(TranscriptionSettings);
    const mode = await ready();
    await fireEvent.click(
      screen.getByRole("button", { name: "Save transcription settings" }),
    );
    await screen.findByText("Model unavailable");
    expect(mode.hasAttribute("disabled")).toBe(false);
    expect(
      screen.queryByRole("button", { name: "Use current settings" }),
    ).toBeNull();
  });

  it("asks before remote resend, cancels without a write and serializes pending retry", async () => {
    serveJobs();
    const held = pending<TranscriptionJobView>();
    const original = apiMock.getMockImplementation()!;
    apiMock.mockImplementation((path: string, options?: { method?: string }) =>
      options?.method === "POST" ? held.promise : original(path, options),
    );
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    render(TranscriptionSettings);
    await ready();
    const retry = screen.getByRole("button", { name: "Retry" });
    await fireEvent.click(retry);
    expect(writes()).toHaveLength(0);
    expect(confirm).toHaveBeenCalledWith(
      expect.stringMatching(/accepted and billed.*another charge/),
    );
    confirm.mockReturnValue(true);
    await fireEvent.click(retry);
    await fireEvent.click(retry);
    await fireEvent.click(
      screen.getByRole("button", { name: "Save transcription settings" }),
    );
    expect(writes()).toHaveLength(1);
    expect(retry.hasAttribute("disabled")).toBe(true);
    held.resolve({ ...failedJob, state: "queued" });
    await waitFor(() =>
      expect(notifyMock).toHaveBeenCalledWith(
        "Transcription queued again",
        "positive",
      ),
    );
    expect(writes()).toHaveLength(1);
  });

  it.each(["failed", "missing"])(
    "does not infer retry outcome from a %s job after a lost response",
    async (readback) => {
      serveJobs();
      const original = apiMock.getMockImplementation()!;
      let retried = false;
      vi.spyOn(window, "confirm").mockReturnValue(true);
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) => {
          if (options?.method === "POST") {
            retried = true;
            return Promise.reject(new Error("Response lost"));
          }
          if (path === "/transcription/jobs" && retried)
            return Promise.resolve({
              items: readback === "missing" ? [] : [failedJob],
            });
          return original(path, options);
        },
      );
      render(TranscriptionSettings);
      await ready();
      await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      await screen.findByText(/Could not confirm the retry/);
      await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
      const finish = await screen.findByRole("button", {
        name: "Finish job review",
      });
      expect(writes()).toHaveLength(1);
      expect(notifyMock).not.toHaveBeenCalled();
      expect(
        screen.getByText(/A missing or failed job does not confirm/),
      ).toBeTruthy();
      expect(
        screen
          .getByRole("button", { name: "Save transcription settings" })
          .hasAttribute("disabled"),
      ).toBe(true);
      await fireEvent.click(finish);
      await ready();
      expect(writes()).toHaveLength(1);
    },
  );

  it("keeps a confirmed retry distinct from a failed jobs refresh and preserves the unsaved draft", async () => {
    serveJobs();
    const original = apiMock.getMockImplementation()!;
    let retried = false;
    vi.spyOn(window, "confirm").mockReturnValue(true);
    apiMock.mockImplementation(
      (path: string, options?: { method?: string }) => {
        if (options?.method === "POST") {
          retried = true;
          return Promise.resolve({ ...failedJob, state: "queued" });
        }
        if (path === "/transcription/jobs" && retried) {
          retried = false;
          return Promise.reject(new Error("Jobs unavailable"));
        }
        return original(path, options);
      },
    );
    render(TranscriptionSettings);
    await fireEvent.change(await ready(), { target: { value: "local" } });
    await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText(
      /The retry was queued, but recent jobs could not be refreshed/,
    );
    expect(notifyMock).toHaveBeenCalledWith(
      "Transcription queued again",
      "positive",
    );
    expect(
      screen
        .getByRole("button", { name: "Save transcription settings" })
        .hasAttribute("disabled"),
    ).toBe(true);
    await fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await ready();
    expect(
      screen.getByLabelText<HTMLSelectElement>("Transcription method").value,
    ).toBe("local");
    expect(writes()).toHaveLength(1);
  });

  it("does not publish a late settings/jobs read into a replacement workspace", async () => {
    const setting = pending<typeof initial>();
    const job = pending<{ items: TranscriptionJobView[] }>();
    let newer = false;
    apiMock.mockImplementation(async (path: string) => {
      if (path === "/transcription/settings")
        return newer ? { ...initial, mode: "local" } : setting.promise;
      if (path === "/transcription/jobs")
        return newer ? { items: [] } : job.promise;
      return [];
    });
    render(TranscriptionSettings);
    await waitFor(() =>
      expect(apiMock).toHaveBeenCalledWith("/transcription/jobs"),
    );
    newer = true;
    setSession({ workspace_id: "new-workspace" });
    await ready();
    setting.resolve(initial);
    job.resolve({ items: [failedJob] });
    await waitFor(() =>
      expect(
        screen.getByLabelText<HTMLSelectElement>("Transcription method").value,
      ).toBe("local"),
    );
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(notifyMock).not.toHaveBeenCalled();
  });

  it.each(["session", "unmount"])(
    "ignores a late settings write after %s",
    async (boundary) => {
      const held = pending<typeof initial>();
      const original = apiMock.getMockImplementation()!;
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) =>
          options?.method === "PUT" ? held.promise : original(path, options),
      );
      const view = render(TranscriptionSettings);
      await ready();
      await fireEvent.click(
        screen.getByRole("button", { name: "Save transcription settings" }),
      );
      if (boundary === "unmount") view.unmount();
      else setSession({ session_id: "new-session" });
      held.resolve({ ...initial, version: 8 });
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(notifyMock).not.toHaveBeenCalled();
      if (boundary === "session") await ready();
    },
  );

  it.each(["session", "unmount"])(
    "ignores a late retry rejection after %s",
    async (boundary) => {
      serveJobs();
      vi.spyOn(window, "confirm").mockReturnValue(true);
      const held = pending<TranscriptionJobView>();
      const original = apiMock.getMockImplementation()!;
      apiMock.mockImplementation(
        (path: string, options?: { method?: string }) =>
          options?.method === "POST" ? held.promise : original(path, options),
      );
      const view = render(TranscriptionSettings);
      await ready();
      await fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      if (boundary === "unmount") view.unmount();
      else setSession({ session_id: "new-session" });
      held.reject(new Error("late network failure"));
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(notifyMock).not.toHaveBeenCalled();
      expect(screen.queryByText(/Could not confirm the retry/)).toBeNull();
      if (boundary === "session") await ready();
    },
  );

  it("does not read admin settings or expose writes to a member", async () => {
    setSession({ role: "member" });
    render(TranscriptionSettings);
    await screen.findByText(/Only workspace owners and administrators/);
    expect(apiMock).not.toHaveBeenCalled();
    expect(screen.queryByLabelText("Transcription method")).toBeNull();
  });
});
