import * as React from "react"
import { Archive, Eye, FileCode2, FolderOpen, Upload, X } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import type { HostedToolUpload } from "@/lib/api/tools"
import {
  maxToolBundleFiles,
  maxToolBundleUnpackedBytes,
  maxToolBundleUploadBytes,
  maxToolBytes,
} from "@/lib/tool-sandbox"
import { useI18n } from "@/lib/i18n/provider"

import { ToolSandbox } from "./tool-sandbox"

type UploadMode = "html" | "bundle"
type FileWithPath = File & { webkitRelativePath?: string }

function formatSize(size: number) {
  if (size < 1024 * 1024) return `${Math.ceil(size / 1024)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}

function relativePath(file: File) {
  return (file as FileWithPath).webkitRelativePath || file.name
}

export function ToolFileInput({
  upload,
  initialMode,
  version,
  busy,
  requiredError,
  onChange,
}: {
  upload?: HostedToolUpload
  initialMode: UploadMode
  version: number
  busy: boolean
  requiredError: boolean
  onChange: (upload?: HostedToolUpload) => void
}) {
  const { t } = useI18n()
  const [mode, setMode] = React.useState<UploadMode>(initialMode)
  const [error, setError] = React.useState("")
  const [preview, setPreview] = React.useState("")
  const [reading, setReading] = React.useState(false)
  const htmlInput = React.useRef<HTMLInputElement>(null)
  const zipInput = React.useRef<HTMLInputElement>(null)
  const folderInput = React.useRef<HTMLInputElement>(null)

  function invalid(message = "pages.tools.fileInvalid") {
    setError(message)
    onChange()
  }

  function selectHTML(files: FileList | null) {
    if (!files?.length) return
    const next = files[0]
    if (
      files.length !== 1 ||
      !/\.html?$/i.test(next.name) ||
      new TextEncoder().encode(next.name).length > 255 ||
      !next.size ||
      next.size > maxToolBytes
    ) {
      invalid()
      return
    }
    setError("")
    setMode("html")
    onChange({ kind: "html", file: next, filename: next.name, size: next.size })
  }

  function selectZip(files: FileList | null) {
    if (!files?.length) return
    const next = files[0]
    if (
      files.length !== 1 ||
      !/\.zip$/i.test(next.name) ||
      new TextEncoder().encode(next.name).length > 255 ||
      !next.size ||
      next.size > maxToolBundleUploadBytes
    ) {
      invalid()
      return
    }
    setError("")
    setMode("bundle")
    onChange({ kind: "zip", file: next, filename: next.name, size: next.size })
  }

  function selectFolder(files: FileList | null) {
    if (!files?.length) return
    const selected = Array.from(files)
    const size = selected.reduce((total, file) => total + file.size, 0)
    if (
      selected.length > maxToolBundleFiles ||
      !size ||
      size > maxToolBundleUnpackedBytes ||
      selected.some((file) => file.size > maxToolBytes)
    ) {
      invalid()
      return
    }
    const paths = selected.map(relativePath)
    const root = paths[0]?.split("/")[0] || "tool"
    setError("")
    setMode("bundle")
    onChange({
      kind: "folder",
      files: selected,
      paths,
      filename: `${root.replace(/[^a-zA-Z0-9._-]/g, "-") || "tool"}.zip`,
      size,
    })
  }

  async function showPreview() {
    if (!upload || upload.kind !== "html") return
    setReading(true)
    try {
      const text = new TextDecoder("utf-8", { fatal: true }).decode(
        await upload.file.arrayBuffer()
      )
      if (text.includes("\u0000") || !text.trimStart().startsWith("<"))
        throw new Error("Invalid HTML")
      setPreview(text)
    } catch {
      invalid()
    } finally {
      setReading(false)
    }
  }

  const uploadName = upload
    ? upload.kind === "folder"
      ? `${upload.files.length} 个文件`
      : upload.filename
    : ""
  const uploadSize = upload ? formatSize(upload.size) : ""

  return (
    <div className="grid min-w-0 gap-2">
      <div className="flex items-center justify-between gap-2 font-medium">
        <span>
          {t("pages.tools.hostedFile")}{" "}
          {!version && <span className="text-destructive">*</span>}
        </span>
        {version > 0 && (
          <span className="text-xs text-muted-foreground">
            {t("pages.tools.currentVersion", { version })}
          </span>
        )}
      </div>
      <div className="flex gap-1 rounded-lg bg-muted p-1">
        {(["html", "bundle"] as const).map((value) => (
          <button
            type="button"
            key={value}
            disabled={busy}
            aria-pressed={mode === value}
            className={`flex flex-1 items-center justify-center gap-2 rounded-md px-2 py-2 text-sm font-medium transition-colors ${mode === value ? "bg-background text-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"}`}
            onClick={() => {
              setMode(value)
              onChange()
              setError("")
            }}
          >
            {value === "html" ? (
              <FileCode2 className="size-4" />
            ) : (
              <Archive className="size-4" />
            )}
            {t(
              value === "html"
                ? "pages.tools.uploadHTML"
                : "pages.tools.uploadBundle"
            )}
          </button>
        ))}
      </div>
      {upload ? (
        <div className="flex min-w-0 items-center gap-2 rounded-lg border bg-muted/30 p-2.5">
          {upload.kind === "folder" ? (
            <FolderOpen className="size-5 shrink-0 text-primary" />
          ) : upload.kind === "zip" ? (
            <Archive className="size-5 shrink-0 text-primary" />
          ) : (
            <FileCode2 className="size-5 shrink-0 text-primary" />
          )}
          <div className="min-w-0 flex-1">
            <p className="truncate font-medium" title={uploadName}>
              {uploadName}
            </p>
            <p className="text-xs text-muted-foreground">
              {uploadSize} · v{version + 1}
            </p>
          </div>
          {upload.kind === "html" && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy || reading}
              onClick={showPreview}
            >
              <Eye />
              {t("pages.tools.preview")}
            </Button>
          )}
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            disabled={busy || reading}
            aria-label={t("pages.tools.clearFile")}
            onClick={() => onChange()}
          >
            <X />
          </Button>
        </div>
      ) : (
        <div className="grid gap-2 sm:grid-cols-2">
          <label className="relative flex cursor-pointer flex-col items-center gap-1 rounded-lg border border-dashed border-primary/40 bg-primary/[0.03] p-4 text-center transition-colors focus-within:ring-2 focus-within:ring-ring hover:bg-primary/5">
            {mode === "html" ? (
              <FileCode2 className="mb-1 size-5 text-primary" />
            ) : (
              <Archive className="mb-1 size-5 text-primary" />
            )}
            <span className="font-medium">
              {t(
                mode === "html"
                  ? "pages.tools.chooseFile"
                  : "pages.tools.chooseZip"
              )}
            </span>
            <span className="text-xs text-muted-foreground">
              {mode === "html"
                ? ".html / .htm · UTF-8 · ≤ 10 MB"
                : ".zip · ≤ 20 MB"}
            </span>
            <input
              ref={mode === "html" ? htmlInput : zipInput}
              type="file"
              disabled={busy}
              accept={
                mode === "html"
                  ? ".html,.htm,text/html"
                  : ".zip,application/zip"
              }
              aria-label={t(
                mode === "html"
                  ? "pages.tools.htmlFile"
                  : "pages.tools.bundleFile"
              )}
              className="absolute inset-0 size-full cursor-pointer opacity-0"
              onChange={(event) => {
                if (mode === "html") selectHTML(event.target.files)
                else selectZip(event.target.files)
                event.target.value = ""
              }}
            />
          </label>
          {mode === "bundle" && (
            <label className="relative flex cursor-pointer flex-col items-center gap-1 rounded-lg border border-dashed border-primary/40 bg-primary/[0.03] p-4 text-center transition-colors focus-within:ring-2 focus-within:ring-ring hover:bg-primary/5">
              <FolderOpen className="mb-1 size-5 text-primary" />
              <span className="font-medium">
                {t("pages.tools.chooseFolder")}
              </span>
              <span className="text-xs text-muted-foreground">
                {t("pages.tools.folderHint")}
              </span>
              <input
                ref={folderInput}
                type="file"
                disabled={busy}
                multiple
                // Do not filter a directory: generated tools may include arbitrary static assets.
                aria-label={t("pages.tools.chooseFolder")}
                className="absolute inset-0 size-full cursor-pointer opacity-0"
                {...({ webkitdirectory: "", directory: "" } as Record<
                  string,
                  string
                >)}
                onChange={(event) => {
                  selectFolder(event.target.files)
                  event.target.value = ""
                }}
              />
            </label>
          )}
        </div>
      )}
      {(error || requiredError) && (
        <p role="alert" className="text-xs text-destructive">
          {t(error || "pages.tools.fileRequired")}
        </p>
      )}
      <p className="text-xs leading-relaxed text-muted-foreground">
        {t(mode === "html" ? "pages.tools.fileHint" : "pages.tools.bundleHint")}
      </p>
      <Dialog
        open={Boolean(preview)}
        onOpenChange={(open) => {
          if (!open) setPreview("")
        }}
      >
        <DialogContent className="flex h-[90dvh] w-[96vw] max-w-none flex-col gap-3 p-3 sm:max-w-6xl sm:p-5">
          <DialogHeader className="min-w-0 gap-1 pr-10 text-left">
            <DialogTitle className="truncate">
              {t("pages.tools.preview")} ·{" "}
              {upload?.kind === "html" ? upload.filename : ""}
            </DialogTitle>
            <DialogDescription>
              {t("pages.tools.previewHint")}
            </DialogDescription>
          </DialogHeader>
          {preview && (
            <div className="min-h-0 flex-1 overflow-hidden rounded-lg border">
              <ToolSandbox html={preview} title={t("pages.tools.preview")} />
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
