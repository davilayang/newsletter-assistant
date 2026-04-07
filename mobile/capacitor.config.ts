import type { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
  appId: "com.newsletter.assistant",
  appName: "Newsletter Assistant",
  // The WebView loads the remote NiceGUI frontend.
  // Update this URL to match your deployment.
  server: {
    url: "https://ubuntu-16gb-nbg1-4-1.tailb6592a.ts.net",
    cleartext: false,
  },
  android: {
    // Allow mixed content so LiveKit WebRTC works alongside HTTPS pages.
    allowMixedContent: true,
    // Keep the WebView's WebRTC audio session alive when backgrounded.
    backgroundColor: "#1d1d1d",
    // Enable WebView debugging — allows chrome://inspect to see console logs.
    webContentsDebuggingEnabled: true,
  },
  plugins: {
    KeepAwake: {
      // Prevent the device from sleeping during active voice sessions.
      // Controlled programmatically from the WebView via Capacitor plugin API.
    },
    LocalNotifications: {
      // Channel for "voice session active" foreground notification.
      smallIcon: "ic_stat_newsletter",
      iconColor: "#4A90D9",
    },
  },
};

export default config;
