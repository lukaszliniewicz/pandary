package io.github.lukaszliniewicz.pandary.printing

import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong

/**
 * Tracks print jobs whose physical attempt is running in this process. The queue
 * drainer consults the same registry so it never mistakes a live local print for
 * one interrupted by an earlier process.
 */
class ActivePrintRegistry {
    private data class PrintOwnerKey(val workspaceId: String, val jobId: String)

    private val nextToken = AtomicLong()
    private val owners = ConcurrentHashMap<PrintOwnerKey, MutableSet<Long>>()

    fun begin(workspaceId: String, jobId: String): Long {
        val token = nextToken.incrementAndGet()
        val key = PrintOwnerKey(workspaceId, jobId)
        owners.compute(key) { _, existing ->
            (existing ?: ConcurrentHashMap.newKeySet()).apply { add(token) }
        }
        return token
    }

    fun end(workspaceId: String, jobId: String, token: Long) {
        val key = PrintOwnerKey(workspaceId, jobId)
        owners.computeIfPresent(key) { _, existing ->
            existing.remove(token)
            existing.takeIf { it.isNotEmpty() }
        }
    }

    fun isActive(workspaceId: String, jobId: String): Boolean =
        owners[PrintOwnerKey(workspaceId, jobId)]?.isNotEmpty() == true

    companion object {
        /** The single process-wide registry shared by the printing repository and drainer. */
        val shared = ActivePrintRegistry()
    }
}
