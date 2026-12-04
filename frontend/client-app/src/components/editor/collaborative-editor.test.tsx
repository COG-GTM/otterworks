import { render, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CollaborativeEditor } from "./collaborative-editor";

vi.mock("y-websocket", async () => {
  const { Awareness } = await import("y-protocols/awareness");
  return {
    WebsocketProvider: class {
      awareness: InstanceType<typeof Awareness>;
      constructor(_url: string, _room: string, doc: ConstructorParameters<typeof Awareness>[0]) {
        this.awareness = new Awareness(doc);
      }
      on() {}
      destroy() {
        this.awareness.destroy();
      }
    },
  };
});

describe("CollaborativeEditor onTextChange", () => {
  it("reports the plain text of saved content once it is loaded", async () => {
    const onTextChange = vi.fn();
    render(
      <CollaborativeEditor
        documentId="doc-1"
        initialContent="<p>Hello otters</p><p>second paragraph</p>"
        onTextChange={onTextChange}
      />
    );

    await waitFor(() =>
      expect(onTextChange).toHaveBeenLastCalledWith("Hello otters\n\nsecond paragraph"),
      { timeout: 3000 }
    );
  });
});
