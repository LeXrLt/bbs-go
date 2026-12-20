"""Bounded, opt-in background searches. Only collect/run may populate the cache."""

from datetime import date, datetime, timedelta
import json, re, sys, time
from urllib.parse import urlencode

import sources
from truth_fetch import UTC, URL, as_time, timestamp

# The search service sees a predefined term and a calendar window, never the
# post, names extracted from it, user links, generated prompts or credentials.
TOPICS = {
    "register": {
        "election interference": r"election (?:interference|fraud|integrity)|crossfire hurricane",
        "voting": r"vot(?:e|ing|er)s?|ballots?|elections?",
        "tariffs": r"tariffs?|import dut(?:y|ies)",
        "immigration": r"immigra(?:nts?|tion)|asylum|deportations?|border security",
        "sanctions": r"sanctions?|embargo",
        "inflation": r"inflation|consumer price index",
        "interest rates": r"interest rates?|fomc|federal reserve",
        "trade": r"trade (?:agreement|deficit|deal|war|policy)|exports?|imports?",
        "executive order": r"executive orders?",
    },
    "uk": {
        "ceasefire": r"cease[- ]?fire|truce",
        "Ukraine": r"ukrain(?:e|ian)|kyiv|zelensk(?:y|yy)",
        "Gaza": r"gaza|hamas|palestini(?:an|ans)",
        "NATO": r"nato|north atlantic treaty",
        "Iran": r"iran(?:ian)?|tehran",
        "Israel": r"israel(?:i)?",
        "Russia": r"russia(?:n)?|moscow|putin",
        "sanctions": r"sanctions?|embargo",
        "trade deal": r"trade (?:agreement|deal)",
    },
}


def terms(text, feed):
    text = re.sub(URL, "", text, flags=re.I)
    return [
        term
        for term, pattern in TOPICS[feed].items()
        if re.search(r"\b(?:" + pattern + r")\b", text, re.I)
    ]


def queries(post):
    day = as_time(post["created_at"]).astimezone(UTC).date()
    for feed in sources.enabled():
        if feed in TOPICS:
            for term in terms(post["content"], feed)[:2]:
                yield feed, term, day.isoformat()


def endpoint(feed, term, day):
    if term not in TOPICS[feed]:
        raise ValueError("unapproved query")
    end = date.fromisoformat(day)
    start = end - timedelta(days=30)
    if feed == "register":
        params = {
            "conditions[term]": term,
            "conditions[publication_date][gte]": start,
            "conditions[publication_date][lte]": end,
            "per_page": 12,
            "order": "relevance",
        }
    else:
        params = {
            "q": term,
            "filter_content_store_document_type": "press_release",
            "filter_public_timestamp": f"from:{start},to:{end}",
            "fields": "title,link,description,public_timestamp",
            "count": 10,
        }
    return sources.FEEDS[feed][1] + "?" + urlencode(params)


def publication_day(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("invalid publication date")
    return day


def parse(feed, day, raw):
    rows = json.loads(raw)["results"]
    if not isinstance(rows, list) or len(rows) > 12:
        raise ValueError("bad search results")
    end = date.fromisoformat(day)
    origin, _, pattern = sources.FEEDS[feed]
    records = {}
    for row in rows:
        title = sources.plain(row["title"])
        if feed == "register":
            published = row["publication_date"]
            dt = publication_day(published)
            url = row["html_url"]
            expected = f"https://www.federalregister.gov/documents/{dt:%Y/%m/%d}/{row['document_number']}/"
            if not url.startswith(expected):
                continue
            text = sources.plain(row.get("abstract") or "")
        else:
            url = "https://www.gov.uk" + row["link"]
            published = timestamp(as_time(row["public_timestamp"]))
            dt = as_time(published).date()
            text = sources.plain(row.get("description") or "")
        if (
            not title
            or not text
            or not re.fullmatch(pattern, url)
            or not end - timedelta(days=30) <= dt <= end
        ):
            continue
        item = dict(
            feed=feed,
            origin=origin,
            url=url,
            title=title[:180],
            date=published,
            text=text[:2500],
        )
        if records.setdefault(url, item) != item:
            raise ValueError("conflicting search results")
    return list(records.values())


def refresh(db, posts):
    if not sources.SEARCH.intersection(sources.enabled()):
        return
    now = int(time.time())
    with db:
        db.execute("DELETE FROM searches WHERE ts<?", (now - 60 * 86400,))
        db.execute(
            "DELETE FROM releases WHERE feed IN ('uk','register') "
            "AND NOT EXISTS (SELECT 1 FROM searches WHERE searches.url=releases.url)"
        )
        db.execute(
            "DELETE FROM release_history WHERE observed_at<?",
            (timestamp(datetime.now(UTC) - timedelta(days=60)),),
        )
    attempts = 0
    for query in dict.fromkeys(q for p in posts for q in queries(p)):
        previous = db.execute(
            "SELECT ts FROM searches WHERE feed=? AND term=? AND day=?", query
        ).fetchone()
        if previous and 0 <= now - previous[0] < 1800:
            continue
        feed, term, day = query
        if attempts >= 6:
            break
        attempts += 1
        try:
            raw = sources._request(endpoint(*query))
            items = parse(feed, day, raw)
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            OverflowError,
            RecursionError,
        ):
            # Never retain the old result set after receiving conflicting data.
            with db:
                db.execute(
                    "DELETE FROM searches WHERE feed=? AND term=? AND day=?", query
                )
            print(feed, "invalid search response", file=sys.stderr)
            continue
        except Exception as exc:
            print(feed, "search unavailable", type(exc).__name__, file=sys.stderr)
            continue
        with db:
            db.execute("DELETE FROM searches WHERE feed=? AND term=? AND day=?", query)
            for item in items:
                sources.remember(db, item)
            # Cache empty results too. The empty URL cannot join a release.
            db.executemany(
                "INSERT INTO searches VALUES(?,?,?,?,?)",
                [(*query, now, item["url"]) for item in items] or [(*query, now, "")],
            )
        print(feed, len(items), "search results", file=sys.stderr)


def cached(db, post):
    """Match only this post's topics and window. No network during review/push."""
    seen = set()
    for query in queries(post):
        feed, term, _ = query
        rows = db.execute(
            "SELECT url,item FROM searches JOIN releases USING(feed,url) "
            "WHERE feed=? AND term=? AND day=? ORDER BY url",
            query,
        )
        for url, raw in rows:
            if url in seen:
                continue
            try:
                item = json.loads(raw)
                if (
                    item["url"] == url
                    and item["feed"] == feed
                    and term in terms(item["title"] + " " + item["text"], feed)
                ):
                    seen.add(url)
                    yield item
            except (ValueError, TypeError, KeyError, RecursionError):
                continue


def eligible(item, low, at):
    if item["feed"] == "register":
        # Publication day, not an instant. Even during DST, wait until the
        # whole possible Eastern day is over. Never pass that bound as a time.
        day = publication_day(item["date"])
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        return low <= start and start + timedelta(hours=29) <= at
    return low <= as_time(item["date"]) < at
