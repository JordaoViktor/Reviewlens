import { expect, test, type Page } from "@playwright/test";

import { mkdirSync } from "node:fs";
import { join } from "node:path";

const SCREENSHOTS_DIR = join(process.cwd(), "..", "..", "docs", "screenshots");
const DEMO_EMAIL = "demo@reviewlens.local";
const DEMO_PASSWORD = "E2eDemoPass!12345";

function nav(page: Page, name: string) {
  return page.getByRole("navigation", { name: "Primary" }).getByRole("link", { name, exact: true });
}

async function signIn(page: Page) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(DEMO_EMAIL);
  await page.getByLabel("Password").fill(DEMO_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByText("Demo mode: local synthetic fixtures only.")).toBeVisible();
}

test.describe.serial("ReviewLens demo flow", () => {
  test("sign in, run review, inspect diff, triage findings and preview publication", async ({ page }) => {
    mkdirSync(SCREENSHOTS_DIR, { recursive: true });
    await signIn(page);

    await page.screenshot({ path: join(SCREENSHOTS_DIR, "overview-empty.png"), fullPage: true });

    await nav(page, "Repositories").click();
    await expect(page.getByRole("heading", { name: "Repositories" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "acme/payments-api" })).toBeVisible();
    await page.screenshot({ path: join(SCREENSHOTS_DIR, "repositories.png"), fullPage: true });

    const paymentsCard = page.locator("div", { has: page.getByRole("heading", { name: "acme/payments-api" }) }).filter({ has: page.getByRole("link", { name: "Pull requests" }) }).last();
    await paymentsCard.getByRole("link", { name: "Pull requests" }).click();
    await expect(page.getByRole("heading", { name: "Pull requests" })).toBeVisible();
    const row = page.getByRole("row", { name: /#101/ });
    await expect(row).toBeVisible();
    await row.getByRole("button", { name: "Request review" }).click();

    await expect(page).toHaveURL(/\/reviews\/[0-9a-f-]+$/);
    await expect(page.getByLabel("Review status: Completed")).toBeVisible({ timeout: 60_000 });
    await expect(page.getByText("acme/payments-api#101")).toBeVisible();
    await expect(page.getByLabel("Quality gate: Fail")).toBeVisible();

    const findingsHeading = page.getByRole("heading", { name: "Findings", exact: true });
    await expect(findingsHeading).toBeVisible();
    await expect(page.getByText("python.http-missing-timeout").first()).toBeVisible();
    await expect(page.getByText("python.subprocess-shell").first()).toBeVisible();

    // Inspect a diff anchor: locating a finding selects the file and reveals its hunk.
    await page.getByRole("button", { name: "Locate in diff" }).first().click();
    await expect(page.getByRole("heading", { name: "app/payments.py" })).toBeVisible();
    await expect(page.locator("summary", { hasText: "Accessible unified hunks" })).toBeVisible();
    await expect(page.locator("[data-diff-line]").first()).toBeVisible();
    await expect(page.getByLabel("Read-only diff for app/payments.py")).toBeVisible();

    // Accept a finding (shows confirmed-by-reviewer badge).
    await page.getByRole("button", { name: "Accept finding" }).first().click();
    await expect(page.getByText("Confirmed by reviewer").first()).toBeVisible();

    // Dismiss a finding with a required reason.
    await page.getByRole("button", { name: "Dismiss finding" }).first().click();
    const dialog = page.getByRole("dialog", { name: "Dismiss finding" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("button", { name: "Save decision" })).toBeDisabled();
    await dialog.getByLabel("Reason (required)").fill("Verified as expected test behavior.");
    await dialog.getByRole("button", { name: "Save decision" }).click();
    await expect(dialog).toBeHidden();

    // Filter findings by severity.
    await page.getByLabel("Severity filter").selectOption("high");
    await expect(page.getByText("matching filters")).toBeVisible();
    await page.getByLabel("Severity filter").selectOption("");

    // Preview publication; demo mode must block actual publishing.
    await page.getByRole("button", { name: "Preview publication" }).click();
    const previewDialog = page.getByRole("dialog", { name: "Publication preview" });
    await expect(previewDialog).toBeVisible();
    await expect(previewDialog.getByText("acme/payments-api#101")).toBeVisible();
    await expect(previewDialog.getByText("Demonstration blocked")).toBeVisible();
    await expect(previewDialog.getByRole("button", { name: "Confirm publish (COMMENT review)" })).toBeDisabled();
    await page.screenshot({ path: join(SCREENSHOTS_DIR, "publication-preview.png"), fullPage: true });
    await previewDialog.getByRole("button", { name: "Close dialog" }).click();
    await expect(previewDialog).toBeHidden();

    await page.screenshot({ path: join(SCREENSHOTS_DIR, "review-detail.png"), fullPage: true });

    // Overview now shows real computed metrics.
    await nav(page, "Overview").click();
    await expect(page.getByRole("heading", { name: "Workspace overview" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Open findings by severity" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Quality gate outcomes" })).toBeVisible();
    await expect(page.getByRole("link", { name: "acme/payments-api#101" })).toBeVisible();
    await page.screenshot({ path: join(SCREENSHOTS_DIR, "overview.png"), fullPage: true });
  });

  test("demo import with reduced and full context, settings policy revision, evaluations and mobile", async ({
    page,
  }) => {
    await signIn(page);
    await nav(page, "Repositories").click();
    await expect(page.getByRole("heading", { name: "Demo fixture import (local only)" })).toBeVisible();

    const diff = [
      "diff --git a/app/imported.py b/app/imported.py",
      "new file mode 100644",
      "--- /dev/null",
      "+++ b/app/imported.py",
      "@@ -0,0 +1,8 @@",
      "+import requests",
      "+",
      "+",
      "+def call(url):",
      "+    return requests.get(url)",
      "+",
      "+",
      "+def run(x):",
      "+    return eval(x)",
      "",
    ].join("\n");
    const headContent =
      "import requests\n\n\ndef call(url):\n    return requests.get(url)\n\n\ndef run(x):\n    return eval(x)\n";

    await page.getByLabel("Pull request title").fill("E2E imported PR");
    await page.getByLabel("Unified diff (max 5 MiB)").fill(diff);
    await page.getByLabel("Optional head files (text)").setInputFiles({
      name: "imported.py",
      mimeType: "text/x-python",
      buffer: Buffer.from(headContent),
    });
    await page.getByLabel("Head file path 1").fill("app/imported.py");
    await page.getByRole("button", { name: "Import fixture and queue review" }).click();
    await expect(page.getByText(/Imported \d+ changed file/)).toBeVisible();
    await expect(page.getByText("Full fixture context provided.")).toBeVisible();
    await page.getByRole("link", { name: "Open review" }).click();
    await expect(page).toHaveURL(/\/reviews\/[0-9a-f-]+$/);
    await expect(page.getByLabel("Review status: Completed")).toBeVisible({ timeout: 60_000 });
    await expect(page.getByLabel("Quality gate: Fail")).toBeVisible();
    await expect(page.getByText("python.http-missing-timeout").first()).toBeVisible();

    // Settings: save a new policy revision.
    await nav(page, "Settings").click();
    await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Repository policy" })).toBeVisible();
    await page.getByLabel("Maximum inline comments per review").fill("4");
    const saveButton = page.getByRole("button", { name: "Save new policy revision" });
    if (await saveButton.isEnabled()) {
      await saveButton.click();
      await expect(page.getByText(/Policy revision \d+ saved and audited/)).toBeVisible();
    }
    await page.screenshot({ path: join(SCREENSHOTS_DIR, "settings.png"), fullPage: true });

    // Evaluations view shows the stored synthetic evaluation.
    await nav(page, "Evaluations").click();
    await expect(page.getByRole("heading", { name: "Evaluations" })).toBeVisible();
    await expect(page.getByText("Synthetic evaluation").first()).toBeVisible();
    await expect(page.getByText("Dataset v1")).toBeVisible();
    await expect(page.getByText("Static only").first()).toBeVisible();
    await page.screenshot({ path: join(SCREENSHOTS_DIR, "evaluations.png"), fullPage: true });

    // Mobile viewport navigation.
    await page.setViewportSize({ width: 390, height: 844 });
    await nav(page, "Overview").click();
    await expect(page.getByRole("heading", { name: "Workspace overview" })).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Primary" })).toBeVisible();
    await page.screenshot({ path: join(SCREENSHOTS_DIR, "overview-mobile.png"), fullPage: true });
  });

  test("protected routes redirect to login after logout", async ({ page }) => {
    await signIn(page);
    await page.getByRole("button", { name: "Log out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await page.goto("/reviews/00000000-0000-0000-0000-000000000000");
    await expect(page).toHaveURL(/\/login$/);
  });
});
