import { defineConfig, devices } from "@playwright/test";
import { rmSync } from "node:fs";
import { resolve } from "node:path";
import { findBackendPython } from "./e2e/helpers/python.js";

/**
 * Tests the public demo the way it is deployed: one server for site and API, with no Blender,
 * PostgreSQL or e-mail. Run "npm run build" first, because it serves the built site.
 */
const PORT = 8010;
const baseURL = `http://127.0.0.1:${PORT}`;
const backend = resolve(process.cwd(), "..", "backend");
const cache = resolve(process.cwd(), "e2e", ".cache", "demo");
const python = findBackendPython(backend);

// Workers load this file too, and only the main process may clear the data of the last run.
if (process.env.TEST_WORKER_INDEX === undefined) rmSync(cache, { recursive: true, force: true });

export default defineConfig({
  testDir: "./e2e",
  testMatch: /demo\.spec\.ts/,
  workers: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  forbidOnly: Boolean(process.env.CI),
  reporter: [["list"]],
  use: {
    baseURL,
    locale: "pt-BR",
    trace: "retain-on-failure",
    launchOptions: { executablePath: process.env.E2E_CHROMIUM || undefined },
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "mobile", use: { ...devices["Pixel 7"] } },
  ],
  webServer: {
    command: `"${python}" -c "import os; os.makedirs(os.environ['LOCAL_STORAGE_DIR'], exist_ok=True)" && "${python}" -m alembic upgrade head && "${python}" -m uvicorn app.main:app --host 127.0.0.1 --port ${PORT}`,
    cwd: backend,
    env: {
      APP_ENV: "demo",
      APP_BASE_URL: baseURL,
      FRONTEND_BASE_URL: baseURL,
      CORS_ORIGINS: baseURL,
      SERVE_FRONTEND: "true",
      SECRET_KEY: "e2e-only-secret-key-with-32-characters",
      INTERNAL_CLEANUP_TOKEN: "e2e-only-cleanup-token-24-chars",
      DATABASE_URL: `sqlite+aiosqlite:///${resolve(cache, "demo.sqlite3")}`,
      STORAGE_PROVIDER: "local",
      LOCAL_STORAGE_DIR: resolve(cache, "storage"),
      RENDER_PROVIDER: "replay",
      PAYMENT_GATEWAY: "mock",
      EMAIL_PROVIDER: "none",
      DEMO_INTERNAL_BASE_URL: baseURL,
      MAINTENANCE_INTERVAL_SECONDS: "60",
      TURNSTILE_SECRET_KEY: "",
    },
    url: `${baseURL}/health`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
