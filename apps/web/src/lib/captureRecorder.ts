import {
  baseAudioMimeType,
  preferredAudioMimeType,
} from "./focusVoiceRecorder";
import { t } from "$lib/i18n";

// A capture note may describe a whole box of things, so it is allowed far
// longer than a Focus note; the byte cap keeps it under the 64 MiB upload limit.
const CAPTURE_RECORDING_MAX_DURATION_MS = 20 * 60_000;
const CAPTURE_RECORDING_MAX_BYTES = 48 * 1024 * 1024;
const CAPTURE_RECORDING_TIMESLICE_MS = 1_000;

type Outcome = { file: File; stoppedByLimit: boolean } | { error: string };

export interface CaptureRecorderOptions {
  maxBytes?: number;
  maxDurationMs?: number;
}

/** Single-use microphone lifetime with a bounded recording policy. */
export class CaptureRecorder {
  private readonly maxBytes: number;
  private readonly maxDurationMs: number;
  private settled = false;
  private started = false;
  private stopping = false;
  private stream: MediaStream | null = null;
  private recorder: MediaRecorder | null = null;
  private chunks: Blob[] = [];
  private byteSize = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private stoppedByLimit = false;

  constructor(
    private readonly finalized: (outcome: Outcome) => void,
    options: CaptureRecorderOptions = {},
  ) {
    this.maxBytes = options.maxBytes ?? CAPTURE_RECORDING_MAX_BYTES;
    this.maxDurationMs =
      options.maxDurationMs ?? CAPTURE_RECORDING_MAX_DURATION_MS;
  }

  async start(): Promise<boolean> {
    if (this.started || this.settled) return false;
    this.started = true;
    if (
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      this.finish({
        error: t(
          "This browser cannot record audio. Choose an audio file instead.",
        ),
      });
      return false;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (this.settled) {
        stream.getTracks().forEach((track) => track.stop());
        return false;
      }
      this.stream = stream;
      const mimeType = preferredAudioMimeType(MediaRecorder);
      const recorder = new MediaRecorder(
        stream,
        mimeType ? { mimeType } : undefined,
      );
      this.recorder = recorder;
      this.chunks = [];
      this.byteSize = 0;
      this.stoppedByLimit = false;
      recorder.ondataavailable = (event) => {
        if (!this.settled && event.data.size) this.collectChunk(event.data);
      };
      recorder.onerror = () =>
        this.finish({
          error: t(
            "The recording failed. Please try again or choose an audio file.",
          ),
        });
      recorder.onstop = () => {
        if (this.settled) return;
        const mime = baseAudioMimeType(
          this.chunks.find((chunk) => chunk.type)?.type || recorder.mimeType,
        );
        const extension =
          mime === "audio/ogg" ? "ogg" : mime === "audio/mp4" ? "m4a" : "webm";
        const file = new File(
          this.chunks,
          `spoken-note-${new Date().toISOString().replaceAll(":", "-")}.${extension}`,
          { type: mime },
        );
        this.finish(
          file.size
            ? { file, stoppedByLimit: this.stoppedByLimit }
            : { error: t("The recording was empty. Please try again.") },
        );
      };
      recorder.start(CAPTURE_RECORDING_TIMESLICE_MS);
      this.timer = setTimeout(() => {
        if (this.settled) return;
        this.stoppedByLimit = true;
        this.stop();
      }, this.maxDurationMs);
      return !this.settled;
    } catch {
      this.finish({
        error: t(
          "Microphone access or recording could not start. Choose an audio file or try again.",
        ),
      });
      return false;
    }
  }

  stop(): void {
    if (this.settled || this.stopping || !this.recorder) return;
    this.stopping = true;
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    try {
      this.recorder.stop();
    } catch {
      this.finish({
        error: t("The recording could not finish. Please try again."),
      });
    }
  }

  dispose(): void {
    if (this.settled) return;
    this.settled = true;
    this.release();
  }

  private collectChunk(chunk: Blob): void {
    if (this.settled || !chunk.size) return;
    // The chunk that reaches the cap is kept: it is about a second of audio,
    // and the cap sits well under the upload limit. Dropping it could lose the
    // whole note when a browser delivers everything in one chunk.
    this.chunks.push(chunk);
    this.byteSize += chunk.size;
    if (this.byteSize >= this.maxBytes && !this.stopping) {
      this.stoppedByLimit = true;
      this.stop();
    }
  }

  private finish(outcome: Outcome): void {
    if (this.settled) return;
    this.settled = true;
    this.release();
    this.finalized(outcome);
  }

  private release(): void {
    if (this.timer) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    const recorder = this.recorder;
    this.recorder = null;
    if (recorder) {
      recorder.ondataavailable = null;
      recorder.onerror = null;
      recorder.onstop = null;
      if (recorder.state !== "inactive") {
        try {
          recorder.stop();
        } catch {
          /* Tracks are still stopped below. */
        }
      }
    }
    this.stream?.getTracks().forEach((track) => track.stop());
    this.stream = null;
    this.chunks = [];
    this.byteSize = 0;
  }
}
