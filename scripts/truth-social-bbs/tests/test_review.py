"""Regression cases for semantic screening, approvals and recovery. Offline only."""

import os, sqlite3, json, io, tempfile, unittest, sys
from pathlib import Path
from argparse import Namespace
from unittest.mock import patch
from datetime import datetime, timezone
from contextlib import redirect_stdout
from test_pipeline import post, xml, feed, ANALYSIS, fixture_approval, b, f, SCRIPTS
import editor, sources


class Review(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        b.initialize(self.db)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = patch.dict(os.environ, {"TRUTH_FEEDS": ""})
        env.start()
        self.addCleanup(env.stop)

    def put(self, *items):
        with self.db:
            f.save(self.db, items)
        self.assertEqual(b.prepare(self.db), 0)
        return self.db.execute(
            "select * from deliveries where id=?", (items[-1]["id"],)
        ).fetchone()

    def test_binding(self):
        fp = self.put(post(1, "Text"))["fingerprint"]
        args = (self.db, "1", fp, ANALYSIS)
        task, digest, _, _ = b.inspection(*args)
        self.assertEqual(task["stage"], "review")
        good = dict(digest=digest, approved=True, issues=[])
        for failed in [
            None,
            dict(good, digest="fake"),
            dict(good, approved=False),
            dict(good, issues=["wrong"]),
        ]:
            with self.assertRaises(ValueError):
                b.complete(*args, failed)
        with self.assertRaises(ValueError):
            b.complete(*args[:3], dict(ANALYSIS, title="已改动"), good)
        b.complete(*args, good)
        with self.assertRaises(ValueError):
            b.complete(*args, good)

    def test_rejected_draft_never_sent(self):
        self.put(post(1, "Some political opinion"))
        with patch.object(
            b,
            "invoke",
            side_effect=[ANALYSIS, dict(approved=False, issues=["wrong meaning"])],
        ) as call, patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, None, 5, None, "stub"), 1)
            send.assert_not_called()
            self.assertEqual(
                [x.args[1]["stage"] for x in call.call_args_list], ["write", "review"]
            )
            self.assertEqual(
                self.db.execute("SELECT state FROM deliveries").fetchone()[0], "pending"
            )

    def test_before_dispatch_revocation(self):
        old = post(1, "The Fed should cut rates.")
        old["created_at"] = "2024-05-02T00:00:00.000Z"
        now = post(2, "The Fed!")
        r = self.put(old, now)
        key = editor.gather(self.db, now)[0]["key"]
        d = dict(ANALYSIS, sources=[dict(key=key, quote="should cut rates")])
        args = (self.db, "2", r["fingerprint"], d)
        fixture_approval(*args)
        self.put(dict(old, removed=True))
        with patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, "ready", 1, None), 1)
            send.assert_not_called()
        self.assertEqual(
            self.db.execute("select state from deliveries where id='2'").fetchone()[0],
            "pending",
        )
        with self.assertRaisesRegex(ValueError, "citation"):
            b.inspection(*args)

    def test_paragraph_direction_amount(self):
        for en, zh in [
            ("I do NOT support this.\n\nNothing was signed.", "我支持。\n\n没有签字。"),
            ("If it passes, we sign.", "已经签字。"),
            ("81 Million Dollars", "810万美元"),
            ("a\n\nb", "甲乙"),
        ]:
            with self.assertRaises(ValueError):
                editor.check_paragraphs(en, zh)
        editor.check_paragraphs("If it passes, we sign.", "通过就签字。")
        editor.check_paragraphs("over 81 Million Dollars", "超过8,100万美元")
        editor.check_paragraphs("2.3 Trillion Dollars", "2.3万亿美元")

    def test_rate_reversal(self):
        q = "The Committee decided to raise the target range for the federal funds rate by 1/4 percentage point to 4 to 4-1/4 percent."
        t = "美联储加息0.25个百分点，利率区间升至4%至4.25%。"
        for bad in [
            t.replace("加息", "降息"),
            t.replace("0.25", "0.5"),
            t.replace("4%至4.25%", "3%至3.25%"),
        ]:
            with self.assertRaises(ValueError):
                editor.rate_checks(q, dict(ANALYSIS, meaning=bad))
        editor.rate_checks(q, dict(ANALYSIS, meaning=t + "特朗普希望降息。"))

    def test_release_version(self):
        os.environ["TRUTH_FEEDS"] = "un"
        source = dict(
            feed="un",
            date="2024-05-03T06:00:00.000Z",
            origin="联合国新闻",
            title="G20",
            text="G20 report",
            url="https://news.un.org/en/story/2024/05/123",
        )
        now = post(7, "G20")
        self.put(now)
        for hour in [7, 10]:
            with patch.object(sources, "read", return_value=""), patch.object(
                sources,
                "parse",
                return_value=[dict(source, text="G20 edition " + str(hour))],
            ), patch.object(sources, "datetime", wraps=datetime) as dt:
                dt.now.return_value = datetime(2024, 5, 3, hour, tzinfo=timezone.utc)
                self.db.execute("delete from refresh")
                sources.refresh(self.db)
                self.assertEqual(bool(editor.gather(self.db, now)), hour == 7)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM release_history").fetchone()[0], 2
        )

    def test_host_defer_reference(self):
        a = post(
            1,
            "Text",
            "quote",
            reference_url="https://truthsocial.com/@A/1",
            reference_text="first",
        )
        r = self.put(a)
        with patch.object(
            sys,
            "stdin",
            io.StringIO(json.dumps(dict(id="1", fingerprint=r["fingerprint"]))),
        ), redirect_stdout(io.StringIO()):
            self.assertEqual(b.execute(self.db, Namespace(mode="defer")), 0)
        self.assertFalse(b.due(self.db, "pending", 1))
        new = self.put(
            post(1, "Text", "quote", reference_url="https://truthsocial.com/@B/2")
        )
        self.assertNotEqual(new["fingerprint"], r["fingerprint"])
        self.assertNotIn("first", new["source"])
        self.assertEqual(new["attempts"], 0)
        with self.assertRaises(ValueError):
            b.inspection(self.db, "1", r["fingerprint"], ANALYSIS)

    def test_gaps_and_repair(self):
        args = Namespace(
            source="rss", backfill_from=None, data_dir=self.root, max_age_hours=0
        )
        broken = xml(1).replace("Fri, 03 May 2024 08:00:00 GMT", "bad")
        with redirect_stdout(io.StringIO()), patch.object(
            f,
            "download",
            side_effect=[
                (feed(broken + xml(2)), {}),
                (feed(xml(2) + xml(3)), {}),
                (feed(xml(2) + xml(3)), {}),
            ],
        ), patch.object(
            f, "date_range", side_effect=[[post(2)], [post(1), post(2)]]
        ) as repair:
            self.assertEqual(f.sync(args, self.db), 1)
            self.assertEqual(f.sync(args, self.db), 1)
            self.assertEqual(
                self.db.execute("select id from missing").fetchone()[0], "1"
            )
            self.assertEqual(f.sync(args, self.db), 0)
            self.assertEqual(repair.call_count, 2)
        self.assertEqual(self.db.execute("select count(*) from gaps").fetchone()[0], 0)
        self.assertEqual(self.db.execute("select count(*) from posts").fetchone()[0], 3)

    def test_readonly_status(self):
        path = self.root / "missing"
        with patch.object(
            sys, "argv", ["truth_bbs.py", "status", "--data-dir", str(path)]
        ), redirect_stdout(io.StringIO()):
            self.assertEqual(b.main(), 0)
        self.assertFalse(path.exists())

    def test_keep_text_and_new_slot(self):
        self.put(post(1, "hello"), post(1, "https://example.test/x"))
        r = self.put(post(1, "https://example.test/x"))
        self.assertIn("hello", r["source"])
        self.put(post(2, "new"))
        self.db.execute("update deliveries set attempts=2,retry_at=1 where id='1'")
        self.assertEqual(b.due(self.db, None, 1)[0]["id"], "2")
        self.assertEqual(len(b.due(self.db, None, 2)), 2)
