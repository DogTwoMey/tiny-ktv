import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => ({
  plugins: [react()],
  publicDir: mode === "android" ? false : "public",
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8930",
        changeOrigin: true,
        // The loopback dev proxy preserves the production API's same-origin check.
        headers: { Origin: "http://127.0.0.1:8930" },
      },
    },
  },
  build: {
    target: "es2022",
    ...(mode === "android" ? {
      outDir: "dist-android",
      rolldownOptions: { input: "guest.html" },
    } : {}),
  },
}));
