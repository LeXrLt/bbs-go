#!/usr/bin/env python3
"""One durable delivery per Truth Social post. Python 3.9+, macOS/Linux."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError

import truth_fetch

import editor, research, sources

ROOT = Path(__file__).resolve().parent.parent


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


has_text = truth_fetch.contains_text


def initialize(db):
    db.row_factory = sqlite3.Row
    truth_fetch.track_versions(db)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS posts(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS deliveries(
            id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, version INTEGER NOT NULL,
            source TEXT NOT NULL, payload TEXT, state TEXT NOT NULL,
            attempts INTEGER DEFAULT 0, retry_at INTEGER DEFAULT 0, error TEXT);
        CREATE INDEX IF NOT EXISTS due ON deliveries(state,retry_at);
        CREATE TABLE IF NOT EXISTS releases(url TEXT PRIMARY KEY,feed TEXT,date TEXT,item TEXT);
        CREATE TABLE IF NOT EXISTS release_history(url TEXT,observed_at TEXT,item TEXT,PRIMARY KEY(url,observed_at));
        CREATE TABLE IF NOT EXISTS searches(feed TEXT,term TEXT,day TEXT,ts INTEGER,url TEXT NOT NULL,
            PRIMARY KEY(feed,term,day,url));
        CREATE INDEX IF NOT EXISTS search_url ON searches(url);
        CREATE TABLE IF NOT EXISTS refresh(feed TEXT PRIMARY KEY,ts INTEGER);
        CREATE TABLE IF NOT EXISTS attribution(id TEXT,version INTEGER,proof TEXT,PRIMARY KEY(id,version));
        CREATE TABLE IF NOT EXISTS changed(id TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS revisions(id TEXT PRIMARY KEY, version INTEGER, notes TEXT);
        CREATE TRIGGER IF NOT EXISTS mark_insert AFTER INSERT ON posts BEGIN
            INSERT OR IGNORE INTO changed VALUES (new.id); END;
        CREATE TRIGGER IF NOT EXISTS mark_update AFTER UPDATE ON posts BEGIN
            INSERT OR IGNORE INTO changed VALUES (new.id); END;
        INSERT OR IGNORE INTO changed SELECT id FROM posts WHERE NOT EXISTS
            (SELECT 1 FROM deliveries WHERE deliveries.id=posts.id);
    """
    )

    # Upgrade pre-receipt databases conservatively. A lost response might have
    # followed a successful write. Do not infer a rejection from attempts alone.
    if "receipt" not in {r[1] for r in db.execute("PRAGMA table_info(deliveries)")}:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "ALTER TABLE deliveries ADD COLUMN receipt TEXT NOT NULL DEFAULT 'none'"
            )
            db.execute(
                "UPDATE deliveries SET receipt='unknown' WHERE state='ready' AND attempts>0"
            )
            db.execute("UPDATE deliveries SET receipt='accepted' WHERE state='sent'")


def reconcile(db, data):
    # Only an operator who has checked the BBS can resolve this branch.
    if (
        set(data) != {"id", "version", "received"}
        or type(data["received"]) is not bool
        or type(data["version"]) is not int
        or not isinstance(data["id"], str)
    ):
        raise ValueError("expected id, version, received")
    with db:
        accepted = data["received"]
        if not db.execute(
            """UPDATE deliveries SET state=?,receipt=?,retry_at=0,error=NULL,attempts=0
        WHERE id=? AND version=? AND state='verify' AND receipt='unknown'""",
            (
                "sent" if accepted else "withdrawn",
                "accepted" if accepted else "rejected",
                data["id"],
                data["version"],
            ),
        ).rowcount:
            raise ValueError("version or state mismatch")
        db.execute("INSERT OR IGNORE INTO changed VALUES(?)", (data["id"],))


def clean(p):
    item = {k: p[k] for k in ("id", "created_at", "url", "content", "post_type")}
    if item["post_type"] not in ("original", "repost", "quote"):
        raise ValueError("post_type")
    item["media"] = [
        u
        for u in p.get("media") or []
        if isinstance(u, str) and u.startswith("https://") and len(u) <= 2048
    ][:16]
    truth_fetch.validate(item)
    if not has_text(item["content"]) or re.search(
        r"https?://\S+[^\S\x00-\x7f]", item["content"], re.I
    ):
        item["content"] = truth_fetch.spaces(item["content"])
    for k in ("reference_url", "archive_url", "reference_text"):
        if isinstance(p.get(k), str) and p[k].strip():
            item[k] = p[k].strip()[: 12000 if k == "reference_text" else 2048]
    return item


def prepare(db):
    errors = 0
    # Reference health is independent of the quoting post. Recheck the raw
    # relationship, including previously detached references that may recover.
    with db:
        db.execute(
            """INSERT OR IGNORE INTO changed SELECT id FROM deliveries JOIN posts USING(id)
        WHERE state IN ('ready','pending','withdrawn') AND (instr(body,'reference_url') OR instr(source,'reference_url') OR instr(source,'reference_text'))"""
        )
    rows = db.execute("SELECT id,body FROM changed JOIN posts USING(id)").fetchall()
    for row in rows:
        try:
            record = json.loads(row["body"])
            if record.get("removed"):
                with db:
                    db.execute(
                        "UPDATE deliveries SET state=CASE WHEN receipt='unknown' THEN 'verify' ELSE 'withdrawn' END WHERE id=?",
                        (row["id"],),
                    )
                    db.execute("DELETE FROM changed WHERE id=?", (row["id"],))
                continue
            p = editor.sanitize_reference(db, clean(record))
            # Optional attachment changes do not create a second publication.
            key = encode([p[k] for k in ("id", "created_at", "content", "post_type")])
            prev = db.execute(
                "SELECT * FROM deliveries WHERE id=?", (p["id"],)
            ).fetchone()
            with db:
                base_changed = not prev or any(
                    json.loads(prev["source"])[k] != p[k]
                    for k in ("id", "created_at", "content", "post_type")
                )
                link_changed = prev and any(
                    json.loads(prev["source"]).get(k) != p.get(k)
                    for k in ("reference_url", "reference_text")
                )
                fingerprint = hashlib.sha256(
                    encode(
                        [key, p.get("reference_url"), p.get("reference_text")]
                        + (
                            [record["recovered_at"]]
                            if record.get("recovered_at")
                            else []
                        )
                    ).encode()
                ).hexdigest()
                if (
                    prev
                    and record.get("recovered_at")
                    and prev["fingerprint"] != fingerprint
                ):
                    link_changed = True
                if (
                    prev
                    and prev["receipt"] == "unknown"
                    and (base_changed or link_changed)
                ):
                    db.execute(
                        "UPDATE deliveries SET state='verify',error='source changed during uncertain delivery' WHERE id=?",
                        (row["id"],),
                    )
                elif (
                    base_changed
                    or prev["state"] == "withdrawn"
                    or (link_changed and prev["state"] != "sent")
                ):
                    version = max(
                        time.time_ns() // 1000000, prev["version"] + 1 if prev else 1
                    )
                    payload = (
                        None
                        if has_text(p["content"])
                        else encode(dict(p, version=version))
                    )
                    if payload and len(payload.encode()) > 256 * 1024:
                        raise ValueError("oversize card")
                    db.execute(
                        """INSERT OR REPLACE INTO deliveries
                        (id,fingerprint,version,source,payload,state) VALUES(?,?,?,?,?,?)""",
                        (
                            p["id"],
                            fingerprint,
                            version,
                            encode(p),
                            payload,
                            "ready" if payload else "pending",
                        ),
                    )
                db.execute(
                    "DELETE FROM changed WHERE id=? AND EXISTS (SELECT 1 FROM posts WHERE id=? AND body=?)",
                    (row["id"], row["id"], row["body"]),
                )
        except (ValueError, KeyError, TypeError, OverflowError, AttributeError) as exc:
            print("invalid source", row["id"], type(exc).__name__, file=sys.stderr)
            errors += 1
    return errors


def due(db, state, limit):
    sql = """SELECT d.* FROM deliveries d JOIN posts p USING(id)
        WHERE d.state IN ('pending','ready') AND (? IS NULL OR d.state=?) AND d.retry_at<=?
        AND NOT EXISTS (SELECT 1 FROM changed c WHERE c.id=d.id)
        AND NOT EXISTS (SELECT 1 FROM missing m WHERE m.id=d.id)
        AND (d.retry_at>0)=? ORDER BY d.retry_at, p.created_at DESC,d.id DESC LIMIT ?"""
    new, retry = [
        db.execute(sql, (state, state, int(time.time()), flag, limit)).fetchall()
        for flag in (0, 1)
    ]
    # A permanently bad item must not consume the only slot on every cron tick.
    if limit == 1 and new and retry and retry[0]["attempts"] % 2:
        return retry
    merged = []
    for i in range(max(len(new), len(retry))):
        if i < len(new):
            merged.append(new[i])
        if i < len(retry):
            merged.append(retry[i])
    return merged[:limit]


def hold(db, pk, fp, reason):
    with db:
        n = db.execute(
            "UPDATE deliveries SET attempts=attempts+1,retry_at=?+MIN(3600,60*(1 << MIN(6,attempts))),error=? WHERE id=? AND fingerprint=? AND state='pending'",
            (int(time.time()), reason, pk, fp),
        ).rowcount
        if not n:
            raise ValueError("stale or already processed")


def unresolved(db, pk):
    return db.execute("SELECT 1 FROM missing WHERE id=?", (pk,)).fetchone() is not None


def current_source(db, row):
    post = json.loads(row["source"])
    if db is None:
        return post
    stored = db.execute("SELECT body FROM posts WHERE id=?", (row["id"],)).fetchone()
    raw = json.loads(stored[0]) if stored else None
    live = editor.sanitize_reference(db, clean(raw)) if raw else None
    if (
        not live
        or raw.get("removed")
        or unresolved(db, row["id"])
        or any(
            post.get(k) != live.get(k)
            for k in (
                "id",
                "content",
                "created_at",
                "url",
                "post_type",
                "reference_url",
                "reference_text",
            )
        )
    ):
        with db:
            db.execute("INSERT OR IGNORE INTO changed VALUES(?)", (row["id"],))
            db.execute(
                "UPDATE deliveries SET state='verify' WHERE id=? AND receipt='unknown'",
                (row["id"],),
            )
        raise ValueError("source or quotation changed")
    return post


def revalidate(db, row):
    if unresolved(db, row["id"]):
        raise ValueError("source under repair")
    # A transmitted request may already have reached the server. Never mutate it in place.
    live = current_source(db, row)
    if not has_text(live["content"]):
        if encode(dict(live, version=row["version"])) != row["payload"]:
            with db:
                db.execute(
                    "UPDATE deliveries SET state=CASE WHEN receipt='unknown' THEN 'verify' ELSE 'withdrawn' END WHERE id=?",
                    (row["id"],),
                )
                db.execute("INSERT OR IGNORE INTO changed VALUES(?)", (row["id"],))
            raise ValueError("card changed")
        return
    proof = db.execute(
        "SELECT proof FROM attribution WHERE id=? AND version=?",
        (row["id"], row["version"]),
    ).fetchone()
    if proof:
        saved = json.loads(proof[0])
        task = saved.get("task", {})
        if (
            task.get("stage") == "review"
            and saved.get("review", {}).get("approved") is True
        ):
            current = editor.gather(db, json.loads(row["source"]))
            keys = {e["key"] for e in current}
            cited = {ref["key"] for ref in task["draft"].get("sources", [])}
            # Never silently re-use an approval from an older editorial contract.
            digest = hashlib.sha256(
                encode([task, row["fingerprint"], row["version"]]).encode()
            ).hexdigest()
            if (
                cited <= keys
                and current == task.get("evidence")
                and task.get("instructions") == editor.CHECK
                and digest == saved["review"].get("digest")
                and saved.get("payload_sha256")
                == hashlib.sha256(row["payload"].encode()).hexdigest()
            ):
                return
    with db:
        if row["receipt"] == "unknown":
            db.execute("UPDATE deliveries SET state='verify' WHERE id=?", (row["id"],))
        else:
            db.execute(
                "UPDATE deliveries SET state='pending',payload=NULL,version=version+1,receipt='none' WHERE id=?",
                (row["id"],),
            )
    raise ValueError("draft needs new review")


def inspection(db, post_id, fingerprint, analysis):
    if not isinstance(analysis, dict) or set(analysis) - {
        "title",
        "meaning",
        "translation",
        "important",
        "tags",
        "sources",
    }:
        raise ValueError("invalid analysis fields")
    analysis = analysis.copy()
    for k in ("title", "meaning", "translation"):
        if not isinstance(analysis.get(k), str) or not analysis[k].strip():
            raise ValueError("invalid " + k)
    if len(analysis["title"]) > 160 or not isinstance(
        analysis.get("important", False), bool
    ):
        raise ValueError("invalid title or important")
    for k in ("entities", "tags"):
        values = analysis.get(k, [])
        if (
            not isinstance(values, list)
            or len(values) > 20
            or any(
                not isinstance(v, str) or not v.strip() or len(v) > 80 for v in values
            )
        ):
            raise ValueError("invalid " + k)
        if values:
            analysis[k] = list(dict.fromkeys(v.strip() for v in values))
    row = db.execute(
        "SELECT * FROM deliveries WHERE id=? AND fingerprint=? AND state='pending'",
        (post_id, fingerprint),
    ).fetchone()
    if not row or unresolved(db, post_id):
        raise ValueError("stale or already processed")
    post = current_source(db, row)
    task = editor.task_for(db, post)
    draft = analysis.copy()
    analysis = editor.verify(db, post, analysis)
    data = encode(
        dict(json.loads(row["source"]), version=row["version"], analysis=analysis)
    )
    if len(data.encode()) > 256 * 1024:
        raise ValueError("payload too large")
    keys = {entry["key"] for entry in draft.get("sources", [])}
    task.update(
        stage="review",
        instructions=editor.CHECK,
        draft=draft,
        cited_keys=sorted(keys),
    )
    digest = hashlib.sha256(
        encode([task, fingerprint, row["version"]]).encode()
    ).hexdigest()
    return task, digest, data, row


def complete(db, post_id, fingerprint, analysis, review=None):
    task, digest, data, row = inspection(db, post_id, fingerprint, analysis)
    if (
        not isinstance(review, dict)
        or set(review) != {"digest", "approved", "issues"}
        or review.get("digest") != digest
        or review.get("approved") is not True
        or review.get("issues") != []
    ):
        raise ValueError("review required or rejected")
    proof = {
        "review": review,
        "task": task,
        "payload_sha256": hashlib.sha256(data.encode()).hexdigest(),
    }
    with db:
        db.execute(
            "INSERT OR REPLACE INTO attribution VALUES(?,?,?)",
            (post_id, row["version"], encode(proof)),
        )
        db.execute(
            "UPDATE deliveries SET payload=?,state='ready',retry_at=0,attempts=0,error=NULL WHERE id=? AND fingerprint=? AND state='pending' AND NOT EXISTS(SELECT 1 FROM changed WHERE id=?) AND NOT EXISTS(SELECT 1 FROM missing WHERE id=deliveries.id)",
            (data, post_id, fingerprint, post_id),
        )

        if not db.execute("SELECT changes()").fetchone()[0]:
            raise ValueError("source changed")
        db.execute("DELETE FROM revisions WHERE id=?", (post_id,))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def destination():
    origin = os.environ.get("BBSGO_URL", "").rstrip("/")
    url = urlsplit(origin)
    if (
        not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or url.path
        or re.search(r"[\s\\?#]", origin)
        or not (
            url.scheme == "https"
            or (
                url.scheme == "http"
                and url.hostname in ("127.0.0.1", "localhost", "::1")
            )
        )
    ):
        raise ValueError("BBSGO_URL must be an HTTPS origin")
    token = os.environ.get("BBSGO_USER_TOKEN", "").strip()
    if not token or re.search(r"\s", token):
        raise ValueError("missing or invalid BBSGO_USER_TOKEN")
    return origin + "/api/truth/ingest", token


def deliver(row, target):
    url, token = target
    req = Request(
        url,
        data=row["payload"].encode(),
        headers={"Content-Type": "application/json", "X-User-Token": token},
    )
    with build_opener(NoRedirect).open(req, timeout=20) as res:
        result = json.loads(res.read(65536))
    data = result.get("data") or {}
    if (
        result.get("success") is not True
        or data.get("id") != row["id"]
        or data.get("version") != row["version"]
        or data.get("result") not in ("created", "updated", "unchanged")
    ):
        raise ValueError("invalid BBS receipt")


def child_env():
    # Only the HTTP client needs the BBS credentials.
    return {
        k: v
        for k, v in os.environ.items()
        if k
        in ("HOME", "PATH", "LANG", "LC_ALL", "TMPDIR", "CODEX_HOME", "SSL_CERT_FILE")
    }


def writing_task(db, row):
    packet = editor.task_for(db, current_source(db, row))
    if db is not None:
        old = db.execute(
            "SELECT notes FROM revisions WHERE id=? AND version=?",
            (row["id"], row["version"]),
        ).fetchone()
        if old:
            revision = json.loads(old[0])
            available = {d["key"]: d["text"] for d in packet["evidence"]}
            old_sources = revision.get("previous", {}).get("sources", [])
            # Removing just the quote leaves the same unsupported claims in
            # title, body and reviewer comments. Start the whole draft afresh.
            if revision.pop("_materials", None) != hashlib.sha256(
                encode(packet["evidence"]).encode()
            ).hexdigest() or any(
                not r.get("quote")
                or r.get("key") not in available
                or r["quote"] not in available[r["key"]]
                for r in old_sources
            ):
                revision = {
                    "issues": [
                        "上次引用的材料已变化或不可用。只用本次提供的原帖与材料重新写稿。"
                    ]
                }
            packet["revision"] = revision
    return packet


def note_revision(db, row, issues, draft=None):
    # Never paste a verdict into the system instructions or terminal output.
    if not isinstance(issues, list):
        return
    notes = [x[:300] for x in issues[:6] if isinstance(x, str) and x.strip()]
    if not notes:
        return
    materials = editor.gather(db, current_source(db, row))
    packet = {
        "issues": notes,
        "_materials": hashlib.sha256(encode(materials).encode()).hexdigest(),
    }
    if isinstance(draft, dict):
        packet["previous"] = {
            k: v[:8000]
            for k, v in draft.items()
            if k in ("translation", "meaning", "title") and isinstance(v, str)
        }
        if isinstance(draft.get("sources"), list):
            packet["previous"]["sources"] = [
                {
                    k: ref[k][:8500]
                    for k in ("key", "quote")
                    if isinstance(ref.get(k), str)
                }
                for ref in draft["sources"][:3]
                if isinstance(ref, dict)
            ]
    with db:
        db.execute(
            "INSERT OR REPLACE INTO revisions VALUES(?,?,?)",
            (row["id"], row["version"], encode(packet)),
        )


def analyze(row, command, db=None):
    return invoke(command, writing_task(db, row))


def invoke(command, packet):
    env = child_env()
    task = encode(packet)
    argv = (
        [sys.executable, str(ROOT / "scripts" / "codex_agent.py")]
        if command == "codex"
        else shlex.split(command)
    )
    with tempfile.TemporaryDirectory() as cwd:
        out = subprocess.run(
            argv,
            input=task,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            env=env,
            cwd=cwd,
            timeout=150,
        )
    return json.loads(out.stdout)


@contextlib.contextmanager
def dispatch_lock(db):
    # Serialize the final evidence check and POST with standalone RSS sync.
    path = db.execute("PRAGMA database_list").fetchone()[2]
    if not path:
        yield
        return
    with Path(path).with_name(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def process(db, state, limit, target, command=None):
    # Each completed post is published immediately. A bad analysis or lost receipt
    # only affects this ID. Retrying a ready row reuses the exact bytes and version.
    failed = 0
    for row in due(db, state, limit):
        sending = False
        try:
            if row["state"] == "pending":
                if not command:
                    raise ValueError("missing TRUTH_AGENT_CMD")
                draft = analyze(row, command, db)
                try:
                    task, digest, _, _ = inspection(
                        db, row["id"], row["fingerprint"], draft
                    )
                except ValueError as exc:
                    if type(exc) is ValueError:
                        note_revision(db, row, str(exc).splitlines(), draft)
                    raise
                verdict = invoke(command, task)
                if not isinstance(verdict, dict) or "digest" in verdict:
                    raise ValueError("invalid review")
                if verdict.get("approved") is False:
                    note_revision(db, row, verdict.get("issues"), draft)
                complete(
                    db,
                    row["id"],
                    row["fingerprint"],
                    draft,
                    dict(verdict, digest=digest),
                )
                row = db.execute(
                    "SELECT * FROM deliveries WHERE id=?", (row["id"],)
                ).fetchone()
            with dispatch_lock(db):
                if db.execute(
                    "SELECT 1 FROM changed WHERE id=?", (row["id"],)
                ).fetchone():
                    raise ValueError("changed before delivery")
                revalidate(db, row)
                # Write-ahead marker also covers process death between POST and commit.
                with db:
                    if not db.execute(
                        """UPDATE deliveries SET receipt='unknown' WHERE id=? AND version=? AND state='ready'
                        AND NOT EXISTS(SELECT 1 FROM changed WHERE id=?) AND NOT EXISTS(SELECT 1 FROM missing WHERE id=deliveries.id)""",
                        (row["id"], row["version"], row["id"]),
                    ).rowcount:
                        raise ValueError("source changed")
                sending = True
                deliver(row, target)
                with db:
                    db.execute(
                        "UPDATE deliveries SET state='sent',receipt='accepted',error=NULL,retry_at=0 WHERE id=?",
                        (row["id"],),
                    )
        except Exception as exc:
            # Never record headers, model output, or the CLI arguments.
            error = (
                "HTTP " + str(exc.code)
                if isinstance(exc, HTTPError)
                else type(exc).__name__
            )
            retry = int(time.time()) + min(3600, 60 * 2 ** min(6, row["attempts"]))
            with db:
                if (
                    sending
                    and row["receipt"] != "unknown"
                    and isinstance(exc, HTTPError)
                    and exc.code in (400, 401, 403, 404, 405, 413, 415, 422, 429)
                ):
                    db.execute(
                        "UPDATE deliveries SET receipt='rejected' WHERE id=?",
                        (row["id"],),
                    )
                db.execute(
                    "UPDATE deliveries SET attempts=attempts+1,retry_at=?,error=? WHERE id=?",
                    (retry, error, row["id"]),
                )
            print(row["id"], row["state"], error, file=sys.stderr)
            failed += 1
    return failed


def execute(db, args):
    mode = args.mode
    if mode == "status":
        counts = {}
        retrying = 0
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='deliveries'").fetchone():
            counts = dict(
                db.execute("SELECT state,count(*) FROM deliveries GROUP BY state")
            )
            retrying = db.execute(
                "SELECT count(*) FROM deliveries WHERE state IN ('ready','pending') AND error IS NOT NULL"
            ).fetchone()[0]
        gaps = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='gaps'").fetchone():
            gaps = list(db.execute("SELECT source,start FROM gaps"))
        unresolved = []
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='missing'").fetchone():
            unresolved = list(
                db.execute("SELECT source,id FROM missing ORDER BY source,id")
            )
        checks = []
        if counts.get("verify"):
            checks = [
                dict(id=r[0], version=r[1])
                for r in db.execute(
                    "SELECT id,version FROM deliveries WHERE state='verify'"
                )
            ]
        print(
            encode(
                dict(
                    counts=counts,
                    feeds=sources.enabled(),
                    retrying=retrying,
                    gaps=[list(g) for g in gaps],
                    missing=[list(m) for m in unresolved],
                    verify=checks,
                )
            )
        )
        return 0
    initialize(db)
    errors = 0
    if mode in ("collect", "run"):
        # A feed outage must not interrupt recovery of already collected posts.
        status = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).with_name("truth_fetch.py")),
                "rss",
                "--data-dir",
                str(args.data_dir),
            ],
            env=child_env(),
        ).returncode
        if status not in (0, 3):
            errors += 1
    if mode in ("collect", "run"):
        sources.refresh(db)
    if mode == "reconcile":
        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            raise ValueError("expected JSON object")
        reconcile(db, data)
    errors += prepare(db)
    if mode in ("collect", "run"):
        research.refresh(
            db, (json.loads(row["source"]) for row in due(db, "pending", args.limit))
        )
    if mode == "pending":
        for row in due(db, "pending", args.limit):
            print(encode(dict(fingerprint=row["fingerprint"], **writing_task(db, row))))
        return int(bool(errors))
    if mode in ("inspect", "complete", "defer"):
        data = json.load(sys.stdin)
        if not isinstance(data, dict):
            raise ValueError("expected JSON object")
        try:
            if mode == "inspect":
                task, digest, _, _ = inspection(
                    db, data["id"], data["fingerprint"], data["analysis"]
                )
                print(encode(dict(digest=digest, **task)))
                return int(bool(errors))
            if mode == "defer":
                hold(db, data["id"], data["fingerprint"], "editor deferred")
                row = db.execute(
                    "SELECT * FROM deliveries WHERE id=?", (data["id"],)
                ).fetchone()
                note_revision(db, row, data.get("issues"), data.get("analysis"))
                print(encode(dict(deferred=True)))
                return int(bool(errors))
            complete(
                db,
                data["id"],
                data["fingerprint"],
                data["analysis"],
                data.get("review"),
            )
        except (TypeError, KeyError, ValueError) as exc:
            if mode != "defer" and all(
                isinstance(data.get(k), str) for k in ("id", "fingerprint")
            ):
                hold(db, data["id"], data["fingerprint"], "invalid draft")
                row = db.execute(
                    "SELECT * FROM deliveries WHERE id=?", (data["id"],)
                ).fetchone()
                issues = (
                    (data.get("review") or {}).get("issues")
                    if isinstance(data.get("review"), dict)
                    else None
                )
                reason = (
                    str(exc) if type(exc) is ValueError else "invalid draft structure"
                )
                note_revision(
                    db, row, issues or reason.splitlines(), data.get("analysis")
                )
            raise
    if mode in ("push", "run"):
        target = destination()
        command = os.environ.get("TRUTH_AGENT_CMD", "").strip()
        if mode == "run" and not command and due(db, "pending", 1):
            print(
                "configure TRUTH_AGENT_CMD or use pending/complete and push",
                file=sys.stderr,
            )
            errors += 1
        state = None if mode == "run" and command else "ready"
        errors += process(db, state, args.limit, target, command)
    counts = dict(db.execute("SELECT state,count(*) FROM deliveries GROUP BY state"))
    if counts.get("verify"):
        errors += counts["verify"]
        print("Check unresolved BBS receipts with status", file=sys.stderr)
    print(
        encode(
            dict(
                counts=counts,
                errors=errors,
                retrying=db.execute(
                    "SELECT count(*) FROM deliveries WHERE state IN ('ready','pending') AND error IS NOT NULL"
                ).fetchone()[0],
            )
        )
    )
    return int(bool(errors))


def load_config(path):
    # Parse data only. Never source the file as executable shell code.
    allowed = {
        "BBSGO_URL",
        "BBSGO_USER_TOKEN",
        "TRUTH_AGENT_CMD",
        "TRUTH_DATA_DIR",
        "TRUTH_FEEDS",
    }
    try:
        with path.expanduser().open(encoding="utf-8") as f:
            info = os.fstat(f.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise ValueError(
                    "config must be a private file owned by you (chmod 600)"
                )
            values = json.load(f)
    except OSError:
        raise ValueError(
            "cannot read config file, check --config or TRUTH_CONFIG"
        ) from None
    if (
        not isinstance(values, dict)
        or set(values) - allowed
        or not all(isinstance(v, str) for v in values.values())
    ):
        raise ValueError("invalid config keys or values")
    data = Path(
        values.get("TRUTH_DATA_DIR", "~/.local/share/truth-social-bbs")
    ).expanduser()
    if not data.is_absolute():
        raise ValueError("TRUTH_DATA_DIR must be an absolute path or start with ~/")
    # An explicit file is a self-contained profile. Do not mix with credentials
    # or an agent command left in the shell for a different deployment.
    for key in allowed:
        os.environ.pop(key, None)
    os.environ.update(values)
    os.environ["TRUTH_DATA_DIR"] = str(data)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "mode",
        choices=[
            "collect",
            "pending",
            "inspect",
            "defer",
            "reconcile",
            "complete",
            "push",
            "run",
            "status",
        ],
    )
    ap.add_argument("--config", type=Path, help="private JSON profile (chmod 600)")
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--limit", type=int, default=20)
    args = ap.parse_args()
    if not 1 <= args.limit <= 1000:
        ap.error("limit 1..1000")
    os.umask(0o077)
    if args.config:
        load_config(args.config)
    if args.data_dir is None:
        args.data_dir = Path(os.environ.get("TRUTH_DATA_DIR", ROOT / "data"))
    args.data_dir = args.data_dir.expanduser().resolve()
    path = args.data_dir / "posts.sqlite3"
    if args.mode == "status":
        if not path.exists():
            print(encode(dict(counts={}, retrying=0, feeds=sources.enabled())))
            return 0
        with contextlib.closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        ) as db:
            return execute(db, args)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    with (args.data_dir / ".delivery.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another delivery is running", file=sys.stderr)
            return 4
        with contextlib.closing(
            sqlite3.connect(args.data_dir / "posts.sqlite3", timeout=20)
        ) as db:
            return execute(db, args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(
            str(exc) if type(exc) is ValueError else type(exc).__name__, file=sys.stderr
        )
        sys.exit(1)
