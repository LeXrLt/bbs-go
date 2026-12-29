#!/usr/bin/env python3
"""Offline tracker and loopback BBS integration tests; no live sources or credentials."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import prosus_daily_review as review
from prosus_tracker import sources, update
from test_push_daily_review import TestServer


# Synthetic PRX release: another company's total must not be mistaken for PRX USD.
ANNOUNCEMENT = """NL0013654783 period between 14 December 2026 and 18 December 2026,
Prosus repurchased 1,000 Prosus Shares at an average price of €10.0000 per share
for a total consideration of €10,000.00 (US$10,123.45).
Other purchases for a total consideration of €40,000.00 (US$42,000.00)."""
RELEASE_URL = sources.NEWS + "/2026/test-prx"


def release(text=ANNOUNCEMENT):
    return sources.report(text.encode(), RELEASE_URL, "2026-12-22")


def fixture():
    return {
        "weeks": [release()], "buybackChecked": "2026-12-30 09:00",
        "navRows": [
            {"date": "2026-12-21", "nav": 50, "close": 40, "discount": 0.2},
            {"date": "2026-12-22", "nav": 60, "close": None, "discount": None},
            {"date": "2026-12-23", "nav": 60, "close": 30, "discount": 0.5},
        ],
    }


class ProsusTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = io.StringIO()
        self.now = datetime(2026, 12, 23, 9, 0, tzinfo=update.CN)
        # No test may silently fall back to a network request to a market data provider.
        fetch = patch.object(sources, "fetch", side_effect=AssertionError("unexpected external request"))
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)

    def execute(self, *args):
        with redirect_stdout(self.log), redirect_stderr(self.log), patch.object(review, "datetime") as clock:
            clock.now.return_value = self.now
            result = review.main(["--output", str(self.root), *args])
            clock.now.assert_called_once_with(update.CN)
            return result

    def test_announcement_uses_only_the_prx_total_and_integer_cents(self):
        self.assertEqual(release()["amount_usd"], 1012345)
        self.assertEqual(release()["amount"], 1000000)
        self.assertIsNone(release(ANNOUNCEMENT.replace("(US$10,123.45)", ""))["amount_usd"])
        with self.assertRaises(ValueError):
            release(ANNOUNCEMENT.replace(sources.ISIN, "OTHER"))

    def test_same_day_pair_as_of_review_date_and_pending_announcement(self):
        data = fixture()
        content = review.render_review(data, date(2026, 12, 22))
        self.assertIn("| 上周回购（USD） | $10,123.45 |", content)
        self.assertIn("| NAV Discount | 20.00% |", content)
        self.assertIn("2026-12-21", content)
        self.assertIn("暂缺同日收盘价", content)
        self.assertNotIn("2026-12-23", content)
        early = review.render_review(data, date(2026, 12, 21))
        self.assertIn("待披露", early)
        self.assertNotIn("10,123.45", early)
        late = review.render_review(data, date(2026, 12, 29))
        self.assertIn("| 上周回购（USD） | 待披露 |", late)
        self.assertIn("最近已披露（非上周）", late)
        self.assertIn("$10,123.45", late)
        data["buybackChecked"] = "2026-12-23 09:00"
        self.assertIn("待更新", review.render_review(data, date(2026, 12, 29)))

    def test_no_synthetic_prices_or_usd_for_old_records(self):
        data = fixture()
        del data["weeks"][0]["amount_usd"]
        data["navRows"] = data["navRows"][1:2]
        content = review.render_review(data, date(2026, 12, 22))
        self.assertIn("| 上周回购（USD） | 待核实 |", content)
        self.assertIn("| NAV Discount | 待配对 |", content)
        self.assertNotIn("10,000.00", content)

    def test_offline_preview_is_isolated_and_never_uploaded(self):
        with patch.object(review.bbs, "upload") as upload:
            self.assertEqual(self.execute("--offline"), 0, self.log.getvalue())
            self.assertTrue((self.root / "preview/reports/2026-12-26.md").is_file())
            self.assertFalse((self.root / "history.json").exists())
            with self.assertRaises(SystemExit):
                self.execute("--offline", "--push")
            self.assertEqual(self.execute("--resend", "2026-12-26", "--push"), 1)
            self.assertEqual(self.execute("--output", str(self.root / "preview"),
                                          "--resend", "2026-12-26", "--push"), 1)
            upload.assert_not_called()
            self.fetch.assert_not_called()

    def test_invalid_or_future_review_dates_do_not_start_collection(self):
        with patch.object(update, "collect") as collect:
            for day in ("2026-12-23", "2026-12-24", "2026-02-29", "20261220"):
                self.assertEqual(self.execute("--date", day), 1)
            collect.assert_not_called()

    def test_weekly_refresh_catches_up_after_wednesday(self):
        self.assertTrue(review.needs_weekly_refresh(self.root, self.now))
        history = self.root / "history.json"
        history.write_text('{"weeks": {}}')
        self.assertFalse(review.needs_weekly_refresh(self.root, self.now.replace(hour=8)))
        self.assertTrue(review.needs_weekly_refresh(self.root, self.now.replace(day=24)))
        history.write_text(json.dumps({"weeks": {"2026-12-14": release()}}))
        self.assertFalse(review.needs_weekly_refresh(self.root, self.now.replace(day=24)))
        self.assertFalse(review.needs_weekly_refresh(self.root, self.now.replace(day=28)))

    def test_failed_collection_never_replays_existing_report(self):
        path = self.root / "reports/2026-12-22.md"
        path.parent.mkdir()
        path.write_text("old file")
        with patch.object(update, "collect", return_value=({}, ["NAV failed"])), patch.object(review.bbs, "upload") as upload:
            self.assertEqual(self.execute("--push"), 1)
            upload.assert_not_called()
        self.assertEqual(path.read_text(), "old file")

    def test_real_tracker_persists_usd_from_mocked_sources(self):
        db = json.loads((update.ASSETS / "seed.json").read_text())
        old = db["weeks"]["2026-12-14"]
        original = ANNOUNCEMENT.replace("1,000 Prosus", f'{old["shares"]:,} Prosus').replace(
            "€10.0000", "€32.3773").replace("€10,000.00", "€159,240,829.21")
        evidence = json.loads((update.ASSETS / "evidence.json").read_text())
        csv = [sources.ISIN, 'Date;Open;High;Low;Last;Close;"Number of Shares";"Number of Trades";Turnover;vwap']
        csv.extend(entry["Euronext"].strip().splitlines()[-1] for entry in evidence.values() if "Euronext" in entry)
        responses = {sources.NAV: evidence["2026-12-25"]["Prosus"].encode(),
                     sources.CSV: "\n".join(csv).encode(), old["url"]: original.encode()}
        self.fetch.side_effect = responses.__getitem__
        self.now = self.now.replace(day=27)
        with patch.object(sources, "feed", return_value={old["url"]: old["published"]}):
            self.assertEqual(self.execute("--weekly"), 0, self.log.getvalue())
            self.assertEqual(self.execute(), 0, self.log.getvalue())
        self.assertIn("$10,123.45", (self.root / "reports/2026-12-26.md").read_text())
        self.assertEqual(update.verify(self.root)["weeks"][-1]["amount_usd"], 1012345)

    def test_business_failure_keeps_file_and_resend_uses_original_date(self):
        data = dict(fixture(), checked="2026-12-23 09:00", issues=[])
        results = [(200, {"success": False, "message": "denied test-secret"}),
                   (200, {"success": True, "data": {"result": "created", "kind": "prosus", "date": "2026-12-22"}})]
        with TestServer(results) as server, patch.dict(os.environ, {
            "BBS_BASE_URL": server.base_url, "BBSGO_USER_TOKEN": "test-secret"
        }), patch.object(update, "collect", return_value=(data, [])) as collect:
            self.assertEqual(self.execute("--weekly", "--push"), 1)
            content = (self.root / "reports/2026-12-22.md").read_text()
            self.now = self.now.replace(day=28)
            self.assertEqual(self.execute("--resend", "2026-12-22", "--push"), 0, self.log.getvalue())
            collect.assert_called_once()
            self.assertEqual(len(server.requests), 2)
            for request in server.requests:
                self.assertEqual(request["path"], "/api/daily-review/ingest/prosus?date=2026-12-22")
                self.assertEqual(json.loads(request["body"]), {"markdown": content})
        self.assertNotIn("test-secret", self.log.getvalue() + content)


if __name__ == "__main__":
    unittest.main()
