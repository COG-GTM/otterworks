import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { describe, expect, it, vi } from "vitest";
import { billingServer } from "../test-setup";
import TrashPage from "./trash";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <main>{children}</main>,
}));

const filesUrl = "http://localhost:3000/api/v1/files";

function renderTrash(count: number, { failEmptyRefresh = false } = {}) {
  let files = Array.from({ length: count }, (_, index) => ({
    id: `${index + 1}`,
    name: `Trashed file ${index + 1}.txt`,
    mime_type: "text/plain",
    is_trashed: true,
  }));
  const restoreFile = vi.fn();
  const deleteFile = vi.fn();
  let servedEmptyFirstPage = false;
  billingServer.use(
    http.get(`${filesUrl}/trash`, ({ request }) => {
      const params = new URL(request.url).searchParams;
      const page = Number(params.get("page") ?? 1);
      const pageSize = Number(params.get("page_size") ?? 50);
      const offset = (page - 1) * pageSize;
      if (page === 1 && files.length === 0) {
        if (servedEmptyFirstPage && failEmptyRefresh) {
          return HttpResponse.json({}, { status: 500 });
        }
        servedEmptyFirstPage = true;
      }
      return HttpResponse.json({
        files: files.slice(offset, offset + pageSize),
        total: files.length,
        page,
        page_size: pageSize,
      });
    }),
    http.post(`${filesUrl}/:id/restore`, ({ params }) => {
      restoreFile(params.id);
      files = files.filter((file) => file.id !== params.id);
      return new HttpResponse(null, { status: 204 });
    }),
    http.delete(`${filesUrl}/:id`, ({ params }) => {
      deleteFile(params.id);
      files = files.filter((file) => file.id !== params.id);
      return new HttpResponse(null, { status: 204 });
    }),
  );

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <TrashPage />
    </QueryClientProvider>,
  );
  return { restoreFile, deleteFile };
}

async function goToSecondPage() {
  expect(await screen.findByText("Trashed file 50.txt")).toBeInTheDocument();
  expect(screen.queryByText("Trashed file 51.txt")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  expect(await screen.findByText("Trashed file 51.txt")).toBeInTheDocument();
  expect(screen.queryByText("Trashed file 50.txt")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
}

describe("Trash file paging", () => {
  it("shows files past the first 50 and can return to the first page", async () => {
    renderTrash(52);
    await goToSecondPage();
    expect(screen.getByText("Trashed file 52.txt")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(await screen.findByText("Trashed file 50.txt")).toBeInTheDocument();
  });

  it("restores a file from page two and returns to page one when page two is emptied", async () => {
    const { restoreFile } = renderTrash(51);
    await goToSecondPage();
    fireEvent.click(screen.getByRole("button", { name: "Restore" }));
    expect(await screen.findByText("Trashed file 50.txt")).toBeInTheDocument();
    expect(screen.queryByText("Trashed file 51.txt")).not.toBeInTheDocument();
    expect(restoreFile).toHaveBeenCalledExactlyOnceWith("51");
  });

  it("disables pagination while a restore is pending", async () => {
    renderTrash(101);
    let completeRestore = () => {};
    const pendingRestore = new Promise<void>((resolve) => { completeRestore = resolve; });
    billingServer.use(http.post(`${filesUrl}/:id/restore`, async () => {
      await pendingRestore;
      return new HttpResponse(null, { status: 204 });
    }));
    expect(await screen.findByText("Trashed file 50.txt")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("Trashed file 51.txt")).toBeInTheDocument();
    const previous = screen.getByRole("button", { name: "Previous" });
    const next = screen.getByRole("button", { name: "Next" });
    expect(previous).toBeEnabled();
    expect(next).toBeEnabled();
    try {
      fireEvent.click(screen.getAllByRole("button", { name: "Restore" })[0]);
      await waitFor(() => {
        expect(previous).toBeDisabled();
        expect(next).toBeDisabled();
      });
    } finally {
      completeRestore();
    }
    await waitFor(() => {
      expect(previous).toBeEnabled();
      expect(next).toBeEnabled();
    });
  });

  it("counts and empties all trashed files from page two", async () => {
    const { deleteFile } = renderTrash(51);
    await goToSecondPage();
    fireEvent.click(screen.getByRole("button", { name: "Empty Trash" }));
    expect(screen.getByText(/permanently delete all 51 items/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete all permanently" }));
    await waitFor(() => expect(deleteFile).toHaveBeenCalledTimes(51));
    expect(await screen.findByText("Trash is empty")).toBeInTheDocument();
  });

  it("does not show cached deleted files if refreshing after Empty Trash fails", async () => {
    renderTrash(51, { failEmptyRefresh: true });
    await goToSecondPage();
    fireEvent.click(screen.getByRole("button", { name: "Empty Trash" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete all permanently" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load Trash");
    expect(screen.queryByRole("button", { name: "Restore" })).not.toBeInTheDocument();
  });
});
