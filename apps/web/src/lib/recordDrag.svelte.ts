import type { MovableRecord } from "$lib/recordMoves";
import { t } from "$lib/i18n";

/** Drag payload type, so drops from other pages or apps are ignored. */
export const RECORD_DRAG_TYPE = "application/x-pandary-record";

/**
 * The records being dragged right now, the one under the pointer first.
 * dataTransfer contents are unreadable during dragover, so drop targets
 * consult this to accept or refuse a drop.
 */
export const recordDrag = $state<{
  current: MovableRecord | null;
  records: MovableRecord[];
}>({
  current: null,
  records: [],
});

let stopWatching: (() => void) | null = null;

/**
 * A row re-rendered away mid-drag never reports its own dragend, so the page
 * also notices a finished drop and the first plain mouse move after a drag.
 */
function watchForEnd(): void {
  stopWatching?.();
  if (typeof window === "undefined") return;
  const end = () => endRecordDrag();
  const moved = (event: MouseEvent) => {
    if (event.buttons === 0) endRecordDrag();
  };
  // Bubbling, so drop targets still read the records before they are cleared.
  window.addEventListener("drop", end);
  window.addEventListener("dragend", end, true);
  window.addEventListener("mousemove", moved, true);
  stopWatching = () => {
    window.removeEventListener("drop", end);
    window.removeEventListener("dragend", end, true);
    window.removeEventListener("mousemove", moved, true);
    stopWatching = null;
  };
}

/** A small "3 records" badge to drag instead of a snapshot of one row. */
function showCountBadge(event: DragEvent, count: number): void {
  if (!event.dataTransfer?.setDragImage || typeof document === "undefined")
    return;
  const badge = document.createElement("div");
  badge.className = "record-drag-badge";
  badge.textContent = t("{count} records", { count });
  document.body.append(badge);
  event.dataTransfer.setDragImage(badge, 14, 14);
  // The browser has taken its snapshot once this handler returns.
  window.setTimeout(() => badge.remove(), 0);
}

export function startRecordDrag(
  event: DragEvent,
  records: MovableRecord | readonly MovableRecord[],
): void {
  const list = Array.isArray(records)
    ? [...(records as readonly MovableRecord[])]
    : [records as MovableRecord];
  recordDrag.current = list[0] ?? null;
  recordDrag.records = list;
  watchForEnd();
  if (!event.dataTransfer) return;
  event.dataTransfer.effectAllowed = "move";
  event.dataTransfer.setData(RECORD_DRAG_TYPE, JSON.stringify(list));
  if (list.length > 1) showCountBadge(event, list.length);
}

export function endRecordDrag(): void {
  recordDrag.current = null;
  recordDrag.records = [];
  stopWatching?.();
}

export function isRecordDrag(event: DragEvent): boolean {
  return Boolean(
    recordDrag.current && event.dataTransfer?.types.includes(RECORD_DRAG_TYPE),
  );
}
