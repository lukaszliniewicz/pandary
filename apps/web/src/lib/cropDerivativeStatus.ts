import type { CropDerivativeStatus } from "$lib/api/types";
import { t } from "$lib/i18n";

interface StatusCopy {
  label: string;
  title: string;
  detail: string;
  tone: "pending" | "ready" | "fallback" | "superseded" | "unknown";
}

export function cropStatusCopy(value: CropDerivativeStatus): StatusCopy {
  switch (value.state) {
    case "pending":
      return {
        label: t("Crop preparation pending"),
        title: t("Preparing the requested crop"),
        detail: t(
          "The original image remains available while the crop is prepared.",
        ),
        tone: "pending",
      };
    case "ready":
      return value.active_representative
        ? {
            label: t("Cropped cover ready"),
            title: t("The cropped image is active"),
            detail: t(
              "The requested crop is ready and is this record’s current cover.",
            ),
            tone: "ready",
          }
        : {
            label: t("Cropped image ready"),
            title: t("The crop is ready to use"),
            detail: t(
              "The requested crop is ready but is not this record’s current cover. The crop remains available.",
            ),
            tone: "ready",
          };
    case "fallback":
      return {
        label: t("Crop preparation needs attention"),
        title: t("The original image is retained"),
        detail: value.retryable
          ? t(
              "The crop is not ready. The original remains available; retry the crop from Activity when you are ready.",
            )
          : t(
              "The crop could not be prepared. The original image remains available; check Activity for operational guidance.",
            ),
        tone: "fallback",
      };
    case "superseded":
      return {
        label: t("Crop preparation superseded"),
        title: t("No crop is needed now"),
        detail: t(
          "This record is archived or deleted, so crop preparation is no longer needed.",
        ),
        tone: "superseded",
      };
    default:
      return {
        label: t("Crop preparation status"),
        title: t("Status needs a refresh"),
        detail: t(
          "Pandary received a newer crop status it does not yet recognise. Refresh this record for the current state.",
        ),
        tone: "unknown",
      };
  }
}
