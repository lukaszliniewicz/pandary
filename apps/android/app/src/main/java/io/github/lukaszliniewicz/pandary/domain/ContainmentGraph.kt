package io.github.lukaszliniewicz.pandary.domain

/**
 * Walks cached parent links from [candidateId] upward.
 *
 * It stops at a missing link or a repeated id, so a partially cached tree can never
 * loop, and returns false when the chain cannot prove the relationship. Callers exclude
 * the record itself separately; this answers only "is it below that record".
 */
internal inline fun isDescendantIn(
    candidateId: String,
    ancestorId: String,
    parentOf: (String) -> String?,
): Boolean {
    val visited = mutableSetOf<String>()
    var cursor = parentOf(candidateId)
    while (cursor != null && visited.add(cursor)) {
        if (cursor == ancestorId) return true
        cursor = parentOf(cursor)
    }
    return false
}
