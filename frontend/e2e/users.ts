/** Accounts in the throwaway browser-test database. Not used anywhere else. */
export const E2E_USERS = {
  admin: { email: "e2e-admin@riskshield.example", password: "e2e-admin-pass" },
  analyst: {
    email: "e2e-analyst@riskshield.example",
    password: "e2e-analyst-pass",
  },
};

export const E2E_API_KEY = "e2e-api-key-used-only-by-browser-tests";
export const E2E_API_URL = "http://127.0.0.1:8001";
