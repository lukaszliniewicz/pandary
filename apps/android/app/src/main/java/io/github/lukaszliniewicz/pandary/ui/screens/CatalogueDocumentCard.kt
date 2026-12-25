package io.github.lukaszliniewicz.pandary.ui.screens

import android.annotation.SuppressLint
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.focusable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.automirrored.rounded.NavigateBefore
import androidx.compose.material.icons.automirrored.rounded.NavigateNext
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.zIndex
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocument
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentCompleteness
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentPage
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentPageStatus
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentReviewState
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.text.tc
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import java.io.ByteArrayInputStream

/** True when there is at least one revision to read; otherwise the card stays hidden. */
internal fun CatalogueDocument.hasReadableRevision(): Boolean =
    current != null || pendingRevisions.isNotEmpty()

private fun documentReviewStateLabel(state: CatalogueDocumentReviewState): String = when (state) {
    CatalogueDocumentReviewState.Proposed -> t("Proposed")
    CatalogueDocumentReviewState.Accepted -> t("Accepted")
    CatalogueDocumentReviewState.Edited -> t("Edited")
    CatalogueDocumentReviewState.Rejected -> t("Rejected")
    CatalogueDocumentReviewState.Superseded -> t("Superseded")
}

private fun documentCompletenessLabel(completeness: CatalogueDocumentCompleteness): String =
    when (completeness) {
        CatalogueDocumentCompleteness.Complete -> t("Complete")
        CatalogueDocumentCompleteness.Partial -> t("Partial")
    }

private fun documentMetadataLabel(key: String): String = when (key.trim().lowercase()) {
    "document_date" -> t("document date")
    "issuer" -> t("issuer")
    "reference" -> t("reference")
    "invoice_number" -> t("invoice number")
    "due_date" -> t("due date")
    "total" -> t("total")
    "currency" -> t("currency")
    "document_type" -> t("document type")
    else -> key.replace('_', ' ')
}

/** Read acknowledged pages offline; correction and review use the web workbench. */
@Composable
internal fun CatalogueDocumentCard(document: CatalogueDocument) {
    var selectedId by remember(document.current?.id) { mutableStateOf<String?>(null) }
    var readerRevisionId by rememberSaveable { mutableStateOf<String?>(null) }
    val revisions = (listOfNotNull(document.current) + document.pendingRevisions).distinctBy {
        it.id
    }
    val selected =
        revisions.firstOrNull { it.id == selectedId } ?: document.current ?: revisions.firstOrNull()
    PandaryCard(modifier = Modifier.fillMaxWidth().testTag("catalogue-document")) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            revisions.forEach { revision ->
                TextButton(onClick = { selectedId = revision.id }) {
                    val state = documentReviewStateLabel(revision.reviewState)
                    Text(
                        if (revision.isCurrent) {
                            t(
                                "Current · {state} · {date}",
                                "state" to state,
                                "date" to revision.createdAt,
                            )
                        } else {
                            t(
                                "{state} · {date}",
                                "state" to state,
                                "date" to revision.createdAt,
                            )
                        },
                    )
                }
            }
            if (selected == null) {
                Text(t("The text isn't on this phone yet. Refresh this item when online."))
            } else {
                Text(
                    t(
                        "{count, plural, one {# page} other {# pages}} · {completeness}",
                        "count" to selected.pageCount,
                        "completeness" to documentCompletenessLabel(selected.completeness),
                    ),
                )
                if (selected.reviewState == CatalogueDocumentReviewState.Proposed) {
                    Text(
                        t(
                            "Unconfirmed. Compare it with the original and accept or correct it in the web app.",
                        ),
                    )
                }
                if (selected.completeness == CatalogueDocumentCompleteness.Partial) {
                    Text(
                        t(
                            "Some pages could not be read. Check the originals before relying on this text.",
                        ),
                    )
                }
                if (selected.isPartial || document.cachePartial) {
                    Text(
                        t(
                            "This offline copy is incomplete. The full revision is available in the web app.",
                        ),
                    )
                }
                selected.metadata.forEach { (key, value) ->
                    val metadataLabel = documentMetadataLabel(key)
                    val content = value.value
                    Text(
                        t("{name}: {content}", "name" to metadataLabel, "content" to content),
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
                val uncertainPages = selected.pages.count { it.uncertainties.isNotEmpty() }
                if (uncertainPages > 0) {
                    Text(
                        t(
                            "{count, plural, one {# page has uncertain readings, noted in the reader.} other {# pages have uncertain readings, noted in the reader.}}",
                            "count" to uncertainPages,
                        ),
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
                if (selected.pages.isNotEmpty()) {
                    OutlinedButton(
                        onClick = { readerRevisionId = selected.id },
                        modifier = Modifier.testTag("catalogue-document-read"),
                    ) {
                        Icon(Icons.AutoMirrored.Rounded.MenuBook, contentDescription = null)
                        Spacer(Modifier.width(8.dp))
                        Text(t("Read the text"))
                    }
                }
                if (document.revisions.size > 1 || document.historyIsPartial) {
                    Text(
                        t("Previous revisions and original files are retained in the web app."),
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }
    }
    revisions.firstOrNull { it.id == readerRevisionId }?.let { revision ->
        DocumentReader(
            pages = revision.pages,
            readerKey = revision.id,
            onDismiss = { readerRevisionId = null },
        )
    }
}

internal fun documentPageHtml(html: String): String =
    """<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src 'none'; form-action 'none'; base-uri 'none'">
    <style>body{font:16px/1.6 sans-serif;color:#20242c;background:white;padding:10px;margin:0;overflow-wrap:anywhere}table{border-collapse:collapse;max-width:100%;font-size:14px}th,td{border:1px solid #c4cad2;padding:6px;vertical-align:top}th{background:#f0f2f5}pre{white-space:pre-wrap}img{display:none}</style></head><body>$html</body></html>"""

/**
 * Full-screen reader that composes one page at a time, so a long document costs one
 * WebView and the page scrolls on its own rather than inside the record list.
 */
@Composable
private fun DocumentReader(
    pages: List<CatalogueDocumentPage>,
    readerKey: String,
    onDismiss: () -> Unit,
) {
    if (pages.isEmpty()) return
    var index by rememberSaveable(readerKey) { mutableIntStateOf(0) }
    val pageIndex = index.coerceIn(0, pages.lastIndex)
    val page = pages[pageIndex]
    val focusRequester = remember { FocusRequester() }
    fun navigate(delta: Int) {
        index = (pageIndex + delta).coerceIn(0, pages.lastIndex)
    }
    LaunchedEffect(Unit) { focusRequester.requestFocus() }
    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            modifier = Modifier.fillMaxSize().testTag("catalogue-document-reader")
                .focusRequester(focusRequester)
                .onPreviewKeyEvent { event ->
                    if (event.type != KeyEventType.KeyUp) return@onPreviewKeyEvent false
                    when (event.key) {
                        Key.DirectionLeft -> {
                            navigate(-1)
                            true
                        }

                        Key.DirectionRight -> {
                            navigate(1)
                            true
                        }

                        Key.Escape -> {
                            onDismiss()
                            true
                        }

                        else -> false
                    }
                }.focusable(),
        ) {
            Column(Modifier.fillMaxSize()) {
                // Drawn after the WebView (zIndex), so a WebView that clears the window
                // when it draws cannot hide the reader's controls.
                Row(
                    modifier = Modifier.fillMaxWidth().zIndex(1f).padding(horizontal = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    IconButton(onClick = onDismiss) {
                        Icon(
                            Icons.Rounded.Close,
                            contentDescription = t("Close the document"),
                        )
                    }
                    Text(
                        t("Page {page} of {total}", "page" to pageIndex + 1, "total" to pages.size),
                        style = MaterialTheme.typography.titleMedium,
                        modifier = Modifier.weight(1f).semantics {
                            liveRegion =
                                LiveRegionMode.Polite
                        },
                    )
                }
                if (page.uncertainties.isNotEmpty()) {
                    Column(
                        modifier = Modifier.fillMaxWidth().zIndex(1f)
                            .padding(horizontal = 16.dp, vertical = 4.dp),
                        verticalArrangement = Arrangement.spacedBy(2.dp),
                    ) {
                        page.uncertainties.forEach { uncertainty ->
                            Text(uncertainty, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
                Box(Modifier.weight(1f).fillMaxWidth()) {
                    val html = page.html
                    if (!html.isNullOrBlank()) {
                        DocumentPageHtml(html, Modifier.fillMaxSize())
                    } else {
                        val pageScroll = remember(page.pageId) { ScrollState(0) }
                        Text(
                            when (page.status) {
                                CatalogueDocumentPageStatus.Blank ->
                                    t("Blank page.")

                                CatalogueDocumentPageStatus.Unreadable ->
                                    t("No readable text was extracted.")

                                CatalogueDocumentPageStatus.Readable ->
                                    page.plainText
                                        ?: t("Page text is not cached.")
                            },
                            modifier = Modifier.fillMaxSize()
                                .verticalScroll(pageScroll)
                                .padding(16.dp),
                        )
                    }
                }
                if (pages.size > 1) {
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(
                            horizontal = 8.dp,
                            vertical = 4.dp,
                        ),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        TextButton(onClick = { navigate(-1) }, enabled = pageIndex > 0) {
                            Icon(
                                Icons.AutoMirrored.Rounded.NavigateBefore,
                                contentDescription = null,
                            )
                            Text(t("Previous"))
                        }
                        TextButton(onClick = {
                            navigate(1)
                        }, enabled = pageIndex < pages.lastIndex) {
                            Text(tc("document page", "Next"))
                            Icon(Icons.AutoMirrored.Rounded.NavigateNext, contentDescription = null)
                        }
                    }
                }
            }
        }
    }
}

@SuppressLint("SetJavaScriptEnabled") // Explicitly disabled for untrusted extracted content.
@Composable
private fun DocumentPageHtml(html: String, modifier: Modifier = Modifier) {
    AndroidView(
        modifier = modifier,
        factory = { context ->
            WebView(context).apply {
                settings.javaScriptEnabled = false
                settings.domStorageEnabled = false
                settings.allowFileAccess = false
                settings.allowContentAccess = false
                settings.blockNetworkLoads = true
                settings.blockNetworkImage = true
                webViewClient = object : WebViewClient() {
                    override fun shouldOverrideUrlLoading(
                        view: WebView,
                        request: WebResourceRequest,
                    ): Boolean = true

                    override fun shouldInterceptRequest(
                        view: WebView,
                        request: WebResourceRequest,
                    ): WebResourceResponse = WebResourceResponse(
                        "text/plain",
                        "UTF-8",
                        ByteArrayInputStream(ByteArray(0)),
                    )
                }
            }
        },
        update = { view ->
            if (view.tag != html) {
                view.tag = html
                view.loadDataWithBaseURL(null, documentPageHtml(html), "text/html", "UTF-8", null)
            }
        },
        onRelease = { view ->
            view.stopLoading()
            view.destroy()
        },
    )
}
