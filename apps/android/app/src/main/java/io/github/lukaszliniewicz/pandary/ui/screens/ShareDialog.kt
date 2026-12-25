package io.github.lukaszliniewicz.pandary.ui.screens

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.media.smallPicture
import io.github.lukaszliniewicz.pandary.sync.CreatedShareLink
import io.github.lukaszliniewicz.pandary.sync.RecordSharing
import io.github.lukaszliniewicz.pandary.sync.ShareBook
import io.github.lukaszliniewicz.pandary.sync.ShareLink
import io.github.lukaszliniewicz.pandary.sync.ShareLinkRequest
import io.github.lukaszliniewicz.pandary.sync.ShareOptions
import io.github.lukaszliniewicz.pandary.sync.ShareProperty
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.propertyName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.io.IOException
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val DESCRIPTION = "description"
private const val BOOK = "book"
private const val PHOTO = "photo:"
private const val PROPERTY = "property:"
private const val DEFAULT_DAYS = 7
private const val PHOTO_SIZE_DP = 76f
private val DURATIONS: List<Pair<Int, String>>
    get() = listOf(
        1 to t("1 day"),
        7 to t("1 week"),
        30 to t("1 month"),
        90 to t("3 months"),
    )

/** What the server suggests, as ticks: only what describes the thing. */
internal fun suggestedTicks(options: ShareOptions): List<String> = buildList {
    if (options.description != null) add(DESCRIPTION)
    if (options.book != null) add(BOOK)
    options.photos.filter { it.suggested }.forEach { add(PHOTO + it.id) }
    options.properties.filter { it.suggested }.forEach { add(PROPERTY + it.key) }
}

/** The ticks as the server takes them, without any it no longer offers. */
internal fun shareRequest(options: ShareOptions, ticks: List<String>, days: Int) = ShareLinkRequest(
    description = DESCRIPTION in ticks && options.description != null,
    book = BOOK in ticks && options.book != null,
    photoIds = options.photos.map { it.id }.filter { PHOTO + it in ticks },
    propertyKeys = options.properties.map { it.key }.filter { PROPERTY + it in ticks },
    days = days,
)

/** The day a link ends, with the time as well when it is close. */
internal fun shareUntil(expiresAt: String, now: Instant = Instant.now()): String {
    val end = runCatching { Instant.parse(expiresAt) }.getOrNull() ?: return expiresAt
    val local = end.atZone(ZoneId.systemDefault())
    val day = longDate(local.toLocalDate())
    if (Duration.between(now, end) > Duration.ofDays(2)) return day
    return "$day, ${local.format(
        DateTimeFormatter.ofLocalizedTime(FormatStyle.SHORT).withLocale(Translations.locale),
    )}"
}

internal fun shareText(property: ShareProperty): String = property.text
    .takeIf { property.valueType == "date" }
    ?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
    ?.let(::longDate)
    ?: property.text

internal fun shareText(book: ShareBook): String =
    (listOf(book.subtitle) + book.authors + book.publisher + book.published + book.isbn)
        .filterNot { it.isNullOrBlank() }
        .joinToString(", ")
        .ifEmpty { t("Its details") }

/** Names the record as the link will, so nobody shares a name they have not seen. */
internal fun shareHeading(options: ShareOptions): String {
    val name = options.title ?: t("Unnamed ({kind})", "kind" to kindName(options.kind))
    return detailPreviewText(t("Share “{name}”", "name" to name), DETAIL_ROW_LABEL_MAX_CHARS)
}

private fun sendLink(context: Context, title: String?, url: String) {
    val send = Intent(Intent.ACTION_SEND)
        .setType("text/plain")
        .putExtra(Intent.EXTRA_TEXT, url)
    if (title != null) send.putExtra(Intent.EXTRA_SUBJECT, title)
    context.startActivity(Intent.createChooser(send, null))
}

/**
 * One share dialog, for the record it was opened on. Its requests run in [scope], which
 * outlives the screen, and nothing here is written to the phone, least of all a link.
 */
class ShareState(
    private val nodeId: String,
    /** The record's photos on this phone, to recognise them by. */
    internal val images: List<CatalogueEvidenceImage>,
    private val sharing: RecordSharing,
    private val scope: CoroutineScope,
) {
    internal var options by mutableStateOf<ShareOptions?>(null)
        private set
    internal var links by mutableStateOf<List<ShareLink>>(emptyList())
        private set
    internal var ticks by mutableStateOf<List<String>>(emptyList())
        private set
    internal var days by mutableIntStateOf(DEFAULT_DAYS)
    internal var created by mutableStateOf<CreatedShareLink?>(null)
        private set

    /** Whether the new link went to another app at least once. */
    internal var handedOver by mutableStateOf(false)
    internal var busy by mutableStateOf(false)
        private set
    internal var problem by mutableStateOf<String?>(null)
        private set
    internal val remotePhotos = mutableStateMapOf<String, ImageBitmap>()

    fun load() = attempt {
        read()
        val offered = checkNotNull(options)
        ticks = suggestedTicks(offered)
        scope.launch { readPhotos(offered) }
    }

    internal fun toggle(tick: String) {
        ticks = if (tick in ticks) ticks - tick else ticks + tick
    }

    internal fun make() {
        val offered = options ?: return
        if (created != null) return
        attempt {
            try {
                created = sharing.create(nodeId, shareRequest(offered, ticks, days))
            } catch (error: IOException) {
                // The link may exist although its answer was lost. Then it is listed.
                runCatching { read() }
                throw error
            }
        }
    }

    internal fun stop(link: ShareLink) = attempt {
        sharing.stop(link.id)
        links = links - link
    }

    private suspend fun read() {
        val (offered, working) = sharing.read(nodeId)
        options = offered
        links = working
    }

    /** Photos taken elsewhere are fetched, so that nobody ticks one unseen. */
    private suspend fun readPhotos(offered: ShareOptions) {
        val here = images.filter { it.verifiedLocalOriginalOrNull() != null }.map { it.mediaId }
        offered.photos.filter { it.id !in here }.forEach { photo ->
            runCatching {
                val bytes = sharing.thumbnail(photo.id)
                withContext(Dispatchers.Default) { smallPicture(bytes) }
            }.getOrNull()?.let { remotePhotos[photo.id] = it }
        }
    }

    /** One request at a time; the reason it failed stays on screen. */
    private fun attempt(action: suspend () -> Unit) {
        if (busy) return
        busy = true
        problem = null
        scope.launch {
            val failure = runCatching { action() }.exceptionOrNull()
            busy = false
            if (failure is CancellationException) throw failure
            problem = failure?.let {
                it.message?.takeIf(String::isNotBlank)
                    ?: t("Pandary could not be reached. Check the connection and try again.")
            }
        }
    }
}

/** Choose what a link shows, make it, and hand it to another app. */
@Composable
internal fun ShareDialog(
    state: ShareState,
    onDismiss: () -> Unit,
    onSend: ((url: String) -> Unit)? = null,
) {
    val context = LocalContext.current
    val send = onSend ?: { url -> sendLink(context, state.options?.title, url) }
    val options = state.options
    val created = state.created
    val waiting = state.busy && options != null
    LaunchedEffect(created) {
        if (created != null && !state.handedOver) {
            state.handedOver = true
            send(created.url)
        }
    }

    AlertDialog(
        // A new link is shown once, so only Done puts it away.
        onDismissRequest = { if (!waiting && created == null) onDismiss() },
        modifier = Modifier.testTag("share-dialog"),
        title = {
            Text(options?.let(::shareHeading) ?: t("Share"))
        },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                when {
                    created != null -> CreatedLink(created)

                    options != null -> {
                        state.links.forEach { link ->
                            WorkingLink(link, enabled = !state.busy) { state.stop(link) }
                        }
                        ShareChoices(state, options, enabled = !state.busy)
                    }

                    state.problem == null -> CircularProgressIndicator(
                        Modifier.align(Alignment.CenterHorizontally),
                    )
                }
                state.problem?.let {
                    Text(
                        it,
                        color = MaterialTheme.colorScheme.error,
                        modifier = Modifier.testTag("share-problem"),
                    )
                }
            }
        },
        confirmButton = {
            when {
                created != null -> Button(
                    onClick = { send(created.url) },
                    modifier = Modifier.testTag("share-send"),
                ) { Text(t("Send")) }

                options != null -> Button(
                    onClick = state::make,
                    enabled = !state.busy,
                    modifier = Modifier.testTag("share-create"),
                ) { Text(t("Make link")) }

                state.problem != null -> Button(onClick = { state.load() }) { Text(t("Try again")) }
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss, enabled = !waiting) {
                Text(if (created == null) t("Cancel") else t("Done"))
            }
        },
    )
}

@Composable
private fun CreatedLink(created: CreatedShareLink) {
    Text(
        t(
            "The link works until {expiresAt}. Send or copy it now: it is shown only this once.",
            "expiresAt" to shareUntil(created.link.expiresAt),
        ),
    )
    SelectionContainer {
        Text(
            created.url,
            style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.testTag("share-url"),
        )
    }
}

/** A link made before, which can be stopped here but not read again. */
@Composable
private fun WorkingLink(link: ShareLink, enabled: Boolean, onStop: () -> Unit) {
    var asking by rememberSaveable(link.id) { mutableStateOf(false) }
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(t("Shared until {expiresAt}", "expiresAt" to shareUntil(link.expiresAt)))
            Text(
                when (link.openedCount) {
                    0 -> t("Not opened yet")

                    else -> t(
                        "{count, plural, one {Opened once} other {Opened # times}}",
                        "count" to link.openedCount,
                    )
                },
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
            // Away from Stop, so a double tap cannot confirm what cannot be undone.
            if (asking) {
                TextButton(
                    onClick = onStop,
                    enabled = enabled,
                    contentPadding = PaddingValues(end = 12.dp),
                    modifier = Modifier.testTag("share-stop-confirm"),
                ) { Text(t("Stop for good")) }
            }
        }
        TextButton(
            onClick = { asking = !asking },
            enabled = enabled,
            modifier = Modifier.testTag("share-stop"),
        ) { Text(if (asking) t("Keep") else t("Stop")) }
    }
}

@Composable
private fun ShareChoices(state: ShareState, options: ShareOptions, enabled: Boolean) {
    val (plain, others) = options.properties.partition { it.suggested }

    @Composable
    fun Tick(label: String, text: String, tick: String) =
        ShareTick(label, text, tick in state.ticks, enabled, tick) { state.toggle(tick) }

    Text(t("Anybody who has the link sees the name and what you tick here, without an account."))
    if (options.photos.isNotEmpty()) {
        ShareHeading(t("Photos"))
        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            options.photos.forEachIndexed { index, photo ->
                val tick = PHOTO + photo.id
                PhotoTick(
                    number = index + 1,
                    bitmap = rememberEvidenceThumbnail(
                        state.images.firstOrNull { it.mediaId == photo.id },
                        PHOTO_SIZE_DP,
                    ) ?: state.remotePhotos[photo.id],
                    ticked = tick in state.ticks,
                    enabled = enabled,
                ) { state.toggle(tick) }
            }
        }
        Text(
            t("The place and time a photo was taken stay here."),
            style = MaterialTheme.typography.bodySmall,
            color = PandaryDesign.colors.muted,
        )
    }
    if (options.description != null || options.book != null || plain.isNotEmpty()) {
        ShareHeading(t("Details"))
        options.description?.let { Tick(t("Description"), it, DESCRIPTION) }
        options.book?.let { Tick(t("Book"), shareText(it), BOOK) }
        plain.forEach { Tick(propertyName(it.displayName), shareText(it), PROPERTY + it.key) }
    }
    if (others.isNotEmpty()) {
        ShareHeading(t("Private unless you tick it"))
        others.forEach { Tick(propertyName(it.displayName), shareText(it), PROPERTY + it.key) }
    }
    ShareHeading(t("Works for"))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        DURATIONS.forEach { (length, label) ->
            Row(
                modifier = Modifier
                    .selectable(
                        selected = state.days == length,
                        enabled = enabled,
                        role = Role.RadioButton,
                    ) { state.days = length }
                    .padding(vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                RadioButton(selected = state.days == length, onClick = null, enabled = enabled)
                Text(label)
            }
        }
    }
}

@Composable
private fun ShareHeading(text: String) = Text(
    text,
    style = MaterialTheme.typography.titleSmall,
    color = MaterialTheme.colorScheme.onSurface,
    modifier = Modifier.padding(top = 6.dp).semantics { heading() },
)

@Composable
private fun ShareTick(
    label: String,
    text: String,
    ticked: Boolean,
    enabled: Boolean,
    tag: String,
    onToggle: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .toggleable(ticked, enabled = enabled, role = Role.Checkbox) { onToggle() }
            .padding(vertical = 4.dp)
            .testTag("share-$tag"),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Checkbox(checked = ticked, onCheckedChange = null, enabled = enabled)
        Column {
            Text(label, color = MaterialTheme.colorScheme.onSurface)
            Text(text, style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun PhotoTick(
    number: Int,
    bitmap: ImageBitmap?,
    ticked: Boolean,
    enabled: Boolean,
    onToggle: () -> Unit,
) {
    val shape = RoundedCornerShape(10.dp)
    Box(
        modifier = Modifier
            .size(PHOTO_SIZE_DP.dp)
            .clip(shape)
            .background(MaterialTheme.colorScheme.surfaceVariant)
            .then(
                if (ticked) {
                    Modifier.border(2.dp, MaterialTheme.colorScheme.primary, shape)
                } else {
                    Modifier
                },
            )
            .toggleable(ticked, enabled = enabled, role = Role.Checkbox) { onToggle() }
            .semantics { contentDescription = t("Photo {number}", "number" to number) }
            .testTag("share-photo-$number"),
    ) {
        if (bitmap == null) {
            Text("$number", Modifier.align(Alignment.Center))
        } else {
            Image(
                bitmap = bitmap,
                contentDescription = null,
                modifier = Modifier.fillMaxSize(),
                contentScale = ContentScale.Crop,
            )
        }
        Box(
            Modifier
                .padding(4.dp)
                .clip(RoundedCornerShape(6.dp))
                .background(MaterialTheme.colorScheme.surface),
        ) {
            Checkbox(checked = ticked, onCheckedChange = null, enabled = enabled)
        }
    }
}
