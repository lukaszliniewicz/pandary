package io.github.lukaszliniewicz.pandary.printing.bluetooth

import io.github.lukaszliniewicz.pandary.printing.PrinterDetectionRule
import io.github.lukaszliniewicz.pandary.printing.PrinterModel

object PrinterDetectionMatcher {
    fun candidateModelKeys(
        models: List<PrinterModel>,
        transport: String,
        name: String?,
        address: String,
        serviceUuids: Set<String> = emptySet(),
        limit: Int = 8,
    ): List<String> {
        val normalizedName = name?.trim()?.lowercase().orEmpty()
        val normalizedAddress = address.filter(Char::isLetterOrDigit).lowercase()
        val normalizedServices = serviceUuids.mapTo(mutableSetOf()) { it.lowercase() }

        val ranked = models.asSequence()
            .filter { it.transport.kind == transport }
            .mapNotNull { model ->
                val score = model.detectionRules.maxOfOrNull { rule ->
                    scoreRule(
                        rule = rule,
                        name = normalizedName,
                        address = normalizedAddress,
                        serviceUuids = normalizedServices,
                    )
                } ?: 0
                score.takeIf { it > 0 }?.let { model to it }
            }
            .sortedWith(
                compareByDescending<Pair<PrinterModel, Int>> { it.second }
                    .thenBy { it.first.displayName },
            )
            .toList()
        val bestScore = ranked.firstOrNull()?.second ?: return emptyList()
        return ranked.asSequence()
            // Broad one-character vendor prefixes are useful fallbacks, but should
            // not pollute a strong name + service fingerprint match.
            .filter { (_, score) -> score >= bestScore - SCORE_WINDOW }
            .take(limit)
            .map { it.first.key }
            .toList()
    }

    private fun scoreRule(
        rule: PrinterDetectionRule,
        name: String,
        address: String,
        serviceUuids: Set<String>,
    ): Int {
        var score = 0
        val exactNames = buildList {
            addAll(rule.exactNames)
            rule.displayName?.let(::add)
        }
            .map { it.trim().lowercase() }
            .filter(String::isNotBlank)
        val prefixes = rule.prefixes
            .map { it.trim().lowercase() }
            .filter(String::isNotBlank)
        if (exactNames.isNotEmpty() || prefixes.isNotEmpty()) {
            if (name.isBlank()) return 0

            val exactMatch = exactNames.any { it == name }
            val longestPrefix = prefixes
                .filter(name::startsWith)
                .maxOfOrNull(String::length)
            if (!exactMatch && longestPrefix == null) return 0
            if (exactMatch) score += 100
            if (longestPrefix != null) score += 60 + longestPrefix.coerceAtMost(20)
        }

        val macSuffixes = rule.macSuffixes.map { suffix ->
            val normalized = suffix.filter(Char::isLetterOrDigit).lowercase()
            normalized
        }.filter(String::isNotBlank)
        if (macSuffixes.isNotEmpty()) {
            if (macSuffixes.none(address::endsWith)) return 0
            score += 45
        }

        val requiredServices = rule.serviceUuids.map { it.lowercase() }.filter(String::isNotBlank)
        if (requiredServices.isNotEmpty()) {
            if (!requiredServices.all(serviceUuids::contains)) return 0
            score += 90
        }
        return score
    }

    private const val SCORE_WINDOW = 30
}
