import { useMemo } from "react"

import { sandboxDocument } from "@/lib/tool-sandbox"

// Only mount after an explicit preview or an authenticated client-side read.
// Never give the uploaded document same-origin, popup or top navigation rights.
export function ToolSandbox({
  html,
  src,
  title,
}: {
  html?: string
  src?: string
  title: string
}) {
  const document = useMemo(
    () => (html === undefined ? "" : sandboxDocument(html)),
    [html]
  )
  return (
    <iframe
      title={title}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      allow="camera 'none'; microphone 'none'; geolocation 'none'; clipboard-read 'none'; clipboard-write 'none'; payment 'none'; fullscreen 'none'"
      {...(src ? { src } : { srcDoc: document })}
      className="block size-full min-h-0 border-0 bg-white"
    />
  )
}
