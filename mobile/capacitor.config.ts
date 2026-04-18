import type { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
  appId: "com.newsletter.assistant",
  appName: "Glean",
  // The WebView loads the remote NiceGUI frontend.
  // Update this URL to match your deployment.
  server: {
    url: "https://ubuntu-16gb-hel1-1.tailb6592a.ts.net",
    cleartext: false,
  },
  android: {
    backgroundColor: "#1d1d1d",
    // Let Capacitor handle edge-to-edge margins (pushes WebView below status bar).
    adjustMarginsForEdgeToEdge: "force",
  },
  plugins: {
    LocalNotifications: {
      smallIcon: "ic_stat_newsletter",
      iconColor: "#4A90D9",
    },
  },
};

export default config;
