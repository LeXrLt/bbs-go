import * as React from "react"
import { FileCode2, Link2, LoaderCircle } from "lucide-react"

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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import type {
  HostedToolUpload,
  ToolCategory,
  ToolDraft,
  ToolItem,
} from "@/lib/api/tools"
import { useI18n } from "@/lib/i18n/provider"
import { siteDestination } from "@/lib/site"
import { cn } from "@/lib/utils"

import { ToolFileInput } from "./tool-file-input"

export function ToolEditor({
  tool,
  categories,
  initialCategoryId,
  busy,
  onSave,
  onClose,
}: {
  tool?: ToolItem
  categories: ToolCategory[]
  initialCategoryId: number | null
  busy: boolean
  onSave: (draft: ToolDraft, upload?: HostedToolUpload) => void
  onClose: () => void
}) {
  const { t } = useI18n()
  const [hosted, setHosted] = React.useState(Boolean(tool?.version))
  const [upload, setUpload] = React.useState<HostedToolUpload>()
  const needsFile = hosted && !tool && !upload
  const [categoryId, setCategoryId] = React.useState(
    tool?.categoryId ?? initialCategoryId ?? 0
  )
  const selected = categories.find((category) => category.id === categoryId)
  const invalidCategory = categories.length > 0 && !selected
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
    if (
      busy ||
      (hosted ? needsFile : invalidUrl) ||
      invalidCategory ||
      !validTitle ||
      !validSummary
    )
      return
    onSave(
      {
        categoryId: selected?.id ?? 0,
        title: title.trim(),
        url: hosted ? "" : url.trim(),
        summary: summary.trim(),
      },
      hosted ? upload : undefined
    )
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
              tool?.hidden
                ? "pages.tools.hiddenHint"
                : hosted
                  ? "pages.tools.hostedHint"
                  : "pages.tools.editorHint"
            )}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="grid min-w-0 gap-5" noValidate>
          {!tool && (
            <div
              role="group"
              aria-label={t("pages.tools.method")}
              className="flex gap-1 rounded-lg bg-muted p-1"
            >
              {[false, true].map((upload) => (
                <button
                  type="button"
                  key={String(upload)}
                  disabled={busy}
                  aria-pressed={hosted === upload}
                  className={cn(
                    "flex flex-1 items-center justify-center gap-2 rounded-md px-2 py-2 font-medium transition-colors",
                    hosted === upload
                      ? "bg-background text-foreground shadow-sm"
                      : "text-muted-foreground hover:text-foreground"
                  )}
                  onClick={() => {
                    setHosted(upload)
                    setAttempted(false)
                  }}
                >
                  {upload ? (
                    <FileCode2 className="size-4" />
                  ) : (
                    <Link2 className="size-4" />
                  )}
                  {t(
                    upload ? "pages.tools.uploadHTML" : "pages.tools.linkMode"
                  )}
                </button>
              ))}
            </div>
          )}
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
          {categories.length > 0 && (
            <div className="grid min-w-0 gap-2">
              <Label htmlFor="tool-category">
                {t("pages.tools.category")}{" "}
                <span className="text-destructive">*</span>
              </Label>
              <Select
                value={selected ? String(selected.id) : ""}
                onValueChange={(value) => setCategoryId(Number(value))}
                required
              >
                <SelectTrigger
                  id="tool-category"
                  className="w-full min-w-0"
                  aria-invalid={attempted && invalidCategory}
                >
                  <SelectValue placeholder={t("pages.tools.chooseCategory")} />
                </SelectTrigger>
                <SelectContent
                  position="popper"
                  className="w-(--radix-select-trigger-width)"
                >
                  {categories.map((category) => (
                    <SelectItem key={category.id} value={String(category.id)}>
                      {category.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {attempted && invalidCategory && (
                <p role="alert" className="text-xs text-destructive">
                  {t("pages.tools.chooseCategory")}
                </p>
              )}
            </div>
          )}
          {hosted ? (
            <ToolFileInput
              upload={upload}
              initialMode={tool?.artifactType === "bundle" ? "bundle" : "html"}
              version={tool?.version ?? 0}
              busy={busy}
              requiredError={attempted && needsFile}
              onChange={setUpload}
            />
          ) : (
            <div className="grid gap-2">
              <Label htmlFor="tool-url">
                {t("pages.tools.url")}{" "}
                <span className="text-destructive">*</span>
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
          )}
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
              {t(
                tool
                  ? hosted && upload
                    ? "pages.tools.publishVersion"
                    : "pages.tools.save"
                  : "pages.tools.publish"
              )}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
