import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import InsightsPage from "./insights";
import { insightsApi } from "@/lib/api";
import type { WritingInsights } from "@/types";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

const fixture: WritingInsights = {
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

const emptyFixture: WritingInsights = {
  totals: { documents: 0, words: 0, versions: 0, avgWordsPerDoc: 0 },
  activity: [],
  wordBuckets: fixture.wordBuckets.map((b) => ({ ...b, count: 0 })),
  topDocuments: [],
};

beforeAll(() => {
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

afterEach(() => vi.restoreAllMocks());

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <InsightsPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Insights page", () => {
  it("renders KPI values and top documents from the insights response", async () => {
    vi.spyOn(insightsApi, "get").mockResolvedValue(fixture);
    renderPage();

    expect(screen.getByTestId("insights-loading")).toBeInTheDocument();
    expect(await screen.findByTestId("kpi-Documents")).toHaveTextContent("12");
    expect(screen.getByTestId("kpi-Words")).toHaveTextContent("8,431");
    expect(screen.getByTestId("kpi-Versions")).toHaveTextContent("57");
    expect(screen.getByTestId("kpi-Avg words/doc")).toHaveTextContent("702");

    const link = within(screen.getByTestId("top-documents")).getByRole("link", { name: "Q4 plan" });
    expect(link).toHaveAttribute("href", "/documents/doc-1");
    expect(insightsApi.get).toHaveBeenCalledWith(30);
  });

  it("renders the empty state with a create CTA when there are no documents", async () => {
    vi.spyOn(insightsApi, "get").mockResolvedValue(emptyFixture);
    renderPage();

    expect(await screen.findByTestId("insights-empty")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create a document" })).toBeInTheDocument();
    expect(screen.queryByTestId("top-documents")).not.toBeInTheDocument();
  });

  it("re-queries with days=7 when the range toggle changes", async () => {
    const get = vi.spyOn(insightsApi, "get").mockResolvedValue(fixture);
    renderPage();
    await screen.findByTestId("kpi-Documents");
    expect(screen.getByTestId("range-30")).toHaveAttribute("aria-pressed", "true");

    fireEvent.click(screen.getByTestId("range-7"));

    await waitFor(() => expect(get).toHaveBeenLastCalledWith(7));
    expect(screen.getByTestId("range-7")).toHaveAttribute("aria-pressed", "true");
    expect(get).toHaveBeenCalledTimes(2);
  });
});
