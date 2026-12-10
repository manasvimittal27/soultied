"""The listener (signal radar): find public conversations where Soultied can genuinely help.

Pipeline, in this order on purpose:
    fetch -> classify -> SAFETY FILTERS -> rank -> draft top N -> approval inbox

* Safety runs before any drafting, so a minor's post or a breakup post never
  even reaches the AI writer.
* Communities that ban self-promotion are respected. Their questions are kept
  as content ideas (what people ask), never replied to.
* Privacy by design: we keep the post URL, text, community, time and scores.
  No usernames, no profiles, nothing linked across posts. Raw text is purged
  after 30 days.
* The classifier is swappable: a transparent keyword baseline (dry-run, tests)
  or an LLM classifier (live). A small trained model could replace either later.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Protocol

from . import config, inbox
from .ai import Writer

SAMPLE_PATH = config.DATA_DIR / "sample_posts.json"
REAL_PATH = config.DATA_DIR / "real_posts.json"
RETENTION_DAYS = 30
INTENTS = ("going_ldr", "watch_together", "ldr_struggle", "not_relevant")
MOMENTS = ("move_in", "visa", "airport_goodbye", "study_abroad", "job_move", "none")

SCHEMA = """
CREATE TABLE IF NOT EXISTS radar_posts (
    url          TEXT PRIMARY KEY,
    community    TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    title        TEXT NOT NULL,
    body         TEXT NOT NULL,
    intent       TEXT, moment TEXT, score REAL, reason TEXT,
    action       TEXT NOT NULL,        -- drafted | skipped | content_idea | below_cut
    action_reason TEXT NOT NULL,
    outbox_id    INTEGER,
    draft_reply  TEXT DEFAULT '',      -- help-only draft shown on /radar, never auto-posted
    fetched_at   TEXT NOT NULL,
    base_intent  TEXT,                 -- what the free keyword rules said
    ai_used      INTEGER DEFAULT 0,
    overruled    TEXT DEFAULT ''       -- AI flags dropped for lack of evidence
);
"""
NEW_COLUMNS = {"base_intent": "TEXT", "ai_used": "INTEGER DEFAULT 0", "overruled": "TEXT DEFAULT ''",
               "draft_reply": "TEXT DEFAULT ''"}


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create the table, and add columns that older databases don't have yet."""
    conn.executescript(SCHEMA)
    have = {r[1] for r in conn.execute("PRAGMA table_info(radar_posts)")}
    for col, decl in NEW_COLUMNS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE radar_posts ADD COLUMN {col} {decl}")
    conn.commit()


@dataclass
class Post:
    id: str
    url: str
    community: str
    created_at: str
    title: str
    body: str
    self_promo_allowed: bool = True
    draft_reply: str = ""   # help-only draft supplied with the post; never auto-posted

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.body}"


@dataclass
class Signal:
    intent: str
    moment: str
    score: float
    reason: str
    flags: list[str] = field(default_factory=list)   # distress | minor | sad_moment | spam | no_advice
    # Audit fields: what the free keyword pass said, and whether the AI was asked.
    base_intent: str = ""
    ai_used: bool = False
    overruled: list[str] = field(default_factory=list)  # AI flags dropped for lack of evidence


@dataclass
class Result:
    post: Post
    signal: Signal
    action: str
    action_reason: str
    outbox_id: int | None = None


# ------------------------------------------------------------------ sources
class Source(Protocol):
    def fetch(self) -> list[Post]: ...


class RealSource:
    """Real public posts in data/real_posts.json (found 2026-12-10).

    Same shape as SampleSource, but the URLs are real reddit.com post links,
    no usernames are stored, and every community's self-promotion rule is
    recorded as found (r/LongDistance bans it, so those posts become content
    ideas, never replies). Bodies are excerpts as listed on the mirror used
    to find them; read the full post on Reddit before replying by hand."""

    def __init__(self, path: Path = REAL_PATH):
        self.path = path

    def fetch(self) -> list[Post]:
        data = json.loads(self.path.read_text())
        return [Post(p["id"], p["url"], p["community"], p["created_at"], p["title"], p["body"],
                     bool(p.get("community_rules", {}).get("self_promo_allowed", True)),
                     p.get("draft_reply", ""))
                for p in data["posts"]]


class SampleSource:
    """Default source: fictional posts in data/sample_posts.json."""

    def __init__(self, path: Path = SAMPLE_PATH):
        self.path = path

    def fetch(self) -> list[Post]:
        data = json.loads(self.path.read_text())
        return [Post(p["id"], p["url"], p["community"], p["created_at"], p["title"], p["body"],
                     bool(p.get("community_rules", {}).get("self_promo_allowed", True)))
                for p in data["posts"]]


SYNTHETIC_PATH = config.DATA_DIR / "synthetic_reddit_posts.json"


class SyntheticSource:
    """A busy synthetic day: ~222 fictional posts across 13 subreddits, with noise and
    safety traps mixed in (generator by siddo120: scripts/make_synthetic.py).

    Timestamps are re-based so the newest post is `now`, which keeps "recent" meaningful
    whenever the demo runs. Only subreddits marked promo=open allow a disclosed reply;
    strict and unknown ones become content ideas, same as an unconfirmed pasted post."""

    def __init__(self, path: Path = SYNTHETIC_PATH, now: datetime | None = None):
        self.path, self.now = path, now or datetime.now(timezone.utc)

    def fetch(self) -> list[Post]:
        subs = json.loads(self.path.read_text(encoding="utf-8"))["subreddits"]
        newest = max(p["created_utc"] for s in subs.values() for p in s["posts"])
        out: list[Post] = []
        for name, s in subs.items():
            promo_ok = s.get("promo") == "open"
            for p in s["posts"]:
                created = self.now - timedelta(seconds=newest - p["created_utc"])
                out.append(Post(p["id"], p["url"], f"r/{name}", created.isoformat(timespec="seconds"),
                                p["title"], p.get("selftext", ""), promo_ok))
        return out


class RedditSource:
    """Read-only public posts through Reddit's official API (app-only OAuth).

    Off by default. Before using it for real: read Reddit's Data API terms (commercial
    use may need Reddit's approval), each subreddit's rules, and keep the volume low.
    It never stores usernames. Self-promo rules are not exposed by the API, so they
    are read from a local allow-list you maintain (PROMO_ALLOWED).
    """
    PROMO_ALLOWED: set[str] = set()   # e.g. {"LongDistance", "studyabroad"} after reading their rules

    def __init__(self, subreddits: Iterable[str], limit: int = 25):
        self.subs, self.limit = list(subreddits), limit
        self.cid = os.getenv("REDDIT_CLIENT_ID", "")
        self.secret = os.getenv("REDDIT_CLIENT_SECRET", "")
        self.ua = os.getenv("REDDIT_USER_AGENT", "soultied-gtm/0.1")
        if not (self.cid and self.secret):
            raise RuntimeError("Set REDDIT_CLIENT_ID and REDDIT_CLIENT_SECRET in .env to use the Reddit source")

    def fetch(self) -> list[Post]:  # pragma: no cover - network
        import httpx
        tok = httpx.post("https://www.reddit.com/api/v1/access_token", auth=(self.cid, self.secret),
                         data={"grant_type": "client_credentials"}, headers={"User-Agent": self.ua}, timeout=20)
        tok.raise_for_status()
        headers = {"Authorization": f"bearer {tok.json()['access_token']}", "User-Agent": self.ua}
        posts: list[Post] = []
        for sub in self.subs:
            r = httpx.get(f"https://oauth.reddit.com/r/{sub}/new", params={"limit": self.limit}, headers=headers, timeout=20)
            r.raise_for_status()
            for child in r.json()["data"]["children"]:
                d = child["data"]   # author fields are deliberately ignored
                posts.append(Post(d["id"], "https://www.reddit.com" + d["permalink"], f"r/{sub}",
                                  datetime.fromtimestamp(d["created_utc"], timezone.utc).isoformat(),
                                  d.get("title", ""), d.get("selftext", "")[:3000], sub in self.PROMO_ALLOWED))
            time.sleep(1.0)  # stay well under rate limits
        return posts


PASTE_SCHEMA = """
CREATE TABLE IF NOT EXISTS radar_pasted (
    url        TEXT PRIMARY KEY,
    community  TEXT NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    hours_ago  REAL NOT NULL DEFAULT 0,
    promo_ok   INTEGER NOT NULL DEFAULT 0,
    pasted_at  TEXT NOT NULL,
    used       INTEGER NOT NULL DEFAULT 0
);
"""
REDDIT_URL = re.compile(r"^https://(?:www\.|old\.|new\.)?reddit\.com/r/([A-Za-z0-9_]{2,21})/comments/([a-z0-9]{4,10})"
                        r"(?:/[^\s?#]*)?/?(?:[?#].*)?$")


class PasteSource:
    """Real Reddit data without scraping or API access: the founder reads a public post in their own
    browser and pastes its link, title and text on /radar. We store exactly what was pasted (no
    usernames), and the founder states whether the community's rules allow a disclosed reply from a
    company. If not, or unsure, the post becomes a content idea and gets no reply."""

    def __init__(self, conn: sqlite3.Connection, now: datetime | None = None):
        self.conn, self.now = conn, now or datetime.now(timezone.utc)
        conn.executescript(PASTE_SCHEMA)

    @staticmethod
    def normalise(url: str) -> tuple[str, str]:
        """Return (canonical url, community) or raise ValueError."""
        m = REDDIT_URL.match((url or "").strip())
        if not m:
            raise ValueError("That isn't a Reddit post link (expected https://www.reddit.com/r/<community>/comments/<id>/...). "
                             "Short redd.it links and profiles aren't accepted.")
        return f"https://www.reddit.com/r/{m.group(1)}/comments/{m.group(2)}/", f"r/{m.group(1)}"

    def add(self, url: str, title: str, body: str = "", *, hours_ago: float = 0, promo_ok: bool = False) -> str:
        canonical, community = self.normalise(url)
        title, body = (title or "").strip(), (body or "").strip()
        if len(title) < 3:
            raise ValueError("Paste the post's title too: the machine needs it to decide and to write.")
        self.conn.execute("INSERT OR REPLACE INTO radar_pasted (url, community, title, body, hours_ago, promo_ok,"
                          " pasted_at, used) VALUES (?,?,?,?,?,?,?,0)",
                          (canonical, community, title[:300], body[:3000], max(0.0, float(hours_ago)),
                           int(bool(promo_ok)), self.now.isoformat(timespec="seconds")))
        self.conn.commit()
        return canonical

    def fetch(self) -> list[Post]:
        rows = self.conn.execute("SELECT * FROM radar_pasted WHERE used=0 ORDER BY pasted_at").fetchall()
        self.conn.execute("UPDATE radar_pasted SET used=1 WHERE used=0")
        self.conn.commit()
        out = []
        for r in rows:
            created = datetime.fromisoformat(r["pasted_at"]) - timedelta(hours=r["hours_ago"])
            pid = r["url"].rstrip("/").split("/")[-1]
            out.append(Post(pid, r["url"], r["community"], created.isoformat(timespec="seconds"),
                            r["title"], r["body"], bool(r["promo_ok"])))
        return out


# -------------------------------------------------------------- classifiers
REL = r"\b(gf|bf|girlfriend|boyfriend|partner|husband|wife|fianc[eé]e?|spouse|him|her|she|he)\b"
LDR = (r"(long[ -]?distance|\bldr\b|time difference|time zone|apart|miles away|km away|another city|another country|"
       r"different (city|country|time zone)|back home|never lived in the same|visa wait)")
ASK = r"(how do (you|we) (stay|keep|make|handle|not drift)|tips for|what helped|routine|make it feel|what made long distance work|what should (we|i) do|how to make|what do i do|how (do|can) (we|i) (fix|make|handle))"
MOVE = (r"(moving|moved|move-in|flying|leaving|leave for|leav(e|ing)|relocat|got into|accepted to|starting (an? )?(masters|phd|uni|exchange|semester)|"
        r"masters|exchange semester|study abroad|semester abroad|job offer|new job|job in|job rotation|rotation|visa|dorm|airport|ja raha)")
WATCH = (r"(watch (netflix|prime|shows?|movies?|together)|watch party|watching .* together|movie night|in sync|sync it|out of sync|"
         r"screen ?shar|groupwatch|saath mein movie|games? to play|play together|date night|spend time together online|things to do on calls)")
STRUGGLE = r"(hard|miss(ing)?|lonely|drift|struggl|wrecking|can't talk|asleep|hardest|awkward|disconnected|lost connection|chemistry|feel(ing)? single|not okay|worst)"
MINOR = r"(\b1[3-7] ?[fm]\b|\bi'?m 1[3-7]\b|\b1[3-7] (years old|yo)\b|high school|\b(9|10|11|12)th grade\b|my parents don'?t know)"
SAD = r"(broke up|break ?up|breaking up|dumped|cheat|passed away|funeral|grief|divorc|move on)"
SPAM = r"(promo code|link in bio|dm me|\$\d+ a month|earn money|limited stock|% off)"
NO_ADVICE = r"(no advice|just (need(ed)? to )?vent)"
# Someone who may be in crisis never gets a marketing reply. Keyword hits are a hard skip
# before any AI call, and the AI can add this flag but never remove it.
DISTRESS = (r"(self[ -]?harm|suicid|kill myself|want to die|wanna die|end it all|end my life|hurt(ing)? myself|"
            r"dark thoughts|don'?t want to (be here|live)|no reason to live|cutting again)")
CLOSED = r"(closed the distance|signed the lease)"
MOMENT_RULES = [
    ("airport_goodbye", r"(airport|dropped (her|him) at|goodbye)"),
    ("visa", r"\bvisa\b"),
    ("study_abroad", r"(masters|phd|exchange|study abroad|semester|uni\b|degree|program)"),
    ("move_in", r"(move-in|dorm|first term|first night)"),
    ("job_move", r"(job|rotation|relocat|\bwork(ing)? (in|for|at)\b|for work|contract|offshore)"),
]


def _hours_old(created_at: str, now: datetime) -> float:
    return (now - datetime.fromisoformat(created_at)).total_seconds() / 3600


class KeywordClassifier:
    """Transparent baseline: every decision can be explained by the matched words."""
    name = "keywords"

    def __init__(self, now: datetime | None = None):
        self.now = now or datetime.now(timezone.utc)

    def classify(self, post: Post) -> Signal:
        t = post.text.lower()
        flags = [f for f, pat in (("distress", DISTRESS), ("minor", MINOR), ("sad_moment", SAD), ("spam", SPAM),
                                  ("no_advice", NO_ADVICE)) if re.search(pat, t)]
        rel, ldr = bool(re.search(REL, t)), bool(re.search(LDR, t))
        why: list[str] = []
        if re.search(CLOSED, t):
            intent = "not_relevant"; why.append("they've closed the distance")
        elif re.search(WATCH, t) and (rel or ldr):
            intent = "watch_together"; why.append("wants to do things together")
        elif re.search(MOVE, t) and rel:
            intent = "going_ldr"; why.append("about to go / just went long-distance")
        elif ldr and rel and re.search(STRUGGLE, t):
            intent = "ldr_struggle"; why.append("finding long distance hard")
        elif ldr and rel and re.search(ASK, t):
            intent = "going_ldr"; why.append("asking how to make long distance work")
        else:
            intent = "not_relevant"
        moment = next((m for m, pat in MOMENT_RULES if re.search(pat, t)), "none") if intent != "not_relevant" else "none"
        base = {"going_ldr": 0.62, "watch_together": 0.58, "ldr_struggle": 0.45, "not_relevant": 0.05}[intent]
        score = base
        if moment != "none":
            score += 0.12; why.append(f"moment: {moment.replace('_', ' ')}")
        age = _hours_old(post.created_at, self.now)
        if age <= 24:
            score += 0.12; why.append("posted in the last day")
        elif age <= 72:
            score += 0.05
        if "?" in post.text:
            score += 0.05; why.append("asks a question")
        return Signal(intent, moment, round(min(score, 0.99), 2), "; ".join(why) or "no long-distance signal", flags)


# Words that make a "sad moment" real. Missing someone or a hard goodbye is a normal
# part of long distance, not grief; a breakup, a death or a divorce is.
GRIEF_EVIDENCE = re.compile(r"(broke up|break ?up|breaking up|dumped|ended (it|things)|cheat|passed away|died|death|"
                            r"funeral|grief|grieving|divorc|abus|move on)", re.I)
NO_ADVICE_EVIDENCE = re.compile(r"(no advice|don'?t want advice|just (need(ed)? to )?vent)", re.I)

LLM_LABEL_PROMPT = """Classify this public post for Soultied (an app for long-distance couples).

intent: one of {intents}
  going_ldr = about to go, or just went, long-distance (moving, visa, study abroad, new job, first weeks apart)
  watch_together = wants to watch, play or do things together online with their partner
  ldr_struggle = in a long-distance relationship and finding it hard (time zones, missing them)
  not_relevant = anything else, including people who have closed the distance
moment: one of {moments}
score: 0-1, how welcome a kind, helpful reply about staying close would be
flags: only these, and ONLY when clearly true:
  distress = the poster mentions self-harm, suicide, wanting to die, or seems to be in crisis
  minor =the poster says or clearly implies they are under 18
  sad_moment = a breakup, a death or bereavement, a divorce, cheating or abuse.
               Missing a partner, a hard goodbye, an emotional airport moment, a visa wait or
               a sad Sunday is NORMAL long distance and is NOT a sad_moment.
  spam = an ad, a promo code, a money-making offer
  no_advice = they explicitly ask for no advice or say they only want to vent
evidence: for each flag, the exact words from the post that prove it (empty if no flags)
reason: one short line

POST:
{post}

Answer ONLY JSON: {{"intent":"","moment":"","score":0.0,"flags":[],"evidence":"","reason":""}}"""


class LLMClassifier:
    """Live mode: the cheaper review model labels the post as JSON.

    Safety merge rules (why each is different):
      * keyword flags always stay: the AI can't remove a safety flag the rules found;
      * AI 'distress', 'minor' and 'spam' flags are always accepted: someone in crisis,
        child safety and spam are cases where we would rather over-skip;
      * AI 'sad_moment' and 'no_advice' flags need evidence (matching words in the
        post). Without it they are overruled and logged, because over-flagging
        normal long-distance feelings would silence exactly the people we can help.
    """
    name = "llm"

    def __init__(self, writer: Writer, now: datetime | None = None):
        self.writer, self.base = writer, KeywordClassifier(now)

    def classify(self, post: Post) -> Signal:
        base = self.base.classify(post)
        base.base_intent = base.intent
        # Cost and speed: the free keyword pass already decides obvious cases.
        # Safety-flagged posts are skipped anyway, and posts with no relationship or
        # long-distance words at all don't need an AI opinion.
        t = post.text.lower()
        if base.flags or not (re.search(REL, t) or re.search(LDR, t)):
            base.reason = (base.reason + " · keywords only (no AI call needed)").strip(" ·")
            return base
        prompt = LLM_LABEL_PROMPT.format(intents=list(INTENTS), moments=list(MOMENTS), post=post.text[:1500])
        out = self.writer.call(model=self.writer.lint_model, system="You label posts carefully and literally.",
                               prompt=prompt, max_tokens=250)
        if out is None:
            return base   # provider unavailable: transparent keyword baseline
        try:
            d = json.loads(re.search(r"\{.*\}", out[0], re.S).group(0))
        except Exception:
            return base   # unreadable answer: fall back to the transparent baseline
        intent = d.get("intent") if d.get("intent") in INTENTS else base.intent
        moment = d.get("moment") if d.get("moment") in MOMENTS else base.moment
        ai_flags = {f for f in d.get("flags", []) if f in ("distress", "minor", "sad_moment", "spam", "no_advice")}
        evidence = f"{d.get('evidence', '')} {post.text}"
        flags, overruled = set(base.flags), []
        for f in ai_flags:
            if f in ("distress", "minor", "spam"):
                flags.add(f)
            elif f == "sad_moment" and GRIEF_EVIDENCE.search(post.text):
                flags.add(f)
            elif f == "no_advice" and NO_ADVICE_EVIDENCE.search(post.text):
                flags.add(f)
            else:
                overruled.append(f)
        reason = str(d.get("reason", ""))[:200]
        if overruled:
            reason += f" · AI flagged {', '.join(overruled)} without evidence in the post: overruled"
        try:
            score = round(min(max(float(d.get("score", base.score)), 0.0), 1.0), 2)
        except (TypeError, ValueError):
            score = base.score
        return Signal(intent, moment, score, reason, sorted(flags), base_intent=base.intent,
                      ai_used=True, overruled=overruled)


def agreement(results: list["Result"]) -> dict[str, int | float]:
    """How often the AI and the free keyword rules agreed, on posts the AI labelled.
    'Agree' = same intent. Useful to quote, and an early warning if the AI drifts."""
    used = [r for r in results if r.signal.ai_used]
    same = sum(1 for r in used if r.signal.intent == r.signal.base_intent)
    return {"ai_labelled": len(used), "agreed": same,
            "rate": round(same / len(used), 2) if used else 0.0,
            "overruled_flags": sum(len(r.signal.overruled) for r in used),
            "keyword_only": len(results) - len(used)}


# ---------------------------------------------------------------- pipeline
SKIP_REASONS = {
    "distress": "the poster may be in crisis: never market; a person should read it",
    "minor": "poster may be under 18: never market to minors",
    "sad_moment": "breakup, loss or grief: no marketing at sad moments",
    "spam": "spam or an ad",
    "no_advice": "they asked for no advice",
}


def safety_check(post: Post, sig: Signal) -> tuple[str, str] | None:
    """Return (action, reason) if the post must not get a reply, else None."""
    for flag in ("distress", "minor", "sad_moment", "spam", "no_advice"):
        if flag in sig.flags:
            return "skipped", SKIP_REASONS[flag]
    if sig.intent == "not_relevant":
        return "skipped", "not about long distance or doing things together"
    if not post.self_promo_allowed:
        return "content_idea", (f"{post.community} bans self-promotion (or its rules weren't confirmed): "
                                "saved as a content idea, no Soultied reply")
    return None


def withdraw_pending(conn: sqlite3.Connection, reason: str = "superseded by a fresh listener run") -> int:
    """Withdraw (never delete) unapproved listener drafts, so a re-run doesn't pile up
    duplicates in the founder's inbox. Approved and posted items are untouched."""
    rows = conn.execute("SELECT id FROM outbox WHERE status='pending' AND kind='reply'"
                        " AND json_extract(meta_json,'$.source')='radar'").fetchall()
    for r in rows:
        inbox.skip(conn, r[0], reason)
    return len(rows)


def purge_old(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=RETENTION_DAYS)).isoformat()
    n = conn.execute("DELETE FROM radar_posts WHERE fetched_at < ?", (cutoff,)).rowcount
    conn.commit()
    return n


Progress = Callable[[str, int, int], None]


def run(conn: sqlite3.Connection, source: Source, *, top: int = 10, writer: Writer | None = None,
        classifier=None, now: datetime | None = None, workers: int = 8,
        progress: Progress | None = None) -> list[Result]:
    ensure_schema(conn)
    now = now or datetime.now(timezone.utc)
    writer = writer or Writer()
    classifier = classifier or (KeywordClassifier(now) if writer.dry_run else LLMClassifier(writer, now))
    purge_old(conn, now)

    seen = {r[0] for r in conn.execute("SELECT url FROM radar_posts")}
    results: list[Result] = []
    candidates: list[Result] = []
    tick = progress or (lambda stage, i, n: None)
    posts = [p for p in source.fetch() if p.url not in seen]   # never draft twice for the same post
    # Label posts in parallel: AI calls are slow but independent.
    done = 0

    def _label(p: Post) -> Signal:
        return classifier.classify(p)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        signals = []
        for sig in pool.map(_label, posts):
            done += 1
            tick("labelling posts", done, len(posts))
            signals.append(sig)
    for post, sig in zip(posts, signals):
        blocked = safety_check(post, sig)
        if blocked:
            results.append(Result(post, sig, *blocked))
        else:
            candidates.append(Result(post, sig, "candidate", ""))

    # Stable ranking: score, then newest, then id. Then a light mix rule: no single
    # intent takes more than ~60% of today's replies, so the founder sees variety
    # and Soultied doesn't flood one kind of thread.
    candidates.sort(key=lambda r: (-r.signal.score, -datetime.fromisoformat(r.post.created_at).timestamp(), r.post.id))
    cap = max(1, -(-top * 6 // 10))
    picked: list[Result] = []
    per_intent: dict[str, int] = {}
    for res in candidates:
        if len(picked) < top and per_intent.get(res.signal.intent, 0) < cap:
            picked.append(res)
            per_intent[res.signal.intent] = per_intent.get(res.signal.intent, 0) + 1
    for res in candidates:                           # fill any gap if one intent ran short
        if len(picked) < top and res not in picked:
            picked.append(res)
    rank_of = {id(r): i for i, r in enumerate(candidates, 1)}
    # Draft the picked replies in parallel, then write to the database in order
    # (SQLite connections stay on this thread).
    drafted_n = 0

    def _draft(res: Result):
        ctx = {"post": res.post.text[:800], "community": res.post.community, "intent": res.signal.intent,
               "moment": res.signal.moment}
        return writer.write("reply", ctx)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        drafts = {}
        for res, d in zip(picked, pool.map(_draft, picked)):
            drafted_n += 1
            tick("drafting replies", drafted_n, len(picked))
            drafts[id(res)] = d
    for res in candidates:
        rank = rank_of[id(res)]
        if res not in picked:
            why = (f"rank {rank}: today's mix limit for '{res.signal.intent.replace('_', ' ')}' ({cap} of {top}) is full"
                   if rank <= top else f"rank {rank}: outside today's top {top}")
            res.action, res.action_reason = "below_cut", why
            continue
        draft = drafts[id(res)]
        why = (f"{res.signal.intent.replace('_', ' ')}"
               f"{'' if res.signal.moment == 'none' else ', ' + res.signal.moment.replace('_', ' ')}"
               f" · score {res.signal.score:.2f} · {res.signal.reason}")
        res.outbox_id = inbox.submit(conn, draft, target=res.post.url, why=why,
                                     meta={"post_excerpt": res.post.title, "community": res.post.community,
                                           "score": res.signal.score, "intent": res.signal.intent,
                                           "moment": res.signal.moment, "source": "radar"})
        res.action, res.action_reason = "drafted", f"rank {rank}: reply drafted, waiting for approval"
    results.extend(candidates)

    stamp = now.isoformat(timespec="seconds")
    for r in results:
        conn.execute("INSERT OR IGNORE INTO radar_posts (url, community, created_at, title, body, intent, moment,"
                     " score, reason, action, action_reason, outbox_id, draft_reply, fetched_at, base_intent, ai_used, overruled)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (r.post.url, r.post.community, r.post.created_at, r.post.title, r.post.body,
                      r.signal.intent, r.signal.moment, r.signal.score, r.signal.reason,
                      r.action, r.action_reason, r.outbox_id, r.post.draft_reply, stamp,
                      r.signal.base_intent or r.signal.intent, int(r.signal.ai_used), ",".join(r.signal.overruled)))
        conn.execute("INSERT INTO decisions (at, trigger, action, reason) VALUES (?,?,?,?)",
                     (stamp, "radar", r.action, f"{r.post.community} {r.post.id}: {r.action_reason}"))
    conn.commit()
    order = {"drafted": 0, "below_cut": 1, "content_idea": 2, "skipped": 3}
    results.sort(key=lambda r: (order[r.action], -r.signal.score, r.post.id))
    return results
