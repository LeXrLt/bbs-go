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
from pathlib import Path

RSS = 'https://www.trumpstruth.org/feed'
CNN = 'https://ix.cnn.io/data/truth-social/truth_archive.json'
PROFILE = 'https://truthsocial.com/@realDonaldTrump/'
UTC = timezone.utc
DEFAULT_DIR = Path(__file__).resolve().parent / 'data'
LIMIT = 500


def timestamp(dt):
    if dt.tzinfo is None:
        raise ValueError('时间缺少时区')
    return dt.astimezone(UTC).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def as_time(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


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
    headers = {'User-Agent': 'TruthArchiveReader/1.0', 'Accept-Encoding': 'gzip'}
    if cache:
        if cache.get('etag'):
            headers['If-None-Match'] = cache['etag']
        if cache.get('modified'):
            headers['If-Modified-Since'] = cache['modified']
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
        delay = 2 ** (attempt + 1)
        try:
            with urllib.request.urlopen(req, timeout=45) as res:
                if res.status != 200:
                    raise ValueError('意外的 HTTP 状态 %s' % res.status)
                cap = (96 if url == CNN else 24) * 1024 * 1024
                body = res.read(cap + 1)
                if res.headers.get('Content-Encoding', '').lower() == 'gzip':
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as gz:
                        body = gz.read(cap + 1)
                if len(body) > cap:
                    raise ValueError('响应超过大小限制，请检查来源')
                return body, {'etag': res.headers.get('ETag'),
                              'modified': res.headers.get('Last-Modified')}
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and cache:
                return None, cache
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
            if exc.code == 429:
                delay = 30 * (attempt + 1)
            delay = retry_delay(exc.headers.get('Retry-After'), delay)
            if delay > 120:
                raise
            exc.close()
        except (urllib.error.URLError, TimeoutError, http.client.IncompleteRead, EOFError):
            if attempt == 2:
                raise
        print(f'请求暂时失败，{delay} 秒后重试', file=sys.stderr)
        time.sleep(delay)


class Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == 'br':
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag == 'p':
            self.parts.append('\n\n')


def clean_description(html, kind):
    # Keep the account's own text. The feed appends captions and a copy of the reference.
    html = re.split(r'<p>(?:Quoted|Reposted) <a href="https://(?:www\.)?trumpstruth\.org/', html, 1)[0]
    html = re.sub(r'<p><a href="[^"]+">View (?:image|video|audio)</a></p>', '', html)
    if kind == 'quote':
        html = re.sub(r'<span><br\s*/?>RT: https://truthsocial\.com/[^<]+</span>', '', html)
    if kind == 'repost':
        html = html.replace('</a></span>', '</a></span> ', 1)
    parser = Text()
    parser.feed(html)
    parser.close()
    return re.sub(r'\n{3,}', '\n\n', ''.join(parser.parts)).strip()


def validate(post):
    key = post['id']
    if not re.fullmatch(r'[0-9]+', key) or post['url'] != PROFILE + key:
        raise ValueError('账号或帖子 ID 不匹配，停止写入 %r' % post['url'])
    if not isinstance(post['content'], str) or not isinstance(post['media'], list):
        raise ValueError('帖子格式异常 ' + key)
    if any(not isinstance(u, str) or not u.startswith('https://') for u in post['media']):
        raise ValueError('媒体链接异常 ' + key)
    if as_time(post['created_at']) > datetime.now(UTC) + timedelta(minutes=10):
        raise ValueError('收到未来时间，请检查数据源和系统时钟')
    return post


def parse_rss(raw):
    if b'<!DOCTYPE' in raw.upper():
        raise ValueError('不是预期的 RSS，请检查数据源')
    root = ET.fromstring(raw)
    if root.tag != 'rss' or root.find('channel') is None:
        raise ValueError('RSS 格式异常')
    posts = []
    for item in root.findall('channel/item'):
        # An incomplete item cannot be linked reliably. Skip it without holding
        # the remaining items hostage. Never invent an ID, account, or date.
        if not all(item.findtext(k) for k in ('{*}originalId','{*}originalUrl','pubDate','{*}postType')):
            print('跳过缺少原帖标识、类型或时间的 RSS 项',file=sys.stderr)
            continue
        ref = item.find('{*}reference')
        kind = item.findtext('{*}postType')
        removed = item.findtext('{*}removed')
        p = dict(id=item.findtext('{*}originalId'), url=item.findtext('{*}originalUrl'),
                 created_at=timestamp(parsedate_to_datetime(item.findtext('pubDate'))),
                 content=clean_description(item.findtext('description', ''), kind),
                 media=[m.get('url') for m in item.findall('{http://search.yahoo.com/mrss/}content')
                        if m.get('url','').startswith('https://')],
                 post_type=kind, reference_url=ref.findtext('{*}originalUrl') if ref is not None else None,
                 removed={'true': True, 'false': False}.get(removed),
                 source='rss', archive_url=item.findtext('link'))
        if ref is not None:
            block = re.search(r'<blockquote>(.*?)</blockquote>', item.findtext('description', ''), re.S)
            if block:
                p['reference_text'] = clean_description(block.group(1), 'original')
        posts.append(validate(p))
    return posts


def parse_cnn(raw):
    posts = json.loads(raw)
    if not isinstance(posts, list):
        raise ValueError('CNN 响应不是数组')
    for p in posts:
        p['id'] = str(p['id'])
        p['source'] = 'cnn'
        p['created_at'] = timestamp(as_time(p['created_at']))
        validate(p)
    return posts


def date_range(start, end):
    # Split saturated windows instead of advancing the checkpoint past unseen posts.
    query = urllib.parse.urlencode({'start_date': start, 'end_date': end, 'limit': LIMIT})
    time.sleep(3)  # Avoid bursts during catch-up.
    raw, _ = download(RSS + '?' + query)
    rows = parse_rss(raw)
    if len(rows) < LIMIT:
        return rows
    if start == end:
        raise ValueError(f'{start} 单日达 {LIMIT} 条上限，未推进同步记录')
    middle = start + timedelta(days=(end - start).days // 2)
    return date_range(start, middle) + date_range(middle + timedelta(days=1), end)


def fetch(source, previous, expand_from, known_latest):
    url = RSS if source == 'rss' else CNN
    raw, metadata = download(url, None if expand_from else previous)
    if raw is None:
        return [], previous, True
    rows = parse_rss(raw) if source == 'rss' else parse_cnn(raw)
    if not rows:
        raise ValueError('主数据源没有返回任何帖子，保留原数据')
    oldest = min(rows, key=lambda p: p['created_at'])
    latest = max(p['created_at'] for p in rows)
    if previous and latest < previous['latest']:
        raise ValueError(f"上游最新时间回退到 {latest}，保留上次同步记录")
    if source == 'rss':
        baseline = previous['latest'] if previous else known_latest
        start = expand_from
        if baseline and baseline < oldest['created_at']:
            # Overlap a day on either side of the gap for US Eastern vs UTC boundaries.
            gap = as_time(baseline).date() - timedelta(days=1)
            start = min(gap, start) if start else gap
        if start and start <= as_time(oldest['created_at']).date():
            extra = date_range(start, as_time(oldest['created_at']).date() + timedelta(days=1))
            if not any(p['id'] == oldest['id'] for p in extra):
                raise ValueError('补抓结果和近期数据没有预期的交集，未推进同步记录')
            rows = extra + rows
    metadata['latest'] = latest
    return rows, metadata, False


def write_json(path, value):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as tmp:
        try:
            json.dump(value, tmp, ensure_ascii=False, indent=2)
            tmp.write('\n')
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def save(db, rows):
    new = []
    for p in {p['id']: p for p in rows}.values():
        hit = db.execute('SELECT body FROM posts WHERE id=?', (p['id'],)).fetchone()
        if hit is None:
            new.append(p)
        else:
            old = json.loads(hit[0])
            # RSS has post types and references. Preserve any CNN engagement snapshots.
            if p['source'] == 'cnn' and old['source'] == 'rss':
                p = {**p, **{k: v for k, v in old.items() if not k.endswith('_count')}}
            else:
                p = {**old, **p}
            if p == old:
                continue
        db.execute('INSERT OR REPLACE INTO posts(id,created_at,body) VALUES(?,?,?)',
                   (p['id'], p['created_at'], json.dumps(p, ensure_ascii=False)))
    return sorted(new, key=lambda p: (p['created_at'], p['id']), reverse=True)


def sync(args, db):
    db.executescript('''
        CREATE TABLE IF NOT EXISTS posts(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, body TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS by_date ON posts(created_at DESC, id DESC);
        CREATE TABLE IF NOT EXISTS cache(source TEXT PRIMARY KEY, metadata TEXT NOT NULL);
    ''')
    last = db.execute('SELECT metadata FROM cache WHERE source=?', (args.source,)).fetchone()
    previous = json.loads(last[0]) if last else None
    known = db.execute('SELECT max(created_at) FROM posts').fetchone()[0]
    rows, metadata, unchanged = fetch(args.source, previous, args.backfill_from, known)
    now = datetime.now(UTC)
    age = (now - as_time(metadata['latest'])).total_seconds() / 3600
    stale = bool(args.max_age_hours and age > args.max_age_hours)
    with db:
        new = save(db, rows)
        if not unchanged:
            db.execute('INSERT OR REPLACE INTO cache VALUES(?,?)',
                       (args.source, json.dumps(metadata)))
        count = db.execute('SELECT count(*) FROM posts').fetchone()[0]
        latest = [json.loads(r[0]) for r in db.execute(
            'SELECT body FROM posts ORDER BY created_at DESC, id DESC LIMIT 100')]
        status = dict(status='stale' if stale else 'ok', checked_at=timestamp(now),
                      source=args.source, source_latest=metadata['latest'], age_hours=round(age, 2),
                      not_modified=unchanged, new=len(new), total=count)
        write_json(args.data_dir / 'latest.json', latest)
        write_json(args.data_dir / 'new.json', new)
    write_json(args.data_dir / 'status.json', status)
    print(json.dumps(status, ensure_ascii=False))
    if stale:
        print(f'提醒：该来源最近的帖子已过去 {age:.1f} 小时。可能上游延迟，也可能账号没有发帖。', file=sys.stderr)
    return 3 if stale else 0


def main():
    ap = argparse.ArgumentParser(description='单次同步 @realDonaldTrump 的公开 Truth Social 帖子')
    ap.add_argument('source', choices=['rss', 'cnn'], help='rss = Trump’s Truth，cnn = 仓库推荐的 CNN 归档')
    ap.add_argument('--data-dir', type=Path, default=DEFAULT_DIR, help='默认使用脚本旁的 data 目录')
    ap.add_argument('--backfill-from', type=date.fromisoformat, metavar='YYYY-MM-DD',
                    help='额外补抓 RSS 历史，使用归档站的起始日期')
    ap.add_argument('--max-age-hours', type=int, default=24, help='最新帖子超过此小时数时提醒并返回 3，0 关闭')
    args = ap.parse_args()
    if args.max_age_hours < 0:
        ap.error('--max-age-hours 不能是负数')
    if args.backfill_from and (args.source != 'rss' or args.backfill_from > datetime.now(UTC).date()):
        ap.error('--backfill-from 仅限 rss 且不能晚于今天（UTC）')
    folder = args.data_dir.expanduser().resolve()
    args.data_dir = folder
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / '.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('上一次同步仍在运行，已跳过。', file=sys.stderr)
            return 4
        try:
            with contextlib.closing(sqlite3.connect(folder / 'posts.sqlite3')) as db:
                return sync(args, db)
        except Exception as exc:
            error = dict(status='error', checked_at=timestamp(datetime.now(UTC)),
                         source=args.source, error=f'{type(exc).__name__}: {exc}')
            print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
            write_json(folder / 'status.json', error)
            return 1


if __name__ == '__main__':
    sys.exit(main())
