/** Accounts in the throwaway browser-test database. Not used anywhere else. */
export const E2E_USERS = {
  admin: { email: "e2e-admin@riskshield.example", password: "e2e-admin-pass" },
  analyst: {
    email: "e2e-analyst@riskshield.example",
    password: "e2e-analyst-pass",
  },
};

/** Another admin, made by tests/e2e_server.py. */
export const E2E_APPROVER = {
  email: "e2e-approver@riskshield.example",
  password: "e2e-approver-pass",
};

/** Made by tests/e2e_server.py, each for one test, because their passwords change. */
export const E2E_NEWCOMER = {
  email: "e2e-newcomer@riskshield.example",
  password: "e2e-newcomer-pass", // temporary
};
export const E2E_CHANGER = {
  email: "e2e-changer@riskshield.example",
  password: "e2e-changer-pass",
};

export const E2E_API_KEY = "e2e-api-key-used-only-by-browser-tests";
export const E2E_API_URL = "http://127.0.0.1:8001";
