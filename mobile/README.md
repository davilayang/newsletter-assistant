# Capacitor Android Wrapper

Wraps the remote NiceGUI frontend in a native Android app with a foreground service for reliable background audio.

## Quick Deploy

```bash
# Environment (add to ~/.zshrc to persist)
export JAVA_HOME=$(/usr/libexec/java_home -v 21)
export ANDROID_HOME=/opt/homebrew/share/android-commandlinetools
export PATH="$ANDROID_HOME/platform-tools:$PATH"

# Deploy to connected device
cd mobile
mkdir -p android/app/src/main/assets   # gitignored; cap sync fails without it
npx cap sync && npx cap run android
```

Requires: JDK 21, Android SDK, device connected over wireless debugging (or USB). See [Build & Deploy](#build--deploy).
See [Setup](#setup) below for first-time installation.

---

## Why not PWA?

PWA (merged in PR #165) works for basic installability but fails on Android because:

- Chrome's MediaSession notification doesn't appear for the silent audio keepalive
- Android kills Chrome's process when the screen is off
- Requires Chrome (user prefers DuckDuckGo which doesn't support PWA)

Capacitor solves this with a native foreground service — no browser dependency.

## Architecture

```
┌──────────────────────────────────────────────────┐
│  Android App (Capacitor WebView)                 │
│                                                  │
│  ┌────────────────────────────────────────────┐  │
│  │  Remote NiceGUI Frontend                   │  │
│  │  (loaded via server.url)                   │  │
│  │  Globals: lkPause(), lkSetMuted(bool)      │  │
│  └─────────┬──────────────────────────────▲───┘  │
│            │                              │      │
│  postMessage('start'|'stop')              │      │
│            │                  evaluateJavascript(
│            │                    "lkPause()" |
│            │                    "lkSetMuted(true|false)")
│            ▼                              │      │
│  ┌────────────────────────────────────────┴───┐  │
│  │  MainActivity                              │  │
│  │  - WebMessageListener (start/stop)         │  │
│  │  - requestSessionDisconnect()  → LOSS      │  │
│  │  - requestSessionMute(bool)    → CAN_DUCK  │  │
│  └─────────┬──────────────────────────────▲───┘  │
│            │                              │      │
│   startService / stopService              │      │
│            │           MainActivity.requestSessionDisconnect / Mute()
│            ▼                              │      │
│  ┌────────────────────────────────────────┴───┐  │
│  │  AudioForegroundService                    │  │
│  │  - notification + wake lock                │  │
│  │  - requests AUDIOFOCUS_GAIN on start       │  │
│  │  - OnAudioFocusChangeListener:             │  │
│  │      LOSS              → Pause             │  │
│  │      LOSS_TRANSIENT_CAN_DUCK → Mute(true)  │  │
│  │      GAIN              → Mute(false)       │  │
│  │  - keeps WebRTC alive                      │  │
│  └────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────┘
```

## JS Bridge

`addJavascriptInterface` doesn't work with Capacitor's remote URLs because the V8 context is created before the interface can be registered.

Instead, we use `WebViewCompat.addWebMessageListener` (the same API Capacitor uses internally for `window.androidBridge`). This injects `window._gleanMessageBridge` into the live JS context. A JS shim (`window.NativeAudio`) is injected via `evaluateJavascript` on every page load, which calls `_gleanMessageBridge.postMessage('start'|'stop')`.

The existing JS in `livekit_widget.py` calls `window.NativeAudio?.startSession()` / `.stopSession()` — no changes needed on the web side.

### Reverse bridge (native → JS)

`MainActivity` also exposes a static `requestSessionDisconnect()` that calls `webView.evaluateJavascript("lkPause()", null)` against a `WeakReference<WebView>`. `AudioForegroundService` invokes it when Android signals permanent audio focus loss (another media app takes the surface, e.g. a YouTube link), letting the `lkPause()` global in `livekit_widget.py` leave the LiveKit room without ending the session, so the page offers Resume until the room's 3-minute departure timeout. `lkPause()` in turn fires `_nativeAudio.stop()` → `stopService()` → service `onDestroy` → `abandonAudioFocus()`.

Transient *duckable* losses (`AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK` — Maps nav prompts, alarms) call `MainActivity.requestSessionMute(true)`, which invokes the JS global `lkSetMuted(true)`. `lkSetMuted` iterates `_room.remoteParticipants` → `trackPublications` and calls `RemoteAudioTrack.setVolume(0)` on every subscribed audio track. The LiveKit room and mic publication stay open; only the agent's TTS playback is silenced. `AUDIOFOCUS_GAIN` calls `requestSessionMute(false)` → `setVolume(1)` to restore. Non-duckable transient losses (Assistant trigger) are still logged and ignored — the conservative split until a real case shows mute is wrong there.

**Why `setVolume()` and not `<audio>.muted`:** when livekit-client uses its `AudioContext` path (which it does on mobile WebViews and any context with Web Audio routing), `attach()` forces `element.muted = true; element.volume = 0` and routes playback through a GainNode. Setting `<audio>.muted` from outside the SDK is a no-op in that mode. `setVolume()` mutates the GainNode directly, which is the supported way to silence a subscribed remote audio track. Confirmed against `client-sdk-js/src/room/track/RemoteAudioTrack.ts`.

## Key Files

| File | Purpose |
|---|---|
| `capacitor.config.ts` | App config — server URL, app name |
| `android/.../MainActivity.java` | Bridge setup, permissions, retry page, reverse-bridge statics (`requestSessionDisconnect`, `requestSessionMute`) |
| `android/.../AudioForegroundService.java` | Foreground service: notification, wake lock, `AUDIOFOCUS_GAIN` request + `OnAudioFocusChangeListener` |
| `android/.../AndroidManifest.xml` | Permissions, service declaration |
| `android/app/build.gradle` | Dependencies (includes `androidx.webkit`) |
| `android/app/src/test/.../AudioFocusWiringTest.java` | Structural guard-rail tests for the audio-focus wiring |

## Permissions

| Permission | Why |
|---|---|
| `INTERNET` | WebView loads remote URL |
| `RECORD_AUDIO` | Microphone for LiveKit WebRTC |
| `WAKE_LOCK` | Keep CPU awake during voice session |
| `FOREGROUND_SERVICE` | Run foreground service |
| `FOREGROUND_SERVICE_MEDIA_PLAYBACK` | Audio playback type (API 29+) |
| `FOREGROUND_SERVICE_MICROPHONE` | Microphone capture type (API 30+) |
| `POST_NOTIFICATIONS` | Show foreground service notification (API 33+) |
| `MODIFY_AUDIO_SETTINGS` | Audio routing (Capacitor's permission handler) |

## Configuration

Edit `capacitor.config.ts` to set the server URL:

```typescript
server: {
  url: "https://your-server.tailnet-name.ts.net",
}
```

The URL is baked into the APK at build time. Rebuild after changing.

## Setup

### Prerequisites

- macOS with Homebrew
- Node.js (for Capacitor CLI)

### 1. Install Android tools

```bash
brew install --cask android-commandlinetools

# Android Gradle requires JDK 21 (not newer — JDK 25 is NOT supported by AGP)
brew install --cask temurin@21
export JAVA_HOME=$(/usr/libexec/java_home -v 21)
```

### 2. Set environment variables

```bash
export ANDROID_HOME=/opt/homebrew/share/android-commandlinetools
export PATH="$ANDROID_HOME/platform-tools:$PATH"
```

Add these to your `~/.zshrc` to persist across terminal sessions.

### 3. Install SDK components

```bash
yes | sdkmanager --licenses >/dev/null
sdkmanager "platforms;android-35"
```

The first Gradle build downloads the build-tools (34.0.0) and platform-tools it needs, once the licences are accepted. The cask's `sdkmanager` prints a deprecation warning pointing at `android sdk`, the newer Android CLI that takes the same package names; `sdkmanager` still works as of cask version 15859902.

### 4. Install Capacitor dependencies

```bash
cd mobile
npm install
mkdir -p android/app/src/main/assets   # gitignored; cap sync writes capacitor.config.json here
npx cap sync
```

In a git worktree with `node_modules` symlinked from the main checkout, `cap sync` rewrites `android/capacitor.settings.gradle` with paths through the symlink. Restore that file before committing (`git restore mobile/android/capacitor.settings.gradle`); the build still works with the original relative paths.

## Build & Deploy

### Real device over wireless debugging (recommended)

No cable, and once paired the phone reconnects by itself whenever it is on the same Wi-Fi as the Mac, so adb, logcat and the WebView DevTools stay reachable while the phone is used normally. Android 11 or newer.

One-time setup on the phone:

1. Settings → About phone → tap "Build number" 7 times
2. Settings → System → Developer options → enable "Wireless debugging" (the phone and the Mac must be on the same Wi-Fi network)

Pair, once per Mac:

- **With the command-line tools only:** in Wireless debugging, tap "Pair device with pairing code". Run `adb pair <ip:port>` with the IP and port shown under the code, and enter the 6-digit code. `adb` has no QR pairing of its own.
- **With Android Studio:** Device Manager → "Pair devices using Wi-Fi" shows a QR code; scan it from "Pair device with QR code" on the phone.

After pairing, adb finds the phone over mDNS and connects automatically; it shows up in `adb devices` as `adb-<serial>._adb-tls-connect._tcp`. Wireless debugging switches itself off when the phone changes Wi-Fi network, so re-enable it after moving networks; the pairing is kept.

```bash
adb devices              # verify device is connected
cd mobile
npx cap run android      # select your device from the list
```

### Real device over USB

Fallback when the phone and the Mac are not on the same network. Enable "USB debugging" in Developer options, plug the phone in with USB-C and accept the "Allow USB debugging?" prompt, then use the same commands as above.

### Unit tests

Static guard-rail tests over the Java sources (`android/app/src/test/`), runnable without a device:

```bash
export JAVA_HOME=$(/usr/libexec/java_home -v 21)
cd mobile/android
./gradlew :app:testDebugUnitTest
```

### Emulator

Use the emulator for basic UI testing. Audio and background behavior are unreliable.

```bash
# Additional setup
sdkmanager "emulator"
sdkmanager "system-images;android-35;google_apis;arm64-v8a"   # Apple Silicon
avdmanager create avd -n test_device -k "system-images;android-35;google_apis;arm64-v8a" --device "pixel_6"

# Terminal 1: launch emulator
emulator -avd test_device -allow-host-audio -no-snapshot

# Terminal 2: build and deploy
cd mobile
npx cap run android
```

## Test Checklist

| # | Test | Expected |
|---|---|---|
| 1 | App opens | NiceGUI frontend loads, no URL bar |
| 2 | Permission prompts | Notification + microphone prompts appear — grant both |
| 3 | Tap Connect | Voice session starts, "Glean" notification appears |
| 4 | Speak | Mic works, transcription shows, agent responds |
| 5 | Press Home | Audio continues, notification stays |
| 6 | Lock screen | Audio continues |
| 7 | Tap notification | Opens app, returns to session |
| 8 | Tap Disconnect | Notification disappears; session ends, no Resume offered |
| 9 | Swipe app from recents | Notification disappears cleanly |
| 10 | Deny mic → Connect | No crash (mic unavailable) |
| 11 | Kill and reopen | Session restores via auto-reconnect |
| 12 | Network drop | Reconnects within 30s |
| 13 | Connection fail on open | Retry page with button shown |
| 14 | Spotify playing → Connect | Spotify auto-pauses; agent voice clean |
| 15 | Disconnect with Spotify paused | Spotify auto-resumes from its prior position |
| 16 | Incoming phone call mid-session | No audio bleed into the call. Logcat `AUDIOFOCUS_LOSS`: session pauses and Resume is offered on return. `AUDIOFOCUS_LOSS_TRANSIENT`: logged and ignored, session stays connected |
| 17 | Google Maps nav prompt mid-utterance | Maps prompt plays cleanly; agent goes silent during the prompt and resumes when it ends. Logcat shows `AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK — muting TTS` then `AUDIOFOCUS_GAIN — unmuting TTS` |
| 18 | WhatsApp chirp mid-utterance | Brief chirp over slightly quieter agent voice; session continues |
| 19 | Unplug headphones mid-utterance | **Known v2 gap** — TTS continues through phone speaker. Document; do not block on this |
| 20 | Tap a YouTube link in content mid-session, return within 3 min | Notification disappears while away; page shows "Session paused · ends in m:ss"; Resume rejoins the same conversation with audio. If the page reloads on return, it shows "Checking for a session…" and then Resume, never Connect. Logcat shows `AUDIOFOCUS_LOSS` when the video starts playing, not when the link opens |

## Cleanup

### Device

- Uninstall: Settings → Apps → Glean → Uninstall
- Disable developer options: Settings → System → Developer options → toggle off

### Emulator

```bash
avdmanager delete avd -n test_device
sdkmanager --uninstall "system-images;android-35;google_apis;arm64-v8a"
sdkmanager --uninstall "emulator" "platforms;android-35" "build-tools;34.0.0" "platform-tools"
rm -rf ~/.android/avd
```

### Full removal

```bash
brew uninstall --cask android-commandlinetools
brew uninstall --cask temurin@21
rm -rf /opt/homebrew/share/android-commandlinetools   # SDK packages sdkmanager installed there
```
