import { defineConfig, devices } from "@playwright/test";

import {
  API_DIRECTORY,
  API_ENVIRONMENT,
  API_URL,
  PORTS,
  SIGNED_IN_STATE,
  WEB_ENVIRONMENT,
  WEB_URL,
} from "./browser-tests/environment";

/** Real pages, real API, real PostgreSQL. Only the payments are made up. */
export default defineConfig({
  testDir: "./browser-tests",
  // One database is shared, and one test stops all recovery.
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { ...devices["Desktop Chrome"], baseURL: WEB_URL, trace: "retain-on-failure" },
  projects: [
    { name: "setup", testMatch: "seed.setup.ts" },
    {
      name: "chromium",
      testMatch: "*.spec.ts",
      dependencies: ["setup"],
      use: { storageState: SIGNED_IN_STATE },
    },
  ],
  webServer: [
    {
      command: `uv run --frozen python -m tests.simulated_razorpay ${PORTS.razorpay}`,
      cwd: API_DIRECTORY,
      port: PORTS.razorpay,
      timeout: 30_000,
      reuseExistingServer: false,
    },
    {
      command: `uv run --frozen python -m tests.start_simulated uvicorn app.main:app --host 127.0.0.1 --port ${PORTS.api}`,
      cwd: API_DIRECTORY,
      env: API_ENVIRONMENT,
      url: `${API_URL}/health/live`,
      timeout: 30_000,
      reuseExistingServer: false,
    },
    {
      command: `npm run start -- --port ${PORTS.web}`,
      env: WEB_ENVIRONMENT,
      url: `${WEB_URL}/access`,
      timeout: 30_000,
      reuseExistingServer: false,
    },
  ],
});
