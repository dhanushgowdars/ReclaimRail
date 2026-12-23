import path from "node:path";

const required = "RECLAIMRAIL_BROWSER_DATABASE_URL";
const databaseUrl = process.env[required]?.trim() ?? "";

if (!/_browser(\?.*)?$/u.test(databaseUrl)) {
  throw new Error(
    `${required} must point to a throwaway PostgreSQL database whose name ends in "_browser"`,
  );
}

const apiPort = 8765;
const webPort = 3765;

export const API_DIRECTORY = path.resolve(__dirname, "../../api");
export const SCENARIOS_FILE = path.resolve(__dirname, "../test-results/scenarios.json");
export const API_URL = `http://127.0.0.1:${apiPort}`;
export const WEB_URL = `http://localhost:${webPort}`;
export const ACCESS_CODE = "browser-test-access-code";
export const SIGNED_IN_STATE = path.resolve(__dirname, "../test-results/signed-in.json");

// Made-up values for a local test run. They open nothing outside it.
export const API_ENVIRONMENT = {
  RECLAIMRAIL_APP_ENV: "test",
  RECLAIMRAIL_DATABASE_URL: databaseUrl,
  RECLAIMRAIL_REVIEWER_ACCESS_TOKEN: "browser-test-reviewer-token",
  RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN: "browser-test-operator-token",
  // Made up, only for the throwaway test database.
  RECLAIMRAIL_CONTACT_FINGERPRINT_KEY: "browser-test-contact-key-0123456789ab",
};

export const WEB_ENVIRONMENT = {
  RECLAIMRAIL_API_BASE_URL: API_URL,
  RECLAIMRAIL_REVIEWER_ACCESS_TOKEN: API_ENVIRONMENT.RECLAIMRAIL_REVIEWER_ACCESS_TOKEN,
  RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN:
    API_ENVIRONMENT.RECLAIMRAIL_RECOVERY_OPERATOR_ACCESS_TOKEN,
  RECLAIMRAIL_REVIEWER_ACCESS_CODE: ACCESS_CODE,
  RECLAIMRAIL_REVIEWER_SESSION_SECRET: "browser-test-session-secret-0123456789",
};

export const PORTS = { api: apiPort, web: webPort };
