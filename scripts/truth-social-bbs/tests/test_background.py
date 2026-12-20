"""Synthetic search/RSS responses; no live network, accounts or model."""

from argparse import Namespace
from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
import os
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from test_pipeline import post, b, f, ANALYSIS, fixture_approval
import editor, research, sources


REGISTER = dict(
    publication_date="2024-05-02",
    document_number="2024-12345",
    html_url="https://www.federalregister.gov/documents/2024/05/02/2024-12345/example",
    title="Tariffs on example goods",
    abstract="The proposal would change tariffs on example goods.",
)
UK = dict(
    title="Ceasefire proposal",
    description="The UK asked for a ceasefire in the region.",
    link="/government/news/example",
    public_timestamp="2024-05-03T06:00:00Z",
)
PBS = """<rss><channel><item><title>Tariffs proposal</title>
<link>https://www.pbs.org/newshour/politics/example</link>
<pubDate>Fri, 03 May 2024 06:00:00 GMT</pubDate>
<description>A report on the proposed tariffs.</description></item></channel></rss>"""


def response(*rows):
    return json.dumps({"results": rows})


class Background(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        b.initialize(self.db)
        env = patch.dict(os.environ, {"TRUTH_FEEDS": "register,uk"})
        env.start()
        self.addCleanup(env.stop)
        req = patch.object(sources, "_request", return_value=response())
        self.request = req.start()
        self.addCleanup(req.stop)
        self.tariffs = post(1, "Tariffs on example goods.")
        self.talks = post(2, "We need a ceasefire.")

    def reset_age(self):
        self.db.execute("UPDATE searches SET ts=ts-1801")

    def load(self, p, *rows):
        self.request.return_value = response(*rows)
        research.refresh(self.db, [p])
        return editor.gather(self.db, p)

    def test_opt_in_and_no_following_post_links(self):
        p = post(1, "Tariffs private-string https://example.test/Iran/ceasefire")
        self.assertEqual(
            list(research.queries(p)), [("register", "tariffs", "2024-05-03")]
        )
        self.assertTrue(self.load(p, REGISTER))
        url = self.request.call_args.args[0]
        self.assertEqual(urlsplit(url).netloc, "www.federalregister.gov")
        self.assertNotIn("private-string", url)
        self.assertNotIn("example.test", url)
        self.assertEqual(parse_qs(urlsplit(url).query)["conditions[term]"], ["tariffs"])
        with self.assertRaises(ValueError):
            research.endpoint("uk", p["content"], "2024-05-03")
        with self.assertRaises(ValueError):
            sources.read("https://www.gov.uk/government/news/example")
        os.environ["TRUTH_FEEDS"] = ""
        self.assertFalse(self.load(p, REGISTER))
        self.assertFalse(self.load(self.talks, UK))
        self.request.assert_called_once()

    def test_limit_and_negative_cache(self):
        p = post(1, "Tariffs, sanctions, election fraud, Gaza, Iran, Ukraine, Russia.")
        self.assertEqual(len(list(research.queries(p))), 4)
        backlog = [
            dict(p, created_at=f"2024-05-0{day}T08:00:00Z") for day in range(1, 5)
        ]
        research.refresh(self.db, backlog)
        self.assertEqual(self.request.call_count, 6)
        research.refresh(self.db, [backlog[0], backlog[0]])
        self.assertEqual(self.request.call_count, 6)

    def test_search_cache_uses_query_not_publication_age(self):
        (mat,) = self.load(self.tariffs, REGISTER, REGISTER)
        self.assertEqual(self.load(self.tariffs, REGISTER), [mat])
        self.assertFalse(
            editor.gather(
                self.db, dict(self.tariffs, created_at="2024-05-04T08:00:00Z")
            )
        )
        self.assertFalse(editor.gather(self.db, post(5, "Inflation on example goods.")))
        self.request.assert_called_once()
        self.reset_age()
        self.request.side_effect = TimeoutError()
        self.assertEqual(self.load(self.tariffs), [mat])
        self.request.side_effect = None
        self.assertFalse(self.load(self.tariffs))
        self.assertFalse(self.load(self.tariffs, REGISTER))
        self.assertEqual(self.request.call_count, 3)

    def test_invalid_or_conflicting_response_invalidates_query(self):
        self.assertTrue(self.load(self.talks, UK))
        self.reset_age()
        self.assertFalse(
            self.load(
                self.talks, UK, dict(UK, description="An amended ceasefire proposal.")
            )
        )
        for raw in (
            "not JSON",
            "null",
            response(None),
            response(dict(UK, public_timestamp="2024-05-03T03:00:00")),
        ):
            self.request.return_value = raw
            research.refresh(self.db, [self.talks])
            self.assertFalse(editor.gather(self.db, self.talks))

    def test_origin_date_and_topic_guards(self):
        bad = [
            dict(
                REGISTER,
                html_url=REGISTER["html_url"].replace(".gov/", ".gov.evil.test/"),
            ),
            dict(REGISTER, publication_date="2024-05-01"),
            dict(REGISTER, document_number="2024-12346"),
            dict(REGISTER, abstract=""),
        ]
        self.assertFalse(self.load(self.tariffs, *bad))
        for row in (
            dict(UK, public_timestamp="2024-04-03T07:59:59Z"),
            dict(UK, public_timestamp="2024-05-03T08:00:00Z"),
            dict(UK, public_timestamp="2024-05-03T08:00:01Z"),
            dict(UK, link="//evil.test/government/news/example"),
            dict(UK, link="/government/news/example?redirect=evil"),
            dict(UK, title="Not a match", description="Unrelated event in the region."),
        ):
            self.reset_age()
            self.assertFalse(self.load(self.talks, row), row)
        self.assertFalse(
            self.load(
                post(4, "Ukraine needs supplies."),
                dict(UK, title="Ukraine", description="Ukraine wins a medal."),
            )
        )

    def test_register_day_is_not_an_instant(self):
        early = dict(self.tariffs, created_at="2024-05-03T04:59:59Z")
        self.assertFalse(self.load(early, REGISTER))
        (mat,) = editor.gather(self.db, self.tariffs)
        self.assertNotIn("beijing", mat)
        ref = dict(key=mat["key"], quote=mat["text"])
        draft = dict(ANALYSIS, sources=[ref])
        compiled = editor.verify(self.db, self.tariffs, draft)
        self.assertEqual(
            compiled["context"],
            "美国联邦公报 · 2024-05-02 刊登 · Tariffs on example goods\n"
            + REGISTER["html_url"],
        )
        self.assertEqual(compiled["summary"], ANALYSIS["title"])
        with self.assertRaises(ValueError):
            editor.verify(
                self.db, self.tariffs, dict(draft, meaning="公报在3小时前刊登了提案。")
            )
        with self.assertRaisesRegex(ValueError, "citation"):
            editor.verify(
                self.db,
                self.tariffs,
                dict(draft, sources=[dict(ref, quote="The proposal changed tariffs.")]),
            )

    def test_collect_enriches_pending_but_does_not_send(self):
        with self.db:
            f.save(self.db, [self.talks])
        self.request.return_value = response(UK)
        with patch.object(
            b.subprocess, "run", return_value=Namespace(returncode=0)
        ), patch.object(b, "deliver") as send, redirect_stdout(StringIO()):
            self.assertEqual(
                b.execute(self.db, Namespace(mode="collect", data_dir=".", limit=1)), 0
            )
            (row,) = b.due(self.db, "pending", 1)
            task = b.writing_task(self.db, row)
            (mat,) = task["evidence"]
            self.assertEqual(mat["beijing"], "2024-05-03 14:00")
            self.assertIn("英国政府", str(task["reading_notes"]))
            draft = dict(ANALYSIS, sources=[dict(key=mat["key"], quote=mat["text"])])
            fixture_approval(self.db, "2", row["fingerprint"], draft)
            (ready,) = b.due(self.db, "ready", 1)
            self.assertIn(
                "英国政府 · 2024-05-03 14:00 北京时间",
                json.loads(ready["payload"])["analysis"]["context"],
            )
            self.request.assert_called_once()
            self.reset_age()
            self.assertFalse(
                self.load(
                    self.talks, dict(UK, description="Revised ceasefire proposal.")
                )
            )
            with self.assertRaisesRegex(ValueError, "new review"):
                b.revalidate(self.db, ready)
            self.assertTrue(b.due(self.db, "pending", 1))
            send.assert_not_called()

    def test_pbs_combines_sections_without_double_counting(self):
        self.request.return_value = PBS
        self.assertEqual(len(sources.rss_records("pbs")), 1)
        self.assertEqual(
            [c.args[0] for c in self.request.call_args_list], list(sources.PBS_RSS)
        )
        self.request.side_effect = [PBS, PBS.replace("report", "revision"), PBS]
        with self.assertRaises(ValueError):
            sources.rss_records("pbs")

    def test_pbs_requires_observation_before_post(self):
        os.environ["TRUTH_FEEDS"] = "pbs"
        self.request.return_value = PBS
        with patch.object(sources, "datetime", wraps=datetime) as clock:
            for hour in (7, 9):
                clock.now.return_value = datetime(2024, 5, 3, hour, tzinfo=timezone.utc)
                self.db.execute("DELETE FROM refresh")
                self.request.return_value = PBS.replace(
                    "report", "report at " + str(hour)
                )
                sources.refresh(self.db)
                self.assertEqual(bool(editor.gather(self.db, self.tariffs)), hour == 7)
