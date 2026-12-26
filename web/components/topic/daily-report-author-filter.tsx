import * as React from "react"
import { ChevronDown, Search } from "lucide-react"

import { UserAvatar } from "@/components/common/avatar"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"
import type { UserSummary } from "@/lib/api/types"
import { filterDailyReportAuthors } from "@/lib/daily-reports"
import { useI18n } from "@/lib/i18n/provider"

type AuthorFilterProps = {
  authors: UserSummary[]
  userIds: string[]
  onApply: (userIds: string[]) => void
}

function authorName(user: UserSummary) {
  return user.nickname || user.username || String(user.id)
}

export function DailyReportAuthorFilter({
  authors,
  userIds,
  onApply,
}: AuthorFilterProps) {
  const { t } = useI18n()
  const [open, setOpen] = React.useState(false)
  const selected =
    userIds.length === 1 &&
    authors.find((user) => String(user.id) === userIds[0])
  const label = selected
    ? authorName(selected)
    : userIds.length
      ? t("pages.dailyReports.selectedUsers", { count: userIds.length })
      : t("pages.dailyReports.allUsers")

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="max-w-48 min-w-0 shrink rounded-md font-normal shadow-none"
          title={label}
        >
          <span className="sr-only">{t("pages.dailyReports.users")}: </span>
          <span className="truncate">{label}</span>
          <ChevronDown
            aria-hidden="true"
            className="size-4 text-muted-foreground"
          />
        </Button>
      </PopoverTrigger>
      <PopoverContent
        align="end"
        collisionPadding={12}
        aria-label={t("pages.dailyReports.users")}
        className="max-h-[var(--radix-popover-content-available-height)] max-w-[calc(100vw-24px)] gap-0 p-0"
      >
        <AuthorPicker
          authors={authors}
          userIds={userIds}
          onApply={(next) => {
            setOpen(false)
            if (next.join(",") !== userIds.join(",")) onApply(next)
          }}
        />
      </PopoverContent>
    </Popover>
  )
}

// The popover unmounts this draft on dismissal, leaving the URL unchanged.
function AuthorPicker({ authors, userIds, onApply }: AuthorFilterProps) {
  const { t } = useI18n()
  const [search, setSearch] = React.useState("")
  const [draft, setDraft] = React.useState(userIds)
  const matches = filterDailyReportAuthors(authors, search)

  return (
    <>
      <div className="relative m-3">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground"
        />
        <Input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder={t("pages.dailyReports.searchUsers")}
          aria-label={t("pages.dailyReports.searchUsers")}
          className="h-9 pl-8"
        />
      </div>
      <div className="max-h-72 min-h-0 overflow-y-auto overscroll-contain px-2 pb-2">
        {matches.map((user) => {
          const id = String(user.id)
          const checked = draft.includes(id)
          return (
            <label
              key={id}
              htmlFor={`daily-author-${id}`}
              className="flex min-h-11 cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 hover:bg-muted/60 has-[[data-state=checked]]:bg-accent"
            >
              <Checkbox
                id={`daily-author-${id}`}
                checked={checked}
                disabled={!checked && draft.length >= 100}
                onCheckedChange={(value) =>
                  setDraft((current) =>
                    value === true
                      ? [...current, id]
                      : current.filter((item) => item !== id)
                  )
                }
              />
              <UserAvatar user={user} size={28} linkToProfile={false} />
              <span className="min-w-0 text-sm break-words">
                {authorName(user)}
              </span>
            </label>
          )
        })}
        {!matches.length ? (
          <p
            className="px-2 py-4 text-center text-sm text-muted-foreground"
            role="status"
          >
            {t("pages.dailyReports.noUsers")}
          </p>
        ) : null}
      </div>
      <div className="flex shrink-0 items-center justify-between border-t p-2">
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={!draft.length}
          onClick={() => setDraft([])}
        >
          {t("pages.dailyReports.clearUsers")}
        </Button>
        {draft.length > 0 ? (
          <span className="text-xs text-muted-foreground" aria-live="polite">
            {t("pages.dailyReports.selectedUsers", { count: draft.length })}
          </span>
        ) : null}
        <Button
          type="button"
          size="sm"
          onClick={() => onApply([...draft].sort())}
        >
          {t("common.confirm")}
        </Button>
      </div>
    </>
  )
}
