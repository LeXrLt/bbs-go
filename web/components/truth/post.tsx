import { useState } from "react"
import {
  ArrowUpRight,
  Bookmark,
  FileImage,
  Film,
  Images,
  Sparkles,
} from "lucide-react"
import type { TruthPost } from "@/lib/api/truth"
import { truthContext } from "@/lib/truth-context"
import { safeHttpsUrl } from "@/lib/calendar"

export const kinds = { original: "原创", quote: "引用", repost: "转发" }
export const stamp = (p: TruthPost) =>
  new Date(Date.parse(p.created_at) + 8 * 3600000)
    .toISOString()
    .slice(0, 19)
    .replace("T", " ")
export const dayOf = (p: TruthPost) => stamp(p).slice(0, 10)
export const timeOf = (p: TruthPost) => stamp(p).slice(11, 16)
const video = (url: string) => /\.(mp4|mov|webm|m4v)(?:\?|$)/i.test(url)
export function title(p: TruthPost) {
  if (p.analysis) return p.analysis.title
  const rt = p.content.match(/^RT:?\s+(@[\w.-]+)/i)
  if (rt) return `转发 ${rt[1]} 的帖子`
  if (p.media.some(video))
    return `${kinds[p.post_type]}视频 · ${p.media.length} 个附件`
  if (p.media.length) return `${kinds[p.post_type]}图片 · ${p.media.length} 张`
  if (/^https?:/.test(p.content)) return "分享链接"
  return `${kinds[p.post_type]}帖 · 查看来源`
}
export function Profile() {
  return (
    <div className="tr-profile">
      <img alt="" width="40" height="40" src="/truth-avatar.jpg" />
      <div>
        <strong>Donald J. Trump</strong>
        <small>@realDonaldTrump</small>
      </div>
    </div>
  )
}
export function Save({
  onClick,
  active,
}: {
  onClick: () => void
  active: boolean
}) {
  return (
    <button
      className="tr-save"
      aria-pressed={active}
      aria-label={active ? "取消书签" : "添加书签"}
      onClick={onClick}
    >
      <Bookmark fill={active ? "currentColor" : "none"} />
    </button>
  )
}
// A server-rendered image may have failed before React attached onError.
function checkImage(
  node: HTMLImageElement | null,
  fail: (value: boolean) => void
) {
  if (node?.complete && !node.naturalWidth) fail(true)
}
export function Thumb({
  post: p,
  extra = 0,
}: {
  post: TruthPost
  extra?: number
}) {
  const [failed, setFailed] = useState(false)
  const url = safeHttpsUrl(p.media[0])
  return (
    <span className="tr-thumb">
      {!url || failed ? (
        <FileImage />
      ) : video(url) ? (
        <Film />
      ) : (
        <img
          ref={(node) => checkImage(node, setFailed)}
          loading="lazy"
          alt=""
          src={url}
          referrerPolicy="no-referrer"
          onError={() => setFailed(true)}
        />
      )}
      {extra > 0 ? (
        <b>+{extra}</b>
      ) : p.media.length > 1 ? (
        <small>
          <Images />
          {p.media.length}
        </small>
      ) : null}
    </span>
  )
}
function Attachment({ src, index }: { src: string; index: number }) {
  const [failed, setFailed] = useState(false)
  const url = safeHttpsUrl(src)
  if (!url || failed) return null
  return video(url) ? (
    <video
      controls
      playsInline
      preload="none"
      src={url}
      onError={() => setFailed(true)}
    />
  ) : (
    <a href={url} target="_blank" rel="noreferrer">
      <img
        src={url}
        ref={(node) => checkImage(node, setFailed)}
        loading="lazy"
        referrerPolicy="no-referrer"
        alt={`原帖图片 ${index + 1}`}
        onError={() => setFailed(true)}
      />
    </a>
  )
}
function Source({
  className,
  url,
  children,
}: {
  className?: string
  url?: string
  children: React.ReactNode
}) {
  const href = safeHttpsUrl(url)
  return href ? (
    <a className={className} target="_blank" rel="noreferrer" href={href}>
      {children}
      <ArrowUpRight />
    </a>
  ) : null
}
export function Article({
  post: p,
  full = false,
}: {
  post: TruthPost
  full?: boolean
}) {
  const a = p.analysis
  const { background, citations } = truthContext(a?.context)
  const linked = safeHttpsUrl(
    p.content.trim().split(/\s+/).length === 1 ? p.content.trim() : ""
  )
  return (
    <article className="tr-article">
      <div className="tr-row">
        <Profile />
        <div className="tr-timestamp">
          {stamp(p).replaceAll("-", ".")}
          <small>北京时间</small>
        </div>
      </div>
      {a?.translation ? (
        <>
          <h3>全文译文</h3>
          <p className="tr-translation">{a.translation}</p>
        </>
      ) : (
        <>
          <h3>{title(p)}</h3>
          {p.content && !linked && !/^RT:?\s+@/i.test(p.content) && (
            <p>{p.content}</p>
          )}
        </>
      )}
      <Source className="tr-original" url={p.url}>
        查看 Truth Social 原帖
      </Source>
      {a?.translation && p.content && (
        <details open={full}>
          <summary>查看英文原文</summary>
          <p lang="en">{p.content}</p>
        </details>
      )}
      {linked && <Source url={linked}>{new URL(linked).hostname}</Source>}
      {p.media.length > 0 && (
        <div className="tr-media">
          {p.media.map((src, i) => (
            <Attachment key={i} src={src} index={i} />
          ))}
        </div>
      )}
      {(p.reference_url || p.reference_text) && (
        <div className="tr-reference">
          <Source url={p.reference_url}>
            {p.post_type === "repost" ? "转发来源" : "引用来源"}
          </Source>
          {p.reference_text && <p>{p.reference_text}</p>}
        </div>
      )}
      {a && (
        <section>
          <div className="tr-row">
            <h2>
              <Sparkles />
              AI 解读
            </h2>
          </div>
          {a.stance && (
            <>
              <h3>作者立场</h3>
              <p>{a.stance}</p>
            </>
          )}
          {background && (
            <>
              <h3>事件背景</h3>
              <p>{background}</p>
            </>
          )}
          <div className="tr-meaning">
            <h3>这条帖子意味着什么</h3>
            <p>{a.meaning}</p>
          </div>
          {citations.length > 0 && (
            <div className="tr-citations">
              <h3>相关资料</h3>
              {citations.map(({ url, origin, date, title }) => (
                <Source key={url} url={url}>
                  <span>
                    <small>
                      {origin} · {date}
                    </small>
                    {title}
                  </span>
                </Source>
              ))}
            </div>
          )}
          {!!a.entities?.length && (
            <div className="tr-entities">
              <strong>关键实体</strong>
              {a.entities.map((e, i) => (
                <span key={i}>{e}</span>
              ))}
            </div>
          )}
        </section>
      )}
    </article>
  )
}
