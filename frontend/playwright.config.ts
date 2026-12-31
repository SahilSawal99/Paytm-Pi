import { defineConfig, devices } from "@playwright/test";

import { E2E_API_KEY, E2E_API_URL, E2E_USERS } from "./e2e/users";

// Own ports, database and build folder, so tests can run beside your dev servers.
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
      url: `${E2E_API_URL}/health`,
      reuseExistingServer: false,
      env: {
        E2E_PORT: new URL(E2E_API_URL).port,
        // For the pretend Claude.
        PYTHONPATH: "../simulator",
        ALLOWED_ORIGINS: JSON.stringify([FRONTEND_URL]),
        SEED_ADMIN_EMAIL: E2E_USERS.admin.email,
        SEED_ADMIN_PASSWORD: E2E_USERS.admin.password,
        SEED_ANALYST_EMAIL: E2E_USERS.analyst.email,
        SEED_ANALYST_PASSWORD: E2E_USERS.analyst.password,
        SEED_API_KEY: E2E_API_KEY,
      },
    },
    {
      command: "npm run build && npm run start -- -p 3001",
      url: `${FRONTEND_URL}/login`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        BACKEND_URL: E2E_API_URL,
        NEXT_DIST_DIR: ".next-e2e",
        NEXT_TELEMETRY_DISABLED: "1",
      },
    },
  ],
});
