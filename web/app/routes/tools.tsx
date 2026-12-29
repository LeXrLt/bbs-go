import { useLoaderData } from "react-router"

import { ToolsPage } from "@/components/tools/tools-page"
import { getTools } from "@/lib/api/tools"
import { useI18n } from "@/lib/i18n/provider"
import { noindexRouteMeta } from "@/lib/seo"
import { useDocumentTitle } from "@/lib/use-document-title"

import { requireUser, requireUserClient } from "../route-helpers/auth"

export async function loader(args: Parameters<typeof requireUser>[0]) {
  await requireUser(args)
  return getTools(args.request).catch(() => null)
}

export async function clientLoader(args: { request: Request }) {
  await requireUserClient(args)
  return getTools(args.request).catch(() => null)
}

export function meta({
  matches,
}: {
  matches: Array<{ data?: unknown; loaderData?: unknown }>
}) {
  return noindexRouteMeta(matches, "Tool Directory", "工具广场")
}

export default function ToolsRoute() {
  const data = useLoaderData<typeof loader>()
  const { t } = useI18n()
  useDocumentTitle(t("pages.tools.title"))
  return <ToolsPage data={data} />
}
