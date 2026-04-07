package com.newsletter.assistant;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;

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

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Request microphone permission at startup so WebView can access it.
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this,
                    new String[]{Manifest.permission.RECORD_AUDIO}, 1);
        }

        // Expose native bridge to the WebView JS context.
        getBridge().getWebView().addJavascriptInterface(
                new AudioBridge(), "NativeAudio"
        );

        // Grant WebView permission requests (microphone for WebRTC).
        getBridge().getWebView().setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(PermissionRequest request) {
                request.grant(request.getResources());
            }
        });
    }

    /**
     * JS-callable bridge: {@code window.NativeAudio.startSession()} /
     * {@code window.NativeAudio.stopSession()}.
     */
    private class AudioBridge {

        @JavascriptInterface
        public void startSession() {
            Intent intent = new Intent(MainActivity.this, AudioForegroundService.class);
            startForegroundService(intent);
        }

        @JavascriptInterface
        public void stopSession() {
            Intent intent = new Intent(MainActivity.this, AudioForegroundService.class);
            stopService(intent);
        }
    }
}
