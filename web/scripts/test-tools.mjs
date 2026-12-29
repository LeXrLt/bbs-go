import assert from "node:assert/strict"
import { siteDestination } from "../lib/site.ts"
import { filterTools } from "../lib/tools.ts"

for (const value of [
  "",
  " ",
  "javascript:alert(1)",
  "http://example.org",
  "//example.org",
  "/%2fexample.org",
  "https://user:pass@example.org",
]) {
  assert.equal(siteDestination(value), null)
}
assert.equal(siteDestination(" /daily-review#prosus "), "/daily-review#prosus")
assert.equal(
  siteDestination("https://example.org/news?q=1"),
  "https://example.org/news?q=1"
)

const shared = {
  title: "Calendar",
  summary: "财报日期",
  url: "/calendar",
  author: { nickname: "Alex" },
  mine: false,
  hidden: false,
}
const mine = {
  ...shared,
  title: "复盘",
  summary: "回购",
  url: "/daily-review",
  author: { nickname: "同事" },
  mine: true,
}
const hidden = { ...mine, hidden: true }
const tools = [shared, mine, hidden]
assert.deepEqual(filterTools(tools, "all", ""), [shared, mine])
assert.deepEqual(filterTools(tools, "mine", ""), [mine, hidden])
assert.deepEqual(filterTools(tools, "hidden", ""), [hidden])
assert.deepEqual(filterTools(tools, "all", "  aLEX "), [shared])
assert.deepEqual(filterTools(tools, "all", "财报"), [shared])
assert.deepEqual(filterTools(tools, "all", "复盘"), [mine])
assert.deepEqual(filterTools(tools, "all", "daily-review"), [mine])
assert.deepEqual(filterTools(tools, "mine", "calendar"), [])
console.log("Tool visibility filters, member search and link validation passed")
