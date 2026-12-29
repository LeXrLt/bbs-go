import { apiFetch } from "./client"
import type { UserSummary } from "./types"

export type ToolCategory = { id: number; name: string }

export type ToolDraft = {
  title: string
  url: string
  summary: string
  categoryId: number
}

export interface ToolItem extends ToolDraft {
  version: number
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

export function saveHostedTool(draft: ToolDraft, file?: File, tool?: ToolItem) {
  const meta = {
    ...draft,
    url: "",
    filename: file?.name ?? "",
    version: tool?.version ?? 0,
  }
  return apiFetch<void>(
    tool ? `/api/tools/html/${encodeURIComponent(tool.id)}` : "/api/tools/html",
    {
      method: "POST",
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Tool-Metadata": encodeURIComponent(JSON.stringify(meta)),
      },
      body: file,
    }
  )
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
