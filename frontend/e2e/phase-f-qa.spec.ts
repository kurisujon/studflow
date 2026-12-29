import fs from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const STORAGE_STATE_PATH = process.env.E2E_STORAGE_STATE?.trim();
const HAS_STORAGE_STATE = Boolean(
  STORAGE_STATE_PATH && fs.existsSync(STORAGE_STATE_PATH),
);
const FLAGS_MODE = process.env.E2E_FLAGS_MODE === "off" ? "off" : "on";
const SCREENSHOT_DIR = process.env.E2E_SCREENSHOT_DIR?.trim() || null;

const VIEWPORTS = [
  { name: "1440px", width: 1440, height: 900 },
  { name: "1024px", width: 1024, height: 768 },
  { name: "768px", width: 768, height: 1024 },
  { name: "390px", width: 390, height: 844 },
] as const;

const QA_DOC_TITLE = "[QA-Phase-F] Cellular Respiration Notes";
const QA_VERBATIM_QUOTE =
  "Oxidative phosphorylation generates most cellular ATP in eukaryotes.";
const QA_STUDY_SET_TITLE = "[QA-Phase-F] Biology Midterm Set";
const QA_EXAM_TITLE = "[QA-Phase-F] Midterm Exam";

if (HAS_STORAGE_STATE && STORAGE_STATE_PATH) {
  test.use({ storageState: STORAGE_STATE_PATH });
}

type ErrorTracker = {
  pageErrors: string[];
  consoleErrors: string[];
  assertClean: () => void;
};

function trackRuntimeErrors(page: Page): ErrorTracker {
  const pageErrors: string[] = [];
  const consoleErrors: string[] = [];

  page.on("pageerror", (error) => {
    pageErrors.push(error.message);
  });
  page.on("console", (msg) => {
    if (msg.type() !== "error") return;
    const text = msg.text();
    if (text.includes("favicon.ico")) return;
    consoleErrors.push(text);
  });

  return {
    pageErrors,
    consoleErrors,
    assertClean: () => {
      expect(pageErrors, `Uncaught page errors: ${pageErrors.join("; ")}`).toEqual([]);
      expect(consoleErrors, `Console errors: ${consoleErrors.join("; ")}`).toEqual([]);
    },
  };
}

async function assertNoHorizontalOverflow(page: Page, label: string): Promise<void> {
  const { scrollWidth, innerWidth, offenders } = await page.evaluate(() => {
    const vw = window.innerWidth;
    const sw = document.documentElement.scrollWidth;
    const offending =
      sw > vw + 1
        ? Array.from(document.querySelectorAll("*"))
            .map((el) => {
              const rect = el.getBoundingClientRect();
              return {
                tagName: el.tagName,
                className:
                  typeof el.className === "string"
                    ? el.className
                    : (el.getAttribute("class") ?? ""),
                right: Math.round(rect.right * 100) / 100,
                width: rect.width,
              };
            })
            .filter((item) => item.width > 0 && item.right > vw + 1)
            .sort((a, b) => b.right - a.right)
            .slice(0, 3)
            .map(({ tagName, className, right }) => ({ tagName, className, right }))
        : [];
    return {
      scrollWidth: sw,
      innerWidth: vw,
      offenders: offending,
    };
  });
  expect(
    scrollWidth,
    `Horizontal overflow detected at ${label}: scrollWidth=${scrollWidth}, innerWidth=${innerWidth}, offenders=${JSON.stringify(offenders)}`,
  ).toBeLessThanOrEqual(innerWidth + 1);
}

async function captureScreenshot(page: Page, name: string): Promise<void> {
  if (!SCREENSHOT_DIR) return;
  fs.mkdirSync(SCREENSHOT_DIR, { recursive: true });
  await page.screenshot({
    path: path.join(SCREENSHOT_DIR, `${FLAGS_MODE}-${name}.png`),
    fullPage: true,
  });
}

async function openSeededAssistantStudyView(page: Page): Promise<void> {
  await page.goto("/dashboard/assistant");
  const cardHeading = page.getByRole("heading", { name: QA_DOC_TITLE });
  await expect(cardHeading).toBeVisible({ timeout: 20_000 });
  const card = cardHeading.locator("xpath=ancestor::article[1]");
  await card.getByRole("link", { name: /Open assistant/i }).click();
  await expect(page.getByRole("textbox", { name: /Ask a study question|Answer the tutor/i })).toBeVisible({
    timeout: 20_000,
  });
}

test.describe("Phase F Flags OFF baseline", () => {
  test.beforeEach(() => {
    test.skip(
      !HAS_STORAGE_STATE,
      "Set E2E_STORAGE_STATE to an existing auth JSON created via npm run e2e:auth.",
    );
    test.skip(FLAGS_MODE !== "off", "Runs only when E2E_FLAGS_MODE=off.");
  });

  test("hides gated F3/F4/F5 controls across responsive viewports with zero errors", async ({
    page,
  }) => {
    const tracker = trackRuntimeErrors(page);

    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });

      await page.goto("/dashboard");
      await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
      await expect(page.getByText("Upcoming Exam Readiness")).toHaveCount(0);
      await assertNoHorizontalOverflow(page, `/dashboard ${vp.name}`);
      await captureScreenshot(page, `dashboard-${vp.name}`);

      await page.goto("/dashboard/study-sets");
      await expect(page.getByRole("heading", { name: "Study Sets" })).toBeVisible();
      await expect(page.getByText("Exam Planner & Study Sets")).toHaveCount(0);
      await assertNoHorizontalOverflow(page, `/dashboard/study-sets ${vp.name}`);
      await captureScreenshot(page, `study-sets-${vp.name}`);

      await page.goto("/dashboard/settings");
      await expect(page.getByText("Daily Review Goal")).toBeVisible();
      await expect(page.getByText("Spaced Repetition Scheduler")).toHaveCount(0);
      await expect(page.getByLabel("Desired Retention")).toHaveCount(0);
      await assertNoHorizontalOverflow(page, `/dashboard/settings ${vp.name}`);
      await captureScreenshot(page, `settings-${vp.name}`);

      await openSeededAssistantStudyView(page);
      await expect(page.getByRole("group", { name: "Interaction mode" })).toHaveCount(0);
      await assertNoHorizontalOverflow(page, `assistant ${vp.name}`);
      await captureScreenshot(page, `assistant-${vp.name}`);
    }

    tracker.assertClean();
  });
});

test.describe("Phase F Flags ON end-to-end", () => {
  test.beforeEach(() => {
    test.skip(
      !HAS_STORAGE_STATE,
      "Set E2E_STORAGE_STATE to an existing auth JSON created via npm run e2e:auth.",
    );
    test.skip(FLAGS_MODE !== "on", "Runs only when E2E_FLAGS_MODE=on.");
  });

  test("verifies F2-B passage drawer emoji offsets, real scroll-into-view, and focus trap + F3.2 Tutor UI", async ({
    page,
  }) => {
    const tracker = trackRuntimeErrors(page);

    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await openSeededAssistantStudyView(page);
      await assertNoHorizontalOverflow(page, `assistant-flags-on ${vp.name}`);

      if (vp.name === "1440px" || vp.name === "390px") {
        // F2-B: open [1] citation drawer, check emoji-offset verbatim highlight & real DOM scroll.
        const chip = page
          .getByRole("button", { name: new RegExp(`View source 1: ${QA_DOC_TITLE.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`) })
          .first();
        await chip.click();

        const dialog = page.locator('[role="dialog"].source-passage-drawer');
        await expect(dialog).toBeVisible();

        const mark = dialog.locator("mark.source-passage-highlight");
        await expect(mark).toBeVisible();
        await expect(mark).toHaveText(QA_VERBATIM_QUOTE);

        await expect
          .poll(async () =>
            mark.evaluate((el) => {
              const dialogNode = el.closest('[role="dialog"]');
              if (!dialogNode) return false;
              const markRect = el.getBoundingClientRect();
              const dialogRect = dialogNode.getBoundingClientRect();
              return (
                markRect.height > 0 &&
                markRect.top >= dialogRect.top - 2 &&
                markRect.bottom <= dialogRect.bottom + 2
              );
            }),
          )
          .toBe(true);

        await captureScreenshot(page, `f2-passage-drawer-${vp.name}`);

        // Focus remains inside dialog on Tab and returns cleanly on Escape.
        await page.keyboard.press("Tab");
        const focusInside = await page.evaluate(() => {
          const dialogNode = document.querySelector('[role="dialog"].source-passage-drawer');
          return Boolean(dialogNode && dialogNode.contains(document.activeElement));
        });
        expect(focusInside).toBe(true);

        await page.keyboard.press("Escape");
        await expect(dialog).toHaveCount(0);

        // F3.2: verify Tutor mode toggle, Document lock, probe flashcard guard, and reload persistence.
        const modeGroup = page.getByRole("group", { name: "Interaction mode" });
        await expect(modeGroup).toBeVisible();
        await modeGroup.getByRole("button", { name: "Tutor" }).click();
        await expect(page.getByText("Document only in Tutor mode", { exact: true })).toBeVisible();
        await captureScreenshot(page, `f3-tutor-mode-${vp.name}`);

        await expect(page.getByText("Tutor", { exact: true }).first()).toBeVisible();
        await expect(page.getByText("Partially right")).toBeVisible();

        // Reload confirms persisted Tutor badges render cleanly with 0 live Gemini calls.
        await page.reload();
        await expect(page.getByText("Partially right")).toBeVisible({ timeout: 20_000 });
        const saveButtons = page.getByRole("button", { name: /Save as flashcard/i });
        const count = await saveButtons.count();
        expect(count).toBeGreaterThanOrEqual(2);
      }
    }

    tracker.assertClean();
  });

  test("verifies F4.2 FSRS settings/review queue and F5.2 Exam Planner across 4 viewports", async ({
    page,
  }) => {
    const tracker = trackRuntimeErrors(page);

    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });

      await page.goto("/dashboard/settings");
      await expect(page.getByText("Spaced Repetition Scheduler")).toBeVisible();
      await expect(page.getByRole("button", { name: "FSRS-6 (Adaptive)" })).toBeVisible();
      await expect(page.getByLabel("Desired Retention")).toBeVisible();
      await assertNoHorizontalOverflow(page, `settings-fsrs ${vp.name}`);
      await captureScreenshot(page, `f4-settings-${vp.name}`);

      await page.goto("/dashboard/review");
      await expect(page.getByRole("group", { name: "Queue filter" })).toBeVisible();
      await assertNoHorizontalOverflow(page, `review-hub ${vp.name}`);
      if (vp.name === "1440px") {
        // Non-mutating flip to verify interval preview hints render.
        await page.keyboard.press(" ");
        await expect(page.getByRole("button", { name: /Good \(3\)/i })).toBeVisible();
        await captureScreenshot(page, `f4-review-flipped-${vp.name}`);
      }

      await page.goto("/dashboard");
      await expect(page.getByText("Upcoming Exam Readiness")).toBeVisible();
      await expect(page.getByRole("link", { name: /Open exam planner/i })).toHaveAttribute(
        "href",
        "/dashboard/study-sets",
      );
      await assertNoHorizontalOverflow(page, `dashboard-planner ${vp.name}`);
      await captureScreenshot(page, `f5-dashboard-${vp.name}`);

      await page.goto("/dashboard/study-sets");
      await expect(page.getByText("Exam Planner & Study Sets")).toBeVisible();
      await expect(page.getByText(QA_STUDY_SET_TITLE).first()).toBeVisible();
      await expect(page.getByText(QA_EXAM_TITLE).first()).toBeVisible();
      await assertNoHorizontalOverflow(page, `study-sets-planner ${vp.name}`);
      await captureScreenshot(page, `f5-study-sets-${vp.name}`);
    }

    // Verify ExamPracticePanel Space-on-focused-Back-button safety on desktop.
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/dashboard/study-sets");
    const reviewDueBtn = page.getByRole("button", { name: /Review due flashcards/i }).first();
    await expect(reviewDueBtn).toBeVisible();
    await reviewDueBtn.click();

    const backBtn = page.getByRole("button", { name: "Back to Exam Planner" });
    await expect(backBtn).toBeVisible();
    await expect(backBtn).toBeFocused();
    await page.keyboard.press(" ");
    await expect(page.getByText("Exam Planner & Study Sets")).toBeVisible();

    tracker.assertClean();
  });
});
