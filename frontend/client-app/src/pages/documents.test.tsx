import { http, HttpResponse } from "msw";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import DocumentsPage from "./documents";
import { billingServer } from "../test-setup";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

const DOCUMENTS_URL = "http://localhost:3000/api/v1/documents";

const ALL_DOCUMENTS = [
  { id: "1", title: "Quarterly Report", content: "", owner_id: "u1", updated_at: "2026-01-01T00:00:00Z" },
  { id: "2", title: "Letter to O'Brien", content: "", owner_id: "u1", updated_at: "2026-01-01T00:00:00Z" },
];

function listResponse(items: typeof ALL_DOCUMENTS) {
  return HttpResponse.json({ items, total: items.length, page: 1, size: 50, pages: 1 });
}

function mockDocumentsApi() {
  const titles: (string | null)[] = [];
  billingServer.use(
    http.get(DOCUMENTS_URL, ({ request }) => {
      const title = new URL(request.url).searchParams.get("title");
      titles.push(title);
      if (title === null) return listResponse(ALL_DOCUMENTS);
      return listResponse(
        ALL_DOCUMENTS.filter((doc) => doc.title.toLowerCase().includes(title.toLowerCase()))
      );
    })
  );
  return titles;
}

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <DocumentsPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

function search(value: string) {
  fireEvent.change(screen.getByPlaceholderText("Filter documents..."), {
    target: { value },
  });
}

describe("Documents page search", () => {
  it("lists documents without a title filter when the search box is empty", async () => {
    const titles = mockDocumentsApi();
    renderPage();

    expect(await screen.findByText("Quarterly Report")).toBeInTheDocument();
    expect(screen.getByText("Letter to O'Brien")).toBeInTheDocument();
    expect(titles).toEqual([null]);
  });

  it("sends the search term to the server-side title filter", async () => {
    const titles = mockDocumentsApi();
    renderPage();
    await screen.findByText("Quarterly Report");

    search("O'Brien");

    await waitFor(() => expect(screen.queryByText("Quarterly Report")).not.toBeInTheDocument());
    expect(screen.getByText("Letter to O'Brien")).toBeInTheDocument();
    expect(titles).toEqual([null, "O'Brien"]);
  });

  it("debounces typing into a single request", async () => {
    const titles = mockDocumentsApi();
    renderPage();
    await screen.findByText("Quarterly Report");

    search("q");
    search("qu");
    search("quarterly");

    await waitFor(() => expect(screen.queryByText("Letter to O'Brien")).not.toBeInTheDocument());
    expect(titles).toEqual([null, "quarterly"]);
  });

  it("shows the no-match empty state and restores the full list when cleared", async () => {
    mockDocumentsApi();
    renderPage();
    await screen.findByText("Quarterly Report");

    search("nothing like this");
    expect(await screen.findByText("No matching documents")).toBeInTheDocument();
    expect(screen.getByText("Try a different search term")).toBeInTheDocument();

    search("");
    expect(await screen.findByText("Quarterly Report")).toBeInTheDocument();
    expect(screen.getByText("Letter to O'Brien")).toBeInTheDocument();
  });
});
