import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import DocumentEditorPage from "./document-editor";
import { documentsApi } from "@/lib/api";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));

vi.mock("@/components/editor/collaborative-editor", () => ({
  CollaborativeEditor: () => <div data-testid="editor" />,
}));

vi.mock("@/lib/api", () => ({
  documentsApi: {
    get: vi.fn(),
    update: vi.fn(),
    delete: vi.fn(),
    share: vi.fn(),
  },
}));

const mockedApi = vi.mocked(documentsApi);

function renderPage() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/documents/doc-1"]}>
        <Routes>
          <Route path="/documents/:id" element={<DocumentEditorPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

async function startRename() {
  fireEvent.click(await screen.findByRole("button", { name: "Original title" }));
  return screen.getByRole("textbox", { name: "Document title" });
}

describe("Document editor title rename", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedApi.get.mockResolvedValue({
      id: "doc-1",
      title: "Original title",
      content: "",
      ownerId: "user-1",
      collaborators: [],
      createdAt: "2026-01-01T00:00:00Z",
      updatedAt: "2026-01-01T00:00:00Z",
    } as unknown as Awaited<ReturnType<typeof documentsApi.get>>);
    mockedApi.update.mockResolvedValue({} as Awaited<ReturnType<typeof documentsApi.update>>);
  });

  it("restores the original title and does not save when Esc is pressed", async () => {
    renderPage();
    const input = await startRename();
    fireEvent.change(input, { target: { value: "Discarded title" } });
    fireEvent.keyDown(input, { key: "Escape" });
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(screen.queryByRole("textbox", { name: "Document title" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Original title" })).toBeInTheDocument();
    expect(mockedApi.update).not.toHaveBeenCalled();
  });

  it("ignores Esc while an input method is composing", async () => {
    renderPage();
    const input = await startRename();
    fireEvent.change(input, { target: { value: "Composed title" } });
    fireEvent.keyDown(input, { key: "Escape", isComposing: true });

    expect(screen.getByRole("textbox", { name: "Document title" })).toHaveValue("Composed title");
  });

  it("saves the trimmed title when Enter is pressed", async () => {
    renderPage();
    const input = await startRename();
    fireEvent.change(input, { target: { value: "  New title  " } });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.blur(input);

    await waitFor(() =>
      expect(mockedApi.update).toHaveBeenCalledWith("doc-1", { title: "New title" })
    );
    expect(mockedApi.update).toHaveBeenCalledTimes(1);
  });

  it("saves the title when clicking away", async () => {
    renderPage();
    const input = await startRename();
    fireEvent.change(input, { target: { value: "Blurred title" } });
    fireEvent.blur(input);

    await waitFor(() =>
      expect(mockedApi.update).toHaveBeenCalledWith("doc-1", { title: "Blurred title" })
    );
  });

  it("saves again after a previous rename was cancelled", async () => {
    renderPage();
    let input = await startRename();
    fireEvent.keyDown(input, { key: "Escape" });

    input = await startRename();
    fireEvent.change(input, { target: { value: "Second try" } });
    fireEvent.blur(input);

    await waitFor(() =>
      expect(mockedApi.update).toHaveBeenCalledWith("doc-1", { title: "Second try" })
    );
  });

  it.each(["", "   "])("never saves an empty title (%j) and restores the original", async (value) => {
    renderPage();
    const input = await startRename();
    fireEvent.change(input, { target: { value } });
    fireEvent.keyDown(input, { key: "Enter" });
    fireEvent.blur(input);

    expect(await screen.findByRole("button", { name: "Original title" })).toBeInTheDocument();
    expect(mockedApi.update).not.toHaveBeenCalled();
  });
});
