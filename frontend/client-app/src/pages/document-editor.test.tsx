import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { type ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { apiClient } from "@/lib/api-client";
import { billingServer } from "@/test-setup";
import DocumentEditorPage from "./document-editor";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => children,
}));

vi.mock("@/components/editor/collaborative-editor", () => ({
  CollaborativeEditor: () => null,
}));

it("sends a document DELETE only after confirmation", async () => {
  const id = "document-1";
  const url = `http://localhost:3000/api/v1/documents/${id}`;
  const deleteRequest = vi.fn(() => new HttpResponse(null, { status: 204 }));
  billingServer.use(
    http.get(url, () =>
      HttpResponse.json({
        id,
        title: "Draft",
        updatedAt: "2026-01-01T00:00:00Z",
        wordCount: 0,
      }),
    ),
    http.delete(url, deleteRequest),
  );
  const sendDelete = vi.spyOn(apiClient, "delete");
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  try {
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[`/documents/${id}`]}>
          <Routes>
            <Route path="/documents/:id" element={<DocumentEditorPage />} />
            <Route path="/documents" element={<h1>Documents</h1>} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const trash = await screen.findByRole("button", { name: "Delete document" });
    fireEvent.click(trash);
    const dialog = screen.getByRole("dialog", { name: "Delete document" });
    expect(sendDelete).not.toHaveBeenCalled();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(sendDelete).not.toHaveBeenCalled();

    fireEvent.click(trash);
    fireEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Confirm" }),
    );
    expect(await screen.findByRole("heading", { name: "Documents" })).toBeVisible();
    expect(sendDelete).toHaveBeenCalledTimes(1);
    expect(deleteRequest).toHaveBeenCalledTimes(1);
  } finally {
    sendDelete.mockRestore();
  }
});
