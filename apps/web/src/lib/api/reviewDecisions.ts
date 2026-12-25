import { api } from "$lib/api/client";
import type { ReviewBatchResult } from "$lib/api/types";
import { newUuid } from "$lib/browserCrypto";

/** Records review decisions in one request; the server applies all or none. */
export function submitReviewDecisions(
  actions: readonly Record<string, unknown>[],
): Promise<ReviewBatchResult> {
  return api<ReviewBatchResult>("/review/decisions", {
    method: "POST",
    json: { operation_id: newUuid(), actions },
  });
}
