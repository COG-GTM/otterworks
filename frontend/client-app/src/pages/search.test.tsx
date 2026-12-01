import { notifyManager, onlineManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { billingServer } from "@/test-setup";
import SearchPage from "./search";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

const searchUrl = "http://localhost:3000/api/v1/search";

function renderSearch() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/search?q=quarterly"]}>
        <SearchPage />
      </MemoryRouter>
    </QueryClientProvider>
  );

  return queryClient;
}

describe("SearchPage", () => {
  it("shows a retryable error instead of no results when the request fails", async () => {
    const queries: (string | null)[] = [];
    billingServer.use(
      http.get(searchUrl, ({ request }) => {
        queries.push(new URL(request.url).searchParams.get("q"));
        if (queries.length === 1) {
          return HttpResponse.json({ message: "Unavailable" }, { status: 503 });
        }
        return HttpResponse.json({
          results: [{ id: "report", type: "file", title: "Quarterly report" }],
          total: 1,
        });
      })
    );

    renderSearch();

    expect(await screen.findByRole("alert")).toHaveTextContent("Search failed");
    expect(screen.queryByText("No results found")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("link", { name: /Quarterly report/ })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(queries).toEqual(["quarterly", "quarterly"]);
  });

  it("shows no results for a successful empty response", async () => {
    billingServer.use(
      http.get(searchUrl, () => HttpResponse.json({ results: [], total: 0 }))
    );

    renderSearch();

    expect(await screen.findByText("No results found")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("keeps showing loading when Retry is paused offline", async () => {
    let recovered = false;
    billingServer.use(
      http.get(searchUrl, () =>
        recovered
          ? HttpResponse.json({ results: [], total: 0 })
          : HttpResponse.json({ message: "Unavailable" }, { status: 503 })
      )
    );

    renderSearch();
    const retry = await screen.findByRole("button", { name: "Retry" });

    onlineManager.setOnline(false);
    try {
      fireEvent.click(retry);
      expect(await screen.findByRole("status", { name: "Loading" })).toBeInTheDocument();
      expect(screen.queryByText("No results found")).not.toBeInTheDocument();
      recovered = true;
    } finally {
      onlineManager.setOnline(true);
    }

    expect(await screen.findByText("No results found")).toBeInTheDocument();
  });

  it("keeps cached results visible when a background refresh fails", async () => {
    billingServer.use(
      http.get(searchUrl, () =>
        HttpResponse.json({
          results: [{ id: "report", type: "file", title: "Quarterly report" }],
          total: 1,
        })
      )
    );

    const queryClient = renderSearch();
    expect(await screen.findByRole("link", { name: /Quarterly report/ })).toBeInTheDocument();

    billingServer.use(
      http.get(searchUrl, () =>
        HttpResponse.json({ message: "Unavailable" }, { status: 503 })
      )
    );
    await act(async () => {
      await queryClient.refetchQueries({ queryKey: ["search"] });
      await new Promise<void>((resolve) => notifyManager.schedule(resolve));
    });

    expect(queryClient.getQueryState(["search", "quarterly", "all"])?.status).toBe("error");
    expect(screen.getByRole("link", { name: /Quarterly report/ })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});
