import type { Category } from "./api/types"

export const DAILY_REPORT_CATEGORY_NAME = "\u65e5\u62a5"

export function findDailyReportCategory(
  categories: Category[]
): Category | null {
  const match = categories.find(
    (category) => category.name === DAILY_REPORT_CATEGORY_NAME
  )
  if (match) return match
  for (const category of categories) {
    const child = findDailyReportCategory(category.children || [])
    if (child) return child
  }
  return null
}
