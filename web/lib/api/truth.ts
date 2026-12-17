import { apiFetch } from "./client"

export type PostKind = "original" | "quote" | "repost"
export interface TruthPost {
  id: string
  version: number
  created_at: string
  url: string
  post_type: PostKind
  content: string
  media: string[]
  reference_url?: string
  reference_text?: string
  archive_url?: string
  analysis?: {
    title: string
    translation: string
    summary: string
    meaning: string
    context?: string
    stance?: string
    tags?: string[]
    entities?: string[]
    important: boolean
  }
}
interface Page {
  items: TruthPost[]
  end: string
  next: string
}
export async function getTruthWindow(request: Request) {
  let end = new URL(request.url).searchParams.get("end") || ""
  let cursor = ""
  const items: TruthPost[] = []
  do {
    const page: Page = await apiFetch<Page>("/api/truth/posts", {
      request,
      signal: request.signal,
      params: { end, cursor },
      cache: "no-store",
    })
    items.push(...page.items)
    end = page.end
    cursor = page.next
  } while (cursor)
  return { end, items }
}
