import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { resolve } from "node:path"

import { addCalendarDays, calendarToday } from "../lib/calendar/index.ts"

assert.equal(calendarToday(new Date("2026-10-27T15:59:59Z")), "2026-10-27")
assert.equal(calendarToday(new Date("2026-10-27T16:00:00Z")), "2026-10-28")
assert.equal(addCalendarDays("2026-10-31", 1), "2026-11-01")
assert.equal(
  addCalendarDays(calendarToday(new Date("2026-11-01T02:00:00Z")), -1),
  "2026-10-31"
)

const repoRoot = resolve(import.meta.dirname, "../..")
const routeSource = readFileSync(
  resolve(repoRoot, "web/app/routes/daily-review.tsx"),
  "utf8"
)
const apiSource = readFileSync(
  resolve(repoRoot, "web/lib/api/daily-review.ts"),
  "utf8"
)
const pageSource = readFileSync(
  resolve(repoRoot, "web/components/daily-review/daily-review-page.tsx"),
  "utf8"
)
const dateSource = readFileSync(
  resolve(repoRoot, "web/lib/daily-review.ts"),
  "utf8"
)

assert.match(routeSource, /export async function loader/)
assert.match(routeSource, /export async function clientLoader/)
assert.match(routeSource, /loadCategories\(request\)/)
assert.match(apiSource, /\/api\/daily-review\/dashboard/)
assert.match(apiSource, /\/api\/daily-review\/dates/)
assert.match(
  apiSource,
  /\/api\/daily-review\/report\/\$\{encodeURIComponent\(kind\)\}/
)
assert.deepEqual(
  Array.from(
    apiSource.matchAll(
      /"(shareholding|announcements|movers|focus|buybacks|shorts|prosus)"/g
    ),
    (match) => match[1]
  ),
  ["focus", "shareholding", "announcements", "movers", "buybacks", "shorts", "prosus"]
)
assert.match(pageSource, /prosus: ChartPieIcon/)
assert.match(pageSource, /total=\{data\.dashboard\.sections\.length\}/)
assert.match(pageSource, /String\(total\)\.padStart/)
assert.match(pageSource, /data\.dashboard\.sections\.map/)
assert.match(pageSource, /dailyReviewSearchParams/)
assert.match(
  pageSource,
  /<TopicsNavContent initialCategories=\{data\.categories\}/
)
assert.match(pageSource, /html=\{report\.content_html\}/)
assert.match(pageSource, /section\.kind === "announcements"/)
assert.match(pageSource, /function AnnouncementReviewContent/)
assert.match(pageSource, /function FocusReviewContent/)
assert.match(pageSource, /function TableReviewContent/)
assert.match(pageSource, /new DOMParser\(\)/)
assert.match(
  pageSource,
  /group\.title === "值得关注" \|\| group\.title === "其他跟踪事项"/
)
assert.match(pageSource, /<AnnouncementReadingTable group=\{group\}/)
assert.match(pageSource, /titleHtml: titleValue\.html/)
assert.match(pageSource, /html=\{entry\.titleHtml\}/)

const readingTableSource = pageSource.slice(
  pageSource.indexOf("function AnnouncementReadingTable"),
  pageSource.indexOf("function AnnouncementReviewContent")
)
assert.match(readingTableSource, /daily-review-announcement-reading-table/)
assert.doesNotMatch(readingTableSource, /aria-expanded|setExpandedIds|ChevronDownIcon/)
assert.match(readingTableSource, /supplementaryFields\.map/)

assert.match(pageSource, /daily-review-announcement-table/)
assert.match(pageSource, /daily-review-announcement-main-row/)
assert.match(pageSource, /daily-review-announcement-secondary/)
assert.match(pageSource, /marketCapShort/)
assert.match(pageSource, /coreContentShort/)
assert.match(pageSource, /followUpShort/)
assert.match(pageSource, /daily-review-focus-table/)
assert.match(pageSource, /setExpandedIds/)
assert.doesNotMatch(pageSource, /<details/)
assert.doesNotMatch(
  pageSource,
  /iframe|daily-review-dashboard|127\.0\.0\.1:8089/
)
assert.doesNotMatch(pageSource, /markdown/i)
assert.match(dateSource, /isCalendarDate\(value\) && value <= today/)
assert.match(dateSource, /const defaultDate = addDailyReviewDays\(today, -1\)/)
assert.match(dateSource, /value : defaultDate/)
assert.match(dateSource, /next\.set\("date", query\.date\)/)

console.log("daily review route, date, and seven-section contracts passed")
