import { defineConfig, devices } from "@playwright/test";
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { findBackendPython } from "./e2e/helpers/python.js";

function loadLocalE2eEnv(): void {
  const path = resolve(process.cwd(), ".env.e2e");
  if (!existsSync(path)) return;
  for (const rawLine of readFileSync(path, "utf8").split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const separator = line.indexOf("=");
    if (separator < 1) continue;
    const key = line.slice(0, separator).trim();
    const value = line.slice(separator + 1).trim().replace(/^(['"])(.*)\1$/, "$2");
    if (!process.env[key]) process.env[key] = value;
  }
}

loadLocalE2eEnv();

const databaseUrl = process.env.E2E_DATABASE_URL?.trim();
if (!databaseUrl) {
  throw new Error(
    "E2E_DATABASE_URL is required. Set it to a dedicated disposable database; the E2E suite refuses to use DATABASE_URL.",
  );
}

const root = resolve(process.cwd(), "..");
const backend = resolve(root, "backend");
const e2eStorage = resolve(process.cwd(), "e2e", ".cache", "storage");
const devEmails = resolve(e2eStorage, ".dev_emails.jsonl");
const backendEnv = {
  DATABASE_URL: databaseUrl,
  APP_ENV: "development",
  APP_BASE_URL: "http://127.0.0.1:8001",
  FRONTEND_BASE_URL: "http://127.0.0.1:5173",
  CORS_ORIGINS: "http://127.0.0.1:5173,http://localhost:5173",
  RATE_LIMIT_ENABLED: "false",
  RECOVERY_RATE_LIMIT_MAX: "0",
  AUTH_OTP_RATE_LIMIT_MAX: "0",
  EMAIL_PROVIDER: "dev",
  DEV_EMAILS_PATH: devEmails,
  STORAGE_PROVIDER: "local",
  LOCAL_STORAGE_DIR: e2eStorage,
  PAYMENT_GATEWAY: "mock",
  RENDER_PROVIDER: "local",
  INSPECTION_PROVIDER: "local",
  BLENDER_CYCLES_DEVICE: "CPU",
  RENDER_STRICT_GPU: "false",
  TURNSTILE_SECRET_KEY: "",
};

export default defineConfig({
  testDir: "./e2e",
  // The demo has its own server settings: playwright.demo.config.ts
  testIgnore: /demo\.spec\.ts/,
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  timeout: 180_000,
  expect: { timeout: 15_000 },
  forbidOnly: Boolean(process.env.CI),
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: "http://127.0.0.1:5173",
    launchOptions: { executablePath: process.env.E2E_CHROMIUM || undefined },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    {
      name: "desktop-chromium",
      testIgnore: /(mobile|demo)\.spec\.ts/,
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
    },
    {
      name: "mobile-chromium",
      testMatch: /mobile\.spec\.ts/,
      use: { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } },
    },
  ],
  webServer: [
    {
      command: `"${findBackendPython(backend)}" -m uvicorn app.main:app --host 127.0.0.1 --port 8001`,
      cwd: backend,
      env: backendEnv,
      url: "http://127.0.0.1:8001/health",
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: "npm run dev -- --host 127.0.0.1 --port 5173 --strictPort",
      cwd: process.cwd(),
      env: {
        VITE_API_BASE_URL: "http://127.0.0.1:8001",
        VITE_ENABLE_DEV_MOCK_PAY: "true",
        VITE_TURNSTILE_SITE_KEY: "",
      },
      url: "http://127.0.0.1:5173",
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
