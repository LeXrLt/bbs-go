export const maxToolBytes = 10 * 1024 * 1024
export const maxToolBundleUploadBytes = 20 * 1024 * 1024
export const maxToolBundleUnpackedBytes = 50 * 1024 * 1024
export const maxToolBundleFiles = 500

// The trusted outer document owns the frame-src restriction. A policy on
// the tool alone would not prevent it navigating its own frame to a URL.
const policy = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  "img-src data:",
  "font-src data:",
  "media-src data:",
  "connect-src 'none'",
  "frame-src 'none'",
  "worker-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
].join("; ")

export function sandboxDocument(source: string) {
  // Encode for a double-quoted attribute, not for a script or HTML body.
  // The inner srcdoc inherits the trusted document's CSP and sandbox.
  const escaped = source
    .replaceAll("&", "&amp;")
    .replaceAll('"', "&quot;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
  return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${policy}">
<meta name="referrer" content="no-referrer">
<style>html,body,iframe{display:block;margin:0;border:0;width:100%;height:100%}</style>
</head><body><iframe title="HTML" sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="${escaped}"></iframe></body></html>`
}
