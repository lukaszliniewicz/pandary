import { afterEach, describe, expect, it, vi } from "vitest";

import {
  baseAudioMimeType,
  FocusVoiceRecorder,
  type FocusVoiceRecorderOutcome,
  preferredAudioMimeType,
} from "./focusVoiceRecorder";

class MockTrack {
  stop = vi.fn();
}

class MockRecorder {
  static instances: MockRecorder[] = [];
  static supported = new Set<string>();
  static finalChunk: Blob | null = new Blob(["final"], {
    type: "audio/ogg;codecs=opus",
  });
  static isTypeSupported(mimeType: string): boolean {
    return MockRecorder.supported.has(mimeType);
  }

  state: RecordingState = "inactive";
  mimeType: string;
  ondataavailable: ((event: BlobEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onstop: ((event: Event) => void) | null = null;
  timeslice: number | undefined;

  constructor(
    readonly stream: MediaStream,
    options?: MediaRecorderOptions,
  ) {
    this.mimeType = options?.mimeType ?? "audio/webm";
    MockRecorder.instances.push(this);
  }

  start(timeslice?: number): void {
    this.state = "recording";
    this.timeslice = timeslice;
  }

  stop(): void {
    if (this.state === "inactive") return;
    this.state = "inactive";
    if (MockRecorder.finalChunk) {
      this.ondataavailable?.({ data: MockRecorder.finalChunk } as BlobEvent);
    }
    this.onstop?.({} as Event);
  }

  emitChunk(chunk: Blob): void {
    this.ondataavailable?.({ data: chunk } as BlobEvent);
  }

  emitError(error: Error): void {
    // Vitest runs this pure recorder unit in Node, where ErrorEvent is not a
    // runtime global. The production code needs only the standard `error` field.
    this.onerror?.({ error } as ErrorEvent);
  }
}

afterEach(() => {
  vi.useRealTimers();
  MockRecorder.supported.clear();
  MockRecorder.instances = [];
  MockRecorder.finalChunk = new Blob(["final"], {
    type: "audio/ogg;codecs=opus",
  });
});

describe("FocusVoiceRecorder", () => {
  it("prefers the known browser formats and sends base audio MIME types", () => {
    MockRecorder.supported.add("audio/ogg;codecs=opus");
    expect(preferredAudioMimeType(MockRecorder)).toBe("audio/ogg;codecs=opus");
    expect(baseAudioMimeType("audio/webm;codecs=opus")).toBe("audio/webm");
    expect(baseAudioMimeType("application/octet-stream")).toBe("audio/webm");
  });

  it("uses the final emitted chunk type, captures it before stop, and stops every track", async () => {
    const track = new MockTrack();
    const stream = { getTracks: () => [track] } as unknown as MediaStream;
    const finalized = vi.fn<(outcome: FocusVoiceRecorderOutcome) => void>();
    const recorder = new FocusVoiceRecorder({
      MediaRecorder: MockRecorder,
      mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(stream) },
      now: () => 1_200,
      onFinalized: finalized,
    });

    await recorder.start();
    const result = await recorder.stop();

    expect(result?.mimeType).toBe("audio/ogg");
    expect(result?.blob.type).toBe("audio/ogg");
    expect(result?.blob.size).toBeGreaterThan(0);
    expect(track.stop).toHaveBeenCalledOnce();
    expect(MockRecorder.instances[0]?.timeslice).toBe(1_000);
    expect(finalized).toHaveBeenCalledWith({
      kind: "recorded",
      recording: result,
    });
  });

  it("excludes chunks over the byte cap, including the final chunk, before finalizing", async () => {
    const track = new MockTrack();
    const stream = { getTracks: () => [track] } as unknown as MediaStream;
    const finalized = vi.fn<(outcome: FocusVoiceRecorderOutcome) => void>();
    MockRecorder.finalChunk = new Blob(["overflow"], {
      type: "audio/webm;codecs=opus",
    });
    const recorder = new FocusVoiceRecorder({
      MediaRecorder: MockRecorder,
      mediaDevices: { getUserMedia: vi.fn().mockResolvedValue(stream) },
      maxBytes: 5,
      onFinalized: finalized,
    });

    await recorder.start();
    const instance = MockRecorder.instances[0]!;
    instance.emitChunk(new Blob(["ab"], { type: "audio/webm;codecs=opus" }));
    instance.emitChunk(new Blob(["cde"], { type: "audio/webm;codecs=opus" }));

    expect(finalized).toHaveBeenCalledWith(
      expect.objectContaining({
        kind: "recorded",
        recording: expect.objectContaining({ stoppedByLimit: true }),
      }),
    );
    const outcome = finalized.mock.calls[0]?.[0];
    expect(outcome?.kind).toBe("recorded");
    if (outcome?.kind === "recorded")
      expect(outcome.recording.blob.size).toBeLessThanOrEqual(5);
    expect(track.stop).toHaveBeenCalledOnce();
  });

  it("cancels a pending microphone request and stops a late stream without constructing a recorder", async () => {
    let resolveStream: ((stream: MediaStream) => void) | undefined;
    const requestedStream = new Promise<MediaStream>((resolve) => {
      resolveStream = resolve;
    });
    const track = new MockTrack();
    const stream = { getTracks: () => [track] } as unknown as MediaStream;
    const recorder = new FocusVoiceRecorder({
      MediaRecorder: MockRecorder,
      mediaDevices: { getUserMedia: vi.fn().mockReturnValue(requestedStream) },
      onFinalized: vi.fn(),
    });

    const start = recorder.start();
    recorder.dispose();
    resolveStream?.(stream);

    await expect(start).rejects.toMatchObject({
      name: "FocusVoiceRecorderCancelledError",
    });
    expect(track.stop).toHaveBeenCalledOnce();
    expect(MockRecorder.instances).toHaveLength(0);
  });

  it("reports empty and recorder-error attempts as failures without creating a recording", async () => {
    const emptyTrack = new MockTrack();
    const emptyFinalized =
      vi.fn<(outcome: FocusVoiceRecorderOutcome) => void>();
    MockRecorder.finalChunk = null;
    const emptyRecorder = new FocusVoiceRecorder({
      MediaRecorder: MockRecorder,
      mediaDevices: {
        getUserMedia: vi.fn().mockResolvedValue({
          getTracks: () => [emptyTrack],
        } as unknown as MediaStream),
      },
      onFinalized: emptyFinalized,
    });

    await emptyRecorder.start();
    await expect(emptyRecorder.stop()).resolves.toBeNull();
    expect(emptyFinalized).toHaveBeenCalledWith({
      kind: "failed",
      failure: expect.objectContaining({ code: "empty" }),
    });
    expect(emptyTrack.stop).toHaveBeenCalledOnce();

    const errorTrack = new MockTrack();
    const errorFinalized =
      vi.fn<(outcome: FocusVoiceRecorderOutcome) => void>();
    const errorRecorder = new FocusVoiceRecorder({
      MediaRecorder: MockRecorder,
      mediaDevices: {
        getUserMedia: vi.fn().mockResolvedValue({
          getTracks: () => [errorTrack],
        } as unknown as MediaStream),
      },
      onFinalized: errorFinalized,
    });
    await errorRecorder.start();
    MockRecorder.instances.at(-1)?.emitError(new Error("Recorder failed"));

    await expect(errorRecorder.stop()).resolves.toBeNull();
    expect(errorFinalized).toHaveBeenCalledWith({
      kind: "failed",
      failure: { code: "recorder", message: "Recorder failed" },
    });
    expect(errorTrack.stop).toHaveBeenCalledOnce();
  });
});
