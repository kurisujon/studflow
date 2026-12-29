import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

export function resolveSafeStorageStatePath(
  rawPath: string | undefined,
  repoRoot: string = path.resolve(__dirname, "..", ".."),
): string {
  const trimmed = rawPath?.trim();
  if (!trimmed) {
    throw new Error(
      "E2E_STORAGE_STATE is required and must point to a file outside the repository.",
    );
  }

  const resolvedTarget = path.resolve(trimmed);
  const resolvedRepo = path.resolve(repoRoot);
  const normTarget = process.platform === "win32" ? resolvedTarget.toLowerCase() : resolvedTarget;
  const normRepo = process.platform === "win32" ? resolvedRepo.toLowerCase() : resolvedRepo;
  const rel = path.relative(normRepo, normTarget);

  if (rel === "" || (!rel.startsWith("..") && !path.isAbsolute(rel))) {
    throw new Error(
      `Refusing E2E_STORAGE_STATE inside repository directory: ${resolvedTarget}`,
    );
  }

  return resolvedTarget;
}

test("authenticate via Clerk and save external Playwright storageState", async ({ page }) => {
  test.setTimeout(180_000);
  const storagePath = resolveSafeStorageStatePath(process.env.E2E_STORAGE_STATE);

  await page.goto("/sign-in");
  await page.waitForURL("**/dashboard**", { timeout: 120_000 });
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible({
    timeout: 30_000,
  });

  fs.mkdirSync(path.dirname(storagePath), { recursive: true });
  await page.context().storageState({ path: storagePath });
});
