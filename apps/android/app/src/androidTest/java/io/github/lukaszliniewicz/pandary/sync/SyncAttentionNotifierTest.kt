package io.github.lukaszliniewicz.pandary.sync

import android.Manifest
import android.app.NotificationManager
import android.content.Context
import android.os.Build
import android.service.notification.StatusBarNotification
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.data.ACTIVE_WORKSPACE_KEY
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.SettingEntity
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class SyncAttentionNotifierTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val manager = context.getSystemService(NotificationManager::class.java)
    private lateinit var database: PandaryDatabase
    private var visible = false
    private var signedIn = true
    private lateinit var notifier: SyncAttentionNotifier

    @Before
    fun setUp() = runBlocking {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            InstrumentationRegistry.getInstrumentation().uiAutomation.grantRuntimePermission(
                context.packageName,
                Manifest.permission.POST_NOTIFICATIONS,
            )
        }
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java).build()
        database.pandaryDao().upsertSetting(SettingEntity(ACTIVE_WORKSPACE_KEY, "home"))
        notifier = SyncAttentionNotifier(
            context,
            database.pandaryDao(),
            isSignedIn = { signedIn },
            appIsVisible = { visible },
        )
        notifier.update()
    }

    @After
    fun tearDown() = runBlocking {
        database.clearAllTables()
        signedIn = true
        notifier.update()
        database.close()
    }

    @Test
    fun announcesARefusedChangeOnceUntilItIsRefusedAgain() = runBlocking {
        put("a", "Failed")
        put("elsewhere", "Failed", workspace = "office")
        put("waiting", "Pending")
        notifier.update()
        assertEquals("1 change could not be saved on the server", text())

        manager.cancel(SyncAttentionNotifier.NOTIFICATION_ID)
        notifier.update()
        assertNull(shown())

        put("a", "Pending")
        put("b", "Conflict")
        notifier.update()
        assertEquals("1 change needs your decision", text())

        put("a", "Failed")
        notifier.update()
        assertEquals(
            "1 change could not be saved on the server, 1 change needs your decision",
            text(),
        )
    }

    @Test
    fun takesTheNotificationBackOnceEverythingIsSettled() = runBlocking {
        put("a", "Conflict")
        notifier.update()
        assertNotNull(shown())
        put("a", "Synced")
        notifier.update()
        assertNull(shown())
    }

    @Test
    fun staysQuietForWhatTheQueueHasShownAndWhileTheAppIsOpen() = runBlocking {
        visible = true
        put("a", "Failed")
        notifier.update()
        assertNull(shown())

        notifier.markSeen()
        visible = false
        notifier.update()
        assertNull(shown())

        visible = true
        put("b", "Failed")
        notifier.update()
        visible = false
        notifier.update()
        assertEquals("2 changes could not be saved on the server", text())
    }

    @Test
    fun saysNothingAboutAnAccountThatSignedOut() = runBlocking {
        put("a", "Failed")
        notifier.update()
        assertNotNull(shown())

        signedIn = false
        notifier.update()
        assertNull(shown())

        put("b", "Failed")
        notifier.update()
        notifier.markSeen()
        assertNull(shown())

        // The one from meanwhile is news after signing in again.
        signedIn = true
        notifier.update()
        assertEquals("2 changes could not be saved on the server", text())
    }

    private suspend fun put(id: String, state: String, workspace: String = "home") {
        val entry = OutboxEntity(
            id = id,
            workspaceId = workspace,
            aggregateId = "record-$id",
            operation = "EditNode",
            createdAt = 1,
            state = state,
        )
        if (database.pandaryDao().getOutbox(id) == null) {
            database.pandaryDao().insertOutbox(entry)
        } else {
            database.openHelper.writableDatabase
                .execSQL("UPDATE outbox SET state = ? WHERE id = ?", arrayOf(state, id))
        }
    }

    private fun shown(): StatusBarNotification? {
        InstrumentationRegistry.getInstrumentation().waitForIdleSync()
        Thread.sleep(300)
        return manager.activeNotifications.firstOrNull {
            it.id == SyncAttentionNotifier.NOTIFICATION_ID
        }
    }

    private fun text(): String? =
        shown()?.notification?.extras?.getCharSequence("android.text")?.toString()
}
