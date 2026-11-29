import { defineConfig, devices } from "@playwright/test";

// Runs against the built image under compose; `just e2e` starts it and passes
// the URL and the first-start setup link in.
export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  reporter: "list",
  use: {
    baseURL: process.env.PLYFORGE_E2E_URL ?? "http://localhost:18080",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
