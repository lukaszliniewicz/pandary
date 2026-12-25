import { t } from "$lib/i18n";

const FOCUS_VOICE_MAX_DURATION_MS = 90_000;
const FOCUS_VOICE_MAX_BYTES = 8 * 1024 * 1024;
const FOCUS_VOICE_TIMESLICE_MS = 1_000;

const MIME_PREFERENCES = [
  "audio/webm;codecs=opus",
  "audio/ogg;codecs=opus",
  "audio/mp4;codecs=mp4a.40.2",
  "audio/mp4",
] as const;

export interface FocusVoiceRecording {
  blob: Blob;
  mimeType: string;
  durationMs: number;
  stoppedByLimit: boolean;
}

export interface FocusVoiceRecorderFailure {
  code: "cancelled" | "empty" | "recorder";
  message: string;
}

export type FocusVoiceRecorderOutcome =
  | { kind: "recorded"; recording: FocusVoiceRecording }
  | { kind: "failed"; failure: FocusVoiceRecorderFailure };

class FocusVoiceRecorderCancelledError extends Error {
  constructor() {
    super(t("Voice recording was cancelled."));
    this.name = "FocusVoiceRecorderCancelledError";
  }
}

interface MediaRecorderConstructor {
  new (stream: MediaStream, options?: MediaRecorderOptions): RecorderInstance;
  isTypeSupported?(mimeType: string): boolean;
}

interface RecorderInstance {
  state: RecordingState;
  mimeType: string;
  ondataavailable: ((event: BlobEvent) => void) | null;
  onerror: ((event: ErrorEvent) => void) | null;
  onstop: ((event: Event) => void) | null;
  start(timeslice?: number): void;
  stop(): void;
}

export interface FocusVoiceRecorderOptions {
  maxBytes?: number;
  maxDurationMs?: number;
  now?: () => number;
  onFinalized: (outcome: FocusVoiceRecorderOutcome) => void;
  mediaDevices?: Pick<MediaDevices, "getUserMedia">;
  MediaRecorder?: MediaRecorderConstructor;
}

export function baseAudioMimeType(value: string | null | undefined): string {
  const base = value?.split(";", 1)[0]?.trim().toLowerCase();
  return base?.startsWith("audio/") ? base : "audio/webm";
}

export function preferredAudioMimeType(
  Recorder: Pick<MediaRecorderConstructor, "isTypeSupported">,
): string | undefined {
  return MIME_PREFERENCES.find(
    (mimeType) => Recorder.isTypeSupported?.(mimeType) ?? false,
  );
}

export function isFocusVoiceRecorderCancelled(error: unknown): boolean {
  return error instanceof FocusVoiceRecorderCancelledError;
}

/**
 * One quick, bounded microphone recording. A recorder is single-use: disposing it
 * cancels a pending permission request and ensures a late stream is never recorded.
 */
export class FocusVoiceRecorder {
  private readonly maxBytes: number;
  private readonly maxDurationMs: number;
  private readonly now: () => number;
  private readonly onFinalized: (outcome: FocusVoiceRecorderOutcome) => void;
  private readonly mediaDevices: Pick<MediaDevices, "getUserMedia"> | undefined;
  private readonly Recorder: MediaRecorderConstructor | undefined;
  private recorder: RecorderInstance | null = null;
  private stream: MediaStream | null = null;
  private chunks: Blob[] = [];
  private byteSize = 0;
  private startedAt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private completion: Promise<FocusVoiceRecording | null> | null = null;
  private resolveCompletion:
    ((recording: FocusVoiceRecording | null) => void) | null = null;
  private stoppedByLimit = false;
  private acquisitionGeneration = 0;
  private acquiring = false;
  private disposed = false;
  private completed = false;

  constructor(options: FocusVoiceRecorderOptions) {
    this.maxBytes = options.maxBytes ?? FOCUS_VOICE_MAX_BYTES;
    this.maxDurationMs = options.maxDurationMs ?? FOCUS_VOICE_MAX_DURATION_MS;
    this.now = options.now ?? Date.now;
    this.onFinalized = options.onFinalized;
    this.mediaDevices =
      options.mediaDevices ?? globalThis.navigator?.mediaDevices;
    this.Recorder = options.MediaRecorder ?? globalThis.MediaRecorder;
  }

  get recording(): boolean {
    return this.recorder?.state === "recording";
  }

  get starting(): boolean {
    return this.acquiring;
  }

  async start(): Promise<void> {
    if (this.recorder || this.acquiring)
      throw new Error(t("A voice note is already recording."));
    if (this.disposed) throw new FocusVoiceRecorderCancelledError();
    if (typeof window !== "undefined" && window.isSecureContext === false) {
      throw new Error(t("Voice notes require a secure connection (HTTPS)."));
    }
    if (!this.mediaDevices?.getUserMedia || !this.Recorder) {
      throw new Error(t("This browser cannot record voice notes."));
    }

    const generation = ++this.acquisitionGeneration;
    this.acquiring = true;
    let acquiredStream: MediaStream | null = null;
    try {
      acquiredStream = await this.mediaDevices.getUserMedia({ audio: true });
      if (!this.isCurrentAcquisition(generation)) {
        this.stopTracks(acquiredStream);
        acquiredStream = null;
        throw new FocusVoiceRecorderCancelledError();
      }

      const requestedMimeType = preferredAudioMimeType(this.Recorder);
      const recorder = requestedMimeType
        ? new this.Recorder(acquiredStream, { mimeType: requestedMimeType })
        : new this.Recorder(acquiredStream);
      if (!this.isCurrentAcquisition(generation)) {
        this.stopTracks(acquiredStream);
        acquiredStream = null;
        throw new FocusVoiceRecorderCancelledError();
      }

      this.stream = acquiredStream;
      this.recorder = recorder;
      this.chunks = [];
      this.byteSize = 0;
      this.stoppedByLimit = false;
      this.completed = false;
      this.startedAt = this.now();
      this.completion = new Promise((resolve) => {
        this.resolveCompletion = resolve;
      });
      recorder.ondataavailable = (event) => this.collectChunk(event.data);
      recorder.onerror = (event) => {
        this.completeFailure({
          code: "recorder",
          message: this.recorderErrorMessage(event),
        });
      };
      recorder.onstop = () => this.completeRecording();
      recorder.start(FOCUS_VOICE_TIMESLICE_MS);
      this.timer = setTimeout(() => {
        this.stoppedByLimit = true;
        void this.stop();
      }, this.maxDurationMs);
    } catch (error) {
      const cancelled =
        !this.isCurrentAcquisition(generation) ||
        isFocusVoiceRecorderCancelled(error);
      if (acquiredStream && acquiredStream !== this.stream)
        this.stopTracks(acquiredStream);
      if (!this.completed && this.recorder)
        this.completeFailure({
          code: "recorder",
          message:
            error instanceof Error
              ? error.message
              : t("Could not start a voice note."),
        });
      if (cancelled) throw new FocusVoiceRecorderCancelledError();
      throw error instanceof Error
        ? error
        : new Error(t("Microphone access was not granted."));
    } finally {
      if (generation === this.acquisitionGeneration) this.acquiring = false;
    }
  }

  async stop(): Promise<FocusVoiceRecording | null> {
    if (this.acquiring && !this.recorder) {
      this.cancelPendingAcquisition();
      return null;
    }
    const recorder = this.recorder;
    const completion = this.completion;
    if (!recorder || !completion) return null;
    if (recorder.state !== "inactive") recorder.stop();
    return await completion;
  }

  dispose(): void {
    this.disposed = true;
    this.cancelPendingAcquisition();
    if (this.recorder) {
      this.recorder.ondataavailable = null;
      this.recorder.onerror = null;
      this.recorder.onstop = null;
      if (this.recorder.state !== "inactive") this.recorder.stop();
      this.completeFailure({
        code: "cancelled",
        message: t("Voice recording was cancelled."),
      });
    } else {
      this.stopTracks(this.stream);
      this.stream = null;
    }
  }

  private isCurrentAcquisition(generation: number): boolean {
    return !this.disposed && generation === this.acquisitionGeneration;
  }

  private cancelPendingAcquisition(): void {
    if (!this.acquiring || this.recorder) return;
    this.acquisitionGeneration += 1;
    this.acquiring = false;
  }

  private collectChunk(chunk: Blob): void {
    if (this.completed || !chunk.size) return;
    if (this.byteSize + chunk.size > this.maxBytes) {
      this.stoppedByLimit = true;
      void this.stop();
      return;
    }
    this.chunks.push(chunk);
    this.byteSize += chunk.size;
    if (this.byteSize >= this.maxBytes) {
      this.stoppedByLimit = true;
      void this.stop();
    }
  }

  private completeRecording(): void {
    if (this.completed) return;
    if (!this.chunks.length || this.byteSize === 0) {
      this.completeFailure({
        code: "empty",
        message: t("No audible voice note was recorded. Try again."),
      });
      return;
    }
    const recorder = this.recorder;
    const durationMs = Math.max(0, this.now() - this.startedAt);
    const emittedMimeType = this.chunks.find((chunk) => chunk.type)?.type;
    const recording: FocusVoiceRecording = {
      blob: new Blob(this.chunks, {
        type: baseAudioMimeType(emittedMimeType || recorder?.mimeType),
      }),
      mimeType: baseAudioMimeType(emittedMimeType || recorder?.mimeType),
      durationMs,
      stoppedByLimit: this.stoppedByLimit,
    };
    this.complete({ kind: "recorded", recording }, recording);
  }

  private completeFailure(failure: FocusVoiceRecorderFailure): void {
    if (this.completed) return;
    this.complete({ kind: "failed", failure }, null);
  }

  private complete(
    outcome: FocusVoiceRecorderOutcome,
    recording: FocusVoiceRecording | null,
  ): void {
    if (this.completed) return;
    this.completed = true;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.stopTracks(this.stream);
    this.stream = null;
    this.recorder = null;
    this.resolveCompletion?.(recording);
    this.resolveCompletion = null;
    this.onFinalized(outcome);
  }

  private recorderErrorMessage(event: ErrorEvent): string {
    const error = event.error;
    return error instanceof Error && error.message
      ? error.message
      : t("The browser could not finish the voice recording. Try again.");
  }

  private stopTracks(stream: MediaStream | null): void {
    stream?.getTracks().forEach((track) => track.stop());
  }
}
