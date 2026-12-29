import type { SiteConfig, Topic } from "@/lib/api/types"

type Metadata = {
  title?: string
  description?: string
  keywords?: string[]
}

export function siteTitle(config: SiteConfig | null | undefined, ...parts: Array<string | undefined>) {
  return [...parts.filter(Boolean), config?.siteTitle].filter(Boolean).join(" - ")
}

export function topicSiteTitle(config: SiteConfig | null | undefined, topic: Topic | null | undefined) {
  if (!topic) {
    return siteTitle(config)
  }

  return topic.type === 1 ? siteTitle(config, topic.content) : siteTitle(config, topic.title)
}

export function siteDescription(config: SiteConfig | null | undefined) {
  return config?.siteDescription || undefined
}

export function siteKeywords(config: SiteConfig | null | undefined) {
  return config?.siteKeywords?.length ? config.siteKeywords : undefined
}

export function siteMetadata(
  config: SiteConfig | null | undefined,
  parts: Array<string | undefined> = [],
  options: { includeSiteMeta?: boolean } = {},
): Metadata {
  return {
    title: siteTitle(config, ...parts),
    description: options.includeSiteMeta ? siteDescription(config) : undefined,
    keywords: options.includeSiteMeta ? siteKeywords(config) : undefined,
  }
}

export function safeRedirect(path: string | undefined, fallback = "/") {
  if (!path || !path.startsWith("/") || path.startsWith("//") || path.includes("\\")) {
    return fallback
  }

  try {
    const url = new URL(path, "http://local")
    if (url.origin !== "http://local" || !url.pathname.startsWith("/")) {
      return fallback
    }

    return `${url.pathname}${url.search}${url.hash}`
  } catch {
    return fallback
  }
}

// Empty means home; null signals an invalid destination to the settings form.
export function siteLogoHref(value?: string): string | null {
  return value?.trim() ? siteDestination(value) : "/"
}

export function siteDestination(value: string): string | null {
  const link = value.trim()
  if (!link || /[\s\\\p{Cc}]/u.test(link)) return null

  try {
    if (link.startsWith("/")) {
      const path = safeRedirect(link, "")
      if (!path) return null
      const pathname = decodeURIComponent(path.split(/[?#]/, 1)[0])
      return pathname.includes("//") || pathname.includes("\\") ? null : path
    }

    if (!/^https:\/\/[^/?#@]+(?:[/?#]|$)/i.test(link)) return null
    return new URL(link).href
  } catch {
    return null
  }
}
