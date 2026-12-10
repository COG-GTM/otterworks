import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { WritingInsights } from "@/types";
import { useAuthStore } from "@/stores/auth-store";
import InsightsPage from "./insights";

const { getInsights } = vi.hoisted(() => ({ getInsights: vi.fn() }));

vi.mock("@/lib/api", () => ({ insightsApi: { get: getInsights } }));
vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));
vi.mock("recharts", async (importOriginal) => {
  const actual = await importOriginal<typeof import("recharts")>();
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: ReactNode }) => (
      <div style={{ width: 800, height: 260 }}>{children}</div>
    ),
  };
});

const populated: WritingInsights = {
  totals: { documents: 12, words: 8431, versions: 57, avgWordsPerDoc: 702 },
  activity: [
    { date: "2026-12-08", edits: 3, created: 1 },
    { date: "2026-12-09", edits: 0, created: 0 },
  ],
  wordBuckets: [
    { label: "0-100", count: 2 },
    { label: "101-500", count: 5 },
    { label: "501-1000", count: 3 },
    { label: "1000+", count: 2 },
  ],
  topDocuments: [
    { id: "doc-1", title: "Q4 plan", versions: 9, wordCount: 1204, updatedAt: "2026-12-09T10:00:00Z" },
  ],
};

const empty: WritingInsights = {
  totals: { documents: 0, words: 0, versions: 0, avgWordsPerDoc: 0 },
  activity: [],
  wordBuckets: populated.wordBuckets.map((b) => ({ ...b, count: 0 })),
  topDocuments: [],
};

function renderPage() {
  useAuthStore.setState({ user: { id: "user-1", email: "u@example.com", displayName: "U" } });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <InsightsPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Writing Insights page", () => {
  beforeEach(() => getInsights.mockReset());

  it("renders KPI tiles and the top-documents table", async () => {
    getInsights.mockResolvedValue(populated);
    renderPage();
    expect(screen.getByTestId("insights-loading")).toBeInTheDocument();

    expect(await screen.findByTestId("kpi-Documents")).toHaveTextContent("12");
    expect(screen.getByTestId("kpi-Words")).toHaveTextContent("8,431");
    expect(screen.getByTestId("kpi-Versions")).toHaveTextContent("57");
    expect(screen.getByTestId("kpi-Avg words / doc")).toHaveTextContent("702");
    expect(screen.getByTestId("activity-chart")).toBeInTheDocument();
    expect(screen.getByTestId("word-buckets-chart")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Q4 plan" })).toHaveAttribute("href", "/documents/doc-1");
    expect(getInsights).toHaveBeenCalledWith(30);
  });

  it("re-queries with the selected range", async () => {
    getInsights.mockResolvedValue(populated);
    renderPage();
    await screen.findByTestId("kpi-Documents");

    fireEvent.click(screen.getByRole("button", { name: "7d" }));
    await waitFor(() => expect(getInsights).toHaveBeenCalledWith(7));
    fireEvent.click(screen.getByRole("button", { name: "90d" }));
    await waitFor(() => expect(getInsights).toHaveBeenCalledWith(90));
    expect(screen.getByRole("button", { name: "90d" })).toHaveAttribute("aria-pressed", "true");
  });

  it("shows the empty state when the user has no documents", async () => {
    getInsights.mockResolvedValue(empty);
    renderPage();
    expect(await screen.findByTestId("insights-empty")).toHaveTextContent("No writing activity yet");
    expect(screen.queryByTestId("kpi-Documents")).not.toBeInTheDocument();
  });

  it("shows a retryable error state", async () => {
    getInsights.mockRejectedValueOnce(new Error("boom")).mockResolvedValue(populated);
    renderPage();
    expect(await screen.findByTestId("insights-error")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByTestId("kpi-Documents")).toBeInTheDocument();
  });
});
