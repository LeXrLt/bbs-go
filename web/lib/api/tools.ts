import { apiFetch } from "./client"
import type { UserSummary } from "./types"

export type ToolDraft = { title: string; url: string; summary: string }

export interface ToolItem extends ToolDraft {
  id: string
  author: Pick<UserSummary, "id" | "nickname" | "avatar">
  mine: boolean
  hidden: boolean
  updateTime: number
}

export interface ToolDirectory {
  items: ToolItem[]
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
