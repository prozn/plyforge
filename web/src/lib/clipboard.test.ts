import { afterEach, describe, expect, it, vi } from "vitest";
import { copyText } from "./clipboard";

/** A document with just enough DOM for the hidden-textarea fallback. */
function stubDocument(execCommand: (command: string) => boolean) {
  const textarea = { value: "", style: {}, select: vi.fn(), remove: vi.fn() };
  const document = {
    createElement: vi.fn(() => textarea),
    body: { append: vi.fn() },
    execCommand: vi.fn(execCommand),
  };
  vi.stubGlobal("document", document);
  return { document, textarea };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("copyText", () => {
  it("uses the Clipboard API where the page has it", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { clipboard: { writeText } });

    expect(await copyText("Total: 12")).toBe(true);
    expect(writeText).toHaveBeenCalledWith("Total: 12");
  });

  it("falls back to a hidden textarea on a plain-HTTP page, which has no Clipboard API", async () => {
    vi.stubGlobal("navigator", {});
    const { document, textarea } = stubDocument(() => true);

    expect(await copyText("Total: 12")).toBe(true);
    expect(textarea.value).toBe("Total: 12");
    expect(document.execCommand).toHaveBeenCalledWith("copy");
    expect(textarea.remove).toHaveBeenCalled();
  });

  it("falls back when the Clipboard API refuses", async () => {
    const writeText = vi.fn().mockRejectedValue(new DOMException("denied", "NotAllowedError"));
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    stubDocument(() => true);

    expect(await copyText("Total: 12")).toBe(true);
  });

  it("reports failure when nothing can copy", async () => {
    vi.stubGlobal("navigator", {});
    const { textarea } = stubDocument(() => false);

    expect(await copyText("Total: 12")).toBe(false);
    expect(textarea.remove).toHaveBeenCalled();
  });
});
