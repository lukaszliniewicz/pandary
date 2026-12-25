import type { TranscriptHistoryEntry } from "$lib/api/types";
import { t } from "$lib/i18n";

interface NormalizedTranscriptHistory {
  entries: TranscriptHistoryEntry[];
  count: number;
  serverTruncated: boolean;
  partial: boolean;
}

const MAX_TRANSCRIPT_HISTORY_ENTRIES = 20;
const MAX_TRANSCRIPT_HISTORY_CANDIDATES = 200;
const MAX_TRANSCRIPT_HISTORY_COUNT = 1_000_000;
const CANONICAL_UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

export function normalizeTranscriptHistory(
  rawHistory: unknown,
  rawCount: unknown,
  rawTruncated: unknown,
): NormalizedTranscriptHistory {
  const history = Array.isArray(rawHistory) ? rawHistory : [];
  let partial = !Array.isArray(rawHistory);
  if (history.length > MAX_TRANSCRIPT_HISTORY_ENTRIES) partial = true;

  const entries: TranscriptHistoryEntry[] = [];
  const seenIds = new Set<string>();
  for (const rawEntry of history.slice(0, MAX_TRANSCRIPT_HISTORY_CANDIDATES)) {
    if (entries.length >= MAX_TRANSCRIPT_HISTORY_ENTRIES) {
      partial = true;
      break;
    }
    const entry = normalizeTranscriptHistoryEntry(rawEntry);
    if (!entry || seenIds.has(entry.id)) {
      partial = true;
      continue;
    }
    seenIds.add(entry.id);
    entries.push(entry);
  }

  let count = entries.length;
  if (
    typeof rawCount !== "number" ||
    !Number.isSafeInteger(rawCount) ||
    rawCount < 0
  ) {
    partial = true;
  } else {
    count = Math.min(rawCount, MAX_TRANSCRIPT_HISTORY_COUNT);
    if (rawCount > MAX_TRANSCRIPT_HISTORY_COUNT || count < entries.length) {
      partial = true;
      count = Math.max(count, entries.length);
    }
  }

  const serverTruncated = rawTruncated === true;
  if (rawTruncated !== true && rawTruncated !== false) partial = true;
  if (serverTruncated || count > entries.length) partial = true;

  return { entries, count, serverTruncated, partial };
}

function normalizeTranscriptHistoryEntry(
  rawEntry: unknown,
): TranscriptHistoryEntry | null {
  if (!isRecord(rawEntry)) return null;

  const id = canonicalUuid(rawEntry.id);
  const observationId = nullableCanonicalUuid(rawEntry.observation_id);
  const stageRunId = nullableCanonicalUuid(rawEntry.stage_run_id);
  const supersedesId = nullableCanonicalUuid(rawEntry.supersedes_id);
  const value = boundedText(rawEntry.value, 20_000, true);
  const sourceKind = boundedText(rawEntry.source_kind, 96, true);
  const reviewState = boundedText(rawEntry.review_state, 32, true);
  const createdAt = validDateText(rawEntry.created_at);
  const transcriptKind = parseTranscriptKind(rawEntry.transcript_kind);

  if (
    !id ||
    observationId === undefined ||
    stageRunId === undefined ||
    supersedesId === undefined ||
    !value ||
    !sourceKind ||
    !reviewState ||
    !createdAt ||
    !transcriptKind ||
    !validConfidence(rawEntry.confidence) ||
    typeof rawEntry.is_current !== "boolean"
  ) {
    return null;
  }

  return {
    id,
    observation_id: observationId,
    value,
    source_kind: sourceKind,
    confidence: rawEntry.confidence,
    review_state: reviewState,
    stage_run_id: stageRunId,
    supersedes_id: supersedesId,
    is_current: rawEntry.is_current,
    created_at: createdAt,
    transcript_kind: transcriptKind,
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function canonicalUuid(value: unknown): string | null {
  return typeof value === "string" && CANONICAL_UUID_PATTERN.test(value)
    ? value
    : null;
}

function nullableCanonicalUuid(value: unknown): string | null | undefined {
  if (value === null) return null;
  return canonicalUuid(value) ?? undefined;
}

function boundedText(
  value: unknown,
  maxLength: number,
  nonBlank: boolean,
): string | null {
  if (typeof value !== "string" || value.length > maxLength) return null;
  if (nonBlank && !value.trim()) return null;
  return value;
}

function validDateText(value: unknown): string | null {
  const text = boundedText(value, 96, true);
  return text && Number.isFinite(Date.parse(text)) ? text : null;
}

function parseTranscriptKind(
  value: unknown,
): TranscriptHistoryEntry["transcript_kind"] | null {
  return value === "generated" ||
    value === "user_correction" ||
    value === "other"
    ? value
    : null;
}

function validConfidence(value: unknown): value is number | null {
  return (
    value === null ||
    (typeof value === "number" &&
      Number.isFinite(value) &&
      value >= 0 &&
      value <= 1)
  );
}

export function transcriptKindLabel(entry: TranscriptHistoryEntry): string {
  if (entry.source_kind === "asr") return t("Audio transcription");
  if (entry.transcript_kind === "generated") return t("Generated transcript");
  if (entry.transcript_kind === "user_correction") return t("User correction");
  return t("Other transcript");
}

export function transcriptStateLabel(
  entry: TranscriptHistoryEntry,
  history: TranscriptHistoryEntry[],
): string {
  if (entry.review_state === "rejected") return t("Rejected");
  if (history.some((candidate) => candidate.supersedes_id === entry.id)) {
    return t("Superseded");
  }
  return entry.is_current ? t("Current") : t("Historical");
}

const SOURCE_KIND: Record<string, string> = {
  asr: t("asr"),
  user: t("user"),
  model: t("model"),
  extraction: t("extraction"),
};

export function transcriptProvenance(entry: TranscriptHistoryEntry): string {
  const details = [SOURCE_KIND[entry.source_kind] ?? entry.source_kind];
  if (entry.stage_run_id) details.push(t("processing run"));
  if (entry.supersedes_id) details.push(t("supersedes earlier transcript"));
  return details.join(" · ");
}
