import assert from "node:assert/strict"

import {
  topicListSearchParams,
  filterTopicAuthors,
  hasTopicAuthorFilter,
  parseTopicListFilters,
} from "../lib/topic-list-filters.ts"
import { findDailyReportCategory } from "../lib/daily-reports.ts"

const daily = { id: 42, name: "\u65e5\u62a5" }
assert.deepEqual(
  findDailyReportCategory([{ id: 1, name: "Other" }, daily]),
  daily
)
assert.deepEqual(
  findDailyReportCategory([{ id: 1, name: "Work", children: [daily] }]),
  daily
)
assert.equal(findDailyReportCategory([{ id: 5, name: "Other" }]), null)
assert.equal(findDailyReportCategory([]), null)

assert.equal(hasTopicAuthorFilter("newest", null), true)
for (const [id, name] of [
  [4, "个股分析"],
  [1, "投资讨论"],
]) {
  assert.equal(hasTopicAuthorFilter(String(id), { id, name }), true)
}
for (const id of ["recommend", "feed", "invalid", "1"]) {
  assert.equal(hasTopicAuthorFilter(id, null), false)
}
assert.equal(hasTopicAuthorFilter("4", { id: 4, name: "其他" }), false)
assert.equal(
  hasTopicAuthorFilter("1", { id: 1, name: "投资讨论", type: "qa" }),
  false
)

const authors = [
  { id: "101", nickname: "张三", username: "ZhangSan" },
  { id: "102", username: "lisi" },
  { id: "103" },
]
assert.deepEqual(filterTopicAuthors(authors, "  "), authors)
assert.deepEqual(filterTopicAuthors(authors, "张"), [authors[0]])
assert.deepEqual(filterTopicAuthors(authors, " zHang "), [authors[0]])
assert.deepEqual(filterTopicAuthors(authors, "LISI"), [authors[1]])
assert.deepEqual(filterTopicAuthors(authors, "103"), [authors[2]])
assert.deepEqual(filterTopicAuthors(authors, "unknown"), [])

assert.deepEqual(parseTopicListFilters(new URLSearchParams()), {
  userIds: [],
  sort: "latestEdit",
})
assert.deepEqual(
  parseTopicListFilters(new URLSearchParams("userIds=B,A,B&sort=latestReply")),
  { userIds: ["A", "B"], sort: "latestReply" }
)
assert.deepEqual(parseTopicListFilters(new URLSearchParams("sort=invalid")), {
  userIds: [],
  sort: "latestEdit",
})
for (const sort of ["latestEdit", "latestPublish"]) {
  assert.deepEqual(parseTopicListFilters(new URLSearchParams({ sort })), {
    userIds: [],
    sort: "latestEdit",
  })
}

const selected = topicListSearchParams(
  new URLSearchParams("cursor=stale&keep=yes&roleName=用户&roleAfter=42"),
  { userIds: ["B", "A"], sort: "latestReply" }
)
assert.equal(selected.get("cursor"), null)
assert.equal(selected.get("keep"), "yes")
assert.equal(selected.get("roleName"), "用户")
assert.equal(selected.get("roleAfter"), "42")
assert.deepEqual(parseTopicListFilters(selected), {
  userIds: ["A", "B"],
  sort: "latestReply",
})
const cleared = topicListSearchParams(selected, {
  userIds: [],
  sort: "latestReply",
})
assert.equal(cleared.has("userIds"), false)
assert.equal(cleared.get("sort"), "latestReply")
console.log("Daily reports category, author search and filter URL tests passed")
