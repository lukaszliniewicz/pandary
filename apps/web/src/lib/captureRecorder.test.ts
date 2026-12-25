// @vitest-environment jsdom
import { beforeEach, afterEach, describe, expect, it, vi } from "vitest";
import { CaptureRecorder } from "./captureRecorder";

class Recorder {
  static instances: Recorder[] = [];
  static fail: "constructor" | "start" | "stop" | null = null;
  static isTypeSupported = (mime: string) => mime.startsWith("audio/ogg");
  state: RecordingState = "inactive";
  mimeType = "audio/ogg;codecs=opus";
  timeslice: number | undefined;
  ondataavailable: ((event: BlobEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onstop: ((event: Event) => void) | null = null;
  constructor(
    readonly stream: MediaStream,
    readonly options?: MediaRecorderOptions,
  ) {
    if (Recorder.fail === "constructor") throw new Error("constructor failed");
    Recorder.instances.push(this);
  }
  start(timeslice?: number) {
    if (Recorder.fail === "start") throw new Error("start failed");
    this.timeslice = timeslice;
    this.state = "recording";
  }
  stop() {
    if (Recorder.fail === "stop") throw new Error("stop failed");
    this.state = "inactive";
  }
  complete(data = new Blob(["voice"], { type: "audio/mp4;codecs=mp4a.40.2" })) {
    this.state = "inactive";
    this.ondataavailable?.({ data } as BlobEvent);
    this.onstop?.(new Event("stop"));
  }
}
const stopped = vi.fn();
const stream = {
  getTracks: () => [{ stop: stopped }],
} as unknown as MediaStream;
const getUserMedia = vi.fn();
beforeEach(() => {
  Recorder.instances = [];
  Recorder.fail = null;
  stopped.mockReset();
  getUserMedia.mockReset().mockResolvedValue(stream);
  vi.stubGlobal("MediaRecorder", Recorder);
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia },
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("Capture recording lifetime", () => {
  it("finalizes once using actual chunk MIME/extension and releases its tracks", async () => {
    const done = vi.fn();
    const capture = new CaptureRecorder(done);
    expect(await capture.start()).toBe(true);
    expect(Recorder.instances[0]?.options).toEqual({
      mimeType: "audio/ogg;codecs=opus",
    });
    capture.stop();
    capture.stop();
    const recorder = Recorder.instances[0]!;
    const oldStop = recorder.onstop;
    recorder.complete();
    oldStop?.(new Event("stop"));
    capture.dispose();
    expect(done).toHaveBeenCalledOnce();
    const file = done.mock.calls[0]?.[0].file as File;
    expect(file.type).toBe("audio/mp4");
    expect(file.name).toMatch(/\.m4a$/);
    expect(stopped).toHaveBeenCalledOnce();
    expect(recorder.onstop).toBeNull();
  });
  it("disposes a late microphone grant without creating a recorder or callback", async () => {
    let release!: (stream: MediaStream) => void;
    getUserMedia.mockReturnValue(
      new Promise<MediaStream>((resolve) => {
        release = resolve;
      }),
    );
    const done = vi.fn();
    const capture = new CaptureRecorder(done);
    const start = capture.start();
    expect(await capture.start()).toBe(false);
    capture.dispose();
    release(stream);
    expect(await start).toBe(false);
    expect(stopped).toHaveBeenCalledOnce();
    expect(Recorder.instances).toHaveLength(0);
    expect(done).not.toHaveBeenCalled();
  });
  it.each(["constructor", "start", "stop"] as const)(
    "releases acquired tracks after %s failure",
    async (failure) => {
      const done = vi.fn();
      Recorder.fail = failure;
      const capture = new CaptureRecorder(done);
      await capture.start();
      if (failure === "stop") capture.stop();
      expect(done).toHaveBeenCalledOnce();
      expect(done.mock.calls[0]?.[0]).toHaveProperty("error");
      expect(stopped).toHaveBeenCalledOnce();
      capture.dispose();
      expect(stopped).toHaveBeenCalledOnce();
    },
  );
  it("handles denial and unavailable recording without an unhandled rejection", async () => {
    const done = vi.fn();
    getUserMedia.mockRejectedValue(new Error("denied"));
    expect(await new CaptureRecorder(done).start()).toBe(false);
    expect(done).toHaveBeenCalledOnce();
    expect(stopped).not.toHaveBeenCalled();
    vi.stubGlobal("MediaRecorder", undefined);
    const unavailable = vi.fn();
    expect(await new CaptureRecorder(unavailable).start()).toBe(false);
    expect(unavailable).toHaveBeenCalledWith(
      expect.objectContaining({
        error: expect.stringContaining("cannot record"),
      }),
    );
  });
  it("discards stale event callbacks and isolates a later recorder", async () => {
    const oldDone = vi.fn();
    const old = new CaptureRecorder(oldDone);
    await old.start();
    const recorder = Recorder.instances[0]!;
    const data = recorder.ondataavailable,
      stop = recorder.onstop,
      error = recorder.onerror;
    old.dispose();
    const done = vi.fn();
    const next = new CaptureRecorder(done);
    await next.start();
    data?.({ data: new Blob(["stale"]) } as BlobEvent);
    stop?.(new Event("stop"));
    error?.(new Event("error"));
    expect(oldDone).not.toHaveBeenCalled();
    expect(done).not.toHaveBeenCalled();
    Recorder.instances[1]!.complete();
    expect(done).toHaveBeenCalledOnce();
    expect(stopped).toHaveBeenCalledTimes(2);
  });
  it("stops at the configured duration limit and flags the recording", async () => {
    vi.useFakeTimers();
    const done = vi.fn();
    const capture = new CaptureRecorder(done, { maxDurationMs: 1_000 });
    await capture.start();
    const recorder = Recorder.instances[0]!;
    expect(recorder.timeslice).toBe(1_000);

    await vi.advanceTimersByTimeAsync(1_000);

    expect(recorder.state).toBe("inactive");
    recorder.complete();
    expect(done).toHaveBeenCalledWith(
      expect.objectContaining({
        file: expect.any(File),
        stoppedByLimit: true,
      }),
    );
    expect(stopped).toHaveBeenCalledOnce();
  });
  it("stops at the byte cap and keeps the chunk that reached it", async () => {
    const done = vi.fn();
    const capture = new CaptureRecorder(done, { maxBytes: 5 });
    await capture.start();
    const recorder = Recorder.instances[0]!;
    recorder.ondataavailable?.({
      data: new Blob(["ab"], { type: "audio/ogg;codecs=opus" }),
    } as BlobEvent);
    recorder.ondataavailable?.({
      data: new Blob(["cdefg"], { type: "audio/ogg;codecs=opus" }),
    } as BlobEvent);

    expect(recorder.state).toBe("inactive");
    recorder.complete(new Blob([], { type: "audio/ogg;codecs=opus" }));
    expect(done).toHaveBeenCalledWith(
      expect.objectContaining({
        file: expect.any(File),
        stoppedByLimit: true,
      }),
    );
    const file = done.mock.calls[0]?.[0].file as File;
    expect(file.size).toBe(7);
  });
  it("does not blame the limit for the last chunk of a note stopped by hand", async () => {
    const done = vi.fn();
    const capture = new CaptureRecorder(done, { maxBytes: 5 });
    await capture.start();
    const recorder = Recorder.instances[0]!;
    capture.stop();
    recorder.ondataavailable?.({
      data: new Blob(["abcdefg"], { type: "audio/ogg;codecs=opus" }),
    } as BlobEvent);
    recorder.complete(new Blob([], { type: "audio/ogg;codecs=opus" }));
    expect(done).toHaveBeenCalledWith(
      expect.objectContaining({ stoppedByLimit: false }),
    );
  });
  it("reports empty and error recordings without retaining evidence", async () => {
    const done = vi.fn();
    const capture = new CaptureRecorder(done);
    await capture.start();
    Recorder.instances[0]!.complete(new Blob([]));
    expect(done).toHaveBeenCalledWith(
      expect.objectContaining({ error: expect.stringContaining("empty") }),
    );
    expect(stopped).toHaveBeenCalledTimes(1);
    const failed = vi.fn();
    await new CaptureRecorder(failed).start();
    Recorder.instances[1]!.onerror?.(new Event("error"));
    expect(failed).toHaveBeenCalledOnce();
    expect(stopped).toHaveBeenCalledTimes(2);
  });
});
