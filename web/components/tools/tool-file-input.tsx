import * as React from "react"
import { Eye, FileCode2, Upload, X } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { useI18n } from "@/lib/i18n/provider"
import { maxToolBytes } from "@/lib/tool-sandbox"

import { ToolSandbox } from "./tool-sandbox"

export function ToolFileInput({
  file,
  version,
  busy,
  requiredError,
  onChange,
}: {
  file?: File
  version: number
  busy: boolean
  requiredError: boolean
  onChange: (file?: File) => void
}) {
  const { t } = useI18n()
  const [error, setError] = React.useState("")
  const [preview, setPreview] = React.useState("")
  const [reading, setReading] = React.useState(false)

  function selectFile(files: FileList | null) {
    if (!files?.length) return
    const next = files[0]
    if (
      files.length !== 1 ||
      !/\.html?$/i.test(next.name) ||
      new TextEncoder().encode(next.name).length > 255 ||
      !next.size ||
      next.size > maxToolBytes
    ) {
      setError("pages.tools.fileInvalid")
      onChange()
      return
    }
    setError("")
    onChange(next)
  }

  async function showPreview() {
    if (!file) return
    setReading(true)
    try {
      const text = new TextDecoder("utf-8", { fatal: true }).decode(
        await file.arrayBuffer()
      )
      if (text.includes("\u0000") || !text.trimStart().startsWith("<"))
        throw new Error("Invalid HTML")
      setPreview(text)
    } catch {
      setError("pages.tools.fileInvalid")
      onChange()
    } finally {
      setReading(false)
    }
  }

  return (
    <div className="grid min-w-0 gap-2">
      <div className="flex items-center justify-between gap-2 font-medium">
        <span>
          {t("pages.tools.htmlFile")}{" "}
          {!version && <span className="text-destructive">*</span>}
        </span>
        {version > 0 && (
          <span className="text-xs text-muted-foreground">
            {t("pages.tools.currentVersion", { version })}
          </span>
        )}
      </div>
      {file ? (
        <div className="flex min-w-0 items-center gap-2 rounded-lg border bg-muted/30 p-2.5">
          <FileCode2 className="size-5 shrink-0 text-primary" />
          <div className="min-w-0 flex-1">
            <p className="truncate font-medium" title={file.name}>
              {file.name}
            </p>
            <p className="text-xs text-muted-foreground">
              {Math.ceil(file.size / 1024)} KB · v{version + 1}
            </p>
          </div>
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
        <label className="relative flex cursor-pointer flex-col items-center gap-1 rounded-lg border border-dashed border-primary/40 bg-primary/[0.03] p-4 text-center transition-colors focus-within:ring-2 focus-within:ring-ring hover:bg-primary/5">
          <Upload className="mb-1 size-5 text-primary" />
          <span className="font-medium">
            {t(version ? "pages.tools.replaceFile" : "pages.tools.chooseFile")}
          </span>
          <span className="text-xs text-muted-foreground">
            .html / .htm · UTF-8 · ≤ 10 MB
          </span>
          <input
            type="file"
            disabled={busy}
            accept=".html,.htm,text/html"
            aria-label={t("pages.tools.htmlFile")}
            className="absolute inset-0 size-full cursor-pointer opacity-0"
            onChange={(event) => {
              selectFile(event.target.files)
              event.target.value = ""
            }}
          />
        </label>
      )}
      {(error || requiredError) && (
        <p role="alert" className="text-xs text-destructive">
          {t(error || "pages.tools.fileRequired")}
        </p>
      )}
      <p className="text-xs leading-relaxed text-muted-foreground">
        {t(version ? "pages.tools.versionHint" : "pages.tools.fileHint")}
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
              {t("pages.tools.preview")} · {file?.name}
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
