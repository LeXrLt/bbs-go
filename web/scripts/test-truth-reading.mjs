import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import {
  calendarDateToLocalDate,
  localDateToCalendarDate,
} from "../lib/calendar/index.ts"
import { truthContext } from "../lib/truth-context.ts"

const old = "保留旧帖中的背景文字。\n第二段。"
const date = "2024-05-03 09:20 北京时间"
const references = [
  ["特朗普旧帖", "https://truthsocial.com/@realDonaldTrump/123"],
  ["特朗普此前自转", "https://truthsocial.com/@realDonaldTrump/456"],
  [
    "美联储",
    "https://www.federalreserve.gov/newsevents/pressreleases/monetary20240501a.htm",
  ],
  ["联合国新闻", "https://news.un.org/en/story/2024/05/1234567"],
  ["PBS News Hour", "https://www.pbs.org/newshour/politics/example"],
  ["英国政府", "https://www.gov.uk/government/news/example"],
  [
    "美国联邦公报",
    "https://www.federalregister.gov/documents/2024/05/01/2024-10000/example",
    "2024-05-01 刊登",
  ],
]
const pairs = references.map(
  ([origin, url, when = date]) =>
    `${origin} · ${when} · Title · example\r\n${url}`
)
assert.deepEqual(truthContext([old, ...pairs].join("\n")), {
  background: old,
  citations: references.map(([origin, url, when = date]) => ({
    origin,
    url,
    title: "Title · example",
    date: when,
  })),
})
for (const empty of [null, undefined, ""])
  assert.deepEqual(truthContext(empty), { background: "", citations: [] })
for (const text of [
  old,
  pairs[0].replace("https:", "javascript:"),
  pairs[0].replace(".com/", ".com.evil.test/"),
  pairs[0].replace(".com/", ".com@evil.test/"),
  pairs[0].replace("特朗普旧帖", "美联储"),
  pairs[0].replace("特朗普旧帖", "__proto__"),
  pairs[0].replace(date, "2024-05-01 刊登"),
  pairs[0] + "?redirect=bad",
]) {
  assert.deepEqual(truthContext(text), {
    background: text.replaceAll("\r\n", "\n"),
    citations: [],
  })
}
const component = (name) =>
  readFileSync(
    new URL(`../components/truth/${name}.tsx`, import.meta.url),
    "utf8"
  )
const article = component("post")
const page = component("truth-page")
assert.doesNotMatch(
  article + page,
  /\.summary\b|\.archive_url\b|中文摘要|仅依据本帖|查看完整译文/
)
assert.match(
  article,
  /className="tr-translation">\{a.translation\}[\s\S]*className="tr-original" url=\{p.url\}/
)

// Browsing a month is not a date selection. Only a new day may load the feed.
const picker = page.match(/<Calendar\s[\s\S]*?\/>/)?.[0] ?? ""
assert.doesNotMatch(picker, /onMonthChange=|onPrevClick=|onNextClick=/)
assert.match(picker, /onSelect=\{[\s\S]*?nav\("\/truth\?end=/)
for (const day of ["2023-12-31", "2024-01-01", "2024-01-31", "2024-02-29"]) {
  assert.equal(localDateToCalendarDate(calendarDateToLocalDate(day)), day)
}
console.log("Truth reading tests passed")
