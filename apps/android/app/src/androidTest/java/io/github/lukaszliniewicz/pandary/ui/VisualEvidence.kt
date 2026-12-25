package io.github.lukaszliniewicz.pandary.ui

import android.graphics.Bitmap
import android.view.WindowManager
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.captureToImage
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.runner.lifecycle.ActivityLifecycleMonitorRegistry
import androidx.test.runner.lifecycle.Stage
import java.io.File

/** Keep only the disposable test window awake; device lock preferences stay untouched. */
internal fun keepAuditActivityAwake() {
    val instrumentation = InstrumentationRegistry.getInstrumentation()
    val packageName = instrumentation.targetContext.packageName
    if (!packageName.endsWith(".audit")) return
    instrumentation.runOnMainSync {
        ActivityLifecycleMonitorRegistry.getInstance().getActivitiesInStage(Stage.RESUMED)
            .filter { activity -> activity.packageName == packageName }
            .forEach { activity ->
                activity.window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            }
    }
}

/** Opt-in fixture renders stay in the disposable audit package, outside release artifacts. */
internal fun saveVisualEvidence(name: String, node: SemanticsNodeInteraction) {
    if (InstrumentationRegistry.getArguments().getString("pandaryVisualEvidence") != "true") return
    val context = InstrumentationRegistry.getInstrumentation().targetContext
    check(context.packageName.endsWith(".audit")) {
        "Visual evidence capture requires the disposable audit package"
    }
    require(name.matches(Regex("[a-z0-9-]+")))
    val directory = File(context.filesDir, "q35-ui-evidence").apply { mkdirs() }
    File(directory, "$name.png").outputStream().use { output ->
        check(
            node.captureToImage().asAndroidBitmap().compress(
                Bitmap.CompressFormat.PNG,
                100,
                output,
            ),
        )
    }
}
