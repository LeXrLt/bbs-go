import * as React from "react"
import { LoaderCircle } from "lucide-react"
import { useLocation, useNavigate, useNavigation } from "react-router"

import type { DailyReportRouteData } from "@/app/route-helpers/loaders"
import { EmptyState } from "@/components/common/empty-state"
import { LoadMore } from "@/components/common/load-more"
import { MainShell } from "@/components/layout/main-shell"
import { DailyReportAuthorFilter } from "@/components/topic/daily-report-author-filter"
import { TopicListItem } from "@/components/topic/topic-list-item"
import { TopicsNavContent } from "@/components/topic/topics-nav-content"
import { apiFetch } from "@/lib/api/client"
import type { PageData, Topic } from "@/lib/api/types"
import {
  dailyReportSearchParams,
  parseDailyReportFilters,
} from "@/lib/daily-reports"
import { useI18n } from "@/lib/i18n/provider"
import { useDocumentTitle } from "@/lib/use-document-title"

export function DailyReportPage({ data }: { data: DailyReportRouteData }) {
  const { t } = useI18n()
  const location = useLocation()
  const navigate = useNavigate()
  const navigation = useNavigation()
  const pending = navigation.location?.pathname === location.pathname
  const currentSearch = pending ? navigation.location!.search : location.search
  const filters = parseDailyReportFilters(new URLSearchParams(currentSearch))
  const desiredSearch = React.useRef(new URLSearchParams(currentSearch))
  const category = data.category
  const title = category?.name || t("pages.dailyReports.title")
  useDocumentTitle(title)

  React.useEffect(() => {
    desiredSearch.current = new URLSearchParams(currentSearch)
  }, [currentSearch])

  function updateFilters(update: (current: typeof filters) => typeof filters) {
    const next = dailyReportSearchParams(
      desiredSearch.current,
      update(parseDailyReportFilters(desiredSearch.current))
    )
    desiredSearch.current = next
    void navigate({ search: next.toString() }, { preventScrollReset: true })
  }

  const resultsAreCurrent =
    data.filters.sort === filters.sort &&
    data.filters.userIds.join(",") === filters.userIds.join(",")

  return (
    <MainShell>
      {category ? (
        <div className="topics-wrapper">
          <TopicsNavContent
            initialCategories={data.categories}
            currentCategoryId={category.id}
            currentRootCategoryId={category.parentId || category.id}
          />
          <div
            className="topics-main rounded-lg bg-background"
            aria-busy={!resultsAreCurrent}
          >
            <div className="flex min-h-14 items-center gap-2 border-b px-4 py-3">
              <h1 className="text-base font-semibold">{title}</h1>
              <div className="flex min-w-0 flex-1 items-center justify-end gap-2">
                <DailyReportAuthorFilter
                  authors={data.authors}
                  userIds={filters.userIds}
                  onApply={(userIds) =>
                    updateFilters((current) => ({ ...current, userIds }))
                  }
                />
                <select
                  className="h-8 max-w-full shrink-0 rounded-md border bg-background px-2 text-sm"
                  aria-label={t("pages.dailyReports.sort")}
                  value={filters.sort}
                  onChange={(event) =>
                    updateFilters((current) => ({
                      ...current,
                      sort: event.target.value,
                    }))
                  }
                >
                  <option value="latestEdit">
                    {t("pages.topics.filterLatestEdit")}
                  </option>
                  <option value="latestReply">
                    {t("pages.topics.filterLatestReply")}
                  </option>
                </select>
              </div>
            </div>
            {!resultsAreCurrent ? (
              <div
                role="status"
                className="flex min-h-48 items-center justify-center text-muted-foreground"
              >
                <LoaderCircle
                  className="size-5 animate-spin"
                  aria-hidden="true"
                />
                <span className="sr-only">{t("common.loadMore.loading")}</span>
              </div>
            ) : (
              <LoadMore<Topic>
                initialItems={data.topics.results}
                initialCursor={data.topics.cursor || ""}
                initialHasMore={data.topics.hasMore}
                autoLoadOnScroll
                resetKey={`daily:${category.id}:${filters.sort}:${filters.userIds.join(",")}`}
                labels={{
                  loadMore: t("common.loadMore.loadMore"),
                  noMore: t("common.loadMore.noMore"),
                }}
                loadPage={({ cursor }) =>
                  apiFetch<PageData<Topic>>("/api/topic/topics", {
                    params: {
                      categoryId: category.id,
                      cursor,
                      sort: filters.sort,
                      userIds: filters.userIds.join(","),
                    },
                  })
                }
                renderItems={(items) => (
                  <ul className="divide-y divide-border">
                    {items.map((topic) => (
                      <TopicListItem
                        key={topic.id}
                        topic={topic}
                        showSticky
                        t={t}
                      />
                    ))}
                  </ul>
                )}
                renderEmpty={() => <EmptyState title={t("common.noData")} />}
              />
            )}
          </div>
        </div>
      ) : (
        <EmptyState title={t("pages.dailyReports.missingCategory")} />
      )}
    </MainShell>
  )
}
