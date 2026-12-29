import * as React from "react"
import { LoaderCircle } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import type { ToolDraft, ToolItem } from "@/lib/api/tools"
import { useI18n } from "@/lib/i18n/provider"
import { siteDestination } from "@/lib/site"

export function ToolEditor({
  tool,
  busy,
  onSave,
  onClose,
}: {
  tool?: ToolItem
  busy: boolean
  onSave: (draft: ToolDraft) => void
  onClose: () => void
}) {
  const { t } = useI18n()
  const [title, setTitle] = React.useState(tool?.title ?? "")
  const [url, setUrl] = React.useState(tool?.url ?? "")
  const [summary, setSummary] = React.useState(tool?.summary ?? "")
  const [attempted, setAttempted] = React.useState(false)
  const invalidUrl =
    !siteDestination(url) || new TextEncoder().encode(url.trim()).length > 2048
  const validTitle = title.trim() && Array.from(title).length <= 30
  const validSummary = summary.trim() && Array.from(summary).length <= 100

  function submit(event: React.FormEvent) {
    event.preventDefault()
    setAttempted(true)
    if (busy || invalidUrl || !validTitle || !validSummary) return
    onSave({ title: title.trim(), url: url.trim(), summary: summary.trim() })
  }

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose()
      }}
    >
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto sm:max-w-lg"
        showCloseButton={!busy}
      >
        <DialogHeader>
          <DialogTitle>
            {t(tool ? "pages.tools.edit" : "pages.tools.share")}
          </DialogTitle>
          <DialogDescription>
            {t(
              tool?.hidden ? "pages.tools.hiddenHint" : "pages.tools.editorHint"
            )}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="grid min-w-0 gap-5" noValidate>
          <div className="grid gap-2">
            <div className="flex items-center justify-between">
              <Label htmlFor="tool-name">
                {t("pages.tools.name")}{" "}
                <span className="text-destructive">*</span>
              </Label>
              <span className="text-xs text-muted-foreground tabular-nums">
                {Array.from(title).length}/30
              </span>
            </div>
            <Input
              required
              id="tool-name"
              value={title}
              placeholder={t("pages.tools.nameHint")}
              onChange={(e) => setTitle(e.target.value)}
              aria-invalid={attempted && !validTitle}
            />
            {attempted && !validTitle && (
              <p role="alert" className="text-xs text-destructive">
                {t("pages.tools.invalidName")}
              </p>
            )}
          </div>
          <div className="grid gap-2">
            <Label htmlFor="tool-url">
              {t("pages.tools.url")} <span className="text-destructive">*</span>
            </Label>
            <Input
              required
              id="tool-url"
              value={url}
              inputMode="url"
              autoCapitalize="none"
              autoCorrect="off"
              spellCheck={false}
              placeholder="https://…"
              onChange={(e) => setUrl(e.target.value)}
              aria-invalid={attempted && invalidUrl}
              aria-describedby="tool-url-hint"
            />
            <p
              id="tool-url-hint"
              className={
                attempted && invalidUrl
                  ? "text-xs text-destructive"
                  : "text-xs text-muted-foreground"
              }
            >
              {t("pages.tools.urlHint")}
            </p>
          </div>
          <div className="grid gap-2">
            <div className="flex items-center justify-between">
              <Label htmlFor="tool-summary">
                {t("pages.tools.summary")}{" "}
                <span className="text-destructive">*</span>
              </Label>
              <span className="text-xs text-muted-foreground tabular-nums">
                {Array.from(summary).length}/100
              </span>
            </div>
            <Textarea
              id="tool-summary"
              required
              value={summary}
              className="min-h-24 resize-y"
              placeholder={t("pages.tools.summaryHint")}
              onChange={(e) => setSummary(e.target.value)}
              aria-invalid={attempted && !validSummary}
            />
            {attempted && !validSummary && (
              <p role="alert" className="text-xs text-destructive">
                {t("pages.tools.invalidSummary")}
              </p>
            )}
          </div>
          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              disabled={busy}
              onClick={onClose}
            >
              {t("common.cancel")}
            </Button>
            <Button type="submit" disabled={busy}>
              {busy && <LoaderCircle className="animate-spin" />}
              {t(tool ? "pages.tools.save" : "pages.tools.publish")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
