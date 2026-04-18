package com.newsletter.assistant;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.webkit.JavascriptInterface;

import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;

import com.getcapacitor.BridgeActivity;

/**
 * Main activity — Capacitor WebView host.
 *
 * Exposes a JavaScript bridge so the LiveKit widget can start/stop the
 * foreground service that keeps audio alive when backgrounded.
 */
public class MainActivity extends BridgeActivity {

    private static final int REQ_PERMISSIONS = 1;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private boolean bridgeRegistered = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Request notification + audio permissions together.
        requestPermissions();

        // Only enable WebView debugging in debug builds.
        android.webkit.WebView.setWebContentsDebuggingEnabled(
                (getApplicationInfo().flags
                        & android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
        );

        // Register JS bridge once after Capacitor initializes.
        registerBridge();
    }

    @Override
    public void onStart() {
        super.onStart();
        // Fallback: register bridge if onCreate ran before bridge was ready.
        registerBridge();
    }

    private void registerBridge() {
        if (bridgeRegistered) return;
        if (getBridge() != null && getBridge().getWebView() != null) {
            getBridge().getWebView().addJavascriptInterface(
                    new AudioBridge(), "NativeAudio"
            );
            bridgeRegistered = true;
        }
    }

    private void requestPermissions() {
        java.util.List<String> needed = new java.util.ArrayList<>();

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
                && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                        != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.POST_NOTIFICATIONS);
        }

        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.RECORD_AUDIO);
        }

        if (!needed.isEmpty()) {
            ActivityCompat.requestPermissions(this,
                    needed.toArray(new String[0]), REQ_PERMISSIONS);
        }
    }

    /**
     * JS-callable bridge: {@code window.NativeAudio.startSession()} /
     * {@code window.NativeAudio.stopSession()}.
     */
    private class AudioBridge {

        @JavascriptInterface
        public void startSession() {
            // Guard: RECORD_AUDIO must be granted for FOREGROUND_SERVICE_MICROPHONE.
            if (ContextCompat.checkSelfPermission(MainActivity.this,
                    Manifest.permission.RECORD_AUDIO)
                    != PackageManager.PERMISSION_GRANTED) {
                return;
            }
            mainHandler.post(() -> {
                Intent intent = new Intent(MainActivity.this, AudioForegroundService.class);
                startForegroundService(intent);
            });
        }

        @JavascriptInterface
        public void stopSession() {
            mainHandler.post(() -> {
                Intent intent = new Intent(MainActivity.this, AudioForegroundService.class);
                stopService(intent);
            });
        }
    }
}
