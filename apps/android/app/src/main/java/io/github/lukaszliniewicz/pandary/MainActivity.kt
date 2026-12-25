package io.github.lukaszliniewicz.pandary

import android.content.Intent
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Bundle
import android.os.CancellationSignal
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.ViewModelProvider
import io.github.lukaszliniewicz.pandary.sync.SyncAttentionNotifier
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.PandaryApp
import io.github.lukaszliniewicz.pandary.ui.PandaryViewModel
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme

class MainActivity : ComponentActivity() {
    private lateinit var pandaryViewModel: PandaryViewModel
    private var hostInForeground = false
    private var recoveryDestinationWorkspaceId: String? = null
    private var recoveryPromptGeneration = 0L
    private var recoveryCancellationSignal: CancellationSignal? = null
    private var pendingRecoveryUnlockToken: Long? = null
    private var pendingRecoveryUnlockWorkspaceId: String? = null
    private var queueRequests by mutableIntStateOf(0)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // The phone's language may have changed since the app started.
        Translations.load(this)
        // A recreated activity keeps the screen it was on.
        if (savedInstanceState == null) openQueueIfAsked(intent)
        enableEdgeToEdge()
        pandaryViewModel = ViewModelProvider(this)[PandaryViewModel::class.java]
        setContent {
            PandaryTheme {
                PandaryApp(
                    viewModel = pandaryViewModel,
                    queueRequests = queueRequests,
                    onRequestRecoveryUnlock = ::requestRecoveryUnlock,
                    onRecoveryDestinationChanged = ::onRecoveryDestinationChanged,
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        openQueueIfAsked(intent)
    }

    private fun openQueueIfAsked(intent: Intent?) {
        if (intent?.action == SyncAttentionNotifier.ACTION_OPEN_QUEUE) queueRequests += 1
    }

    override fun onStart() {
        super.onStart()
        hostInForeground = true
        completePendingRecoveryUnlockIfReady()
    }

    override fun onStop() {
        hostInForeground = false
        if (shouldClearRecoveryForHostStop(isChangingConfigurations)) {
            // DEVICE_CREDENTIAL is hosted by a system activity, so opening the prompt
            // temporarily stops this activity. Cancelling here would dismiss the
            // credential screen before the user can authenticate. The locked
            // projection is still cleared below, and a successful result is only
            // consumed after Pandary is foreground again.
            if (recoveryCancellationSignal == null && pendingRecoveryUnlockToken == null) {
                invalidateRecoveryPrompt()
            }
            if (::pandaryViewModel.isInitialized) {
                pandaryViewModel.clearCaptureRecoveryForBackground()
            }
        }
        super.onStop()
    }

    private fun onRecoveryDestinationChanged(active: Boolean, workspaceId: String?) {
        val nextWorkspace = workspaceId?.trim()?.takeIf { it.isNotEmpty() }
        if (!active || nextWorkspace == null) {
            invalidateRecoveryPrompt()
            recoveryDestinationWorkspaceId = null
            return
        }
        if (recoveryDestinationWorkspaceId != nextWorkspace) {
            invalidateRecoveryPrompt()
            recoveryDestinationWorkspaceId = nextWorkspace
        }
    }

    private fun requestRecoveryUnlock() {
        val workspaceId = recoveryDestinationWorkspaceId ?: return
        if (!recoveryAuthCallbackMayUnlock(
                promptToken = recoveryPromptGeneration,
                currentToken = recoveryPromptGeneration,
                destinationWorkspaceId = recoveryDestinationWorkspaceId,
                expectedWorkspaceId = workspaceId,
                hostInForeground = hostInForeground,
                lifecycleStarted = lifecycle.currentState.isAtLeast(
                    androidx.lifecycle.Lifecycle.State.STARTED,
                ),
                authenticated = pandaryViewModel.printerServerState.value.authenticated,
                activeWorkspaceId = pandaryViewModel.snapshot.value.workspaceId,
            )
        ) {
            return
        }

        invalidateRecoveryPrompt()
        val promptToken = ++recoveryPromptGeneration
        val prompt = BiometricPrompt.Builder(this)
            .setTitle(t("Unlock local recovery"))
            .setSubtitle(
                t("Authenticate to inspect captures retained from another workspace"),
            )
            .setAllowedAuthenticators(
                BiometricManager.Authenticators.BIOMETRIC_WEAK or
                    BiometricManager.Authenticators.DEVICE_CREDENTIAL,
            )
            .build()
        val callback = object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                recoveryCancellationSignal = null
                pendingRecoveryUnlockToken = promptToken
                pendingRecoveryUnlockWorkspaceId = workspaceId
                completePendingRecoveryUnlockIfReady()
            }

            override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                if (promptToken == recoveryPromptGeneration) {
                    recoveryCancellationSignal = null
                    pendingRecoveryUnlockToken = null
                    pendingRecoveryUnlockWorkspaceId = null
                    recoveryPromptGeneration += 1
                    // A cancelled/failed prompt never leaves a previously revealed
                    // projection behind.
                    pandaryViewModel.clearCaptureRecoveryForBackground()
                }
            }
        }
        recoveryCancellationSignal = CancellationSignal().also { signal ->
            prompt.authenticate(signal, mainExecutor, callback)
        }
    }

    private fun invalidateRecoveryPrompt() {
        recoveryPromptGeneration += 1
        recoveryCancellationSignal?.cancel()
        recoveryCancellationSignal = null
        pendingRecoveryUnlockToken = null
        pendingRecoveryUnlockWorkspaceId = null
    }

    private fun completePendingRecoveryUnlockIfReady() {
        val promptToken = pendingRecoveryUnlockToken ?: return
        val workspaceId = pendingRecoveryUnlockWorkspaceId ?: return
        if (!recoveryAuthCallbackMayUnlock(
                promptToken = promptToken,
                currentToken = recoveryPromptGeneration,
                destinationWorkspaceId = recoveryDestinationWorkspaceId,
                expectedWorkspaceId = workspaceId,
                hostInForeground = hostInForeground,
                lifecycleStarted = lifecycle.currentState.isAtLeast(
                    androidx.lifecycle.Lifecycle.State.STARTED,
                ),
                authenticated = pandaryViewModel.printerServerState.value.authenticated,
                activeWorkspaceId = pandaryViewModel.snapshot.value.workspaceId,
            )
        ) {
            return
        }
        pendingRecoveryUnlockToken = null
        pendingRecoveryUnlockWorkspaceId = null
        recoveryPromptGeneration += 1
        pandaryViewModel.unlockCaptureRecoveryAfterCallerAuth()
    }
}

/** Pure host guard kept testable without invoking the platform biometric prompt. */
internal fun recoveryAuthCallbackMayUnlock(
    promptToken: Long,
    currentToken: Long,
    destinationWorkspaceId: String?,
    expectedWorkspaceId: String,
    hostInForeground: Boolean,
    lifecycleStarted: Boolean,
    authenticated: Boolean,
    activeWorkspaceId: String?,
): Boolean = promptToken == currentToken &&
    hostInForeground &&
    lifecycleStarted &&
    destinationWorkspaceId == expectedWorkspaceId &&
    authenticated &&
    activeWorkspaceId == expectedWorkspaceId

internal fun shouldClearRecoveryForHostStop(isChangingConfigurations: Boolean): Boolean =
    !isChangingConfigurations
