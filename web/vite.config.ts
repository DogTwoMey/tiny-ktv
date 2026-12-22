import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import pkg from "./package.json" with { type: "json" };

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8930",
        changeOrigin: true,
        // NOTE: Loopback dev proxy preserves the production API's same-origin check.
        headers: { Origin: "http://127.0.0.1:8930" },
      },
    },
  },
  build: {
    target: "es2022",
    assetsDir: `assets/${pkg.version}`,
  },
});

