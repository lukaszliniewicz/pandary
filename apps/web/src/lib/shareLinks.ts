import { ApiError } from "$lib/api/client";
import type { SharedRecord, ShareLink } from "$lib/api/types";
import { longDate } from "$lib/dueDates";
import { locale, t } from "$lib/i18n";

const DAY_MS = 86_400_000;
const PHOTO_TRIES = 20;

/** "31 December 2026", with the time as well when it is close. */
export function shareUntil(expiresAt: string, now = Date.now()): string {
  const end = new Date(expiresAt);
  const day = end.toLocaleDateString(locale(), {
    day: "numeric",
    month: "long",
    year: "numeric",
  });
  if (end.getTime() - now > 2 * DAY_MS) return day;
  const time = end.toLocaleTimeString(locale(), {
    hour: "2-digit",
    minute: "2-digit",
  });
  return t("{day}, {time}", { day, time });
}

/** "Not opened yet", "Opened 3 times, last on 24 December 2026". */
export function shareOpened(link: ShareLink): string {
  if (!link.opened_count || !link.last_opened_at) return t("Not opened yet");
  const last = shareUntil(link.last_opened_at, 0);
  return link.opened_count === 1
    ? t("Opened once, on {last}", { last })
    : t(
        "Opened {count, plural, one {# time} other {# times}}, last on {last}",
        { count: link.opened_count, last },
      );
}

/** A date reads as one; everything else is shown as the server worded it. */
export function sharedText(property: {
  value_type: string;
  text: string;
}): string {
  return property.value_type === "date" &&
    /^\d{4}-\d{2}-\d{2}$/.test(property.text)
    ? longDate(property.text)
    : property.text;
}

/** One line about a book: "Ursula K. Le Guin, Gollancz, 2002, ISBN 978…". */
export function sharedBookText(book: SharedRecord["book"]): string {
  if (!book) return "";
  return [
    book.subtitle,
    ...book.authors,
    book.publisher,
    book.published,
    book.isbn && t("ISBN {isbn}", { isbn: book.isbn }),
  ]
    .filter(Boolean)
    .join(", ");
}

/** The link carries its secret in the fragment, which browsers do not send. */
export function shareSecret(hash: string): string | null {
  const secret = hash.replace(/^#/, "");
  return /^[A-Za-z0-9_-]{20,200}$/.test(secret) ? secret : null;
}

/**
 * Reads with the link alone: a visitor who is signed in here gets the same answer as
 * anybody else, and the secret travels in a header, never in an address.
 */
async function read(
  path: string,
  secret: string,
  signal: AbortSignal,
): Promise<Response> {
  const response = await fetch(`/api/v1/shared${path}`, {
    headers: { Authorization: `Pandary-Share ${secret}` },
    credentials: "omit",
    cache: "no-store",
    referrerPolicy: "no-referrer",
    signal,
  });
  if (!response.ok)
    throw new ApiError(
      response.status === 404
        ? t("This link has expired or was stopped.")
        : t("The server could not answer."),
      response.status,
      null,
    );
  return response;
}

export async function openShare(
  secret: string,
  signal: AbortSignal,
): Promise<SharedRecord> {
  return (await (await read("", secret, signal)).json()) as SharedRecord;
}

/** One photo. A copy that is still being made is asked for again for a minute. */
export async function openSharedPhoto(
  secret: string,
  number: number,
  signal: AbortSignal,
  waitMs = 3000,
): Promise<Blob> {
  for (let left = PHOTO_TRIES; ; left -= 1) {
    try {
      return await (await read(`/photos/${number}`, secret, signal)).blob();
    } catch (error) {
      const preparing = error instanceof ApiError && error.status === 503;
      if (!preparing || left <= 1) throw error;
    }
    await new Promise((done) => setTimeout(done, waitMs));
    signal.throwIfAborted();
  }
}
