import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// The portal is served by the M02 backend (same origin). No external CDN, fonts or analytics.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false, assetsInlineLimit: 0, emptyOutDir: true, chunkSizeWarningLimit: 1500 },
  server: { proxy: { "/api": "http://127.0.0.1:17002" } },
  test: { environment: "node", include: ["src/**/*.test.{ts,tsx}"] },
});
