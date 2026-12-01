import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { type ReactNode } from "react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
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

const id = "document-1";
const url = `http://localhost:3000/api/v1/documents/${id}`;
const draft = {
  id,
  title: "Draft",
  updatedAt: "2026-01-01T00:00:00Z",
  wordCount: 0,
};

function renderEditor(children?: ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/documents/${id}`]}>
        {children}
        <Routes>
          <Route path="/documents/:id" element={<DocumentEditorPage />} />
          <Route path="/documents" element={<h1>Documents</h1>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return queryClient;
}

it("sends a document DELETE only after confirmation", async () => {
  const deleteRequest = vi.fn(() => new HttpResponse(null, { status: 204 }));
  billingServer.use(
    http.get(url, () => HttpResponse.json(draft)),
    http.delete(url, deleteRequest),
  );
  const sendDelete = vi.spyOn(apiClient, "delete");
  try {
    renderEditor();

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

it("dismisses the confirmation when navigating to a different document", async () => {
  const otherId = "document-2";
  billingServer.use(
    http.get(url, () => HttpResponse.json(draft)),
    http.get(`http://localhost:3000/api/v1/documents/${otherId}`, () =>
      HttpResponse.json({ ...draft, id: otherId, title: "Other draft" }),
    ),
  );
  renderEditor(<Link to={`/documents/${otherId}`}>Open other draft</Link>);

  fireEvent.click(await screen.findByRole("button", { name: "Delete document" }));
  expect(screen.getByRole("dialog")).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: "Open other draft" }));

  expect(await screen.findByRole("heading", { name: "Other draft" })).toBeVisible();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("keeps focus on Confirm when the editor data refreshes", async () => {
  billingServer.use(http.get(url, () => HttpResponse.json(draft)));
  const queryClient = renderEditor();

  fireEvent.click(await screen.findByRole("button", { name: "Delete document" }));
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
  const confirm = within(dialog).getByRole("button", { name: "Confirm" });
  confirm.focus();

  queryClient.setQueryData(["documents", id], { ...draft, title: "Updated draft" });

  expect(await screen.findByRole("heading", { name: "Updated draft" })).toBeVisible();
  expect(confirm).toHaveFocus();
});

it.each(["Cancel", "Escape"])("returns focus to the trash button after %s", async (dismiss) => {
  billingServer.use(http.get(url, () => HttpResponse.json(draft)));
  renderEditor();

  const trash = await screen.findByRole("button", { name: "Delete document" });
  trash.focus();
  fireEvent.click(trash);
  const cancel = within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" });
  expect(cancel).toHaveFocus();

  if (dismiss === "Escape") {
    fireEvent.keyDown(cancel, { key: "Escape" });
  } else {
    fireEvent.click(cancel);
  }

  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  expect(trash).toHaveFocus();
});

it("returns focus to the trash button after a failed DELETE", async () => {
  const deleteRequest = vi.fn(() => new HttpResponse(null, { status: 500 }));
  billingServer.use(
    http.get(url, () => HttpResponse.json(draft)),
    http.delete(url, deleteRequest),
  );
  renderEditor();

  const trash = await screen.findByRole("button", { name: "Delete document" });
  fireEvent.click(trash);
  const confirm = within(screen.getByRole("dialog")).getByRole("button", { name: "Confirm" });
  confirm.focus();
  fireEvent.click(confirm);

  await waitFor(() => {
    expect(deleteRequest).toHaveBeenCalledTimes(1);
    expect(trash).toBeEnabled();
    expect(trash).toHaveFocus();
  });
});

it("keeps focus on another input after a failed DELETE", async () => {
  let finishDelete!: () => void;
  const pendingDelete = new Promise<void>((resolve) => {
    finishDelete = resolve;
  });
  billingServer.use(
    http.get(url, () => HttpResponse.json(draft)),
    http.delete(url, async () => {
      await pendingDelete;
      return new HttpResponse(null, { status: 500 });
    }),
  );
  renderEditor(<input aria-label="Search" />);

  const trash = await screen.findByRole("button", { name: "Delete document" });
  fireEvent.click(trash);
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Confirm" }));
  await waitFor(() => expect(trash).toBeDisabled());

  const search = screen.getByRole("textbox", { name: "Search" });
  search.focus();
  expect(search).toHaveFocus();
  finishDelete();

  await waitFor(() => expect(trash).toBeEnabled());
  expect(search).toHaveFocus();
});
