import { defineConfig, devices } from "@playwright/test";

// Not 5173, so a running compose stack is never reused by accident.
const PORT = 5174;

export default defineConfig({
  testDir: "./e2e",
  testIgnore: process.env.SCREENSHOTS ? [] : ["**/screenshots.spec.ts"],
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  reporter: [["list"]],
  // The dev server is slow to serve from a Windows drive in WSL.
  workers: 3,
  timeout: 60_000,
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `npm run dev -- --port ${PORT} --strictPort`,
    url: `http://localhost:${PORT}`,
    reuseExistingServer: false,
    // The tests mock the API. Anything that slips through must not reach a real one.
    env: { VITE_API_PROXY_TARGET: "http://127.0.0.1:9" },
  },
});
