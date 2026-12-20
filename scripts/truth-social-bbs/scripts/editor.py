"""Supply dated materials to both editors, verify citations and compile legacy BBS fields."""

from collections import Counter
from decimal import Decimal
from fractions import Fraction
from datetime import timedelta, timezone
from pathlib import Path
import json, re, hashlib
from truth_fetch import (
    as_time,
    timestamp,
    PROFILE,
    spaces,
    URL,
    truth_identity,
    consistent_credit,
    check_time,
)
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from sources import FEEDS, enabled, FED_VERSION
import research

PROMPT = (Path(__file__).resolve().parents[1] / "references/editor.md").read_text(
    encoding="utf-8"
)
CHECK = (Path(__file__).resolve().parents[1] / "references/check.md").read_text(
    encoding="utf8"
)
BJ = timezone(timedelta(hours=8))


def local(s):
    return as_time(s).astimezone(BJ).strftime("%Y-%m-%d %H:%M")


def features(text):
    text = re.sub(URL, "", text, flags=re.I)
    topics = set()
    for label, pattern in [
        ("rates", r"\b(fed|fomc|federal reserve|interest rates?)\b"),
        ("inflation", r"\binflation\b"),
        (
            "exchange",
            r"\b(prisoners? (?:exchange|of war)|exchange of prisoners|pows?)\b",
        ),
        ("ballroom", r"\bballroom\b"),
        ("memo", r"\bcrossfire hurricane\b"),
        ("nuclear", r"\bnuclear\b"),
        ("g20", r"\bg[- ]?20\b"),
        ("election integrity", r"\belection (?:interference|fraud|integrity)\b"),
        ("sanctions", r"\b(?:sanctions?|embargo)\b"),
        ("immigration", r"\b(?:immigration|asylum|deportations?|border security)\b"),
        ("tariffs", r"\btariffs?\b"),
        ("ceasefire", r"\bcease[- ]?fire\b"),
    ]:
        if re.search(pattern, text, re.I):
            topics.add(label)
    words = {s.lower() for s in re.findall(r"\b[A-Z][a-zA-Z]{3,}\b", text)} - set(
        "donald trump president white house america american people thank very with today great united states they there this that your from their have will country federal reserve more what many those make wonderful congratulations good love world market everyone tomorrow government court supreme case first again honor fantastic members congress administration public force americans super".split()
    )
    # Avoid a closed topic dictionary. Let a new capitalized name, a distinctive
    # acronym, or a shared pair of content terms nominate a candidate.
    generic = set(
        (
            "about absolutely accord across administration after afternoon again agreement already "
            "always amazing america american among april attention august battle beautiful "
            "because before behalf being believe better biggest billion board breaking "
            "cannot century change chief children closely colleagues coming common companies "
            "company congratulations congress congressional congressman could countries country december deliver "
            "democratic doing donald dream during economy election europe ever every "
            "everybody everything family february federal final first florida following former "
            "freedom future general giving going great greatest group happen happy "
            "helping highest highly historic history honor house hundred immediately impact "
            "important including incredible industry interest international january july june just "
            "keep leader leaders leave lives major making many march market "
            "matter members military million millions money month morning most much "
            "national needs never news next nobody nothing november number numbers "
            "october office official only order other others party paying people "
            "place please point power powerful president price priority private prosperity "
            "protect protecting public record remain represent republican result return right "
            "rights sadly safety second secretary senate senator september serve service "
            "serving should signing since some speaking standing start state statement "
            "still strong strongly success successful superb support supporters taken taking "
            "talent thank thanks their there these thing those through today "
            "together tonight tremendous troops truth under united want washington where "
            "while wishes wonderful working world years dollars dollar trillion million billion vicious attack "
        ).split()
    )
    named = {w for w in words if w not in generic and len(w) >= 5}
    generic.update(
        "obama democrats republican republicans john would should could their these those society times america nobody absolutely states every wanted perhaps".split()
    )
    named -= generic
    named.update(
        x.lower()
        for x in re.findall(r"\b[A-Z]{2,6}\b", text)
        if x.lower() not in generic
        and x
        not in {
            "USA",
            "THE",
            "RT",
            "DJT",
            "WE",
            "FOR",
            "NOT",
            "ALL",
            "YOU",
            "GOD",
            "THAT",
            "OUR",
            "AND",
            "WITH",
            "BUT",
            "VERY",
            "THIS",
            "ONLY",
            "THEY",
            "ITS",
            "LET",
            "CAN",
            "HAS",
            "NOW",
            "HAVE",
            "OUT",
            "US",
            "MY",
            "ON",
            "TO",
            "BE",
            "OF",
            "IN",
            "IT",
            "AT",
        }
    )
    tokens = re.findall(r"\b[a-zA-Z]{5,}\b", text.lower())
    terms = {
        w
        for w in tokens
        if w not in generic
        and w
        not in {
            "would",
            "should",
            "their",
            "which",
            "there",
            "between",
            "these",
            "trump",
            "donald",
            "could",
            "being",
            "while",
            "where",
            "under",
            "about",
            "those",
            "having",
            "other",
            "without",
            "because",
            "people",
            "against",
            "cannot",
        }
    }
    phrases = {(x, y) for x, y in zip(tokens, tokens[1:]) if x in terms and y in terms}
    return topics, words - generic, named, terms, phrases


def relevance(a, b):
    common = a[0] & b[0]
    names = a[1] & b[1]
    phrases = a[4] & b[4]
    if "exchange" in a[0] and ("exchange" not in common or not names):
        return 0
    linked = common & {
        "rates",
        "inflation",
        "exchange",
        "g20",
        "ballroom",
        "memo",
        "tariffs",
        "election integrity",
        "ceasefire",
    }
    distinctive = a[2] & b[2]
    familiar = len(a[3] & b[3]) >= 2
    if not (
        linked
        or (common and names)
        or (
            distinctive
            and (familiar or any(len(w) <= 4 or len(w) >= 6 for w in distinctive))
        )
        or len(names) >= 2
        or phrases
    ):
        return 0
    return (
        5 * len(distinctive)
        + 10 * len(common)
        + 5 * len(phrases)
        + 3 * len(names)
        + len(a[3] & b[3])
    )


def sanitize_reference(db, p):
    p = p.copy()

    def drop():
        p.pop("reference_url", None)
        p.pop("reference_text", None)
        return p

    if not p.get("reference_url"):
        return drop()
    try:
        identity = truth_identity(p["reference_url"])
        if not identity:
            return drop()
        name, pk = identity
        if not consistent_credit(
            p.get("content", ""), identity
        ) or not consistent_credit(p.get("reference_text") or "", identity):
            return drop()
        if pk == p["id"] and name.lower() == "realdonaldtrump":
            return drop()
        if db is None or name.lower() != "realdonaldtrump":
            return p
        if db.execute("SELECT 1 FROM missing WHERE id=?", (pk,)).fetchone():
            return drop()
        hit = db.execute("SELECT body FROM posts WHERE id=?", (pk,)).fetchone()
        if not hit:
            return p
        other = json.loads(hit[0])
        if (
            other.get("removed")
            or other["url"] != PROFILE + pk
            or as_time(other["created_at"]) >= as_time(p["created_at"])
            or (
                other.get("edited_seen")
                and as_time(other["edited_seen"]) >= as_time(p["created_at"])
            )
            or (
                p.get("reference_text")
                and spaces(other["content"]).strip()
                != spaces(p["reference_text"]).strip()
            )
        ):
            return drop()
        return p
    except (ValueError, KeyError, TypeError, AttributeError):
        return drop()


def gather(db, p):
    def canonical(t):
        return " ".join(
            re.sub(r"^RT:?\s+@realDonaldTrump\s+", "", t, flags=re.I).split()
        )

    if db is None:
        return []
    p = sanitize_reference(db, p)
    check_time(p["id"], p["created_at"])
    at = as_time(p["created_at"])
    low = at - timedelta(days=30)
    target = features(p["content"])
    hits = []
    for row in db.execute(
        "SELECT body FROM posts WHERE NOT EXISTS (SELECT 1 FROM missing WHERE id=posts.id) AND created_at>=? AND created_at<? ORDER BY created_at DESC,id DESC LIMIT 2000",
        (timestamp(low), timestamp(at)),
    ):
        try:
            h = json.loads(row[0])
            check_time(h["id"], h["created_at"])
            text = h["content"]
            url = h["url"]
            if (
                (h.get("edited_seen") and as_time(h["edited_seen"]) >= at)
                or h["id"] == p["id"]
                or h.get("removed")
                or (
                    h["post_type"] == "repost"
                    and not re.match(r"^RT:?\s+@realDonaldTrump\s", text, re.I)
                )
                or not text
                or url != PROFILE + h["id"]
                or not low <= as_time(h["created_at"]) < at
            ):
                continue
            direct = url == p.get("reference_url")
            score = 1000 if direct else relevance(target, features(text))
            repeat = canonical(text) == canonical(p["content"])
            if repeat:
                score = max(900, score)
            if score and (p["post_type"] != "repost" or direct or repeat):
                hits.append(
                    (
                        score,
                        dict(
                            origin=(
                                "特朗普此前自转"
                                if h["post_type"] == "repost"
                                else "特朗普旧帖"
                            ),
                            date=h["created_at"],
                            url=url,
                            title=" ".join(text.split())[:58]
                            + ("…" if len(text) > 58 else ""),
                            text=text[:4500],
                            **(
                                {"recovered_at": h["recovered_at"]}
                                if h.get("recovered_at")
                                else {}
                            ),
                        ),
                    )
                )
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    # One repost and its original are one underlying source. Prefer the closest
    # matching version, and leave room for another angle or an earlier promise.
    result = []
    seen = set()
    for score, h in sorted(hits, key=lambda pair: -pair[0]):
        identity = canonical(h["text"])
        if identity in seen:
            continue
        seen.add(identity)
        result.append(h)
        if len(result) == 3:
            break
    # RSS entries are local snapshots. Targeted searches may be used only for
    # the exact topics and UTC day that produced them, not as a global feed.
    allowed = enabled()
    external = list(research.cached(db, p))
    for (raw,) in db.execute(
        "SELECT item FROM releases WHERE feed IN ('fed','un','pbs') AND date>=? AND date<? ORDER BY date DESC,url LIMIT 300",
        (timestamp(low), timestamp(at)),
    ):
        try:
            d = json.loads(raw)
            if d["feed"] in ("fed", "un", "pbs"):
                external.append(d)
        except (ValueError, KeyError, TypeError):
            continue
    ranked = []
    for d in external:
        try:
            feed = d["feed"]
            if (
                feed not in allowed
                or (
                    feed == "fed"
                    and (
                        d.get("extractor") != FED_VERSION
                        or d.get("release_time") != d["date"]
                    )
                )
                or not re.fullmatch(FEEDS[feed][2], d["url"])
                or d["origin"] != FEEDS[feed][0]
                or (
                    feed in ("un", "pbs")
                    and (not d.get("observed_at") or as_time(d["observed_at"]) >= at)
                )
                or (d.get("edited_seen") and as_time(d["edited_seen"]) >= at)
                or not research.eligible(d, low, at)
            ):
                continue
            candidate = features(d["title"] + " " + d["text"])
            # A shared country/leader alone is not an event. Require a topic
            # match or a second distinct term for external background.
            shared = (target[2] & candidate[2]) | (target[3] & candidate[3])
            if not (target[0] & candidate[0]) and len(shared) < 2:
                continue
            score = relevance(target, candidate)
            if score:
                ranked.append((score, d))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    # Prefer close matches and recent reports. Don't fill the whole panel
    # with variants of the same story from a single outlet.
    ranked.sort(key=lambda pair: (pair[0], pair[1]["date"]), reverse=True)
    outlets = set()
    for distinct in (True, False):
        for score, item in ranked:
            if len(result) >= 5:
                break
            identity = canonical(item["text"])
            if identity in seen or (distinct and item["feed"] in outlets):
                continue
            outlets.add(item["feed"])
            seen.add(identity)
            result.append(item)
    for d in result:
        # Observation time is local provenance, not part of the source's identity.
        identity = {
            k: v
            for k, v in d.items()
            if k not in ("observed_at", "edited_seen", "extractor", "recovered_at")
        }
        d["key"] = hashlib.sha256(
            json.dumps(identity, sort_keys=True).encode()
        ).hexdigest()[:16]
        if d.get("feed") != "register":
            d["beijing"] = local(d["date"])
        d["limited"] = len(d["text"]) >= (2500 if d.get("feed") else 4500)
    return result


def reading_notes(p, materials):
    # Prompts receive the very same questions, never a computed verdict.
    text = re.sub(URL, "", p["content"])
    notes = []
    for pattern, question in [
        (r"^RT:?\s+@", "谁写的这句话？有没有额外的评语？"),
        (
            r"\b(?:if|may|consider\w*|suggest\w*|reportedly|could)\b",
            "把可能和已经发生的事分开。",
        ),
        (
            r"\b(?:not|oppose|support|never|\w+n['’]t|cannot)\b",
            "逐句对照谁赞成什么、反对什么。",
        ),
        (r"\d", "每个数、上下限、单位、日期都跟原来的对象放在一起。"),
        (
            r"\b(?:last night|yesterday|tomorrow|Friday|today)\b",
            "跨时区的相对日期有歧义时沿用原话。",
        ),
    ]:
        if re.search(pattern, text, re.I):
            notes.append(question)
    if re.search(
        r"(?i)\b(?:today|yesterday|tomorrow|last night|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        text,
    ):
        try:
            local_time = as_time(p["created_at"]).astimezone(
                ZoneInfo("America/New_York")
            )
            notes.append(
                "同一发帖时刻换算成美国东部时间为"
                + local_time.strftime("%Y-%m-%d %H:%M")
                + "。这不代表发帖地点。算日期请写明时区，拿不准就保留原话。"
            )
        except ZoneInfoNotFoundError:
            pass
    if re.search(
        r"(?i)\b(?:endorse|election|vote|incumbent|nominee|senate|replacement|appointed|ambassador|governor)\b",
        text,
    ):
        notes.append(
            "人名和职位、选区、投票日、上任日逐个核对。若有票数和比例，可用同一组数字复算。"
        )
    if re.search(
        r"(?i)\b(?:repost|quote|appeal|probe|report|memo|investigation|suggests)\b",
        text,
    ) or re.search(r":\s*https?://", p["content"]):
        notes.append(
            "先让读者看懂陌生的人名或案名。标题的话归给标题，链接路径不提供事件日期。"
        )
    if re.search(
        r"(?i)\b(?:inflation|loans?|federal reserve|interest rate|GDP|prices?)\b", text
    ):
        notes.append(
            "物价水平和上涨速度有何区别？谁在估算，谁在做决定？不要把让步假设读成已经改口。"
        )
    if re.search(
        r"(?i)\b(?:agreed|truce|ceasefire|prisoners|aid|withdraw|negotiations?)\b", text
    ):
        notes.append("分开看每一方的意向、承诺和实际进展。旧数字和新数字能直接相减吗？")
    for term, note in [
        (
            r"\b(?:tonight|last night|today|yesterday|tomorrow)\b",
            "原话的昨天、今天、明天先按原意译，解读换算时指出当地日期。",
        ),
        (
            r"\b(?:including|includes?|except|excluding|of whom|at least|at most)\b",
            "反过来问一次，谁算在总数里？哪一群人是分母？",
        ),
        (
            r"\b(?:rather than|even if|would have|would rather)\b",
            "按每个人的口气还原愿望、假设和实际情况，三者不要混写。",
        ),
    ]:
        if re.search(term, text, re.I):
            notes.append(note)
    for i, paragraph in enumerate(re.split(r"\n\s*\n", text), 1):
        # Short spans put high-risk parts of a long paragraph in view for both readers.
        spans = []
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
            for hit in re.finditer(
                r"\b(?:at least|at most|even if|oppose[sd]?|no tax on|foreign aid|assistance to|will be starting|replacement|will be leaving|would have|reportedly)\b|\d[\d,]* to \d|\d+%",
                sentence,
                re.I,
            ):
                snippet = sentence[max(0, hit.start() - 32) : hit.end() + 65].strip()
                if not spans or snippet not in spans[-1]:
                    spans.append(snippet)
        if spans:
            notes.append(
                "第"
                + str(i)
                + "段请把下面几处放回原句，逐项配对动作、对象与时间。"
                + " / ".join(spans[:5])
            )
    if re.search(
        r"\b(?:elections?|ballots?|investigation|intelligence|report|memo)\b",
        text,
        re.I,
    ):
        notes.append(
            "报告是递交、公开还是完成核查？谁提出了指控，谁给出了结论？别把两者写成同一件事。"
        )
    if re.search(
        r"\b(?:tariffs?|sanctions?|trade|executive orders?|imports?)\b", text, re.I
    ):
        notes.append(
            "哪类商品、哪一方受影响？对照上次的范围和日期，分清宣布、刊登和实际执行。"
        )
    if materials:
        notes.append(
            "哪条材料能解释他现在为何重提此事？对照同一事件最近的进展和各方说法，不能凭时间相近推断动机。"
        )
    for feed, note in [
        (
            "register",
            "美国联邦公报的 date 只有刊登日，不是生效日。不要换算为北京时间或小时差。",
        ),
        ("uk", "英国政府的新闻稿只代表发布方的说法，不能代替另一方确认。"),
        ("pbs", "PBS 是媒体报道。先核对报道引述的是谁，不把报道当成正式决定。"),
    ]:
        if any(m.get("feed") == feed for m in materials):
            notes.append(note)
    return notes


def task_for(db, p):
    p = sanitize_reference(db, p)
    candidates = gather(db, p)
    return dict(
        stage="write",
        instructions=PROMPT,
        post={
            k: v
            for k, v in p.items()
            if k
            in (
                "id",
                "content",
                "post_type",
                "url",
                "created_at",
                "reference_url",
                "reference_text",
            )
        },
        beijing=local(p["created_at"]),
        evidence=candidates,
        reading_notes=reading_notes(p, candidates),
    )


def numbers(s):
    # Keep units attached. Decimal avoids binary rounding when comparing USD amounts.
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", re.sub(URL, "", s))
    units = {
        "thousand": 3,
        "千": 3,
        "million": 6,
        "billion": 9,
        "trillion": 12,
        "万": 4,
        "亿": 8,
        "万亿": 12,
        "百万": 6,
        "十亿": 9,
    }

    currency = re.compile(
        r"(?:(?P<prefix>US\$|\$|\bUSD\b)\s*)?(?P<value>\d+(?:\.\d+)?)\s*(?P<scale>thousand|million|billion|trillion|万亿|百万|十亿|万|亿|千(?!米|克|瓦|赫|升|焦|伏|牛))?\s*(?P<suffix>(?:U\.S\.\s*)?dollars?\b|USD\b|美元)?",
        re.I,
    )

    def amount(m):
        is_usd = bool(m["prefix"] or m["suffix"])
        if not is_usd and not m["scale"]:
            return m[0]
        n = Decimal(m["value"]) * 10 ** units.get((m["scale"] or "").lower(), 0)
        return " " + format(n.normalize(), "f") + ("USD " if is_usd else " ")

    s = currency.sub(amount, s)
    s = re.sub(r"(?<=\d)\s*(?:percent\b|％)", "%", s, flags=re.I)
    return Counter(re.findall(r"\d+(?:\.\d+)?(?:%|USD)?", s))


def modality(en, zh):
    en = re.sub(
        r"\b(?:everything|all|as (?:much|many|fast|soon) as) (?:we|I|they|he|she|you) could(?=[.!?,;:]|$)",
        "",
        en,
        flags=re.I,
    )
    # A hall that could fit hundreds describes capacity, not speculation.
    en = (
        re.sub(
            r"\bcould (?:have )?(?:handled?|held|hold|fit|accommodate[d]?|seat(?:ed)?)\b",
            "",
            en,
            flags=re.I,
        )
        if re.search("能容纳|能接待|能招待|坐得下|容得下", zh)
        else en
    )
    # A month, a wish and an inference have different meanings of 'may'.
    en = re.sub(
        r"\bMay\s+\d{1,2}(?:st|nd|rd|th)?\b|\b(?:in|of|by|last|next) May\b",
        "",
        en,
        flags=re.I,
    )
    if re.search(
        r"\b(?:suggests?|may|might|could|allegedly|reportedly|appears? to)\b", en, re.I
    ):
        if not re.search(
            r"居然能|竟然能|还能够|或许|或曾|或将|或有|可能|也许|暗示|似乎|可以|建议|祝|愿|请|或是|或会|据称|据报道|据说|有望|未必|能否|能不能|本可|或已|怎么可能",
            zh,
        ):
            raise ValueError("uncertainty")
        if re.search(r"\bsuggests?\b", en, re.I) and re.search(
            "证实|坐实|确认了|已证明|已确定|确实参加", zh
        ):
            raise ValueError("unsupported certainty")
    duration = (
        r"\bover\s+(\d+)\s+(seconds?|minutes?|hours?|days?|weeks?|months?|years?)\b"
    )
    # "Over" can mean during, spread across, or more than. Only flag
    # hard conflicts. The independent reader gets the entire sentence.
    for n, unit in (
        re.findall(duration, en, re.I)
        if re.search(r"\b(?:spread|distributed|paid|payable) over\b", en, re.I)
        else []
    ):
        if re.search(
            r"(?:用了|历时|花了|持续了|耗时)(?:超过|逾)"
            + n
            + r"(?:年|个?月|周|天|分钟|小时|秒)",
            zh,
        ):
            raise ValueError("duration or bound: check context")
    en = re.sub(duration, "", en, flags=re.I)
    if re.search(
        r"\b(?:over|more than)\s+(?:USD\s*|\$)?\d", en, re.I
    ) and not re.search("逾|多|超过|超出|高于|不止|以上", zh):
        raise ValueError("lost lower bound")


def align_stance(en, zh):
    # Only pair explicit, adjacent objects. With extra speakers or ellipsis,
    # leave ambiguous matches to the second reader instead of flattening a paragraph.
    actions = r"\b(?:(?:do(?:es)? not|don\x27t|doesn\x27t|never|cannot|can\x27t)\s+)?(?:support|back|oppose|favor|oppose[sd]|supports|favors)\b"
    votes = list(re.finditer(actions, en.replace("’", "'"), re.I))
    paired = 0
    # Pair stated views with their speakers, including elliptical replies ('I do not').
    if re.search(r"\b(?:governor|senator|president|mayor|minister)\b", en, re.I):
        for person, who in [
            (r"I", "我(?!们)"),
            (r"we", "我们"),
            (r"(?:the )?governor", "州长"),
            (r"(?:the )?senator", "参议员"),
            (r"(?:the )?president", "总统"),
            (r"(?:the )?mayor", "市长"),
        ]:
            pattern = (
                r"\b"
                + person
                + r"\s+((?:(?:do(?:es)? not|don\x27t|doesn\x27t|never)\s+)?(?:support|favor|back|oppose)s?|do(?:es)? not|don\x27t|doesn\x27t)\b"
            )
            attitudes = re.findall(pattern, en.replace("’", "'"), re.I)
            translated = re.findall(
                who
                + r"(?:却|则|也|并|明确|坚决|非常|就|是|都|本人)*((?:不|没|未)?(?:支持|赞成|反对|赞同|同意))",
                zh,
            )
            if len(attitudes) == len(translated) == 1:
                paired += 1
                negative = ("oppos" in attitudes[0].lower()) != bool(
                    re.match("do|never", attitudes[0], re.I)
                )
                if negative != (
                    (translated[0].startswith(("不", "没", "未")))
                    != ("反对" in translated[0])
                ):
                    raise ValueError("speaker stance")
    if paired >= 2 and len(votes) == 1:
        return
    for subject, entity in [
        (r"tariffs?", "关税"),
        (r"sanctions?", "制裁"),
        (r"cease[- ]?fire", "停火"),
        (r"tax cuts?", "减税"),
        (r"withdrawal", "撤军"),
        (r"interest rate cuts?", "降息"),
    ]:
        english = []
        chinese = []
        for vote in votes:
            obj = en[vote.end() :]
            if re.match(
                r"\s+(?:[\w%.-]+\s+){0,5}" + subject + r"\b", obj, re.I
            ) and not re.search(actions, re.split(subject, obj, flags=re.I)[0], re.I):
                verb = vote[0].lower()
                english.append(
                    ("oppos" in verb) != bool(re.match(r"do|never|can", verb))
                )
        if not english:
            continue
        for part in re.split(r"[。；，？！、\n]|但是|但|却|而|并且|同时|(?<=税)也", zh):
            if entity not in part:
                continue
            v = re.search(
                r"(不反对|不(?:再|会|能|太|大|予|愿)?(?:支持|赞成|同意|赞同)|反对|拒绝|支持|赞成|赞同|同意)",
                part,
            )
            if v:
                chinese.append(v[0] != "不反对" and v[0].startswith(("不", "反", "拒")))
        if (
            chinese
            and len(chinese) == len(english)
            and Counter(english) != Counter(chinese)
        ):
            raise ValueError("stance: " + entity)
    if (
        len(votes) == 1
        and re.search(r"\b(?:do not|don't|never|cannot|can't) support\b", en, re.I)
        and re.search(r"(?:我们|我)(?:非常|坚决|明确|也)?(?:支持|赞成|赞同)", zh)
    ):
        raise ValueError("reversed support")


def check_dates(en, zh):
    # Check the date as a unit. Handle shared months and Chinese month names.
    pattern = r"(\d{1,2})月(\d{1,2})[日号]?"

    def normalized(s):
        s = re.sub(URL, "", s)
        s = re.sub(
            pattern + r"(至|到|—|－|-)(\d{1,2})[日号](?!月)", r"\1月\2日\3\1月\4日", s
        )
        return [(int(m), int(d)) for m, d in re.findall(pattern, s)]

    dates = normalized(en)
    if not dates:
        return
    if Counter(dates) != Counter(normalized(zh)):
        raise ValueError("month and day")

    # The year may follow an English date and precede its translation.
    dated = re.findall(pattern + r",?\s+([12]\d{3})\b", en)
    if dated:
        localized = re.findall(r"([12]\d{3})年" + pattern, zh)
        if Counter((int(m), int(d), y) for m, d, y in dated) != Counter(
            (int(m), int(d), y) for y, m, d in localized
        ):
            raise ValueError("year and month")

    def spans(s):
        return [
            tuple(map(int, pair))
            for pair in re.findall(
                pattern + r"\s*(?:through|to|until|至|到|—|－|-)\s*" + pattern,
                s,
                flags=re.I,
            )
        ]

    if spans(en) and spans(zh) and Counter(spans(en)) != Counter(spans(zh)):
        raise ValueError("date interval")


def local_relations(raw, zh):
    """Only test explicit relations. Do not infer extra facts from the word list."""
    en = raw.replace("’", "'")
    if re.search(
        r"\b(?:we|i) (?:can(?:not|'t)|must not|should(?: not|n't)) do (?:it|this|that)\b",
        en,
        re.I,
    ):
        if re.search(
            r"(?:我们|我)(?:当然|完全|确实)?(?:能|可以|应该|能够)(?:这样|这么|那样|那么)做",
            zh,
        ):
            raise ValueError("reversed permission")
        if re.search(
            r"(?:^|[。！？；，：\n]|但是|可是|但|可)(?:我们|我)(?:就|也|更|都)?(?:应当|应该|要|得|必须|可以|能|应)(?:把)?(?:(?!不|别|没|无)[^，。；！？]){0,10}(?:撤|退出|收兵|放弃|罢手)",
            zh,
        ):
            raise ValueError("reversed withdrawal")
    if re.search(
        r"(?:being considered by both sides|both (?:parties|sides) (?:are )?(?:still )?considering)",
        en,
        re.I,
    ):
        if re.search(
            r"(?:双方|两国|两边|俄乌)(?:都|均)?(?:已(?:经)?|正式|一致)?(?:接受|点头|批准|决定|同意|答应|达成)",
            zh,
        ):
            raise ValueError("considering versus agreed")
    if re.search(r"\bif\b[^.!?]{0,90}\bshut\s*down\b", en, re.I) and re.search(
        r"(?:政府|美国)(?:现在|目前|已然)?(?:已(?:经)?|正式|正在|开始|陷入了)停摆", zh
    ):
        raise ValueError("conditional shutdown")
    for v in re.findall(
        r"([0-9][\d,]*)\s+(?:from |for )?each (?:country|side|nation|party)", en, re.I
    ):
        for count in re.findall(
            r"(?:每(?:一)?(?:方|国|边)|各(?:自)?|一方|每个国家)[^。；，？！\n\d]{0,8}([\d,]+)\s*(?:名|人|位)",
            zh,
        ):
            if int(count.replace(",", "")) != int(v.replace(",", "")):
                raise ValueError("per-side count")
    # Separate a whole population from a subset qualified by a relative clause.
    for whole, part in re.findall(
        r"(\d+(?:\.\d+)?)% of [^.!?%]{1,100}?,?\s+(\d+(?:\.\d+)?)% of (?:whom|which)",
        en,
        re.I,
    ):
        for pct in re.findall(
            r"(?:其中|当中|他们中|这些人中|这群人中)(?:有|约有|占|的)?\s*(\d+(?:\.\d+)?)%",
            zh,
        ):
            if pct == whole and whole != part and not re.search(r"其中包括", zh):
                raise ValueError("subset percentage")
        if re.search(
            r"(?<![\d.])"
            + re.escape(part)
            + r"%.{0,45}?(?:当中|其中|他们中)(?:有|的)?\s*"
            + re.escape(whole)
            + r"%",
            zh,
        ):
            raise ValueError("switched percentages")
        if re.search(r"\bwelfare\b", en, re.I) and re.search(
            r"(?<![\d.])"
            + re.escape(whole)
            + r"%(?:的人|的人口)?(?:正|在|都|正在)?(?:领取|享受|靠).{0,20}福利",
            zh,
        ):
            raise ValueError("welfare subset")


def numeric_equivalence(en, zh):
    a, b = numbers(en), numbers(zh)
    if a == b:
        return True
    # A list may share its final percentage sign. Restrict expansion to
    # actual parallel numbers. Do not convert isolated counts to percentages.
    core = r"\d+(?:\.\d+)?"

    def expand(text):
        text = re.sub(r"(?<=\d)\s*(?:percent\b|％)", "%", text, flags=re.I)
        pair = (
            r"(?<![.\d$])("
            + core
            + r")(?=\s*(?:,\s*(?:(?:and|or)\s+)?|\s+(?:and|or|to)\s+|，|、|至|到|或|和)\s*(?:even\s+|甚至(?:是|达到)?)?"
            + core
            + r"\s*%)"
        )
        for _ in range(4):
            text = re.sub(pair, r"\1%", text, flags=re.I)
        return numbers(text)

    return expand(en) == expand(zh)


def check_pairs(en, zh):
    # Detect explicit contradictions in local number pairs and named objects.
    # The review step still checks the entire statement and every attribution.
    zh = zh.replace("％", "%")
    compact = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", zh)
    for pair in re.finditer(
        r"(?<![\d.])(\d[\d,]*)\s+(?:to|vs\.?|versus)\s+(\d[\d,]*)", en, re.I
    ):
        left, right = [x.replace(",", "") for x in pair.groups()]
        if left != right and re.search(
            r"(?<!\d)"
            + right
            + r"\s*(?:票)?\s*(?:比|对|:|：|到|至|–|—|-)\s*"
            + left
            + r"(?!\d)",
            compact,
        ):
            raise ValueError("双方数字顺序颠倒，请核对 " + pair[0])
    for match in re.finditer(
        r"\b(at least|no less than|at most|no more than|less than|more than|over)\s+(\d+(?:\.\d+)?)\s*(?:%|percent\b)",
        en,
        re.I,
    ):
        cue = {
            "at least": "至少|起码|不低于|不少于|最少|不下",
            "no less than": "不少于|至少|不低于",
            "at most": "至多|最多|最高|不超过",
            "no more than": "至多|最多|不超过",
            "less than": "少于|低于|不到|不足",
            "more than": "超过|多于|高于|逾",
            "over": "超过|多于|高于|逾",
        }[match[1].lower()]
        suffix = (
            "以上"
            if match[1].lower() in ("at least", "no less than", "over", "more than")
            else "以下"
        )
        n = re.escape(match[2]) + r"\s*%"
        if not re.search(
            r"(?:"
            + cue
            + r")[^\d。；，、%]{0,7}"
            + n
            + r"|(?<![\d.])"
            + n
            + r"(?:及|或)?"
            + suffix,
            zh,
        ):
            raise ValueError("比例限定词与数值不符，请核对 " + match[0])
    body = (
        re.sub(r"^RT:?\s+@[\w.-]+\s+", "", en.strip(), flags=re.I).strip("!?. ").lower()
    )
    short = re.sub(r"^转发\s+@[\w.-]+[：:]", "", zh).strip(" !！。.?？“”")
    if body in [
        "good",
        "great",
        "excellent",
        "yes",
        "true",
        "correct",
        "bad",
        "terrible",
        "false",
        "no",
        "wrong",
        "not good",
    ]:
        positive = body in ["good", "great", "excellent", "yes", "true", "correct"]
        negative = bool(
            re.search(
                "不好|不对|错了|错误|不是|虚假|假的|糟|太差|不行|不赞成|不支持|反对|不棒|不怎么样|不正确|不属实|不认可|不是真的|^不$|^否$|^坏",
                short,
            )
        )
        if (
            positive
            and negative
            or not positive
            and not negative
            and re.fullmatch(
                "好|真好|很好|太好了|好极了|棒|对|正确|是|没错|对的|赞成|同意|真的",
                short,
            )
        ):
            raise ValueError("短帖褒贬或肯定、否定方向有误")
    for clause in re.split(r"[.!?;\n]", en):
        # Require the recipient to remain attached to an aid clause. Merely
        # mentioning the same place elsewhere does not count.
        for country, aliases in [
            ("Ukraine", "乌克兰|援乌|对乌|向乌|给乌"),
            ("Iran", "伊朗|援伊|对伊|向伊|给伊"),
            ("Israel", "以色列|援以|对以|向以"),
            ("Russia", "俄罗斯|俄方|援俄|对俄|向俄"),
            ("Taiwan", "台湾|台方|对台|援台"),
            ("Gaza", "加沙"),
            ("China", "中国|中方|对华|援华"),
            ("Canada", "加拿大"),
            ("Mexico", "墨西哥"),
        ]:
            if re.search(
                r"\b(?:aid|assistance)\s*,?\s*(?:including\s+)?(?:to|for)\s+"
                + country
                + r"\b",
                clause,
                re.I,
            ):
                parts = [
                    x
                    for x in re.split(r"[。？！；\n]", zh)
                    if re.search("援助|援款|援外|外援|军援|资助|援[乌台以俄伊华]", x)
                ]
                if not any(re.search(aliases, x) for x in parts):
                    raise ValueError("请核对受援对象 " + country)
        if re.search(
            r"\b(?:will (?:be starting|start)|take[s]? office|start[s]?)\b.{0,70}\bas (?:the )?(?:white house )?press secretary\b",
            clause,
            re.I,
        ):
            dates = [
                x
                for x in re.split(r"[。？！；\n]", zh)
                if re.search(r"\d+月\d+[日号]|元旦", x)
            ]
            if dates and not any(re.search("新闻秘书|发言人|新闻官", x) for x in dates):
                raise ValueError("上任日期对应的是新闻秘书一职，请核对人名和职位")
        for tax in re.finditer(
            r"\b(?:opposed to|opposes?|against|support[s]?|favor[s]?)\s+NO TAX ON\s+[^.!?;]{1,170}",
            clause,
            re.I,
        ):
            against = bool(re.match("oppos|against", tax[0], re.I))
            stance = None
            for part in re.split(r"[，,；。！]", zh):
                choice = re.findall(
                    r"不支持|不赞成|不反对|反对|支持|赞成|主张|赞同", part
                )
                if choice:
                    stance = choice[-1] in ("不支持", "不赞成", "反对")
                if not re.search("免税|免征|免收|免缴|不征税|免掉|免个税", part):
                    continue
                for key, word in [
                    ("tips", "小费"),
                    ("overtime", "加班"),
                    ("social security", "社保|社会保障"),
                ]:
                    if (
                        key in tax[0].lower()
                        and re.search(word, part)
                        and stance is not None
                        and stance != against
                    ):
                        raise ValueError("请核对免税立场和适用对象 " + key)


def pinpoint(line, tr, error):
    hints = [
        ("受援|援助|aid", "aid|assistance", "援助|援[乌伊]|外援"),
        (
            "上任|appointment",
            "will (?:be starting|start)|take office",
            "就任|上任|履新|接替",
        ),
        ("免税", "no tax on", "免税|免征"),
        ("比例|percent", r"\d+\s*%", "%|％"),
        ("顺序", r"\d+\s+to\s+\d+", r"\d+\s*比\s*\d+"),
        ("withdrawal|行动方向", "retreat|withdraw", "撤[军退回]"),
        ("considering", "considering", "考虑|同意"),
        ("uncertainty", r"may|might|could|suggests|reportedly", "或|能|要是|本来"),
        (
            "negation|permission",
            r"\b(?:not|never|cannot|can['’]t)\b",
            "不能|可以|不|没有",
        ),
    ]
    en, zh = "", ""
    for why, a, b in hints:
        if re.search(why, error):
            en, zh = a, b
            break
    if error == "translation numbers":
        from collections import Counter

        def minus(a, b):
            vals = lambda t: Counter(
                re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d{3})", "", t))
            )
            return "|".join(re.escape(k) for k in vals(a) - vals(b))

        en, zh = minus(line, tr), minus(tr, line)

    def crop(text, pat, size):
        text = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", text)
        match = re.search(pat, text, re.I) if pat else None
        start = max(0, min(len(text) - size, match.start() - size // 3)) if match else 0
        return (
            ("…" if start else "")
            + text[start : start + size]
            + ("…" if start + size < len(text) else "")
        )

    return crop(line, en, 92), crop(tr, zh, 68)


def check_paragraphs(original, translation):
    paragraphs = lambda x: re.split(r"\n\s*\n", x.strip())
    en, zh = paragraphs(original), paragraphs(translation)
    if len(en) != len(zh):
        raise ValueError(
            f"原文共{len(en)}段，译文有{len(zh)}段。原段之间留空行，段内换行只换一次。"
        )
    notes = []
    for i, (line, tr) in enumerate(zip(en, zh), 1):
        try:
            check_pairs(re.sub(URL, "", line), re.sub(URL, "", tr))
            check_paragraph(line, tr)
        except ValueError as exc:
            message = {
                "translation numbers": "数字、单位或币种不同",
                "negation": "核对否定词和它修饰的动作",
                "condition": "原文条件可能丢失",
                "uncertainty": "核对可能、传闻等限定",
                "aid polarity": "援助是否继续，核对肯定和否定",
                "translation short": "检查是否漏译",
                "successor appointment date": "上任者和接替者的时间混淆",
                "affirmative action": "行动方向与英文相反",
                "exception": "检查例外条件",
            }.get(str(exc), str(exc))
            a, b = pinpoint(line, tr, str(exc))
            notes.append(f"译文第{i}段，{message}。原文片段「{a}」 译文片段「{b}」")
    if notes:
        raise ValueError("\n".join(notes[:6]))


def scope_checks(en, zh):
    en = re.sub(URL, "", en).replace("’", "'")
    zh = re.sub(URL, "", zh)
    # A direction is never rescued by a similar word in another clause.
    rel = [
        (r"\btomorrow\b", "明天|明日|次日|第二天|翌日", "昨日|昨天|前天"),
        (r"\byesterday\b", "昨日|昨天|前一天|前一日", "明天|明日|后天"),
        (r"\blast night\b", "昨晚|昨天晚上|昨夜|前一晚", "明晚|明天晚上"),
    ]
    for term, right, wrong in rel:
        if (
            re.search(term, en, re.I)
            and re.search(wrong, zh)
            and not re.search(right, zh)
        ):
            raise ValueError("请核对相对日期 " + term.strip("\\b"))
    if re.search(
        r"\b(?:includes?|including)\s+(?:the |a |an )?(?:baby|child|children|infant)\b",
        en,
        re.I,
    ):
        if re.search(
            r"(?:不包括|不含|不计入|没(?:有)?算|排除|没(?:有)?包括|不算|未计入|未包括).{0,26}(?:孩子|婴儿|宝宝|儿童)|(?:孩子|婴儿|宝宝|儿童).{0,8}(?:不在内|没有计入|不算在内)",
            zh,
        ):
            raise ValueError("核对孩子是否计入人数")
    for m in re.finditer(
        r"\b(\d+(?:\.\d+)?)\s*%\s+(?:of .{1,30}? )?(?:do not|don't|never) want to\b",
        en,
        re.I,
    ):
        part = re.search(
            r"(?<!\d)" + re.escape(m[1]) + r"\s*[%％][^。；！\n]{0,40}", zh
        )
        if (
            part
            and re.search("想|愿意|希望|赞成|支持|乐意", part[0])
            and not re.search(
                "不|没|反对|拒绝|免去|停止|取消|避免|废除|终结|固定|别再|省掉|无需",
                part[0],
            )
        ):
            raise ValueError("愿望方向相反，请核对 " + m[0])
    if re.search(r"\bviolent crime and murders?\b", en, re.I):
        for part in re.split("[。！？\n]", zh):
            if re.search(
                "(?:犯罪水平|犯罪率|犯罪数量|犯罪总量).{0,24}最低", part
            ) and not re.search("上述|这些|这两|这类|这几|暴力|谋杀", part):
                raise ValueError("请核对统计范围，不能扩大到所有犯罪")
    clean = re.sub(r"\bPresident (?:DONALD J\. TRUMP|DJT)\s*$", "", en, flags=re.I)
    body = re.sub(
        r"(?:唐纳德[· ]?J[· ]?特朗普|特朗普|DJT)?总统\s*$", "", zh, flags=re.I
    )
    words = re.findall(r"[a-z]+(?:'[a-z]+)?", clean, re.I)
    if len(words) >= 10 and len(re.sub(r"[^\w]", "", body)) < len(words) * 0.72:
        raise ValueError("translation short")


def check_paragraph(line, tr):
    scope_checks(line, tr)
    # Normalize complete month/day pairs without inventing a number for a bare month.
    original_date, translated_date = line, tr
    for month, (name, alias) in enumerate(
        zip(
            "January February March April May June July August September October November December".split(),
            "一 二 三 四 五 六 七 八 九 十 十一 十二".split(),
        ),
        1,
    ):
        month_year = rf"\b{name}\s+((?:19|20)\d{{2}})\b"
        if re.search(month_year, line, re.I):
            for year in re.findall(month_year, line, re.I):
                if not re.search(year + rf"年(?:0?{month}|{alias})月", tr):
                    raise ValueError("请核对月份和年份 " + year)
            original_date = re.sub(
                month_year, rf"\1年{month}月", original_date, flags=re.I
            )
            translated_date = re.sub(
                rf"(\d{{4}}年)(?:0?{month}|{alias})月",
                rf"\g<1>{month}月",
                translated_date,
            )
        # Stand-alone calendar months can be translated with either numeral system.
        # Match only month contexts; May as a verb is not a calendar reference.
        standalone = rf"\b(?:in|since|by|from|of|this|last|next|through|during|before|after|until|for)\s+(?:early |late |mid-)?({name})\b(?!\s+\d)"
        if re.search(standalone, original_date, re.I):
            count = len(re.findall(standalone, original_date, re.I))
            translated_date, n = re.subn(
                rf"(?<![零一二三四五六七八九十\d])(?:0?{month}|{alias})月(?!\d)",
                f"{month}月",
                translated_date,
                count=count,
            )
            if n != count:
                raise ValueError("请核对月份 " + name)
            original_date = re.sub(standalone, f"{month}月", original_date, flags=re.I)
        pattern = rf"\b{name} (\d{{1,2}})(?:st|nd|rd|th)?\b"
        if re.search(pattern, line, re.I):
            original_date = re.sub(
                pattern, rf"{month}月\1日", original_date, flags=re.I
            )
            translated_date = re.sub(
                rf"(?<![一二三四五六七八九十]){alias}月(?=\d)",
                f"{month}月",
                translated_date,
            )
    if re.search(r"\d月\d", original_date):
        for which in ("en", "zh"):
            temp = original_date if which == "en" else translated_date
            temp = re.sub(
                r"(\d{1,2})月(\d{1,2})[日号]?\s*(through|to|until|至|到|—|－|-)\s*(\d{1,2})(?:st|nd|rd|th|[日号])?(?![\d月])",
                r"\1月\2日\3\1月\4日",
                temp,
                flags=re.I,
            )
            if which == "en":
                original_date = temp
            else:
                translated_date = temp
    check_dates(original_date, translated_date)
    if not numeric_equivalence(original_date, translated_date):
        raise ValueError("translation numbers")
    line = re.sub(URL, "", line).replace("’", "'")
    tr = re.sub(URL, "", tr)
    neg = r"\b(?:not|never|no|cannot|\w+n't|without|neither)\b"
    if re.search(neg, line, re.I) and not re.search(
        r"反对|不|否|无|未|没|从未|别|绝|毫|禁止|拒绝|再也|莫|非|免|缺|休想", tr
    ):
        raise ValueError("negation")
    if re.search(r"\b(?:if|unless)\b", line, re.I) and not re.search(
        r"如果|是否|除非|假如|要是|一旦|只要|若|否则|能否|有没有|的话|就|才|便|方可|能不能|会不会|有无",
        tr,
    ):
        raise ValueError("condition")
    if re.search(
        r"\b(?:not be in a position to|unable to|cannot|can't|will not|would not|could not)\b[^.?!]{0,60}(?:foreign |financial |military )?(?:aid|assistance)\b",
        line,
        re.I,
    ):
        aid = [
            part
            for part in re.split("[。？！；\n]", tr)
            if re.search("援助|援款|援外|外援|军援|资助|援[乌外]", part)
        ]
        # A denial about one recipient cannot excuse an affirmative claim
        # about another. Prefer the specific aid category where available.
        for category, words in [
            ("foreign", "对外援助|外援|援外"),
            ("military", "军援|军事援助"),
            ("financial", "财政援助|经济援助|资金援助"),
        ]:
            if re.search(r"\b" + category + r" (?:aid|assistance)\b", line, re.I):
                directed = [
                    part
                    for sentence in aid
                    for part in re.split("[，,]", sentence)
                    if re.search(words, part)
                ]
                if directed:
                    aid = directed
                break
        if not aid or not any(
            re.search(
                "没法|无法|不能|不能够|不会|不得|不再|无力|暂停|中止|终止|断绝|停止|中断|拿不出|没钱|没能力|难以|无从|不能继续|做不到|无钱|不可能|付不起|无权|给不了|没办法|无法再|不具备|不提供|不予|不打算|无能为力|没有能力",
                part,
            )
            for part in aid
        ):
            raise ValueError("aid polarity")
    if re.search(
        r"\b(?:we|I|they) do (?:retreat|withdraw)\b", line, re.I
    ) and re.search(r"(?:不|未|没|拒绝|无意|绝非|禁止)(?:会|曾|肯|再|要|能)?(?:撤退|撤军|后退|退缩|退却)", tr):
        raise ValueError("affirmative action")
    if re.search(
        r"\b(?:will be starting|take office|takes office|will start)\b.{0,80}\bas\b",
        line,
        re.I,
    ) and re.search(r"\breplacement\b", line, re.I):
        for part in re.split("[。！？；\n]", tr):
            if (
                re.search("接替|继任|接任|接班|接手|替代|后任", part)
                and re.search(r"\d+月\d+日|元旦", part)
                and not re.search("新闻秘书|分别", part)
            ):
                raise ValueError("successor appointment date")
    align_stance(line, tr)
    local_relations(line, tr)
    modality(line, tr)
    if re.search(r"\bunless\b", line, re.I) and not re.search(
        "除非|否则|只有|不然|才|不.*不", tr
    ):
        raise ValueError("exception")
    if len(line) > 160 and len(tr) < 0.15 * len(line):
        raise ValueError("translation short")


def rate_checks(quote, analysis, full=None):
    # Independent check against the cited English decision, not what the writer
    # thinks the release said. Unsupported forms are held for editorial review.
    action = re.search(
        r"\b(raise|lower|maintain|reduce) the target range for the federal funds rate (?:by ([\d./-]+) percentage points? )?(?:to|at) ([\d./-]+) to ([\d./-]+) percent",
        quote,
        re.I,
    )
    if not action:
        # A statement about the inflation level alone is a distinct claim.
        words = re.sub(
            r"特朗普(?:希望|主张|呼吁|要求|敦促)(?:美联储)?(?:尽快|立即|大幅)?(?:降息|加息|下调利率|上调利率)",
            "",
            analysis["title"] + "。" + analysis["meaning"],
        )
        if (
            re.fullmatch(
                r"Inflation (?:is|remains) (?:somewhat )?elevated\.?",
                quote.strip(),
                re.I,
            )
            and re.search("通胀.{0,6}偏高", analysis["meaning"])
            and not re.search(
                r"\d+%|利率|[升降加减]息|调高|上调|下调|目标|百分点|降至|提高|下降|维持|通胀.{0,3}偏低",
                words,
            )
        ):
            return
        raise ValueError("cite full rate decision")

    def value(v):
        return sum((Fraction(part) for part in v.split("-")), Fraction(0))

    direction, step, lo, hi = action.groups()
    directions = {
        "raise": r"上调|加息|调高|提高",
        "lower": r"下调|降息|调低|降低",
        "maintain": r"维持|保持|不变",
    }
    expected = "lower" if direction.lower() == "reduce" else direction.lower()
    text = analysis["meaning"]
    ranges = list(
        re.finditer(r"(\d+(?:\.\d+)?)%?\s*(?:至|到|[～—–\-~])\s*(\d+(?:\.\d+)?)%", text)
    )
    if not ranges or any(
        (value(r[1]), value(r[2])) != (value(lo), value(hi)) for r in ranges
    ):
        raise ValueError("rate range")
    clauses = [x for x in re.split(r"[。？！；\n]", text) if ranges[0][0] in x]
    if not clauses or not re.search(directions[expected], clauses[0]):
        raise ValueError("rate direction")
    for fragment in [analysis["title"]] + re.split(r"[。？！；\n]", text):
        if "美联储" in fragment or fragment in clauses:
            if any(
                k != expected and re.search(v, fragment) for k, v in directions.items()
            ) and not re.search("希望|主张|要求|呼吁|批评.*要求", fragment):
                raise ValueError("opposing rate direction")
    delta = re.findall(r"(\d+(?:\.\d+)?)\s*个百分点", clauses[0])
    if step and (not delta or any(value(x) != value(step) for x in delta)):
        raise ValueError("rate step")
    full = full or quote
    goal = re.search(r"(\d+(?:\.\d+)?) percent (?:goal|objective|target)", full, re.I)
    if goal:
        if goal[0] not in quote or not re.search(r"通胀|物价", text):
            raise ValueError("quote inflation goal")
        for reason in re.findall(r"[^。？！；\n]*(?:通胀|物价)[^。？！；\n]*", text):
            if "偏高" in reason and not re.search(
                r"inflation (?:remains|is) (?:somewhat )?elevated", quote, re.I
            ):
                raise ValueError("quote inflation level")
        targets = re.findall(
            r"(\d+(?:\.\d+)?)%\s*的?目标|(?:通胀|物价)(?:率)?目标(?:是|为|定在)?\s*(\d+(?:\.\d+)?)%",
            text,
        )
        if not targets or any(value(a or b) != value(goal[1]) for a, b in targets):
            raise ValueError("inflation goal")
        if re.search(
            r"(?:目前|当前|最新|实际|现有).{0,3}通胀率?(?:为|是|达|已达)\d", text
        ):
            raise ValueError("unsupported current inflation")
    elif re.search(r"通胀.{0,8}\d+(?:\.\d+)?%", text):
        raise ValueError("unsupported inflation figure")


def exchange_checks(raw, quotes, analysis):
    # Only derive a completion share when text supplies both distinct quantities.
    number = r"([0-9][0-9,]*)"
    m = re.search(
        number
        + r" prisoners?(?: of war)? (?:have been |were )?returned home.{0,220}?another "
        + number
        + r" to follow",
        raw,
        re.I | re.S,
    )
    if not m:
        return
    done, left = (int(n.replace(",", "")) for n in m.groups())
    plan = done + left
    if not left or not done:
        return
    for quote in quotes:
        stated = re.search(
            number + r" prisoners? will be allowed to return", quote, re.I
        )
        if stated and int(stated[1].replace(",", "")) != plan:
            raise ValueError("incompatible exchange totals")
    for field in ("translation", "title", "meaning"):
        zh = analysis[field].replace(",", "")
        if re.search(
            r"(?:全部|全数|所有|都已|全都|均已|悉数|全员).{0,12}(?:完成|回家|返回|获释|到家|返乡|返家|归来|结束|团聚)|(?:已完成|已回家|已获释).{0,5}(?:所有|全部)|已告结束",
            zh,
        ):
            raise ValueError("unfinished exchange")
        for part in re.split(r"[。！？；，\n]", zh):
            if re.search(
                r"(?:已经?|共计|实际|共|有)?(?:回家|获释|返家|到家|团聚|归来|返乡|返回)",
                part,
            ) and not re.search("计划|预计|有望|待|将|还会|还要|另有|希望|让|安排|还有|能|要|应|接下来", part):
                for n in re.findall(r"(\d+)\s*(?:人|名)", part):
                    if int(n) in (left, plan):
                        raise ValueError("completed headcount")
            for ratio in re.findall(r"([一二三四五六七八九十\d])成", part):
                v = (
                    int(ratio)
                    if ratio.isdigit()
                    else "零一二三四五六七八九十".index(ratio)
                )
                if abs(v - done * 10 / plan) > 0.51:
                    raise ValueError("exchange share")
            for ratio in re.findall(r"(\d+(?:\.\d+)?)%", part):
                if abs(float(ratio) - 100 * done / plan) > 0.51:
                    raise ValueError("exchange percent")


def check_claims(orig, quotes, a):
    corpus = "\n".join([orig] + quotes)
    editorial = a["title"] + "。" + a["meaning"]
    if re.search(r"\bsuggests?\b", orig, re.I) and re.search(
        "证实|确认了|已证明|坐实|确实参加", editorial
    ):
        raise ValueError("uncertainty in interpretation")
    # A dollar figure in the article must be present in the original or a cited excerpt.
    allowed = numbers(corpus)
    for n in numbers(editorial):
        if n.endswith("USD") and n not in allowed:
            raise ValueError("unattributed money")
    if re.search(r"\bprisoners?\b", orig, re.I):
        exchange_checks(orig, quotes, a)
    if (
        re.search("背书|拉票|公开支持", editorial)
        and re.search(r"\b(?:congress|election|vote)\b", corpus, re.I)
        and not re.search(r"\b(?:endorse\w*|support\w*|vote for)\b", corpus, re.I)
    ):
        raise ValueError("cite endorsement")


def check_relative_times(raw, zh, sent, citations):
    # Only use a named timezone. Without one we cannot place local weekdays.
    try:
        east = sent.astimezone(ZoneInfo("America/New_York")).date()
    except ZoneInfoNotFoundError:
        east = None
    if east and re.search("美国东部时间|美东时间", zh):
        weekdays = "monday tuesday wednesday thursday friday saturday sunday".split()
        future = re.search(
            r"\bwill\b[^.!?]{0,80}\bon (" + "|".join(weekdays) + r")\b", raw, re.I
        )
        if future:
            next_day = east + timedelta(
                days=(weekdays.index(future[1].lower()) - east.weekday()) % 7 or 7
            )
            for part in re.split("[。！；？]", zh):
                if not re.search(
                    "星期|周[一二三四五六日天]|葬礼|典礼|开幕|会谈|会议|举行|仪式", part
                ):
                    continue
                for m, d in re.findall(r"(\d+)月(\d+)日", part):
                    if (int(m), int(d)) not in [
                        (east.month, east.day),
                        (next_day.month, next_day.day),
                    ]:
                        raise ValueError("weekday mismatch")
    # Resolve repeated links and hedged headlines to specific dates. A
    # matching delta belonging to an unrelated citation is insufficient.
    links = set(re.findall(URL, raw, re.I))
    if not citations:
        return
    for clause in re.split("[。！？；\n]", zh):

        def on_date(m):
            if m.get("feed") == "register":
                return False
            days = (
                sent.astimezone(BJ).date() - as_time(m["date"]).astimezone(BJ).date()
            ).days
            for label, n in [
                ("大前天", 3),
                ("前天", 2),
                ("前两天", 2),
                ("两天前", 2),
                ("昨天", 1),
                ("昨日", 1),
                ("前一天", 1),
                ("今天", 0),
                ("今天早些时候", 0),
            ]:
                if label in re.sub(r"“[^”]*”|「[^」]*」", "", clause):
                    return days == n
            seconds = re.search(r"(\d+)秒前", clause)
            if seconds:
                return (
                    abs((sent - as_time(m["date"])).total_seconds() - int(seconds[1]))
                    < 1
                )
            return True

        if (
            len(citations) == 1
            and re.search("昨天|昨日|前天|前一天|两天前", clause)
            and re.search("发过|说过|转过|提到|发布|发帖|声明|文章|报道", clause)
            and not on_date(citations[0][1])
        ):
            raise ValueError("请按发帖时间核对所引用材料的日期「" + clause[:100] + "」")
        for pattern, condition in [
            (
                "同(?:一|样|一个|一条|一个相同)个?(?:网址|标题|链接|报道)|原封不动",
                lambda q: bool(links.intersection(re.findall(URL, q, re.I))),
            ),
            (
                "可能.{0,10}(?:出席|参加|参会)|暗示",
                lambda q: bool(
                    re.search(r"\b(?:suggests?|may|possibly|might)\b", q, re.I)
                ),
            ),
        ]:
            if re.search(pattern, clause):
                eligible = [m for q, m in citations if condition(q)]
                if eligible and not any(on_date(m) for m in eligible):
                    raise ValueError(
                        "解读中引文与日期不符，请逐条核对「" + clause[:100] + "」"
                    )


def factual_links(post, a, citations):
    """Check measurable relations. Other paraphrases still need a second reader."""
    raw = post["content"]
    zh = a["title"] + "。" + a["meaning"]
    all_zh = zh + "。" + a["translation"]
    excerpts = [q for q, material in citations]
    text = re.sub(URL, "", "\n".join([raw] + excerpts), flags=re.I)
    local_relations(text, zh)
    # A claim about an estimate relative to a decision needs two dated records.
    decisions = [
        as_time(d["date"])
        for q, d in citations
        if d.get("feed") == "fed" and "decided" in q
    ]
    estimates = [
        as_time(d["date"])
        for q, d in citations
        if not d.get("feed") and re.search(r"\b(?:billion|million|trillion)\b", q, re.I)
    ]
    if decisions and estimates and len(set(estimates)) == 1:
        for clause in re.split(r"[。！？；\n]", zh):
            if not re.search(r"估算|计算|估计|测算|算过|预计|亿美元", clause):
                continue
            for order in re.findall(
                r"美联储(?:正式|尚未)?(?:公布|作出|宣布|发布|做出)?(?:利率|加息|降息|这项|此次|这次)?(?:决定|决议|声明|加息|降息)(?:之|以)?([前后])",
                clause,
            ):
                if (order == "前") != (estimates[0] < decisions[0]):
                    raise ValueError("estimate timeline")
    canon = lambda value: Decimal(value.replace(",", ""))
    points = {
        canon(n)
        for n in re.findall(r"([\d,]+(?:\.\d+)?)\s+(?:index )?points?\b", text, re.I)
        if n.strip(",")
    }
    for n in re.findall(
        r"(?<![上下早晚]午)(?<!凌晨)(?<!晚上)(?<![\d,])(\d[\d,]*(?:\.\d+)?)\s*(?:个)?点(?!钟|半|\d)",
        zh,
    ):
        if (
            re.search(r"股市|指数|大盘|市场|道指|纳指|标普", zh)
            and canon(n) not in points
        ):
            raise ValueError("stock points")
    # Compare polarity in the clause containing the number or object. A
    # different negative in the same paragraph cannot vouch for that clause.
    declines = re.findall(
        r"(?:drove down|down|fell|lost|dropped|declined)(?: the)?(?: stock market| index)?(?: by)?\s+(\d[\d,]*) points",
        text,
        re.I,
    )
    rises = re.findall(
        r"(?:drove up|up|rose|gained|jumped|increased)(?: the)?(?: stock market| index)?(?: by)?\s+(\d[\d,]*) points",
        text,
        re.I,
    )
    for amount, wrong in [(n, "涨|上扬|上升|攀升|走高|反弹|上行") for n in declines] + [
        (n, "跌|下降|下挫|回落|滑落|下行|下滑") for n in rises
    ]:
        num = amount.replace(",", "")
        if re.search(
            r"(?:"
            + wrong
            + r")[^，。；？！\d]{0,5}"
            + num
            + r"点|"
            + num
            + r"点(?:的)?(?:"
            + wrong
            + r")",
            all_zh.replace(",", ""),
        ):
            raise ValueError("market direction")
    if re.search(
        r"can never have (?:an? )?nuclear weapon|must not (?:have|obtain) (?:an? )?nuclear weapon",
        text,
        re.I,
    ):
        for clause in re.split("[，。；？！\n]", all_zh):
            if re.search(
                "(?:允许|可以|有权|支持|应该|同意|应当|能够).{0,12}(?:拥有|获得|取得|持有).{0,4}核武",
                clause,
            ) and not re.search("不|没|禁止|未|绝非", clause):
                raise ValueError("nuclear negation")
    if re.search(r"agree(?:s|d)? to hear (?:an? |the )?appeal", raw, re.I):
        if re.search(
            r"(?<!没有)(?<!并未)(?<!未)(?<!是否)(?<!会不会)(?<!不等于)(?<!不代表)(?<!不意味着)(?<!不表示)(?<!并非)(?<!尚未)(?<!能否)(?<!是否会)(?<!没有说)(?<!不等于已)(?<!不等于已经)(?<!还没)(?<!会否)(?<!可否)(?:驳回|不予受理|拒绝受理|拒绝审理|撤销原判|已改判|维持原判)",
            all_zh,
        ):
            raise ValueError("appeal outcome")
        if not re.search(r"审理|受理|听取|审议", a["translation"]):
            raise ValueError("appeal status")
    if re.search(
        r"approved .{0,150}?to sign|permission to sign|agreed to allow .{0,180}?sign",
        raw,
        re.I,
    ):
        for clause in re.split("[。？！；，\n]", all_zh):
            if re.search(
                r"(?:已经|已于|正式|完成|已).{0,4}签(?:了|约|署|字)", clause
            ) and not re.search(r"(?:尚未|没有|并未|还没|不代表|能否|是否|等到|若|如果)", clause):
                if (
                    re.search(r"(?:第一批|首批|先前|那批|原有|其他|此前的)企业", clause)
                    and re.search(r"was signed|other signatories", raw, re.I)
                    and not re.search("亚马逊|微软|两家公司", clause)
                ):
                    continue
                raise ValueError("signing stage")
    # Date-only comparisons use local calendar days. Minutes and hours
    # are elapsed time, including the original seconds hidden in the UI.
    sent = as_time(post["created_at"])
    units = {"秒": 1, "分钟": 60, "小时": 3600, "天": 86400, "日": 86400}
    # A share reconstructed from a two-way count must match the actual fraction.
    if re.search("县", zh) and re.search(r"\bcounties\b", raw, re.I):
        tally = re.search(r"\bcounties\b,?\s*([\d,]+)\s+to\s+(\d[\d,]*)", raw, re.I)
        if tally:
            left, right = [int(k.replace(",", "")) for k in tally.groups()]
            text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", zh)
            for n in re.findall(r"合计(?:有)?\s*(\d+)个县", text):
                if int(n) != left + right:
                    raise ValueError("请复算两方县数之和")
            for n in re.findall(
                str(left) + r"个(?:县)?(?:约|大约)?占(\d+(?:\.\d+)?)\s*[%％]", text
            ):
                k = len(n.partition(".")[2])
                if left + right and abs(
                    float(n) - 100 * left / (left + right)
                ) > 0.50001 * 10 ** (-k):
                    raise ValueError("请用双方合计县数作分母复算比例")
    check_relative_times(raw, zh, sent, citations)
    han = "零一二三四五六七八九十"
    for match in re.finditer(
        r"(?:(?:只?隔了?|相距|相差|相隔|时隔|距今|间隔)\s*|(?=(?:约|大约|将近|近)?(?:\d+|[一二三四五六七八九十])\s*(?:秒|分钟|小时|天|日)(?:之)?(?:前|后)))(约|大约|将近|近)?(\d+|[一二三四五六七八九十])\s*(秒|分钟|小时|天|日)",
        zh,
    ):
        approx, num, unit = match.groups()
        if match.start() and zh[match.start() - 1].isdigit():
            continue
        if not citations or (match.start() and zh[match.start() - 1] in "月年"):
            continue
        if re.match("(?:之)?后", zh[match.end() :]) and not re.search(
            "约定|计划|预计|将于|以后|过去了|再过|随后|此后|过了|又过|约在|从.{0,18}算起|再隔|相隔|时隔",
            zh[max(0, match.start() - 18) : match.start()],
        ):
            raise ValueError("past evidence: use an explicit earlier timestamp")
        n = int(num) if num.isdigit() else han.index(num)

        def matches(m):
            if m.get("feed") == "register":
                return False
            then = as_time(m["date"])
            delta = (sent - then).total_seconds() / units[unit]
            if (
                unit in ("天", "日")
                and (sent.astimezone(BJ).date() - then.astimezone(BJ).date()).days == n
            ):
                return True
            return abs(delta - n) <= (
                0.51
                if approx or unit in ("小时", "天", "日")
                else 0.5 if unit == "分钟" else 0.001
            )

        if not any(matches(m) for q, m in citations):
            raise ValueError("elapsed time")
    # Where several candidates occur, pair the English surname with the
    # district in the same citation and require this pair in the same clause.
    districts = set()
    for q in [raw] + excerpts:
        for m in re.finditer(
            r"\b([A-Z][a-zA-Z'-]+),?\s+who is running.{0,180}?\b(\d+)(?:st|nd|rd|th) Congressional District",
            q,
            re.I | re.S,
        ):
            districts.add((m[1].casefold(), int(m[2])))
    if districts:
        for part in re.split(r"[，。；、\n]", zh):
            if "选区" not in part:
                continue
            names = {n for name, n in districts if name in part.casefold()}
            hits = re.findall(r"第([一二三四五六七八九十]|\d+)选区", part)
            if not hits:
                continue
            possible = {n for name, n in districts}
            if len(hits) != 1 or len(names) > 1:
                raise ValueError("请分句写明各位候选人及选区")
            actual = int(hits[0]) if hits[0].isdigit() else han.index(hits[0])
            if actual not in (names or possible):
                raise ValueError("选区与候选人不符")
            if (
                not names
                and len(possible) > 1
                and part not in a["title"]
                and re.search("[A-Za-z]", part)
            ):
                raise ValueError("请核对候选人的英文姓氏与选区")
    if re.search(r"没有提|没说|未提|没提|没交代|未交代", a["meaning"]) and re.search(
        r"(?i)gala|heliport|happy birthday|anniversary|we honor", raw
    ):
        raise ValueError("gratuitous absence")


def verify(db, p, a):
    a = dict(a)
    orig = p["content"]
    zh = a["translation"]
    refs = a.pop("sources", [])
    if not isinstance(refs, list) or len(refs) > 3:
        raise ValueError("sources")
    if any(not re.search("[一-龥]", a[k]) for k in ("title", "translation", "meaning")):
        raise ValueError("need Chinese")
    if len(a.get("tags", [])) > 3:
        raise ValueError("tags")
    if re.findall(URL, orig) != re.findall(URL, zh):
        raise ValueError("translation links")
    check_paragraphs(orig, zh)
    if (
        re.search(r"President (DONALD J\. TRUMP|DJT)\s*$", orig, re.I)
        and "总统" not in zh[-30:]
    ):
        raise ValueError("signature")
    rt = re.match(r"RT:?\s+(@[\w.-]+)", orig, re.I)
    if rt and rt[1].lower() != "@realdonaldtrump":
        for sentence in re.split(
            r"[。？！；\n]", "。".join([a["title"], a["meaning"], zh])
        ):
            if (
                re.search(r"特朗普|川普|总统", sentence)
                and not re.search(
                    r"没有|没[有再加写说作做]|并非|未|不是|并不|没附|不代表|并没|没有另",
                    sentence,
                )
                and re.search(
                    r"(?:本人|亲自|自己|亲口|亲笔|原创|另[外加]|附[上言加]|写道|留言|评论道|补充|加了|说了|发文称|回应称|回了一句|称赞|表示|叫好|表态|说[的道])",
                    sentence,
                )
            ):
                raise ValueError("attribution: repost")
    if rt and not zh.startswith("转发 " + rt[1] + "："):
        raise ValueError("attribution")
    if re.search(
        r"https?://|值得注意的是|释放(?:出)?(?:强烈|重要)?信号|多维度|持续关注后续进展|后续如何发展|引发广泛关注|仍有待观察|产生深远影响|不难看出|综上所述",
        a["meaning"] + a["title"],
    ):
        raise ValueError("boilerplate or URL")
    evidence = {d["key"]: d for d in gather(db, p)}
    links = []
    matched = []
    for ref in refs:
        if (
            not isinstance(ref, dict)
            or set(ref) != {"key", "quote"}
            or not isinstance(ref["key"], str)
        ):
            raise ValueError("citation")
        d = evidence.pop(ref["key"], None)
        q = ref["quote"]
        if not d or not isinstance(q, str) or len(q.strip()) < 8 or q not in d["text"]:
            raise ValueError("citation mismatch")
        matched.append((q, d))
        if d.get("feed") == "fed":
            rate_checks(q, a, d["text"])
        when = (
            d["date"] + " 刊登"
            if d.get("feed") == "register"
            else d["beijing"] + " 北京时间"
        )
        links.append(f"{d['origin']} · {when} · {d['title']}\n{d['url']}")
    check_claims(orig, [r["quote"] for r in refs], a)
    factual_links(p, a, matched)
    if links:
        a["context"] = "\n".join(links)
    a["summary"] = a["title"]
    return a
