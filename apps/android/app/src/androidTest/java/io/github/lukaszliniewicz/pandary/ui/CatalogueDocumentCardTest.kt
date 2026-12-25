package io.github.lukaszliniewicz.pandary.ui

import android.view.View
import android.view.ViewGroup
import android.view.inspector.WindowInspector
import android.webkit.WebView
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocument
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentCompleteness
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentMetadataValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentPage
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentPageStatus
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentReviewState
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentRevision
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentSourceKind
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueDocumentCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class CatalogueDocumentCardTest {
    @get:Rule val compose = createComposeRule()

    @Test
    fun cachedPagesRenderWithReviewGuidanceAndAnIsolatedWebView() {
        val revision = CatalogueDocumentRevision(
            id = "revision",
            nodeId = "node",
            supersedesId = null,
            stageRunId = null,
            sourceKind = CatalogueDocumentSourceKind.Model,
            reviewState = CatalogueDocumentReviewState.Proposed,
            isCurrent = true,
            completeness = CatalogueDocumentCompleteness.Complete,
            createdAt = "2026-10-10",
            sourceDigest = "a".repeat(64),
            recipe = null,
            sourceManifest = emptyList(),
            metadata = mapOf("currency" to CatalogueDocumentMetadataValue("PLN", listOf("p1"))),
            pages = listOf(
                CatalogueDocumentPage(
                    pageId = "p1",
                    status = CatalogueDocumentPageStatus.Readable,
                    html = "<h1>Invoice 2048</h1><table><tr><th colspan=2>Services</th></tr>" +
                        "<tr><td>Consultation</td><td>120.00 PLN</td></tr></table>" +
                        "<script>document.body.dataset.compromised='yes'</script>" +
                        "<img src='https://document-leak.example.test/pixel'>",
                    markdown = null,
                    plainText = "Invoice 2048 Consultation 120.00 PLN",
                    uncertainties = listOf("Handwritten date is unclear."),
                ),
            ),
            pageCount = 1,
            plainText = "Invoice 2048 Consultation 120.00 PLN",
        )
        compose.setContent {
            PandaryTheme {
                Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
                    CatalogueDocumentCard(
                        CatalogueDocument(
                            current = revision,
                            revisions = listOf(revision),
                            pendingRevisions = emptyList(),
                            cachePartial = false,
                            historyIsPartial = false,
                            searchTextIsPartial = false,
                        ),
                    )
                }
            }
        }
        keepAuditActivityAwake()
        compose.onNodeWithText("currency: PLN").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("1 page has uncertain readings, noted in the reader.")
            .performScrollTo().assertIsDisplayed()
        compose.runOnIdle { assertTrue(allWebViews().isEmpty()) }
        compose.onNodeWithTag("catalogue-document-read").performScrollTo().performClick()
        compose.onNodeWithText("Page 1 of 1").assertIsDisplayed()
        compose.runOnIdle {
            val reader = allWebViews().single()
            assertFalse(reader.settings.javaScriptEnabled)
            assertFalse(reader.settings.domStorageEnabled)
            assertFalse(reader.settings.allowFileAccess)
            assertFalse(reader.settings.allowContentAccess)
            assertTrue(reader.settings.blockNetworkLoads)
            assertTrue(reader.settings.blockNetworkImage)
            assertEquals(revision.pages.single().html, reader.tag)
        }
        compose.waitForIdle()
        saveVisualEvidence("document-invoice", compose.onNodeWithTag("catalogue-document-reader"))
        compose.onNodeWithText("Handwritten date is unclear.").assertIsDisplayed()
        compose.onNodeWithContentDescription("Close the document").performClick()
        compose.onNodeWithTag("catalogue-document-reader").assertDoesNotExist()
    }

    @Test
    fun aLongDocumentComposesOnePageAtATime() {
        val pages = (1..150).map { number ->
            CatalogueDocumentPage(
                pageId = "p$number",
                status = CatalogueDocumentPageStatus.Readable,
                html = "<p>Page body $number</p>",
                markdown = null,
                plainText = "Page body $number",
                uncertainties = emptyList(),
            )
        }
        val revision = CatalogueDocumentRevision(
            id = "long",
            nodeId = "node",
            supersedesId = null,
            stageRunId = null,
            sourceKind = CatalogueDocumentSourceKind.Model,
            reviewState = CatalogueDocumentReviewState.Accepted,
            isCurrent = true,
            completeness = CatalogueDocumentCompleteness.Complete,
            createdAt = "2026-12-21",
            sourceDigest = "b".repeat(64),
            recipe = null,
            sourceManifest = emptyList(),
            metadata = emptyMap(),
            pages = pages,
            pageCount = pages.size,
            plainText = "",
        )
        compose.setContent {
            PandaryTheme {
                Column(modifier = Modifier.verticalScroll(rememberScrollState())) {
                    CatalogueDocumentCard(
                        CatalogueDocument(
                            current = revision,
                            revisions = listOf(revision),
                            pendingRevisions = emptyList(),
                            cachePartial = false,
                            historyIsPartial = false,
                            searchTextIsPartial = false,
                        ),
                    )
                }
            }
        }
        keepAuditActivityAwake()
        compose.runOnIdle { assertTrue(allWebViews().isEmpty()) }
        compose.onNodeWithTag("catalogue-document-read").performScrollTo().performClick()
        compose.onNodeWithText("Page 1 of 150").assertIsDisplayed()
        compose.runOnIdle { assertEquals("<p>Page body 1</p>", allWebViews().single().tag) }
        compose.onNodeWithText("Next").performClick()
        compose.onNodeWithText("Page 2 of 150").assertIsDisplayed()
        compose.runOnIdle { assertEquals("<p>Page body 2</p>", allWebViews().single().tag) }
        compose.onNodeWithText("Previous").performClick()
        compose.onNodeWithText("Page 1 of 150").assertIsDisplayed()
    }

    private fun allWebViews(): List<WebView> = WindowInspector.getGlobalWindowViews()
        .flatMap { webViews(it) }

    private fun webViews(view: View): List<WebView> = when (view) {
        is WebView -> listOf(view)
        is ViewGroup -> (0 until view.childCount).flatMap { webViews(view.getChildAt(it)) }
        else -> emptyList()
    }
}
