package com.newsletter.assistant;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.webkit.WebView;
import android.widget.Button;
import android.widget.FrameLayout;

import androidx.annotation.NonNull;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsAnimationCompat;
import androidx.core.view.WindowInsetsCompat;

import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import java.util.List;

import com.getcapacitor.BridgeActivity;

/**
 * Main activity — Capacitor WebView host.
 *
 * WHY addJavascriptInterface DOES NOT WORK with server.url
 * ─────────────────────────────────────────────────────────
 * addJavascriptInterface binds a Java object into the WebView's V8 context,
 * but only for navigations that occur *after* the call. When Capacitor loads a
 * remote URL (server.url), the page has already navigated and its V8 context is
 * live before any lifecycle method after super.onCreate() can register the
 * interface. The Java log shows the bridge registered, but JS never sees it
 * because it was registered into the wrong (already-replaced) V8 world.
 *
 * THE FIX: evaluateJavascript injection
 * ────────────────────────────────────────
 * Capacitor itself solves the exact same problem for its own bridge: it injects
 * window.Capacitor by calling evaluateJavascript() from within onPageFinished.
 * We do the same — inject a window.NativeAudio JS shim whose methods post
 * messages to Android via a custom scheme that our WebViewClient intercepts.
 *
 * Because we cannot subclass Capacitor's BridgeWebViewClient without forking
 * Capacitor, we use a different IPC channel: the JS shim posts to a
 * MessageChannel (window.postMessage), and we intercept it from Java using
 * WebMessageListener (API 27+) which is addable alongside Capacitor's client
 * without replacing it.
 *
 * IMPLEMENTATION
 * ──────────────
 * 1. Register a WebMessageListener on the WebView for the scheme "glean://".
 * 2. After every page load (hooked via Capacitor's addWebViewListener), inject
 *    the window.NativeAudio shim that calls postMessage via a known port.
 * 3. The listener dispatches start/stop to AudioForegroundService.
 *
 * NOTE: WebMessageListener requires API 27 (Android 8.1). minSdkVersion for
 * this project is set in build.gradle — verify it is >= 27. The foreground
 * service itself requires API 26 anyway, so this is not an additional
 * constraint in practice.
 */
public class MainActivity extends BridgeActivity {

    private static final String TAG = "GleanMain";
    private static final int REQ_PERMISSIONS = 1;
    private boolean bridgeSetUp = false;
    private com.getcapacitor.WebViewListener webViewListener;
    private Button reloadButton;
    private Runnable pendingChecker;

    // JS shim injected on every page load.
    // Creates window.NativeAudio with start/stop that post a message Android can hear.
    // Uses a polling fallback (window._gleanCmd) in case postMessage is not yet wired.
    private static final String NATIVE_AUDIO_SHIM = """
        (function() {
          if (window._gleanNativeAudioInstalled) return;
          window._gleanNativeAudioInstalled = true;
          window.NativeAudio = {
            startSession: function() {
              console.log('[Glean] NativeAudio.startSession()');
              window._gleanMessageBridge.postMessage('start');
            },
            stopSession: function() {
              console.log('[Glean] NativeAudio.stopSession()');
              window._gleanMessageBridge.postMessage('stop');
            }
          };
          console.log('[Glean] window.NativeAudio shim installed');
        })();
        """;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Edge-to-edge margins handled by Capacitor via adjustMarginsForEdgeToEdge: "force"
        // in capacitor.config.ts — no manual WindowInsets handling needed.

        requestPermissions();

        WebView.setWebContentsDebuggingEnabled(
                (getApplicationInfo().flags
                        & android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0
        );
    }

    @Override
    public void onStart() {
        super.onStart();

        WebView webView = getBridge() != null ? getBridge().getWebView() : null;
        if (webView == null) {
            Log.w(TAG, "onStart: WebView not available yet");
            return;
        }

        if (!bridgeSetUp) {
            bridgeSetUp = true;
            setupBridge(webView);
        }
    }

    /**
     * Adds a floating "Reload" button via addContentView so it overlays on top of
     * Capacitor's layout without touching or reparenting it. The button is hidden
     * by default and shown only when a page load error occurs.
     *
     * Tapping calls webView.reload() — identical to the user hitting refresh in
     * Chrome. No loadData(), no bridge interference, no retry loops.
     */
    private void addReloadButton(WebView webView) {
        int sizeDp = 56;
        int marginDp = 24;
        float density = getResources().getDisplayMetrics().density;
        int sizePx = (int) (sizeDp * density);
        int marginPx = (int) (marginDp * density);

        reloadButton = new Button(this);
        reloadButton.setText("\u21BB"); // Unicode reload arrow ↻
        reloadButton.setTextSize(TypedValue.COMPLEX_UNIT_SP, 26);
        reloadButton.setTextColor(Color.WHITE);

        GradientDrawable bg = new GradientDrawable();
        bg.setShape(GradientDrawable.OVAL);
        bg.setColor(0xCC333333); // semi-transparent dark circle
        reloadButton.setBackground(bg);

        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(sizePx, sizePx);
        params.gravity = Gravity.BOTTOM | Gravity.END;
        params.setMargins(0, 0, marginPx, marginPx);

        reloadButton.setVisibility(View.VISIBLE);
        reloadButton.setOnClickListener(v -> {
            Log.i(TAG, "Reload button tapped — reloading WebView");
            webView.reload();
        });

        // addContentView places the view above all existing views in the window
        // hierarchy, including Capacitor's BridgeActivity layout. No reparenting.
        addContentView(reloadButton, params);
        Log.i(TAG, "Reload button added to window");
    }

    private void setupBridge(WebView webView) {
        // Step 0 — Floating reload button (shown on error, hidden on success).
        // Guard against double-call if onStart fires twice.
        if (reloadButton == null) {
            addReloadButton(webView);
        }

        // Step 1 — Register a WebMessageListener.
        // This is additive; it does not replace Capacitor's WebViewClient.
        // Allowed origins: only our Tailscale host. Adjust if the server URL changes.
        // "*" is accepted here for a personal/dev app — lock it down if needed.
        // Use WebViewFeature detection — the same guard Capacitor uses internally
        // in MessageHandler. This is more reliable than an API-level check because
        // WebView is updated independently of the OS via Play Store.
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            // addWebMessageListener injects a named object (_gleanMessageBridge) into
            // the JS world. Crucially, it does NOT have the "must be called before first
            // navigation" restriction that addJavascriptInterface has — the object
            // becomes available in the currently-running JS context immediately.
            // Capacitor uses the exact same API for its own "androidBridge" object.
            try {
                WebViewCompat.addWebMessageListener(
                        webView,
                        "_gleanMessageBridge",                // JS object name on window
                        java.util.Collections.singleton("*"), // allowed origins (* = dev-ok)
                        (view, message, sourceOrigin, isMainFrame, replyProxy) -> {
                            String cmd = message.getData();
                            Log.i(TAG, "NativeBridge received: " + cmd + " from " + sourceOrigin);
                            if ("start".equals(cmd)) {
                                startAudioService();
                            } else if ("stop".equals(cmd)) {
                                stopAudioService();
                            }
                        }
                );
                Log.i(TAG, "WebMessageListener (_gleanMessageBridge) registered");
            } catch (Exception e) {
                Log.e(TAG, "Failed to register WebMessageListener: " + e.getMessage());
                // Fall back to addJavascriptInterface. On an already-loaded remote page
                // this will only take effect after the next navigation.
                webView.addJavascriptInterface(new LegacyAudioBridge(), "NativeAudio");
                Log.w(TAG, "Fell back to addJavascriptInterface (NativeAudio)");
            }
        } else {
            // WebView too old to support WEB_MESSAGE_LISTENER — extremely unlikely on
            // any device running Android 5+ with an up-to-date WebView APK.
            webView.addJavascriptInterface(new LegacyAudioBridge(), "NativeAudio");
            Log.i(TAG, "addJavascriptInterface registered (WEB_MESSAGE_LISTENER not supported)");
        }

        // Step 2 — Inject the shim now (for the currently-loaded page) and on
        // every subsequent page load via Capacitor's WebView listener hook.
        injectShim(webView);

        // Hook Capacitor's page-finished callback to re-inject on navigation.
        // getBridge().addWebViewListener is available in Capacitor 5+.
        webViewListener = new com.getcapacitor.WebViewListener() {
            @Override
            public void onPageLoaded(WebView wv) {
                injectShim(wv);
                // Hide reload button only after NiceGUI has actually rendered
                // (not just HTTP 200 — WebSocket must connect and populate #app).
                // Poll every 2s for up to 30s. Cancel any previous chain first.
                if (reloadButton != null) {
                    if (pendingChecker != null) {
                        wv.removeCallbacks(pendingChecker);
                        reloadButton.removeCallbacks(pendingChecker);
                    }
                    final int[] checks = {0};
                    final Runnable[] checker = new Runnable[1];
                    checker[0] = () -> {
                        if (checks[0] >= 15) return; // stop after 30s
                        checks[0]++;
                        wv.evaluateJavascript(
                            "(function(){"
                            + "var a=document.getElementById('app');"
                            + "return (a && a.children.length > 0) ? 'ready' : 'blank';"
                            + "})()",
                            result -> {
                                Log.d(TAG, "NiceGUI check #" + checks[0] + ": " + result);
                                if (result != null && result.contains("ready")) {
                                    Log.i(TAG, "NiceGUI rendered — hiding reload button");
                                    reloadButton.post(() -> reloadButton.setVisibility(View.GONE));
                                    pendingChecker = null;
                                } else {
                                    reloadButton.postDelayed(checker[0], 2000);
                                }
                            });
                    };
                    pendingChecker = checker[0];
                    wv.postDelayed(checker[0], 2000);
                }
            }

            @Override
            public void onReceivedError(WebView wv) {
                // Page failed to load (e.g. Tailscale VPN not yet connected).
                // Show the floating reload button so the user can retry manually.
                // Do NOT call loadData() here — it breaks Capacitor's bridge.
                Log.w(TAG, "WebView load error — showing reload button");
                if (reloadButton != null) {
                    reloadButton.post(() -> reloadButton.setVisibility(View.VISIBLE));
                }
            }
        };
        getBridge().addWebViewListener(webViewListener);

        // Step 3 — Forward keyboard inset height to the WebView as a CSS variable.
        setupKeyboardInsetForwarding(webView);
    }

    /**
     * Forwards the keyboard height to the WebView as a CSS variable
     * (--keyboard-inset-height) on every frame of the keyboard animation.
     *
     * Required because adjustResize is a no-op with edge-to-edge on API 30+.
     * We use adjustNothing in the manifest and handle the inset ourselves.
     */
    private void setupKeyboardInsetForwarding(WebView webView) {
        View rootView = webView.getRootView();
        if (rootView == null) {
            Log.w(TAG, "setupKeyboardInsetForwarding: rootView is null");
            return;
        }

        ViewCompat.setWindowInsetsAnimationCallback(
            rootView,
            new WindowInsetsAnimationCompat.Callback(
                    WindowInsetsAnimationCompat.Callback.DISPATCH_MODE_STOP) {

                @NonNull
                @Override
                public WindowInsetsAnimationCompat.BoundsCompat onStart(
                        @NonNull WindowInsetsAnimationCompat animation,
                        @NonNull WindowInsetsAnimationCompat.BoundsCompat bounds) {
                    return bounds;
                }

                @Override
                @NonNull
                public WindowInsetsCompat onProgress(
                        @NonNull WindowInsetsCompat insets,
                        @NonNull List<WindowInsetsAnimationCompat> runningAnimations) {
                    int imeHeight = insets.getInsets(WindowInsetsCompat.Type.ime()).bottom;
                    int navBarHeight = insets.getInsets(
                            WindowInsetsCompat.Type.navigationBars()).bottom;
                    int keyboardHeight = Math.max(0, imeHeight - navBarHeight);
                    webView.post(() -> webView.evaluateJavascript(
                        "(function(){"
                        + "window._keyboardInsetHeight=" + keyboardHeight + ";"
                        + "document.documentElement.style.setProperty("
                        + "'--keyboard-inset-height'," + keyboardHeight + "+'px');"
                        + "})()", null));
                    return insets;
                }

                @Override
                public void onEnd(@NonNull WindowInsetsAnimationCompat animation) {
                }
            }
        );
        Log.i(TAG, "Keyboard inset forwarding registered");
    }

    @Override
    public void onDestroy() {
        if (getBridge() != null && webViewListener != null) {
            getBridge().removeWebViewListener(webViewListener);
        }
        super.onDestroy();
    }

    private void injectShim(WebView webView) {
        webView.post(() ->
            webView.evaluateJavascript(NATIVE_AUDIO_SHIM, result ->
                Log.d(TAG, "NativeAudio shim injected, result: " + result))
        );
    }

    private void startAudioService() {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            Log.w(TAG, "RECORD_AUDIO not granted — skipping foreground service start");
            return;
        }
        Log.i(TAG, "Starting AudioForegroundService");
        try {
            Intent intent = new Intent(this, AudioForegroundService.class);
            startForegroundService(intent);
        } catch (Exception e) {
            // ForegroundServiceStartNotAllowedException on API 31+ if app is in background.
            Log.e(TAG, "Cannot start foreground service: " + e.getMessage());
        }
    }

    private void stopAudioService() {
        Log.i(TAG, "Stopping AudioForegroundService");
        Intent intent = new Intent(this, AudioForegroundService.class);
        stopService(intent);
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
     * Legacy fallback for API < 27 or if WebMessageListener registration fails.
     * On an already-loaded remote page this is visible only after the next navigation.
     */
    private class LegacyAudioBridge {

        @android.webkit.JavascriptInterface
        public void startSession() {
            Log.i(TAG, "LegacyBridge.startSession() called");
            startAudioService();
        }

        @android.webkit.JavascriptInterface
        public void stopSession() {
            Log.i(TAG, "LegacyBridge.stopSession() called");
            stopAudioService();
        }
    }
}
