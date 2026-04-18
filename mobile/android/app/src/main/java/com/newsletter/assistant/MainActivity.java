package com.newsletter.assistant;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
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

    private static final int REQ_NOTIFICATIONS = 1;
    private static final int REQ_AUDIO = 2;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Request notification permission first (Android 13+), then audio.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU
                && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
                        != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this,
                    new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIFICATIONS);
        } else {
            requestAudioPermission();
        }

        // Expose native bridge to the WebView JS context.
        getBridge().getWebView().addJavascriptInterface(
                new AudioBridge(), "NativeAudio"
        );

        // Grant WebView audio capture permission requests from our deployment.
        getBridge().getWebView().setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(PermissionRequest request) {
                for (String resource : request.getResources()) {
                    if (resource.equals(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) {
                        request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
                        return;
                    }
                }
                request.deny();
            }
        });

        // Only enable WebView debugging in debug builds.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.KITKAT) {
            android.webkit.WebView.setWebContentsDebuggingEnabled(
                    (getApplicationInfo().flags & android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
            );
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_NOTIFICATIONS) {
            // After notification permission, request audio.
            requestAudioPermission();
        }
    }

    private void requestAudioPermission() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            ActivityCompat.requestPermissions(this,
                    new String[]{Manifest.permission.RECORD_AUDIO}, REQ_AUDIO);
        }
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
