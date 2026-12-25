package io.github.lukaszliniewicz.pandary.printing.bluetooth

import io.github.lukaszliniewicz.pandary.printing.PrinterCapability
import io.github.lukaszliniewicz.pandary.printing.PrinterDetectionRule
import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterImagePipeline
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProtocol
import io.github.lukaszliniewicz.pandary.printing.PrinterTransport
import org.junit.Assert.assertEquals
import org.junit.Test

class PrinterDetectionMatcherTest {
    @Test
    fun strongExactNameSuppressesBroadPrefixAndWrongTransportIsExcluded() {
        val exact = model(
            key = "niimbot_b1",
            transport = "ble",
            rule = PrinterDetectionRule(exactNames = listOf("B1"), prefixes = listOf("B")),
        )
        val prefix = model(
            key = "generic_b",
            transport = "ble",
            rule = PrinterDetectionRule(prefixes = listOf("B")),
        )
        val classic = model(
            key = "classic_b1",
            transport = "bluetooth_classic",
            rule = PrinterDetectionRule(exactNames = listOf("B1")),
        )

        assertEquals(
            listOf("niimbot_b1"),
            PrinterDetectionMatcher.candidateModelKeys(
                models = listOf(prefix, classic, exact),
                transport = "ble",
                name = "B1",
                address = "AA:BB:CC:DD:EE:FF",
            ),
        )
    }

    @Test
    fun serviceAndMacRulesCanIdentifyAnUnhelpfullyNamedPrinter() {
        val model = model(
            key = "cat_pd01",
            transport = "ble",
            rule = PrinterDetectionRule(
                macSuffixes = listOf("CA:FE"),
                serviceUuids = listOf("0000ae30-0000-1000-8000-00805f9b34fb"),
            ),
        )

        assertEquals(
            listOf("cat_pd01"),
            PrinterDetectionMatcher.candidateModelKeys(
                models = listOf(model),
                transport = "ble",
                name = "Printer",
                address = "00:11:22:33:CA:FE",
                serviceUuids = setOf("0000AE30-0000-1000-8000-00805F9B34FB"),
            ),
        )
    }

    @Test
    fun verifiedNiimbotServiceSuppressesAnOverbroadDSeriesFallback() {
        val niimbot = model(
            key = "niimbot_d110",
            transport = "ble",
            rule = PrinterDetectionRule(
                prefixes = listOf("D11"),
                serviceUuids = listOf("e7810a71-73ae-499d-8c15-faa9aef0c3f2"),
            ),
        )
        val broadFallback = model(
            key = "phomemo_d30",
            transport = "ble",
            rule = PrinterDetectionRule(prefixes = listOf("D")),
        )

        assertEquals(
            listOf("niimbot_d110"),
            PrinterDetectionMatcher.candidateModelKeys(
                models = listOf(broadFallback, niimbot),
                transport = "ble",
                name = "D11-E409040849",
                address = "00:11:22:33:44:55",
                serviceUuids = setOf("E7810A71-73AE-499D-8C15-FAA9AEF0C3F2"),
            ),
        )
    }

    @Test
    fun macSuffixIsARequiredQualifierRatherThanAnIndependentHint() {
        val pd01 = model(
            key = "pd01_v5g",
            transport = "ble",
            rule = PrinterDetectionRule(exactNames = listOf("PD01")),
        )
        val legacyMacVariant = model(
            key = "yt01_mac59",
            transport = "ble",
            rule = PrinterDetectionRule(
                exactNames = listOf("PD01"),
                macSuffixes = listOf("59"),
            ),
        )

        assertEquals(
            listOf("pd01_v5g"),
            PrinterDetectionMatcher.candidateModelKeys(
                models = listOf(legacyMacVariant, pd01),
                transport = "ble",
                name = "PD01",
                address = "D1:11:03:1D:BE:BB",
            ),
        )
    }

    private fun model(key: String, transport: String, rule: PrinterDetectionRule) = PrinterModel(
        key = key,
        displayName = key,
        vendor = "test",
        androidSupport = "catalogued",
        protocol = PrinterProtocol("test"),
        transport = PrinterTransport(transport),
        geometry = PrinterGeometry(203, 384, 384, 0),
        imagePipeline = PrinterImagePipeline("packed_1bpp"),
        capabilities = emptyMap<String, PrinterCapability>(),
        detectionRules = listOf(rule),
    )
}
