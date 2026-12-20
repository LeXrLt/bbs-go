#!/usr/bin/env python3
"""Fetch @realDonaldTrump's public Truth Social posts. Python 3.9+, macOS/Linux."""
import argparse
import contextlib
import fcntl
import gzip
import http.client
import io
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from html import unescape
from pathlib import Path

RSS = "https://www.trumpstruth.org/feed"
CNN = "https://ix.cnn.io/data/truth-social/truth_archive.json"
PROFILE = "https://truthsocial.com/@realDonaldTrump/"
UTC = timezone.utc
DEFAULT_DIR = Path(__file__).resolve().parent / "data"
LIMIT = 500


def timestamp(dt):
    if dt.tzinfo is None:
        raise ValueError("时间缺少时区")
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def as_time(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def retry_delay(header, default):
    if not header:
        return default
    if header.isdigit():
        return max(default, int(header))
    try:
        seconds = (parsedate_to_datetime(header) - datetime.now(UTC)).total_seconds()
    except (ValueError, TypeError, OverflowError):
        return default
    return max(default, math.ceil(seconds))


def download(url, cache=None):
    headers = {"User-Agent": "TruthArchiveReader/1.0", "Accept-Encoding": "gzip"}
    if cache:
        if cache.get("etag"):
            headers["If-None-Match"] = cache["etag"]
        if cache.get("modified"):
            headers["If-Modified-Since"] = cache["modified"]
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
        delay = 2 ** (attempt + 1)
        try:
            with urllib.request.urlopen(req, timeout=45) as res:
                if res.status != 200:
                    raise ValueError("意外的 HTTP 状态 %s" % res.status)
                cap = (96 if url == CNN else 24) * 1024 * 1024
                body = res.read(cap + 1)
                if len(body) > cap:
                    raise ValueError("encoded response too large")
                if res.headers.get("Content-Encoding", "").lower() == "gzip":
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as gz:
                        body = gz.read(cap + 1)
                if len(body) > cap:
                    raise ValueError("响应超过大小限制，请检查来源")
                return body, {
                    "etag": res.headers.get("ETag"),
                    "modified": res.headers.get("Last-Modified"),
                }
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and cache:
                return None, cache
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            if exc.code == 429:
                delay = 30 * (attempt + 1)
            delay = retry_delay(exc.headers.get("Retry-After"), delay)
            if delay > 120:
                raise
            exc.close()
        except (
            urllib.error.URLError,
            TimeoutError,
            http.client.IncompleteRead,
            EOFError,
        ):
            if attempt == 2:
                raise
        print(f"请求暂时失败，{delay} 秒后重试", file=sys.stderr)
        time.sleep(delay)


class Element:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []
        if len(self.attrs) != len(attrs):
            raise ValueError("duplicate HTML attribute")

    def nonblank(self):
        return [v for v in self.children if not isinstance(v, str) or v.strip()]

    def plain(self):
        return "".join(x if isinstance(x, str) else x.plain() for x in self.children)


class Description(HTMLParser):
    """Keep structure until captions and the cited speaker have been identified."""

    void = {"br", "wbr", "img", "source", "hr", "track"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = [Element("root")]

    def handle_starttag(self, tag, attrs):
        if (
            tag
            in {
                "script",
                "style",
                "template",
                "iframe",
                "object",
                "noscript",
                "svg",
                "math",
                "form",
            }
            or len(self.stack) > 64
        ):
            raise ValueError("unexpected embedded content")
        node = Element(tag, attrs)
        if (
            (node.attrs.get("aria-hidden") or "").lower() == "true"
            or "hidden" in (node.attrs.get("class") or "").lower().split()
            or "hidden" in node.attrs
            or re.search(
                r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\D|$)|font-size\s*:\s*0(?:\D|$))",
                node.attrs.get("style") or "",
                re.I,
            )
        ):
            raise ValueError("hidden text")
        if tag == "a" and any(el.tag == "a" for el in self.stack):
            raise ValueError("nested anchor")
        self.stack[-1].children.append(node)
        if tag not in self.void:
            self.stack.append(node)

    def handle_endtag(self, tag):
        if tag in self.void:
            return
        if len(self.stack) == 1 or self.stack[-1].tag != tag:
            raise ValueError("unbalanced HTML")
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)

    def unknown_decl(self, data):
        raise ValueError("ambiguous text")

    def handle_decl(self, data):
        raise ValueError("unexpected declaration")


def spaces(text):
    return re.sub(r"[^\S\n]", " ", text.replace("\r\n", "\n").replace("\r", "\n"))


def comparable(text):
    return "\n".join(line.strip() for line in spaces(text).strip().split("\n"))


def element_is(value, tag):
    return isinstance(value, Element) and value.tag == tag


def caption(node, metadata):
    # A matched caption is one whole paragraph containing just the media
    # anchor. Never discard an author's sentence that happens to say View image.
    parts = node.nonblank()
    if len(parts) != 1 or not element_is(parts[0], "a"):
        return False
    a = parts[0]
    href = a.attrs.get("href") or ""
    if not re.fullmatch(r"View (?:image|video|audio)", a.plain().strip(), re.I):
        return False
    return href in metadata or bool(
        re.fullmatch(
            r"https://truth-archive\.us-iad-1\.linodeobjects\.com/attachments/[\w./-]+",
            href,
        )
    )


def credit(node, ref):
    # Archive credit immediately before a blockquote, never arbitrary prose.
    parts = node.nonblank()
    if (
        len(parts) != 2
        or not isinstance(parts[0], str)
        or parts[0].strip().lower() not in ("quoted", "reposted")
        or not element_is(parts[1], "a")
    ):
        return False
    a = parts[1]
    href = a.attrs.get("href") or ""
    if not re.fullmatch(r"https://(?:www\.)?trumpstruth\.org/[^\s]+", href, re.I):
        return False
    name = a.plain().strip()
    claimed = (
        truth_identity(ref.findtext("{*}originalUrl")) if ref is not None else None
    )
    if (
        claimed
        and name.startswith("@")
        and name[1:].rstrip(":").casefold() != claimed[0]
    ):
        raise ValueError("conflicting archive credit")
    if ref is not None and ref.findtext("{*}link"):
        creator = ref.findtext("{*}creator")
        if href != ref.findtext("{*}link") or (
            creator and name not in (creator, "a post")
        ):
            raise ValueError("inconsistent reference credit")
        return True
    return bool(re.fullmatch(r"@[\w.-]+:?|a post", name, re.I))


def rt_label(node, ref):
    if not element_is(node, "span"):
        return False
    children = node.nonblank()
    if (
        len(children) != 2
        or not element_is(children[0], "br")
        or not isinstance(children[1], str)
    ):
        return False
    m = re.fullmatch(
        r"RT:\s*https://truthsocial\.com/(?:users/([\w.-]+)/statuses|@([\w.-]+))/(\d{1,24})",
        children[1].strip(),
        re.I,
    )
    if not m:
        return False
    if ref is not None and ref.findtext("{*}originalUrl"):
        if truth_identity(ref.findtext("{*}originalUrl")) != (
            (m[1] or m[2]).casefold(),
            m[3],
        ):
            raise ValueError("ambiguous quote ID")
        return True
    return False


def link_text(node, label):
    target = node.attrs.get("href") or ""
    label = label.strip()
    if not re.match(r"https?://", target, re.I):
        if re.search("https?://", label, re.I):
            raise ValueError("unverified address")
        return label
    if (
        re.search(
            r"[\s\x00-\x1f\x7f]|[\u200b-\u200f\u202a-\u202e\u2066-\u2069]", target
        )
        or not urllib.parse.urlsplit(target).hostname
    ):
        raise ValueError("malformed href")
    if re.fullmatch(r"[@#][\w.-]+", label):
        path = urllib.parse.unquote(urllib.parse.urlsplit(target).path)
        if label.startswith("@") and re.match(
            r"https?://(?:www\.)?truthsocial\.com/", target, re.I
        ):
            who = re.fullmatch(
                r"/(?:@|users/)([\w.-]+)(?:/(?:posts/|statuses/)?\d+)?/?", path, re.I
            )
            if not who or who[1].casefold() != label[1:].casefold():
                raise ValueError("mismatched account link")
        return label + " "
    # Only the actual URL can be consumed as a URL. Text in a nested span,
    # including text adjacent to the final digit, belongs to the author.
    if not label or label == target:
        return " " + target + " "
    if target in label:
        before, after = label.split(target, 1)
        if re.search("https?://", before + after, re.I):
            raise ValueError("multiple links in label")
        return " " + before.strip() + " " + target + " " + after.strip() + " "
    if re.search("https?://", label, re.I):
        cut = re.fullmatch(r"(https?://[^\s…]*?)(?:…|\.{3})(.*)", label, re.I | re.S)
        if (
            not cut
            or not target.startswith(cut[1])
            or re.search("https?://", cut[2], re.I)
        ):
            raise ValueError("changed display address")
        return " " + target + " " + cut[2].strip() + " "
    return label + " " + target + " "


def block_attribution(node, ref, rendered):
    if ref is None:
        return
    identity = truth_identity(ref.findtext("{*}originalUrl"))
    if not identity:
        return
    archive = ref.findtext("{*}link")
    creator = ref.findtext("{*}creator") or ""
    # A repost can itself be a quote. Its inner, archive-generated RT
    # marker identifies a third post, never a sentence by the outer author.
    own_marker = re.fullmatch(
        r"RT:\s*(https://truthsocial\.com/users/[\w.-]+/statuses/\d+)",
        rendered.strip(),
        re.I,
    )
    nested_marker = False
    if (
        own_marker
        and truth_identity(own_marker[1])
        and truth_identity(own_marker[1])[0] == identity[0]
    ):
        for para in node.nonblank():
            if not element_is(para, "p"):
                continue
            for span in para.nonblank():
                if not element_is(span, "span"):
                    continue
                parts = span.nonblank()
                if (
                    len(parts) == 2
                    and element_is(parts[0], "br")
                    and isinstance(parts[1], str)
                    and parts[1].strip() == rendered.strip()
                ):
                    nested_marker = True
    if not nested_marker and not consistent_credit(rendered, identity):
        raise ValueError("conflicting embedded signature")
    # Ordinary mentions within prose may name other people. Explicit attribution
    # fields and the source attached to the quotation must all agree.
    for key, value in node.attrs.items():
        value = (value or "").strip()
        if key in (
            "cite",
            "data-url",
            "data-cite",
            "data-source",
            "data-permalink",
            "data-original-url",
            "data-href",
            "data-status-url",
            "data-post-url",
        ):
            if not value or (
                truth_identity(value) != identity
                and not (
                    archive
                    and value == archive
                    and re.fullmatch(
                        r"https://(?:www\.)?trumpstruth\.org/statuses/\d+", value
                    )
                )
            ):
                raise ValueError("conflicting quote locator")
        elif key in ("data-id", "data-post-id", "data-status-id", "data-original-id"):
            if value != identity[1]:
                raise ValueError("conflicting quote ID")
        elif key in (
            "data-user",
            "data-account",
            "data-author",
            "data-screen-name",
            "data-username",
            "data-handle",
        ):
            if not value or (
                value.lstrip("@").casefold() != identity[0] and value != creator
            ):
                raise ValueError("conflicting quote account")
        elif key.startswith("data-") and re.search(
            r"id|url|user|author|account|site|cite|source|name|handle|status|link", key
        ):
            raise ValueError("unknown attribution")

    def descendants(root):
        for child in root.nonblank():
            if isinstance(child, str) or element_is(child, "blockquote"):
                continue
            yield child
            yield from descendants(child)

    for item in descendants(node):
        if element_is(item, "cite"):
            text = item.plain().strip()
            if not text or (
                text != creator
                and text.lstrip("@").casefold() != identity[0]
                and truth_identity(text) != identity
            ):
                raise ValueError("ambiguous cite")
            for a in descendants(item):
                if (
                    element_is(a, "a")
                    and truth_identity(a.attrs.get("href")) != identity
                ):
                    raise ValueError("conflicting cite link")
        if element_is(item, "a"):
            linked = truth_identity(item.attrs.get("href") or "")
            label = item.plain().strip()
            if (
                linked
                and linked != identity
                and label.lstrip("@").casefold() == identity[0]
            ):
                raise ValueError("conflicting author link")
    return nested_marker


def description_parts(html, kind, *, ref=None, media=()):
    parser = Description()
    parser.feed(html)
    parser.close()
    if len(parser.stack) != 1 or (html.strip() and not parser.stack[0].nonblank()):
        raise ValueError("incomplete HTML")
    embeds = []

    def embedded_quotes(node):
        for child in node.nonblank():
            if isinstance(child, str):
                continue
            # Any nested attribution can change the speaker or the polarity.
            # There is just one reference_text field, not a quotation tree.
            if child.tag in ("blockquote", "q") or any(
                k == "cite"
                or (
                    k.startswith("data-")
                    and re.search(
                        "id|author|user|cite|url|source|account|status|handle|name|link",
                        k,
                    )
                )
                for k in child.attrs
            ):
                return True
            if embedded_quotes(child):
                return True
        return False

    def render(node, quoted=False, inside_link=False):
        if isinstance(node, str):
            return node
        tag = node.tag
        if node is not parser.stack[0] and tag not in {
            "b",
            "p",
            "br",
            "div",
            "span",
            "i",
            "em",
            "strong",
            "blockquote",
            "a",
            "img",
            "li",
            "ol",
            "ul",
            "hr",
            "h1",
            "h2",
            "h3",
            "section",
            "article",
            "pre",
            "tr",
            "u",
            "small",
            "s",
            "del",
            "sup",
            "sub",
            "code",
            "wbr",
            "time",
            "mark",
            "q",
            "cite",
            "figure",
            "figcaption",
        }:
            raise ValueError("unknown HTML tag")
        if tag == "blockquote":
            if kind == "original":
                raise ValueError("ambiguous quotation in original")
            if not quoted:
                if inside_link:
                    raise ValueError("quotation in anchor")
                embedded = render_children(node, True, False)
                nested = block_attribution(node, ref, embedded)
                embeds.append("" if nested or embedded_quotes(node) else embedded)
            return "\n\n"
        if (
            tag == "q"
            and not quoted
            and ("cite" in node.attrs or any(k.startswith("data-") for k in node.attrs))
        ):
            raise ValueError("ambiguous inline citation")
        if tag == "img":
            alt = (node.attrs.get("alt") or "").strip()
            if alt and re.search(r"\w", alt) and not re.fullmatch(r":[\w+-]+:", alt):
                raise ValueError("image description within text")
            return alt
        if tag in ("br", "hr", "wbr"):
            return "\n"
        if tag == "p" and caption(node, media):
            return "\n\n"
        body = render_children(node, quoted, inside_link or tag == "a")
        if tag == "a":
            return link_text(node, body)
        if tag in (
            "p",
            "div",
            "li",
            "section",
            "article",
            "h1",
            "h2",
            "h3",
            "pre",
            "tr",
        ):
            return "\n\n" + body + "\n\n"
        return body

    def render_children(node, quoted, inside_link):
        children = node.children
        parts = []
        for i, v in enumerate(children):
            if (
                element_is(v, "p")
                and kind in ("repost", "quote")
                and not quoted
                and credit(v, ref)
            ):
                nxt = next(
                    (
                        e
                        for e in children[i + 1 :]
                        if not isinstance(e, str) or e.strip()
                    ),
                    None,
                )
                if element_is(nxt, "blockquote"):
                    continue
            if (
                kind == "quote"
                and not quoted
                and node.tag == "p"
                and not "".join(parts).strip()
                and rt_label(v, ref)
            ):
                continue
            fragment = render(v, quoted, inside_link)
            if (
                not inside_link
                and fragment
                and not fragment[0].isspace()
                and parts
                and re.search(r"https?://\S+$", parts[-1], re.I)
            ):
                parts.append(" ")
            if fragment:
                parts.append(fragment)
        return "".join(parts)

    def paragraphs(raw):
        raw = re.sub(r" +", " ", spaces(raw))
        result = []
        for group in re.split(r"\n *\n+", raw):
            line = "\n".join(x.strip() for x in group.splitlines()).strip()
            if line:
                result.append(line)
        return "\n\n".join(result)

    body = paragraphs(render(parser.stack[0]))
    return body, paragraphs(embeds[0]) if len(embeds) == 1 else ""


def clean_description(html, kind):
    return description_parts(html, kind)[0]


def check_time(key, created_at):
    # In this range the archive uses millisecond IDs with a 16-bit suffix.
    # pubDate has second precision. Only compare for the observed ID format.
    if re.fullmatch(r"[1-9]\d{17}", key):
        second = (int(key) >> 16) // 1000
        if int(as_time(created_at).timestamp()) != second:
            raise ValueError("post ID and date disagree")


def check_heading(item, post, require_heading):
    # The RSS headline is a redundant copy of the author's text without
    # links or paragraph separators. It must never supply missing body text.
    title = item.findtext("title")
    if title is None and not require_heading and item.find("{*}title") is None:
        return
    if not title or not title.strip():
        raise ValueError("missing RSS headline")
    title = unescape(title).strip()
    body = post["content"]
    kind = post["post_type"]
    label = re.fullmatch(
        r"(?:(Image|Video|Quote|Repost) p|P)ost from ([A-Z][a-z]+ [0-9]{1,2}, \d{4})",
        title,
    )
    if label:
        day = datetime.strptime(label[2], "%B %d, %Y").date()
        if abs((day - as_time(post["created_at"]).date()).days) > 1 or contains_text(
            body
        ):
            raise ValueError("inconsistent RSS placeholder")
        if (
            label[1] == "Quote"
            and kind != "quote"
            or label[1] == "Repost"
            and kind != "repost"
        ):
            raise ValueError("wrong card type")
        if (
            not label[1]
            and not body
            and not post.get("media")
            and not post.get("reference_url")
        ):
            raise ValueError("empty card")
        return

    def normalize(v):
        return re.sub(r"\s+", "", v)

    if re.search(URL, title):
        if normalize(title) != normalize(body):
            raise ValueError("headline links differ")
    elif normalize(title) != normalize(re.sub(URL, "", body)):
        raise ValueError("headline and body disagree")


def validate(post):
    key = post["id"]
    if not re.fullmatch(r"[0-9]{1,24}", key) or post["url"] != PROFILE + key:
        raise ValueError("账号或帖子 ID 不匹配，停止写入 %r" % post["url"])
    if not isinstance(post["content"], str) or not isinstance(post["media"], list):
        raise ValueError("帖子格式异常 " + key)
    if any(
        not isinstance(u, str) or not u.startswith("https://") for u in post["media"]
    ):
        raise ValueError("媒体链接异常 " + key)
    if as_time(post["created_at"]).timestamp() <= 0 or as_time(
        post["created_at"]
    ) > datetime.now(UTC) + timedelta(minutes=10):
        raise ValueError("收到未来时间，请检查数据源和系统时钟")
    if not post.get("removed"):
        check_time(key, post["created_at"])
    return post


class Batch(list):
    raw_count = bad = 0


def rss_body(item):
    # Some producers send XHTML children instead of a CDATA string. findtext
    # alone would silently drop the children (and all the following text).
    node = item.find("description")
    if node is None:
        if (
            item.find("{http://search.yahoo.com/mrss/}content") is not None
            or (item.findtext("{*}removed") or "").strip().lower() in ("true", "1")
            or item.findtext("{*}postType") in ("repost", "quote")
        ):
            return ""
        raise ValueError("description absent")
    if not len(node):
        return node.text or ""
    for child in node.iter():
        if "}" in child.tag:
            child.tag = child.tag.split("}", 1)[1]
    return (node.text or "") + "".join(
        ET.tostring(child, encoding="unicode", method="html") for child in node
    )


def local_name(node):
    return node.tag.rsplit("}", 1)[-1]


def check_fields(item):
    # The archive has one authoritative body. Do not guess which of two
    # formats to prefer, including an Atom alternate or content:encoded.
    allowed = {
        "title",
        "originalId",
        "originalUrl",
        "postType",
        "link",
        "pubDate",
        "removed",
        "description",
        "reference",
    }
    for child in item:
        name = local_name(child)
        if name.casefold() in {n.casefold() for n in allowed} and name not in allowed:
            raise ValueError("ambiguous field spelling")
        if name.casefold() in {"content", "encoded", "summary"}:
            if (
                child.tag != "{http://search.yahoo.com/mrss/}content"
                or (child.text or "").strip()
                or any((v.tail or "").strip() for v in child)
            ):
                raise ValueError("alternate body")

    # Read all namespaces before accepting any single-value field. In
    # particular never let a first positive/negative flag mask a second one.
    for tag in (
        "title",
        "originalId",
        "originalUrl",
        "pubDate",
        "postType",
        "removed",
        "description",
        "reference",
        "link",
    ):
        nodes = item.findall("{*}" + tag)
        if len(nodes) > 1 or (
            nodes and len(nodes[0]) and tag not in ("description", "reference")
        ):
            raise ValueError("ambiguous field: " + tag)
    ref = item.find("{*}reference")
    if ref is not None:
        if any(k not in ("type", "originalId") for k in ref.attrib):
            raise ValueError("unknown reference metadata")
        for key in ("originalUrl", "link", "creator", "publishedAt", "originalId"):
            nodes = [c for c in ref if local_name(c).casefold() == key.casefold()]
            if len(nodes) > 1 or (
                nodes and (len(nodes[0]) or local_name(nodes[0]) != key)
            ):
                raise ValueError("ambiguous reference")
        if ref.get("type") and ref.get("type") != item.findtext("{*}postType"):
            raise ValueError("conflicting reference type")
    if item.find("{*}description") is not None and item.find("description") is None:
        raise ValueError("unknown description namespace")


def truth_identity(value):
    if not value or re.search(r"\s", value):
        return None
    url = urllib.parse.urlsplit(value)
    if url.scheme != "https" or url.netloc.lower() not in (
        "truthsocial.com",
        "www.truthsocial.com",
    ):
        return None
    match = re.fullmatch(
        r"/(?:@([\w.-]+)/(?:posts/)?|users/([\w.-]+)/statuses/)([0-9]{1,24})/?",
        urllib.parse.unquote(url.path),
        re.I,
    )
    if match:
        return (match[1] or match[2]).casefold(), match[3]


def affected_ids(item):
    for node in item:
        tag = local_name(node).casefold()
        raw = "".join(node.itertext()).strip()
        if tag == "originalid" and re.fullmatch("[0-9]{1,24}", raw):
            yield raw
        if tag in ("originalurl", "guid", "link"):
            try:
                ident = truth_identity(raw)
            except ValueError:
                continue
            if ident and ident[0] == "realdonaldtrump":
                yield ident[1]


def consistent_credit(content, identity):
    # Only the attribution may identify the quoted speaker. Ordinary mentions
    # elsewhere in the text need not match. A second leading RT is ambiguous.
    for line in content.splitlines():
        line = re.sub(r"^\s*[—–-]+\s*(?=@)", "Quoted ", line)
        if not re.match(r"^\s*(?:quoted|reposted|rt)\b", line, re.I):
            continue
        label = re.sub(r"^\s*(?:quoted|reposted|rt)\s*:?\s*", "", line, flags=re.I)
        account = re.match(r"(?:[^:@]{1,70}[(\[]?\s*)?@([\w.-]+)", label)
        if account and account[1].casefold().rstrip(".") != identity[0]:
            return False
        if (
            re.match(r"https?://(?:www\.)?truthsocial\.com/", label, re.I)
            and truth_identity(label.split()[0]) != identity
        ):
            return False
        match = re.match(
            r"@[\w.-]+\s*:?\s*(https?://(?:www\.)?truthsocial\.com/\S+)", label, re.I
        )
        if match and truth_identity(match[1]) != identity:
            return False
        if re.match(r"@[\w.-]+\s+(?:RT|quoted|reposted):?\s+@", label, re.I):
            return False
    return True


def verify_speaker(ref, kind, content, posted):
    # Assertions from the archive that disagree with each other are unsafe
    # even for a media-only card. Missing optional metadata is different.
    if ref is None:
        return
    url = ref.findtext("{*}originalUrl")
    ident = truth_identity(url)
    if url and not ident:
        raise ValueError("invalid quoted URL")
    if not ident:
        return
    if kind == "original":
        raise ValueError("reference in original")
    name, pk = ident
    for supplied in (ref.get("originalId"), ref.findtext("{*}originalId")):
        if supplied and supplied.strip() != pk:
            raise ValueError("conflicting reference id")
    caption = ref.findtext("{*}creator") or ""
    if caption.strip().startswith("@") and caption.strip()[1:].casefold() != name:
        raise ValueError("conflicting reference author")
    archive = ref.findtext("{*}link")
    if (
        archive
        and not re.fullmatch(r"https://(?:www\.)?trumpstruth\.org/[^\s]+", archive)
        and truth_identity(archive) != ident
    ):
        raise ValueError("conflicting reference link")
    if not consistent_credit(content, ident):
        raise ValueError("conflicting post author")
    when = ref.findtext("{*}publishedAt")
    if when:
        check_time(pk, when)
    if (
        re.fullmatch(r"[1-9]\d{17}", pk)
        and (int(pk) >> 16) // 1000 > as_time(posted).timestamp()
    ):
        raise ValueError("future reference id")
    if when and as_time(when) > as_time(posted):
        raise ValueError("future quotation")


def parse_rss(raw):
    if b"<!DOCTYPE" in raw.upper():
        raise ValueError("不是预期的 RSS，请检查数据源")
    root = ET.fromstring(raw)
    if root.tag != "rss" or len(root.findall("channel")) != 1:
        raise ValueError("RSS 格式异常")
    posts = Batch()
    posts.missing = set()
    posts.withdrawals = set()
    items = root.findall("channel/item")
    posts.raw_count = len(items)
    headings = root.find("channel/title") is not None or any(
        node.find("{*}title") is not None for node in items
    )
    for item in items:
        # Removal is an independent signal. Never lose it to a broken date,
        # HTML parse error, duplicate flag or a later stale page.
        if any(
            local_name(n).casefold() == "removed"
            and "".join(n.itertext()).strip().casefold() in {"true", "1"}
            for n in item
        ):
            posts.withdrawals.update(affected_ids(item))
        try:
            check_fields(item)
            if not all(
                item.findtext(k)
                for k in ("{*}originalId", "{*}originalUrl", "pubDate", "{*}postType")
            ):
                raise ValueError("missing")
            ref = item.find("{*}reference")
            kind = item.findtext("{*}postType")
            removed = item.findtext("{*}removed")
            html = rss_body(item)
            content, quoted = description_parts(
                html,
                kind,
                ref=ref,
                media={
                    x.get("url")
                    for x in item.iter("{http://search.yahoo.com/mrss/}content")
                    if x.get("url")
                },
            )
            if item.find("{*}removed") is not None and not (removed or "").strip():
                raise ValueError("empty removal status")
            if removed and removed.strip().lower() not in ("true", "false", "1", "0"):
                raise ValueError("unknown removal status")
            removed = {"1": "true", "0": "false"}.get(
                (removed or "").strip(), (removed or "").strip().lower()
            )
            p = dict(
                id=item.findtext("{*}originalId"),
                url=item.findtext("{*}originalUrl"),
                created_at=timestamp(parsedate_to_datetime(item.findtext("pubDate"))),
                content=content,
                media=[
                    m.get("url")
                    for m in item.findall("{http://search.yahoo.com/mrss/}content")
                    if m.get("url", "").startswith("https://")
                ],
                post_type=kind,
                reference_url=(
                    ref.findtext("{*}originalUrl") if ref is not None else None
                ),
                removed={"true": True, "false": False}.get(removed),
                source="rss",
                archive_url=item.findtext("link"),
            )
            if (
                not content
                and kind == "original"
                and not p["media"]
                and removed != "true"
                and html.strip()
            ):
                raise ValueError("nonempty original became empty")
            if removed != "true":
                check_heading(
                    item, p, headings or bool(re.fullmatch(r"[1-9]\d{17}", p["id"]))
                )
            verify_speaker(ref, kind, content, p["created_at"])
            if quoted and p["reference_url"]:
                p["reference_text"] = quoted
            if kind not in ("original", "repost", "quote"):
                raise ValueError("unknown post type")
            posts.append(validate(p))
        except (ValueError, TypeError, OverflowError, AttributeError, IndexError):
            posts.bad += 1
            posts.missing.update(affected_ids(item))
            print("RSS 含无效记录，未推进检查点", file=sys.stderr)
    return posts


def parse_cnn(raw):
    posts = json.loads(raw)
    if not isinstance(posts, list):
        raise ValueError("CNN 响应不是数组")
    for p in posts:
        p["id"] = str(p["id"])
        p["source"] = "cnn"
        p["created_at"] = timestamp(as_time(p["created_at"]))
        validate(p)
    return posts


def date_range(start, end, journal=None):
    # Split saturated windows instead of advancing the checkpoint past unseen posts.
    query = urllib.parse.urlencode(
        {"start_date": start, "end_date": end, "limit": LIMIT}
    )
    time.sleep(3)  # Avoid bursts during catch-up.
    raw, _ = download(RSS + "?" + query)
    rows = parse_rss(raw)
    if journal:
        journal(rows, start, historical=True)
    if rows.raw_count < LIMIT:
        if rows.bad:
            raise ValueError(f"补抓存在缺口 {start}..{end}")
        return rows
    if start == end:
        raise ValueError(f"{start} 单日达 {LIMIT} 条上限，未推进同步记录")
    middle = start + timedelta(days=(end - start).days // 2)
    return date_range(start, middle, journal) + date_range(
        middle + timedelta(days=1), end, journal
    )


def fetch(source, previous, expand_from, known_latest, journal=None):
    url = RSS if source == "rss" else CNN
    raw, metadata = download(url, None if expand_from else previous)
    if raw is None and expand_from:
        raise ValueError("empty gap response")
    if raw is None:
        return [], previous, True
    rows = parse_rss(raw) if source == "rss" else parse_cnn(raw)
    # Log any known omissions before all early exits, including an empty batch
    # or a feed whose newest valid timestamp has rolled back.
    if journal and source == "rss":
        high_water = max(
            (x for x in (known_latest, (previous or {}).get("latest")) if x), default=""
        )
        rollback = bool(rows) and max(p["created_at"] for p in rows) < high_water
        journal(rows, expand_from, rollback=rollback)
    if not rows:
        raise ValueError("主数据源没有返回任何帖子，保留原数据")
    if getattr(rows, "bad", 0):
        metadata["incomplete"] = rows.bad
        metadata["missing"] = sorted(rows.missing)
    oldest = min(rows, key=lambda p: p["created_at"])
    latest = max(p["created_at"] for p in rows)
    if previous and latest < previous["latest"]:
        raise ValueError(f"上游最新时间回退到 {latest}，保留上次同步记录")
    if source == "rss":
        baseline = previous["latest"] if previous else known_latest
        start = expand_from
        if baseline and baseline < oldest["created_at"]:
            # Overlap a day on either side of the gap for US Eastern vs UTC boundaries.
            gap = as_time(baseline).date() - timedelta(days=1)
            start = min(gap, start) if start else gap
        if start:
            try:
                extra = date_range(
                    start,
                    max(start, as_time(latest).date()) + timedelta(days=1),
                    journal,
                )
                if not extra or (
                    start <= as_time(oldest["created_at"]).date()
                    and not any(p["id"] == oldest["id"] for p in extra)
                ):
                    raise ValueError("补抓结果和近期数据没有预期的交集")
                rows = extra + rows
            except (
                ValueError,
                OSError,
                ET.ParseError,
                http.client.HTTPException,
            ) as exc:
                metadata["incomplete"] = metadata.get("incomplete", 0) + 1
                metadata["repair_start"] = start.isoformat()
                print("补抓未完成，保留检查点", type(exc).__name__, file=sys.stderr)
    metadata["latest"] = latest
    return rows, metadata, False


def write_json(path, value):
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as tmp:
        try:
            json.dump(value, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


# Punctuation followed by an unseparated word may introduce commentary.
# Keep such a post in the review queue instead of silently sending a URL card.
URL = r"(?i:https?://(?:(?![,;!][a-z])[!-~])+)"


def contains_text(text):
    text = re.sub(r"^RT:?\s+@[a-z0-9_.-]+(?:\s+|$)", "", text.strip(), flags=re.I)
    # Treat ambiguous URL-adjacent CJK words as text. A false source card skips review.
    return bool(re.sub(URL, "", text, flags=re.I).strip())


def snapshot(p):
    return tuple(
        p.get(k)
        for k in (
            "created_at",
            "content",
            "post_type",
            "reference_url",
            "reference_text",
        )
    ) + (bool(p.get("removed")),)


def track_versions(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS missing(source TEXT,id TEXT,PRIMARY KEY(source,id))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS snapshots(seq INTEGER PRIMARY KEY,id TEXT,seen TEXT,reason TEXT,body TEXT)"
    )

    db.execute(
        "CREATE TABLE IF NOT EXISTS withdrawals(id TEXT PRIMARY KEY,seen TEXT NOT NULL)"
    )
    db.execute("CREATE INDEX IF NOT EXISTS editions ON snapshots(id,reason)")


def remember(db, p, reason):
    db.execute(
        "INSERT INTO snapshots(id,seen,reason,body) VALUES(?,?,?,?)",
        (
            p["id"],
            timestamp(datetime.now(UTC)),
            reason,
            json.dumps(p, ensure_ascii=False),
        ),
    )


def guard_snapshot(db, old, p, rollback, historical):
    if p.get("removed") or p["source"] != "rss":
        return None
    if old.get("removed"):
        return "withdrawal takes precedence"
    if rollback:
        return "regressed timeline"
    if snapshot(p) == snapshot(old):
        return None
    if old.get("source") == "rss" and old["created_at"] != p["created_at"]:
        return "changed timestamp"
    for row in db.execute(
        "SELECT body FROM snapshots WHERE id=? AND reason='superseded'", (p["id"],)
    ):
        past = json.loads(row[0])
        if snapshot(p) == snapshot(past) or (
            old["content"] != p["content"] and p["content"] == past["content"]
        ):
            return "prior edition"
    if historical and old.get("edited_seen"):
        return "conflict with corrected version"
    return None


def save(db, rows, *, from_poll=False, rollback=False, historical=False):
    track_versions(db)
    new = []
    for p in rows:
        if p.get("removed"):
            db.execute(
                "INSERT OR IGNORE INTO withdrawals VALUES(?,?)",
                (p["id"], timestamp(datetime.now(UTC))),
            )
        elif db.execute("SELECT 1 FROM withdrawals WHERE id=?", (p["id"],)).fetchone():
            remember(db, p, "withdrawal takes precedence")
            db.execute("INSERT OR IGNORE INTO missing VALUES('rss',?)", (p["id"],))
            continue
        hit = db.execute("SELECT body FROM posts WHERE id=?", (p["id"],)).fetchone()
        if not p.get("removed") and p["source"] == "rss":
            try:
                check_time(p["id"], p["created_at"])
            except ValueError:
                remember(db, p, "timestamp inconsistent with id")
                db.execute("INSERT OR IGNORE INTO missing VALUES('rss',?)", (p["id"],))
                continue
        if hit is None:
            new.append(p)
        else:
            old = json.loads(hit[0])
            # Keep existing versions stable when an RSS producer only changes
            # the type of space. Significant line breaks remain part of the text.
            if (
                p.get("source") == old.get("source") == "rss"
                and old.get("post_type") == p.get("post_type")
                and old.get("created_at") == p.get("created_at")
                and comparable(old["content"]) == comparable(p["content"])
            ):
                p = {**p, "content": old["content"]}
            conflict = guard_snapshot(db, old, p, rollback, historical)
            if conflict:
                remember(db, p, conflict)
                db.execute("INSERT OR IGNORE INTO missing VALUES('rss',?)", (p["id"],))
                continue
            if "recovered_at" in old:
                p.setdefault("recovered_at", old["recovered_at"])
            if p["source"] == "cnn" and old["source"] == "rss":
                p = {**old, **{k: v for k, v in p.items() if k.endswith("_count")}}
            elif (
                contains_text(old["content"])
                and not contains_text(p["content"])
                and not p.get("removed")
            ):
                # A partial snapshot cannot prove a deletion. Never pair old words with a new quote.
                if p["source"] == "rss":
                    remember(db, p, "lost text")
                    if (
                        from_poll
                        or old.get("reference_url") != p.get("reference_url")
                        or old.get("reference_text") != p.get("reference_text")
                        or old.get("post_type") != p.get("post_type")
                        or old.get("removed")
                    ):
                        db.execute(
                            "INSERT OR IGNORE INTO missing VALUES('rss',?)", (p["id"],)
                        )
                continue
            else:
                p = {**{k: v for k, v in old.items() if k.endswith("_count")}, **p}
                if not p.get("reference_url"):
                    p.pop("reference_text", None)
                if snapshot(old) != snapshot(p):
                    remember(db, old, "superseded")
                    p["edited_seen"] = timestamp(datetime.now(UTC))
                elif old.get("edited_seen"):
                    p["edited_seen"] = old["edited_seen"]
            if p == old:
                continue
        db.execute(
            "INSERT OR REPLACE INTO posts(id,created_at,body) VALUES(?,?,?)",
            (p["id"], p["created_at"], json.dumps(p, ensure_ascii=False)),
        )
    return sorted(new, key=lambda p: (p["created_at"], p["id"]), reverse=True)


def sync(args, db):
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS posts(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, body TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS by_date ON posts(created_at DESC, id DESC);
        CREATE TABLE IF NOT EXISTS cache(source TEXT PRIMARY KEY, metadata TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS missing(source TEXT,id TEXT,PRIMARY KEY(source,id));
        CREATE TABLE IF NOT EXISTS gaps(source TEXT PRIMARY KEY,start TEXT NOT NULL);
    """
    )
    last = db.execute(
        "SELECT metadata FROM cache WHERE source=?", (args.source,)
    ).fetchone()
    previous = json.loads(last[0]) if last else None
    known = db.execute("SELECT max(created_at) FROM posts").fetchone()[0]
    gap = db.execute("SELECT start FROM gaps WHERE source=?", (args.source,)).fetchone()
    start = args.backfill_from
    if (
        not gap
        and db.execute(
            "SELECT 1 FROM missing WHERE source=?", (args.source,)
        ).fetchone()
    ):
        start = min(start or date.max, datetime.now(UTC).date() - timedelta(days=30))
    if gap:
        start = min(start or date.max, date.fromisoformat(gap[0]))
    if start:
        with db:
            db.execute(
                "INSERT OR REPLACE INTO gaps VALUES(?,?)",
                (args.source, start.isoformat()),
            )

    discovered = set()
    observed = {}
    damaged = set()

    def journal(bad_batch, lower, *, historical=False, rollback=False):
        # Every usable observation is durable, even if a later sibling or
        # another split fails. A disagreement in this poll is quarantined
        # until a clean observation in a *subsequent* poll.
        nonlocal start
        with db:
            track_versions(db)
            db.executemany(
                "INSERT OR IGNORE INTO withdrawals VALUES(?,?)",
                [(pk, timestamp(datetime.now(UTC))) for pk in bad_batch.withdrawals],
            )
            damaged.update(bad_batch.missing)
            for item in bad_batch:
                pk = item["id"]
                if pk in observed and observed[pk] != snapshot(item):
                    damaged.add(pk)
                    remember(db, item, "conflicting pages")
                    if not item.get("removed"):
                        continue
                observed[pk] = snapshot(item)
                was_missing = db.execute(
                    "DELETE FROM missing WHERE source=? AND id=?", (args.source, pk)
                ).rowcount
                if was_missing:
                    prior = db.execute(
                        "SELECT body FROM posts WHERE id=?", (pk,)
                    ).fetchone()
                    if prior:
                        # Keep a durable, local marker. It never goes to the BBS.
                        item["recovered_at"] = timestamp(datetime.now(UTC))
                discovered.update(
                    x["id"]
                    for x in save(
                        db,
                        [item],
                        from_poll=True,
                        rollback=rollback,
                        historical=historical,
                    )
                )
                if db.execute(
                    "SELECT 1 FROM missing WHERE source=? AND id=?", (args.source, pk)
                ).fetchone():
                    damaged.add(pk)
            db.executemany(
                "INSERT OR IGNORE INTO missing VALUES(?,?)",
                [(args.source, k) for k in damaged],
            )
        if not bad_batch.bad and not damaged:
            return
        dates = [as_time(x["created_at"]).date() for x in bad_batch]
        if previous or known:
            dates.append(as_time(previous["latest"] if previous else known).date())
        if not dates:
            dates.append(datetime.now(UTC).date() - timedelta(days=30))
        start = min(
            start or date.max, lower or date.max, min(dates) - timedelta(days=1)
        )
        with db:
            db.executemany(
                "INSERT OR IGNORE INTO missing VALUES(?,?)",
                [(args.source, k) for k in bad_batch.missing],
            )
            db.execute(
                "INSERT OR REPLACE INTO gaps VALUES(?,?)",
                (args.source, start.isoformat()),
            )

    try:
        rows, metadata, unchanged = fetch(args.source, previous, start, known, journal)
    except Exception:
        if args.source == "rss" and previous and not start:
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO gaps VALUES(?,?)",
                    (
                        args.source,
                        (
                            as_time(previous["latest"]).date() - timedelta(days=1)
                        ).isoformat(),
                    ),
                )
        raise
    now = datetime.now(UTC)
    age = (now - as_time(metadata["latest"])).total_seconds() / 3600
    stale = bool(args.max_age_hours and age > args.max_age_hours)
    with db:
        remaining = [r for r in rows if r["id"] not in observed]
        db.executemany(
            "DELETE FROM missing WHERE source=? AND id=?",
            [(args.source, r["id"]) for r in remaining if r["id"] not in damaged],
        )
        new = save(db, remaining)
        new.extend(
            json.loads(
                db.execute("SELECT body FROM posts WHERE id=?", (pk,)).fetchone()[0]
            )
            for pk in discovered
        )
        new.sort(key=lambda p: (p["created_at"], p["id"]), reverse=True)

        missing = db.execute(
            "SELECT count(*) FROM missing WHERE source=?", (args.source,)
        ).fetchone()[0]
        if missing:
            metadata["incomplete"] = max(metadata.get("incomplete", 0), missing)
        if metadata.get("incomplete"):
            if metadata.get("repair_start"):
                start = min(
                    start or date.max, date.fromisoformat(metadata["repair_start"])
                )
            begin = min(as_time(x["created_at"]).date() for x in rows) - timedelta(
                days=1
            )
            db.execute(
                "INSERT OR REPLACE INTO gaps VALUES(?,?)",
                (args.source, min(start or date.max, begin).isoformat()),
            )
        elif not unchanged:
            db.execute("DELETE FROM gaps WHERE source=?", (args.source,))
            db.execute(
                "INSERT OR REPLACE INTO cache VALUES(?,?)",
                (args.source, json.dumps(metadata)),
            )
        count = db.execute("SELECT count(*) FROM posts").fetchone()[0]
        latest = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT body FROM posts ORDER BY created_at DESC, id DESC LIMIT 100"
            )
        ]
        status = dict(
            status=(
                "incomplete"
                if metadata.get("incomplete")
                else ("stale" if stale else "ok")
            ),
            skipped=metadata.get("incomplete", 0),
            unresolved_ids=missing,
            checked_at=timestamp(now),
            source=args.source,
            source_latest=metadata["latest"],
            age_hours=round(age, 2),
            not_modified=unchanged,
            new=len(new),
            total=count,
        )
        write_json(args.data_dir / "latest.json", latest)
        write_json(args.data_dir / "new.json", new)
    write_json(args.data_dir / "status.json", status)
    print(json.dumps(status, ensure_ascii=False))
    if metadata.get("incomplete"):
        return 1
    if stale:
        print(
            f"提醒：该来源最近的帖子已过去 {age:.1f} 小时。可能上游延迟，也可能账号没有发帖。",
            file=sys.stderr,
        )
    return 3 if stale else 0


def main():
    ap = argparse.ArgumentParser(
        description="单次同步 @realDonaldTrump 的公开 Truth Social 帖子"
    )
    ap.add_argument(
        "source",
        choices=["rss", "cnn"],
        help="rss = Trump’s Truth，cnn = 仓库推荐的 CNN 归档",
    )
    ap.add_argument(
        "--data-dir", type=Path, default=DEFAULT_DIR, help="默认使用脚本旁的 data 目录"
    )
    ap.add_argument(
        "--backfill-from",
        type=date.fromisoformat,
        metavar="YYYY-MM-DD",
        help="额外补抓 RSS 历史，使用归档站的起始日期",
    )
    ap.add_argument(
        "--max-age-hours",
        type=int,
        default=24,
        help="最新帖子超过此小时数时提醒并返回 3，0 关闭",
    )
    args = ap.parse_args()
    if args.max_age_hours < 0:
        ap.error("--max-age-hours 不能是负数")
    if args.backfill_from and (
        args.source != "rss" or args.backfill_from > datetime.now(UTC).date()
    ):
        ap.error("--backfill-from 仅限 rss 且不能晚于今天（UTC）")
    folder = args.data_dir.expanduser().resolve()
    args.data_dir = folder
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("上一次同步仍在运行，已跳过。", file=sys.stderr)
            return 4
        try:
            with contextlib.closing(sqlite3.connect(folder / "posts.sqlite3")) as db:
                return sync(args, db)
        except Exception as exc:
            error = dict(
                status="error",
                checked_at=timestamp(datetime.now(UTC)),
                source=args.source,
                error=f"{type(exc).__name__}: {exc}",
            )
            print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
            write_json(folder / "status.json", error)
            return 1


if __name__ == "__main__":
    sys.exit(main())
