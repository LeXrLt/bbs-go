import type { Category, UserSummary } from "./api/types"

export function hasTopicAuthorFilter(
  id: string | undefined,
  category?: Category | null
) {
  return (
    id === "newest" ||
    (category?.type !== "qa" &&
      (category?.name === "个股分析" || category?.name === "投资讨论"))
  )
}

export function filterTopicAuthors(authors: UserSummary[], search: string) {
  const query = search.trim().toLocaleLowerCase()
  if (!query) return authors
  return authors.filter((user) =>
    `${user.nickname || ""} ${user.username || ""} ${user.id}`
      .toLocaleLowerCase()
      .includes(query)
  )
}

export function parseTopicListFilters(searchParams: URLSearchParams) {
  const userIds = [
    ...new Set(
      (searchParams.get("userIds") || "")
        .split(",")
        .map((id) => id.trim())
        .filter(Boolean)
    ),
  ].sort()
  const sort =
    searchParams.get("sort") === "latestReply" ? "latestReply" : "latestEdit"
  return { userIds, sort }
}

export function topicListSearchParams(
  current: URLSearchParams,
  filters: ReturnType<typeof parseTopicListFilters>
) {
  const next = new URLSearchParams(current)
  if (filters.userIds.length) {
    next.set("userIds", [...new Set(filters.userIds)].sort().join(","))
  } else {
    next.delete("userIds")
  }
  next.set("sort", filters.sort)
  next.delete("cursor")
  return next
}
