import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./tests/e2e",
  timeout: 120_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:3010",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
  },
  webServer: [
    {
      command: "bash -lc 'cd ../.. && E2E_API_PORT=8010 bash scripts/e2e-api.sh'",
      url: "http://127.0.0.1:8010/healthz",
      reuseExistingServer: false,
      timeout: 180_000,
    },
    {
      command: "pnpm exec next start --hostname 127.0.0.1 --port 3010",
      url: "http://127.0.0.1:3010/login",
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
