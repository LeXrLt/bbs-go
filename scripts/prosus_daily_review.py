#!/usr/bin/env python3
"""Collect Prosus data, save a dated Markdown report and optionally send it to BBS."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote

import push_daily_review as bbs
from prosus_tracker import sources, update


def previous_week(day: date) -> date:
    return update.monday(day) - update.WEEK


def needs_weekly_refresh(root: Path, now: datetime) -> bool:
    """Initialize the ledger once; catch up on failed or late Wednesday releases."""
    path = root / "history.json"
    if not path.exists():
        return True
    db = json.loads(path.read_text(encoding="utf-8"))
    if db.get("reportErrors"):
        return True
    day = now.date() - update.DAY
    due = update.monday(day) + 2 * update.DAY
    if now.date() < due or (now.date() == due and now.hour < 9):
        return False
    return not db["weeks"].get(str(previous_week(day)), {}).get("amount_usd")


def usd(release: dict) -> str:
    cents = release.get("amount_usd")
    if cents is None:
        return "待核实"
    if type(cents) is not int or cents <= 0:
        raise ValueError("回购美元金额无效")
    return f"${cents // 100:,}.{cents % 100:02d}"


def period(release: dict) -> str:
    if not release["url"].startswith(sources.NEWS + "/"):
        raise ValueError("公告来源无效")
    url = quote(release["url"], safe=":/%")
    return (f'{release["start"]} 至 {release["end"]}，'
            f'[{release["published"]} 公告]({url})')


def render_review(data: dict, day: date) -> str:
    """Use the review day's calendar week, not the collector's run date or newest release."""
    target = previous_week(day)
    cutoff = day.isoformat()
    releases = [r for r in data["weeks"] if r["week"] <= str(target)
                and r["end"] <= r["published"] <= cutoff]
    latest = max(releases, key=lambda r: r["week"], default=None)
    if latest and latest["week"] == str(target):
        buyback = usd(latest)
        text = f"**PRX 回购**：{period(latest)}。"
        if not latest.get("amount_usd"):
            text += "未取得公告中的美元金额，不按汇率估算。"
    else:
        buyback = "待披露" if data["buybackChecked"][:10] >= cutoff else "待更新"
        text = (f"**PRX 回购**：{target} 至 {target + 6 * update.DAY} 的回购公告{buyback}。"
                f"[查看公告]({sources.NEWS})")
        if latest:
            text += f"\n\n最近已披露（非上周）：{period(latest)}，回购金额（USD）{usd(latest)}。"

    # Tracker verification checks NAV and PRX close against the same day's source files.
    rows = [r for r in data["navRows"] if r["date"] <= cutoff]
    pair = next((r for r in reversed(rows) if r["discount"] is not None), None)
    discount = "待配对"
    nav = f"[每股 NAV]({sources.NAV})"
    close = f"[PRX 收盘价]({sources.XAMS})"
    if pair:
        discount = f'{pair["discount"]:.2%}'
        valuation = (f'**折价率**：{pair["date"]}，{nav} €{pair["nav"]:.2f}，'
                     f'{close} €{pair["close"]:.2f}。')
    else:
        valuation = f"**折价率**：暂无同一交易日的{nav}和{close}，暂不计算。"
    if rows and rows[-1]["close"] is None:
        valuation += f' {rows[-1]["date"]} 的 NAV 已发布，暂缺同日收盘价。'

    return f"""# Prosus 跟踪 · {day}

## 核心指标

| 指标 | 数值 |
| --- | --- |
| 上周回购（USD） | {buyback} |
| NAV Discount | {discount} |

{text}

{valuation}
"""


def run(args: argparse.Namespace, now: datetime) -> None:
    root = args.output.expanduser().resolve()
    requested = date.fromisoformat(bbs.parse_report_date(args.date)) if args.date else None
    if requested and requested >= now.date():
        raise ValueError("复盘日期必须早于采集日期")
    if args.offline:
        root = root / "preview"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (root / ".review.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("已有 Prosus 任务运行中，请稍后重试") from exc
        reports = root / "reports"
        if args.resend:
            day = date.fromisoformat(bbs.parse_report_date(args.resend))
            path = reports / f"{day}.md"
        else:
            nav_only = not (args.offline or args.weekly or needs_weekly_refresh(root, now))
            data, errors = update.collect(root, now=now, offline=args.offline, nav_only=nav_only)
            if errors:
                raise ValueError("采集失败，未生成或上传报告：" + "；".join(errors))
            for warning in data["issues"]:
                print(f"采集提示：{warning}", file=sys.stderr)
            # Offline runs use the original snapshot's clock, in an isolated directory.
            checked = date.fromisoformat(data["checked"][:10])
            day = requested or checked - update.DAY
            if day >= checked:
                raise ValueError("复盘日期必须早于采集日期")
            content = render_review(data, day)
            if args.offline:
                content = content.replace("# Prosus 跟踪", "# 离线预览 · Prosus 跟踪", 1)
            reports.mkdir(exist_ok=True)
            path = reports / f"{day}.md"
            update.write(path, content)
            print(f"{'离线预览' if args.offline else '已保存'}：{path}", flush=True)

        if args.push:
            content = bbs.read_markdown(str(path))
            if not content.startswith(f"# Prosus 跟踪 · {day}\n"):
                raise ValueError("文件内复盘日期不匹配，取消推送")
            result = bbs.upload(
                base_url=os.environ.get("BBS_BASE_URL", ""),
                report_date=str(day), kind="prosus", markdown=content,
                token=bbs.load_token(),
            )
            print(f"{result['result']}: {day} prosus")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path.home() / "prosus-data")
    parser.add_argument("--push", action="store_true", help="上传到 BBS（默认只保存）")
    parser.add_argument("--date", help="复盘日期 YYYY-MM-DD，默认北京时间昨天")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--weekly", action="store_true", help="同时更新周回购公告")
    mode.add_argument("--offline", action="store_true", help="仅用内置历史快照离线验收")
    mode.add_argument("--resend", metavar="YYYY-MM-DD", help="重推已保存文件，不重新采集，需 --push")
    args = parser.parse_args(argv)
    if args.offline and args.push:
        parser.error("离线预览不允许推送")
    if args.resend and (not args.push or args.date):
        parser.error("重推请使用 --resend YYYY-MM-DD --push，不要另传 --date")
    try:
        run(args, datetime.now(update.CN))
    except (OSError, ValueError, KeyError, bbs.UploadError) as exc:
        message = str(exc)
        token = os.environ.get(bbs.DEFAULT_TOKEN_ENV, "").strip()
        if token:
            message = message.replace(token, "[redacted]")
        print(f"Prosus 任务失败：{message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
