package io.github.lukaszliniewicz.pandary.text

import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Test

class TranslationsTest {
    private val polish = Locale.forLanguageTag("pl")

    /** The rules CLDR gives Polish whole numbers. */
    private fun polishForm(count: Int) = when {
        count == 1 -> "one"
        count % 10 in 2..4 && count % 100 !in 12..14 -> "few"
        else -> "many"
    }

    private fun inPolish(message: String, vararg values: Pair<String, Any?>) =
        fill(message, values.toMap(), polish, ::polishForm)

    @Test
    fun `English fills in its own text`() {
        assertEquals("Save", t("Save"))
        assertEquals("Move “Drill” to Trash?", t("Move “{title}” to Trash?", "title" to "Drill"))
        val photos = "{count, plural, one {# photo} other {# photos}}"
        assertEquals("1 photo", t(photos, "count" to 1))
        assertEquals("1,204 photos", t(photos, "count" to 1204))
    }

    @Test
    fun `a language with more plural forms gets them`() {
        val message = "{count, plural, one {# zdjęcie} few {# zdjęcia} many {# zdjęć} " +
            "other {# zdjęcia}} w „{place}”"
        assertEquals("1 zdjęcie w „Garaż”", inPolish(message, "count" to 1, "place" to "Garaż"))
        assertEquals("3 zdjęcia w „Garaż”", inPolish(message, "count" to 3, "place" to "Garaż"))
        assertEquals("12 zdjęć w „Garaż”", inPolish(message, "count" to 12, "place" to "Garaż"))
    }

    @Test
    fun `an exact number wins and a value never counts as markup`() {
        assertEquals("nic", inPolish("{n, plural, =0 {nic} other {#}}", "n" to 0))
        assertEquals("{x} razy 2", inPolish("{name} razy {n}", "name" to "{x}", "n" to 2))
    }

    @Test
    fun `a gettext file gives only what is translated`() {
        val file = """
            msgid ""
            msgstr ""
            "Language: pl\n"

            #: ui/A.kt
            msgid "Save"
            msgstr "Zapisz"

            msgid "Not done yet"
            msgstr ""

            msgid ""
            "A long text "
            "in \"two\" lines"
            msgstr ""
            "Długi tekst\n"
            "w dwóch"

            #~ msgid "Gone"
            #~ msgstr "Nie ma"
        """.trimIndent()
        assertEquals(
            mapOf(
                "Save" to "Zapisz",
                "A long text in \"two\" lines" to "Długi tekst\nw dwóch",
            ),
            readCatalogue(file.byteInputStream()),
        )
    }
}
