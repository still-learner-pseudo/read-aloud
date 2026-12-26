package io.github.stilllearner.readaloud

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaMetadata
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.compose.runtime.snapshotFlow
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/** Keeps reading while the screen is off, with controls on the lock screen and headset. */
class PlaybackService : Service() {
    private val scope = MainScope()
    private val model get() = (application as ReadAloudApp).model
    private lateinit var session: MediaSession
    private lateinit var audio: AudioManager
    private lateinit var wake: PowerManager.WakeLock
    private var pausedByOthers = false
    private var hasFocus = false

    private val focus by lazy {
        AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
            .setAudioAttributes(Speaker.ATTRIBUTES)
            .setWillPauseWhenDucked(true) // speech under other sound cannot be followed
            .setOnAudioFocusChangeListener { change ->
                when {
                    change == AudioManager.AUDIOFOCUS_GAIN -> if (pausedByOthers) model.resume()
                    model.isReading -> {
                        model.pause()
                        pausedByOthers = change != AudioManager.AUDIOFOCUS_LOSS
                    }
                }
            }
            .build()
    }

    private val unplugged = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) = model.pause()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        audio = getSystemService(AudioManager::class.java)
        wake = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "read-aloud:speech")
            .apply { setReferenceCounted(false) }
        getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, "Reading", NotificationManager.IMPORTANCE_LOW),
        )
        session = MediaSession(this, "read-aloud").apply {
            setCallback(object : MediaSession.Callback() {
                override fun onPlay() = model.toggleIf(!model.isReading)

                override fun onPause() = model.pause()

                override fun onStop() = model.stop()

                override fun onSkipToNext() = model.step(1)

                override fun onSkipToPrevious() = model.step(-1)
            })
            isActive = true
        }
        registerReceiver(unplugged, IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY))
        scope.launch { snapshotFlow { model.playback to model.page }.collect { update() } }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        show()
        when (intent?.action) {
            TOGGLE -> model.toggle()
            BACK -> model.step(-1)
            FORWARD -> model.step(1)
        }
        return START_NOT_STICKY
    }

    private fun update() {
        when (model.playback) {
            Playback.PLAYING, Playback.LOADING -> {
                pausedByOthers = false
                if (!hasFocus) {
                    hasFocus =
                        audio.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
                    if (!hasFocus) return model.pause()
                }
                wake.acquire(4 * 60 * 60 * 1000L)
                show()
            }
            Playback.PAUSED -> {
                wake.release()
                show()
                stopForeground(STOP_FOREGROUND_DETACH)
            }
            Playback.STOPPED -> {
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
            }
        }
    }

    private fun show() {
        val state = if (model.isReading) PlaybackState.STATE_PLAYING else PlaybackState.STATE_PAUSED
        session.setPlaybackState(
            PlaybackState.Builder()
                .setActions(
                    PlaybackState.ACTION_PLAY or PlaybackState.ACTION_PAUSE or
                        PlaybackState.ACTION_PLAY_PAUSE or PlaybackState.ACTION_STOP or
                        PlaybackState.ACTION_SKIP_TO_NEXT or PlaybackState.ACTION_SKIP_TO_PREVIOUS,
                )
                .setState(state, PlaybackState.PLAYBACK_POSITION_UNKNOWN, model.speed)
                .build(),
        )
        val title = model.document?.name.orEmpty()
        val place = "Page ${model.page + 1} of ${model.document?.sizes?.size ?: 0}"
        session.setMetadata(
            MediaMetadata.Builder()
                .putString(MediaMetadata.METADATA_KEY_TITLE, title)
                .putString(MediaMetadata.METADATA_KEY_ARTIST, place)
                .build(),
        )
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        val toggle = if (model.isReading) {
            action(R.drawable.ic_pause, "Pause", TOGGLE)
        } else {
            action(R.drawable.ic_play, "Play", TOGGLE)
        }
        val notification = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_status)
            .setContentTitle(title)
            .setContentText(place)
            .setContentIntent(open)
            .setOngoing(model.isReading)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .addAction(action(R.drawable.ic_back, "Previous sentence", BACK))
            .addAction(toggle)
            .addAction(action(R.drawable.ic_forward, "Next sentence", FORWARD))
            .setStyle(
                Notification.MediaStyle().setMediaSession(session.sessionToken)
                    .setShowActionsInCompactView(0, 1, 2),
            )
            .build()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(1, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        } else {
            startForeground(1, notification)
        }
    }

    private fun action(icon: Int, title: String, name: String): Notification.Action {
        val intent = PendingIntent.getForegroundService(
            this, 0, Intent(this, PlaybackService::class.java).setAction(name),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Action.Builder(Icon.createWithResource(this, icon), title, intent).build()
    }

    override fun onDestroy() {
        scope.cancel()
        unregisterReceiver(unplugged)
        if (hasFocus) audio.abandonAudioFocusRequest(focus)
        wake.release()
        session.release()
        super.onDestroy()
    }

    private companion object {
        const val CHANNEL = "reading"
        const val TOGGLE = "toggle"
        const val BACK = "back"
        const val FORWARD = "forward"
    }
}

private fun ReaderModel.toggleIf(condition: Boolean) {
    if (condition) toggle()
}
