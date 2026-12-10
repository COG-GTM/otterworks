import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import type { Document } from "@/types";
import { useAuthStore } from "@/stores/auth-store";
import { DocumentCard } from "./document-card";

const baseDoc: Document = {
  id: "doc-1",
  title: "Quarterly plan",
  content: "<p>Hello</p>",
  ownerId: "user-1",
  ownerName: "Jane Doe",
  parentId: null,
  sharedWith: [],
  collaborators: [],
  tags: [],
  wordCount: 1204,
  createdAt: new Date().toISOString(),
  updatedAt: new Date().toISOString(),
};

const count = (1204).toLocaleString();

function renderCard(doc: Document, view: "grid" | "list" = "grid") {
  return render(
    <MemoryRouter>
      <DocumentCard document={doc} view={view} />
    </MemoryRouter>,
  );
}

afterEach(() => useAuthStore.setState({ user: null }));

describe("DocumentCard grid view", () => {
  it("shows owner, relative time and formatted word count", () => {
    renderCard(baseDoc);
    const owner = screen.getByText(/^Jane Doe/);
    expect(owner).toHaveClass("truncate");
    expect(owner.closest("p")).toHaveTextContent(new RegExp(`^Jane Doe · .+ · ${count} words$`));
  });

  it("falls back to the signed-in user's name for their own documents", () => {
    useAuthStore.setState({ user: { id: "user-1", email: "jane@example.com", displayName: "Jane Doe" } });
    renderCard({ ...baseDoc, ownerName: "" });
    expect(screen.getByText(/^Jane Doe/).closest("p")).toHaveTextContent(new RegExp(`^Jane Doe · .+ · ${count} words$`));
  });

  it("drops the owner prefix when no owner name is known", () => {
    renderCard({ ...baseDoc, ownerName: "", title: "Orphan" });
    const meta = screen.getByText(new RegExp(`${count} words`)).closest("p");
    expect(meta).not.toHaveTextContent(/^\s*·/);
    expect(meta).toHaveTextContent(new RegExp(`· ${count} words$`));
  });

  it("omits the word count when the document is empty", () => {
    renderCard({ ...baseDoc, wordCount: 0 });
    expect(screen.getByText(/^Jane Doe/).closest("p")).not.toHaveTextContent(/words/);
  });
});

describe("DocumentCard list view", () => {
  it("keeps the existing metadata line", () => {
    renderCard(baseDoc, "list");
    expect(screen.getByText(/Jane Doe/)).toHaveTextContent(/^Jane Doe · .+ · 1204 words$/);
  });
});
