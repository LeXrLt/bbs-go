import { apiFetch } from "./client"
import type { UserSummary } from "./types"

export type ToolCategory = { id: number; name: string }

export type ToolDraft = {
  title: string
  url: string
  summary: string
  categoryId: number
}

export type HostedToolUpload =
  | { kind: "html" | "zip"; file: File; filename: string; size: number }
  | {
      kind: "folder"
      files: File[]
      paths: string[]
      filename: string
      size: number
    }

export interface ToolItem extends ToolDraft {
  version: number
  artifactType: "link" | "html" | "bundle" | string
  id: string
  author: Pick<UserSummary, "id" | "nickname" | "avatar">
  mine: boolean
  hidden: boolean
  updateTime: number
}

export interface ToolDirectory {
  items: ToolItem[]
  categories: ToolCategory[]
  canManage: boolean
}

export function getTools(request: Request) {
  return apiFetch<ToolDirectory>("/api/tools", {
    request,
    signal: request.signal,
  })
}

export function saveTool(draft: ToolDraft, id?: string) {
  return apiFetch<void>(
    id ? `/api/tools/update/${encodeURIComponent(id)}` : "/api/tools/create",
    {
      method: "POST",
      body: draft,
    }
  )
}

export function deleteTool(id: string) {
  return apiFetch<void>(`/api/tools/delete/${encodeURIComponent(id)}`, {
    method: "POST",
    body: {},
  })
}

export function setToolHidden(id: string, hidden: boolean) {
  return apiFetch<void>(`/api/tools/visibility/${encodeURIComponent(id)}`, {
    method: "POST",
    body: { hidden },
  })
}

export interface HostedTool {
  title: string
  html: string
  artifactType: "html" | "bundle" | string
  entryPath?: string
  version: number
  latest: number
  hidden: boolean
  history?: {
    version: number
    filename: string
    size: number
    createTime: number
  }[]
}

export function saveHostedTool(
  draft: ToolDraft,
  upload?: HostedToolUpload,
  tool?: ToolItem
) {
  const meta = {
    ...draft,
    url: "",
    filename: upload?.filename ?? "",
    version: tool?.version ?? 0,
    ...(upload && {
      artifactType: upload.kind === "html" ? "html" : "bundle",
    }),
  }
  const path = tool
    ? `/api/tools/html/${encodeURIComponent(tool.id)}`
    : "/api/tools/html"
  if (upload?.kind === "folder") {
    const form = new FormData()
    form.append("metadata", JSON.stringify(meta))
    form.append("paths", JSON.stringify(upload.paths))
    upload.files.forEach((file) => form.append("files", file))
    return apiFetch<void>(path, { method: "POST", body: form })
  }
  return apiFetch<void>(path, {
    method: "POST",
    headers: {
      "Content-Type":
        upload?.kind === "zip" ? "application/zip" : "application/octet-stream",
      "X-Tool-Metadata": encodeURIComponent(JSON.stringify(meta)),
    },
    body: upload?.file,
  })
}

export function getHostedTool(
  id: string,
  version: number,
  signal: AbortSignal
) {
  return apiFetch<HostedTool>(`/api/tools/html/${encodeURIComponent(id)}`, {
    params: { version: version || undefined },
    signal,
  })
}
