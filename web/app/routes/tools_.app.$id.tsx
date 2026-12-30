import * as React from "react"
import {
  ArrowLeft,
  ChevronDown,
  Copy,
  LoaderCircle,
  Maximize,
  Minimize,
} from "lucide-react"
import { Link, useParams } from "react-router"
import { toast } from "sonner"

import { ToolSandbox } from "@/components/tools/tool-sandbox"
import { Button } from "@/components/ui/button"
import { getHostedTool, type HostedTool } from "@/lib/api/tools"
import { useI18n } from "@/lib/i18n/provider"
import { noindexRouteMeta } from "@/lib/seo"
import { useDocumentTitle } from "@/lib/use-document-title"

import { requireUser, requireUserClient } from "../route-helpers/auth"

export async function loader(args: Parameters<typeof requireUser>[0]) {
  await requireUser(args)
  return null
}

export async function clientLoader(args: { request: Request }) {
  await requireUserClient(args)
  return null
}

export function meta({
  matches,
}: {
  matches: Array<{ data?: unknown; loaderData?: unknown }>
}) {
  return noindexRouteMeta(matches, "Tool", "工具")
}

export default function ToolRoute() {
  const { id = "" } = useParams()
  return <ToolPlayer key={id} id={id} />
}

function ToolPlayer({ id }: { id: string }) {
  const { t, locale } = useI18n()
  const [tool, setTool] = React.useState<HostedTool | null>()
  const [version, setVersion] = React.useState(0)
  const [fullscreen, setFullscreen] = React.useState(false)
  const player = React.useRef<HTMLElement>(null)
  useDocumentTitle(tool?.title, t("pages.tools.title"))

  // Do not serialize untrusted HTML into a server-rendered page or router state.
  React.useEffect(() => {
    const controller = new AbortController()
    getHostedTool(id, version, controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setTool(data)
      },
      () => {
        if (!controller.signal.aborted) setTool(null)
      }
    )
    return () => controller.abort()
  }, [id, version])

  React.useEffect(() => {
    const sync = () =>
      setFullscreen(document.fullscreenElement === player.current)
    const exitFallback = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !document.fullscreenElement)
        setFullscreen(false)
    }
    document.addEventListener("fullscreenchange", sync)
    document.addEventListener("keydown", exitFallback)
    return () => {
      document.removeEventListener("fullscreenchange", sync)
      document.removeEventListener("keydown", exitFallback)
    }
  }, [])

  async function toggleFullscreen() {
    if (fullscreen) {
      if (document.fullscreenElement) await document.exitFullscreen()
      setFullscreen(false)
      return
    }
    // Some mobile and embedded browsers deny the Fullscreen API. Still let
    // the user expand the tool to the viewport without restarting its code.
    try {
      await player.current?.requestFullscreen()
    } catch {
      setFullscreen(true)
    }
  }

  async function copyAddress() {
    try {
      await navigator.clipboard.writeText(
        window.location.origin + window.location.pathname
      )
      toast.success(t("pages.tools.copied"))
    } catch {
      toast.error(t("pages.tools.copyFailed"))
    }
  }
  const fullLabel = t("pages.tools.fullscreen")
  return (
    <main
      ref={player}
      className="flex h-dvh min-h-0 w-full flex-col bg-background text-foreground"
    >
      {fullscreen && (
        <Button
          className="fixed top-2 right-2 z-10 bg-background/95 shadow-sm"
          variant="outline"
          size="sm"
          onClick={toggleFullscreen}
        >
          <Minimize />
          {t("pages.tools.exitFullscreen")}
        </Button>
      )}
      <header
        className={
          fullscreen
            ? "hidden"
            : "flex min-h-14 shrink-0 items-center gap-1 border-b px-2 sm:gap-3 sm:px-4"
        }
      >
        <Button
          asChild
          size="sm"
          variant="ghost"
          aria-label={t("pages.tools.title")}
        >
          <Link to="/tools">
            <ArrowLeft />
            <span className="hidden sm:inline">{t("pages.tools.title")}</span>
          </Link>
        </Button>
        <div className="min-w-0 flex-1 border-l pl-3">
          <h1 className="truncate text-sm font-semibold sm:text-base">
            {tool?.title || t("pages.tools.title")}
          </h1>
          <p className="truncate text-xs text-muted-foreground">
            {tool?.hidden ? t("pages.tools.hidden") + " · " : ""}
            {t("pages.tools.safety")}
          </p>
        </div>
        {tool && (
          <>
            {tool.history && tool.history.length > 1 ? (
              <label className="relative flex h-8 items-center gap-1 rounded-md border px-2 text-xs focus-within:ring-2 focus-within:ring-ring">
                <span aria-hidden>
                  v{tool.version}
                  <span className="hidden sm:inline">
                    {" "}
                    ·{" "}
                    {t(
                      tool.version === tool.latest
                        ? "pages.tools.latest"
                        : "pages.tools.history"
                    )}
                  </span>
                </span>
                <ChevronDown aria-hidden className="size-3.5" />
                <select
                  className="absolute inset-0 size-full cursor-pointer opacity-0"
                  aria-label={t("pages.tools.history")}
                  value={tool.version}
                  onChange={(e) => {
                    const v = Number(e.target.value)
                    setTool(undefined)
                    setVersion(v === tool.latest ? 0 : v)
                  }}
                >
                  {tool.history.map((entry) => (
                    <option key={entry.version} value={entry.version}>
                      v{entry.version} ·{" "}
                      {entry.version === tool.latest
                        ? t("pages.tools.latest")
                        : new Date(entry.createTime).toLocaleDateString(
                            locale,
                            {
                              timeZone: "Asia/Shanghai",
                            }
                          )}{" "}
                      · {entry.filename}
                    </option>
                  ))}
                </select>
              </label>
            ) : (
              <span className="px-1 text-xs text-muted-foreground">
                v{tool.version}
              </span>
            )}
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={copyAddress}
              title={t("pages.tools.copy")}
              aria-label={t("pages.tools.copy")}
            >
              <Copy />
            </Button>
            <Button
              variant="ghost"
              size="icon-sm"
              onClick={toggleFullscreen}
              title={fullLabel}
              aria-label={fullLabel}
            >
              <Maximize />
            </Button>
          </>
        )}
      </header>
      {tool ? (
        <div className="min-h-0 flex-1">
          {tool.artifactType === "bundle" ? (
            <ToolSandbox
              src={`/api/tools/site/${encodeURIComponent(id)}/${(
                tool.entryPath || "index.html"
              )
                .split("/")
                .map(encodeURIComponent)
                .join("/")}?version=${tool.version}`}
              title={tool.title}
            />
          ) : (
            <ToolSandbox html={tool.html} title={tool.title} />
          )}
        </div>
      ) : (
        <div
          role="status"
          className="flex flex-1 flex-col items-center justify-center gap-4 p-5 text-center text-sm text-muted-foreground"
        >
          {tool === undefined ? (
            <LoaderCircle
              className="size-6 animate-spin"
              aria-label={t("pages.tools.loading")}
            />
          ) : (
            <>
              <p>{t("pages.tools.openFailed")}</p>
              <Button
                variant="outline"
                onClick={() => window.location.reload()}
              >
                {t("pages.tools.retry")}
              </Button>
            </>
          )}
        </div>
      )}
    </main>
  )
}
