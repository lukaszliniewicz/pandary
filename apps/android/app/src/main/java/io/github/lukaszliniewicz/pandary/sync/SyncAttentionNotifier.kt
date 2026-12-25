package io.github.lukaszliniewicz.pandary.sync

import android.Manifest
import android.app.ActivityManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import io.github.lukaszliniewicz.pandary.MainActivity
import io.github.lukaszliniewicz.pandary.R
import io.github.lukaszliniewicz.pandary.data.ACTIVE_WORKSPACE_KEY
import io.github.lukaszliniewicz.pandary.data.local.OutboxAttention
import io.github.lukaszliniewicz.pandary.data.local.PandaryDao
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.text.t
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Says outside the app that a change was refused or needs a decision, once per change. The text
 * holds only numbers, because it can appear on a locked screen.
 */
class SyncAttentionNotifier(
    context: Context,
    private val dao: PandaryDao,
    private val isSignedIn: () -> Boolean,
    private val appIsVisible: () -> Boolean = ::processIsVisible,
) {
    private val context = context.applicationContext
    private val manager = NotificationManagerCompat.from(this.context)
    private val announced = this.context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE)

    /** After background work: announces what is new, and takes back what has been settled. */
    suspend fun update() {
        val changes = changesNeedingAttention() ?: return withdraw()
        if (changes.isEmpty()) {
            settle(changes)
            return
        }
        val known = announced.getStringSet(ANNOUNCED_KEY, null).orEmpty()
        val (old, new) = changes.partition { it.id in known }
        // The Queue badge already shows it to somebody who is using the app.
        val announcedNow = new.isNotEmpty() && !appIsVisible() && announce(changes)
        // Only what is still open is kept, so that a change refused again is announced again.
        remember(if (announcedNow) changes else old)
    }

    /** The Queue has just shown these changes. */
    suspend fun markSeen() = changesNeedingAttention()?.let(::settle) ?: withdraw()

    /** After signing out or changing the workspace: what is shown belongs to the one before. */
    fun withdraw() = manager.cancel(NOTIFICATION_ID)

    /** Null while nobody is signed in. The last workspace stays active then, but is not shown. */
    private suspend fun changesNeedingAttention(): List<OutboxAttention>? {
        if (!withContext(Dispatchers.IO) { isSignedIn() }) return null
        val workspaceId = dao.getSetting(ACTIVE_WORKSPACE_KEY)?.value ?: return emptyList()
        return dao.outboxNeedingAttention(workspaceId)
    }

    private fun settle(changes: List<OutboxAttention>) {
        manager.cancel(NOTIFICATION_ID)
        remember(changes)
    }

    private fun remember(changes: List<OutboxAttention>) {
        announced.edit().putStringSet(ANNOUNCED_KEY, changes.mapTo(HashSet()) { it.id }).apply()
    }

    private fun announce(changes: List<OutboxAttention>): Boolean {
        if (!canNotify(context)) return false
        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_ID,
                t("Changes that need attention"),
                NotificationManager.IMPORTANCE_DEFAULT,
            ),
        )
        val openQueue = PendingIntent.getActivity(
            context,
            0,
            Intent(context, MainActivity::class.java)
                .setAction(ACTION_OPEN_QUEUE)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val conflicts = changes.count { it.state == SyncState.Conflict.name }
        val notification = Notification.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(t("Pandary could not synchronise everything"))
            .setContentText(syncAttentionText(changes.size - conflicts, conflicts))
            .setContentIntent(openQueue)
            .setAutoCancel(true)
            .build()
        return try {
            manager.notify(NOTIFICATION_ID, notification)
            true
        } catch (_: SecurityException) {
            // The permission can be withdrawn between the check and the call.
            false
        }
    }

    companion object {
        const val ACTION_OPEN_QUEUE = "io.github.lukaszliniewicz.pandary.OPEN_QUEUE"
        internal const val NOTIFICATION_ID = 1
        private const val CHANNEL_ID = "sync-attention"
        private const val PREFERENCES = "notifications"
        private const val ANNOUNCED_KEY = "announced_sync_changes"

        fun canNotify(context: Context): Boolean {
            val manager = NotificationManagerCompat.from(context)
            // Missing until the first notification.
            val channel = manager.getNotificationChannel(CHANNEL_ID)
            return manager.areNotificationsEnabled() &&
                channel?.importance != NotificationManager.IMPORTANCE_NONE &&
                (
                    Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
                        ContextCompat.checkSelfPermission(
                            context,
                            Manifest.permission.POST_NOTIFICATIONS,
                        ) == PackageManager.PERMISSION_GRANTED
                    )
        }
    }
}

internal fun syncAttentionText(refused: Int, conflicts: Int): String {
    val refusedText = if (refused > 0) {
        t(
            "{count, plural, one {# change} other {# changes}} could not be saved on the server",
            "count" to refused,
        )
    } else {
        null
    }
    val conflictText = if (conflicts > 0) {
        t(
            "{count, plural, one {# change needs} other {# changes need}} your decision",
            "count" to conflicts,
        )
    } else {
        null
    }
    return listOfNotNull(refusedText, conflictText).joinToString(", ")
}

private fun processIsVisible(): Boolean {
    val process = ActivityManager.RunningAppProcessInfo()
    ActivityManager.getMyMemoryState(process)
    return process.importance <= ActivityManager.RunningAppProcessInfo.IMPORTANCE_FOREGROUND
}
