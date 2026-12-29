"""Daily PRX valuations and weekly repurchases. Run times are China time."""
import argparse
import csv
import io
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import tempfile
if __package__:
    from . import sources as s
else:
    import sources as s

DAY = s.DAY
ASSETS = Path(__file__).resolve().parent / "assets"
CN = timezone(timedelta(hours=8))
WEEK = 7*DAY
START_YEAR = 2026


def monday(d):
    return d-d.weekday()*DAY


def write(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as handle:
        temp = Path(handle.name)
        handle.write(text.encode("utf-8"))
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save_source(day, label, raw):
    """Keep the first observation and later corrections without duplicating unchanged inputs."""
    folder = ROOT / "nav_sources" / date.fromisoformat(day).isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    first = folder / (label + ".txt")
    if not first.exists():
        first.write_bytes(raw)
        return
    if first.read_bytes() == raw or any(p.read_bytes() == raw for p in folder.glob(label + "-*.txt")):
        return
    suffix = datetime.now(CN).strftime("%Y%m%d-%H%M%S-%f")
    (folder / f"{label}-{suffix}.txt").write_bytes(raw)


def archive_sources(nav_html, nav_day, quotes, dates):
    if nav_html is not None:
        save_source(nav_day, "Prosus", (s.NAV+"\n"+s.plain(nav_html)+"\n").encode("utf-8"))
    if quotes is None:
        return
    lines = quotes.decode("utf-8-sig").splitlines()
    header = next(row for row in lines if "Turnover" in row and "Close" in row)
    for line in lines[lines.index(header)+1:]:
        if not line.strip():
            continue
        day = datetime.strptime(next(csv.reader([line], delimiter=";"))[0], "%d/%m/%Y").date().isoformat()
        if day in dates:
            save_source(day, "Euronext", (s.CSV + "\n" + header + "\n" + line + "\n").encode("utf-8"))


def nav_csv(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["估值日","每股NAV(EUR)","PRX收盘价(EUR)","NAV折价率(%)","NAV来源","PRX来源"])
    for row in rows:
        discount = row["discount"]
        writer.writerow([row["date"],row["nav"],row["close"],
                         format(discount*100,".10f") if discount is not None else "",s.NAV,s.XAMS])
    return "\ufeff"+out.getvalue()


def refresh(db, today, deep=False, nav_only=False):
    issues = []
    report_errors = []
    def log(label, err):
        issues.append(label)
        print(label, str(err), file=sys.stderr)

    def report_error(label, err):
        report_errors.append(label)
        print(label, str(err), file=sys.stderr)

    def reports():
        found = {}
        year = today.year
        first = max(START_YEAR, year-1 if today.month==1 else year)
        if not db["weeks"] or deep:
            first = START_YEAR
        elif db["weeks"]:
            first = min(first, date.fromisoformat(max(db['weeks'].keys())).year)
            first = max(START_YEAR, first)
        for y in range(first, year+1):
            found.update(s.feed(y))
        known = {r["url"] for r in db["weeks"].values()}
        cutoff = str(today - 21*DAY)
        if year == START_YEAR and not found:
            raise ValueError("Empty news archive")
        for url, published in sorted(found.items(),key=lambda x:x[1]):
            if url in known and published < cutoff and not deep:
                continue
            try:
                r = s.report(s.fetch(url),url,published)
                if r["end"] < f"{START_YEAR}-01-01" or published > str(today):
                    continue
                previous = db["weeks"].get(r["week"])
                if previous and previous["published"] > published:
                    continue
                if previous and previous["published"] == published and previous["url"] != url and (
                    previous["amount"] != r["amount"] or previous.get("amount_usd") != r["amount_usd"]
                ):
                    raise ValueError("Conflicting releases")
                db["weeks"][r["week"]] = r
            except Exception as exc:
                report_error(f"{published} 公告需复核",exc)

    nav_html = nav_day = quotes = None
    market_days = set()
    with ThreadPoolExecutor(3) as pool:
        report_task = None if nav_only else pool.submit(reports)
        nav_task = pool.submit(s.fetch,s.NAV)
        market_task = pool.submit(s.fetch,s.CSV)
        try:
            day, value = s.valuation(nav_task.result())
            if day > str(today) or (db["nav"] and day < max(db["nav"])):
                raise ValueError("Check NAV date " + day)
            if db["nav"].get(day) != value or not (ROOT/"nav_sources"/day/"Prosus.txt").exists():
                nav_html, nav_day = nav_task.result(), day
            db["nav"][day] = value
        except Exception as exc:
            log("NAV 更新失败，保留已核实估值", exc)
        try:
            prices = s.exchange(market_task.result())
            quotes = market_task.result()
            market_days = {d for d in db["nav"] if d in prices and d < str(today)
                           and (db["market"].get(d) != prices[d] or
                                not (ROOT/"nav_sources"/d/"Euronext.txt").exists())}
            db["market"].update({d:r for d,r in prices.items() if "2025-12-29"<=d<str(today)})
        except Exception as exc:
            log("交易所数据更新失败，保留历史记录",exc)
        if report_task is not None:
            try:
                report_task.result()
            except Exception as exc:
                report_error("公告列表更新失败，保留已核实公告",exc)
    try:
        archive_sources(nav_html, nav_day, quotes if market_days else None, market_days)
    except Exception as exc:
        log("估值来源存档失败", exc)
    if nav_only:
        return issues
    if db["weeks"]:
        latest = max(r["end"] for r in db["weeks"].values())
        if deep or not db["daily"] or max(db["daily"]) < latest:
            try:
                data = s.daily(s.fetch(s.BOOK), date(2025,12,29))
                db["daily"].update({k:v for k,v in data.items() if k<=latest})
            except Exception as exc:
                report_error("逐日表暂未更新，周金额仍取自公告",exc)
    db["reportErrors"] = report_errors
    return issues + report_errors


def turnover(market, days):
    if not days or not all(d in market and market[d]["turnover"]>0 for d in days):
        return None
    return sum(market[d]["turnover"] for d in days)


def build(db, stamp, issues):
    today = stamp.date()
    target = monday(today)-WEEK
    target_days = list(s.trading_days(target))
    market = db["market"]
    if not db["weeks"]:
        raise ValueError("No releases. Previous page kept.")
    weeks = []
    byyear = {}
    seen = set()
    for key, rec in sorted(db["weeks"].items()):
        week = date.fromisoformat(key)
        if week > target:
            continue
        days = list(s.trading_days(week))
        if any(not rec["start"] <= t <= rec["end"] for t in days):
            issues.append(f"{key} 公告覆盖了部分交易日，成交额按整周计算")
        total = turnover(market, days)
        if total is None:
            issues.append(key + " 当周缺少成交额，暂不计算占比")
        perday = db["daily"]
        matched = (all(d in perday for d in days) and
                   sum(perday[d]["shares"] for d in days)==rec["shares"])
        if not matched and all(d in perday for d in days):
            issues.append(key + " 逐日股数与公告存在差异")
        years = sorted(set(int(d[:4]) for d in days))
        allocation = {}
        for y in years:
            if y < START_YEAR:
                continue
            yd = [t for t in days if t.startswith(str(y))]
            daily = sum(perday[d]["amount"] for d in yd) if matched else None
            amount = rec["amount"] if len(years)==1 else daily
            if amount is None:
                issues.append(f"{key} 跨年周尚缺逐日数据，累计额待核实")
            allocation[str(y)]=amount
            byyear.setdefault(y, {})[key] = (amount,daily,yd[-1])
        seen.add(key)
        weeks.append(dict(**rec, turnover=total, ratio=rec["amount"]/total if total else None,
                          allocation=allocation, days=days))
    if not weeks:
        raise ValueError("No completed week yet")
    years = {}
    for y in range(START_YEAR, today.year+1):
        rows = byyear.get(y,{})
        if not rows:
            years[str(y)] = None
            continue
        cursor = monday(date(y,1,1))
        missing = []
        while str(cursor) <= max(rows):
            if any(d.startswith(str(y)) for d in s.trading_days(cursor)) and str(cursor) not in rows:
                missing.append(str(cursor))
            cursor += WEEK
        if missing:
            issues.append(f"{y} 年缺少周公告 " + ", ".join(missing))
        complete = not missing and all(t[0] is not None for t in rows.values())
        years[str(y)] = dict(
            amount=sum(t[0] for t in rows.values()) if complete else None,
            daily=sum(t[1] for t in rows.values()) if complete and all(t[1] is not None for t in rows.values()) else None,
            end=rows[max(rows)][2], n=len(rows))
    nav_rows = []
    for day, value in sorted(db["nav"].items()):
        close = market.get(day,{}).get("close")
        if value <= 0:
            raise ValueError("Invalid NAV on "+day)
        if close is None or close <= 0:
            close = None
        nav_rows.append(dict(date=day, nav=value, close=close, discount=1-close/value if close is not None else None))
    nav = [r for r in nav_rows if r["discount"] is not None]
    if not nav_rows:
        issues.append("尚无可用的 NAV 估值")
    price_day = max(market, default=None)
    nav_notice = ""
    if nav_rows and nav_rows[-1]["close"] is None:
        nav_notice = f"{nav_rows[-1]['date']} 的 NAV 已保存，暂缺同日 PRX 收盘价。"
    elif nav and price_day and nav[-1]["date"] < price_day:
        nav_notice = f"PRX 行情截至 {price_day}，官网 NAV 截至 {nav[-1]['date']}。折价率采用同日价格。"
    if weeks[-1]["week"] < str(target-WEEK):
        issues.append("最近公告已滞后超过一周，需检查披露进度")
    return dict(checked=stamp.strftime("%Y-%m-%d %H:%M"), year=str(today.year),
                buybackChecked=datetime.fromisoformat(db.get("reportStamp",stamp.isoformat())).strftime("%Y-%m-%d %H:%M"),
                navRows=nav_rows, navNotice=nav_notice, priceDay=price_day,
                target=dict(week=str(target), end=target_days[-1], pending=str(target) not in seen,
                            turnover=turnover(market,target_days)),
                years=years, weeks=weeks, valuations=nav, issues=issues,
                links=dict(news=s.NEWS, nav=s.NAV, exchange=s.XAMS, csv=s.CSV, book=s.BOOK, buyback=s.BUYBACK))


def seed_sources(root):
    evidence = json.loads((ASSETS/"evidence.json").read_text(encoding="utf-8"))
    for day, entries in evidence.items():
        for name, text in entries.items():
            if name not in ("Prosus","Euronext"):
                raise ValueError("Unknown evidence type")
            if name=="Prosus":
                text=s.NAV+"\n"+text+"\n"
            if not (root/"nav_sources"/day/(name+".txt")).exists():
                save_source(day,name,text.encode("utf-8"))


def verify(root):
    db = json.loads((root/"history.json").read_text(encoding="utf8"))
    page = (root/"index.html").read_text(encoding="utf8")
    marker = '<script id="dataset" type="application/json">'
    data = json.loads(page.split(marker,1)[1].split("</script>",1)[0])
    rows = data["navRows"]
    if [r["date"] for r in rows] != sorted(db["nav"]):
        raise ValueError("NAV dates mismatch")
    if (root/"nav_history.csv").read_text(encoding="utf-8") != nav_csv(rows):
        raise ValueError("NAV CSV mismatch")
    for r in rows:
        day = r["date"]
        close = db["market"].get(day,{}).get("close")
        value = db["nav"][day]
        expected = 1-close/value if close else None
        if (r["nav"],r["close"],r["discount"])!=(value,close,expected):
            raise ValueError("NAV calculation mismatch "+day)
        if not (root/"nav_sources"/day/"Prosus.txt").is_file():
            raise ValueError("Missing Prosus source on "+day)
        if close and not (root/"nav_sources"/day/"Euronext.txt").is_file():
            raise ValueError("Missing PRX quote on "+day)
    if data["valuations"] != [r for r in rows if r["discount"] is not None]:
        raise ValueError("NAV chart mismatch")
    if any(('id="'+key+'"') not in page for key in ["prices","discount","chart","body","navCSV"]):
        raise ValueError("Dashboard is incomplete")
    if len(data["weeks"])!=len({r["week"] for r in data["weeks"]}):
        raise ValueError("Duplicate repurchase weeks")
    for r in data["weeks"]:
        url = db["weeks"][r["week"]]["url"]
        if (not url.startswith(s.NEWS+"/") or r["url"]!=url or r["amount"]!=db["weeks"][r["week"]]["amount"]
                or r.get("amount_usd") != db["weeks"][r["week"]].get("amount_usd")):
            raise ValueError("Weekly release mismatch")
        total = turnover(db["market"],r["days"])
        if total != r["turnover"] or (r["amount"]/total if total else None) != r["ratio"]:
            raise ValueError("Weekly turnover mismatch")
    for year, y in data["years"].items():
        if y and y["amount"] is not None and y["amount"]!=sum(r["allocation"].get(year,0) for r in data["weeks"]):
            raise ValueError("Annual total mismatch")
    return data


def summary(result, mode):
    def amount(cents):
        return None if cents is None else f"{cents//100}.{cents%100:02d}"
    def pct(ratio):
        return None if ratio is None else f"{ratio:.2%}"
    latest = result["weeks"][-1]
    target = result["target"]
    year = result["year"]
    latest_nav = result["navRows"][-1] if result["navRows"] else None
    last_pair = result["valuations"][-1] if result["valuations"] else None
    print(json.dumps(dict(
        mode=mode,output=str(ROOT/"index.html"),nav_csv=str(ROOT/"nav_history.csv"),
        checked=result["checked"],report_checked=result["buybackChecked"],
        target_start=target["week"],target_end=target["end"],pending=target["pending"],
        target_turnover_eur=amount(target["turnover"]),
        latest_release=dict(start=latest["start"],end=latest["end"],published=latest["published"],
                            shares=latest["shares"],amount_eur=amount(latest["amount"]),
                            amount_usd=amount(latest.get("amount_usd")),
                            turnover_eur=amount(latest["turnover"]),ratio=pct(latest["ratio"]),url=latest["url"]),
        ytd={yr:dict(end=y["end"],amount_eur=amount(y["amount"]),weeks=y["n"]) if y else None
             for yr,y in result["years"].items() if yr in (year,latest["end"][:4])},
        latest_nav=latest_nav,
        latest_pair=dict(date=last_pair["date"],nav_eur=last_pair["nav"],close_eur=last_pair["close"],
                         discount=pct(last_pair["discount"])) if last_pair else None,
        nav_dates=len(result["navRows"]),paired_dates=len(result["valuations"]),
        nav_notice=result["navNotice"],issues=result["issues"]),ensure_ascii=False,indent=2))


def main():
    global ROOT
    parser = argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,default=Path.cwd()/"prosus_tracker",help="Persistent data directory")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true",help="Verify an existing dashboard without network or writes")
    mode.add_argument("--offline", action="store_true", help="Rebuild using last checked data")
    mode.add_argument("--full", action="store_true", help="Re-read the entire release archive")
    mode.add_argument("--nav-only", action="store_true", help="Refresh only NAV and XAMS, keeping the weekly archive")
    args = parser.parse_args()
    ROOT = args.output.expanduser().resolve()
    if args.check:
        result=verify(ROOT)
        summary(result,"check")
        return 2 if result["issues"] else 0
    checked, active_issues = collect(ROOT, now=datetime.now(CN), offline=args.offline,
                                     nav_only=args.nav_only, full=args.full)
    summary(checked,"offline" if args.offline else "nav" if args.nav_only else "weekly")
    return 2 if (active_issues if args.nav_only else checked["issues"]) else 0


def collect(root, *, now, offline=False, nav_only=False, full=False):
    """Update and verify the persistent tracker, returning the data and current acquisition errors."""
    global ROOT
    ROOT = root.expanduser().resolve()
    if ROOT==ASSETS.parent or ASSETS.parent in ROOT.parents:
        raise ValueError("Choose an output directory outside the tracker folder")
    ROOT.mkdir(parents=True,exist_ok=True)
    history=ROOT/"history.json"
    fresh=not history.exists()
    if fresh and any((ROOT/f).exists() for f in ("index.html","nav_history.csv","nav_sources")):
        raise ValueError("Existing output without history.json. Restore its history or choose another --output directory.")
    db = json.loads(((ASSETS/"seed.json") if fresh else history).read_text(encoding="utf8"))
    if not all(isinstance(db.get(k),dict) for k in ("weeks","daily","market","nav")) or not db["weeks"]:
        raise ValueError("Unrecognized history file. Choose a separate output directory.")
    seed_sources(ROOT)
    if offline:
        now = datetime.fromisoformat(db["stamp"])
        issues = db.get("errors",[]).copy()
    else:
        if nav_only:
            db.setdefault("reportStamp",db["stamp"])
        else:
            db["reportStamp"] = now.isoformat()
        issues = refresh(db,now.date(),full,nav_only)
        db.update(stamp=now.isoformat(),errors=issues.copy())
    active_issues = issues.copy()
    if nav_only:
        issues.extend(db.get("reportErrors",[]))
    result = build(db,now,issues)
    template = (ASSETS/"page.html.in").read_text(encoding="utf-8")
    if template.count("@@DATA@@")!=1:
        raise ValueError("Template error")
    page = template.replace("@@DATA@@",json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(',',':')).replace("<",r"\u003c"))
    if not offline or fresh:
        write(history,json.dumps(db,indent=2,ensure_ascii=False,allow_nan=False,sort_keys=True))
    write(ROOT/"index.html",page)
    csv_path = ROOT/"nav_history.csv"
    csv_text = nav_csv(result["navRows"])
    if not csv_path.exists() or csv_path.read_bytes() != csv_text.encode("utf-8"):
        write(csv_path,csv_text)
    return verify(ROOT), active_issues


if __name__ == "__main__":
    raise SystemExit(main())
