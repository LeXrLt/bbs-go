"""Optional public releases. Only fetch the feeds selected in the owner's profile."""

from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import gzip, io, json, os, re, sys, time
from urllib.request import HTTPRedirectHandler, build_opener, Request
import xml.etree.ElementTree as ET
from truth_fetch import UTC, as_time, timestamp
from html.parser import HTMLParser


class Text(HTMLParser):
    """Extract the visible paragraphs of an already selected release."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "template", "style"):
            raise ValueError("non-text release")
        if tag == "br":
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag == "p":
            self.parts.append("\n\n")


FEEDS = {
    "fed": (
        "美联储",
        "https://www.federalreserve.gov/feeds/press_monetary.xml",
        r"https://www\.federalreserve\.gov/newsevents/pressreleases/monetary\d{8}a\.htm",
    ),
    "un": (
        "联合国新闻",
        "https://news.un.org/feed/subscribe/en/news/all/rss.xml",
        r"https://news\.un\.org/(?:feed/view/)?en/story/\d{4}/\d{2}/\d+",
    ),
}


def enabled():
    ids = set(filter(None, os.getenv("TRUTH_FEEDS", "").split(",")))
    if ids - set(FEEDS):
        raise ValueError("invalid TRUTH_FEEDS")
    return sorted(ids)


class Strict(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read(url):
    if url not in {f[1] for f in FEEDS.values()} and not re.fullmatch(
        FEEDS["fed"][2], url
    ):
        raise ValueError("unapproved source")
    cap = 1024 * 1024
    with build_opener(Strict).open(
        Request(url, headers={"Accept-Encoding": "gzip"}), timeout=6
    ) as res:
        data = res.read(cap + 1)
        if len(data) > cap:
            raise ValueError("large response")
        if data.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
                data = gz.read(cap + 1)
        if len(data) > cap or res.status != 200:
            raise ValueError("bad source response")
        return data.decode("utf-8-sig")


def plain(html):
    p = Text()
    p.feed(html)
    p.close()
    return " ".join("".join(p.parts).split())


FED_VERSION = "article-v4"


class Statement(HTMLParser):
    """Use the visible date, release time and continuous paragraphs of one page."""

    def __init__(self):
        super().__init__()
        self.fields = {}
        self.block = None
        self.parts = []
        self.paragraphs = []
        self.ignore = []
        self.article = False
        self.body = False
        self.share = 0
        self.after = False
        self.footer = False
        self.update_tag = None
        self.full = False

    def record(self, key, value):
        if key in self.fields or not value:
            raise ValueError("ambiguous release " + key)
        self.fields[key] = value

    def finish(self):
        s = " ".join("".join(self.parts).split())
        if self.block == "p":
            if s and "clock" in self.fields:
                if re.search(
                    r"\b(?:correction|corrected|withdrawn|supersed\w*|erratum|amendment|updated|revised statement|clarification)\b",
                    s,
                    re.I,
                ):
                    raise ValueError("possible correction")
                self.paragraphs.append(s)
        elif self.block:
            self.record(self.block, s)
        self.block = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        # Bound the article, including inter-paragraph text and inline markup.
        # A changed layout must not silently turn two non-adjacent passages
        # into one authoritative excerpt. Only the existing share menu is skipped.
        a = dict(attrs)
        ident = (a.get("id") or "").casefold()
        classes = (a.get("class") or "").casefold().split()
        if not self.ignore:
            if tag == "html":
                self.full = True
            if ident == "article":
                if self.article or self.body:
                    raise ValueError("duplicate article")
                self.article = True
            if "releasetime" in classes:
                if tag != "p" or self.body:
                    raise ValueError("invalid release field")
                self.body = True
            update = ident == "lastupdate" or "lastupdate" in classes
            if self.body and not self.after:
                if (
                    len(a) != len(attrs)
                    or "hidden" in a
                    or "style" in a
                    or a.get("aria-hidden") == "true"
                    or "hidden" in classes
                ):
                    raise ValueError("ambiguous release markup")
                if tag == "ul" and (
                    self.share or (self.block == "clock" and "list-unstyled" in classes)
                ):
                    if not self.share:
                        self.finish()
                    self.share += 1
                if self.share:
                    return
                if update:
                    self.finish()
                    self.block = "updated"
                    self.update_tag = tag
                    return
                if tag not in (
                    "p",
                    "div",
                    "a",
                    "span",
                    "em",
                    "b",
                    "strong",
                    "i",
                    "sup",
                    "br",
                    "sub",
                ) or (self.block == "p" and tag in ("div", "p")):
                    raise ValueError("unexpected release element")
                if tag == "p" and "releasetime" not in classes and attrs:
                    raise ValueError("noncanonical paragraph")
            elif update:
                raise ValueError("ambiguous last update")
        if tag in ("style", "script", "template", "noscript", "svg"):
            if self.block and ("day" in self.fields or self.block != "p"):
                raise ValueError("nontext in release")
            self.ignore.append(tag)
        if self.ignore:
            return
        a = dict(attrs)
        classes = (a.get("class") or "").casefold().split()
        if tag in ("meta", "p", "div") and len(a) != len(attrs):
            raise ValueError("duplicate property")
        if tag == "meta" and (a.get("property") or "").casefold() == "og:url":
            self.record("url", a.get("content"))
        # p may close implicitly before a sibling list in the official HTML.
        if tag in (
            "p",
            "ul",
            "ol",
            "div",
            "article",
            "section",
            "header",
            "footer",
            "h1",
            "h2",
            "h3",
            "h4",
        ):
            self.finish()
        if tag == "p":
            self.block = (
                "day"
                if "article__time" in classes
                else "clock" if "releasetime" in classes else "p"
            )
        elif (a.get("id") or "").casefold() == "lastupdate":
            self.block = "updated"
        elif tag == "br":
            self.parts.append(" ")
        if self.block and (
            "hidden" in a
            or re.search(
                r"display\s*:\s*none|visibility\s*:\s*hidden",
                a.get("style") or "",
                re.I,
            )
        ):
            raise ValueError("hidden release text")

    def handle_endtag(self, tag):
        if self.share:
            if tag == "ul":
                self.share -= 1
            return
        if self.update_tag and tag == self.update_tag:
            self.finish()
            self.after = True
            self.update_tag = None
            return
        if self.ignore:
            if tag == self.ignore[-1]:
                self.ignore.pop()
            return
        if tag in ("p", "div", "article", "section", "body"):
            self.finish()

    def handle_data(self, data):
        if self.share:
            if re.search("correction|withdrawn|supersed|revised statement", data, re.I):
                raise ValueError("possible correction")
            return
        if self.body and not self.after and not self.block and data.strip():
            raise ValueError("unaccounted article text")
        if self.block and not self.ignore and not self.after:
            self.parts.append(data)

    def extract(self, url, rss_time):
        from zoneinfo import ZoneInfo

        self.close()
        self.finish()
        if (
            self.share
            or self.update_tag
            or (self.full and not self.article)
            or (self.article and "updated" not in self.fields)
        ):
            raise ValueError("incomplete release")
        if self.ignore or self.fields.get("url") != url:
            raise ValueError("release URL")
        day = self.fields.get("day", "")
        calendar = datetime.strptime(day, "%B %d, %Y")
        if (
            "updated" in self.fields
            and datetime.strptime(self.fields["updated"], "Last Update: %B %d, %Y")
            != calendar
        ):
            raise ValueError("later revision")
        m = re.fullmatch(
            r"For release at (\d{1,2}):(\d{2})\s*(?:([ap])\.?m\.?)?\s+(E[DS]?T)",
            self.fields.get("clock", ""),
            re.I,
        )
        if not m:
            raise ValueError("release clock")
        h = int(m[1])
        minute = int(m[2])
        tz = ZoneInfo("America/New_York")
        if m[3]:
            if not 1 <= h <= 12:
                raise ValueError("release hour")
            h = h % 12 + 12 * (m[3].casefold() == "p")
        dt = calendar.replace(hour=h, minute=minute, tzinfo=tz)
        if dt.utcoffset() != dt.replace(fold=1).utcoffset() or m[4].upper() not in (
            "ET",
            dt.tzname(),
        ):
            raise ValueError("zone conflict")
        if (
            not url.endswith(dt.strftime("%Y%m%d") + "a.htm")
            or timestamp(dt) != rss_time
        ):
            raise ValueError("release mismatch")
        excerpt = []
        tail = False
        decision = False
        for part in self.paragraphs:
            if re.match(r"For media inquiries|Implementation Note", part, re.I):
                if not decision:
                    raise ValueError("misplaced release footer")
                tail = True
                continue
            if tail:
                raise ValueError("unrecognized addendum")
            if re.search("target range for the federal funds rate", part, re.I):
                decision = True
            excerpt.append(part)
        complete = "\n\n".join(excerpt)
        if not decision or len(complete) > 2500:
            raise ValueError("no complete decision available")
        return complete, timestamp(dt)


def rss_field(item, name, required=True):
    tags = [n for n in item if n.tag.split("}")[-1].casefold() == name.casefold()]
    if not tags and not required:
        return ""
    if len(tags) != 1 or tags[0].tag != name or len(tags[0]):
        raise ValueError("ambiguous RSS " + name)
    return (tags[0].text or "").strip()


def parse(feed, xml, reader=None):
    reader = reader or read
    if "<!DOCTYPE" in xml.upper():
        raise ValueError("unexpected DTD")
    origin, _, pattern = FEEDS[feed]
    root = ET.fromstring(xml)
    if root.tag != "rss" or len(root.findall("channel")) != 1:
        return
    items = root.findall("channel/item")
    if len(items) > 1000:
        return
    # Validate uniqueness before yielding the first record. A conflicting second
    # item is evidence too, even when it falls outside the normal 80-item window.
    seen = set()
    entries = []
    try:
        for item in items:
            url = rss_field(item, "link")
            if not re.fullmatch(pattern, url):
                continue
            if url in seen:
                return
            seen.add(url)
            title = plain(rss_field(item, "title"))
            date_raw = rss_field(item, "pubDate")
            if not re.fullmatch(
                r"(?:[A-Za-z]{3},\s*)?\d{1,2} [A-Za-z]{3} \d{4} \d{2}:\d{2}(?::\d{2})? (?:[+-]\d{4}|GMT|UTC|[ECMP][DS]T)",
                date_raw,
            ):
                return
            dt = parsedate_to_datetime(date_raw)
            date = timestamp(dt)
            if "," in date_raw and date_raw[:3].lower() != dt.strftime("%a").lower():
                return
            if not title or as_time(date) > datetime.now(UTC):
                return
            text = plain(rss_field(item, "description", False))
            if feed == "fed":
                if title != "Federal Reserve issues FOMC statement":
                    continue
                if rss_field(item, "guid", False) not in ("", url):
                    return
            entries.append(
                dict(
                    feed=feed,
                    origin=origin,
                    url=url,
                    title=title[:180],
                    date=date,
                    text=text[:2500],
                )
            )
        if feed == "fed" and entries:
            record = max(entries, key=lambda e: e["url"])
            page = Statement()
            page.feed(reader(record["url"]))
            text, clock = page.extract(record["url"], record["date"])
            record.update(text=text[:2500], extractor=FED_VERSION, release_time=clock)
            yield record
        elif feed != "fed":
            yield from (d for d in entries[:80] if d["text"])
    except (ValueError, OverflowError, TypeError, KeyError, IndexError):
        return


def refresh(db):
    for feed in enabled():
        now = int(time.time())
        prev = db.execute("SELECT ts FROM refresh WHERE feed=?", (feed,)).fetchone()
        if (
            feed == "fed"
            and prev
            and not db.execute(
                "SELECT 1 FROM releases WHERE feed='fed' AND item LIKE '%article-v4%' LIMIT 1"
            ).fetchone()
        ):
            prev = None
        if prev and 0 <= now - prev[0] < 1800:
            continue
        try:
            try:
                response = read(FEEDS[feed][1])
                records = list(parse(feed, response))
            except (ET.ParseError, ValueError, UnicodeError):
                records = []
            if not records:
                # A readable but inconsistent feed invalidates earlier approvals.
                # Retain release_history as an audit trail, not as live evidence.
                with db:
                    db.execute("DELETE FROM releases WHERE feed=?", (feed,))
                    db.execute("DELETE FROM refresh WHERE feed=?", (feed,))
                raise ValueError("no valid materials")
            with db:
                # The validated set is authoritative. A URL that disappeared or
                # lost eligibility must not survive as an unexamined cached item.
                active = {row["url"] for row in records}
                for (old_url,) in db.execute(
                    "select url from releases where feed=?", (feed,)
                ).fetchall():
                    if old_url not in active:
                        db.execute("delete from releases where url=?", (old_url,))
                for d in records:
                    old = db.execute(
                        "SELECT item FROM releases WHERE url=?", (d["url"],)
                    ).fetchone()
                    if not old:
                        old = db.execute(
                            "SELECT item FROM release_history WHERE url=? ORDER BY observed_at DESC LIMIT 1",
                            (d["url"],),
                        ).fetchone()
                        if old:
                            prior = json.loads(old[0])
                            stable = {
                                k: v
                                for k, v in prior.items()
                                if k not in ("observed_at", "edited_seen")
                            }
                            if stable == d:
                                db.execute(
                                    "INSERT OR REPLACE INTO releases VALUES(?,?,?,?)",
                                    (d["url"], feed, d["date"], old[0]),
                                )
                                continue
                    if old:
                        prior = json.loads(old[0])
                        prior.pop("edited_seen", None)
                        prior.pop("observed_at", None)
                        if feed == "fed" and prior.get("extractor") == "paragraphs-v2":
                            prior.update(
                                extractor=FED_VERSION, release_time=d["release_time"]
                            )
                            if prior == d:
                                prev_data = json.loads(old[0])
                                prev_data.update(
                                    extractor=FED_VERSION,
                                    release_time=d["release_time"],
                                )
                                db.execute(
                                    "UPDATE releases SET item=? WHERE url=?",
                                    (json.dumps(prev_data), d["url"]),
                                )
                                continue
                        if prior == d:
                            continue
                        d["edited_seen"] = timestamp(datetime.now(UTC))
                    d["observed_at"] = timestamp(datetime.now(UTC))
                    db.execute(
                        "INSERT OR IGNORE INTO release_history VALUES(?,?,?)",
                        (d["url"], d["observed_at"], json.dumps(d)),
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO releases VALUES(?,?,?,?)",
                        (d["url"], feed, d["date"], json.dumps(d)),
                    )
                db.execute(
                    "DELETE FROM releases WHERE date<?",
                    (timestamp(datetime.now(UTC) - timedelta(days=60)),),
                )
                db.execute(
                    "DELETE FROM release_history WHERE observed_at<?",
                    (timestamp(datetime.now(UTC) - timedelta(days=60)),),
                )
                db.execute("INSERT OR REPLACE INTO refresh VALUES(?,?)", (feed, now))
            print(feed, len(records), "materials", file=sys.stderr)
        except Exception as exc:
            print(feed, "background unavailable", type(exc).__name__, file=sys.stderr)
