package io.github.lukaszliniewicz.pandary.text

import android.app.LocaleManager
import android.content.Context
import android.icu.text.PluralRules
import android.os.Build
import android.os.LocaleList
import androidx.core.content.edit
import java.io.InputStream
import java.text.NumberFormat
import java.util.Locale
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

/**
 * Text for people, in the phone's language. The English text is the key, so it has to be
 * written out in the call: scripts/collect_texts.py collects it from there.
 *
 *     t("Save")
 *     t("Move “{title}” to Trash?", "title" to title)
 *     t("{count, plural, one {# photo} other {# photos}}", "count" to count)
 *
 * The web app writes its messages the same way.
 */
fun t(message: String, vararg values: Pair<String, Any?>): String =
    Translations.text(message, message, values.toMap())

/**
 * The same, for a word that needs telling apart from an identical one:
 * `tc("verb", "Open")` and `tc("state", "Open")` are translated separately.
 */
fun tc(context: String, message: String, vararg values: Pair<String, Any?>): String =
    Translations.text("$context|$message", message, values.toMap())

private const val PREFERENCES = "pandary_language"
private const val CHOSEN = "chosen"

object Translations {
    /** The languages Pandary speaks, by their own names. All but English have a file in translations/. */
    val LANGUAGES = mapOf("en" to "English", "pl" to "Polski")

    @Volatile
    private var messages: Map<String, String> = emptyMap()

    /** For dates, numbers and sorting: the reader's own region, in a language Pandary has. */
    val locale: Locale get() = current.value

    private val current = MutableStateFlow(Locale.UK)

    /** For flows that put texts together, which have to do it again in the new language. */
    val changes: StateFlow<Locale> = current

    // Android's plural rules are not there in a plain unit test, which only sees English.
    @Volatile
    private var pluralForm: (Int) -> String = { if (it == 1) "one" else "other" }

    /** The language chosen for Pandary alone, or null when it follows the phone. */
    fun chosen(context: Context): String? =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.getSystemService(LocaleManager::class.java).applicationLocales
                .takeUnless { it.isEmpty }?.get(0)?.language
        } else {
            preferences(context).getString(CHOSEN, null)
        }

    /** The activity has to be created anew to show it; from Android 13 the system does that. */
    fun choose(context: Context, language: String?) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            context.getSystemService(LocaleManager::class.java).applicationLocales =
                language?.let(LocaleList::forLanguageTags) ?: LocaleList.getEmptyLocaleList()
        } else {
            preferences(context).edit { putString(CHOSEN, language) }
        }
    }

    private fun preferences(context: Context) =
        context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE)

    /** Gets the texts ready. Nothing may show or store a text before this. */
    fun load(context: Context) {
        val phone = context.resources.configuration.locales
        val wanted = listOfNotNull(chosen(context)?.let(Locale::forLanguageTag)) +
            (0 until phone.size()).map(phone::get)
        val language = wanted.map { it.language }.firstOrNull(LANGUAGES::containsKey) ?: "en"
        // A language chosen for the app has no region. From Android 13 it heads this list too.
        val next = (0 until phone.size()).map(phone::get)
            .firstOrNull { it.language == language && it.country.isNotEmpty() }
            ?: if (language == "en") Locale.UK else Locale.forLanguageTag(language)
        if (next == locale) return
        messages = if (language == "en") {
            emptyMap()
        } else {
            context.assets.open("$language.po").use(::readCatalogue)
        }
        val rules = PluralRules.forLocale(next)
        pluralForm = { rules.select(it.toDouble()) }
        current.value = next
    }

    internal fun text(key: String, english: String, values: Map<String, Any?>): String =
        fill(messages[key] ?: english, values, locale, pluralForm)
}

/** The translated entries of a gettext file: `msgid` to `msgstr`. */
internal fun readCatalogue(file: InputStream): Map<String, String> {
    val result = HashMap<String, String>()
    var id = StringBuilder()
    var text = StringBuilder()
    var into = id
    fun finish() {
        if (id.isNotEmpty() && text.isNotEmpty()) result[id.toString()] = text.toString()
        id = StringBuilder()
        text = StringBuilder()
    }
    file.bufferedReader().forEachLine { line ->
        when {
            line.startsWith("msgid ") -> {
                finish()
                into = id
            }

            line.startsWith("msgstr ") -> into = text
        }
        if (!line.startsWith("#") && line.endsWith('"')) {
            into.append(unescape(line.substring(line.indexOf('"') + 1, line.length - 1)))
        }
    }
    finish()
    return result
}

private fun unescape(text: String): String {
    if ('\\' !in text) return text
    val out = StringBuilder()
    var index = 0
    while (index < text.length) {
        val char = text[index++]
        out.append(
            if (char == '\\' && index < text.length) {
                when (val escaped = text[index++]) {
                    'n' -> '\n'
                    't' -> '\t'
                    else -> escaped
                }
            } else {
                char
            },
        )
    }
    return out.toString()
}

/** Fills `{name}`, `{count, number}` and `{count, plural, one {…} other {…}}`. */
internal fun fill(
    message: String,
    values: Map<String, Any?>,
    locale: Locale,
    pluralForm: (Int) -> String,
): String {
    if ('{' !in message) return message
    val out = StringBuilder()
    var index = 0
    while (index < message.length) {
        val char = message[index]
        if (char != '{') {
            out.append(char)
            index++
            continue
        }
        val end = closingBrace(message, index)
        val parts = message.substring(index + 1, end).split(",", limit = 3).map(String::trim)
        val value = values[parts[0]]
        when (parts.getOrNull(1)) {
            null -> out.append(value ?: "")

            "number" -> out.append(NumberFormat.getInstance(locale).format(value))

            "plural" -> {
                val count = (value as Number).toInt()
                val forms = pluralForms(parts[2])
                val form = forms["=$count"] ?: forms[pluralForm(count)] ?: forms.getValue("other")
                val number = NumberFormat.getInstance(locale).format(count)
                out.append(fill(form.replace("#", number), values, locale, pluralForm))
            }

            else -> error("Unknown message format: ${parts[1]}")
        }
        index = end + 1
    }
    return out.toString()
}

private fun pluralForms(text: String): Map<String, String> {
    val forms = HashMap<String, String>()
    var index = 0
    while (true) {
        val open = text.indexOf('{', index)
        if (open < 0) return forms
        val close = closingBrace(text, open)
        forms[text.substring(index, open).trim()] = text.substring(open + 1, close)
        index = close + 1
    }
}

private fun closingBrace(text: String, open: Int): Int {
    var depth = 0
    for (index in open until text.length) {
        if (text[index] == '{') depth++
        if (text[index] == '}' && --depth == 0) return index
    }
    error("Unbalanced braces in “$text”")
}
