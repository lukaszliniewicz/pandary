package io.github.lukaszliniewicz.pandary.printing

import kotlinx.serialization.decodeFromString
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LabelLayoutTest {
    @Test
    fun recordCodeBecomesTheBoldFirstLineAndHumanCodeMovesLast() {
        val lines = labelTextLines(
            document = document(code = "12"),
            fields = LabelFieldSpecification(breadcrumb = true),
            compact = false,
        )

        assertEquals(
            listOf(
                LabelTextRole.Code to "12",
                LabelTextRole.Name to "Cordless drill",
                LabelTextRole.Kind to "Item",
                LabelTextRole.Breadcrumb to "House / Garage",
                LabelTextRole.HumanCode to "8P7K2-MQ4S1-H",
            ),
            lines.map { line -> line.role to line.text },
        )
    }

    @Test
    fun withoutACodeTheExistingHumanCodeFirstLayoutIsUnchanged() {
        val lines = labelTextLines(
            document = document(code = null),
            fields = LabelFieldSpecification(),
            compact = false,
        )

        assertEquals(LabelTextRole.HumanCode, lines.first().role)
        assertEquals("8P7K2-MQ4S1-H", lines.first().text)
        assertEquals(1, lines.count { line -> line.role == LabelTextRole.HumanCode })
    }

    @Test
    fun aTemplateCanTurnTheFieldOffAndThenHumanCodeKeepsItsPlace() {
        val fields = LabelFieldSpecification(code = false)
        val lines = labelTextLines(document(code = "12"), fields, compact = false)

        assertEquals(LabelTextRole.HumanCode, lines.first().role)
        assertEquals("8P7K2-MQ4S1-H", lines.first().text)
        assertFalse(lines.any { line -> line.role == LabelTextRole.Code })
    }

    @Test
    fun aBlankCodeIsNotPrinted() {
        val lines = labelTextLines(
            document = document(code = "   "),
            fields = LabelFieldSpecification(),
            compact = false,
        )

        assertFalse(lines.any { line -> line.role == LabelTextRole.Code })
        assertEquals(
            "8P7K2-MQ4S1-H",
            lines.single { line -> line.role == LabelTextRole.HumanCode }.text,
        )
    }

    @Test
    fun compactStockDropsHumanCodeBeforeItDropsTheName() {
        val compact = labelTextLines(document(code = "box_3"), LabelFieldSpecification(), true)

        assertEquals(
            listOf(LabelTextRole.Code to "box_3", LabelTextRole.Name to "Cordless drill"),
            compact.map { line -> line.role to line.text },
        )
        assertFalse(compact.any { line -> line.role == LabelTextRole.HumanCode })

        val withoutCode = labelTextLines(document(code = null), LabelFieldSpecification(), true)
        assertEquals(
            listOf(
                LabelTextRole.HumanCode to "8P7K2-MQ4S1-H",
                LabelTextRole.Name to "Cordless drill",
            ),
            withoutCode.map { line -> line.role to line.text },
        )
    }

    @Test
    fun storedTemplateWithoutTheCodeFlagAndAnOlderDocumentStillDecode() {
        val legacyTemplate = PrinterJson.format.decodeFromString<LabelTemplateSpecification>(
            """{"schema_version":1,"layout":"adaptive","margins_mm":1.0,"orientation":"auto"}""",
        )
        assertTrue(legacyTemplate.fields.code)
        assertTrue(legacyTemplate.fields.humanCode)

        val legacyDocument = PrinterJson.format.decodeFromString<LabelDocument>(
            """{"schema_version":1,"label_id":null,"payload":"P1:token",""" +
                """"human_code":"8P7K2-MQ4S1-H","name":"Drill","kind":"Item"}""",
        )
        assertNull(legacyDocument.code)
        assertEquals("8P7K2-MQ4S1-H", legacyDocument.humanCode)

        val newDocument = PrinterJson.format.decodeFromString<LabelDocument>(
            """{"schema_version":1,"label_id":null,"payload":"P1:token",""" +
                """"human_code":"8P7K2-MQ4S1-H","code":"12","name":"Drill","kind":"Item"}""",
        )
        assertEquals("12", newDocument.code)

        // QR content is resolved from the template and the token, never from the code.
        val templateJson = """{"fields":{"code":true}}"""
        val templateWithCodeField =
            PrinterJson.format.decodeFromString<LabelTemplateSpecification>(templateJson)
        assertEquals("label_token", templateWithCodeField.code.payload)
    }

    private fun document(code: String?) = LabelDocument(
        labelId = null,
        payload = "P1:token",
        humanCode = "8P7K2-MQ4S1-H",
        code = code,
        name = "Cordless drill",
        kind = "Item",
        breadcrumb = listOf("House", "Garage"),
    )
}
