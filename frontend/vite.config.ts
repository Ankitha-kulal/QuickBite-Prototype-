import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// On the host the API is on localhost; docker compose sets the in-network address.
const apiTarget = process.env.VITE_API_PROXY_TARGET || "http://localhost:8000";

export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    // Needed when sources are bind-mounted into Docker from Windows or macOS.
    watch: { usePolling: process.env.VITE_USE_POLLING === "true" },
    // Trailing slashes: the keys are prefix matches.
    proxy: {
      "/ai/": apiTarget,
      "/internal/": apiTarget,
    },
  },
});
