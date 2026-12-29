import os from "node:os";
import path from "node:path";
import { defineConfig, devices } from "@playwright/test";

const outputDir =
  process.env.E2E_OUTPUT_DIR || path.join(os.tmpdir(), "studflow-playwright-results");
const reportDir =
  process.env.E2E_REPORT_DIR || path.join(os.tmpdir(), "studflow-playwright-report");

export default defineConfig({
  testDir: "./e2e",
  testMatch: ["**/*.spec.ts", "**/auth.setup.ts"],
  fullyParallel: false,
  workers: 1,
  retries: 0,
  outputDir,
  reporter: [["list"], ["html", { open: "never", outputFolder: reportDir }]],
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://localhost:3000",
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
