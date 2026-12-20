import { useEffect, useRef, useState } from "react"
import { useNavigate, useRevalidator } from "react-router"
import { zhCN } from "date-fns/locale"
import {
  CalendarDays,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  Expand,
  FileText,
  Hash,
  Images,
  Menu,
  Pencil,
  Quote,
  RefreshCw,
  Repeat2,
  Search,
  SlidersHorizontal,
  Star,
  X,
} from "lucide-react"
import { toast } from "sonner"
import { cn } from "@/lib/utils"
import { useCurrentUser } from "@/components/app/app-provider"
import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { Calendar } from "@/components/ui/calendar"
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover"
import {
  addCalendarDays,
  calendarDateToLocalDate,
  calendarToday,
  localDateToCalendarDate,
} from "@/lib/calendar"
import type { TruthPost, PostKind } from "@/lib/api/truth"
import {
  Profile,
  Save,
  Thumb,
  Article,
  dayOf,
  timeOf,
  kinds,
  title,
  stamp,
} from "./post"

const defaultPrefs = {
  merge: true,
  hideRepost: false,
  hideSource: false,
  marks: [] as string[],
}
type Prefs = typeof defaultPrefs
type Panel = "rules" | "brief" | "full" | "menu" | null
const icons = { original: Pencil, quote: Quote, repost: Repeat2 }
const tabs = ["all", "original", "quote", "repost"] as const
function readPrefs(key: string): Prefs {
  try {
    const v = JSON.parse(localStorage.getItem(key) || "{}")
    return {
      merge: v.merge !== false,
      hideRepost: v.hideRepost === true,
      hideSource: v.hideSource === true,
      marks: Array.isArray(v.marks)
        ? v.marks.filter((s: unknown) => typeof s === "string")
        : [],
    }
  } catch {
    return defaultPrefs
  }
}
function byDay(items: TruthPost[]) {
  const result = new Map<string, TruthPost[]>()
  for (const p of items) {
    const date = dayOf(p)
    if (!result.has(date)) result.set(date, [])
    result.get(date)?.push(p)
  }
  return result
}
function clusters(posts: TruthPost[], merge: boolean) {
  const groups: TruthPost[][] = []
  const pure = (p: TruthPost) => !p.analysis && p.media.length > 0 && !p.content
  for (const p of posts) {
    const last = groups.at(-1)
    if (merge && pure(p) && last && pure(last[0])) last.push(p)
    else groups.push([p])
  }
  return groups
}
function dateLabel(day: string) {
  return new Intl.DateTimeFormat("zh-CN", {
    month: "long",
    day: "numeric",
    weekday: "short",
    timeZone: "UTC",
  }).format(new Date(day))
}
function FeedRow({
  post: p,
  active,
  saved,
  onOpen,
  onSave,
}: {
  post: TruthPost
  active: boolean
  saved: boolean
  onOpen: () => void
  onSave: () => void
}) {
  const Icon = icons[p.post_type]
  return (
    <div className={cn("tr-item", active && "is-selected")} data-post={p.id}>
      <button
        className="tr-open"
        onClick={onOpen}
        aria-current={active ? "true" : undefined}
      >
        <span className="tr-meta">
          {timeOf(p)}
          <i>·</i>
          <Icon />
          {kinds[p.post_type]}
          {p.analysis?.important && (
            <em>
              <Star fill="currentColor" />
              重点
            </em>
          )}
        </span>
        <span className="tr-text">
          <span>
            <strong>{title(p)}</strong>
            {!!p.analysis?.tags?.length && (
              <span className="tr-tags">
                {p.analysis.tags.map((t) => "# " + t).join("　")}
              </span>
            )}
          </span>
          {!!p.media.length && <Thumb post={p} />}
        </span>
      </button>
      <Save active={saved} onClick={onSave} />
    </div>
  )
}

export function TruthPage({
  end,
  items,
  error,
}: {
  end: string
  items: TruthPost[]
  error: boolean
}) {
  const user = useCurrentUser()
  const prefKey = `truth:${user?.id}`
  const [prefs, setPrefs] = useState(defaultPrefs)
  useEffect(() => {
    setPrefs(readPrefs(prefKey))
  }, [prefKey])
  function update(change: Partial<Prefs>) {
    const next = { ...prefs, ...change }
    setPrefs(next)
    try {
      localStorage.setItem(prefKey, JSON.stringify(next))
    } catch {
      toast.error("无法保存浏览器偏好")
    }
  }
  function save(p: TruthPost) {
    update({
      marks: prefs.marks.includes(p.id)
        ? prefs.marks.filter((id) => id !== p.id)
        : [...prefs.marks, p.id],
    })
  }
  const nav = useNavigate()
  const refresh = useRevalidator()
  const search = useRef<HTMLInputElement>(null)
  const feed = useRef<HTMLDivElement>(null)
  const [q, query] = useState("")
  const [tag, setTag] = useState("")
  const [tab, setTab] = useState<PostKind | "all">("all")
  const [important, focus] = useState(false)
  const [saved, bookmarks] = useState(false)
  const [panel, open] = useState<Panel>(null)
  const [id, select] = useState("")
  const [expanded, expand] = useState<string[]>([])
  const [mobile, detail] = useState(false)
  const [brief, setBrief] = useState("")
  const visible = items.filter(
    (p) =>
      !(prefs.hideRepost && p.post_type === "repost") &&
      !(prefs.hideSource && !p.analysis)
  )
  const days = byDay(visible)
  const briefDay = days.has(brief) ? brief : dayOfSafe(visible[0])
  const topics = new Map<string, number>()
  for (const p of visible)
    for (const t of p.analysis?.tags || [])
      topics.set(t, (topics.get(t) || 0) + 1)
  const sorted = Array.from(topics).sort((a, b) => b[1] - a[1])
  const keyword = q.toLowerCase().trim()
  const matched = visible.filter(
    (p) =>
      (!tag || p.analysis?.tags?.includes(tag)) &&
      (!important || p.analysis?.important) &&
      (!saved || prefs.marks.includes(p.id)) &&
      (!keyword ||
        [
          p.content,
          p.reference_text,
          p.analysis?.title,
          p.analysis?.translation,
          p.analysis?.meaning,
          p.analysis?.context,
          p.analysis?.stance,
          p.analysis?.entities,
          p.analysis?.tags,
        ]
          .join(" ")
          .toLowerCase()
          .includes(keyword))
  )
  const posts = matched.filter((p) => tab === "all" || p.post_type === tab)
  const index = Math.max(
    0,
    posts.findIndex((p) => p.id === id)
  )
  const post = posts[index]
  const endDay = end || calendarToday()
  const selectedDay = calendarDateToLocalDate(endDay)
  const dates = Array.from({ length: 14 }, (_, i) =>
    addCalendarDays(endDay, i - 13)
  )
  const max = Math.max(1, ...Array.from(days.values(), (arr) => arr.length))
  function reset() {
    query("")
    setTag("")
    setTab("all")
    focus(false)
    bookmarks(false)
    select("")
    feed.current?.scrollTo(0, 0)
  }
  function choose(p: TruthPost, scroll = false) {
    select(p.id)
    open(null)
    const narrow = window.matchMedia("(max-width: 900px)").matches
    detail(narrow)
    if (narrow) {
      requestAnimationFrame(() => window.scrollTo(0, 0))
    } else if (scroll)
      requestAnimationFrame(() =>
        feed.current
          ?.querySelector(`[data-post="${p.id}"]`)
          ?.scrollIntoView({ block: "nearest" })
      )
  }
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (e.key === "/" && !panel && !(e.target instanceof HTMLInputElement)) {
        e.preventDefault()
        detail(false)
        requestAnimationFrame(() => search.current?.focus())
      }
    }
    document.addEventListener("keydown", key)
    return () => document.removeEventListener("keydown", key)
  }, [panel])
  const sidebar = (
    <div className="tr-sidebar">
      <Profile />
      <div className="tr-topics">
        <h3>主题标签</h3>
        {!sorted.length && <small>所选日期暂无标签</small>}
        {sorted.map(([t]) => (
          <button
            key={t}
            aria-pressed={tag === t}
            onClick={() => {
              setTag(tag === t ? "" : t)
              open(null)
              select("")
              feed.current?.scrollTo(0, 0)
            }}
          >
            <Hash />
            {t}
          </button>
        ))}
      </div>
      <button className="tr-tool" onClick={() => open("brief")}>
        <FileText />
        <span>
          每日简报<small>按日期浏览帖子，点击阅读全文</small>
        </span>
        <ChevronRight />
      </button>
      <button className="tr-tool" onClick={() => open("rules")}>
        <SlidersHorizontal />
        <span>
          过滤规则<small>设置默认隐藏的内容</small>
        </span>
        <ChevronRight />
      </button>
      <div className="tr-chart">
        <div className="tr-row">
          <strong>每日帖数</strong>
          <small>共 {visible.length} 条</small>
        </div>
        <div className="tr-bars">
          {dates.map((d) => {
            const count = days.get(d)?.length || 0
            return (
              <button
                key={d}
                disabled={!count}
                title={`${d} · ${count} 条`}
                style={{ height: `${Math.max(3, (count * 100) / max)}%` }}
                onClick={() => {
                  setBrief(d)
                  open("brief")
                }}
              />
            )
          })}
        </div>
        <div className="tr-row">
          <small>{dates[0].slice(5).replace("-", ".")}</small>
          <small>{endDay.slice(5).replace("-", ".")}</small>
        </div>
      </div>
      <button
        className="tr-latest"
        onClick={() => {
          open(null)
          reset()
          detail(false)
          nav("/truth")
        }}
      >
        <RefreshCw />
        回到最新
        <span>
          {items[0] && stamp(items[0]).slice(5, 16).replace("-", "/")}
        </span>
      </button>
    </div>
  )
  function row(p: TruthPost) {
    return (
      <FeedRow
        key={p.id}
        post={p}
        active={p.id === post?.id}
        saved={prefs.marks.includes(p.id)}
        onOpen={() => choose(p)}
        onSave={() => save(p)}
      />
    )
  }
  const active = !!(
    tag ||
    important ||
    saved ||
    prefs.hideSource ||
    prefs.hideRepost
  )
  return (
    <main className="tr-wrap">
      <div className={cn("tr-board", mobile && post && "tr-reading")}>
        <aside>{sidebar}</aside>
        <section className="tr-center">
          <div className="tr-head">
            <button
              className="tr-menu"
              aria-label="打开菜单"
              onClick={() => open("menu")}
            >
              <Menu />
            </button>
            <h1>Truth Social</h1>
            <label className="tr-search">
              <Search />
              <input
                ref={search}
                value={q}
                type="search"
                placeholder="搜帖文、人物或公司"
                aria-label="搜索本期帖子"
                onChange={(e) => {
                  query(e.target.value)
                  select("")
                  feed.current?.scrollTo(0, 0)
                }}
              />
              <kbd>/</kbd>
            </label>
            <button
              className="tr-filter"
              aria-pressed={active}
              onClick={() => open("rules")}
            >
              <SlidersHorizontal />
              筛选
            </button>
          </div>
          <div className="tr-tabs">
            {tabs.map((t) => (
              <button
                key={t}
                aria-pressed={tab === t}
                onClick={() => {
                  setTab(t)
                  select("")
                  feed.current?.scrollTo(0, 0)
                }}
              >
                {t === "all" ? "全部" : kinds[t]}{" "}
                <span>
                  {t === "all"
                    ? matched.length
                    : matched.filter((p) => p.post_type === t).length}
                </span>
              </button>
            ))}
            <button
              className="tr-switch"
              role="switch"
              aria-label="合并纯媒体帖"
              aria-checked={prefs.merge}
              onClick={() => update({ merge: !prefs.merge })}
            >
              合并纯媒体帖
              <i />
            </button>
          </div>
          {active && (
            <div className="tr-chips">
              {tag && (
                <button onClick={() => setTag("")}>
                  # {tag}
                  <X />
                </button>
              )}
              {important && (
                <button onClick={() => focus(false)}>
                  仅重点
                  <X />
                </button>
              )}
              {saved && (
                <button onClick={() => bookmarks(false)}>
                  仅书签
                  <X />
                </button>
              )}
              {(prefs.hideRepost || prefs.hideSource) && (
                <button
                  onClick={() =>
                    update({ hideRepost: false, hideSource: false })
                  }
                >
                  已隐藏部分帖子
                  <X />
                </button>
              )}
            </div>
          )}
          <div className="tr-feed" ref={feed}>
            {error ? (
              <div className="tr-empty">
                读取失败，请检查登录状态。
                <button onClick={() => refresh.revalidate()}>重新加载</button>
              </div>
            ) : !posts.length ? (
              <div className="tr-empty">
                {items.length
                  ? "没有符合条件的帖子"
                  : "此时间段暂无已发布的帖子"}
                <button onClick={() => open("rules")}>调整筛选或日期</button>
              </div>
            ) : (
              Array.from(byDay(posts)).map(([day, arr]) => (
                <div key={day}>
                  <div className="tr-day">
                    {dateLabel(day)}
                    <span>
                      <Clock />
                      北京时间
                    </span>
                  </div>
                  {clusters(arr, prefs.merge).map((group) => {
                    const first = group[0]
                    if (group.length === 1) return row(first)
                    const shown = expanded.includes(first.id)
                    return (
                      <div key={first.id}>
                        <button
                          className="tr-cluster"
                          data-post={
                            group.some((p) => p.id === post.id)
                              ? post.id
                              : undefined
                          }
                          onClick={() =>
                            expand(
                              shown
                                ? expanded.filter((i) => i !== first.id)
                                : [...expanded, first.id]
                            )
                          }
                          aria-expanded={shown}
                        >
                          <span className="tr-meta">
                            <Images />
                            纯媒体帖　{timeOf(first)} –{" "}
                            {timeOf(group[group.length - 1])}
                            <span>
                              {shown ? "收起" : `展开 ${group.length} 条`}{" "}
                              {shown ? "⌃" : "⌄"}
                            </span>
                          </span>
                          {!shown && (
                            <span className="tr-tiles">
                              {group.slice(0, 6).map((p, i) => (
                                <Thumb
                                  key={p.id}
                                  post={p}
                                  extra={
                                    i === 5 && group.length > 6
                                      ? group.length - 5
                                      : 0
                                  }
                                />
                              ))}
                            </span>
                          )}
                        </button>
                        {shown && group.map(row)}
                      </div>
                    )
                  })}
                </div>
              ))
            )}
          </div>
        </section>
        <section className="tr-detail">
          {post ? (
            <>
              <div className="tr-toolbar">
                <button className="tr-back" onClick={() => detail(false)}>
                  <ChevronLeft />
                  返回列表
                </button>
                <h2>帖子详情</h2>
                <button
                  aria-label="复制原帖链接"
                  onClick={async () => {
                    try {
                      await navigator.clipboard.writeText(post.url)
                      toast.success("已复制原帖链接")
                    } catch {
                      toast.error("复制失败，请使用原帖按钮")
                    }
                  }}
                >
                  <Copy />
                </button>
                <Save
                  active={prefs.marks.includes(post.id)}
                  onClick={() => save(post)}
                />
                <button aria-label="展开阅读" onClick={() => open("full")}>
                  <Expand />
                </button>
              </div>
              <Article post={post} key={post.id} />
              <div className="tr-nav">
                <button
                  disabled={index === 0}
                  onClick={() => choose(posts[index - 1], true)}
                >
                  <ChevronLeft />
                  上一篇
                </button>
                <button
                  disabled={index + 1 === posts.length}
                  onClick={() => choose(posts[index + 1], true)}
                >
                  下一篇
                  <ChevronRight />
                </button>
                <button onClick={() => open("full")}>
                  <Expand />
                  {post.analysis ? "展开完整分析" : "查看原帖资料"}
                </button>
              </div>
            </>
          ) : (
            <div className="tr-empty">选择一条帖子查看详情</div>
          )}
        </section>
      </div>
      <Sheet
        open={panel === "menu" || panel === "full"}
        onOpenChange={(v) => {
          if (!v) open(null)
        }}
      >
        <SheetContent
          aria-describedby={undefined}
          side={panel === "menu" ? "left" : "right"}
          className="tr-drawer"
          data-menu={panel === "menu"}
        >
          <SheetTitle>
            {panel === "menu" ? "Truth Social" : post && title(post)}
          </SheetTitle>
          {panel === "menu" ? sidebar : post && <Article post={post} full />}
        </SheetContent>
      </Sheet>
      <Dialog
        open={panel === "rules" || panel === "brief"}
        onOpenChange={(v) => {
          if (!v) open(null)
        }}
      >
        <DialogContent aria-describedby={undefined} className="tr-modal">
          <DialogTitle>
            {panel === "rules" ? "筛选与过滤规则" : "每日简报"}
          </DialogTitle>
          {panel === "rules" ? (
            <>
              <Popover>
                <PopoverTrigger className="tr-row text-left">
                  <CalendarDays />
                  截至日期 · 北京时间
                  <span className="tr-date">
                    {endDay}
                    <ChevronDown />
                  </span>
                </PopoverTrigger>
                <PopoverContent
                  aria-label="选择截至日期（北京时间）"
                  className="max-h-(--radix-popover-content-available-height) w-auto overflow-y-auto p-0"
                  align="end"
                  collisionPadding={8}
                >
                  <Calendar
                    mode="single"
                    required
                    autoFocus
                    fixedWeeks
                    locale={zhCN}
                    labels={{
                      labelPrevious: () => "上个月",
                      labelNext: () => "下个月",
                    }}
                    today={calendarDateToLocalDate(calendarToday())}
                    defaultMonth={selectedDay}
                    selected={selectedDay}
                    onSelect={(day) => {
                      const date = localDateToCalendarDate(day)
                      open(null)
                      if (date !== endDay) nav("/truth?end=" + date)
                    }}
                  />
                </PopoverContent>
              </Popover>
              <small>
                查看 {dates[0]} 至 {endDay} 的帖子，搜索和统计限于这 14 天。
              </small>
              <label>
                <input
                  type="checkbox"
                  checked={important}
                  onChange={() => focus(!important)}
                />
                仅看重点
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={saved}
                  onChange={() => bookmarks(!saved)}
                />
                仅看已加书签
              </label>
              <strong>在此浏览器记住</strong>
              <label>
                <input
                  type="checkbox"
                  checked={prefs.hideRepost}
                  onChange={() => update({ hideRepost: !prefs.hideRepost })}
                />
                默认隐藏转发
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={prefs.hideSource}
                  onChange={() => update({ hideSource: !prefs.hideSource })}
                />
                默认隐藏仅含来源的帖子
              </label>
              <div className="tr-row">
                <button
                  onClick={() => {
                    reset()
                    update({ hideRepost: false, hideSource: false })
                  }}
                >
                  清除筛选
                </button>
                <button className="tr-confirm" onClick={() => open(null)}>
                  完成
                </button>
              </div>
            </>
          ) : (
            <>
              {days.size ? (
                <>
                  <select
                    aria-label="简报日期"
                    value={briefDay}
                    onChange={(e) => setBrief(e.target.value)}
                  >
                    {Array.from(days.keys()).map((d) => (
                      <option key={d} value={d}>
                        {d} · {days.get(d)?.length} 条
                      </option>
                    ))}
                  </select>
                  {(days.get(briefDay) || []).map((p) => (
                    <button
                      key={p.id}
                      className="tr-digest"
                      onClick={() => {
                        reset()
                        choose(p, true)
                      }}
                    >
                      <strong>
                        {timeOf(p)}　{p.analysis?.important ? "★ " : ""}
                        {title(p)}
                      </strong>
                    </button>
                  ))}
                </>
              ) : (
                <small>暂无可汇总内容</small>
              )}
            </>
          )}
        </DialogContent>
      </Dialog>
    </main>
  )
}
function dayOfSafe(p?: TruthPost) {
  return p ? dayOf(p) : ""
}
