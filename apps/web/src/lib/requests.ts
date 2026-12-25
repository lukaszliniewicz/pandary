import { api, ApiError } from "$lib/api/client";
import type {
  CatalogueRequest,
  RequestPart,
  RequestRecord,
} from "$lib/api/types";
import { failureReason } from "$lib/components/LoadError.svelte";
import { formatCode } from "$lib/recordCodes";
import { t } from "$lib/i18n";

type Answer = "do" | "undo" | "return";

/** Answers a request at the version that is on screen. */
export function answerRequest(
  request: CatalogueRequest,
  answer: Answer,
  more: { picks?: Record<number, string>; words?: string } = {},
): Promise<CatalogueRequest> {
  return api<CatalogueRequest>(`/requests/${request.id}/${answer}`, {
    method: "POST",
    json: { expected_version: request.version, ...more },
  });
}

export function dropRequest(request: CatalogueRequest): Promise<void> {
  return api<void>(
    `/requests/${request.id}?expected_version=${request.version}`,
    { method: "DELETE" },
  );
}

export const recordName = (record: RequestRecord): string => {
  const title = record.title?.trim();
  if (record.code) {
    const code = formatCode(record.code);
    return title
      ? t("{name}, {code}", { name: title, code })
      : t("Untitled record, {code}", { code });
  }
  return title || t("Untitled record");
};

/** "1 of 8, from Electronics 1" */
export function whereFrom(
  { count }: Pick<RequestPart, "count">,
  record: RequestRecord,
): string {
  const { quantity, place } = record;
  if (quantity !== null && quantity > count) {
    return place
      ? t("{count, number} of {quantity, number}, from {place}", {
          count,
          quantity,
          place,
        })
      : t("{count, number} of {quantity, number}, loose", {
          count,
          quantity,
        });
  }
  if (count > 1) {
    return place
      ? t("all {count, number}, from {place}", { count, place })
      : t("all {count, number}, loose", { count });
  }
  return place ? t("from {place}", { place }) : t("loose");
}

/** The catalogue went on, so the server gave the plan back to an assistant. */
export function planOutdated(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 409) return false;
  const body = error.detail as { detail?: { code?: string } } | null;
  return body?.detail?.code === "request_plan_outdated";
}

/** Another device or person was first; the request on screen is an old one. */
export const answeredElsewhere = (error: unknown): boolean =>
  error instanceof ApiError &&
  (error.status === 404 || (error.status === 409 && !planOutdated(error)));

export const notTakenBack = (error: unknown): string =>
  error instanceof ApiError && error.status === 409
    ? t("One of its records changed since, so it was not taken back.")
    : failureReason(error);
