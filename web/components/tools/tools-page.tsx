import * as React from "react"
import {
  ArrowUpRight,
  Ellipsis,
  Eye,
  EyeOff,
  Info,
  LayoutGrid,
  Link2,
  Pencil,
  Plus,
  Search,
  SearchX,
  Settings2,
  Trash2,
  X,
} from "lucide-react"
import { Link, useRevalidator } from "react-router"
import { toast } from "sonner"

import { useCurrentUser } from "@/components/app/app-provider"
import { UserAvatar } from "@/components/common/avatar"
import {
  ConfirmDialog,
  type ConfirmDialogState,
} from "@/components/common/confirm-dialog"
import { MainShell } from "@/components/layout/main-shell"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { ApiError } from "@/lib/api/client"
import {
  deleteTool,
  saveHostedTool,
  saveTool,
  setToolHidden,
  type ToolDirectory,
  type ToolItem,
} from "@/lib/api/tools"
import { userCanAccessDashboard } from "@/lib/auth/roles"
import { useI18n } from "@/lib/i18n/provider"
import { siteDestination } from "@/lib/site"
import {
  addRecentToolId,
  filterTools,
  loadRecentToolIds,
  orderToolsByRecent,
  saveRecentToolIds,
  type ToolView,
} from "@/lib/tools"
import { cn } from "@/lib/utils"

import { ToolEditor } from "./tool-editor"

const tileColors = [
  "bg-primary/10 text-primary",
  "bg-teal-500/10 text-teal-700 dark:text-teal-300",
  "bg-violet-500/10 text-violet-700 dark:text-violet-300",
  "bg-orange-500/10 text-orange-700 dark:text-orange-300",
]

function ToolCard({
  tool,
  category,
  actions,
  onOpen,
}: {
  tool: ToolItem
  category?: string
  actions: React.ReactNode
  onOpen?: () => void
}) {
  const { t, locale } = useI18n()
  const href = siteDestination(tool.url)
  const typeLabel =
    tool.version > 0
      ? tool.artifactType === "bundle"
        ? t("pages.tools.webBundle")
        : t("pages.tools.hostedHTML")
      : t("pages.tools.externalLink")
  const destination =
    tool.version > 0
      ? `${typeLabel} · v${tool.version}`
      : href?.startsWith("/")
        ? `${typeLabel} · ${t("pages.tools.internal")}`
        : href
          ? `${typeLabel} · ${new URL(href).host}`
          : typeLabel
  const initial = Array.from(tool.title)[0]?.toUpperCase()
  const updated = new Date(tool.updateTime)
  return (
    <article className="group relative flex min-w-0 flex-col rounded-xl border bg-card p-5 text-card-foreground transition-colors focus-within:border-primary hover:border-primary/45">
      <div className="flex items-center gap-3">
        <span
          aria-hidden="true"
          className={cn(
            "grid size-11 shrink-0 place-items-center rounded-xl text-xl font-semibold",
            tileColors[tool.id.charCodeAt(0) % tileColors.length]
          )}
        >
          {initial}
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="leading-snug font-semibold [overflow-wrap:anywhere]">
            <a
              href={href ?? undefined}
              target="_blank"
              rel="noopener noreferrer"
              className="group-hover:text-primary after:absolute after:inset-0 after:rounded-xl focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-primary"
              onClick={onOpen}
            >
              {tool.title}
            </a>
          </h2>
          <div
            className="mt-0.5 truncate text-xs text-muted-foreground"
            title={destination}
          >
            {category && (
              <>
                <span className="font-medium text-primary">{category}</span>
                <span className="mx-1.5" aria-hidden>
                  ·
                </span>
              </>
            )}
            {destination}
          </div>
        </div>
        {tool.hidden ? (
          <span className="rounded bg-muted px-2 py-1 text-xs text-muted-foreground">
            {t("pages.tools.hidden")}
          </span>
        ) : (
          <ArrowUpRight
            aria-hidden
            className="size-4 shrink-0 self-start text-muted-foreground group-hover:text-primary"
          />
        )}
      </div>
      <p className="mt-4 mb-5 min-h-11 flex-1 text-sm leading-[1.6] [overflow-wrap:anywhere] whitespace-pre-line text-foreground/75">
        {tool.summary}
      </p>
      <div className="flex items-center gap-2 border-t border-border/70 pt-3 text-xs text-muted-foreground">
        <UserAvatar
          user={tool.author}
          size={22}
          linkToProfile={false}
          className="text-xs"
        />
        <span className="min-w-0 truncate">
          {tool.author.nickname || t("pages.tools.member")}
        </span>
        <time dateTime={updated.toISOString()} className="ml-auto shrink-0">
          {t("pages.tools.updated", {
            date: updated.toLocaleDateString(locale, {
              timeZone: "Asia/Shanghai",
              month: "short",
              day: "numeric",
            }),
          })}
        </time>
        {actions}
      </div>
    </article>
  )
}

type ModerationAction = "remove" | "hide" | "restore"

export function ToolsPage({ data }: { data: ToolDirectory | null }) {
  const { t } = useI18n()
  const user = useCurrentUser()
  const revalidator = useRevalidator()
  const [view, setView] = React.useState<ToolView>("all")
  const [recentIds, setRecentIds] = React.useState<string[]>([])
  const [categoryId, setCategoryId] = React.useState<number | null>(null)
  const [query, setQuery] = React.useState("")
  const [editor, setEditor] = React.useState<{ tool?: ToolItem } | null>(null)
  const [confirm, setConfirm] = React.useState<ConfirmDialogState>(null)
  const [busy, setBusy] = React.useState(false)
  const items = data?.items ?? []

  React.useEffect(() => {
    setRecentIds(user?.id ? loadRecentToolIds(user.id) : [])
  }, [user?.id])
  const canManage = Boolean(data?.canManage)
  const activeView = !canManage && view === "hidden" ? "all" : view
  const views: ToolView[] = canManage
    ? ["all", "recent", "mine", "hidden"]
    : ["all", "recent", "mine"]
  const categories = data?.categories ?? []
  const categoryNames = new Map(categories.map(({ id, name }) => [id, name]))
  const scopedItems = filterTools(items, activeView, "", null, recentIds)
  if (categories.length && scopedItems.some((item) => item.categoryId === 0)) {
    categoryNames.set(0, t("pages.tools.uncategorized"))
  }
  const activeCategory =
    categoryId !== null && categoryNames.has(categoryId) ? categoryId : null
  const filteredResults = filterTools(
    scopedItems,
    activeView,
    query,
    activeCategory,
    recentIds
  )
  const results =
    activeView === "recent"
      ? orderToolsByRecent(filteredResults, recentIds)
      : filteredResults
  const searching = Boolean(query.trim()) || activeCategory !== null

  function markRecentlyUsed(tool: ToolItem) {
    if (!user?.id) return
    const next = addRecentToolId(recentIds, tool.id)
    setRecentIds(next)
    saveRecentToolIds(user.id, next)
  }

  async function run(
    action: () => Promise<void>,
    message: string,
    onSuccess?: () => void
  ) {
    if (busy) return
    setBusy(true)
    try {
      await action()
      onSuccess?.()
      toast.success(message)
      await revalidator.revalidate()
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        toast.error(t("pages.tools.categoryChanged"))
        await revalidator.revalidate()
      } else if (error instanceof ApiError && error.status === 412) {
        toast.error(t("pages.tools.versionChanged"))
        setEditor(null)
        void revalidator.revalidate()
      } else if (error instanceof ApiError && error.status === 413) {
        toast.error(t("pages.tools.fileTooLarge"))
      } else if (error instanceof ApiError && error.status === 400) {
        toast.error(t("pages.tools.invalidInput"))
      } else if (error instanceof ApiError && error.status === 404) {
        toast.error(t("pages.tools.unavailable"))
        setEditor(null)
        void revalidator.revalidate()
      } else {
        toast.error(t("pages.tools.failed"))
      }
    } finally {
      setBusy(false)
    }
  }

  function confirmChange(tool: ToolItem, action: ModerationAction) {
    setConfirm({
      title: t(`pages.tools.${action}`),
      description: t(
        action === "remove" && tool.version > 0
          ? "pages.tools.removeHosted"
          : `pages.tools.${action}Confirm`,
        { title: tool.title }
      ),
      confirmText: t(`pages.tools.${action}`),
      onConfirm: () =>
        void run(
          () =>
            action === "remove"
              ? deleteTool(tool.id)
              : setToolHidden(tool.id, action === "hide"),
          t(`pages.tools.${action}Done`)
        ),
    })
  }
  function actions(tool: ToolItem) {
    if (user?.forbidden || (!tool.mine && !canManage)) return null
    return (
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon-sm"
            className="relative -my-1 -mr-1.5"
            disabled={busy}
            aria-label={`${tool.title} · ${t("common.moreActions")}`}
          >
            <Ellipsis />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          {(tool.mine || !tool.version) && (
            <DropdownMenuItem onSelect={() => setEditor({ tool })}>
              <Pencil />
              {t(tool.version ? "pages.tools.editHosted" : "pages.tools.edit")}
            </DropdownMenuItem>
          )}
          {canManage && (
            <DropdownMenuItem
              onSelect={() =>
                confirmChange(tool, tool.hidden ? "restore" : "hide")
              }
            >
              {tool.hidden ? <Eye /> : <EyeOff />}
              {t(tool.hidden ? "pages.tools.restore" : "pages.tools.hide")}
            </DropdownMenuItem>
          )}
          {tool.mine && (
            <DropdownMenuItem
              variant="destructive"
              onSelect={() => confirmChange(tool, "remove")}
            >
              <Trash2 />
              {t("pages.tools.remove")}
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
    )
  }

  return (
    <MainShell containerClassName="max-w-6xl">
      <div className="pt-3 pb-12 sm:pt-7">
        <div className="flex items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">
            {t("pages.tools.title")}
          </h1>
          <Button
            disabled={!data || busy || user?.forbidden}
            onClick={() => setEditor({})}
            className="px-4"
          >
            <Plus />
            {t("pages.tools.share")}
          </Button>
        </div>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
          <p>{t("pages.tools.subtitle")}</p>
          {canManage && userCanAccessDashboard(user) && (
            <Link
              to="/dashboard/tool-categories"
              className="inline-flex items-center gap-1 hover:text-primary"
            >
              <Settings2 className="size-4" />
              {t("pages.tools.manageCategories")}
            </Link>
          )}
        </div>
        <details className="mt-5 rounded-xl border bg-card/70 px-4 py-3 text-sm">
          <summary className="cursor-pointer font-medium text-foreground marker:text-primary">
            <span className="inline-flex items-center gap-2">
              <Info className="size-4 text-primary" aria-hidden />
              {t("pages.tools.guideTitle")}
            </span>
          </summary>
          <div className="mt-3 grid gap-2 leading-6 text-muted-foreground sm:grid-cols-3">
            <p>{t("pages.tools.guideStep1")}</p>
            <p>{t("pages.tools.guideStep2")}</p>
            <p>{t("pages.tools.guideStep3")}</p>
          </div>
        </details>
        {!data ? (
          <div
            role="alert"
            className="mt-8 space-y-4 rounded-xl bg-card p-10 text-center"
          >
            <p>{t("pages.tools.loadError")}</p>
            <Button
              variant="outline"
              onClick={() => void revalidator.revalidate()}
            >
              {t("pages.tools.retry")}
            </Button>
          </div>
        ) : (
          <>
            <div className="mt-6 flex flex-col-reverse gap-3 border-b border-foreground/10 sm:flex-row sm:items-end sm:justify-between">
              <div className="flex gap-5 overflow-x-auto text-sm sm:gap-7">
                {views.map((key) => (
                  <button
                    key={key}
                    type="button"
                    aria-pressed={activeView === key}
                    onClick={() => setView(key)}
                    className={cn(
                      "flex shrink-0 items-center gap-1.5 border-b-2 py-3 font-medium transition-colors",
                      activeView === key
                        ? "border-primary text-primary"
                        : "border-transparent text-muted-foreground hover:text-foreground"
                    )}
                  >
                    {t(`pages.tools.${key}`)}{" "}
                    <span className="text-xs tabular-nums">
                      {filterTools(items, key, "", null, recentIds).length}
                    </span>
                  </button>
                ))}
              </div>
              <div className="relative sm:mb-2 sm:w-80">
                <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder={t("pages.tools.search")}
                  aria-label={t("pages.tools.search")}
                  className="h-10 bg-card pr-10 pl-9 shadow-none sm:h-9"
                />
                {query && (
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    className="absolute top-1/2 right-1 -translate-y-1/2"
                    aria-label={t("pages.tools.clear")}
                    onClick={() => setQuery("")}
                  >
                    <X />
                  </Button>
                )}
              </div>
            </div>
            {categories.length > 0 && (
              <div
                role="group"
                aria-label={t("pages.tools.category")}
                className="mt-4 flex flex-wrap gap-1.5 text-sm"
              >
                {[
                  [null, t("pages.tools.allCategories")] as const,
                  ...categoryNames,
                ].map(([id, name]) => (
                  <button
                    key={id ?? "all"}
                    type="button"
                    aria-pressed={id === activeCategory}
                    onClick={() => setCategoryId(id)}
                    className={cn(
                      "max-w-full rounded-md px-3 py-1.5 [overflow-wrap:anywhere] transition-colors",
                      id === activeCategory
                        ? "bg-primary/10 font-medium text-primary"
                        : "text-muted-foreground hover:bg-card hover:text-foreground"
                    )}
                  >
                    {name}
                  </button>
                ))}
              </div>
            )}
            {results.length ? (
              <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                {results.map((tool) => (
                  <ToolCard
                    key={tool.id}
                    tool={tool}
                    category={categoryNames.get(tool.categoryId)}
                    actions={actions(tool)}
                    onOpen={() => markRecentlyUsed(tool)}
                  />
                ))}
              </div>
            ) : (
              <div
                role="status"
                className="mt-5 flex min-h-80 flex-col items-center justify-center rounded-xl border bg-card px-6 py-14 text-center"
              >
                <div
                  className="mb-5 flex items-center justify-center text-primary"
                  aria-hidden
                >
                  {searching ? (
                    <SearchX className="size-10" strokeWidth={1.4} />
                  ) : (
                    <>
                      <span className="grid size-12 -rotate-12 place-items-center rounded-xl border border-primary/15 bg-primary/5 text-primary/60">
                        <LayoutGrid />
                      </span>
                      <span className="-ml-3 grid size-14 rotate-6 place-items-center rounded-xl bg-primary text-primary-foreground shadow-sm">
                        <Link2 className="size-7" />
                      </span>
                    </>
                  )}
                </div>
                <h2 className="text-lg font-semibold">
                  {t(
                    searching
                      ? "pages.tools.noMatch"
                      : `pages.tools.empty.${activeView}`
                  )}
                </h2>
                {searching ? (
                  <Button
                    variant="link"
                    onClick={() => {
                      setQuery("")
                      setCategoryId(null)
                    }}
                  >
                    {t(
                      activeCategory === null
                        ? "pages.tools.clear"
                        : "pages.tools.resetFilters"
                    )}
                  </Button>
                ) : (
                  activeView !== "hidden" && (
                    <p className="mt-2 text-sm leading-6 text-muted-foreground">
                      {t("pages.tools.emptyHint")}
                    </p>
                  )
                )}
              </div>
            )}
          </>
        )}
      </div>
      {editor && (
        <ToolEditor
          tool={editor.tool}
          categories={categories}
          initialCategoryId={activeCategory}
          busy={busy}
          onClose={() => setEditor(null)}
          onSave={(draft, upload) =>
            void run(
              () =>
                upload || editor.tool?.version
                  ? saveHostedTool(draft, upload, editor.tool)
                  : saveTool(draft, editor.tool?.id),
              t(editor.tool ? "pages.tools.saved" : "pages.tools.published"),
              () => {
                if (!editor.tool) {
                  setView("mine")
                  setQuery("")
                }
                if (draft.categoryId !== activeCategory) setCategoryId(null)
                setEditor(null)
              }
            )
          }
        />
      )}
      <ConfirmDialog
        state={confirm}
        onOpenChange={(open) => {
          if (!open) setConfirm(null)
        }}
      />
    </MainShell>
  )
}
