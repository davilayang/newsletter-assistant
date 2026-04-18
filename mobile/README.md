# Capacitor Android Wrapper

Wraps the remote NiceGUI frontend in a native Android app with a foreground service for reliable background audio.

## Why not PWA?

PWA (merged in PR #165) works for basic installability but fails on Android because:

- Chrome's MediaSession notification doesn't appear for the silent audio keepalive
- Android kills Chrome's process when the screen is off
- Requires Chrome (user prefers DuckDuckGo which doesn't support PWA)

Capacitor solves this with a native foreground service — no browser dependency.

## Architecture

```
┌─────────────────────────────────┐
│  Android App (Capacitor WebView)│
│                                 │
│  ┌───────────────────────────┐  │
│  │  Remote NiceGUI Frontend  │  │
│  │  (loaded via server.url)  │  │
│  └─────────┬─────────────────┘  │
│            │ window._gleanMessageBridge.postMessage()
│            ▼                    │
│  ┌───────────────────────────┐  │
│  │  WebMessageListener       │  │
│  │  (receives start/stop)    │  │
│  └─────────┬─────────────────┘  │
│            │                    │
│            ▼                    │
│  ┌───────────────────────────┐  │
│  │  AudioForegroundService   │  │
│  │  - notification           │  │
│  │  - wake lock              │  │
│  │  - keeps WebRTC alive     │  │
│  └───────────────────────────┘  │
└─────────────────────────────────┘
```

## JS Bridge

`addJavascriptInterface` doesn't work with Capacitor's remote URLs because the V8 context is created before the interface can be registered.

Instead, we use `WebViewCompat.addWebMessageListener` (the same API Capacitor uses internally for `window.androidBridge`). This injects `window._gleanMessageBridge` into the live JS context. A JS shim (`window.NativeAudio`) is injected via `evaluateJavascript` on every page load, which calls `_gleanMessageBridge.postMessage('start'|'stop')`.

The existing JS in `livekit_widget.py` calls `window.NativeAudio?.startSession()` / `.stopSession()` — no changes needed on the web side.

## Key Files

| File | Purpose |
|---|---|
| `capacitor.config.ts` | App config — server URL, app name |
| `android/.../MainActivity.java` | Bridge setup, permissions, retry page |
| `android/.../AudioForegroundService.java` | Foreground service with notification + wake lock |
| `android/.../AndroidManifest.xml` | Permissions, service declaration |
| `android/app/build.gradle` | Dependencies (includes `androidx.webkit`) |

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

## Build & Deploy

See [TESTING.md](TESTING.md) for full setup, build, and test instructions.

Quick reference:

```bash
cd mobile
npm install
npx cap sync
npx cap run android    # deploys to connected device
```
