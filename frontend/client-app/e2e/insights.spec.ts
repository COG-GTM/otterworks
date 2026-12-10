import { test, expect, type Page } from "@playwright/test";

// PAR-54 writing insights. The network is stubbed with page.route so this spec
// doesn't depend on the backend (auth profile + insights endpoint).
const insights = (days: number) => ({
  totals: { documents: 12, words: 8431, versions: 57, avgWordsPerDoc: 702 },
  activity: Array.from({ length: days }, (_, i) => ({
    date: new Date(Date.UTC(2026, 11, 10 - (days - 1 - i))).toISOString().slice(0, 10),
    edits: i % 4,
    created: i % 7 === 0 ? 1 : 0,
  })),
  wordBuckets: [
    { label: "0-100", count: 2 },
    { label: "101-500", count: 5 },
    { label: "501-1000", count: 3 },
    { label: "1000+", count: 2 },
  ],
  topDocuments: [
    { id: "doc-q4", title: "Q4 plan", versions: 9, wordCount: 1204, updatedAt: "2026-12-09T10:00:00Z" },
    { id: "doc-retro", title: "Retro notes", versions: 4, wordCount: 410, updatedAt: "2026-12-08T10:00:00Z" },
  ],
});

async function stubBackend(page: Page, body: (days: number) => unknown, requested: number[] = []) {
  await page.route("**/api/v1/**", (route) => route.fulfill({ json: {} }));
  await page.route("**/api/v1/auth/profile", (route) =>
    route.fulfill({ json: { id: "u-1", email: "e2e@otterworks.test", display_name: "E2E User" } })
  );
  await page.route("**/api/v1/documents/insights**", (route) => {
    const days = Number(new URL(route.request().url()).searchParams.get("days"));
    requested.push(days);
    return route.fulfill({ json: body(days) });
  });
  await page.addInitScript(() => localStorage.setItem("otter_access_token", "e2e-token"));
}

test.describe("Writing insights", () => {
  test("renders KPIs, charts and top documents; range toggle re-queries", async ({ page }) => {
    const requested: number[] = [];
    await stubBackend(page, insights, requested);
    await page.goto("/insights");

    await expect(page.getByRole("heading", { name: "Insights" })).toBeVisible();
    await expect(page.getByTestId("kpi-Documents")).toContainText("12");
    await expect(page.getByTestId("kpi-Words")).toContainText("8,431");
    await expect(page.getByTestId("kpi-Versions")).toContainText("57");
    await expect(page.getByTestId("kpi-Avg words/doc")).toContainText("702");
    await expect(page.getByTestId("activity-chart").locator(".recharts-area").first()).toBeVisible();
    await expect(page.getByTestId("word-buckets-chart").locator(".recharts-bar-rectangle")).toHaveCount(4);
    expect(requested).toContain(30);

    await page.getByTestId("range-7").click();
    await expect.poll(() => requested.at(-1)).toBe(7);
    await page.getByTestId("range-90").click();
    await expect.poll(() => requested.at(-1)).toBe(90);

    await page.getByRole("link", { name: "Q4 plan" }).click();
    await expect(page).toHaveURL(/\/documents\/doc-q4$/);
  });

  test("shows empty state with create CTA when the user has no documents", async ({ page }) => {
    await stubBackend(page, () => ({
      totals: { documents: 0, words: 0, versions: 0, avgWordsPerDoc: 0 },
      activity: [],
      wordBuckets: [],
      topDocuments: [],
    }));
    await page.goto("/insights");
    await expect(page.getByTestId("insights-empty")).toBeVisible();
    await expect(page.getByRole("button", { name: "Create a document" })).toBeVisible();
  });

  test("sidebar links to insights", async ({ page }) => {
    await stubBackend(page, insights);
    await page.goto("/dashboard");
    await page.getByRole("link", { name: "Insights" }).click();
    await expect(page).toHaveURL(/\/insights$/);
    await expect(page.getByRole("heading", { name: "Insights" })).toBeVisible();
  });
});
