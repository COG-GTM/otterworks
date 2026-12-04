import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import DocumentEditorPage from "./document-editor";
import { documentsApi } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  documentsApi: {
    get: vi.fn(),
    update: vi.fn(),
    delete: vi.fn(),
    share: vi.fn(),
  },
}));

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("@/components/editor/collaborative-editor", () => ({
  CollaborativeEditor: () => <div data-testid="editor" />,
}));

const doc = {
  id: "doc-1",
  title: "Quarterly Plan",
  content: "<p>hello</p>",
  ownerId: "user-1",
  collaborators: [],
  createdAt: "2026-01-01T00:00:00Z",
  updatedAt: "2026-01-01T00:00:00Z",
  wordCount: 1,
};

function GoToOtherDocument() {
  const navigate = useNavigate();
  return (
    <>
      <button onClick={() => navigate("/documents/doc-2")}>Go to doc-2</button>
      <button onClick={() => navigate(-1)}>Go back</button>
    </>
  );
}

function renderPage() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/documents/doc-1"]}>
        <Routes>
          <Route
            path="/documents/:id"
            element={
              <>
                <GoToOtherDocument />
                <DocumentEditorPage />
              </>
            }
          />
          <Route path="/documents" element={<div>Documents list</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Document editor delete", () => {
  beforeEach(() => {
    vi.mocked(documentsApi.get)
      .mockReset()
      .mockImplementation(async (id: string) =>
        (id === "doc-2" ? { ...doc, id: "doc-2", title: "Other Doc" } : doc) as never
      );
    vi.mocked(documentsApi.delete).mockReset().mockResolvedValue(undefined);
  });

  it("asks for confirmation before deleting and deletes after confirming", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Delete document" }));

    const dialog = screen.getByRole("dialog");
    expect(dialog).toHaveTextContent("Quarterly Plan");
    expect(documentsApi.delete).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));

    await waitFor(() => expect(documentsApi.delete).toHaveBeenCalledTimes(1));
    expect(vi.mocked(documentsApi.delete).mock.calls[0][0]).toBe("doc-1");
    expect(await screen.findByText("Documents list")).toBeInTheDocument();
  });

  it("does not delete when the dialog is cancelled", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Delete document" }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(documentsApi.delete).not.toHaveBeenCalled();
  });

  it("does not delete when the dialog is dismissed with Escape", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Delete document" }));
    fireEvent.keyDown(document, { key: "Escape" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(documentsApi.delete).not.toHaveBeenCalled();
  });

  it("closes an open delete prompt when moving to another document and back", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Delete document" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Quarterly Plan");

    fireEvent.click(screen.getByRole("button", { name: "Go to doc-2" }));

    expect(await screen.findByRole("heading", { name: "Other Doc" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(documentsApi.delete).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Go back" }));

    expect(await screen.findByRole("heading", { name: "Quarterly Plan" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(documentsApi.delete).not.toHaveBeenCalled();
  });
});
