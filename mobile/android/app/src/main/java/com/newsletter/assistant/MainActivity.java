package com.newsletter.assistant;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.view.ViewGroup;
import android.webkit.WebView;

import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import com.getcapacitor.BridgeActivity;

/**
 * Main activity — Capacitor WebView host.
 *
 * BLANK PAGE PROBLEM
 * ──────────────────
 * NiceGUI requires a Socket.IO WebSocket connection to render any UI. The HTML
 * shell loads (HTTP 200) but if the WebSocket upgrade fails — due to a cold-start
 * race condition between the Android WebView network stack warming up and Socket.IO's
 * first connection attempt — the page stays blank indefinitely. NiceGUI's
 * reconnect_timeout=30 means it will retry, but users see a blank screen for up to
 * 30 seconds, and if the app is backgrounded during that window the retry never fires.
 *
 * Standard WebViewClient callbacks (onReceivedError, onPageFinished) never fire
 * for this failure mode because HTTP 200 was returned successfully.
 *
 * TWO COMPLEMENTARY FIXES
 * ───────────────────────
 * 1. JS WATCHDOG (automatic): Injected after every page load. Polls for NiceGUI's
 *    rendered output (#q-app having child elements) and triggers a reload if nothing
 *    renders within WATCHDOG_TIMEOUT_MS. Catches the blank-page case without user
 *    action. Limited to MAX_WATCHDOG_RELOADS per app session to avoid reload loops
 *    if the server itself is broken.
 *
 * 2. SWIPE-TO-REFRESH (manual escape hatch): SwipeRefreshLayout is wrapped around
 *    Capacitor's WebView programmatically in onStart(). Pull-down triggers
 *    webView.reload(). Works regardless of failure mode.
 *
 * SWIPE-TO-REFRESH IMPLEMENTATION NOTE
 * ─────────────────────────────────────
 * BridgeActivity.onCreate() calls setContentView(R.layout.capacitor_bridge_layout_main)
 * which inflates its own CoordinatorLayout + CapacitorWebView hierarchy. Our
 * activity_main.xml is never used; BridgeActivity ignores it. We cannot override
 * setContentView because Bridge.init() wires itself to the layout by WebView ID.
 *
 * Instead, after super.onCreate(), we reparent the WebView programmatically:
 *   CoordinatorLayout (root)
 *     └── CapacitorWebView   →  becomes:
 *   CoordinatorLayout (root)
 *     └── SwipeRefreshLayout (inserted)
 *           └── CapacitorWebView (moved inside)
 *
 * This is the standard pattern used by Capacitor community plugins for pull-to-refresh.
 *
 * NATIVE AUDIO BRIDGE
 * ───────────────────
 * addJavascriptInterface does not work for remote URLs loaded via server.url because
 * the V8 context is already live before any post-super.onCreate() lifecycle method
 * can register it. Instead:
 * - WebViewCompat.addWebMessageListener registers _gleanMessageBridge (additive,
 *   does not replace Capacitor's WebViewClient, no first-navigation restriction).
 * - evaluateJavascript injects the window.NativeAudio shim on every page load.
 */
public class MainActivity extends BridgeActivity {

    private static final String TAG = "GleanMain";
    private static final int REQ_PERMISSIONS = 1;

    // Watchdog: how long to wait for NiceGUI to render before reloading (ms).
    // NiceGUI's Socket.IO default connection timeout is ~20s; we wait a bit longer
    // to avoid reloading on slow-but-working connections.
    private static final int WATCHDOG_TIMEOUT_MS = 12_000;

    // Maximum automatic reloads per session. Prevents infinite reload loops when
    // the server itself is down or returning an empty page intentionally.
    private static final int MAX_WATCHDOG_RELOADS = 3;

    private boolean bridgeSetUp = false;
    private com.getcapacitor.WebViewListener webViewListener;
    private SwipeRefreshLayout swipeRefreshLayout;
    private int watchdogReloadCount = 0;

    /**
     * JS shim injected on every page load.
     * Creates window.NativeAudio with start/stop that post a message Android can hear.
     */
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

    /**
     * JS watchdog injected after page load.
     *
     * NiceGUI renders its entire UI as children of #q-app (Quasar's root mount
     * point). If Socket.IO connects successfully, #q-app gets child elements within
     * a few seconds. If the WebSocket failed, #q-app stays empty forever.
     *
     * The watchdog checks this condition after WATCHDOG_TIMEOUT_MS. It posts to
     * _gleanWatchdogReload (a Java WebMessageListener) rather than calling
     * location.reload() directly, so Java can log the event and enforce the
     * MAX_WATCHDOG_RELOADS guard.
     *
     * The guard `_gleanWatchdogArmed` prevents double-arming on fast navigations.
     * It is reset per page load because each navigation creates a fresh JS context.
     */
    private static final String WATCHDOG_JS = """
        (function() {
          if (window._gleanWatchdogArmed) return;
          window._gleanWatchdogArmed = true;

          var timeoutMs = %d;
          console.log('[Glean] Watchdog armed, timeout=' + timeoutMs + 'ms');

          setTimeout(function() {
            var app = document.getElementById('q-app');
            if (!app) {
              console.log('[Glean] Watchdog: #q-app not found, skipping');
              return;
            }
            var hasContent = app.children.length > 0;
            console.log('[Glean] Watchdog fired: #q-app children=' + app.children.length
              + ' hasContent=' + hasContent);
            if (!hasContent) {
              console.warn('[Glean] Watchdog: blank page detected, requesting reload');
              if (window._gleanWatchdogReload) {
                window._gleanWatchdogReload.postMessage('reload');
              } else {
                location.reload();
              }
            }
          }, timeoutMs);
        })();
        """;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Edge-to-edge margins handled by Capacitor via adjustMarginsForEdgeToEdge: "force"
        // in capacitor.config.ts.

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

        // Wrap Capacitor's WebView in a SwipeRefreshLayout. This must happen before
        // setupBridge() so the swipeRefreshLayout reference is available when
        // onPageLoaded fires.
        setupSwipeRefresh(webView);

        if (!bridgeSetUp) {
            bridgeSetUp = true;
            setupBridge(webView);
        }

        // Check if the initial page load hard-failed (about:blank, chrome-error://).
        // The watchdog handles the softer HTTP-200-but-blank case.
        webView.postDelayed(() -> {
            String url = webView.getUrl();
            Log.d(TAG, "Post-setup URL check: " + url);
            if (url == null || url.isEmpty() || url.equals("about:blank")
                    || url.startsWith("chrome-error://")) {
                Log.w(TAG, "Initial page load hard-failed — showing retry page");
                showRetryPage(webView);
            }
        }, 2000);
    }

    /**
     * Inserts a SwipeRefreshLayout between Capacitor's root CoordinatorLayout and
     * its WebView by reparenting the WebView in the view hierarchy.
     *
     * Before: CoordinatorLayout → CapacitorWebView
     * After:  CoordinatorLayout → SwipeRefreshLayout → CapacitorWebView
     *
     * This is called once (guarded by swipeRefreshLayout != null). The approach is
     * safe because BridgeActivity has fully initialized the view hierarchy by the
     * time onStart() is called.
     */
    private void setupSwipeRefresh(WebView webView) {
        if (swipeRefreshLayout != null) return; // already wired

        ViewGroup parent = (ViewGroup) webView.getParent();
        if (parent == null) {
            Log.w(TAG, "WebView has no parent — pull-to-refresh disabled");
            return;
        }

        // Find the WebView's position in the parent so we can insert at the same index.
        int index = parent.indexOfChild(webView);
        ViewGroup.LayoutParams params = webView.getLayoutParams();

        // Remove WebView from its current parent.
        parent.removeView(webView);

        // Create SwipeRefreshLayout and configure it.
        swipeRefreshLayout = new SwipeRefreshLayout(this);
        swipeRefreshLayout.setLayoutParams(params);
        swipeRefreshLayout.setColorSchemeColors(0xFF4A90D9);            // accent blue
        swipeRefreshLayout.setProgressBackgroundColorSchemeColor(0xFF2d2d2d); // dark bg

        // Add WebView inside SwipeRefreshLayout (fills the layout).
        swipeRefreshLayout.addView(webView,
                new ViewGroup.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT));

        // Insert SwipeRefreshLayout at the same position WebView occupied.
        parent.addView(swipeRefreshLayout, index);

        swipeRefreshLayout.setOnRefreshListener(() -> {
            Log.i(TAG, "Pull-to-refresh triggered — reloading WebView");
            watchdogReloadCount = 0; // reset so watchdog can fire again after manual refresh
            webView.reload();
        });

        Log.i(TAG, "SwipeRefreshLayout inserted around Capacitor WebView");
    }

    private void setupBridge(WebView webView) {
        // Register WebMessageListener for the NativeAudio bridge.
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            try {
                WebViewCompat.addWebMessageListener(
                        webView,
                        "_gleanMessageBridge",
                        java.util.Collections.singleton("*"),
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
                webView.addJavascriptInterface(new LegacyAudioBridge(), "NativeAudio");
                Log.w(TAG, "Fell back to addJavascriptInterface (NativeAudio)");
            }
        } else {
            webView.addJavascriptInterface(new LegacyAudioBridge(), "NativeAudio");
            Log.i(TAG, "addJavascriptInterface registered (WEB_MESSAGE_LISTENER not supported)");
        }

        // Register a second WebMessageListener for the watchdog's reload callback.
        // The watchdog JS posts to this object so Java can enforce the reload-count guard.
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            try {
                WebViewCompat.addWebMessageListener(
                        webView,
                        "_gleanWatchdogReload",
                        java.util.Collections.singleton("*"),
                        (view, message, sourceOrigin, isMainFrame, replyProxy) -> {
                            if ("reload".equals(message.getData())) {
                                handleWatchdogReload(webView);
                            }
                        }
                );
                Log.i(TAG, "WebMessageListener (_gleanWatchdogReload) registered");
            } catch (Exception e) {
                Log.e(TAG, "Failed to register watchdog WebMessageListener: " + e.getMessage());
                // Watchdog will fall back to location.reload() directly (see WATCHDOG_JS).
                // The reload-count guard is lost but the auto-reload still functions.
            }
        }

        // Inject shims into the currently-loaded page, and on every subsequent load.
        injectShims(webView);

        webViewListener = new com.getcapacitor.WebViewListener() {
            @Override
            public void onPageLoaded(WebView wv) {
                injectShims(wv);
                // Dismiss pull-to-refresh spinner when the page finishes loading.
                if (swipeRefreshLayout != null && swipeRefreshLayout.isRefreshing()) {
                    swipeRefreshLayout.post(() -> swipeRefreshLayout.setRefreshing(false));
                }
            }

            @Override
            public void onReceivedError(WebView wv) {
                Log.w(TAG, "WebView load error — showing retry page");
                if (swipeRefreshLayout != null && swipeRefreshLayout.isRefreshing()) {
                    swipeRefreshLayout.post(() -> swipeRefreshLayout.setRefreshing(false));
                }
                showRetryPage(wv);
            }
        };
        getBridge().addWebViewListener(webViewListener);
    }

    /**
     * Called by the watchdog JS when it detects a blank NiceGUI page.
     * Enforces a reload cap to avoid infinite loops when the server is broken.
     */
    private void handleWatchdogReload(WebView webView) {
        if (watchdogReloadCount >= MAX_WATCHDOG_RELOADS) {
            Log.w(TAG, "Watchdog reload cap reached (" + MAX_WATCHDOG_RELOADS
                    + ") — showing retry page instead of reloading");
            showRetryPage(webView);
            return;
        }
        watchdogReloadCount++;
        Log.i(TAG, "Watchdog reload #" + watchdogReloadCount + " triggered");
        webView.post(webView::reload);
    }

    @Override
    public void onDestroy() {
        if (getBridge() != null && webViewListener != null) {
            getBridge().removeWebViewListener(webViewListener);
        }
        super.onDestroy();
    }

    private void showRetryPage(WebView wv) {
        String serverUrl = getBridge().getConfig().getServerUrl();
        String retryHtml = "<html><body style='background:#1d1d1d;color:#ccc;"
            + "font-family:system-ui;display:flex;align-items:center;"
            + "justify-content:center;height:100vh;margin:0;text-align:center'>"
            + "<div><h2>Connection failed</h2>"
            + "<p style='opacity:0.7'>Could not reach the server.<br>"
            + "Retrying automatically...</p>"
            + "<button onclick=\"location.href='" + serverUrl + "'\" "
            + "style='margin-top:20px;padding:12px 32px;font-size:16px;"
            + "background:#333;color:#fff;border:1px solid #555;"
            + "border-radius:8px;cursor:pointer'>Retry Now</button>"
            + "<script>setTimeout(function(){location.href='" + serverUrl + "';},5000);</script>"
            + "</div></body></html>";
        wv.post(() -> wv.loadData(retryHtml, "text/html", "UTF-8"));
    }

    private void injectShims(WebView webView) {
        // Combine both shims into one evaluateJavascript call to minimise bridge round-trips.
        String watchdog = String.format(WATCHDOG_JS, WATCHDOG_TIMEOUT_MS);
        String combined = NATIVE_AUDIO_SHIM + "\n" + watchdog;
        webView.post(() ->
            webView.evaluateJavascript(combined, result ->
                Log.d(TAG, "Shims injected, result: " + result))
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
     * Only effective after the next navigation on an already-loaded remote page.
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
