import type { ToolItem } from "./api/tools"

export type ToolView = "all" | "mine" | "hidden"

export function filterTools(items: ToolItem[], view: ToolView, search: string) {
  const term = search.trim().toLowerCase()
  return items.filter((tool) => {
    const visible =
      view === "mine"
        ? tool.mine
        : view === "hidden"
          ? tool.hidden
          : !tool.hidden
    return (
      visible &&
      (!term ||
        [tool.title, tool.summary, tool.author.nickname, tool.url].some(
          (field) => field?.toLowerCase().includes(term)
        ))
    )
  })
}
