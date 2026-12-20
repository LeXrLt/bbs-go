"""Offline fixtures only. No external accounts, credentials or model calls."""

from contextlib import redirect_stdout, redirect_stderr
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import fcntl
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import truth_bbs as b
import truth_fetch as f

ANALYSIS = dict(title="测试标题", translation="测试译文", meaning="测试解读")


def post(i, content="", kind="original", **kwargs):
    return dict(
        id=str(i),
        url=f.PROFILE + str(i),
        created_at="2024-05-03T08:00:00.000Z",
        content=content,
        post_type=kind,
        source="rss",
        **kwargs,
    )


def xml(i, kind="original", body="", extra=""):
    return f"""<item><originalId>{i}</originalId><originalUrl>{f.PROFILE}{i}</originalUrl>
    <pubDate>Fri, 03 May 2024 08:00:00 GMT</pubDate><postType>{kind}</postType>
    <description><![CDATA[{body}]]></description>{extra}</item>"""


def feed(items):
    return f'<rss xmlns:media="http://search.yahoo.com/mrss/"><channel>{items}</channel></rss>'.encode()


def fixture_approval(db, pk, fp, draft):
    # Stand-in for a positive independent editorial verdict during offline tests.
    _, digest, _, _ = b.inspection(db, pk, fp, draft)
    return b.complete(db, pk, fp, draft, dict(digest=digest, approved=True, issues=[]))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        b.initialize(self.db)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.tmp = Path(self.directory.name)
        self.env = patch.dict(
            os.environ,
            {
                "TRUTH_DATA_DIR": str(self.tmp),
                "BBSGO_USER_TOKEN": "offline-test",
                "NO_PROXY": "127.0.0.1,localhost",
                "no_proxy": "127.0.0.1,localhost",
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.stderr = io.StringIO()
        for ctx in (redirect_stderr(self.stderr), redirect_stdout(io.StringIO())):
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)

    def save(self, *posts):
        with self.db:
            f.save(self.db, posts)
        self.assertEqual(b.prepare(self.db), 0)

    def test_missing_optional_data(self):
        records = f.parse_rss(
            feed(
                xml(1, extra='<media:content type="image/jpeg"/>')
                + xml(
                    2,
                    extra='<media:content type="video/mp4" url="http://invalid.test/"/>',
                )
                + xml(3, "quote", "<p>Text only</p>")
                + xml(4, "repost", "RT: @abc")
                + "<item><postType>quote</postType></item>"
            )
        )
        self.save(*records)
        self.assertEqual(
            [r["id"] for r in b.due(self.db, "ready", 20)], ["4", "2", "1"]
        )
        for r in b.due(self.db, "ready", 20):
            payload = json.loads(r["payload"])
            self.assertEqual(payload["media"], [])
            self.assertNotIn("analysis", payload)
        (r,) = b.due(self.db, "pending", 20)
        self.assertEqual(r["id"], "3")
        self.assertIsNone(r["payload"])
        fixture_approval(self.db, r["id"], r["fingerprint"], ANALYSIS.copy())
        self.assertEqual(len(b.due(self.db, "ready", 20)), 4)

    def test_stale_analysis_and_validation(self):
        self.save(post(1, "a"))
        (r,) = b.due(self.db, "pending", 1)
        for bad in (
            {},
            dict(ANALYSIS, meaning=" "),
            dict(ANALYSIS, tags="bad"),
            dict(ANALYSIS, important=1),
            dict(ANALYSIS, translation="x" * 262144),
        ):
            with self.assertRaises(ValueError):
                b.complete(self.db, "1", r["fingerprint"], bad)
        self.save(post(1, "b"))
        with self.assertRaises(ValueError):
            b.complete(self.db, "1", r["fingerprint"], ANALYSIS)
        self.assertGreater(b.due(self.db, "pending", 1)[0]["version"], r["version"])
        self.assertEqual(b.due(self.db, "ready", 20), [])

    def test_no_republish_for_attachment_or_reference(self):
        self.save(post(2, kind="quote"))
        with patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, "ready", 20, None), 0)
            self.save(
                post(
                    2,
                    kind="quote",
                    reference_text="later",
                    media=["https://example.test/a.jpg"],
                )
            )
            b.initialize(self.db)
            self.assertEqual(b.process(self.db, "ready", 20, None), 0)
            send.assert_called_once()
        self.assertEqual(b.due(self.db, None, 20), [])

    def test_malformed_entry_does_not_block_following_entry(self):
        with self.db:
            f.save(self.db, [post(3, kind="bad"), post(2, "text")])
        self.assertEqual(b.prepare(self.db), 1)
        self.assertEqual([r["id"] for r in b.due(self.db, None, 10)], ["2"])

    def test_one_failure_and_lost_receipt(self):
        self.save(post(3, "broken"), post(2, "ok", "repost"), post(1))
        with patch.object(
            b, "analyze", side_effect=[ValueError("offline-test"), ANALYSIS]
        ) as agent, patch.object(
            b, "invoke", return_value={"approved": True, "issues": []}
        ), patch.object(
            b, "deliver", side_effect=[TimeoutError(), None]
        ) as send:
            self.assertEqual(b.process(self.db, None, 20, None, "test"), 2)
            original = send.call_args_list[0].args[0]["payload"]
            self.assertEqual(
                json.loads(original)["analysis"],
                dict(ANALYSIS, summary=ANALYSIS["title"]),
            )
            self.assertEqual(b.due(self.db, None, 20), [])
            self.assertEqual(
                dict(self.db.execute("SELECT id,state FROM deliveries")),
                {"3": "pending", "2": "ready", "1": "sent"},
            )
            self.db.execute("UPDATE deliveries SET retry_at=0")
            send.side_effect = None
            self.assertEqual(b.process(self.db, "ready", 20, None), 0)
            self.assertEqual(original, send.call_args.args[0]["payload"])
            self.assertEqual(agent.call_count, 2)
            self.assertNotIn("offline-test", self.stderr.getvalue())

    def test_destination(self):
        for url in (
            "http://example.test",
            "https://a@b.test",
            "https://example.test/?a=b",
            "https://a.test/path",
            "ftp://localhost",
        ):
            os.environ["BBSGO_URL"] = url
            with self.assertRaises(ValueError):
                b.destination()
        os.environ["BBSGO_URL"] = "https://abc.test/"
        self.assertEqual(b.destination()[0], "https://abc.test/api/truth/ingest")

    def test_failed_business_receipts(self):
        self.save(post(1))
        (row,) = b.due(self.db, "ready", 10)
        for msg in (
            {"success": False},
            {"success": True, "data": {"id": "1", "result": "created", "version": -1}},
            {
                "success": True,
                "data": {"id": "2", "result": "unchanged", "version": row["version"]},
            },
        ):
            with patch.object(b, "build_opener") as http:
                http.return_value.open.return_value = io.BytesIO(
                    json.dumps(msg).encode()
                )
                with self.assertRaises(ValueError):
                    b.deliver(row, ("https://example.test/", "test"))

    def test_cron_wrapper_and_config(self):
        config = self.tmp / "test profile.json"
        data = self.tmp / "data directory"
        config.write_text(json.dumps({"TRUTH_DATA_DIR": str(data)}))
        os.environ["TRUTH_CONFIG"] = str(config)
        cmd = ["/bin/sh", str(SCRIPTS / "run_scheduled.sh"), "status"]
        config.chmod(0o644)
        failed = subprocess.run(cmd, cwd=self.tmp, capture_output=True)
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn(b"chmod 600", failed.stderr)
        self.assertFalse(data.exists())
        config.chmod(0o600)
        result = subprocess.run(cmd, cwd=self.tmp, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)["counts"], {})
        self.assertFalse((data / "posts.sqlite3").exists())
        b.load_config(config)
        self.assertNotIn("BBSGO_USER_TOKEN", os.environ)
        self.assertNotIn("TRUTH_AGENT_CMD", os.environ)
        for invalid in ({"PATH": "unsafe"}, {"TRUTH_DATA_DIR": "relative"}, []):
            config.write_text(json.dumps(invalid))
            with self.assertRaises(ValueError):
                b.load_config(config)

    def test_collector_isolation(self):
        from argparse import Namespace

        args = Namespace(mode="collect", data_dir=self.tmp, limit=1)
        with patch.object(
            subprocess, "run", return_value=subprocess.CompletedProcess([], 3)
        ) as fetch:
            self.assertEqual(b.execute(self.db, args), 0)
            self.assertNotIn("BBSGO_USER_TOKEN", fetch.call_args.kwargs["env"])

    def test_lock(self):
        with (self.tmp / ".delivery.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "truth_bbs.py"), "pending"],
                capture_output=True,
            )
            self.assertEqual(result.returncode, 4)

    def test_codex_adapter(self):
        # Stub executable verifies exact CLI/JSON wiring and credential isolation.
        stub = self.tmp / "codex"
        stub.write_text(
            """#!/usr/bin/env python3
import os,sys,json,pathlib
assert 'BBSGO_USER_TOKEN' not in os.environ and 'BBSGO_URL' not in os.environ
assert 'read-only' in sys.argv and '--ephemeral' in sys.argv
assert 'sample-post' in sys.stdin.read()
assert 'translation' in json.load(open(sys.argv[sys.argv.index('--output-schema')+1]))['required']
pathlib.Path(sys.argv[sys.argv.index('-o')+1]).write_text(json.dumps("""
            + repr(ANALYSIS)
            + """))
"""
        )
        stub.chmod(0o700)
        os.environ["PATH"] = str(self.tmp) + os.pathsep + os.environ["PATH"]
        os.environ["BBSGO_URL"] = "https://example.test"
        self.save(post(7, "sample-post"))
        self.assertEqual(b.analyze(b.due(self.db, "pending", 1)[0], "codex"), ANALYSIS)

    def test_run_and_recovery_over_loopback(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                seen.append((self.path, self.headers.get("X-User-Token"), payload))
                if len(seen) == 1:
                    self.send_response(307)
                    self.send_header("Location", "/must-not-follow")
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    b.encode(
                        dict(
                            success=True,
                            data=dict(
                                id=payload["id"],
                                version=payload["version"],
                                result="created",
                            ),
                        )
                    ).encode()
                )

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        os.environ["BBSGO_URL"] = "http://127.0.0.1:" + str(server.server_port)
        cmd = self.tmp / "agent.py"
        cmd.write_text(
            'import json,sys\ntask=json.load(sys.stdin)\nassert task["post"]["id"]=="2"\nprint(json.dumps(dict(approved=True,issues=[])) if task["stage"]=="review" else '
            + repr(b.encode(ANALYSIS))
            + ")"
        )
        os.environ["TRUTH_AGENT_CMD"] = f'"{sys.executable}" "{cmd}"'
        # Execute the real RSS parser and SQLite sync, substituting only the network.
        with patch.object(
            f, "download", return_value=(feed(xml(2, "quote", "Hello") + xml(1)), {})
        ), patch.object(
            sys,
            "argv",
            [
                "truth_fetch.py",
                "rss",
                "--data-dir",
                str(self.tmp),
                "--max-age-hours",
                "0",
            ],
        ):
            self.assertEqual(f.main(), 0)
        with sqlite3.connect(self.tmp / "posts.sqlite3") as db:
            self.addCleanup(db.close)
            from argparse import Namespace

            args = Namespace(mode="run", data_dir=self.tmp, limit=10)
            real_run = subprocess.run

            def run(cmd, *a, **kw):
                if cmd[1].endswith("truth_fetch.py"):
                    return subprocess.CompletedProcess(cmd, 1)
                return real_run(cmd, *a, **kw)

            with patch.object(subprocess, "run", side_effect=run):
                self.assertEqual(b.execute(db, args), 1)
            self.assertEqual(len(seen), 2)
            self.assertEqual(
                seen[0][2]["analysis"], dict(ANALYSIS, summary=ANALYSIS["title"])
            )
            self.assertNotIn("analysis", seen[1][2])
            db.execute("UPDATE deliveries SET retry_at=0")
            args.mode = "push"
            self.assertEqual(b.execute(db, args), 0)
            self.assertEqual(b.execute(db, args), 0)
            self.assertEqual(len(seen), 3)
            self.assertEqual(seen[0], seen[2])
            self.assertTrue(
                all(item[:2] == ("/api/truth/ingest", "offline-test") for item in seen)
            )


if __name__ == "__main__":
    unittest.main()
