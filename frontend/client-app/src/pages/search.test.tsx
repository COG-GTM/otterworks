import type { ReactNode } from "react";
import { http, HttpResponse } from "msw";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, onTestFinished, vi } from "vitest";
import SearchPage from "./search";
import { apiClient } from "@/lib/api-client";
import { billingServer } from "../test-setup";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

const TOTAL = 21;

interface MockOptions {
  matches?: number;
  reportedTotal?: (page: number) => number;
  failPage?: number;
  holdPage?: { page: number; until: Promise<void> };
}

function mockSearch(requests: URLSearchParams[], options: MockOptions = {}) {
  const { matches = TOTAL, reportedTotal = () => matches, failPage, holdPage } = options;
  billingServer.use(
    http.get("http://localhost:3000/api/v1/search", async ({ request }) => {
      const params = new URL(request.url).searchParams;
      requests.push(params);
      const page = Number(params.get("page") ?? 1);
      const size = Number(params.get("size") ?? 20);
      if (page === holdPage?.page && params.get("type") === null) {
        await holdPage.until;
      }
      if (page === failPage) {
        return HttpResponse.json({ error: "Search failed" }, { status: 500 });
      }
      const start = (page - 1) * size;
      const results = Array.from(
        { length: Math.max(0, Math.min(size, matches - start)) },
        (_, i) => ({ id: `doc-${start + i + 1}`, type: "document", title: `Report ${start + i + 1}` })
      );
      return HttpResponse.json({
        results,
        total: reportedTotal(page),
        page,
        page_size: size,
        query: params.get("q"),
      });
    })
  );
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/search?q=report"]}>
        <SearchPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Search paging", () => {
  it("loads matches past the first page", async () => {
    const requests: URLSearchParams[] = [];
    mockSearch(requests);
    renderPage();

    expect(await screen.findByText("Report 20")).toBeInTheDocument();
    expect(screen.getByText(/21 results for/)).toBeInTheDocument();
    expect(screen.queryByText("Report 21")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Show more (20 of 21)" }));

    expect(await screen.findByText("Report 21")).toBeInTheDocument();
    expect(screen.getByText("Report 1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Show more/ })).not.toBeInTheDocument();
    expect(requests.map((p) => p.get("page"))).toEqual(["1", "2"]);
  });

  it("starts again from the first page when the type filter changes", async () => {
    const requests: URLSearchParams[] = [];
    mockSearch(requests);
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Show more (20 of 21)" }));
    expect(await screen.findByText("Report 21")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Documents" }));

    await waitFor(() => expect(requests.at(-1)?.get("type")).toBe("document"));
    expect(requests.at(-1)?.get("page")).toBe("1");
    expect(await screen.findByRole("button", { name: "Show more (20 of 21)" })).toBeInTheDocument();
    expect(screen.queryByText("Report 21")).not.toBeInTheDocument();
  });

  it("starts again from the first page when returning to an earlier type", async () => {
    const requests: URLSearchParams[] = [];
    mockSearch(requests);
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Show more (20 of 21)" }));
    expect(await screen.findByText("Report 21")).toBeInTheDocument();

    fireEvent.click(screen.getAllByRole("button")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Documents" }));
    await waitFor(() => expect(requests.at(-1)?.get("type")).toBe("document"));
    fireEvent.click(await screen.findByRole("button", { name: "All types" }));

    expect(await screen.findByRole("button", { name: "Show more (20 of 21)" })).toBeInTheDocument();
    expect(screen.queryByText("Report 21")).not.toBeInTheDocument();
    expect(requests.at(-1)?.get("type")).toBeNull();
    expect(requests.at(-1)?.get("page")).toBe("1");
  });

  it("starts again from the first page when returning while the next page is still loading", async () => {
    const requests: URLSearchParams[] = [];
    const get = vi.spyOn(apiClient, "get");
    let releasePage2 = () => {};
    const until = new Promise<void>((resolve) => {
      releasePage2 = resolve;
    });
    onTestFinished(() => {
      releasePage2();
      get.mockRestore();
    });
    mockSearch(requests, { holdPage: { page: 2, until } });
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Show more (20 of 21)" }));
    await waitFor(() => expect(requests.at(-1)?.get("page")).toBe("2"));
    const page2Signal = get.mock.calls.at(-1)?.[1]?.signal as AbortSignal;

    fireEvent.click(screen.getAllByRole("button")[0]);
    fireEvent.click(screen.getByRole("button", { name: "Documents" }));
    await waitFor(() => expect(requests.at(-1)?.get("type")).toBe("document"));
    expect(page2Signal.aborted).toBe(true);

    const requestsBeforeReturn = requests.length;
    fireEvent.click(await screen.findByRole("button", { name: "All types" }));
    await waitFor(() => expect(requests.length).toBe(requestsBeforeReturn + 1));
    expect(requests.at(-1)?.get("type")).toBeNull();
    expect(requests.at(-1)?.get("page")).toBe("1");
    releasePage2();

    expect(await screen.findByRole("button", { name: "Show more (20 of 21)" })).toBeInTheDocument();
    expect(screen.queryByText("Report 21")).not.toBeInTheDocument();
  });

  it("stops paging on a short page even when the estimated total is higher", async () => {
    const requests: URLSearchParams[] = [];
    mockSearch(requests, { reportedTotal: (page) => (page === 1 ? 45 : 41) });
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Show more (20 of 45)" }));

    expect(await screen.findByText("Report 21")).toBeInTheDocument();
    expect(screen.getByText(/41 results for/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Show more/ })).not.toBeInTheDocument();
    expect(requests.map((p) => p.get("page"))).toEqual(["1", "2"]);
  });

  it("tells the user when the next page fails to load", async () => {
    const requests: URLSearchParams[] = [];
    mockSearch(requests, { failPage: 2 });
    renderPage();

    fireEvent.click(await screen.findByRole("button", { name: "Show more (20 of 21)" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Couldn’t load more results");
    expect(screen.getByText("Report 20")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show more (20 of 21)" })).toBeEnabled();
  });
});
