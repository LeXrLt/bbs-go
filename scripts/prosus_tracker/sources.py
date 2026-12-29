"""Public issuer releases, NAV summary, trade-date file and XAMS historical data."""
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from html.parser import HTMLParser
from http.client import HTTPException
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import posixpath
import csv
import io
import json
import os
import re
import shutil
import subprocess
import time

HOST = "https://www.prosus.com"
NEWS = HOST + "/news-insights"
NAV = HOST + "/investors/investing-in-prosus/net-asset-value"
BUYBACK = HOST + "/investors/share-information/share-buyback-programmes"
BOOK = HOST + "/~/media/Files/P/prosus-corp-v2/share-buyback-programmes/prosus-share-buyback.xlsx"
ISIN = "NL0013654783"
XAMS = "https://live.euronext.com/en/product/equities/" + ISIN + "-XAMS"
CSV = ("https://live.euronext.com/en/ajax/AwlHistoricalPrice/getFullDownloadAjax/"
       + ISIN + "-XAMS?format=csv&decimal_separator=.&date_form=d%2Fm%2FY")
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"}
DAY = timedelta(days=1)


def fetch(url):
    limit = 64*1024*1024 if url == BOOK else 8*1024*1024
    # System curl uses the system trust store and fast IPv4/IPv6 fallback.
    curl = shutil.which("curl")
    if curl:
        args = [curl, "-q", "--fail", "--silent", "--show-error", "--location",
                "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "12",
                "--max-time", "100" if url == BOOK else "28",
                "--max-filesize", str(limit), "--user-agent", HEADERS["User-Agent"], url]
        try:
            env = os.environ.copy()
            env.pop("BBSGO_USER_TOKEN", None)
            proc = subprocess.run(args, capture_output=True, timeout=105 if url==BOOK else 32, env=env)
            if proc.returncode == 0 and 0 < len(proc.stdout) <= limit:
                return proc.stdout
        except (OSError, subprocess.TimeoutExpired):
            pass
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers=HEADERS), timeout=50 if url == BOOK else 22) as response:
                data = response.read(limit+1)
                if len(data) > limit:
                    raise ValueError("Oversized source response")
                return data
        except (OSError, HTTPException) as exc:
            if attempt == 2 or (isinstance(exc,HTTPError) and exc.code in (400,401,403,404)):
                raise
            time.sleep(2 ** attempt)


def money(value):
    """Store integer cents in the currency of the source amount."""
    return int((Decimal(str(value).replace(",", ""))*100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def english(value):
    day, month, year = value.strip().split()
    i = 'jan feb mar apr may jun jul aug sep oct nov dec'.split().index(month[:3].lower())
    return date(int(year), i+1, int(day))


class TextReader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("style","script","template"):
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in ("style","script","template"):
            self.skip = max(0, self.skip-1)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def plain(html):
    reader = TextReader()
    reader.feed(html.decode("utf-8-sig"))
    reader.close()
    return " ".join(" ".join(reader.parts).split())


def feed(year):
    items = {}
    page = 1
    while True:
        url = f"{NEWS}?async=1&category=*&newsType=*&geography=*&year={year}&searchtext=repurchase&page={page}"
        payload = json.loads(fetch(url))
        meta = payload["meta"]
        if not payload["data"] and int(meta["totalCount"]) == 0:
            break
        if int(meta["currentPage"]) != page:
            raise ValueError("Unexpected page in Prosus feed")
        for item in payload["data"]:
            if not re.search(r"repurchase programme", item["title"], re.I):
                continue
            if not item["link"].startswith("/news-insights/"):
                raise ValueError("Unexpected announcement URL")
            items[HOST+item["link"]] = english(item["date"]).isoformat()
        if page >= int(meta["totalPages"]):
            break
        if page >= 25:
            raise ValueError("Unexpected pagination")
        page += 1
    return items


def report(html, url, published):
    text = plain(html)
    d = r"(\d{1,2} [A-Za-z]+ \d{4})"
    m = re.search(r"period (?:between|from) "+d+r" (?:and|to) "+d+
                  r",? Prosus repurchased ([\d,]+) Prosus Shares at an average price of (?:€|EUR)\s*([\d.]+)"
                  r" per share for a total consideration of (?:€|EUR)\s*([\d,]+\.\d{2})"
                  r"(?:\s*\(\s*(?:US\$|USD)\s*(\d{1,3}(?:,\d{3})+\.\d{2}|\d+\.\d{2})\s*\))?", text, re.I)
    if ISIN not in text or not m:
        raise ValueError("Unrecognised PRX announcement " + url)
    start, end = english(m[1]), english(m[2])
    monday = start - start.weekday() * DAY
    if not (start <= end <= monday + 6*DAY and end <= date.fromisoformat(published)):
        raise ValueError("Check reporting period " + url)
    shares, amount = int(m[3].replace(",", "")), money(m[5])
    if shares <= 0 or amount <= 0 or abs(amount/100/shares/float(m[4])-1) > 0.1:
        raise ValueError("Check reported price and units " + url)
    # Use only the USD equivalent attached to this PRX total, never a later amount or FX estimate.
    usd = money(m[6]) if m[6] else None
    return dict(start=str(start), end=str(end), week=str(monday), published=published,
                shares=shares, amount=amount, amount_usd=usd or None, url=url)


def valuation(html):
    text = plain(html)
    m = re.search(r"Prosus Net Asset Value Summary.{0,64}?(\d{1,2} [a-z]+ \d{4})",text,re.I)
    values = re.findall(r"Net asset value per share \(EUR\)\s+([\d.]+)",text,re.I)
    if not m or len(set(values)) != 1 or float(values[0]) <= 0:
        raise ValueError("NAV summary has changed")
    return str(english(m[1])), float(values[0])


def exchange(data):
    lines = data.decode("utf-8-sig").splitlines()
    if ISIN not in lines[:5]:
        raise ValueError("XAMS file missing PRX identifier")
    header = next(i for i,row in enumerate(lines) if "Turnover" in row and "Close" in row)
    prices = {}
    for r in csv.DictReader(lines[header:], delimiter=';'):
        key = datetime.strptime(r["Date"], "%d/%m/%Y").date().isoformat()
        if not r["Close"] or not r["Turnover"]:
            continue
        turnover, close = money(r["Turnover"]), float(r["Close"])
        if key in prices or close <= 0 or turnover <= 0:
            raise ValueError("Invalid PRX price record " + key)
        prices[key] = dict(close=close, turnover=turnover)
    if len(prices) < 5:
        raise ValueError("XAMS data is incomplete")
    return prices


def _summary_rows(z):
    # Read only the named summary and cached cell values. Do not evaluate workbook formulas.
    def xml(name):
        if z.getinfo(name).file_size > 12*1024*1024:
            raise ValueError("Unexpected workbook layout")
        return ET.fromstring(z.read(name))

    book = xml("xl/workbook.xml")
    props = book.find("{*}workbookPr")
    if props is not None and props.get("date1904") in ("1","true"):
        raise ValueError("Unexpected Excel date system")
    sheet = next(t for t in book.findall(".//{*}sheet") if t.get("name") == "Daily Trade Summary")
    rel_id = next(v for k,v in sheet.attrib.items() if k.endswith("}id"))
    path = next(t.get("Target") for t in xml("xl/_rels/workbook.xml.rels") if t.get("Id")==rel_id)
    root = xml(posixpath.normpath(posixpath.join("xl",path)).lstrip("/"))
    rows = root.findall(".//{*}row")
    wanted = {int(c.findtext("{*}v")) for r in rows for c in r
              if c.get("t")=="s" and re.fullmatch("[A-F][0-9]+",c.get("r",""))}
    strings = {}
    if wanted:
        if z.getinfo("xl/sharedStrings.xml").file_size > 96*1024*1024:
            raise ValueError("Unexpected shared string table")
        with z.open("xl/sharedStrings.xml") as f:
            index = 0
            for _, node in ET.iterparse(f,events=("end",)):
                if node.tag.endswith("}si"):
                    if index in wanted:
                        strings[index] = "".join(t.text or "" for t in node.iter("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}t"))
                        if len(strings) == len(wanted):
                            break
                    index += 1
                    node.clear()

    for r in rows:
        fields = {}
        for c in r:
            col = c.get("r","").rstrip("0123456789")
            if col not in {"A","B","C","D","E","F"}:
                continue
            raw = c.findtext("{*}v")
            kind = c.get("t","n")
            if kind == "inlineStr":
                fields[col] = "".join(c.itertext())
            elif raw:
                fields[col] = (strings[int(raw)] if kind=="s" else
                               Decimal(raw) if kind=="n" else raw)
        yield tuple(fields.get(k) for k in "ABCDEF")


def daily(data, since):
    result, begun = {}, False
    with ZipFile(io.BytesIO(data)) as z:
        for label, dt, shares, _, amount, currency in _summary_rows(z):
            if dt == "Trade Date" and amount == "Gross Consideration" and "EURUSD" in str(currency):
                begun = True
                continue
            # Column A distinguishes daily entries from "Week ending". B is the actual date.
            if not begun or not isinstance(label,Decimal) or not isinstance(dt,Decimal):
                continue
            trade_date = date(1899,12,30) + timedelta(days=int(dt))
            if trade_date < since or amount is None:
                continue
            key = str(trade_date)
            if key in result or not isinstance(amount,Decimal) or amount < 0:
                raise ValueError("Bad daily repurchase entry " + key)
            result[key] = dict(amount=money(amount), shares=int(shares or 0))
    if not result:
        raise ValueError("Daily trade summary missing")
    return result


def easter(year):
    # Gregorian Easter Sunday (Meeus/Jones/Butcher).
    a = year % 19
    b, c = divmod(year,100)
    d, e = divmod(b,4)
    f = (b+8)//25
    g = (b-f+1)//3
    h = (19*a+b-d-g+15)%30
    i, k = divmod(c,4)
    ell = (32+2*e+2*i-h-k)%7
    m = (a+11*h+22*ell)//451
    month, offset = divmod(h+ell-7*m+114,31)
    return date(year,month,offset+1)


def trading_days(monday):
    # Euronext Amsterdam cash equities. Christmas Eve and New Year's Eve may be short sessions.
    for n in range(5):
        d = monday + n*DAY
        if (d.month,d.day) in {(1,1), (5,1), (12,25), (12,26)}:
            continue
        if d.month in (3,4):
            if d in (easter(d.year)-2*DAY, easter(d.year)+DAY):
                continue
        yield str(d)
