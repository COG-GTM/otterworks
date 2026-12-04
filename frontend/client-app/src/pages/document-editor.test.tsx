import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Document } from "@/types";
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
  CollaborativeEditor: ({ onUpdate }: { onUpdate?: (content: string) => void }) => (
    <button type="button" onClick={() => onUpdate?.("<p>Edited</p>")}>
      Type in editor
    </button>
  ),
}));

const mockedApi = vi.mocked(documentsApi);

function makeDocument(content: string): Document {
  return {
    id: "doc-1",
    title: "Quarterly plan",
    content,
    ownerId: "u1",
    ownerName: "Owner",
    parentId: null,
    sharedWith: [],
    collaborators: [],
    tags: [],
    wordCount: 0,
    createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z",
  };
}

function renderEditor() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/documents/doc-1"]}>
        <Routes>
          <Route path="/documents/:id" element={<DocumentEditorPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function GoToSecondDocument() {
  const navigate = useNavigate();
  return (
    <button type="button" onClick={() => navigate("/documents/doc-2")}>
      Open second document
    </button>
  );
}

function pressSave(init: KeyboardEventInit) {
  const event = new KeyboardEvent("keydown", { key: "s", bubbles: true, cancelable: true, ...init });
  act(() => {
    window.dispatchEvent(event);
  });
  return event;
}

describe("Document editor save shortcut", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockedApi.get.mockResolvedValue(makeDocument("<p>Hello</p>"));
    mockedApi.update.mockResolvedValue(makeDocument("<p>Hello</p>"));
  });

  it.each([
    ["Ctrl+S", { ctrlKey: true }],
    ["Cmd+S", { metaKey: true }],
  ])("%s saves the document and blocks the browser save dialog", async (_label, modifiers) => {
    renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    const event = pressSave(modifiers);

    expect(event.defaultPrevented).toBe(true);
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(1));
    expect(mockedApi.update).toHaveBeenCalledWith("doc-1", { content: "<p>Hello</p>" });
  });

  it("sends the same request as the Save button", async () => {
    renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    fireEvent.click(screen.getByRole("button", { name: /save/i }));
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(1));
    const buttonCall = mockedApi.update.mock.calls[0];
    await vi.waitFor(() => expect(screen.getByRole("button", { name: /save/i })).toBeEnabled());

    pressSave({ ctrlKey: true });
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(2));
    expect(mockedApi.update.mock.calls[1]).toEqual(buttonCall);
  });

  it("cancels the pending autosave so the edit is sent once", async () => {
    renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    fireEvent.click(screen.getByRole("button", { name: "Type in editor" }));
    pressSave({ ctrlKey: true });
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 1200));

    expect(mockedApi.update).toHaveBeenCalledTimes(1);
    expect(mockedApi.update).toHaveBeenCalledWith("doc-1", { content: "<p>Edited</p>" });
  });

  it("ignores key repeat while the shortcut is held", async () => {
    renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    pressSave({ ctrlKey: true });
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(screen.getByRole("button", { name: /save/i })).toBeEnabled());
    const repeated = pressSave({ ctrlKey: true, repeat: true });
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(repeated.defaultPrevented).toBe(true);
    expect(mockedApi.update).toHaveBeenCalledTimes(1);
  });

  it("leaves focus in a text field and saves the content", async () => {
    renderEditor();
    fireEvent.click(await screen.findByText("Quarterly plan", { selector: "button" }));
    const input = screen.getByDisplayValue("Quarterly plan");
    input.focus();

    const event = new KeyboardEvent("keydown", { key: "s", ctrlKey: true, bubbles: true, cancelable: true });
    act(() => {
      input.dispatchEvent(event);
    });

    expect(event.defaultPrevented).toBe(true);
    expect(input).toHaveFocus();
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(1));
    expect(mockedApi.update).toHaveBeenCalledWith("doc-1", { content: "<p>Hello</p>" });
  });

  it("does not resend the content on leaving after a successful save", async () => {
    const { unmount } = renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    fireEvent.click(screen.getByRole("button", { name: "Type in editor" }));
    pressSave({ ctrlKey: true });
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 50));
    unmount();

    expect(mockedApi.update).toHaveBeenCalledTimes(1);
  });

  it("retries on leaving when the save failed", async () => {
    mockedApi.update.mockRejectedValueOnce(new Error("network"));
    const { unmount } = renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    fireEvent.click(screen.getByRole("button", { name: "Type in editor" }));
    pressSave({ ctrlKey: true });
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(1));
    await new Promise((resolve) => setTimeout(resolve, 50));
    unmount();

    expect(mockedApi.update).toHaveBeenCalledTimes(2);
    expect(mockedApi.update).toHaveBeenLastCalledWith("doc-1", { content: "<p>Edited</p>" });
  });

  it("leaves the browser shortcut alone until the document has loaded", async () => {
    mockedApi.get.mockReturnValue(new Promise(() => {}));
    renderEditor();

    expect(pressSave({ ctrlKey: true }).defaultPrevented).toBe(false);
    expect(mockedApi.update).not.toHaveBeenCalled();
  });

  it("does not send anything when the document has no content", async () => {
    mockedApi.get.mockResolvedValue(makeDocument(""));
    renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    const event = pressSave({ ctrlKey: true });

    expect(event.defaultPrevented).toBe(true);
    expect(mockedApi.update).not.toHaveBeenCalled();
  });

  it("does not send a second request while a save is in progress", async () => {
    mockedApi.update.mockReturnValue(new Promise(() => {}));
    renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    pressSave({ ctrlKey: true });
    await vi.waitFor(() => expect(screen.getByRole("button", { name: /save/i })).toBeDisabled());
    const second = pressSave({ ctrlKey: true });

    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(second.defaultPrevented).toBe(true);
    expect(mockedApi.update).toHaveBeenCalledTimes(1);
  });

  it("ignores plain S and other modifier combinations", async () => {
    renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    expect(pressSave({}).defaultPrevented).toBe(false);
    expect(pressSave({ ctrlKey: true, shiftKey: true }).defaultPrevented).toBe(false);
    expect(pressSave({ ctrlKey: true, altKey: true }).defaultPrevented).toBe(false);
    expect(mockedApi.update).not.toHaveBeenCalled();
  });

  it("stops handling the shortcut after leaving the page", async () => {
    const { unmount } = renderEditor();
    await screen.findByText("Quarterly plan", { selector: "button" });

    unmount();
    const event = pressSave({ ctrlKey: true });

    expect(event.defaultPrevented).toBe(false);
    expect(mockedApi.update).not.toHaveBeenCalled();
  });

  it("flushes pending edits to the old document and saves the new one after switching", async () => {
    mockedApi.get.mockImplementation(async (id: string) =>
      id === "doc-2"
        ? { ...makeDocument("<p>Second</p>"), id: "doc-2", title: "Second doc" }
        : makeDocument("<p>Hello</p>"),
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/documents/doc-1"]}>
          <GoToSecondDocument />
          <Routes>
            <Route path="/documents/:id" element={<DocumentEditorPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await screen.findByText("Quarterly plan", { selector: "button" });

    fireEvent.click(screen.getByRole("button", { name: "Type in editor" }));
    fireEvent.click(screen.getByRole("button", { name: "Open second document" }));
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(1));
    expect(mockedApi.update).toHaveBeenCalledWith("doc-1", { content: "<p>Edited</p>" });

    await screen.findByText("Second doc", { selector: "button" });
    pressSave({ ctrlKey: true });
    await vi.waitFor(() => expect(mockedApi.update).toHaveBeenCalledTimes(2));
    expect(mockedApi.update).toHaveBeenLastCalledWith("doc-2", { content: "<p>Second</p>" });
  });
});
