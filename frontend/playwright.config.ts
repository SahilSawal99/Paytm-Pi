import { defineConfig, devices } from "@playwright/test";

import { E2E_USERS } from "./e2e/users";

// Own ports, database and build folder, so tests can run beside your dev servers.
const BACKEND_PORT = 8001;
const FRONTEND_URL = "http://localhost:3001";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  reporter: "list",
  use: { baseURL: FRONTEND_URL, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: "uv run python -m tests.e2e_server",
      cwd: "../backend",
      url: `http://127.0.0.1:${BACKEND_PORT}/health`,
      reuseExistingServer: false,
      env: {
        E2E_PORT: String(BACKEND_PORT),
        ALLOWED_ORIGINS: JSON.stringify([FRONTEND_URL]),
        SEED_ADMIN_EMAIL: E2E_USERS.admin.email,
        SEED_ADMIN_PASSWORD: E2E_USERS.admin.password,
        SEED_ANALYST_EMAIL: E2E_USERS.analyst.email,
        SEED_ANALYST_PASSWORD: E2E_USERS.analyst.password,
        SEED_API_KEY: "e2e-api-key-used-only-by-browser-tests",
      },
    },
    {
      command: "npm run build && npm run start -- -p 3001",
      url: `${FRONTEND_URL}/login`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        BACKEND_URL: `http://127.0.0.1:${BACKEND_PORT}`,
        NEXT_DIST_DIR: ".next-e2e",
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
  ],
});
