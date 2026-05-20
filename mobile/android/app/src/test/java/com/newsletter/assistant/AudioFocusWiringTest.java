package com.newsletter.assistant;

import org.junit.Test;
import static org.junit.Assert.assertTrue;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Paths;

/**
 * Guard against silent regression of the 2026-05-20 mobile-audio-focus fix.
 *
 * Run from `mobile/android/app/`:
 *   ./gradlew test --tests AudioFocusWiringTest
 *
 * This is a structural guard, not a behaviour test. Android audio focus
 * interacts with the OS and is only meaningfully verifiable on a real device.
 */
public class AudioFocusWiringTest {

    @Test
    public void serviceRequestsAndAbandonsAudioFocus() throws IOException {
        String src = new String(Files.readAllBytes(
                Paths.get("src/main/java/com/newsletter/assistant/AudioForegroundService.java")));
        assertTrue("AudioFocusRequest import missing",
                src.contains("import android.media.AudioFocusRequest"));
        assertTrue("requestAudioFocus call missing in onStartCommand",
                src.contains("requestAudioFocus()"));
        assertTrue("abandonAudioFocus call missing in onDestroy",
                src.contains("abandonAudioFocus()"));
        assertTrue("AUDIOFOCUS_GAIN constant not used",
                src.contains("AudioManager.AUDIOFOCUS_GAIN"));
        assertTrue("USAGE_VOICE_COMMUNICATION not used (wrong attribute splits BT profiles)",
                src.contains("USAGE_VOICE_COMMUNICATION"));
        assertTrue("API 26+ guard missing — will crash on API 23–25",
                src.contains("Build.VERSION_CODES.O"));
        assertTrue("legacy requestAudioFocus path missing (needed for API 23–25)",
                src.contains("STREAM_VOICE_CALL"));
        assertTrue("LOSS listener missing",
                src.contains("AUDIOFOCUS_LOSS") &&
                src.contains("requestSessionDisconnect"));
        assertTrue("CAN_DUCK → requestSessionMute(true) wiring missing",
                src.contains("AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK") &&
                src.contains("requestSessionMute(true)"));
        assertTrue("GAIN → requestSessionMute(false) wiring missing",
                src.contains("requestSessionMute(false)"));
    }

    @Test
    public void mainActivityExposesReverseBridge() throws IOException {
        String src = new String(Files.readAllBytes(
                Paths.get("src/main/java/com/newsletter/assistant/MainActivity.java")));
        assertTrue("static requestSessionDisconnect missing",
                src.contains("requestSessionDisconnect"));
        assertTrue("evaluateJavascript(\"lkDisconnect()\") missing",
                src.contains("lkDisconnect()"));
        assertTrue("static requestSessionMute missing",
                src.contains("requestSessionMute"));
        assertTrue("evaluateJavascript(\"lkSetMuted(...)\") missing",
                src.contains("lkSetMuted("));
        assertTrue("WeakReference<WebView> missing — risks leaking Activity",
                src.contains("WeakReference<WebView>"));
    }

    @Test
    public void livekitWidgetExposesLkSetMuted() throws IOException {
        // livekit_widget.py lives outside the android/ module — walk up to
        // the repo root from where gradle runs the test (mobile/android/app/).
        String src = new String(Files.readAllBytes(
                Paths.get("../../../services/frontend/src/frontend/livekit_widget.py")));
        assertTrue("lkSetMuted JS global missing — Android reverse-bridge will no-op",
                src.contains("function lkSetMuted"));
    }
}
