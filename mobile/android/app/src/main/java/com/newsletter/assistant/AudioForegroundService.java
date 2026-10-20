package com.newsletter.assistant;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioManager;
import android.media.AudioManager.OnAudioFocusChangeListener;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Log;

import androidx.annotation.Nullable;
import androidx.core.app.NotificationCompat;

/**
 * Foreground service that keeps WebRTC audio alive when the app is
 * backgrounded or the screen is off.
 *
 * Start with: {@code startForegroundService(new Intent(ctx, AudioForegroundService.class))}
 * Stop  with: {@code stopService(new Intent(ctx, AudioForegroundService.class))}
 */
public class AudioForegroundService extends Service {

    private static final String CHANNEL_ID = "voice_session";
    private static final int NOTIFICATION_ID = 1;
    private static final long WAKE_LOCK_TIMEOUT_MS = 4 * 60 * 60 * 1000L; // 4 hours
    private static final String TAG = "AudioForegroundService";

    private PowerManager.WakeLock wakeLock;

    // API 26+ path.
    private AudioFocusRequest audioFocusRequest;
    // API 23–25 legacy path — field-store so abandonAudioFocus() can pass the
    // same listener reference back to AudioManager.
    private OnAudioFocusChangeListener legacyFocusListener;

    @Override
    public void onCreate() {
        super.onCreate();
        createNotificationChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        // System may redeliver a null intent in edge cases.
        if (intent == null) {
            stopSelf(startId);
            return START_NOT_STICKY;
        }

        // PendingIntent to open the app when the notification is tapped.
        Intent openApp = new Intent(this, MainActivity.class);
        openApp.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent pendingIntent = PendingIntent.getActivity(
                this, 0, openApp, PendingIntent.FLAG_IMMUTABLE);

        Notification notification = new NotificationCompat.Builder(this, CHANNEL_ID)
                .setContentTitle("Glean")
                .setContentText("Voice session active")
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentIntent(pendingIntent)
                .setOngoing(true)
                .build();

        // Pass foreground service type on API 29+ (required for mic access).
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            // API 30+: pass both media playback and microphone types.
            startForeground(NOTIFICATION_ID, notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
                    | ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            // API 29: only media playback (MICROPHONE type not available).
            startForeground(NOTIFICATION_ID, notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK);
        } else {
            startForeground(NOTIFICATION_ID, notification);
        }
        acquireWakeLock();
        requestAudioFocus();

        return START_NOT_STICKY;
    }

    @Override
    public void onDestroy() {
        abandonAudioFocus();
        releaseWakeLock();
        super.onDestroy();
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        stopSelf();
    }

    @Nullable
    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm == null) return;
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL_ID,
                    "Voice Session",
                    NotificationManager.IMPORTANCE_LOW
            );
            channel.setDescription("Shows while a voice session is active");
            nm.createNotificationChannel(channel);
        }
    }

    private void acquireWakeLock() {
        if (wakeLock != null && wakeLock.isHeld()) return; // already held
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        if (pm == null) return;
        wakeLock = pm.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                "Glean::VoiceSession"
        );
        wakeLock.acquire(WAKE_LOCK_TIMEOUT_MS);
    }

    private void releaseWakeLock() {
        if (wakeLock != null && wakeLock.isHeld()) {
            wakeLock.release();
            wakeLock = null;
        }
    }

    // Shared listener for both the API 26+ AudioFocusRequest path and the
    // legacy requestAudioFocus(listener, stream, gain) path.
    //
    // LOSS (permanent, e.g. the user opened YouTube): leave the room by asking JS to
    // call lkPause(), which keeps the session resumable and calls
    // _nativeAudio.stop(), triggering our own onDestroy.
    //
    // LOSS_TRANSIENT_CAN_DUCK (Maps nav prompt, alarms): mute the LiveKit
    // <audio> elements via lkSetMuted(true) so the interrupting app plays
    // cleanly. Mic publication and the LiveKit room stay open. GAIN
    // unmutes.
    //
    // LOSS_TRANSIENT (no-duck — Assistant trigger, voice command): keep
    // the session alive and log only. Treating it like CAN_DUCK would also
    // be defensible; v1 keeps the conservative split until a real case
    // shows up where mute-on-LOSS_TRANSIENT is wrong.
    private final OnAudioFocusChangeListener focusChangeListener = focusChange -> {
        switch (focusChange) {
            case AudioManager.AUDIOFOCUS_LOSS:
                Log.i(TAG, "AUDIOFOCUS_LOSS — requesting session disconnect");
                MainActivity.requestSessionDisconnect();
                break;
            case AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK:
                Log.i(TAG, "AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK — muting TTS");
                MainActivity.requestSessionMute(true);
                break;
            case AudioManager.AUDIOFOCUS_LOSS_TRANSIENT:
                Log.i(TAG, "AUDIOFOCUS_LOSS_TRANSIENT (no-op in v1)");
                break;
            case AudioManager.AUDIOFOCUS_GAIN:
                Log.i(TAG, "AUDIOFOCUS_GAIN — unmuting TTS");
                MainActivity.requestSessionMute(false);
                break;
        }
    };

    private void requestAudioFocus() {
        AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        if (am == null) return;

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            if (audioFocusRequest != null) return; // already held
            AudioAttributes attrs = new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build();
            audioFocusRequest = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
                    .setAudioAttributes(attrs)
                    .setOnAudioFocusChangeListener(focusChangeListener)
                    .build();
            int result = am.requestAudioFocus(audioFocusRequest);
            Log.i(TAG, "requestAudioFocus (API 26+) result=" + result);
        } else {
            if (legacyFocusListener != null) return; // already held
            legacyFocusListener = focusChangeListener;
            @SuppressWarnings("deprecation")
            int result = am.requestAudioFocus(
                    legacyFocusListener,
                    AudioManager.STREAM_VOICE_CALL,
                    AudioManager.AUDIOFOCUS_GAIN);
            Log.i(TAG, "requestAudioFocus (legacy) result=" + result);
        }
    }

    private void abandonAudioFocus() {
        AudioManager am = (AudioManager) getSystemService(Context.AUDIO_SERVICE);
        if (am == null) return;

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            if (audioFocusRequest == null) return;
            am.abandonAudioFocusRequest(audioFocusRequest);
            audioFocusRequest = null;
        } else {
            if (legacyFocusListener == null) return;
            @SuppressWarnings("deprecation")
            int unused = am.abandonAudioFocus(legacyFocusListener);
            legacyFocusListener = null;
        }
    }
}
