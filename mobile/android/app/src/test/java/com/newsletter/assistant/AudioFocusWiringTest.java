package com.newsletter.assistant;

import org.junit.Test;
import static org.junit.Assert.assertTrue;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;

/**
 * Guard against silent regression of the 2026-05-20 mobile-audio-focus fix.
 *
 * Behavioural correctness isn't unit-testable here — Android audio focus is
 * OS-mediated. These tests string-grep the source for the constants and
 * wiring the fix relies on, so an accidental revert or refactor that drops
 * the focus request fails CI loudly.
 *
 * Path resolution walks up from {@code user.dir} to the repo root (marked
 * by {@code pyproject.toml}) so the tests work regardless of whether gradle,
 * an IDE test runner, or CI launched them — anything from inside the repo
 * resolves the same files.
 */
public class AudioFocusWiringTest {

    /** Resolve a repo-relative path by walking up from the working directory. */
    private static Path repoPath(String relative) throws IOException {
        Path p = Paths.get(System.getProperty("user.dir")).toAbsolutePath();
        while (p != null) {
            if (Files.exists(p.resolve("pyproject.toml"))) {
                return p.resolve(relative);
            }
            p = p.getParent();
        }
        throw new IOException("Could not find repo root (pyproject.toml) from CWD: "
                + System.getProperty("user.dir"));
    }

    @Test
    public void serviceRequestsAndAbandonsAudioFocus() throws IOException {
        String src = new String(Files.readAllBytes(repoPath(
                "mobile/android/app/src/main/java/com/newsletter/assistant/AudioForegroundService.java")));
        assertTrue("AudioFocusRequest import missing",
                src.contains("import android.media.AudioFocusRequest"));
        assertTrue("requestAudioFocus call missing in onStartCommand",
                src.contains("requestAudioFocus()"));
        assertTrue("abandonAudioFocus call missing in onDestroy",
                src.contains("abandonAudioFocus()"));
        // Match the bare AUDIOFOCUS_GAIN constant at the call site
        // (the trailing close-paren rules out AUDIOFOCUS_GAIN_TRANSIENT_*).
        assertTrue("AUDIOFOCUS_GAIN constant not used at request site",
                src.contains("AudioManager.AUDIOFOCUS_GAIN)"));
        assertTrue("USAGE_VOICE_COMMUNICATION not used (wrong attribute splits BT profiles)",
                src.contains("USAGE_VOICE_COMMUNICATION"));
        assertTrue("API 26+ guard missing — will crash on API 23–25",
                src.contains("Build.VERSION_CODES.O"));
        assertTrue("legacy requestAudioFocus path missing (needed for API 23–25)",
                src.contains("STREAM_VOICE_CALL"));
        // Match the bare `case AudioManager.AUDIOFOCUS_LOSS:` so a regression
        // that only handles LOSS_TRANSIENT_CAN_DUCK can't slip through.
        assertTrue("permanent LOSS branch missing",
                src.contains("case AudioManager.AUDIOFOCUS_LOSS:"));
        assertTrue("LOSS → requestSessionDisconnect wiring missing",
                src.contains("requestSessionDisconnect"));
        assertTrue("CAN_DUCK → requestSessionMute(true) wiring missing",
                src.contains("AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK") &&
                src.contains("requestSessionMute(true)"));
        assertTrue("GAIN → requestSessionMute(false) wiring missing",
                src.contains("requestSessionMute(false)"));
    }

    @Test
    public void mainActivityExposesReverseBridge() throws IOException {
        String src = new String(Files.readAllBytes(repoPath(
                "mobile/android/app/src/main/java/com/newsletter/assistant/MainActivity.java")));
        assertTrue("static requestSessionDisconnect missing",
                src.contains("requestSessionDisconnect"));
        assertTrue("evaluateJavascript(\"lkPause()\", null) missing",
                src.contains("evaluateJavascript(\"lkPause()\", null)"));
        assertTrue("static requestSessionMute missing",
                src.contains("requestSessionMute"));
        assertTrue("evaluateJavascript(\"lkSetMuted(...)\") missing",
                src.contains("lkSetMuted("));
        assertTrue("WeakReference<WebView> missing — risks leaking Activity",
                src.contains("WeakReference<WebView>"));
    }

    @Test
    public void livekitWidgetExposesLkSetMuted() throws IOException {
        String src = new String(Files.readAllBytes(
                repoPath("services/frontend/src/frontend/livekit_widget.py")));
        assertTrue("lkSetMuted JS global missing — Android reverse-bridge will no-op",
                src.contains("function lkSetMuted"));
        // setVolume() is the SDK-supported path; element.muted/.volume are no-ops
        // when livekit-client uses its AudioContext (WebAudio GainNode) path.
        assertTrue("RemoteAudioTrack.setVolume() call missing — element-level mute is unreliable",
                src.contains(".setVolume("));
    }
}
