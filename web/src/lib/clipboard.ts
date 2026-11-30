/**
 * Put text on the clipboard, saying whether it worked.
 *
 * Browsers offer the Clipboard API only to secure pages (HTTPS or localhost), and an
 * instance may be served over plain HTTP. There, and where the API refuses, this falls
 * back to selecting a hidden textarea and running the legacy copy command.
 */
export async function copyText(text: string): Promise<boolean> {
  if (navigator.clipboard) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Refused (no permission, or the page lost focus): try the fallback.
    }
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.readOnly = true;
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.append(textarea);
  try {
    textarea.select();
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    textarea.remove();
  }
}
