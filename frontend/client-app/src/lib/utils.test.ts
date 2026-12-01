import { describe, expect, it, vi } from "vitest";
import { triggerBrowserDownload } from "./utils";

describe("triggerBrowserDownload", () => {
  it("clicks a temporary download link with the supplied URL and filename", () => {
    const url = "https://storage.example.test/file?signature=example";
    const filename = "example report.pdf";
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      expect(this.href).toBe(url);
      expect(this.download).toBe(filename);
      expect(this.rel).toBe("noopener");
      expect(this.parentNode).toBe(document.body);
    });

    try {
      triggerBrowserDownload(url, filename);

      expect(click).toHaveBeenCalledTimes(1);
      expect(click.mock.contexts[0]).not.toBeInTheDocument();
    } finally {
      click.mockRestore();
    }
  });
});
