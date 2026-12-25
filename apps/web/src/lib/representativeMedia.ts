import type { NodeDetail } from "$lib/api/types";
import { t } from "$lib/i18n";

/** Selection provenance is independent of whether the selected image is original. */
export function representativeCoverCopy(
  source: NodeDetail["representative_media_source"],
  isOriginal: boolean,
): { detail: string; badge: string; canReset: boolean; resetLabel: string } {
  if (source === "manual")
    return {
      detail: t("Pinned by a user. AI and later uploads cannot replace it."),
      badge: "manual",
      canReset: true,
      resetLabel: t("Use automatic cover"),
    };
  if (source === "automatic")
    return {
      detail: isOriginal
        ? t("Chosen automatically from the newest original evidence.")
        : t("Chosen automatically for this record."),
      badge: "automatic",
      canReset: !isOriginal,
      resetLabel: t("Use original cover"),
    };
  return {
    detail: t("The cover’s selection history is unavailable."),
    badge: t("history unavailable"),
    canReset: true,
    resetLabel: t("Use automatic cover"),
  };
}
