package io.github.lukaszliniewicz.pandary.ui

import android.app.UiAutomation
import android.os.SystemClock
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isHeading
import androidx.compose.ui.test.junit4.v2.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextInput
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.ViewModelProvider
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.MainActivity
import org.junit.After
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

/** The whole app on a tablet held on its side; on a phone there is nothing to check. */
class WideWindowTest {
    @get:Rule val compose = createAndroidComposeRule<MainActivity>()
    private lateinit var viewModel: PandaryViewModel

    @Before
    fun prepareDisposableApp() {
        assumeTrue(compose.activity.packageName.endsWith(".audit"))
        assumeTrue(compose.activity.resources.configuration.screenWidthDp >= 840)
        assumeTrue(compose.activity.resources.configuration.screenHeightDp >= 480)
        compose.runOnUiThread {
            viewModel = ViewModelProvider(compose.activity)[PandaryViewModel::class.java]
        }
        keepAuditActivityAwake()
        compose.waitUntil(10_000) { viewModel.snapshot.value.currentLocationId != null }
    }

    @Test
    fun theListStaysBesideWhatItOpens() {
        val saved = List(2) { savePhoto() }
        saveVisualEvidence("wide-capture", compose.onRoot())
        openSection("Find")
        compose.onNodeWithText("Choose a record to see it here.").assertIsDisplayed()
        saveVisualEvidence("wide-find", compose.onRoot())

        saved.forEach { id ->
            compose.onNodeWithTag("catalogue-entry-$id")
                .performSemanticsAction(SemanticsActions.OnClick) { it() }
            compose.waitUntil(10_000) {
                compose.onAllNodesWithTag("catalogue-detail-list").fetchSemanticsNodes().size == 1
            }
            compose.onNodeWithTag("catalogue-results").assertIsDisplayed()
            compose.onNodeWithTag("catalogue-entry-$id")
                .assert(SemanticsMatcher.expectValue(SemanticsProperties.Selected, true))
        }
        saveVisualEvidence("wide-record", compose.onRoot())

        compose.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        compose.onNodeWithText("Choose a record to see it here.").assertIsDisplayed()

        openSection("Places")
        compose.onNodeWithText("Choose a place to see what is in it.").assertIsDisplayed()
        saveVisualEvidence("wide-places", compose.onRoot())

        openSection("Setup")
        compose.onNodeWithTag("setup-printers-labels-route").performClick()
        compose.onNodeWithTag("setup-server-account-route").assertIsDisplayed()
        saveVisualEvidence("wide-setup", compose.onRoot())

        openSection("Queue")
        saveVisualEvidence("wide-queue", compose.onRoot())
    }

    @Test
    fun turningTheTabletKeepsWhatWasBeingDone() {
        openSection("Find")
        compose.onNodeWithTag("catalogue-search-field").performTextInput("lamp")
        turnTo(UiAutomation.ROTATION_FREEZE_90)
        compose.onNodeWithTag("catalogue-search-field").assert(hasText("lamp"))

        // One pane: a name typed into the dialog comes along into two panes, and back.
        openSection("Places")
        compose.onNodeWithTag("add-place").performClick()
        compose.onNodeWithTag("create-place-name").performTextInput("Workshop")
        turnTo(UiAutomation.ROTATION_FREEZE_0)
        compose.onNodeWithTag("create-place-name").assert(hasText("Workshop"))
        turnTo(UiAutomation.ROTATION_FREEZE_90)
        compose.onNodeWithTag("create-place-name").assert(hasText("Workshop"))
        turnTo(UiAutomation.ROTATION_FREEZE_0)
        compose.onNodeWithTag("create-place-submit").performClick()
        compose.waitUntil(10_000) {
            viewModel.snapshot.value.locations.any { it.name == "Workshop" }
        }

        // The page beside Setup is shown without being chosen, and stays when it stands alone.
        openSection("Setup")
        compose.onNodeWithTag("connect-server").performScrollTo().performClick()
        compose.onNodeWithTag("server-login-dialog").assertIsDisplayed()
        turnTo(UiAutomation.ROTATION_FREEZE_90)
        compose.onNodeWithTag("server-login-dialog").assertIsDisplayed()
    }

    @Test
    fun aPlaceThatIsGoneLeavesTheListAlone() {
        openSection("Places")
        val place = viewModel.snapshot.value.locations.first()
        compose.onNodeWithTag("place-row-${place.id}").performClick()
        compose.onNodeWithTag("place-page").assertIsDisplayed()
        compose.onNodeWithTag("place-row-${place.id}")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.Selected, true))
        compose.runOnUiThread { compose.activity.onBackPressedDispatcher.onBackPressed() }
        compose.onNodeWithText("Choose a place to see what is in it.").assertIsDisplayed()
        compose.onNodeWithTag("place-row-${place.id}").assertIsDisplayed()
    }

    @Test
    fun nothingIsDrawnUnderTheSystemBars() {
        val bars = ViewCompat.getRootWindowInsets(compose.activity.window.decorView)!!
            .getInsets(WindowInsetsCompat.Type.systemBars())
        assertTrue("This device has no status bar to check against", bars.top > 0)
        openSection("Find")
        val field = compose.onNodeWithTag("catalogue-search-field").fetchSemanticsNode()
        assertTrue(field.boundsInRoot.top >= bars.top)
        openSection("Places")
        val heading = compose.onNode(hasText("Places") and isHeading()).fetchSemanticsNode()
        assertTrue(heading.boundsInRoot.top >= bars.top)
    }

    @After
    fun turnBack() {
        automation.setRotation(UiAutomation.ROTATION_UNFREEZE)
    }

    private val automation get() = InstrumentationRegistry.getInstrumentation().uiAutomation

    private fun turnTo(rotation: Int) {
        val before = compose.activity
        automation.setRotation(rotation)
        val upright = rotation == UiAutomation.ROTATION_FREEZE_90
        compose.waitUntil(15_000) {
            val now = compose.activity
            now !== before && now.resources.configuration.let {
                (it.screenHeightDp > it.screenWidthDp) == upright
            }
        }
        compose.waitForIdle()
        keepAuditActivityAwake()
    }

    private fun openSection(name: String) {
        val tab = SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.Tab)
        compose.onNode(hasText(name) and tab).performClick()
    }

    private fun savePhoto(): String {
        compose.onNodeWithTag("start-camera-capture").performClick()
        // A press before the camera has started only says so, and the first start is slow.
        SystemClock.sleep(4_000)
        compose.onNodeWithContentDescription("Add photo").performClick()
        compose.waitUntil(15_000) {
            viewModel.snapshot.value.activeCaptureDraft?.photoPaths?.size == 1
        }
        compose.waitForIdle()
        val id = checkNotNull(viewModel.snapshot.value.activeCaptureDraft).id
        compose.onNodeWithContentDescription("Save and start next item").performClick()
        compose.waitUntil(15_000) { viewModel.snapshot.value.captures.any { it.id == id } }
        compose.waitForIdle()
        compose.onNodeWithContentDescription("Close capture session").performClick()
        return id
    }
}
