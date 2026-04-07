# Mobile App Testing (Android Emulator, No Android Studio)

## Prerequisites

- macOS with Homebrew
- Node.js (for Capacitor CLI)
- ~8-10 GB free disk space

## Setup

### 1. Install Android command-line tools

```bash
brew install --cask android-commandlinetools

# Android Gradle requires JDK 21 (not newer — JDK 25 is NOT supported by AGP)
brew install --cask temurin@21
export JAVA_HOME=$(/usr/libexec/java_home -v 21)
```

### 2. Set environment variables

```bash
export ANDROID_HOME=/opt/homebrew/share/android-commandlinetools
export PATH="$ANDROID_HOME/emulator:$ANDROID_HOME/platform-tools:$PATH"
```

Add these to your `~/.zshrc` to persist across terminal sessions.

### 3. Install SDK components

```bash
# Accept licenses
sdkmanager --licenses

# Platform + build tools (API 35 = Android 15)
sdkmanager "platforms;android-35" "build-tools;35.0.0"

# Emulator + system image
sdkmanager "emulator" "platform-tools"

# Apple Silicon Mac:
sdkmanager "system-images;android-35;google_apis;arm64-v8a"

# Intel Mac:
# sdkmanager "system-images;android-35;google_apis;x86_64"
```

### 4. Create a virtual device

```bash
avdmanager create avd -n test_device -k "system-images;android-35;google_apis;arm64-v8a" --device "pixel_6"
```

### 5. Install Capacitor dependencies

```bash
cd mobile
npm install
npx cap add android
npx cap sync
```

## Run

### 1. Launch the emulator

```bash
emulator -avd test_device -allow-host-audio -no-snapshot
```

- `-allow-host-audio` — routes audio input/output through your Mac's mic and speakers
- `-no-snapshot` — clean boot to ensure audio settings take effect
- Your Mac keyboard works in the emulator by default. If not: **Emulator > ... > Settings > General > Send keyboard shortcuts to: Virtual device**

### 2. Build and deploy to emulator

In a separate terminal:

```bash
cd mobile
npx cap run android
```

This builds the APK and installs it on the running emulator.

## What to Test

1. **Basic UI** — App loads, NiceGUI frontend renders in WebView
2. **LiveKit connection** — Tap Connect, verify "Connected" status
3. **Microphone** — Unmute, speak, verify transcription appears
4. **Background audio** — Press Home button, verify agent voice continues
5. **Screen off** — Lock the screen, verify audio continues playing
6. **Reconnection** — Kill and reopen the app, verify session restores
7. **Foreground notification** — Check notification tray shows "Voice session active" while connected

## Quick Browser Test (No Build Required)

Before building the native app, test what already works in Chrome on Android:

1. Open your NiceGUI deployment URL in Chrome on an Android device/emulator
2. Start a voice session
3. Press Home — check if audio continues (MediaSession keepalive)
4. Lock screen — check if audio continues

If both work, a PWA may be sufficient. If audio cuts out, the Capacitor foreground service is needed.

## Cleanup

Remove everything when done:

```bash
# Delete virtual device
avdmanager delete avd -n test_device

# Remove SDK components
sdkmanager --uninstall "system-images;android-35;google_apis;arm64-v8a"
sdkmanager --uninstall "emulator"
sdkmanager --uninstall "platforms;android-35"
sdkmanager --uninstall "build-tools;35.0.0"
sdkmanager --uninstall "platform-tools"

# Remove SDK directory (~8-10 GB)
rm -rf ~/Library/Android/sdk

# Remove brew packages
brew uninstall --cask android-commandlinetools
brew uninstall --cask temurin@21

# Remove AVD data
rm -rf ~/.android/avd
```
