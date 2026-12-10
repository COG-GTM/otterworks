import { test, expect, type Page } from "@playwright/test";
import { registerUser, expectDashboard } from "./fixtures/test-helpers";

// PAR-54 Writing Insights dashboard. A freshly registered user goes through the
// real gateway JWT flow; the insights endpoint itself is route-mocked so the
// assertions are deterministic.
function insightsFor(days: number, documents = 12) {
  const today = new Date();
  return {
    totals: { documents, words: documents ? 8431 : 0, versions: documents ? 57 : 0, avgWordsPerDoc: documents ? 702 : 0 },
    activity: Array.from({ length: days }, (_, i) => {
      const d = new Date(today);
      d.setUTCDate(d.getUTCDate() - (days - 1 - i));
      return { date: d.toISOString().slice(0, 10), edits: documents ? i % 4 : 0, created: 0 };
    }),
    wordBuckets: [
      { label: "0-100", count: documents ? 2 : 0 },
      { label: "101-500", count: documents ? 5 : 0 },
      { label: "501-1000", count: documents ? 3 : 0 },
      { label: "1000+", count: documents ? 2 : 0 },
    ],
    topDocuments: documents
      ? [{ id: "11111111-2222-4333-8444-555555555555", title: "Q4 plan", versions: 9, wordCount: 1204, updatedAt: today.toISOString() }]
      : [],
  };
}

async function mockInsights(page: Page, documents = 12) {
  const requestedDays: number[] = [];
  await page.route("**/api/v1/documents/insights**", (route) => {
    const days = Number(new URL(route.request().url()).searchParams.get("days") ?? 30);
    requestedDays.push(days);
    return route.fulfill({ json: insightsFor(days, documents) });
  });
  return requestedDays;
}

test.describe("Writing Insights dashboard", () => {
  test.beforeEach(async ({ page }) => {
    await registerUser(page);
    await expectDashboard(page);
  });

  test("renders KPI tiles, charts and top documents", async ({ page }) => {
    const requestedDays = await mockInsights(page);
    await page.goto("/insights");
    await expect(page.getByRole("heading", { name: "Writing Insights" })).toBeVisible();

    await expect(page.getByTestId("kpi-Documents")).toContainText("12", { timeout: 15_000 });
    await expect(page.getByTestId("kpi-Words")).toContainText("8,431");
    await expect(page.getByTestId("kpi-Versions")).toContainText("57");
    await expect(page.getByTestId("kpi-Avg words / doc")).toContainText("702");
    await expect(page.getByTestId("activity-chart").locator(".recharts-area")).toHaveCount(2);
    await expect(page.getByTestId("word-buckets-chart").locator(".recharts-bar-rectangle")).toHaveCount(4);

    const link = page.getByTestId("top-documents").getByRole("link", { name: "Q4 plan" });
    await expect(link).toHaveAttribute("href", "/documents/11111111-2222-4333-8444-555555555555");
    expect(requestedDays).toEqual([30]);
  });

  test("range toggle re-queries with the selected days", async ({ page }) => {
    const requestedDays = await mockInsights(page);
    await page.goto("/insights");
    await expect(page.getByTestId("kpi-Documents")).toBeVisible({ timeout: 15_000 });

    await page.getByRole("button", { name: "7d" }).click();
    await expect(page.getByRole("button", { name: "7d" })).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("button", { name: "90d" }).click();
    await expect(page.getByText("activity covers the last 90 days")).toBeVisible();
    await expect.poll(() => requestedDays).toEqual([30, 7, 90]);
  });

  test("shows the empty state for a user with no documents", async ({ page }) => {
    await mockInsights(page, 0);
    await page.goto("/insights");
    await expect(page.getByTestId("insights-empty")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByText("No writing activity yet")).toBeVisible();
  });

  test("sidebar navigation reaches the page", async ({ page }) => {
    await mockInsights(page);
    await page.goto("/dashboard");
    await page.getByRole("link", { name: "Insights" }).click();
    await expect(page).toHaveURL(/\/insights$/);
    await expect(page.getByRole("heading", { name: "Writing Insights" })).toBeVisible();
  });
});
