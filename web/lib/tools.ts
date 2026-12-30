import type { ToolItem } from "./api/tools"

export type ToolView = "all" | "mine" | "recent" | "hidden"

const recentToolsStoragePrefix = "bbs-go:tools:recent:"
export const maxRecentTools = 8

export function filterTools(
  items: ToolItem[],
  view: ToolView,
  search: string,
  categoryId: number | null = null,
  recentIds: readonly string[] = []
) {
  const term = search.trim().toLowerCase()
  const recent = new Set(recentIds)
  return items.filter((tool) => {
    const visible =
      view === "mine"
        ? tool.mine
        : view === "hidden"
          ? tool.hidden
          : !tool.hidden && (view !== "recent" || recent.has(tool.id))
    return (
      visible &&
      (categoryId === null || tool.categoryId === categoryId) &&
      (!term ||
        [tool.title, tool.summary, tool.author.nickname, tool.url].some(
          (field) => field?.toLowerCase().includes(term)
        ))
    )
  })
}

export function orderToolsByRecent<T extends { id: string }>(
  items: T[],
  recentIds: readonly string[]
) {
  const order = new Map(recentIds.map((id, index) => [id, index]))
  return [...items].sort(
    (left, right) =>
      (order.get(left.id) ?? Number.MAX_SAFE_INTEGER) -
      (order.get(right.id) ?? Number.MAX_SAFE_INTEGER)
  )
}

export function recentToolsStorageKey(userId: string) {
  return `${recentToolsStoragePrefix}${userId}`
}

export function addRecentToolId(
  recentIds: readonly string[],
  toolId: string,
  limit = maxRecentTools
) {
  return [toolId, ...recentIds.filter((id) => id !== toolId)].slice(0, limit)
}

export function loadRecentToolIds(userId: string) {
  if (typeof window === "undefined" || !userId) return []
  try {
    const value = JSON.parse(
      window.localStorage.getItem(recentToolsStorageKey(userId)) || "[]"
    )
    return Array.isArray(value)
      ? value
          .filter((id): id is string => typeof id === "string")
          .slice(0, maxRecentTools)
      : []
  } catch {
    return []
  }
}

export function saveRecentToolIds(
  userId: string,
  recentIds: readonly string[]
) {
  if (typeof window === "undefined" || !userId) return
  try {
    window.localStorage.setItem(
      recentToolsStorageKey(userId),
      JSON.stringify(recentIds.slice(0, maxRecentTools))
    )
  } catch {
    // Local storage is an optional convenience, not a reason to block navigation.
  }
}
