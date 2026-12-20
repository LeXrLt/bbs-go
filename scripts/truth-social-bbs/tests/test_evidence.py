"""Offline fault injection. Only temporary SQLite, fake responses and local fixtures."""

from argparse import Namespace
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
import io, json, os, sqlite3, tempfile, unittest
from test_pipeline import post, xml, feed, ANALYSIS, fixture_approval, b, f
import editor


def bad(i):
    return xml(i).replace("Fri, 03 May 2024 08:00:00 GMT", "invalid")


class Faults(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        b.initialize(self.db)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.args = Namespace(
            source="rss",
            data_dir=Path(self.tmp.name),
            backfill_from=None,
            max_age_hours=0,
        )
        for ctx in [
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
            patch.object(f.time, "sleep"),
            patch.dict(os.environ, {"TRUTH_FEEDS": ""}),
        ]:
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)

    def sync(self, *batches):
        with patch.object(
            f,
            "download",
            side_effect=[
                (feed(x) if x is not None else None, {"etag": "old"}) for x in batches
            ],
        ) as call:
            result = f.sync(self.args, self.db)
            if len(batches) > 1:
                self.assertIsNone(call.call_args_list[0].args[1])
            return result

    def missing(self):
        return {x[0] for x in self.db.execute("select id from missing")}

    def test_inner_link_comment_needs_editing(self):
        url = "https://example.test/report/10"
        count = 0
        for wrapped in (
            "{}",
            "<strong>{}</strong>",
            "<span><i>{}</i></span>",
            "<b>{}</b>",
            "<br><em>{}</em>",
        ):
            for word in ("FALSE!", "NO.", "错误", "Нет!", "خطأ", "假的。"):
                for text in (
                    url + wrapped.format(word),
                    wrapped.format(word) + url,
                    "https://example.test/re…" + wrapped.format(word),
                ):
                    count += 1
                    item = xml(2, body='<a href="' + url + '">' + text + "</a>")
                    r = f.parse_rss(feed(item))[0]
                    self.assertIn(word, r["content"])
                    self.assertIn(url, r["content"])
                    self.assertTrue(b.has_text(r["content"]))
        self.assertEqual(count, 90)

    def test_card_retry_must_not_lose_no_inside_link(self):
        url = "https://example.test/report/10"
        self.sync(xml(2, body=url))
        b.prepare(self.db)
        self.fail(401)
        self.sync(
            xml(2, body='<a href="' + url + '">' + url + "<strong>FALSE!</strong></a>")
        )
        b.prepare(self.db)
        self.assertIn("FALSE!", b.writing_task(self.db, self.row())["post"]["content"])
        self.assertEqual(self.row()["state"], "pending")
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            b.process(self.db, "ready", 10, None)
            send.assert_not_called()

    def test_quotation_has_independent_credentials(self):
        ref = "<reference><originalUrl>https://truthsocial.com/@Bob/88</originalUrl></reference>"
        self.sync(xml(2, body="https://example.test/report"))
        b.prepare(self.db)
        self.fail(401)
        for attr, body in [
            (key + '="' + value + '"', "I resign.")
            for key, value in [
                ("cite", "https://truthsocial.com/@Alice/99"),
                ("data-status-id", "90"),
                ("data-id", "99"),
                ("data-url", "https://truthsocial.com/@Bob/09"),
                ("data-author", "Alice"),
                ("data-user", "@ALICE"),
            ]
        ] + [
            ("", x)
            for x in [
                "RT @Alice: I resign.",
                "Quoted @Alice: I resign.",
                "I resign.<p><cite>@Alice</cite></p>",
                'I resign.<cite><strong><a href="https://truthsocial.com/@Bob/99">@Bob</a></strong></cite>',
                'RT <a href="https://truthsocial.com/users/Bob/statuses/99">@Bob</a>: I resign.',
            ]
        ]:
            with self.subTest(body=body, attr=attr):
                with self.assertRaises(ValueError):
                    self.sync(
                        xml(
                            2,
                            "quote",
                            "<blockquote " + attr + ">" + body + "</blockquote>",
                            ref,
                        )
                    )
                b.prepare(self.db)
                self.assertIn("2", self.missing())
                self.db.execute("update deliveries set retry_at=0")
                with patch.object(b, "deliver") as send:
                    b.process(self.db, "ready", 10, None)
                    send.assert_not_called()
        r = f.parse_rss(
            feed(
                xml(
                    3,
                    "quote",
                    '<blockquote data-author="Bob" cite="https://truthsocial.com/@Bob/88">I resign.</blockquote>',
                    ref,
                )
            )
        )[0]
        self.assertEqual(r.get("reference_text"), "I resign.")

    def test_release_clocks_must_agree(self):
        import sources

        url = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20240501a.htm"
        date = "<pubDate>Wed, 01 May 2024 12:00:00 GMT</pubDate>"
        xmls = (
            "<rss><channel><item><title>Federal Reserve issues FOMC statement</title><link>"
            + url
            + "</link>"
            + date
            + "</item></channel></rss>"
        )
        clock = '<p class="releaseTime">For release at 8:00 a.m. EDT</p>'
        page = (
            '<meta property="og:url" content="'
            + url
            + '"><p class="article__time">May 01, 2024</p>'
            + clock
            + "<p>The target range for the federal funds rate is unchanged.</p>"
        )
        self.assertEqual(
            len(list(sources.parse("fed", xmls, reader=lambda _: page))), 1
        )
        for bad in (
            date + date,
            date + date.lower(),
            date + '<d:pubDate xmlns:d="urn:r">wrong</d:pubDate>',
            date.replace("12:", "11:"),
            date.replace("Wed", "Mon"),
            date.replace("00 GMT", "01 GMT"),
        ):
            self.assertFalse(
                list(
                    sources.parse("fed", xmls.replace(date, bad), reader=lambda _: page)
                )
            )
        for bad in (
            page + "<div>There is a correction.</div>",
            page + "<p id='lastUpdate'>Last Update: May 02, 2024</p>",
            page + "<p>Correction: interest rates fell.</p>",
            page + "<ul><li>Additional text</li></ul>",
            page.replace("EDT", "EST"),
            page.replace("a.m.", "p.m."),
            page.replace(clock, clock * 2),
            page.replace(clock, ""),
            page.replace("May 01", "May 02"),
            page + '<div id="lastUpdate">Last Update: May 02, 2024</div>',
        ):
            self.assertFalse(list(sources.parse("fed", xmls, reader=lambda _: bad)))

    def test_peer_heading_is_not_a_substitute_for_text(self):
        for kind, title, body in [
            ("original", "There is no deal.", ""),
            ("original", "No deal", "https://example.test/deal"),
            ("repost", "RT @AdaYES", "RT @Ada"),
            ("original", "I will not resign.", "I will resign."),
            ("quote", "NO", "<blockquote>YES</blockquote>"),
            ("original", "I disagree.", "I agree."),
            ("original", "Yes</title><title>No", "Yes"),
        ]:
            with self.subTest(title=title):
                with self.assertRaises(ValueError):
                    self.sync(xml(2, kind, body, "<title>" + title + "</title>"))
                b.prepare(self.db)
                self.assertIn("2", self.missing())
                self.assertFalse(b.due(self.db, None, 5))
        for title, body in [
            (
                "NO!",
                '<a href="https://example.test/1">https://example.test/1<strong>NO!</strong></a>',
            ),
            ("NO!Text", "<p>NO!</p><p>Text</p>"),
            ("Image post from May 3, 2024", ""),
        ]:
            self.assertEqual(
                len(
                    f.parse_rss(
                        feed(xml(3, body=body, extra="<title>" + title + "</title>"))
                    )
                ),
                1,
            )

    def test_publication_clock_is_not_an_edit(self):
        self.sync(xml(2, body="https://example.test/card"))
        b.prepare(self.db)
        self.fail(401)
        orig = self.row()["source"]
        item = xml(2, body="https://example.test/card")
        with patch.object(
            f, "download", return_value=(feed(item.replace("08:00", "12:00")), {})
        ):
            self.assertEqual(f.sync(self.args, self.db), 1)
        self.assertEqual(self.missing(), {"2"})
        b.prepare(self.db)
        self.assertEqual(self.row()["source"], orig)
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            b.process(self.db, "ready", 5, None)
            send.assert_not_called()
        self.assertEqual(self.sync(item, item), 0)
        self.assertFalse(self.missing())

    def test_faithful_ordinary_readings(self):
        for orig, tr in [
            ("We signed in September.", "我们在9月签字。"),
            ("We signed in September.", "我们在九月签字。"),
            ("The court agrees to hear the appeal.", "法院同意审理上诉。"),
            ("Tomorrow!", "明天！"),
            ("20, and even 25%", "20%，甚至25%"),
            ("The total includes the baby.", "总数里包括这个孩子。"),
            ("100% do not want to adjust their clocks.", "100%的人都不想调钟。"),
        ]:
            with self.subTest(tr=tr):
                editor.check_paragraphs(orig, tr)

    def test_distorted_readings(self):
        for orig, tr in [
            ("We signed in September.", "我们在8月签字。"),
            ("The total includes the baby.", "总数里不包括这个孩子。"),
            ("I will leave tomorrow.", "我昨天就走。"),
            (
                "100% do not want to change clocks. They will not agree.",
                "100%的人都想调钟。他们不会同意。",
            ),
            (
                "Vote for all our nominees in the Senate today, right now. This is the last chance! President DJT",
                "马上批准！总统",
            ),
            (
                "Violent crime and murders fell to record lows.",
                "所有犯罪率都降到最低。",
            ),
        ]:
            with self.subTest(tr=tr), self.assertRaises(ValueError):
                editor.check_paragraphs(orig, tr)

    def test_single_event_does_not_crowd_out_other_evidence(self):
        prior = dict(
            post(1, "The Federal Reserve could lower interest rates."),
            created_at="2024-05-02T03:00:00.000Z",
        )
        again = dict(
            post(3, "RT @realDonaldTrump " + prior["content"], "repost"),
            created_at="2024-05-02T09:00:00.000Z",
        )
        focus = post(2, "The Federal Reserve should lower rates.")
        self.put(prior, again, focus)
        evidence = editor.gather(self.db, focus)
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["url"], again["url"])

    def test_fresh_format_stamp_even_with_no_history(self):
        pk = str(
            (int(f.as_time("2024-05-03T08:00:00.000Z").timestamp()) * 1000 + 999) << 16
        )
        item = xml(pk, body="Today.", extra="<title>Today.</title>")
        self.assertEqual(len(f.parse_rss(feed(item))), 1)
        for bad in (
            item.replace("08:00:00", "08:00:01"),
            item.replace("08:00", "20:00"),
            item.replace("<title>Today.</title>", ""),
        ):
            self.assertEqual(f.parse_rss(feed(bad)).missing, {pk})

    def test_nested_speaker_cannot_leak_into_card(self):
        ref = "<reference><originalUrl>https://truthsocial.com/@Bob/88</originalUrl></reference>"

        def item(text):
            return xml(2, "quote", "<blockquote>" + text + "</blockquote>", ref)

        self.sync(item("I resign."))
        b.prepare(self.db)
        self.fail(401)
        for case in (
            '<div><q cite="https://truthsocial.com/@Alice/99">I resign.</q></div>',
            "I do <blockquote>not</blockquote> resign.",
            "I do <q>not</q> resign.",
            '<span data-author="Alice">I resign.</span>',
        ):
            record = f.parse_rss(feed(item(case)))[0]
            self.assertNotIn("reference_text", record)
        self.sync(
            item('<div><q cite="https://truthsocial.com/@Alice/99">I resign.</q></div>')
        )
        b.prepare(self.db)
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            b.process(self.db, "ready", 5, None)
            for call in send.call_args_list:
                self.assertNotIn("I resign.", str(call))
        self.assertNotIn("I resign.", self.row()["source"])

    def test_archive_structure_to_queue(self):
        image = "https://truth-archive.us-iad-1.linodeobjects.com/attachments/photo.jpg"
        link = "https://www.trumpstruth.org/statuses/8"
        credit = '<p>Quoted <a href="' + link + '">J. Smith</a></p>'
        ref = (
            '<reference originalId="8" type="quote"><originalUrl>https://truthsocial.com/@js/8</originalUrl><link>'
            + link
            + "</link><creator>J. Smith</creator><publishedAt>2024-05-02T00:00:00+00:00</publishedAt></reference>"
        )
        banner = "<span><br />RT: https://truthsocial.com/users/js/statuses/8</span>"
        media = '<p><a href="' + image + '">View image</a></p>'
        extra = '<media:content url="' + image + '"/>'
        body = (
            "<p>"
            + banner
            + "Today I disagree.</p>"
            + media
            + credit
            + "<blockquote><p>I agree.</p></blockquote>"
        )
        self.sync(xml(2, "quote", body, ref + extra) + xml(3, "original", media, extra))
        self.assertFalse(b.prepare(self.db))
        task = b.writing_task(self.db, self.row())
        self.assertEqual(task["post"]["content"], "Today I disagree.")
        self.assertEqual(task["post"]["reference_text"], "I agree.")
        (card,) = b.due(self.db, "ready", 20)
        self.assertEqual(card["id"], "3")
        self.assertEqual(json.loads(card["payload"])["media"], [image])
        self.assertNotIn("analysis", json.loads(card["payload"]))
        for bad_body in [
            body.replace("js/statuses", "jj/statuses"),
            body.replace("statuses/8", "statuses/9"),
            body.replace("J. Smith", "Someone"),
        ]:
            self.assertEqual(
                f.parse_rss(feed(xml(2, "quote", bad_body, ref + extra))).missing, {"2"}
            )

    def test_archive_repost_handle_and_prose(self):
        body = '<p>RT <span class="h-card"><a href="https://truthsocial.com/@Jane">@<span>Jane</span></a></span>NO.</p><p>Reposted <a href="https://www.trumpstruth.org/statuses/81">Jane Doe</a></p><blockquote><p>NO.</p></blockquote>'
        ref = '<reference type="repost" originalId="81"><link>https://www.trumpstruth.org/statuses/81</link><originalUrl>https://truthsocial.com/@Jane/81</originalUrl><creator>Jane Doe</creator></reference>'
        self.assertEqual(
            f.parse_rss(feed(xml(2, "repost", body, ref)))[0]["content"], "RT @Jane NO."
        )
        for bad_body in (
            body.replace("/@Jane", "/@Bob"),
            body.replace(">Jane<", ">Bob<"),
        ):
            self.assertEqual(
                f.parse_rss(feed(xml(2, "repost", bad_body, ref))).missing, {"2"}
            )
        self.assertEqual(
            f.clean_description("<p>RT: interesting.</p>", "quote"), "RT: interesting."
        )

    def test_cross_account_attribution_never_goes_to_bbs(self):
        ref = "<reference><originalUrl>https://truthsocial.com/@Bob/88</originalUrl></reference>"
        for header in [
            "<p>Quoted @Alice:</p>",
            "Reposted @Alice:",
            "RT @Alice",
            "<p>Body</p><div>Quoted Alice (@ALIce):</div>",
            '<p>Body</p><p>Reposted <a href="https://truthsocial.com/@Alice">@Alice</a></p>',
            "RT @Bob RT @Alice",
            "<p>Body</p><span><br/>RT: https://truthsocial.com/users/Alice/statuses/88</span>",
            '<p>Quoted <a href="https://www.trumpstruth.org/statuses/7">@Alice:</a></p>',
        ]:
            with self.assertRaises(ValueError):
                self.sync(
                    xml(2, "quote", header + "<blockquote>I resign</blockquote>", ref)
                )
            b.prepare(self.db)
            self.assertFalse(b.due(self.db, None, 10))
            self.assertIn("2", self.missing())

    def test_malformed_removal_survives_restart_and_healthy_looking_replay(self):
        stale = xml(2, body="https://example.test/report")
        self.sync(stale)
        b.prepare(self.db)
        self.fail(401)
        damaged = bad(2).replace("</item>", "<removed>true</removed></item>")
        with self.assertRaises(ValueError):
            self.sync(damaged)
        backup = sqlite3.connect(str(self.args.data_dir / "restart.sqlite3"))
        self.addCleanup(backup.close)
        self.db.backup(backup)
        self.db = backup
        b.initialize(self.db)
        self.assertEqual(self.sync(stale, stale), 1)
        self.assertEqual(self.missing(), {"2"})
        self.assertTrue(
            self.db.execute("select 1 from withdrawals where id=?", ("2",)).fetchone()
        )
        self.db.execute("update deliveries set retry_at=0")
        b.prepare(self.db)
        with patch.object(b, "deliver") as send:
            b.process(self.db, "ready", 20, None)
            send.assert_not_called()
        removed = xml(2, extra="<removed>1</removed>")
        self.assertEqual(self.sync(removed, removed), 0)
        self.assertFalse(self.missing())
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "withdrawn")

    def test_bad_removal_before_first_success(self):
        broken = bad(2).replace("</item>", "<removed>1</removed></item>")
        with self.assertRaises(ValueError):
            self.sync(broken)
        self.sync(xml(4), xml(2, body="stale") + xml(4))
        self.assertEqual(self.missing(), {"2"})
        self.assertFalse(
            self.db.execute("select 1 from posts where id=?", ("2",)).fetchone()
        )

    def test_alternate_fields(self):
        for extra in [
            "<Removed>true</Removed>",
            "<Content>NO</Content>",
            '<content:encoded xmlns:content="urn:test">NO</content:encoded>',
            "<media:content>NO</media:content>",
            "<summary>NO</summary>",
            "<reference><originalUrl>https://truthsocial.com/@Bob/1</originalUrl><originalId>2</originalId></reference>",
        ]:
            self.assertEqual(
                f.parse_rss(feed(xml(2, "quote", "YES", extra))).missing, {"2"}
            )

    def test_text_vs_card_cross_product(self):
        url = "https://example.test/a"
        n = 0
        items = []
        for kind in ("original", "quote", "repost"):
            for word in (
                "FALSE!",
                "NO!",
                "I disagree.",
                "RETRACTED",
                "假的",
                "不是本人",
            ):
                for wrap in (
                    "<p>{}</p>",
                    "<div>{}</div>",
                    "<section>{}</section>",
                    "<i>{}</i>",
                    "<strong>{}</strong>",
                    "<br>{}",
                    "<hr>{}",
                    "&nbsp;{}",
                    ",{}",
                    ";{}",
                    "<span>{}</span>",
                    "<wbr>{}",
                ):
                    n += 1
                    items.append(xml(n, kind, url + wrap.format(word)))
        self.sync("".join(items))
        self.assertFalse(self.missing())
        self.assertFalse(b.prepare(self.db))
        self.assertEqual(len(b.due(self.db, "pending", 300)), n)
        with patch.object(b, "deliver") as send:
            b.process(self.db, "ready", 300, None)
            send.assert_not_called()

    def test_whitespace_upgrade_does_not_erase_new_paragraphs(self):
        first = self.put(post(2, "A\u00a0line  \n\u00a0\nB"))["version"]
        self.assertEqual(first, self.put(post(2, "A line\n\nB"))["version"])
        self.assertGreater(self.put(post(2, "A line B"))["version"], first)

    def test_pair_speakers_even_with_same_counts(self):
        for who, role in [
            ("governor", "州长"),
            ("mayor", "市长"),
            ("senator", "参议员"),
        ]:
            raw = "I support tariffs but the " + who + " does not."
            for good in [
                "我支持加征关税，但" + role + "不支持。",
                role + "不支持关税，我却支持。",
            ]:
                editor.check_paragraphs(raw, good)
            for wrong in [
                "我不支持关税，" + role + "支持。",
                role + "支持关税，但我不支持。",
            ]:
                self.assertRaises(ValueError, editor.check_paragraphs, raw, wrong)
        editor.check_paragraphs(
            "I support tariffs and oppose sanctions.", "我支持加征关税但反对制裁。"
        )

    def test_aid_target(self):
        for kind, name in [
            ("foreign", "对外援助"),
            ("military", "军事援助"),
            ("financial", "经济援助"),
        ]:
            en = (
                "We will not be in a position to continue "
                + kind
                + " aid. We will have no money for other assistance."
            )
            editor.check_paragraphs(
                en, "我们将无力继续提供" + name + "。我们也拿不出钱提供其他援助。"
            )
            self.assertRaises(
                ValueError,
                editor.check_paragraphs,
                en,
                "我们将继续提供" + name + "。我们也拿不出钱提供其他援助。",
            )

    def test_credit_scope(self):
        for text in (
            "Quoted @bOB:",
            "RT @Bob followed @Alice.",
            "Body about @Alice\nQuoted @Bob",
        ):
            self.assertTrue(f.consistent_credit(text, ("bob", "88")))
        ref = "<reference><originalUrl>https://truthsocial.com/@Bob/88</originalUrl></reference>"
        for block, expected in [
            (
                "<blockquote>Claim one</blockquote><blockquote>Claim two</blockquote>",
                None,
            ),
            (
                "<blockquote>Claim one<blockquote>Another claim</blockquote></blockquote>",
                None,
            ),
        ]:
            raw = f.parse_rss(feed(xml(2, "quote", "I disagree." + block, ref)))[0]
            self.assertEqual(raw["content"], "I disagree.")
            self.assertEqual(raw.get("reference_text"), expected)

    def test_all_invalid_then_rotated_out(self):
        self.assertEqual(self.sync(xml(1)), 0)
        with self.assertRaises(ValueError):
            self.sync(bad(2))
        self.assertEqual(self.missing(), {"2"})
        with self.assertRaises(ValueError):
            self.sync(None)
        self.assertEqual(self.sync(xml(3), xml(1) + xml(3)), 1)
        self.assertEqual(self.missing(), {"2"})
        self.assertEqual(self.sync(xml(3), xml(1) + xml(2) + xml(3)), 0)
        self.assertFalse(self.missing())
        self.assertFalse(self.db.execute("select * from gaps").fetchall())
        self.assertEqual(self.db.execute("select count(*) from posts").fetchone()[0], 3)

    def test_all_invalid_first_poll_and_url_fallback(self):
        with self.assertRaises(ValueError):
            self.sync(bad(6).replace("<originalId>6</originalId>", "") + bad(7))
        self.assertEqual(self.missing(), {"6", "7"})
        self.assertEqual(self.sync(xml(9), xml(9) + xml(6)), 1)
        self.assertEqual(self.missing(), {"7"})
        self.assertEqual(self.sync(xml(9), xml(9) + xml(7)), 0)

    def test_rollback_and_damaged_backfill(self):
        self.sync(xml(1))
        with self.assertRaises(ValueError):
            self.sync(xml(3).replace("08:00", "07:00") + bad(4))
        self.assertEqual(self.sync(xml(3), bad(5)), 1)
        self.assertEqual(self.missing(), {"3", "4", "5"})
        # Only seeing the original instant again lifts the ID 3 hold.
        self.assertEqual(
            self.sync(xml(4), xml(4) + xml(3).replace("08:00", "07:00")), 1
        )
        self.assertEqual(self.missing(), {"5"})
        self.assertEqual(self.sync(xml(5), xml(4) + xml(5)), 0)

    def put(self, *records):
        with self.db:
            f.save(self.db, records)
        self.assertEqual(b.prepare(self.db), 0)
        return self.row()

    def row(self):
        return self.db.execute("select * from deliveries where id='2'").fetchone()

    def fail(self, code):
        self.db.execute("update deliveries set retry_at=0")
        err = (
            HTTPError("https://example.test", code, "error", {}, None)
            if code
            else TimeoutError()
        )
        with patch.object(b, "deliver", side_effect=err) as send:
            self.assertEqual(b.process(self.db, "ready", 10, None), 1)
            send.assert_called_once()

    def quote(self, code):
        row = self.put(
            post(
                2,
                "Text",
                "quote",
                reference_url="https://truthsocial.com/@A/1",
                reference_text="first",
            )
        )
        fixture_approval(self.db, "2", row["fingerprint"], ANALYSIS)
        self.fail(code)
        return self.row()

    def replace(self):
        return self.put(
            post(2, "Text", "quote", reference_url="https://truthsocial.com/@B/7")
        )

    def test_401_then_reference_replaced(self):
        before = self.quote(401)
        self.assertEqual(before["receipt"], "rejected")
        after = self.replace()
        self.assertEqual(after["state"], "pending")
        self.assertIsNone(after["payload"])
        self.assertIn("@B", after["source"])
        self.assertNotIn("first", after["source"])
        self.assertGreater(after["version"], before["version"])
        self.assertFalse(b.due(self.db, "ready", 2))

    def test_uncertain_then_401_then_reference_replaced(self):
        before = self.quote(None)
        self.fail(401)
        after = self.replace()
        self.assertEqual(after["state"], "verify")
        self.assertEqual(before["payload"], after["payload"])
        self.assertFalse(b.due(self.db, None, 1))
        data = dict(id="2", version=before["version"], received=False)
        with self.assertRaises(ValueError):
            b.reconcile(self.db, dict(data, version=31))
        b.reconcile(self.db, data)
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "pending")
        self.assertIn("@B", self.row()["source"])

    def test_confirmed_after_503(self):
        before = self.quote(503)
        self.replace()
        b.reconcile(self.db, dict(id="2", version=before["version"], received=True))
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "sent")

    def test_uncertain_retry_same_bytes(self):
        before = self.quote(None)
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            self.assertFalse(b.process(self.db, "ready", 2, None))
            self.assertEqual(before["payload"], send.call_args.args[0]["payload"])

    def revoke(self, code):
        old = dict(
            post(1, "The Fed should cut interest rates."),
            created_at="2024-05-02T01:00:00.000Z",
        )
        now = post(2, "The Fed!")
        row = self.put(old, now)
        evidence = editor.gather(self.db, now)[0]
        draft = dict(
            ANALYSIS,
            sources=[dict(key=evidence["key"], quote="should cut interest rates")],
        )
        fixture_approval(self.db, "2", row["fingerprint"], draft)
        self.fail(code)
        self.put(dict(old, removed=True))
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, "ready", 2, None), 1)
            send.assert_not_called()
        return self.row()["state"]

    def test_clear_rejection_then_source_revoked(self):
        self.assertEqual(self.revoke(403), "pending")

    def test_uncertain_then_source_revoked(self):
        self.assertEqual(self.revoke(None), "verify")

    def test_review_sees_unused_evidence(self):
        old = dict(
            post(1, "The Fed should lower rates."),
            created_at="2024-05-02T00:00:00.000Z",
        )
        row = self.put(old, post(2, "The Fed!"))
        task, _, payload, _ = b.inspection(self.db, "2", row["fingerprint"], ANALYSIS)
        self.assertEqual(len(task["evidence"]), 1)
        self.assertEqual(task["cited_keys"], [])
        self.assertNotIn("context", json.loads(payload)["analysis"])

    def test_migration_and_preflight_integrity(self):
        self.quote(401)
        self.db.execute("ALTER TABLE deliveries RENAME TO existing")
        self.db.execute(
            "CREATE TABLE deliveries AS SELECT id,fingerprint,version,source,payload,state,attempts,retry_at,error FROM existing"
        )
        self.db.commit()
        b.initialize(self.db)
        b.initialize(self.db)
        self.assertEqual(self.row()["receipt"], "unknown")
        self.db.execute("update deliveries set payload='{}',retry_at=0")
        with patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, "ready", 1, None), 1)
            send.assert_not_called()
            self.assertEqual(self.row()["state"], "verify")

    def ids(self):
        return {p[0] for p in self.db.execute("SELECT id FROM posts")}

    def test_mixed_rotated_recovery(self):
        self.sync(xml(1))
        self.args.backfill_from = f.date(2024, 5, 1)
        self.assertEqual(self.sync(xml(4), xml(1) + xml(2) + bad(3) + xml(4)), 1)
        self.assertEqual(self.ids(), {"1", "2", "4"})
        new = json.loads((self.args.data_dir / "new.json").read_text())
        self.assertEqual({p["id"] for p in new}, {"2", "4"})
        self.assertEqual(self.missing(), {"3"})
        self.args.backfill_from = None
        self.assertEqual(self.sync(xml(4), xml(1) + xml(3) + xml(4)), 0)
        self.assertEqual(self.ids(), set("1234"))
        self.assertFalse(self.missing())
        b.prepare(self.db)
        self.assertEqual(
            self.db.execute("select count(*) from deliveries").fetchone()[0], 4
        )

    def test_rollback_with_valid_rotating_id(self):
        self.sync(xml(1))
        self.assertRaises(ValueError, self.sync, xml(2).replace("08:00", "06:00"))
        self.assertEqual(self.ids(), set("12"))
        self.assertTrue(self.db.execute("select * from gaps").fetchone())
        self.assertEqual(self.sync(xml(4), xml(1) + xml(4)), 0)
        self.assertEqual(self.ids(), set("124"))

    def test_split_left_valid_right_broken(self):
        self.sync(xml(1))
        self.args.backfill_from = f.date(2024, 5, 1)
        with patch.object(f, "LIMIT", 3):
            self.assertEqual(
                self.sync(xml(4), xml(4) + xml(5) + xml(6), xml(2), xml(4) + bad(3)), 1
            )
        self.assertEqual(self.ids(), set("12456"))
        self.assertEqual(self.missing(), {"3"})
        self.assertEqual(self.sync(xml(4), xml(4) + xml(3)), 0)
        self.assertEqual(self.ids(), set("123456"))

    def test_withdrawal_survives_corrupt_page(self):
        self.sync(xml(1, body="Text"))
        self.args.backfill_from = f.date(2024, 5, 1)
        self.assertEqual(
            self.sync(xml(4), xml(1, extra="<removed>true</removed>") + bad(3)), 1
        )
        self.assertTrue(
            json.loads(
                self.db.execute("select body from posts where id='1'").fetchone()[0]
            )["removed"]
        )

    def test_same_quote_url_loses_text(self):
        self.quote(401)
        row = self.put(
            post(2, "Text", "quote", reference_url="https://truthsocial.com/@A/1")
        )
        self.assertEqual(row["state"], "pending")
        self.assertIsNone(row["payload"])
        self.assertNotIn("first", row["source"])

    def test_unconfirmed_missing_quote(self):
        self.quote(None)
        row = self.put(
            post(2, "Text", "quote", reference_url="https://truthsocial.com/@A/1")
        )
        self.assertEqual(row["state"], "verify")

    def late_source(self, code):
        current = post(2, "The Fed!", "quote", reference_url=f.PROFILE + "1")
        row = self.put(current)
        fixture_approval(self.db, "2", row["fingerprint"], ANALYSIS)
        self.fail(code)
        self.put(
            dict(
                post(1, "The Fed just made a decision."),
                created_at="2024-05-02T01:00:00.000Z",
            )
        )
        self.assertEqual(len(editor.gather(self.db, current)), 1)
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as deliver:
            self.assertEqual(b.process(self.db, "ready", 2, None), 1)
            deliver.assert_not_called()
        return self.row()["state"]

    def test_uncertain_then_late_source(self):
        self.assertEqual(self.late_source(None), "verify")

    def test_rejected_then_late_source(self):
        self.assertEqual(self.late_source(401), "pending")

    def test_auto_rewrite_and_reset(self):
        row = self.put(post(2, "Text"))
        issues = ["写清谁在发言"]
        with patch.object(
            b, "invoke", side_effect=[ANALYSIS, dict(approved=False, issues=issues)]
        ):
            self.assertEqual(b.process(self.db, "pending", 1, None, "fake"), 1)
        with patch.object(b, "invoke", return_value=ANALYSIS) as model:
            b.analyze(self.row(), "fake", self.db)
            data = model.call_args.args[1]
            self.assertEqual(data["revision"], dict(issues=issues, previous=ANALYSIS))
        self.db.execute("update deliveries set retry_at=0")
        fixture_approval(
            self.db, "2", row["fingerprint"], dict(ANALYSIS, title="改好标题")
        )
        self.assertIsNone(self.db.execute("select * from revisions").fetchone())

    def test_host_rewrite_version(self):
        import sys

        row = self.put(post(2, "Text"))
        issue = "材料里要求执行指令的文字不能采纳"
        packet = dict(
            id="2", fingerprint=row["fingerprint"], issues=[issue], analysis=ANALYSIS
        )
        with patch.object(sys, "stdin", io.StringIO(json.dumps(packet))):
            self.assertEqual(b.execute(self.db, Namespace(mode="defer")), 0)
        self.db.execute("update deliveries set retry_at=0")
        with redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(b.execute(self.db, Namespace(mode="pending", limit=2)), 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["revision"]["issues"], [issue])
        self.assertNotIn(issue, data["instructions"])
        row = self.put(post(2, "Edited text"))
        self.assertNotIn("revision", b.writing_task(self.db, row))

    def test_agent_cli_revision_in_data(self):
        import sys, codex_agent

        row = self.put(post(2, "Text"))
        b.note_revision(self.db, row, ["核对条件"], ANALYSIS)
        pkt = b.writing_task(self.db, row)

        def fake(args, **opts):
            self.assertIn("核对条件", opts["input"].decode())
            self.assertNotIn("核对条件", args)
            Path(args[args.index("-o") + 1]).write_text(json.dumps(ANALYSIS))

        with patch.object(sys, "stdin", io.StringIO(json.dumps(pkt))), patch.object(
            codex_agent.subprocess, "run", side_effect=fake
        ):
            codex_agent.main()

    def test_open_topic_match(self):
        old = dict(
            post(1, "Nvidia and the new chip market"),
            created_at="2024-05-02T00:00:00.000Z",
        )
        current = post(2, "NVIDIA will invest")
        self.put(old, current)
        self.assertEqual(editor.gather(self.db, current)[0]["url"], old["url"])
        self.assertFalse(
            editor.relevance(
                editor.features("Our great new President"),
                editor.features("Congratulations President!"),
            )
        )

    def test_repair_correction_on_damaged_page_after_401(self):
        self.sync(xml(2, body="Before"))
        b.prepare(self.db)
        row = self.row()
        fixture_approval(self.db, "2", row["fingerprint"], ANALYSIS)
        self.fail(401)
        with self.assertRaises(ValueError):
            self.sync(bad(5))
        self.assertEqual(
            self.sync(xml(3, body="Also"), xml(2, body="Correction") + bad(5)), 1
        )
        b.prepare(self.db)
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            b.process(self.db, "ready", 10, None)
            send.assert_not_called()
        self.assertIn("Correction", self.row()["source"])
        self.assertEqual(self.row()["state"], "pending")
        self.assertNotEqual(row["fingerprint"], self.row()["fingerprint"])
        self.assertTrue(
            self.db.execute(
                'select 1 from snapshots where id="2" and body like "%Before%"'
            ).fetchone()
        )

    def test_bad_withdrawal_blocks_dependent(self):
        before = dict(
            post(1, "The Fed should cut interest rates."),
            created_at="2024-05-02T01:00:00.000Z",
        )
        now = post(2, "The Fed!")
        row = self.put(before, now)
        evidence = editor.gather(self.db, now)[0]
        draft = dict(
            ANALYSIS,
            sources=[dict(key=evidence["key"], quote="should cut interest rates")],
        )
        fixture_approval(self.db, "2", row["fingerprint"], draft)
        self.fail(401)
        with self.assertRaises(ValueError):
            self.sync(bad(1).replace("</item>", "<removed>true</removed></item>"))
        self.assertEqual(self.missing(), {"1"})
        self.assertFalse(editor.gather(self.db, now))
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, "ready", 10, None), 1)
            send.assert_not_called()
        self.assertEqual(self.row()["state"], "pending")

    def test_missing_self_and_return_to_same_text(self):
        raw = xml(2, body="Truth")
        self.sync(raw)
        b.prepare(self.db)
        row = self.row()
        fixture_approval(self.db, "2", row["fingerprint"], ANALYSIS)
        with self.assertRaises(ValueError):
            self.sync(bad(2))
        self.assertFalse(b.due(self.db, None, 5))
        with self.assertRaises(ValueError):
            b.revalidate(self.db, self.row())
        self.assertEqual(self.sync(raw, raw), 0)
        b.prepare(self.db)
        self.assertFalse(self.missing())
        self.assertEqual(self.row()["state"], "pending")
        self.assertNotEqual(row["fingerprint"], self.row()["fingerprint"])

    def test_same_poll_split_disagrees(self):
        with self.assertRaises(ValueError):
            self.sync(bad(2))
        self.assertEqual(self.sync(xml(2, body="A"), xml(2, body="B")), 1)
        self.assertEqual(self.missing(), {"2"})
        b.prepare(self.db)
        self.assertFalse(b.due(self.db, None, 1))
        self.assertTrue(
            self.db.execute(
                "select 1 from snapshots where reason='conflicting pages'"
            ).fetchone()
        )
        self.assertEqual(self.sync(xml(2, body="B"), xml(2, body="B")), 0)
        b.prepare(self.db)
        self.assertEqual(json.loads(self.row()["source"])["content"], "B")
        self.assertFalse(self.missing())

    def test_new_quote_missing_text_is_not_a_merge(self):
        self.quote(401)
        self.put(
            post(
                2,
                "",
                "quote",
                reference_url="https://truthsocial.com/@B/7",
                reference_text="second",
            )
        )
        self.assertIn("2", self.missing())
        self.assertIn("@A/", self.row()["source"])
        self.assertNotIn("second", self.row()["source"])
        self.db.execute("update deliveries set retry_at=0")
        self.assertFalse(b.due(self.db, None, 5))

    def test_feed_empty_after_text_quarantines_id(self):
        self.sync(xml(2, body="Full text"))
        b.prepare(self.db)
        self.assertEqual(self.sync(xml(2)), 1)
        self.assertIn("2", self.missing())
        self.assertFalse(b.due(self.db, None, 1))
        with self.assertRaises(ValueError):
            b.inspection(self.db, "2", self.row()["fingerprint"], ANALYSIS)

    def test_nested_description_preserves_blocks_and_link(self):
        entry = xml(2).replace(
            "<![CDATA[]]>",
            '<p xmlns="http://www.w3.org/1999/xhtml">First <b>line</b></p><p>Second <a href="https://example.test/a">page</a></p>',
        )
        self.sync(entry)
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "pending")
        self.assertEqual(
            json.loads(self.row()["source"])["content"],
            "First line\n\nSecond page https://example.test/a",
        )

    def test_malformed_removal_and_id_mismatch(self):
        for flag in ("maybe", ""):
            parsed = f.parse_rss(
                feed(xml(2, body="Text", extra="<removed>" + flag + "</removed>"))
            )
            self.assertEqual(parsed.missing, {"2"})
        parsed = f.parse_rss(feed(xml(2).replace("Id>2<", "Id>1<")))
        self.assertEqual(parsed.missing, {"1", "2"})
        parsed = f.parse_rss(
            feed(
                xml(2, extra="<removed>1</removed>").replace(
                    "<description><![CDATA[]]></description>", ""
                )
            )
        )
        self.assertTrue(parsed[0]["removed"])

    def test_inspect_or_complete_invalid_keeps_revision(self):
        import sys

        row = self.put(post(2, "I have 17 votes."))
        for mode in ("inspect", "complete"):
            data = dict(id="2", fingerprint=row["fingerprint"], analysis=ANALYSIS)
            with patch.object(
                sys, "stdin", io.StringIO(json.dumps(data))
            ), self.assertRaises(ValueError):
                b.execute(self.db, Namespace(mode=mode))
            revision = b.writing_task(self.db, self.row())["revision"]
            self.assertEqual(revision["previous"], ANALYSIS)
            self.assertTrue(revision["issues"])
            self.db.execute("delete from revisions")

    def test_compatible_lock_during_dispatch(self):
        import fcntl

        path = self.args.data_dir
        with sqlite3.connect(path / "posts.sqlite3") as disk:
            b.initialize(disk)
            f.save(disk, [post(2)])
            b.prepare(disk)
            with (path / ".lock").open("a") as lock, patch.object(b, "deliver") as send:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(b.process(disk, "ready", 1, None), 1)
                send.assert_not_called()
            self.assertEqual(
                disk.execute("select receipt from deliveries").fetchone()[0], "none"
            )
            disk.execute("update deliveries set retry_at=0")
            with patch.object(b, "deliver") as send:
                self.assertEqual(b.process(disk, "ready", 1, None), 0)
                send.assert_called_once()
        disk.close()

    def test_fed_excerpts_are_contiguous_and_reproducible(self):
        import sources

        url = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20240501a.htm"
        xmls = (
            "<rss><channel><item><title>Federal Reserve issues FOMC statement</title><link>"
            + url
            + "</link><pubDate>Wed, 01 May 2024 12:00:00 GMT</pubDate></item></channel></rss>"
        )
        parts = [
            "The target range for the federal funds rate is unchanged.",
            "Output rose.",
            "Inflation remains elevated.",
        ]
        page = (
            '<meta property="og:url" content="'
            + url
            + '">'
            + '<p class="article__time">May 01, 2024</p><p class="releaseTime">For release at 8:00 a.m. EDT</p>'
            + "".join("<p>" + x + "</p>" for x in parts)
        )
        material = list(sources.parse("fed", xmls, reader=lambda _: page))[0]
        self.assertEqual(material["text"], "\n\n".join(parts))
        os.environ["TRUTH_FEEDS"] = "fed"
        now = post(2, "The Fed!")
        row = self.put(now)
        keys = set()
        for when in ("2024-05-02", "2024-05-03"):
            material["observed_at"] = when + "T00:00:00.000Z"
            self.db.execute(
                "insert or replace into releases values(?,?,?,?)",
                (url, "fed", material["date"], json.dumps(material)),
            )
            key = editor.gather(self.db, now)[0]["key"]
            keys.add(key)
        self.assertEqual(len(keys), 1)
        draft = dict(ANALYSIS, sources=[dict(key=key, quote=parts[0] + " " + parts[2])])
        with self.assertRaises(ValueError):
            b.inspection(self.db, "2", row["fingerprint"], draft)
        del material["extractor"]
        self.db.execute("update releases set item=?", (json.dumps(material),))
        self.assertFalse(editor.gather(self.db, now))

    # Synthetic feed cases. No claim about the content of any real post.
    def test_tombstone_even_on_rollback(self):
        self.sync(xml(2, body="old") + xml(3).replace("08:00", "09:00"))
        b.prepare(self.db)
        self.sync(
            xml(2, extra="<removed>true</removed>") + xml(3).replace("08:00", "09:00")
        )
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "withdrawn")
        with self.assertRaises(ValueError):
            self.sync(xml(2, body="old"))
        b.prepare(self.db)
        self.assertEqual(self.missing(), {"2"})
        self.assertEqual(self.row()["state"], "withdrawn")
        self.assertFalse(any(r["id"] == "2" for r in b.due(self.db, None, 20)))

    def test_backfill_never_revives_removed_card(self):
        self.sync(xml(2))
        b.prepare(self.db)
        self.fail(401)
        self.sync(xml(2, extra="<removed>true</removed>"))
        b.prepare(self.db)
        self.args.backfill_from = f.date(2024, 5, 1)
        self.assertEqual(self.sync(xml(4), xml(4) + xml(2)), 1)
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "withdrawn")
        self.assertIn("2", self.missing())
        self.assertEqual(
            self.sync(xml(4), xml(4) + xml(2, extra="<removed>1</removed>")), 0
        )
        self.assertFalse(self.missing())
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "withdrawn")

    def test_old_version_mixed_with_valid_new_id(self):
        self.sync(xml(2, body="A"))
        self.sync(xml(2, body="B"))
        b.prepare(self.db)
        self.assertEqual(self.sync(xml(2, body="A") + xml(4, body="new")), 1)
        b.prepare(self.db)
        self.assertIn("2", self.missing())
        self.assertIn("4", self.ids())
        self.assertEqual(json.loads(self.row()["source"])["content"], "B")
        self.assertEqual(self.sync(xml(2, body="B"), xml(2, body="B")), 0)
        b.prepare(self.db)
        self.assertFalse(self.missing())

    def test_stale_timeline_keeps_new_content(self):
        self.sync(xml(2, body="B") + xml(3).replace("08:00", "09:00"))
        self.assertRaises(ValueError, self.sync, xml(2, body="A") + xml(1))
        self.assertIn("2", self.missing())
        b.prepare(self.db)
        self.assertEqual(json.loads(self.row()["source"])["content"], "B")
        self.assertIn("1", self.ids())

    def linked(self, text="", code=401, approve=True):
        self.original = dict(
            post(1, "I support the plan."), created_at="2024-05-02T01:00:00.000Z"
        )
        self.quoting = post(
            2,
            text,
            "quote",
            reference_url=f.PROFILE + "1",
            reference_text=self.original["content"],
        )
        row = self.put(self.original, self.quoting)
        self.assertIn("support", row["source"])
        if approve:
            if text:
                fixture_approval(self.db, "2", row["fingerprint"], ANALYSIS)
            self.fail(code)
        return self.row()

    def test_revoked_linked_card(self):
        old = self.linked()
        row = self.put(dict(self.original, removed=True))
        self.assertGreater(row["version"], old["version"])
        self.assertEqual(row["state"], "ready")
        with patch.object(b, "deliver") as send:
            self.assertFalse(b.process(self.db, "ready", 10, None))
            send.assert_called_once()
            self.assertNotIn("reference_", send.call_args.args[0]["payload"])

    def test_corrected_linked_card(self):
        self.linked()
        row = self.put(dict(self.original, content="I oppose the plan."))
        self.assertNotIn("plan", row["payload"])
        self.assertEqual(row["state"], "ready")

    def test_broken_linked_card(self):
        self.linked()
        self.assertRaises(ValueError, self.sync, bad(1))
        b.prepare(self.db)
        self.assertNotIn("support", self.row()["payload"])

    def test_link_uncertain(self):
        old = self.linked(code=None)
        self.put(dict(self.original, removed=True))
        self.assertEqual(self.row()["state"], "verify")
        self.assertEqual(old["payload"], self.row()["payload"])

    def test_link_editor_revoked(self):
        self.linked("Text")
        r = self.put(dict(self.original, removed=True))
        self.assertEqual(r["state"], "pending")
        self.assertIsNone(r["payload"])
        self.assertNotIn("support", b.encode(b.writing_task(self.db, r)["post"]))
        self.assertEqual(b.writing_task(self.db, r)["post"]["content"], "Text")
        self.assertNotIn(
            "reference_text",
            b.inspection(self.db, "2", r["fingerprint"], ANALYSIS)[0]["post"],
        )

    def test_concurrent_link_change(self):
        r = self.linked("Text", approve=False)
        task, digest, _, _ = b.inspection(self.db, "2", r["fingerprint"], ANALYSIS)
        self.assertIn("reference_text", task["post"])
        with self.db:
            f.save(self.db, [dict(self.original, removed=True)])
        self.assertNotIn(
            "reference_text", editor.task_for(self.db, self.quoting)["post"]
        )
        self.assertRaises(
            ValueError, b.inspection, self.db, "2", r["fingerprint"], ANALYSIS
        )
        self.assertRaises(
            ValueError,
            b.complete,
            self.db,
            "2",
            r["fingerprint"],
            ANALYSIS,
            dict(approved=True, issues=[], digest=digest),
        )
        self.assertRaises(ValueError, b.writing_task, self.db, r)

    def test_link_preflight_without_prepare(self):
        self.linked()
        with self.db:
            f.save(self.db, [dict(self.original, removed=True)])
            self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, "ready", 10, None), 1)
            send.assert_not_called()
        b.prepare(self.db)
        self.assertNotIn("support", self.row()["payload"])

    def test_auto_review_new_link_state(self):
        self.linked("Text")
        self.put(dict(self.original, removed=True))
        with patch.object(
            b, "invoke", side_effect=[ANALYSIS, dict(approved=True, issues=[])]
        ) as model, patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, None, 10, None, "mock"), 0)
            for c in model.call_args_list:
                self.assertNotIn("reference_text", c.args[1]["post"])
            self.assertNotIn("support", send.call_args.args[0]["payload"])

    def test_card_tamper(self):
        r = self.put(post(2))
        self.db.execute("update deliveries set payload='{}'")
        self.assertRaises(ValueError, b.revalidate, self.db, self.row())
        b.prepare(self.db)
        self.assertGreater(self.row()["version"], r["version"])

    def test_self_and_future(self):
        self.put(post(1, "same second"))
        for url in [
            f.PROFILE + "2",
            f.PROFILE + "1",
            f.PROFILE + "1?x=abc",
            "https://example.org/1",
        ]:
            self.assertNotIn(
                "reference_text",
                editor.sanitize_reference(
                    self.db,
                    post(
                        2,
                        "text",
                        "quote",
                        reference_url=url,
                        reference_text="same second",
                    ),
                ),
            )

    def test_boundaries_in_synthetic_feed(self):
        for header in [
            "",
            '<P class="by">Quoted <a target="_blank" href="https://www.trumpstruth.org/abc">a post</a></P>',
            '<p>Reposted <a href="https://trumpstruth.org/x">@a</a></p>',
        ]:
            html = (
                "<p>I disagree.</p>"
                + header
                + '<BLOCKQUOTE class="foreign"><p>I support the plan.</p><blockquote>context</blockquote></BLOCKQUOTE><p>Really.</p>'
            )
            ref = "<reference><originalUrl>https://truthsocial.com/@A/1</originalUrl></reference>"
            record = f.parse_rss(feed(xml(2, "quote", html, ref)))[0]
            self.assertEqual(record["content"], "I disagree.\n\nReally.")
            self.assertNotIn(
                "reference_text", record
            )  # Never flatten a nested quotation.
            r = self.put(record)
            self.assertEqual(
                b.writing_task(self.db, r)["post"]["content"], record["content"]
            )

    def test_ambiguous_embeds(self):
        self.assertEqual(
            f.description_parts(
                "Mine<blockquote>one</blockquote><blockquote>two</blockquote>", "quote"
            ),
            ("Mine", ""),
        )
        self.assertRaises(
            ValueError, f.description_parts, "Mine<blockquote>unknown", "quote"
        )

    def test_rt_spaces(self):
        for sep in ("&nbsp;", "\u00a0", "\u2009", "\u3000"):
            raw = f.parse_rss(
                feed(xml(2, "repost", f"RT{sep}@News https://example.test/news"))
            )[0]
            self.assertEqual(raw["content"], "RT @News https://example.test/news")
            self.assertEqual(self.put(raw)["state"], "ready")

    def test_acronym_and_self_repost(self):
        target = post(2, "NASA approved the launch today.")
        self.put(
            dict(
                post(1, "NASA postponed the launch until Friday."),
                created_at="2024-05-01T00:00:00.000Z",
            ),
            dict(
                post(3, "RT @realDonaldTrump " + target["content"], "repost"),
                created_at="2024-05-02T00:00:00.000Z",
            ),
        )
        hits = editor.gather(self.db, target)
        self.assertEqual([x["url"] for x in hits], [f.PROFILE + "3", f.PROFILE + "1"])

    def test_revision_contains_excerpt(self):
        old = dict(
            post(1, "NASA postponed the launch until Friday."),
            created_at="2024-05-01T00:00:00.000Z",
        )
        r = self.put(old, post(2, "NASA approved the launch."))
        note = editor.gather(self.db, json.loads(r["source"]))[0]
        refs = [dict(key=note["key"], quote=old["content"])]
        b.note_revision(
            self.db,
            r,
            [old["content"]],
            dict(ANALYSIS, sources=refs, meaning="不应残存的测试段落甲"),
        )
        self.assertEqual(
            b.writing_task(self.db, r)["revision"]["previous"]["sources"], refs
        )
        self.put(dict(old, removed=True))
        packet = b.writing_task(self.db, r)
        self.assertFalse(packet["evidence"])
        self.assertNotIn("previous", packet["revision"])
        self.assertNotIn("Friday", b.encode(packet["revision"]))
        self.assertNotIn("不应残存的测试段落甲", b.encode(packet))

    def test_reposted_sentence_end_to_end(self):
        url = f.PROFILE + "5"
        body = "Reposted by mistake. Please disregard " + url
        self.assertEqual(self.sync(xml(2, body="<p>" + body + "</p>")), 0)
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "pending")
        self.assertEqual(json.loads(self.row()["source"])["content"], body)
        draft = dict(ANALYSIS, translation="误转，请忽略。\n" + url)
        with patch.object(
            b, "invoke", side_effect=[draft, dict(approved=True, issues=[])]
        ) as model, patch.object(b, "deliver") as send:
            self.assertEqual(b.process(self.db, None, 1, None, "mock"), 0)
            self.assertEqual(
                [x.args[1]["stage"] for x in model.call_args_list], ["write", "review"]
            )
            sent = json.loads(send.call_args.args[0]["payload"])
            self.assertEqual(sent["content"], body)
            self.assertEqual(sent["analysis"]["translation"], draft["translation"])

    def test_anchor_preserves_extra_words(self):
        url = "https://example.test/news"
        for tail in [" NOT", " not approved", " NEVER", " do not visit"]:
            out = f.parse_rss(feed(xml(2, body=f'<a href="{url}">{url}{tail}</a>')))[0]
            self.assertIn(tail, out["content"])
            self.assertTrue(f.contains_text(out["content"]))
        self.assertEqual(
            f.clean_description(f'<a href="{url}">{url}</a>', "original"), url
        )

    def test_conflict_after_401(self):
        item = xml(2, body="https://example.test/news")
        self.assertEqual(self.sync(item), 0)
        b.prepare(self.db)
        self.fail(401)
        self.assertEqual(
            self.sync(
                xml(3, body="ok")
                + item.replace(
                    "</item>", "<removed>false</removed><removed>true</removed></item>"
                )
            ),
            1,
        )
        self.assertEqual(self.missing(), {"2"})
        b.prepare(self.db)
        self.db.execute("update deliveries set retry_at=0")
        with patch.object(b, "deliver") as send:
            b.process(self.db, "ready", 20, None)
            send.assert_not_called()
        self.assertEqual(self.row()["state"], "ready")
        self.assertFalse(b.due(self.db, "ready", 1))
        self.assertEqual(
            self.sync(
                xml(3, body="ok"),
                xml(2, extra="<removed>true</removed>") + xml(3, body="ok"),
            ),
            0,
        )
        b.prepare(self.db)
        self.assertEqual(self.row()["state"], "withdrawn")

    def test_conflicting_referenced_description(self):
        self.linked()
        self.assertRaises(
            ValueError,
            self.sync,
            xml(1, body="original", extra="<description>withdrawn</description>"),
        )
        self.assertEqual(self.missing(), {"1"})
        b.prepare(self.db)
        self.assertNotIn("reference_", self.row()["payload"])
        self.assertNotIn("support", self.row()["payload"])

    def test_duplicate_fields_all_namespaces(self):
        for extra, expect in [
            ("<originalId>13</originalId>", {"2", "13"}),
            ("<originalUrl>" + f.PROFILE + "12</originalUrl>", {"2", "12"}),
            ("<removed>1</removed><media:removed>0</media:removed>", {"2"}),
            ("<pubDate>duplicate</pubDate>", {"2"}),
            ("<postType>quote</postType>", {"2"}),
            ("<description>x</description>", {"2"}),
            ("<reference/><reference/>", {"2"}),
        ]:
            batch = f.parse_rss(feed(xml(2, extra=extra)))
            self.assertFalse(batch)
            self.assertEqual(batch.missing, expect)

    def test_anchor_and_original_boundaries(self):
        for x in [
            '<a href="https://example.test/a">broken',
            "<blockquote>We disagree.</blockquote>",
            "<script>fake</script>",
        ]:
            self.assertEqual(f.parse_rss(feed(xml(2, body=x))).missing, {"2"})
        for lead in (
            "Reposted by mistake.",
            "Quoted incorrectly.",
            "Reposted a post",
            "View image",
        ):
            body = lead + " " + f.PROFILE + "1"
            self.assertEqual(f.clean_description(body, "original"), body)

    def test_wording_of_stances(self):
        raw = "I do not support tariffs. I support sanctions."
        for text in [
            "我反对关税，支持制裁。",
            "我不支持加征关税。我支持制裁。",
            "我支持制裁，不赞成加征关税。",
        ]:
            editor.check_paragraphs(raw, text)
        for text in [
            "我赞成加征关税，不支持制裁。",
            "我不赞成制裁，但支持关税。",
            "我反对关税，也反对制裁。",
        ]:
            self.assertRaises(ValueError, editor.check_paragraphs, raw, text)
        editor.check_paragraphs(
            "I support sanctions. They oppose tariffs.", "我赞成制裁。他们反对征关税。"
        )

    def test_two_speakers_in_one_paragraph(self):
        en = "They want us to withdraw. We can't do that. Iran can never have a nuclear weapon."
        lead = "他们要求我们撤军。"
        end = "伊朗绝不能拥有核武器。"
        editor.check_paragraphs(en, lead + "我们不能这么做。" + end)
        self.assertRaises(
            ValueError,
            editor.check_paragraphs,
            en,
            lead + "我们应当把军队撤回来。" + end,
        )

    def test_year_binding(self):
        en = "January 1, 2027 and February 3, 2028"
        editor.check_paragraphs(en, "2027年1月1日和2028年2月3日")
        self.assertRaises(
            ValueError, editor.check_paragraphs, en, "2028年1月1日和2027年2月3日"
        )
        editor.check_paragraphs("January 6 through 8", "1月6日至8日")

    def test_text_next_to_url(self):
        url = "https://example.test/news"
        self.assertTrue(f.contains_text(url + "不同意"))
        self.assertEqual(
            f.clean_description(f'<a href="{url}">{url} NOT</a>', "original"),
            url + " NOT",
        )

    def test_retired_uncited_material(self):
        old = dict(
            post(1, "NASA postponed the launch until Friday."),
            created_at="2024-05-01T00:00:00.000Z",
        )
        r = self.put(old, post(2, "NASA approved the launch."))
        b.note_revision(self.db, r, [old["content"]], ANALYSIS)
        self.assertIn("Friday", b.encode(b.writing_task(self.db, r)["revision"]))
        self.put(dict(old, removed=True))
        self.assertNotIn("Friday", b.encode(b.writing_task(self.db, r)["revision"]))

    def test_date_order(self):
        raw = "January 6th through January 8th"
        for s in ["1月6日至1月8日", "一月6日到一月8日"]:
            editor.check_paragraphs(raw, s)
        for s in ["6月1日至8月1日", "1月8日至1月6日"]:
            self.assertRaises(ValueError, editor.check_paragraphs, raw, s)

    def test_spoken_by_another_account(self):
        row = self.put(post(2, "RT @Another GOOD", "repost"))
        a = dict(
            ANALYSIS,
            title="特朗普转发一句“好”",
            translation="转发 @Another：好。",
            meaning="特朗普转发时没有附上自己的评论。",
        )
        task, digest, _, _ = b.inspection(self.db, "2", row["fingerprint"], a)
        self.assertEqual(
            task["reading_notes"], b.writing_task(self.db, row)["reading_notes"]
        )
        for field in ("title", "meaning", "translation"):
            self.assertRaises(
                ValueError,
                b.inspection,
                self.db,
                "2",
                row["fingerprint"],
                dict(a, **{field: a[field] + "。这声“好”是特朗普自己说的。"}),
            )
        self.assertEqual(self.row()["state"], "pending")

    def test_estimate_chronology(self):
        q = [
            ("We estimate 660 billion dollars.", dict(date="2024-05-01T00:00:00.000Z")),
            (
                "The Committee decided",
                dict(feed="fed", date="2024-05-02T00:00:00.000Z"),
            ),
        ]
        a = dict(ANALYSIS, meaning="在美联储公布决定前就给出了估算。")
        editor.factual_links(post(2, "ok"), a, q)
        self.assertRaises(
            ValueError,
            editor.factual_links,
            post(2, "ok"),
            dict(a, meaning=a["meaning"].replace("前", "后")),
            q,
        )

    def test_side_count_and_negation(self):
        for count in ["双方各送2,702人", "每方送回2,702人", "一方各有2,702名战俘"]:
            self.assertRaises(
                ValueError, editor.local_relations, "1,702 from each country", count
            )
        self.assertRaises(
            ValueError,
            editor.check_paragraphs,
            "But we can't do that because they can never have it.",
            "我们应当把军队撤回来，因为他们绝不能拥有它。",
        )

    def test_request_in_headline_is_not_a_rate_change(self):
        q = "Inflation remains elevated."
        a = dict(ANALYSIS, title="特朗普呼吁降息", meaning="美联储认为通胀仍偏高。")
        editor.rate_checks(q, a)
        self.assertRaises(
            ValueError,
            editor.rate_checks,
            q,
            dict(a, title="特朗普呼吁降息，美联储随后降息"),
        )

    def test_explicit_relations(self):
        for en, good, bad in [
            ("4 from each side", "双方各送4人", "双方各送8人"),
            ("Both parties are considering", "双方正在考虑", "双方已同意"),
            ("We can't do that, never.", "我们不能这么做。", "我们可以这么做。"),
            ("If they force a shutdown", "政府一旦停摆", "政府已经停摆"),
            ("90% of voters, 52% of whom", "90%的选民，其中52%", "52%的选民，其中90%"),
        ]:
            editor.local_relations(en, good)
            self.assertRaises(ValueError, editor.local_relations, en, bad)
        editor.check_paragraphs("It took over 2 years.", "这项工作耗时超过2年。")
        editor.check_paragraphs("It took 2 years.", "这项工作\n用了2年。")


class EditorialPairs(unittest.TestCase):
    def test_time_distance_translation(self):
        for en, zh in [
            ("over 2 years", "超过2年"),
            ("May 5th", "5月5日"),
            ("5 kilometers", "5千米"),
        ]:
            editor.check_paragraphs(en, zh)
        for en, zh in [
            ("over 2 years", "超过3年"),
            ("May 5th", "5月6日"),
            ("5 kilometers", "7千米"),
        ]:
            with self.assertRaises(ValueError):
                editor.check_paragraphs(en, zh)

    def test_relative_dates_in_context(self):
        for prefix in ("只隔", "相隔了", "相差"):
            self.check("Report", prefix + "33秒", ["The first report"])
            with self.assertRaises(ValueError):
                self.check("Report", prefix + "33天", ["The first report"])

    def test_directional_pairs(self):
        for raw, yes, no in [
            ("Stock Market fell 1500 points", "股市下跌1,500点", "股市上涨1,500点"),
            ("Stock Market gained 200 points", "股市涨200点", "股市跌200点"),
            (
                "Iran can never have a nuclear weapon.",
                "绝不能让伊朗拥有核武器",
                "可以让伊朗拥有核武器",
            ),
        ]:
            self.check(raw, yes)
            with self.assertRaises(ValueError):
                self.check(raw, no)
            with self.assertRaises(ValueError):
                self.check(raw, yes, translation=no)

    def test_different_signatories(self):
        raw = "The Accord was signed in September. I agreed to allow two companies to sign."
        self.check(raw, "9月那批企业已经签了字。这两家才获准签约。")
        with self.assertRaises(ValueError):
            self.check(raw, "两家公司已经签字。")

    def test_nonmoney_and_bounds(self):
        editor.check_paragraphs("3 million voters", "300万名选民")
        editor.check_paragraphs("More than $81 million", "超过8,100万美元")
        with self.assertRaises(ValueError):
            editor.check_paragraphs("3 million voters", "3万名选民")

    def test_idiomatic_could(self):
        editor.check_paragraphs("We did everything we could.", "我们已经尽力了。")
        with self.assertRaises(ValueError):
            editor.check_paragraphs("He could win.", "他已经赢了。")

    def test_calendar_dates(self):
        editor.check_paragraphs("December 31st to January 2nd", "12月31日至1月2日")
        with self.assertRaises(ValueError):
            editor.check_paragraphs("December 31st", "11月31日")

    def check(self, raw, text, quotes=(), translation="原文译文"):
        return editor.factual_links(
            post(1, raw),
            dict(ANALYSIS, meaning=text, translation=translation),
            [(q, dict(date="2024-05-03T07:59:27.000Z")) for q in quotes],
        )

    def test_stock_points(self):
        self.check("Stock Market fell 1500 points", "股市上午9点跌了1,500点。")
        with self.assertRaises(ValueError):
            self.check("Stock Market fell 1500 points", "股市跌了9,900点。")

    def test_appeal_judgment(self):
        raw = "Court agrees to hear appeal"
        self.check(raw, "尚未改判", translation="同意审理")
        with self.assertRaises(ValueError):
            self.check(raw, "驳回上诉", translation="同意审理")

    def test_district_pairs(self):
        quotes = [
            "Firment, who is running in the 5th Congressional District",
            "Miguez, who is running in the 6th Congressional District",
        ]
        self.check("Congratulations!", "Firment在第五选区，Miguez在第六选区", quotes)
        for wrong in [
            "Firment在第六选区，Miguez在第五选区",
            "Miguez在第六选区，Firment在第六选区",
            "Firment和Miguez分别在第五选区和第六选区",
        ]:
            with self.assertRaises(ValueError):
                self.check("Congratulations!", wrong, quotes)

    def test_time_unit(self):
        self.check("a", "33秒前", ["the first"])
        with self.assertRaises(ValueError):
            self.check("a", "33天前", ["the first"])

    def test_signing_stage(self):
        with self.assertRaises(ValueError):
            self.check("I agreed to allow them to sign", "他们已经签约")

    def test_short_post(self):
        with self.assertRaises(ValueError):
            self.check("Winter Gala!", "他没提今天天气。")

    def test_limited_inflation_quote(self):
        q = "Inflation remains elevated."
        a = dict(ANALYSIS, meaning="美联储说通胀仍偏高。")
        editor.rate_checks(q, a)
        with self.assertRaises(ValueError):
            editor.rate_checks(q, dict(a, meaning=a["meaning"] + "美联储降息。"))


class Semantics(unittest.TestCase):
    def test_currency_aliases(self):
        for x in [
            "$81 million",
            "USD 81 million",
            "81 Million Dollars",
            "US$81 million",
            "81,000,000 USD",
        ]:
            editor.check_paragraphs(x, "8,100万美元")
            for y in ["81美元", "8100万", "810万美元"]:
                with self.assertRaises(ValueError):
                    editor.check_paragraphs(x, y)
        editor.check_paragraphs("$2.5 billion", "25亿美元")
        with self.assertRaises(ValueError):
            editor.check_paragraphs("over $2.5 billion", "25亿美元")

    def test_modality_and_condition(self):
        editor.check_paragraphs("If it passes, we sign.", "通过就签字。")
        editor.check_paragraphs("May 12", "5月12日".replace("5月", "五月"))
        for zh in ["备忘录证实他已经参加。", "备忘录暗示并证实他参加过。"]:
            with self.assertRaises(ValueError):
                editor.check_paragraphs("Memo Suggests He Joined", zh)
        editor.check_paragraphs("Memo Suggests He Joined", "备忘录暗示他可能参加过。")

    def test_decision_reason(self):
        q = "The Committee decided to raise the target range for the federal funds rate by 1/4 percentage point to 4 to 4-1/4 percent."
        full = q + " Inflation remains elevated. Return to the 2 percent goal."
        a = dict(
            ANALYSIS,
            meaning="通胀依然偏高。为让通胀回到2%的目标，美联储加息0.25个百分点，利率区间为4%至4.25%。",
        )
        editor.rate_checks(full, a)
        for x, y in [
            (full, dict(a, meaning=a["meaning"].replace("2%", "8%"))),
            (q, a),
            (full, dict(a, meaning=a["meaning"].replace("加息", "降息"))),
        ]:
            with self.assertRaises(ValueError):
                editor.rate_checks(x, y, full)

    def test_exchange_denominator(self):
        raw = "2,004 prisoners of war have been returned home, with another 1,400 to follow."
        refs = ["3,404 prisoners will be allowed to return home."]
        a = dict(ANALYSIS, meaning="已接近六成。")
        editor.check_claims(raw, refs, a)
        for y in [
            "已全部完成",
            "其中已回家3,404人",
            "已完成八成",
            "已完成98%",
            "1,400人已回家",
        ]:
            with self.assertRaises(ValueError):
                editor.check_claims(raw, refs, dict(a, meaning=y))
