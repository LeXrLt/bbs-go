import assert from "node:assert/strict"

import { siteLogoHref } from "../lib/site.ts"

for (const value of [undefined, "", "  ", "/"]) {
  assert.equal(siteLogoHref(value), "/")
}

assert.equal(siteLogoHref(" /topics/category/19 "), "/topics/category/19")
assert.equal(
  siteLogoHref("/topics/category/newest?roleName=用户#today"),
  "/topics/category/newest?roleName=%E7%94%A8%E6%88%B7#today"
)
assert.equal(
  siteLogoHref("HTTPS://example.com/news?a=1#today"),
  "https://example.com/news?a=1#today"
)

for (const link of [
  "topics/category/19",
  "//example.com",
  "/\\example.com",
  "/%2Fexample.com",
  "/%5Cexample.com",
  "/a/..//example.com",
  "/\t/example.com",
  "javascript:alert(1)",
  "data:text/html,hello",
  "http://example.com",
  "https:///bad",
  "https://example.com:99999",
  "https://user@example.com",
]) {
  assert.equal(siteLogoHref(link), null, link)
}

console.log("site logo link tests passed")
