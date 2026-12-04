import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { FileItem } from "@/types";
import { filesApi } from "@/lib/api";
import FilesPage from "./files";

vi.mock("@/components/layout/app-shell", () => ({
  AppShell: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

vi.mock("@/lib/api", () => ({
  filesApi: {
    list: vi.fn(),
    listFolders: vi.fn(),
    getFolder: vi.fn(),
    createFolder: vi.fn(),
  },
}));

const api = vi.mocked(filesApi);

function folder(id: string, name: string, parentId: string | null): FileItem {
  return {
    id,
    name,
    mimeType: "",
    size: 0,
    parentId,
    ownerId: "u1",
    ownerName: "",
    isFolder: true,
    path: `/${name}`,
    sharedWith: [],
    tags: [],
    createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z",
    versions: [],
  };
}

function renderFiles(path = "/files") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <FilesPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

async function openNewFolder() {
  fireEvent.click(await screen.findByRole("button", { name: /new folder/i }));
  return screen.getByLabelText("Folder name");
}

describe("Files page: New folder", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.list.mockResolvedValue({ data: [], total: 0, page: 1, pageSize: 50, hasMore: false } as never);
    api.listFolders.mockImplementation(async (parentId?: string | null) =>
      parentId === "projects" ? [] : [folder("f1", "Reports", null), folder("projects", "Projects", null)],
    );
    api.getFolder.mockResolvedValue(folder("projects", "Projects", null));
    api.createFolder.mockImplementation(async (name: string, parentId?: string | null) =>
      folder("new", name, parentId ?? null),
    );
  });

  it("rejects a name already used in the current folder, ignoring case and spaces", async () => {
    renderFiles();
    expect(await screen.findByText("Reports")).toBeInTheDocument();
    const input = await openNewFolder();

    fireEvent.change(input, { target: { value: "  reports  " } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("A folder with this name already exists");
    expect(input).toHaveAttribute("aria-invalid", "true");

    fireEvent.change(input, { target: { value: "REPORTS" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByRole("alert")).toBeInTheDocument();
    expect(api.createFolder).not.toHaveBeenCalled();
  });

  it("clears the error as soon as the name is edited", async () => {
    renderFiles();
    expect(await screen.findByText("Reports")).toBeInTheDocument();
    const input = await openNewFolder();

    fireEvent.change(input, { target: { value: "Reports" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByRole("alert")).toBeInTheDocument();

    fireEvent.change(input, { target: { value: "Reports 2" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(input).not.toHaveAttribute("aria-invalid");

    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(api.createFolder).toHaveBeenCalledWith("Reports 2", null));
  });

  it("does not create a folder before the current folder list has loaded", async () => {
    api.listFolders.mockReturnValue(new Promise<FileItem[]>(() => {}));
    renderFiles();
    const input = await openNewFolder();

    fireEvent.change(input, { target: { value: "Reports" } });
    const create = screen.getByRole("button", { name: "Create" });
    expect(create).toBeDisabled();
    fireEvent.keyDown(input, { key: "Enter" });
    expect(api.createFolder).not.toHaveBeenCalled();
  });

  it("waits for the folder list to refresh after a create before checking again", async () => {
    renderFiles();
    expect(await screen.findByText("Reports")).toBeInTheDocument();
    api.listFolders.mockReturnValue(new Promise<FileItem[]>(() => {}));
    let input = await openNewFolder();

    fireEvent.change(input, { target: { value: "Alpha" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(screen.queryByLabelText("Folder name")).not.toBeInTheDocument());

    input = await openNewFolder();
    fireEvent.change(input, { target: { value: "Alpha" } });
    expect(screen.getByRole("button", { name: "Create" })).toBeDisabled();
    fireEvent.keyDown(input, { key: "Enter" });
    expect(api.createFolder).toHaveBeenCalledTimes(1);
  });

  it("allows the same name inside a different folder", async () => {
    renderFiles("/files?folder=projects");
    await waitFor(() => expect(api.listFolders).toHaveBeenCalledWith("projects"));
    const input = await openNewFolder();

    fireEvent.change(input, { target: { value: "Reports" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));

    await waitFor(() => expect(api.createFolder).toHaveBeenCalledWith("Reports", "projects"));
    expect(screen.queryByText("A folder with this name already exists")).not.toBeInTheDocument();
  });
});
