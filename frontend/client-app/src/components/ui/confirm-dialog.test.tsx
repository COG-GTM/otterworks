import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ConfirmDialog } from "./confirm-dialog";

function DialogExample({ showOpener = true }: { showOpener?: boolean }) {
  const [open, setOpen] = useState(false);

  return (
    <>
      {showOpener && <button onClick={() => setOpen(true)}>Open dialog</button>}
      <button>Another action</button>
      <ConfirmDialog
        open={open}
        title="Delete file"
        description="This cannot be undone."
        onConfirm={() => setOpen(false)}
        onCancel={() => setOpen(false)}
      />
    </>
  );
}

function openDialog() {
  const opener = screen.getByRole("button", { name: "Open dialog" });
  opener.focus();
  fireEvent.click(opener);
  expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
  return opener;
}

describe("ConfirmDialog", () => {
  it("restores focus to the opener after Escape, even after a rerender", () => {
    const { rerender } = render(<DialogExample />);
    const opener = openDialog();
    const confirm = screen.getByRole("button", { name: "Confirm" });
    confirm.focus();
    rerender(<DialogExample />);
    expect(confirm).toHaveFocus();

    fireEvent.keyDown(confirm, { key: "Escape" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("restores focus to the opener after clicking Cancel", () => {
    render(<DialogExample />);
    const opener = openDialog();

    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
  });

  it("leaves focus alone when the opener has been removed", () => {
    const { rerender } = render(<DialogExample />);
    const opener = openDialog();
    rerender(<DialogExample showOpener={false} />);
    expect(opener).not.toBeInTheDocument();
    const focusOpener = vi.spyOn(opener, "focus");
    const otherAction = screen.getByRole("button", { name: "Another action" });
    otherAction.focus();

    fireEvent.keyDown(otherAction, { key: "Escape" });

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(focusOpener).not.toHaveBeenCalled();
    expect(otherAction).toHaveFocus();
  });
});
