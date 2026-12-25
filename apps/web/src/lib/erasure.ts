import { api, ApiError } from "$lib/api/client";

/** Records to delete for good: some of the Trash, or all of it. */
export type ErasureTarget = { node_ids: string[] } | { all: true };

export interface ErasurePreview {
  records: number;
  photos: number;
  /** Notes and recordings. */
  notes: number;
  documents: number;
  bytes: number;
  /** Photos and notes that stay, because another record uses them. */
  kept_shared: number;
  /** Records that stay, because something outside the Trash is inside them. */
  blocked: number;
  digest: string;
}

export interface ErasureProgress {
  state: "queued" | "running" | "failed";
  done: number;
  total: number;
}

export interface TrashSettings {
  auto_empty: boolean;
  grace_days: number;
}

export function previewErasure(target: ErasureTarget): Promise<ErasurePreview> {
  return api<ErasurePreview>("/trash/erasure-preview", {
    method: "POST",
    json: target,
  });
}

/** All of the Trash is deleted in the background; a selection at once. */
export function erase(target: ErasureTarget, digest: string): Promise<unknown> {
  return api<unknown>("/trash/erasures", {
    method: "POST",
    json: { ...target, digest },
  });
}

export function erasureProgress(): Promise<ErasureProgress | null> {
  return api<ErasureProgress | null>("/trash/erasures/current");
}

export function trashSettings(): Promise<TrashSettings> {
  return api<TrashSettings>("/trash/settings");
}

export function saveTrashSettings(autoEmpty: boolean): Promise<TrashSettings> {
  return api<TrashSettings>("/trash/settings", {
    method: "PUT",
    json: { auto_empty: autoEmpty },
  });
}

export function previewOutdated(reason: unknown): boolean {
  if (!(reason instanceof ApiError)) return false;
  const detail = (reason.detail as { detail?: { code?: unknown } } | null)
    ?.detail;
  return detail?.code === "erasure_preview_changed";
}
