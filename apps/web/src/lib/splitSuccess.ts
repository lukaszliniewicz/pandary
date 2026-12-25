import type { NodeLineageResult } from "$lib/api/types";
import { t } from "$lib/i18n";

/** Keep a completed split useful without turning it into an unbounded ledger. */
const MAX_SPLIT_SUCCESS_RESULT_LINKS = 12;

/** Derived from the exact split request that the server accepted. */
export interface SplitSubmissionMetadata {
  croppedResultCount: number;
}

export interface SplitSuccessSummary {
  resultCount: number;
  resultNodeIds: string[];
  omittedResultCount: number;
  croppedResultCount: number;
}

export function splitSuccessSummary(
  result: NodeLineageResult,
  submission: SplitSubmissionMetadata,
): SplitSuccessSummary {
  const resultNodeIds = result.result_node_ids.slice(
    0,
    MAX_SPLIT_SUCCESS_RESULT_LINKS,
  );
  return {
    resultCount: result.result_node_ids.length,
    resultNodeIds,
    omittedResultCount: Math.max(
      0,
      result.result_node_ids.length - resultNodeIds.length,
    ),
    croppedResultCount: Math.min(
      Math.max(0, submission.croppedResultCount),
      result.result_node_ids.length,
    ),
  };
}

export function splitCropPreparationCopy(summary: SplitSuccessSummary): string {
  if (summary.croppedResultCount === 0) {
    return t(
      "No crop preparation was requested. Original evidence remains available for every result.",
    );
  }
  return t(
    "{croppedResultCount, plural, one {Crop preparation continues only for the # result submitted with crop.} other {Crop preparation continues only for the # results submitted with crops.}} Original evidence remains available for every result.",
    { croppedResultCount: summary.croppedResultCount },
  );
}
