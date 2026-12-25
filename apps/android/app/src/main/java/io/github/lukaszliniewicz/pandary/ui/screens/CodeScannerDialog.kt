package io.github.lukaszliniewicz.pandary.ui.screens

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.SystemClock
import android.provider.Settings
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LifecycleResumeEffect
import io.github.lukaszliniewicz.pandary.domain.LabelScanResult
import io.github.lukaszliniewicz.pandary.media.QrCodeScanner
import io.github.lukaszliniewicz.pandary.text.t
import java.util.concurrent.atomic.AtomicBoolean

/** Looks a scanned label up: on this phone first, then on the server. */
internal typealias ResolveLabel = (code: String, onResult: (LabelScanResult) -> Unit) -> Unit

/** What a scanned code led to. */
internal sealed interface ScanAnswer {
    /** Nothing useful, for a reason to show. Scanning goes on. */
    data class Refused(val problem: String) : ScanAnswer

    /** What to do now, which includes removing the scanner. */
    data class Use(val action: () -> Unit) : ScanAnswer
}

private val BARCODE_NUMBER = Regex("[0-9]{13}")

/** The number under a book's barcode, which no label code looks like. */
internal fun isBarcodeNumber(code: String): Boolean = BARCODE_NUMBER.matches(code.trim())

/** A refused code has to leave the picture this long before it is looked up again. */
private const val OUT_OF_VIEW_MILLIS = 3_500L

private val NO_CAMERA get() = t("This phone has no camera to scan with.")
private val CAMERA_BUSY get() = t("The camera could not start. Another app may be using it.")
private val CAMERA_REFUSED get() = t("Pandary needs the camera to scan.")

/**
 * A full-screen scanner for one code. An answer from [onCode] is only acted on while the
 * scanner is still open, because a lookup on the server can outlast it.
 */
@Composable
internal fun CodeScannerDialog(
    title: String,
    hint: String,
    onDismiss: () -> Unit,
    onCode: (code: String, answer: (ScanAnswer) -> Unit) -> Unit,
    barcodes: Boolean = false,
) {
    val context = LocalContext.current
    val activity = LocalActivity.current
    val haptics = LocalHapticFeedback.current
    fun cameraAllowed() = ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) ==
        PackageManager.PERMISSION_GRANTED

    var allowed by remember { mutableStateOf(cameraAllowed()) }
    // Set once Android will not ask again, so only its settings can help.
    var blocked by remember { mutableStateOf(false) }
    var cameraProblem by remember {
        mutableStateOf(
            NO_CAMERA.takeUnless {
                context.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY)
            },
        )
    }
    var checking by remember { mutableStateOf(false) }
    var problem by remember { mutableStateOf<String?>(null) }
    // The code the message is about. It usually stays in view, and asking again would flicker.
    var refusedCode by remember { mutableStateOf<String?>(null) }
    var refusedSeenAt by remember { mutableLongStateOf(0L) }
    val open = remember { AtomicBoolean(true) }
    DisposableEffect(open) { onDispose { open.set(false) } }

    val permission = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        allowed = granted
        blocked = !granted && activity?.asksForCamera() == false
    }
    LaunchedEffect(Unit) {
        if (!allowed && cameraProblem == null) permission.launch(Manifest.permission.CAMERA)
    }
    // Coming back from Android's settings.
    LifecycleResumeEffect(Unit) {
        if (cameraAllowed()) allowed = true
        onPauseOrDispose {}
    }

    fun read(code: String) {
        if (checking) return
        val now = SystemClock.elapsedRealtime()
        if (code == refusedCode && now - refusedSeenAt < OUT_OF_VIEW_MILLIS) {
            refusedSeenAt = now
            return
        }
        checking = true
        problem = null
        onCode(code) { answer ->
            if (open.get()) {
                checking = false
                when (answer) {
                    is ScanAnswer.Refused -> {
                        problem = answer.problem
                        refusedCode = code
                        refusedSeenAt = SystemClock.elapsedRealtime()
                    }

                    is ScanAnswer.Use -> {
                        haptics.performHapticFeedback(HapticFeedbackType.Confirm)
                        answer.action()
                    }
                }
            }
        }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(
            usePlatformDefaultWidth = false,
            decorFitsSystemWindows = false,
        ),
    ) {
        Box(Modifier.fillMaxSize().background(Color.Black).testTag("code-scanner")) {
            if (allowed && cameraProblem == null) {
                QrCodeScanner(
                    onCode = ::read,
                    modifier = Modifier.fillMaxSize(),
                    onUnavailable = { cameraProblem = CAMERA_BUSY },
                    barcodes = barcodes,
                )
                LabelScanReticle()
            }
            Column(
                modifier = Modifier.fillMaxSize().safeDrawingPadding().padding(16.dp),
                verticalArrangement = Arrangement.SpaceBetween,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onDismiss) {
                        Icon(
                            Icons.Rounded.Close,
                            contentDescription = t("Close the scanner"),
                            tint = Color.White,
                        )
                    }
                    Text(
                        title,
                        modifier = Modifier.semantics { heading() },
                        color = Color.White,
                        style = MaterialTheme.typography.titleLarge,
                    )
                }
                Surface(
                    modifier = Modifier.fillMaxWidth().testTag("code-scanner-status"),
                    shape = MaterialTheme.shapes.large,
                    color = MaterialTheme.colorScheme.surface.copy(alpha = 0.94f),
                ) {
                    Column(Modifier.padding(horizontal = 16.dp, vertical = 14.dp)) {
                        Text(
                            when {
                                cameraProblem != null -> cameraProblem.orEmpty()
                                !allowed -> CAMERA_REFUSED
                                checking -> t("Checking…")
                                else -> problem ?: hint
                            },
                            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                        )
                        if (cameraProblem == null && !allowed) {
                            TextButton(
                                onClick = {
                                    if (blocked) {
                                        context.startActivity(
                                            Intent(
                                                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                                Uri.fromParts("package", context.packageName, null),
                                            ),
                                        )
                                    } else {
                                        permission.launch(Manifest.permission.CAMERA)
                                    }
                                },
                            ) { Text(if (blocked) t("Open settings") else t("Allow the camera")) }
                        }
                    }
                }
            }
        }
    }
}

private fun Activity.asksForCamera(): Boolean =
    ActivityCompat.shouldShowRequestPermissionRationale(this, Manifest.permission.CAMERA)
