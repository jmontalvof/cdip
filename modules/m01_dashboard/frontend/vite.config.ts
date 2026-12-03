import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// The dashboard is served by the M01 backend (same origin). No external CDN, fonts or analytics.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false, assetsInlineLimit: 0, emptyOutDir: true },
  server: { proxy: { "/api": "http://127.0.0.1:17001" } },
  test: { environment: "node", include: ["src/**/*.test.{ts,tsx}"] },
});
