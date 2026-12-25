import { writable } from "svelte/store";
import { newUuid } from "$lib/browserCrypto";

export interface ToastAction {
  label: string;
  run: () => void;
}

export interface Toast {
  id: string;
  message: string;
  tone: "neutral" | "positive" | "warning" | "danger";
  /** One follow-up, such as Undo; running it dismisses the toast. */
  action?: ToastAction;
}

export const toasts = writable<Toast[]>([]);

/** Running timers; a held toast keeps its remaining time instead. */
const timers = new Map<
  string,
  { handle: number | null; deadline: number; remaining: number }
>();

function schedule(id: string, duration: number): void {
  timers.set(id, {
    handle: window.setTimeout(() => dismissToast(id), duration),
    deadline: Date.now() + duration,
    remaining: duration,
  });
}

export function notify(
  message: string,
  tone: Toast["tone"] = "neutral",
  duration = 4500,
  action?: ToastAction,
): string {
  const id = newUuid();
  toasts.update((items) => [
    ...items,
    action ? { id, message, tone, action } : { id, message, tone },
  ]);
  schedule(id, duration);
  return id;
}

/** Pauses a toast while someone points at it or tabs into it. */
export function holdToast(id: string): void {
  const timer = timers.get(id);
  if (!timer || timer.handle === null) return;
  window.clearTimeout(timer.handle);
  timers.set(id, {
    handle: null,
    deadline: 0,
    remaining: Math.max(0, timer.deadline - Date.now()),
  });
}

/** Resumes a held toast, leaving a moment to read it after letting go. */
export function releaseToast(id: string): void {
  const timer = timers.get(id);
  if (!timer || timer.handle !== null) return;
  schedule(id, Math.max(timer.remaining, 2500));
}

export function dismissToast(id: string): void {
  const timer = timers.get(id);
  if (timer?.handle) window.clearTimeout(timer.handle);
  timers.delete(id);
  toasts.update((items) => items.filter((item) => item.id !== id));
}
