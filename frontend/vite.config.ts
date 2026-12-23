import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Dev server proxies every backend prefix to FastAPI so the app needs no CORS
// setup and uses the same relative URLs in dev and behind nginx in prod.
const BACKEND = process.env.BACKEND_URL ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        // keep the heavy chart libraries out of the main bundle
        manualChunks(id) {
          if (!id.includes("node_modules")) return;
          if (
            id.includes("node_modules/react/") ||
            id.includes("node_modules/react-dom/") ||
            id.includes("node_modules/react-router-dom/") ||
            // shared by zustand and recharts 3 — left unassigned it lands in
            // the recharts chunk and drags all of recharts into the first load
            id.includes("node_modules/use-sync-external-store/")
          ) {
            return "react";
          }
          // separate chunks: together they exceed the 500 kB warning limit,
          // and most chart pages need only one of them
          if (id.includes("node_modules/recharts/")) return "recharts";
          if (id.includes("node_modules/lightweight-charts/")) return "lightweight-charts";
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      // regex with (/|$) so SPA routes like /backtester don't match the
      // /backtest API prefix (string prefixes would swallow them)
      "^/(auth|data|ai|backtest|execution|risk|analytics|health)(/|$)": {
        target: BACKEND,
        changeOrigin: true,
      },
      // /settings is ALSO an SPA client route (App.tsx), so it can't just be
      // added to the alternation above — that would swallow the page. Scope
      // this to the API sub-path only.
      "^/settings/system(/|$)": {
        target: BACKEND,
        changeOrigin: true,
      },
      // /noob-mode is ALSO the SPA page route for this feature (bare, no
      // suffix) — same collision as /settings above. The bare path must
      // reach the SPA; only sub-paths (/noob-mode/status, /config, ...) are
      // the API, so this requires a trailing segment, no (/|$) bare match.
      "^/noob-mode/": {
        target: BACKEND,
        changeOrigin: true,
      },
      "^/uploads(/|$)": {
        target: BACKEND,
        changeOrigin: true,
      },
      "/ws": { target: BACKEND, ws: true },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/__tests__/setup.ts"],
    globals: true,
    exclude: ["e2e/**", "node_modules/**", "dist/**"],
  },
} as never);
