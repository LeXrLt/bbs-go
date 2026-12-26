import assert from "node:assert/strict"

import {
  dailyReportSearchParams,
  filterDailyReportAuthors,
  findDailyReportCategory,
  parseDailyReportFilters,
} from "../lib/daily-reports.ts"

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

const authors = [
  { id: "101", nickname: "张三", username: "ZhangSan" },
  { id: "102", username: "lisi" },
  { id: "103" },
]
assert.deepEqual(filterDailyReportAuthors(authors, "  "), authors)
assert.deepEqual(filterDailyReportAuthors(authors, "张"), [authors[0]])
assert.deepEqual(filterDailyReportAuthors(authors, " zHang "), [authors[0]])
assert.deepEqual(filterDailyReportAuthors(authors, "LISI"), [authors[1]])
assert.deepEqual(filterDailyReportAuthors(authors, "103"), [authors[2]])
assert.deepEqual(filterDailyReportAuthors(authors, "unknown"), [])

assert.deepEqual(parseDailyReportFilters(new URLSearchParams()), {
  userIds: [],
  sort: "latestEdit",
})
assert.deepEqual(
  parseDailyReportFilters(
    new URLSearchParams("userIds=B,A,B&sort=latestReply")
  ),
  { userIds: ["A", "B"], sort: "latestReply" }
)
assert.deepEqual(parseDailyReportFilters(new URLSearchParams("sort=invalid")), {
  userIds: [],
  sort: "latestEdit",
})
for (const sort of ["latestEdit", "latestPublish"]) {
  assert.deepEqual(parseDailyReportFilters(new URLSearchParams({ sort })), {
    userIds: [],
    sort: "latestEdit",
  })
}

const selected = dailyReportSearchParams(
  new URLSearchParams("cursor=stale&keep=yes"),
  { userIds: ["B", "A"], sort: "latestReply" }
)
assert.equal(selected.get("cursor"), null)
assert.equal(selected.get("keep"), "yes")
assert.deepEqual(parseDailyReportFilters(selected), {
  userIds: ["A", "B"],
  sort: "latestReply",
})
const cleared = dailyReportSearchParams(selected, {
  userIds: [],
  sort: "latestReply",
})
assert.equal(cleared.has("userIds"), false)
assert.equal(cleared.get("sort"), "latestReply")
console.log("Daily reports category, author search and filter URL tests passed")
