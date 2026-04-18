# Mobile App Testing

## Prerequisites

- macOS with Homebrew
- Node.js (for Capacitor CLI)

## Option A: Real Device (Recommended)

Testing on a real device gives accurate results for audio, permissions, and background behavior.

### 1. Enable USB debugging on the phone

- Settings → About phone → tap "Build number" 7 times
- Settings → System → Developer options → enable "USB debugging"
- Plug phone into Mac via USB-C, accept the "Allow USB debugging?" prompt

### 2. Install Android tools

```bash
brew install --cask android-commandlinetools

# Android Gradle requires JDK 21 (not newer — JDK 25 is NOT supported by AGP)
brew install --cask temurin@21
export JAVA_HOME=$(/usr/libexec/java_home -v 21)
```

### 3. Set environment variables

```bash
export ANDROID_HOME=/opt/homebrew/share/android-commandlinetools
export PATH="$ANDROID_HOME/platform-tools:$PATH"
```

Add these to your `~/.zshrc` to persist across terminal sessions.

### 4. Install SDK components

```bash
sdkmanager --licenses
sdkmanager "platforms;android-35" "build-tools;35.0.0" "platform-tools"
```

### 5. Verify device is connected

```bash
adb devices
# Should show your device serial number
```

### 6. Install Capacitor dependencies

```bash
cd mobile
npm install
npx cap sync
```

### 7. Build and deploy

```bash
cd mobile
npx cap run android
# Select your device from the list
```

### Cleanup

- Uninstall: Settings → Apps → Glean → Uninstall
- Disable developer options: Settings → System → Developer options → toggle off

---

## Option B: Emulator

Use the emulator for basic UI testing. Audio and background behavior are unreliable on the emulator.

### Additional setup (on top of steps 2-4 above)

```bash
# Emulator + system image (~8-10 GB disk space)
sdkmanager "emulator"

# Apple Silicon Mac:
sdkmanager "system-images;android-35;google_apis;arm64-v8a"

# Intel Mac:
# sdkmanager "system-images;android-35;google_apis;x86_64"

# Create virtual device
avdmanager create avd -n test_device -k "system-images;android-35;google_apis;arm64-v8a" --device "pixel_6"
```

### Launch emulator + deploy

```bash
# Terminal 1: launch emulator
emulator -avd test_device -allow-host-audio -no-snapshot

# Terminal 2: build and deploy
cd mobile
npx cap run android
```

- `-allow-host-audio` — routes audio through your Mac's mic and speakers
- `-no-snapshot` — clean boot to ensure audio settings take effect

### Emulator cleanup

```bash
avdmanager delete avd -n test_device
sdkmanager --uninstall "system-images;android-35;google_apis;arm64-v8a"
sdkmanager --uninstall "emulator"
sdkmanager --uninstall "platforms;android-35"
sdkmanager --uninstall "build-tools;35.0.0"
sdkmanager --uninstall "platform-tools"
rm -rf ~/Library/Android/sdk
brew uninstall --cask android-commandlinetools
brew uninstall --cask temurin@21
rm -rf ~/.android/avd
```

---

## Test Checklist

| # | Test | Expected Result |
|---|---|---|
| 1 | App opens | NiceGUI frontend loads, no URL bar |
| 2 | Permission prompts | Notification + microphone prompts appear — grant both |
| 3 | Tap Connect | Voice session starts, "Glean — Voice session active" notification appears |
| 4 | Speak | Mic works, transcription shows, agent responds with audio |
| 5 | Press Home | Audio continues, notification stays in shade |
| 6 | Lock screen | Audio continues playing |
| 7 | Tap notification | Opens app, returns to active session |
| 8 | Tap Disconnect | Notification disappears, service stops |
| 9 | Swipe app from recents | Notification disappears cleanly |
| 10 | Deny mic → Connect | App does not crash (no-op, mic unavailable) |
| 11 | Reconnection | Kill and reopen app, session restores via auto-reconnect |

### Audio quality checks (real device only)

| # | Test | Expected Result |
|---|---|---|
| 12 | Audio tone screen on vs off | Same voice quality (no routing change) |
| 13 | Long session (>5 min) | Audio stays alive, no drops |
| 14 | Wi-Fi → mobile data switch | Session reconnects within 30s |

---

## Quick Browser Test (No Build Required)

Before building the native app, test what works in Chrome on Android:

1. Open your NiceGUI deployment URL in Chrome
2. Start a voice session
3. Press Home — check if audio continues (MediaSession keepalive)
4. Lock screen — check if audio continues

If both work, a PWA may be sufficient. If audio cuts out, the Capacitor foreground service is needed.
