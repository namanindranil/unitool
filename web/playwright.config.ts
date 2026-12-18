import { defineConfig } from "@playwright/test";

/** End-to-end tests, run on this Mac with `make e2e`. They start a throwaway Unitool (scripts/e2e-server.sh) with the
 *  fake Claude and drive the installed Google Chrome, so no browser download is needed. */
const PORT = Number(process.env.E2E_PORT ?? 8020);

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: `http://127.0.0.1:${PORT}`, channel: "chrome", headless: true, trace: "retain-on-failure" },
  webServer: {
    command: "../scripts/e2e-server.sh",
    url: `http://127.0.0.1:${PORT}/healthz`,
    reuseExistingServer: false,
    timeout: 120_000,
    env: { E2E_PORT: String(PORT) },
  },
});
