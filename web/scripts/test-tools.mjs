import assert from "node:assert/strict"
import { sandboxDocument, maxToolBytes } from "../lib/tool-sandbox.ts"
import { siteDestination } from "../lib/site.ts"
import {
  addRecentToolId,
  filterTools,
  orderToolsByRecent,
} from "../lib/tools.ts"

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
  id: "shared",
  title: "Calendar",
  summary: "财报日期",
  url: "/calendar",
  author: { nickname: "Alex" },
  mine: false,
  hidden: false,
}
const mine = {
  ...shared,
  id: "mine",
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

const categorized = [
  { ...shared, categoryId: 11 },
  { ...mine, categoryId: 22 },
  { ...hidden, categoryId: 11 },
  { ...mine, categoryId: 0 },
]
assert.deepEqual(filterTools(categorized, "all", "", 11), [categorized[0]])
assert.deepEqual(filterTools(categorized, "all", "财报", 22), [])
assert.deepEqual(filterTools(categorized, "mine", "回购", 22), [categorized[1]])
assert.deepEqual(filterTools(categorized, "mine", "", 0), [categorized[3]])
assert.deepEqual(filterTools(categorized, "hidden", "", 11), [categorized[2]])
assert.equal(filterTools(categorized, "all", "", null).length, 3)
console.log("Category, visibility and search filters work together")

// A tool may contain any markup. It must remain a single srcdoc attribute,
// including quotes, entities, and markup that looks like the enclosing frame.
const source = `<!doctype html><html lang="zh"><p>&quot; &amp; 你好</p></iframe><script>calc()</script></html>`
const sandbox = sandboxDocument(source)
assert.equal(maxToolBytes, 10 * 1024 * 1024)
assert.equal(sandbox.match(/<iframe\b/g)?.length, 1)
assert.equal(sandbox.match(/<\/iframe>/g)?.length, 1)
assert.match(sandbox, /sandbox="allow-scripts"/)
assert.doesNotMatch(
  sandbox,
  /allow-same-origin|allow-popups|allow-top-navigation|<script>/
)
for (const rule of [
  "default-src",
  "connect-src",
  "frame-src",
  "form-action",
  "base-uri",
]) {
  assert.ok(sandbox.includes(`${rule} 'none'`), rule)
}
const encoded = sandbox.match(/srcdoc="([^"<>]*)"/)?.[1]
assert.equal(
  encoded
    ?.replaceAll("&gt;", ">")
    .replaceAll("&lt;", "<")
    .replaceAll("&quot;", '"')
    .replaceAll("&amp;", "&"),
  source
)
console.log("Hosted tool sandbox restrictions and srcdoc encoding passed")

assert.deepEqual(filterTools(categorized, "recent", "", 22, [mine.id]), [
  categorized[1],
])
assert.deepEqual(
  filterTools(categorized, "recent", "财报", null, [mine.id]),
  []
)
assert.deepEqual(addRecentToolId(["a", "b"], "b"), ["b", "a"])
assert.deepEqual(orderToolsByRecent([shared, mine], [mine.id, shared.id]), [
  mine,
  shared,
])
console.log("Recent tool history filters and ordering work")
