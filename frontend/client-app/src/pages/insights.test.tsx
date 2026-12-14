import type { ReactNode } from "react";
import { describe, it, expect, vi, beforeAll, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { WritingInsights } from "@/types";
import InsightsPage from "./insights";

const getInsights = vi.fn<(days: number) => Promise<WritingInsights>>();

vi.mock("@/lib/api", () => ({
  insightsApi: { get: (days: number) => getInsights(days) },
}));

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

const populated: WritingInsights = {
  totals: { documents: 12, words: 8431, versions: 57, avgWordsPerDoc: 702 },
  activity: [
    { date: "2026-12-12", edits: 3, created: 1 },
    { date: "2026-12-13", edits: 0, created: 0 },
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
  wordBuckets: [
    { label: "0-100", count: 0 },
    { label: "101-500", count: 0 },
    { label: "501-1000", count: 0 },
    { label: "1000+", count: 0 },
  ],
  topDocuments: [],
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <InsightsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

beforeEach(() => getInsights.mockReset());

describe("InsightsPage", () => {
  it("renders the four KPI tiles and top documents", async () => {
    getInsights.mockResolvedValue(populated);
    renderPage();

    expect(await screen.findByTestId("kpi-Documents")).toHaveTextContent("12");
    expect(screen.getByTestId("kpi-Words")).toHaveTextContent((8431).toLocaleString());
    expect(screen.getByTestId("kpi-Versions")).toHaveTextContent("57");
    expect(screen.getByTestId("kpi-Avg words / doc")).toHaveTextContent("702");
    expect(screen.getByRole("link", { name: "Q4 plan" })).toHaveAttribute("href", "/documents/doc-1");
    expect(getInsights).toHaveBeenCalledWith(30);
  });

  it("shows the empty state when the user has no documents", async () => {
    getInsights.mockResolvedValue(empty);
    renderPage();

    expect(await screen.findByTestId("insights-empty")).toBeInTheDocument();
    expect(screen.getByText("No writing insights yet")).toBeInTheDocument();
    expect(screen.queryByTestId("kpi-Documents")).not.toBeInTheDocument();
  });

  it("re-queries when the range toggle changes", async () => {
    getInsights.mockResolvedValue(populated);
    renderPage();
    await screen.findByTestId("kpi-Documents");

    fireEvent.click(screen.getByTestId("range-7"));
    await waitFor(() => expect(getInsights).toHaveBeenCalledWith(7));
    fireEvent.click(screen.getByTestId("range-90"));
    await waitFor(() => expect(getInsights).toHaveBeenCalledWith(90));
  });
});
