import { test, expect, type Page } from "@playwright/test";

// PAR-54 Writing Insights. Run with VITE_INSIGHTS_MOCK=false while the runtime mock
// exists. The API is route-intercepted so this spec runs
// without a backend; the signed-in state is seeded the same way the app
// stores it (otter_access_token in localStorage + /auth/profile).
const TOKEN = "e2e.insights.token";

function insightsBody(days: number, documents = 12) {
  const activity = Array.from({ length: days }, (_, i) => {
    const d = new Date();
    d.setUTCDate(d.getUTCDate() - (days - 1 - i));
    return { date: d.toISOString().slice(0, 10), edits: i % 4, created: i % 7 === 0 ? 1 : 0 };
  });
  return {
    totals: { documents, words: documents ? 8431 : 0, versions: documents ? 57 : 0, avgWordsPerDoc: documents ? 702 : 0 },
    activity,
    wordBuckets: [
      { label: "0-100", count: documents ? 2 : 0 },
      { label: "101-500", count: documents ? 5 : 0 },
      { label: "501-1000", count: documents ? 3 : 0 },
      { label: "1000+", count: documents ? 2 : 0 },
    ],
    topDocuments: documents
      ? [{ id: "doc-q4", title: "Q4 plan", versions: 9, wordCount: 1204, updatedAt: "2026-12-09T10:00:00Z" }]
      : [],
  };
}

async function signInWithStubbedApi(page: Page, documents = 12) {
  const requestedDays: number[] = [];
  await page.route("**/api/v1/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/v1/auth/profile", (route) =>
    route.fulfill({ json: { id: "u-e2e", email: "e2e@otterworks.test", display_name: "E2E Otter" } }),
  );
  await page.route("**/api/v1/documents/insights**", (route) => {
    const days = Number(new URL(route.request().url()).searchParams.get("days") ?? 30);
    requestedDays.push(days);
    return route.fulfill({ json: insightsBody(days, documents) });
  });
  await page.addInitScript((token) => localStorage.setItem("otter_access_token", token), TOKEN);
  return requestedDays;
}

test.describe("Writing Insights", () => {
  test("renders KPIs, charts and top documents; range toggle re-queries", async ({ page }) => {
    const requestedDays = await signInWithStubbedApi(page);
    await page.goto("/insights");

    await expect(page.getByRole("heading", { name: "Writing Insights" })).toBeVisible();
    await expect(page.getByTestId("kpi-Documents")).toContainText("12");
    await expect(page.getByTestId("kpi-Words")).toContainText("8,431");
    await expect(page.getByTestId("kpi-Versions")).toContainText("57");
    await expect(page.getByTestId("kpi-Avg words / doc")).toContainText("702");
    await expect(page.getByTestId("activity-chart").locator(".recharts-surface").first()).toBeVisible();
    await expect(page.getByTestId("word-buckets-chart").locator(".recharts-surface").first()).toBeVisible();
    await expect(page.getByRole("link", { name: "Q4 plan" })).toHaveAttribute("href", "/documents/doc-q4");

    await page.getByTestId("range-7").click();
    await expect(page.getByTestId("range-7")).toHaveAttribute("aria-pressed", "true");
    await page.getByTestId("range-90").click();
    await expect.poll(() => requestedDays).toEqual(expect.arrayContaining([30, 7, 90]));
  });

  test("shows the empty state for a user with no documents", async ({ page }) => {
    await signInWithStubbedApi(page, 0);
    await page.goto("/insights");
    await expect(page.getByTestId("insights-empty")).toBeVisible();
    await expect(page.getByText("No writing insights yet")).toBeVisible();
  });

  test("sidebar links to Insights", async ({ page }) => {
    await signInWithStubbedApi(page);
    await page.goto("/insights");
    await page.getByRole("link", { name: "Margins" }).click();
    await expect(page).toHaveURL(/\/margins$/);
    await page.getByRole("link", { name: "Insights" }).click();
    await expect(page).toHaveURL(/\/insights$/);
    await expect(page.getByRole("heading", { name: "Writing Insights" })).toBeVisible();
  });
});
