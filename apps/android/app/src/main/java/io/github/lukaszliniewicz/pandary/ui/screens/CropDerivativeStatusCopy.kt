package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeState
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeStatus
import io.github.lukaszliniewicz.pandary.text.t

internal data class CropDerivativeStatusCopy(
    val label: String,
    val title: String,
    val detail: String,
)

internal fun cropDerivativeStatusCopy(
    status: CatalogueCropDerivativeStatus,
): CropDerivativeStatusCopy = when (
    status.state
) {
    CatalogueCropDerivativeState.Pending -> CropDerivativeStatusCopy(
        label = t("Crop preparation pending"),
        title = t("Preparing the requested crop"),
        detail = t("The original image remains available while the crop is prepared."),
    )

    CatalogueCropDerivativeState.Ready -> if (status.activeRepresentative) {
        CropDerivativeStatusCopy(
            label = t("Cropped cover ready"),
            title = t("The cropped image is active"),
            detail = t("The requested crop is ready and is this record’s current cover."),
        )
    } else {
        CropDerivativeStatusCopy(
            label = t("Cropped image ready"),
            title = t("The crop is ready to use"),
            detail = t(
                "The requested crop is ready but is not this record’s current cover. The crop remains available.",
            ),
        )
    }

    CatalogueCropDerivativeState.Fallback -> CropDerivativeStatusCopy(
        label = t("Crop preparation needs attention"),
        title = t("The original image is retained"),
        detail = t("The crop could not be prepared. The original image remains available."),
    )

    CatalogueCropDerivativeState.Superseded -> CropDerivativeStatusCopy(
        label = t("Crop preparation superseded"),
        title = t("No crop is needed now"),
        detail = t("This record is archived or deleted, so crop preparation is no longer needed."),
    )
}
