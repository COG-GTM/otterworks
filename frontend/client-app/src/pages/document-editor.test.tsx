import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { billingServer } from "@/test-setup";
import DocumentEditorPage from "./document-editor";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: React.ReactNode }) => children,
}));

vi.mock("@/components/editor/collaborative-editor", () => ({
  CollaborativeEditor: () => null,
}));

const originalTitle = "Project notes";
const endpoint = "http://localhost:3000/api/v1/documents/doc-1";

async function startRenaming(draft: string) {
  let title = originalTitle;
  const patches: unknown[] = [];
  const document = () => ({
    id: "doc-1",
    title,
    content: "",
    updatedAt: "2025-01-01T00:00:00Z",
  });

  billingServer.use(
    http.get(endpoint, () => HttpResponse.json(document())),
    http.patch(endpoint, async ({ request }) => {
      const updates = (await request.json()) as { title: string };
      patches.push(updates);
      title = updates.title;
      return HttpResponse.json(document());
    })
  );

  const queryClient = new QueryClient();
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/documents/doc-1"]}>
        <Routes>
          <Route path="/documents/:id" element={<DocumentEditorPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );

  fireEvent.click(await screen.findByRole("button", { name: originalTitle }));
  const input = screen.getByRole("textbox");
  fireEvent.change(input, { target: { value: draft } });
  return { input, patches };
}

describe("Document title editing", () => {
  it.each(["Escape", "Enter"])("keeps editing on %s during IME composition", async (key) => {
    const { input, patches } = await startRenaming("Unfinished draft");

    fireEvent.keyDown(input, { key, isComposing: true });

    expect(input).toHaveFocus();
    expect(input).toHaveValue("Unfinished draft");
    expect(patches).toEqual([]);
  });

  it("discards the draft on Escape without sending a PATCH after focus moves", async () => {
    const { input, patches } = await startRenaming("Discarded draft");

    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.getByRole("button", { name: originalTitle })).toHaveFocus();
    await act(async () => {
      screen.getByRole("button", { name: "Share" }).focus();
    });

    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    const titleButton = screen.getByRole("button", { name: originalTitle });
    expect(patches).toEqual([]);
    fireEvent.click(titleButton);
    expect(screen.getByRole("textbox")).toHaveValue(originalTitle);
  });

  it.each(["Enter", "blur"])("commits the edited title once on %s", async (action) => {
    const { input, patches } = await startRenaming("  Revised notes  ");

    if (action === "Enter") {
      fireEvent.keyDown(input, { key: "Enter" });
    } else {
      act(() => screen.getByRole("button", { name: "Share" }).focus());
    }

    expect(await screen.findByRole("button", { name: "Revised notes" })).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(patches).toEqual([{ title: "Revised notes" }]);
  });
});
