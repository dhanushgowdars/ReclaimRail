import { execFileSync } from "node:child_process";
import { mkdirSync } from "node:fs";
import path from "node:path";

import { expect, test as setup } from "@playwright/test";

import {
  ACCESS_CODE,
  API_DIRECTORY,
  API_ENVIRONMENT,
  SCENARIOS_FILE,
  SIGNED_IN_STATE,
} from "./environment";

setup("fill the throwaway database and sign in", async ({ page }) => {
  mkdirSync(path.dirname(SCENARIOS_FILE), { recursive: true });
  execFileSync(
    "uv",
    ["run", "--frozen", "python", "-m", "tests.seed_browser_scenarios", SCENARIOS_FILE],
    { cwd: API_DIRECTORY, env: { ...process.env, ...API_ENVIRONMENT }, stdio: "inherit" },
  );

  await page.goto("/outcomes");
  await expect(page.getByRole("heading", { name: "ReclaimRail access" })).toBeVisible();
  await page.getByLabel("Reviewer access code").fill(ACCESS_CODE);
  await page.getByRole("button", { name: "Enter controlled demo" }).click();
  await expect(page.getByRole("heading", { name: "Outcome ledger" })).toBeVisible();
  await page.context().storageState({ path: SIGNED_IN_STATE });
});
