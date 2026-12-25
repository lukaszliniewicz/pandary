package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.media.smallPicture
import io.github.lukaszliniewicz.pandary.sync.CatalogueRequest
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import io.github.lukaszliniewicz.pandary.sync.RequestAnswers
import io.github.lukaszliniewicz.pandary.sync.RequestChange
import io.github.lukaszliniewicz.pandary.sync.RequestPart
import io.github.lukaszliniewicz.pandary.sync.RequestPlan
import io.github.lukaszliniewicz.pandary.sync.RequestRecord
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val MAX_WORDS_SENT_BACK = 2_000
private const val PLAN_OUTDATED = "request_plan_outdated"
private val ANSWERED_ELSEWHERE = listOf(404, 409)
private val THING_SIZE = 72.dp
private val CANDIDATE_SIZE = 56.dp
private val PART_SIZE = 36.dp

/**
 * Requests that wait for an answer. They are read and answered online only, so nothing
 * of them is kept on the phone.
 */
class RequestsState(
    private val answers: RequestAnswers,
    private val scope: CoroutineScope,
    /** Something changed on the server that this phone does not know yet. */
    private val onChanged: () -> Unit = {},
) {
    internal var open by mutableStateOf<List<CatalogueRequest>>(emptyList())
        private set

    /** What was just done, for as long as it can be taken back here. */
    internal var done by mutableStateOf<CatalogueRequest?>(null)
        private set
    internal var busy by mutableStateOf(false)
        private set
    internal var notice by mutableStateOf<String?>(null)
        private set
    internal val photos = mutableStateMapOf<String, ImageBitmap>()

    /** Counts reads, so that an earlier one that ends late is ignored. */
    private var latest = 0
    private var account = 0

    val ready: List<CatalogueRequest>
        get() = open.filter { it.state == "ready" && it.plan != null }
    internal val waiting: List<CatalogueRequest>
        get() = open.filter { it.state == "waiting" }

    /** Quiet when it fails: Review says itself that the server could not be reached. */
    fun load() {
        scope.launch { runCatching { read() } }
    }

    /** Somebody else signed in, or nobody. What is still on its way is no longer for them. */
    fun clear() {
        latest += 1
        account += 1
        open = emptyList()
        done = null
        notice = null
        busy = false
        photos.clear()
    }

    internal fun doIt(request: CatalogueRequest, picks: Map<Int, String>) =
        answer(request, { answers.doIt(request, picks) }) {
            done = it
            onChanged()
        }

    internal fun undo() {
        val last = done ?: return
        answer(last, { answers.undo(last) }) {
            done = null
            onChanged()
        }
    }

    internal fun sendBack(request: CatalogueRequest, words: String) =
        answer(request, { answers.sendBack(request, words) }) {
            notice = t("Sent back to your assistant.")
        }

    internal fun drop(request: CatalogueRequest) = answer(request, { answers.drop(request) }) {
        notice = t("Request dropped. The photo and the words stay.")
    }

    private suspend fun read() {
        val mine = ++latest
        val read = answers.open()
        if (mine != latest) return
        open = read
        for (id in read.flatMap(::photosOf).distinct().filter { it !in photos }) {
            val picture = runCatching {
                val bytes = answers.thumbnail(id)
                withContext(Dispatchers.Default) { smallPicture(bytes) }
            }.getOrNull()
            if (mine != latest) return
            if (picture != null) photos[id] = picture
        }
    }

    /** One answer at a time. An old plan or an answer given elsewhere is no failure. */
    private fun <T> answer(request: CatalogueRequest, ask: suspend () -> T, then: (T) -> Unit) {
        if (busy) return
        busy = true
        notice = null
        val asked = account
        scope.launch {
            val result = runCatching { ask() }
            val failure = result.exceptionOrNull()
            if (failure is CancellationException) throw failure
            if (asked != account) return@launch
            val refused = failure as? PandaryApiException
            if (failure == null || refused?.statusCode in ANSWERED_ELSEWHERE) {
                open = open.filterNot { it.id == request.id }
            }
            result.onSuccess(then)
            when {
                failure == null -> Unit

                refused?.errorCode == PLAN_OUTDATED ->
                    notice = t(
                        "Something in it changed in the meantime, so nothing was done. Your assistant will look at it again.",
                    )

                refused?.statusCode in ANSWERED_ELSEWHERE && request == done -> {
                    done = null
                    notice = t("One of its records changed since, so it was not taken back.")
                }

                refused?.statusCode in ANSWERED_ELSEWHERE ->
                    notice = t("Somebody answered it in the meantime.")

                else -> notice = failure.message?.takeIf(String::isNotBlank)
                    ?: t("Pandary could not be reached. Check the connection and try again.")
            }
            busy = false
            if (failure == null || refused != null) load() else lookAgain(request)
        }
    }

    /** The connection broke, so the answer may have arrived although nothing came back. */
    private suspend fun lookAgain(request: CatalogueRequest) {
        if (runCatching { answers.open() }.getOrNull()?.contains(request) == false) {
            notice = t("The connection broke, but your answer arrived.")
            onChanged()
        }
        load()
    }
}

private fun photosOf(request: CatalogueRequest): List<String> = listOfNotNull(thing(request)) +
    request.plan?.parts.orEmpty().flatMap { part ->
        (listOf(part.record) + part.others).mapNotNull(RequestRecord::photoId)
    }

private fun thing(request: CatalogueRequest): String? =
    request.photoIds.firstOrNull() ?: request.record.photoId

internal fun RequestRecord.named(): String =
    listOfNotNull(title ?: t("Untitled record"), code?.let { "#$it" }).joinToString(", ")

/** "1 of 8, from Electronics 1" */
internal fun whereFrom(count: Int, record: RequestRecord): String {
    val quantity = record.quantity
    val place = record.place
    return when {
        quantity != null && quantity > count && place != null -> t(
            "{count, number} of {quantity, number}, from {place}",
            "count" to count,
            "quantity" to quantity,
            "place" to place,
        )

        quantity != null && quantity > count -> t(
            "{count, number} of {quantity, number}, loose",
            "count" to count,
            "quantity" to quantity,
        )

        count > 1 && place != null -> t(
            "all {count, number}, from {place}",
            "count" to count,
            "place" to place,
        )

        count > 1 -> t("all {count, number}, loose", "count" to count)

        place != null -> t("from {place}", "place" to place)

        else -> t("loose")
    }
}

/** The record meant by an unsure part after "Another one" was pressed so many times. */
internal fun RequestPart.afterTurns(turns: Int): RequestRecord =
    (listOf(record) + others).let { it[turns % it.size] }

internal fun LazyListScope.requestItems(state: RequestsState) {
    state.notice?.let { notice ->
        item(key = "request-notice") {
            Text(
                notice,
                style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.testTag("request-notice")
                    .semantics { liveRegion = LiveRegionMode.Polite },
            )
        }
    }
    state.done?.let { done ->
        item(key = "request-done") { DoneRequest(done, enabled = !state.busy, state::undo) }
    }
    items(state.ready, key = { "${it.id}:${it.version}" }) { request ->
        RequestCard(request, checkNotNull(request.plan), state)
    }
    if (state.waiting.isNotEmpty()) {
        item(key = "requests-waiting") { WaitingRequests(state) }
    }
}

@Composable
private fun DoneRequest(done: CatalogueRequest, enabled: Boolean, onUndo: () -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().testTag("request-done")
            .semantics { liveRegion = LiveRegionMode.Polite },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val title = done.record.title
        Text(
            if (title != null) {
                t("“{title}” is done.", "title" to title)
            } else {
                t("“Your request” is done.")
            },
            modifier = Modifier.weight(1f),
        )
        if (done.canUndo) TextButton(onClick = onUndo, enabled = enabled) { Text(t("Undo")) }
    }
}

/** One sentence, a question for each part the assistant was unsure about, and the answer. */
@Composable
private fun RequestCard(request: CatalogueRequest, plan: RequestPlan, state: RequestsState) {
    // How often "Another one" was pressed, for each part.
    var turns by rememberSaveable { mutableStateOf(List(plan.parts.size) { 0 }) }
    var returning by rememberSaveable { mutableStateOf(false) }
    PandaryCard(modifier = Modifier.fillMaxWidth().testTag("request-${request.id}")) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Picture(thing(request)?.let(state.photos::get), THING_SIZE)
                Text(
                    plan.summary,
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f).semantics { heading() },
                )
            }
            if (request.words.isNotBlank()) {
                Text(
                    t("“{words}”", "words" to request.words),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Outcome(plan, state)
            plan.parts.forEachIndexed { position, part ->
                if (!part.sure) {
                    Question(part, part.afterTurns(turns[position]), state) {
                        turns = turns.mapIndexed { at, count ->
                            if (at == position) count + 1 else count
                        }
                    }
                }
            }
            if (plan.also.isNotEmpty()) OtherChanges(plan.also)
            if (returning) {
                NotLikeThis(request, state) { returning = false }
            } else {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(
                        onClick = {
                            state.doIt(
                                request,
                                plan.parts.withIndex().filterNot { it.value.sure }.associate {
                                    it.index to it.value.afterTurns(turns[it.index]).id
                                },
                            )
                        },
                        enabled = !state.busy,
                        modifier = Modifier.testTag("request-do"),
                    ) {
                        Icon(Icons.Rounded.Check, contentDescription = null, Modifier.size(18.dp))
                        Text(t("Do it"), modifier = Modifier.padding(start = 6.dp))
                    }
                    TextButton(onClick = { returning = true }, enabled = !state.busy) {
                        Text(t("Not like this"))
                    }
                }
            }
        }
    }
}

@Composable
private fun Question(
    part: RequestPart,
    record: RequestRecord,
    state: RequestsState,
    onAnother: () -> Unit,
) {
    Surface(
        shape = MaterialTheme.shapes.medium,
        color = MaterialTheme.colorScheme.surface,
        border = BorderStroke(1.dp, PandaryDesign.colors.lineStrong),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Picture(record.photoId?.let(state.photos::get), CANDIDATE_SIZE)
                Column(
                    modifier = Modifier.weight(1f)
                        .semantics { liveRegion = LiveRegionMode.Polite },
                ) {
                    Text(
                        t("Is this the {said}?", "said" to part.said),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    Text(record.named(), style = MaterialTheme.typography.titleSmall)
                    Text(
                        whereFrom(part.count, record),
                        style = MaterialTheme.typography.bodySmall,
                        color = PandaryDesign.colors.muted,
                    )
                }
            }
            if (part.others.isNotEmpty()) {
                OutlinedButton(
                    onClick = onAnother,
                    enabled = !state.busy,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Icon(Icons.Rounded.Refresh, contentDescription = null, Modifier.size(18.dp))
                    Text(t("Another one"), modifier = Modifier.padding(start = 6.dp))
                }
            }
        }
    }
}

@Composable
private fun OtherChanges(changes: List<RequestChange>) {
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Text(
            t("Other changes"),
            style = MaterialTheme.typography.titleSmall,
            color = PandaryDesign.colors.warning,
        )
        changes.forEach { change ->
            Text(
                listOfNotNull(change.record?.named(), change.what).joinToString(": "),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

@Composable
private fun NotLikeThis(request: CatalogueRequest, state: RequestsState, onCancel: () -> Unit) {
    var words by rememberSaveable { mutableStateOf("") }
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { focus.requestFocus() }
    OutlinedTextField(
        value = words,
        onValueChange = { words = it.take(MAX_WORDS_SENT_BACK) },
        label = { Text(t("What should be different?")) },
        enabled = !state.busy,
        minLines = 2,
        modifier = Modifier.fillMaxWidth().focusRequester(focus).testTag("request-words"),
    )
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Button(
            onClick = { state.sendBack(request, words.trim()) },
            enabled = !state.busy && words.isNotBlank(),
        ) { Text(t("Send back")) }
        TextButton(onClick = onCancel, enabled = !state.busy) { Text(t("Cancel")) }
        TextButton(onClick = { state.drop(request) }, enabled = !state.busy) {
            Text(t("Drop the request"), color = MaterialTheme.colorScheme.error)
        }
    }
}

/** What the sentence above stands for: the chosen records, so that a wrong one is seen. */
@Composable
private fun Outcome(plan: RequestPlan, state: RequestsState) {
    val name = plan.name
    val place = plan.place
    val becomes = when {
        name != null && place != null -> t(
            "“{name}” in {place}",
            "name" to name,
            "place" to place,
        )

        name != null -> t("“{name}”", "name" to name)

        place != null -> t("in {place}", "place" to place)

        else -> null
    }
    if (becomes != null) {
        Text(becomes, style = MaterialTheme.typography.bodyMedium)
    }
    plan.parts.filter(RequestPart::sure).forEach { part ->
        Row(
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Picture(part.record.photoId?.let(state.photos::get), PART_SIZE)
            Column(modifier = Modifier.weight(1f)) {
                Text(part.record.named(), style = MaterialTheme.typography.bodyMedium)
                Text(
                    whereFrom(part.count, part.record),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
    }
}

/** What an assistant still has to look at. Folded, since there is nothing to decide. */
@Composable
private fun WaitingRequests(state: RequestsState) {
    var shown by rememberSaveable { mutableStateOf(false) }
    val count = state.waiting.size
    Column(modifier = Modifier.fillMaxWidth()) {
        TextButton(
            onClick = { shown = !shown },
            modifier = Modifier.testTag("requests-waiting"),
        ) {
            Text(
                t(
                    "{count, plural, one {# request waits for your assistant} other {# requests wait for your assistant}}",
                    "count" to count,
                ),
            )
        }
        if (shown) {
            state.waiting.forEach { request ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(modifier = Modifier.weight(1f).padding(start = 12.dp)) {
                        Text(
                            when {
                                request.words.isNotBlank() -> t(
                                    "“{words}”",
                                    "words" to request.words,
                                )

                                request.arriving -> t("Still arriving")

                                else -> t("A recording without words yet")
                            },
                            style = MaterialTheme.typography.bodyMedium,
                            maxLines = 3,
                            overflow = TextOverflow.Ellipsis,
                        )
                        request.feedback?.let {
                            Text(
                                it,
                                style = MaterialTheme.typography.bodySmall,
                                color = PandaryDesign.colors.muted,
                            )
                        }
                    }
                    TextButton(onClick = { state.drop(request) }, enabled = !state.busy) {
                        Text(t("Drop"))
                    }
                }
            }
        }
    }
}

@Composable
private fun Picture(picture: ImageBitmap?, size: Dp) {
    Surface(
        shape = MaterialTheme.shapes.small,
        color = MaterialTheme.colorScheme.surfaceVariant,
        contentColor = MaterialTheme.colorScheme.primary,
        modifier = Modifier.size(size),
    ) {
        if (picture == null) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Icon(Icons.Rounded.Build, contentDescription = null, Modifier.size(size / 3))
            }
        } else {
            Image(
                picture,
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(),
            )
        }
    }
}
