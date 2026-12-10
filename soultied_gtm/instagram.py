"""The Instagram listener: find recent public posts about long distance, keep the few where a
kind comment from @soultied.app would be welcome, and draft one for a person to post by hand.

    fetch -> classify (radar's classifiers) -> SAFETY (radar + Instagram rules) -> score -> top P%
          -> daily cap + intent mix -> 2 drafts per post (soft / with reel mention) -> approval inbox

Hard facts this is designed around (not fought):
  * The only read path is Meta's Instagram Graph API Hashtag Search (Business/Creator account plus
    App Review for "Instagram Public Content Access"): /ig_hashtag_search -> /{id}/recent_media and
    /{id}/top_media, at most 30 unique hashtags per rolling 7 days, 50 results a page, no usernames.
    No scraping, no unofficial APIs, no browser automation, no private accounts, no Stories.
  * The API can't comment on media found by hashtag search, so those comments are posted BY HAND.
    It can reply where @soultied.app is mentioned (path B); that stays simulated unless IG_SEND_ENABLED=1.
  * Comments are text only, with no links. "Video attached" means the comment points to our pinned
    18-second reel, and the inbox card shows the video file.
  * Never DMs. No cold outreach.

Privacy: we keep the permalink, caption, counts and scores, and a salted hash of the account handle
when one is available (paste, mention), never the handle. Captions are purged after 30 days.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Protocol

from . import ai, brand, config, inbox, radar
from .ai import Draft, Writer

SAMPLE_PATH = config.DATA_DIR / "sample_instagram.json"
REAL_PATH = config.DATA_DIR / "real_instagram.json"
RETENTION_DAYS = 30
RECOMMENT_DAYS = 30
SOURCES = ("sample", "real", "graph", "paste", "mention")
VIDEO_URL = "/media/video/" + config.IG_REEL_PATH.name

SCHEMA = """
CREATE TABLE IF NOT EXISTS ig_posts (
    permalink    TEXT PRIMARY KEY,
    post_id      TEXT NOT NULL,
    source       TEXT NOT NULL,          -- sample | graph | paste | mention
    hashtag      TEXT NOT NULL DEFAULT '',
    media_type   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    caption      TEXT NOT NULL,
    like_count   INTEGER, comments_count INTEGER,
    account_hash TEXT NOT NULL DEFAULT '',
    intent TEXT, moment TEXT, base_intent TEXT, ai_used INTEGER DEFAULT 0,
    relevance REAL, freshness REAL, conversation REAL, score REAL,
    action       TEXT NOT NULL,          -- drafted | watched | content_idea | skipped
    reason       TEXT NOT NULL,
    outbox_id    INTEGER,
    run_id       TEXT NOT NULL,
    fetched_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ig_hashtag_log (
    hashtag TEXT NOT NULL,
    used_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ig_pasted (
    permalink   TEXT PRIMARY KEY,
    caption     TEXT NOT NULL,
    hours_ago   REAL NOT NULL DEFAULT 0,
    comments_count INTEGER NOT NULL DEFAULT 0,
    account_hash TEXT NOT NULL DEFAULT '',
    pasted_at   TEXT NOT NULL,
    used        INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ig_runs (
    run_id TEXT PRIMARY KEY, at TEXT NOT NULL, source TEXT NOT NULL, funnel_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL, cost_inr REAL NOT NULL, mode TEXT NOT NULL
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def hash_handle(handle: str) -> str:
    """A salted hash, so we can honour 'one comment per account per 30 days' without storing who."""
    h = (handle or "").strip().lstrip("@").lower()
    if not h:
        return ""
    salt = os.getenv("IG_HASH_SALT", "soultied-local-salt")
    return hashlib.sha256(f"{salt}:{h}".encode()).hexdigest()[:16]


@dataclass
class InstagramPost:
    id: str
    permalink: str
    caption: str
    media_type: str            # IMAGE | VIDEO | CAROUSEL_ALBUM (reels come back as VIDEO)
    timestamp: str             # ISO 8601, UTC
    like_count: int = 0
    comments_count: int = 0
    hashtag: str = ""
    source: str = "sample"
    account_hash: str = ""     # empty when the API gives no username (hashtag search never does)
    draft_comment: str = ""    # human-written comment supplied with a real post; never auto-posted

    def as_radar_post(self) -> radar.Post:
        """Reuse the listener's classifiers: an Instagram post is a post with no title."""
        where = "@mention" if self.source == "mention" else (f"#{self.hashtag}" if self.hashtag else "instagram")
        return radar.Post(self.id, self.permalink, where, self.timestamp, "", self.caption)


# ------------------------------------------------------------------ sources
class Source(Protocol):
    name: str
    warnings: list[str]

    def fetch(self) -> list[InstagramPost]: ...


def _from_sample(d: dict, source: str, now: datetime) -> InstagramPost:
    ts = (now - timedelta(hours=float(d["hours_ago"]))).isoformat(timespec="seconds")
    return InstagramPost(d["id"], d["permalink"], d["caption"], d["media_type"], ts, int(d.get("like_count", 0)),
                         int(d.get("comments_count", 0)), d.get("hashtag", ""), source, hash_handle(d.get("handle", "")))


class SampleInstagramSource:
    """50 fictional posts and reels (data/sample_instagram.json). Times are relative to now."""
    name = "sample"

    def __init__(self, path: Path = SAMPLE_PATH, now: datetime | None = None):
        self.path, self.now, self.warnings = path, now or datetime.now(timezone.utc), []

    def fetch(self) -> list[InstagramPost]:
        data = json.loads(self.path.read_text())
        return [_from_sample(d, "sample", self.now) for d in data["posts"]]


class RealInstagramSource:
    """Real public posts in data/real_instagram.json (found 2026-12-10).

    Same shape as the sample source, but permalinks are real instagram.com
    links, timestamps are absolute (not hours_ago), no handles are stored,
    and each post carries a human-written draft_comment (max 25 words, no
    link, no Soultied mention) for the founder to copy by hand. Only 1 of
    the 5 is a clean help-seeker; the others are genuine missing-you /
    goodbye posts — see the file's _note for the honest limits."""

    name = "real"

    def __init__(self, path: Path = REAL_PATH, now: datetime | None = None):
        self.path, self.now, self.warnings = path, now or datetime.now(timezone.utc), []

    def fetch(self) -> list[InstagramPost]:
        data = json.loads(self.path.read_text())
        return [InstagramPost(d["id"], d["permalink"], d["caption"], d["media_type"], d["timestamp"],
                              int(d.get("like_count", 0)), int(d.get("comments_count", 0)),
                              d.get("hashtag", ""), "real", "", d.get("draft_comment", ""))
                for d in data["posts"]]


class MentionSource:
    """Path B: posts where someone @mentioned @soultied.app, so a reply was invited.

    Live, these arrive through Meta's webhook for the "mentions" field (then GET /{ig-user-id}?fields=
    mentioned_media.media_id(...)); that needs a public HTTPS endpoint, so the demo reads samples."""
    name = "mention"

    def __init__(self, path: Path = SAMPLE_PATH, now: datetime | None = None):
        self.path, self.now, self.warnings = path, now or datetime.now(timezone.utc), []

    def fetch(self) -> list[InstagramPost]:
        data = json.loads(self.path.read_text())
        return [_from_sample(d, "mention", self.now) for d in data.get("mentions", [])]


PERMALINK = re.compile(r"^https://(www\.)?instagram\.com/(p|reel|reels)/([A-Za-z0-9_-]{5,40})/?(\?.*)?$")


class PasteSource:
    """The founder pastes a public post's URL and caption on /instagram: the only real-data path that
    needs no API access. We store exactly what was pasted, nothing else."""
    name = "paste"

    def __init__(self, conn: sqlite3.Connection, now: datetime | None = None):
        self.conn, self.now, self.warnings = conn, now or datetime.now(timezone.utc), []
        ensure_schema(conn)

    @staticmethod
    def normalise(url: str) -> str:
        m = PERMALINK.match((url or "").strip())
        if not m:
            raise ValueError("That isn't a public Instagram post or reel link "
                             "(expected https://www.instagram.com/p/... or /reel/...).")
        kind = "reel" if m.group(2).startswith("reel") else "p"
        return f"https://www.instagram.com/{kind}/{m.group(3)}/"

    def add(self, url: str, caption: str, *, hours_ago: float = 0, comments_count: int = 0, handle: str = "") -> str:
        permalink = self.normalise(url)
        caption = (caption or "").strip()
        if len(caption) < 3:
            raise ValueError("Paste the post's caption too: the machine needs it to decide and to write.")
        self.conn.execute("INSERT OR REPLACE INTO ig_pasted (permalink, caption, hours_ago, comments_count,"
                          " account_hash, pasted_at, used) VALUES (?,?,?,?,?,?,0)",
                          (permalink, caption[:2200], max(0.0, float(hours_ago)), max(0, int(comments_count)),
                           hash_handle(handle), self.now.isoformat(timespec="seconds")))
        self.conn.commit()
        return permalink

    def fetch(self) -> list[InstagramPost]:
        rows = self.conn.execute("SELECT * FROM ig_pasted WHERE used=0 ORDER BY pasted_at").fetchall()
        self.conn.execute("UPDATE ig_pasted SET used=1 WHERE used=0")
        self.conn.commit()
        out = []
        for r in rows:
            pasted = datetime.fromisoformat(r["pasted_at"])
            ts = (pasted - timedelta(hours=r["hours_ago"])).isoformat(timespec="seconds")
            pid = "paste-" + hashlib.sha1(r["permalink"].encode()).hexdigest()[:8]
            out.append(InstagramPost(pid, r["permalink"], r["caption"], "IMAGE", ts, 0, r["comments_count"],
                                     "", "paste", r["account_hash"]))
        return out


class BudgetExceeded(RuntimeError):
    pass


class HashtagBudget:
    """Meta allows 30 unique hashtags per rolling 7 days per account. A hashtag already queried in the
    window is free to query again; a new one counts. We refuse the 31st and say why."""

    def __init__(self, conn: sqlite3.Connection, limit: int = config.IG_HASHTAG_BUDGET):
        self.conn, self.limit = conn, limit
        ensure_schema(conn)

    def used(self, now: datetime) -> set[str]:
        since = (now - timedelta(days=7)).isoformat()
        return {r[0] for r in self.conn.execute("SELECT DISTINCT hashtag FROM ig_hashtag_log WHERE used_at > ?", (since,))}

    def reserve(self, hashtag: str, now: datetime) -> None:
        tag = hashtag.lower().lstrip("#")
        used = self.used(now)
        if tag not in used and len(used) >= self.limit:
            raise BudgetExceeded(f"#{tag} would be unique hashtag {len(used) + 1} in 7 days; Meta allows "
                                 f"{self.limit}. Re-use one of the {len(used)} already queried, or wait.")
        self.conn.execute("INSERT INTO ig_hashtag_log (hashtag, used_at) VALUES (?,?)", (tag, now.isoformat()))
        self.conn.commit()


class GraphError(RuntimeError):
    pass


def _redact(text: str) -> str:
    return re.sub(r"(access_token=)[^&\s\"']+", r"\1[redacted]", str(text))


HttpGet = Callable[[str, dict], dict]


def _urllib_get(url: str, params: dict) -> dict:  # pragma: no cover - network
    with urllib.request.urlopen(url + "?" + urllib.parse.urlencode(params), timeout=20) as r:
        return json.loads(r.read().decode())


class GraphInstagramSource:
    """Official Instagram Graph API hashtag search. OFF unless IG_ACCESS_TOKEN and IG_USER_ID are set.

    Each hashtag: /ig_hashtag_search -> /{hashtag-id}/recent_media and /top_media, 50 a page, a few pages.
    429 and 5xx are retried with backoff; other 4xx stop that hashtag. The token is never logged."""
    name = "graph"
    FIELDS = "id,caption,media_type,permalink,timestamp,like_count,comments_count"

    def __init__(self, conn: sqlite3.Connection, *, token: str | None = None, user_id: str | None = None,
                 hashtags: list[str] | None = None, now: datetime | None = None, http: HttpGet | None = None,
                 pages: int = 2, sleep: Callable[[float], None] = time.sleep):
        self.conn, self.now = conn, now or datetime.now(timezone.utc)
        self.token = token if token is not None else os.getenv("IG_ACCESS_TOKEN", "").strip()
        self.user_id = user_id if user_id is not None else os.getenv("IG_USER_ID", "").strip()
        self.hashtags = hashtags or config.IG_HASHTAGS
        self.http, self.pages, self.sleep = http or _urllib_get, pages, sleep
        self.base = f"https://graph.facebook.com/{config.IG_GRAPH_VERSION}"
        self.budget, self.warnings = HashtagBudget(conn), []

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.user_id)

    def _get(self, path: str, params: dict) -> dict:
        params = {**params, "access_token": self.token}
        for attempt in range(4):
            try:
                return self.http(f"{self.base}/{path}", params)
            except urllib.error.HTTPError as exc:
                if exc.code == 429 or exc.code >= 500:
                    self.sleep(2 ** attempt)
                    continue
                raise GraphError(f"HTTP {exc.code} on {path}: {_redact(exc.reason)}") from None
            except urllib.error.URLError as exc:
                raise GraphError(f"network error on {path}: {_redact(exc.reason)}") from None
        raise GraphError(f"still rate-limited on {path} after 4 tries")

    def fetch(self) -> list[InstagramPost]:
        if not self.enabled:
            raise GraphError("IG_ACCESS_TOKEN and IG_USER_ID are not set in .env")
        out: dict[str, InstagramPost] = {}
        for tag in self.hashtags:
            try:
                self.budget.reserve(tag, self.now)
            except BudgetExceeded as exc:
                self.warnings.append(f"⚠ hashtag budget: {exc}")
                break
            try:
                found = self._get("ig_hashtag_search", {"user_id": self.user_id, "q": tag}).get("data", [])
                if not found:
                    continue
                hid = found[0]["id"]
                for edge in ("recent_media", "top_media"):
                    params, after = {"user_id": self.user_id, "fields": self.FIELDS, "limit": 50}, None
                    for _ in range(self.pages):
                        page = self._get(f"{hid}/{edge}", {**params, **({"after": after} if after else {})})
                        for m in page.get("data", []):
                            if m.get("id") and m.get("permalink") and m["id"] not in out:
                                out[m["id"]] = InstagramPost(
                                    m["id"], m["permalink"], m.get("caption") or "", m.get("media_type", "IMAGE"),
                                    _iso(m.get("timestamp")), int(m.get("like_count") or 0),
                                    int(m.get("comments_count") or 0), tag, "graph", "")
                        after = page.get("paging", {}).get("cursors", {}).get("after")
                        if not after or not page.get("paging", {}).get("next"):
                            break
            except GraphError as exc:
                self.warnings.append(f"⚠ #{tag}: {exc}")
        return list(out.values())


def _iso(ts: str | None) -> str:
    if not ts:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")
    return datetime.fromisoformat(ts.replace("+0000", "+00:00").replace("Z", "+00:00")).isoformat(timespec="seconds")


def make_source(name: str, conn: sqlite3.Connection, now: datetime | None = None) -> list[Source]:
    """Sources for a run. 'graph' degrades to sample with a warning when it can't run."""
    now = now or datetime.now(timezone.utc)
    if name == "sample":
        return [SampleInstagramSource(now=now), MentionSource(now=now)]
    if name == "real":
        return [RealInstagramSource(now=now)]
    if name == "paste":
        return [PasteSource(conn, now)]
    if name == "mention":
        return [MentionSource(now=now)]
    if name == "graph":
        return [_GraphOrSample(GraphInstagramSource(conn, now=now), now)]
    raise ValueError(f"source must be one of {SOURCES}")


class _GraphOrSample:
    name = "graph"

    def __init__(self, graph: GraphInstagramSource, now: datetime):
        self.graph, self.now, self.warnings = graph, now, graph.warnings

    def fetch(self) -> list[InstagramPost]:
        try:
            posts = self.graph.fetch()
            if posts:
                return posts
            self.warnings.append("⚠ the Graph API returned no posts; using sample data instead")
        except GraphError as exc:
            self.warnings.append(f"⚠ Graph API unavailable ({exc}); using sample data instead")
        self.name = "sample (graph fallback)"
        return SampleInstagramSource(now=self.now).fetch()


# ------------------------------------------------------------------ safety
SCHOOL = re.compile(r"(\bclass (6|7|8|9|10|11|12)\b|\b(6|7|8|9|10|11|12)th (grade|std|standard)\b|\bin school\b|"
                    r"\bschool (bf|gf|boyfriend|girlfriend)\b|\banother school\b|\btuition\b|board exams|\bteen\b)", re.I)
ABUSE = re.compile(r"(abus|toxic|hit me|cheated|restraining)", re.I)
EXPLICIT = re.compile(r"(nsfw|\b18\+|nudes?\b|spicy pics|onlyfans|sexting|\bxxx\b|🍆|🍑)", re.I)
GIVEAWAY = re.compile(r"(giveaway|tag \d+ friends|tag your|win (a|an|matching)|follow us(,| and| &)|like and share)", re.I)
AD = re.compile(r"(sponsored|paid partnership|#ad\b|download our app|try our app|use code|promo code|\d+% off|link in bio)", re.I)
NO_BRANDS = re.compile(r"(no brands?\b|no brand comments|brands? (please )?(don'?t|stay away)|no promo|no self[- ]?promo|"
                       r"no ads in (the )?comments)", re.I)
EN_WORDS = {"the", "and", "i", "you", "my", "is", "to", "a", "it", "of", "in", "for", "we", "he", "she", "with",
            "how", "so", "but", "this", "that", "me", "are", "do", "just", "our", "what", "be", "on", "at", "him", "her"}

REASONS = {
    "distress": "the poster may be in crisis: a brand never comments; a person should read it",
    "minor": "poster may be under 18 (school signs): never market to minors",
    "sad": "breakup, loss, grief or abuse: no brand comments at sad moments",
    "explicit": "explicit or adult content: a brand never comments here",
    "giveaway": "a giveaway or engagement bait",
    "ad": "an ad or another app's promotion",
    "spam": "spam",
    "no_brands": "the creator asked for no brand comments",
    "no_advice": "they asked for no advice",
    "old": f"older than {config.IG_MAX_AGE_HOURS} h: a late brand comment reads as spam",
    "non_english": "not in English: saved as a content idea, no comment",
    "off_topic": "not about long distance or doing things together",
    "recent_account": f"we already commented on this account in the last {RECOMMENT_DAYS} days",
}


def is_english(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return True
    if sum(1 for c in letters if not c.isascii()) / len(letters) > 0.15:
        return False
    words = re.findall(r"[a-z']+", text.lower())
    if len(words) < 8:                       # too short to judge: assume English
        return True
    return sum(1 for w in words if w in EN_WORDS) / len(words) >= 0.08


def hours_old(post: InstagramPost, now: datetime) -> float:
    return max(0.0, (now - datetime.fromisoformat(post.timestamp)).total_seconds() / 3600)


def commented_recently(conn: sqlite3.Connection, account_hash: str, now: datetime) -> bool:
    if not account_hash:
        return False
    since = (now - timedelta(days=RECOMMENT_DAYS)).isoformat()
    return conn.execute("SELECT 1 FROM outbox WHERE kind='ig_comment' AND status IN ('pending','approved','edited','posted')"
                        " AND json_extract(meta_json,'$.account_hash')=?"
                        " AND COALESCE(json_extract(meta_json,'$.drafted_at'), created_at) >= ? LIMIT 1",
                        (account_hash, since)).fetchone() is not None


def ig_safety(conn: sqlite3.Connection, post: InstagramPost, sig: radar.Signal, now: datetime) -> tuple[str, str, str] | None:
    """Return (action, reason_key, reason) if this post must not get a comment, else None.
    Order matters: the most protective reason wins."""
    t = post.caption
    checks = [
        ("distress", "distress" in sig.flags),
        ("minor", "minor" in sig.flags or bool(SCHOOL.search(t))),
        ("sad", "sad_moment" in sig.flags or bool(ABUSE.search(t))),
        ("explicit", bool(EXPLICIT.search(t))),
        ("giveaway", bool(GIVEAWAY.search(t))),
        ("ad", bool(AD.search(t))),
        ("spam", "spam" in sig.flags),
        ("no_brands", bool(NO_BRANDS.search(t))),
        ("no_advice", "no_advice" in sig.flags),
        ("old", hours_old(post, now) > config.IG_MAX_AGE_HOURS),
    ]
    for key, hit in checks:
        if hit:
            return "skipped", key, REASONS[key]
    if not is_english(t):
        return "content_idea", "non_english", REASONS["non_english"]
    if sig.intent == "not_relevant" and post.source != "mention":
        # A real post with a human-written draft was vetted by a person, not
        # by the keyword classifier: short Instagram captions rarely contain
        # the classifier's words, so "not_relevant" here means "no keyword
        # signal", not "not about long distance". All other safety checks
        # above still apply, and the draft is shown, never auto-posted.
        if post.draft_comment:
            return None
        return "skipped", "off_topic", REASONS["off_topic"]
    if commented_recently(conn, post.account_hash, now):
        return "skipped", "recent_account", REASONS["recent_account"]
    return None


# ------------------------------------------------------------------ scoring
PAIN = re.compile(r"(\?|how do|tips|ideas|what helped|hard|miss|lonely|drift|out of sync|time zone|time difference|struggl)", re.I)


@dataclass
class Score:
    relevance: float
    freshness: float
    conversation: float

    @property
    def total(self) -> float:
        return round(0.55 * self.relevance + 0.25 * self.freshness + 0.20 * self.conversation, 3)


def score_post(post: InstagramPost, sig: radar.Signal, now: datetime) -> Score:
    fresh = max(0.0, 1 - hours_old(post, now) / config.IG_MAX_AGE_HOURS)
    talk = min(1.0, math.log1p(max(0, post.comments_count)) / math.log1p(300))
    conv = 0.6 * talk + 0.4 * (1.0 if PAIN.search(post.caption) else 0.0)
    return Score(round(sig.score, 3), round(fresh, 3), round(conv, 3))


# ------------------------------------------------------------------ the run
@dataclass
class IGResult:
    post: InstagramPost
    signal: radar.Signal
    action: str
    reason: str
    reason_key: str = ""
    score: Score | None = None
    outbox_id: int | None = None
    drafts: dict[str, Draft] = field(default_factory=dict)
    recommended: str = ""


@dataclass
class RunReport:
    run_id: str
    source: str
    results: list[IGResult]
    funnel: dict[str, int]
    agreement: dict
    cost_inr: float
    warnings: list[str]
    mode: str


class _Meter:
    """Counts what the classifier spends (radar's classifier doesn't bill), so the run cost is complete."""

    def __init__(self, writer: Writer):
        self._w, self.usd = writer, 0.0

    def __getattr__(self, name):
        return getattr(self._w, name)

    def call(self, *, model: str, system: str, prompt: str, max_tokens: int):
        out = self._w.call(model=model, system=system, prompt=prompt, max_tokens=max_tokens)
        if out:
            self.usd += ai._cost(model, out[1], out[2])
        return out


def product_fits(res: IGResult) -> bool:
    """Mention the reel only where it truly fits: they're starting out, want to do things together,
    are at a clear moment, or tagged us. For someone mid-struggle, kindness alone comes first."""
    return (res.post.source == "mention" or res.signal.intent in ("going_ldr", "watch_together")
            or res.signal.moment != "none")


def drafted_today(conn: sqlite3.Connection, now: datetime) -> int:
    day = now.date().isoformat()
    return conn.execute("SELECT COUNT(*) FROM outbox WHERE kind='ig_comment' AND status != 'skipped'"
                        " AND substr(created_at,1,10)=?", (day,)).fetchone()[0]


def withdraw_pending(conn: sqlite3.Connection, reason: str = "superseded by a fresh Instagram run") -> int:
    rows = conn.execute("SELECT id FROM outbox WHERE status='pending' AND kind='ig_comment'").fetchall()
    for r in rows:
        inbox.skip(conn, r[0], reason)
    return len(rows)


def run(conn: sqlite3.Connection, source: str = "sample", *, top_percent: float | None = None,
        daily_cap: int | None = None, writer: Writer | None = None, classifier=None,
        now: datetime | None = None, workers: int = 8, fresh: bool = False,
        sources: list[Source] | None = None, progress: Callable[[str, int, int], None] | None = None) -> RunReport:
    ensure_schema(conn)
    now = now or datetime.now(timezone.utc)
    top_percent = config.IG_TOP_PERCENT if top_percent is None else top_percent
    daily_cap = config.IG_DAILY_CAP if daily_cap is None else daily_cap
    writer = writer or Writer()
    meter = _Meter(writer)
    classifier = classifier or (radar.KeywordClassifier(now) if writer.dry_run else radar.LLMClassifier(meter, now))
    tick = progress or (lambda stage, i, n: None)
    run_id = "ig-" + now.strftime("%Y%m%d-%H%M%S")

    cutoff = (now - timedelta(days=RETENTION_DAYS)).isoformat()
    conn.execute("DELETE FROM ig_posts WHERE fetched_at < ?", (cutoff,))
    if fresh:
        conn.execute("DELETE FROM ig_posts")
        withdraw_pending(conn)
    seen = {r[0] for r in conn.execute("SELECT permalink FROM ig_posts")}

    srcs = sources or make_source(source, conn, now)
    posts: list[InstagramPost] = []
    for s in srcs:
        posts += s.fetch()
    warnings = [w for s in srcs for w in s.warnings]
    src_name = "+".join(s.name for s in srcs)
    posts = [p for p in posts if p.permalink not in seen]          # never comment twice on one post

    done = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        signals = []
        for sig in pool.map(lambda p: classifier.classify(p.as_radar_post()), posts):
            done += 1
            tick("labelling posts", done, len(posts))
            signals.append(sig)

    results: list[IGResult] = []
    candidates: list[IGResult] = []
    for post, sig in zip(posts, signals):
        res = IGResult(post, sig, "", "", score=score_post(post, sig, now))
        blocked = ig_safety(conn, post, sig, now)
        if blocked:
            res.action, res.reason_key, res.reason = blocked
        else:
            res.action = "candidate"
            candidates.append(res)
        results.append(res)

    # Mentions first: they invited a reply. Then hashtag posts by score; likes only break ties,
    # so we don't just chase big accounts.
    candidates.sort(key=lambda r: (r.post.source != "mention", -r.score.total, -r.post.like_count, r.post.id))
    fetched_hashtag = sum(1 for p in posts if p.source != "mention")
    target = math.ceil(top_percent / 100 * fetched_hashtag) if fetched_hashtag else 0
    room = max(0, daily_cap - drafted_today(conn, now))
    per_intent_cap = max(1, (target + sum(1 for c in candidates if c.post.source == "mention")) // 2)
    picked: list[IGResult] = []
    per_intent: dict[str, int] = {}
    hashtag_picked = 0
    for i, res in enumerate(candidates, 1):
        mention = res.post.source == "mention"
        if len(picked) >= room:
            res.action, res.reason = "watched", f"rank {i}: today's cap of {daily_cap} comments is reached"
        elif not mention and hashtag_picked >= target:
            res.action, res.reason = "watched", f"rank {i}: outside today's top {top_percent:g}% ({target} posts)"
        elif per_intent.get(res.signal.intent, 0) >= per_intent_cap and not res.post.draft_comment:
            # Human-vetted real posts are exempt from the mix limit: they were
            # chosen one by one, not pulled by the classifier, so "not relevant"
            # (no keyword signal) must not cap them at half the day's comments.
            res.action, res.reason = ("watched", f"rank {i}: mix limit, at most half of today's comments "
                                                 f"for '{res.signal.intent.replace('_', ' ')}'")
        else:
            picked.append(res)
            per_intent[res.signal.intent] = per_intent.get(res.signal.intent, 0) + 1
            hashtag_picked += 0 if mention else 1

    # Two drafts per picked post, in parallel; database writes stay on this thread.
    # A real post with a supplied draft_comment uses that text for both
    # variants (soft = the comment; the reel variant is the same text, so no
    # product push is invented for it). The brand rules are still checked.
    jobs = [(res, v) for res in picked for v in ("soft", "reel")]

    def _draft(job):
        res, variant = job
        if res.post.draft_comment:
            text = res.post.draft_comment
            return ai.Draft("ig_comment", text, "supplied",
                            brand.rules_check(text, "ig_comment", res.post.caption),
                            attempts=[{"step": "supplied_draft", "passed": True}])
        key = "mention" if res.post.source == "mention" else res.signal.intent
        return writer.write("ig_comment", {"caption": res.post.caption[:800], "intent": key,
                                           "moment": res.signal.moment, "variant": variant,
                                           "media_type": "reel" if res.post.media_type == "VIDEO" else res.post.media_type.lower()})
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for n, ((res, variant), d) in enumerate(zip(jobs, pool.map(_draft, jobs)), 1):
            tick("drafting comments", n, len(jobs))
            res.drafts[variant] = d

    for rank, res in enumerate(picked, 1):
        # Supplied drafts are kind comments only: never recommend the reel variant.
        res.recommended = "soft" if res.post.draft_comment else ("reel" if product_fits(res) else "soft")
        main, other = res.drafts[res.recommended], res.drafts["soft" if res.recommended == "reel" else "reel"]
        main.cost_usd += other.cost_usd          # the inbox shows what this post cost, both drafts
        other_cost = other.cost_usd
        path = res.post.source if res.post.source in ("mention", "paste") else "hashtag"
        why = (f"{res.signal.intent.replace('_', ' ')}"
               f"{'' if res.signal.moment == 'none' else ', ' + res.signal.moment.replace('_', ' ')}"
               f" · score {res.score.total:.2f} · {res.signal.reason}")
        meta = {"source": "instagram", "path": path, "permalink": res.post.permalink, "hashtag": res.post.hashtag,
                "media_type": res.post.media_type, "caption": res.post.caption[:600], "intent": res.signal.intent,
                "moment": res.signal.moment, "score": res.score.total,
                "breakdown": {"relevance": res.score.relevance, "freshness": res.score.freshness,
                              "conversation": res.score.conversation},
                "account_hash": res.post.account_hash, "recommended": res.recommended,
                "drafted_at": now.isoformat(timespec="seconds"),   # the run's clock, so the 30-day rule works in simulations
                "variants": {k: {"text": d.text, "passed": d.verdict.passed, "reasons": d.verdict.reasons,
                                 "mode": d.mode} for k, d in res.drafts.items()},
                "can_send_via_api": path == "mention", "video": VIDEO_URL, "run_id": run_id,
                "other_variant_cost_usd": round(other_cost, 6)}
        res.outbox_id = inbox.submit(conn, main, target=res.post.permalink, why=why, meta=meta)
        res.action, res.reason = "drafted", (f"{'mention' if path == 'mention' else 'rank ' + str(rank)}: "
                                             f"2 drafts, '{res.recommended}' suggested, waiting for approval")

    stamp = now.isoformat(timespec="seconds")
    for r in results:
        s = r.score or Score(0, 0, 0)
        conn.execute("INSERT OR REPLACE INTO ig_posts (permalink, post_id, source, hashtag, media_type, created_at,"
                     " caption, like_count, comments_count, account_hash, intent, moment, base_intent, ai_used,"
                     " relevance, freshness, conversation, score, action, reason, outbox_id, run_id, fetched_at)"
                     " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (r.post.permalink, r.post.id, r.post.source, r.post.hashtag, r.post.media_type, r.post.timestamp,
                      r.post.caption, r.post.like_count, r.post.comments_count, r.post.account_hash,
                      r.signal.intent, r.signal.moment, r.signal.base_intent or r.signal.intent, int(r.signal.ai_used),
                      s.relevance, s.freshness, s.conversation, s.total, r.action, r.reason, r.outbox_id, run_id, stamp))
        conn.execute("INSERT INTO decisions (at, trigger, action, reason) VALUES (?,?,?,?)",
                     (stamp, "instagram", r.action, f"{r.post.source} {r.post.id}: {r.reason}"))

    funnel = {"fetched": len(results),
              "ldr": sum(1 for r in results if r.signal.intent != "not_relevant"),
              "safe": sum(1 for r in results if r.action in ("drafted", "watched")),
              "top": len(picked), "drafted": sum(1 for r in results if r.outbox_id)}
    cost_usd = meter.usd + sum(d.cost_usd for r in picked for k, d in r.drafts.items() if k == r.recommended)
    cost_inr = round(cost_usd * ai.USD_TO_INR, 2)
    if writer.api_error:
        warnings.append(f"⚠ AI provider failed, safe templates used: {_redact(writer.api_error)}")
    mode = "dry-run" if writer.dry_run and not writer.api_error else ("live → template fallback" if writer.api_error else f"live ({writer.provider})")
    conn.execute("INSERT OR REPLACE INTO ig_runs (run_id, at, source, funnel_json, warnings_json, cost_inr, mode)"
                 " VALUES (?,?,?,?,?,?,?)", (run_id, stamp, src_name, json.dumps(funnel), json.dumps(warnings), cost_inr, mode))
    conn.commit()
    order = {"drafted": 0, "watched": 1, "content_idea": 2, "skipped": 3}
    results.sort(key=lambda r: (order[r.action], -(r.score.total if r.score else 0), r.post.id))
    return RunReport(run_id, src_name, results, funnel, radar.agreement(results), cost_inr, warnings, mode)


def live_funnel(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    """The funnel strip including what happened after the run (approved, posted)."""
    row = conn.execute("SELECT funnel_json FROM ig_runs WHERE run_id=?", (run_id,)).fetchone()
    f = json.loads(row[0]) if row else {}
    ids = [r[0] for r in conn.execute("SELECT outbox_id FROM ig_posts WHERE run_id=? AND outbox_id IS NOT NULL", (run_id,))]
    st = [r[0] for r in conn.execute(f"SELECT status FROM outbox WHERE id IN ({','.join('?' * len(ids))})", ids)] if ids else []
    f["approved"] = sum(1 for s in st if s in ("approved", "edited", "posted"))
    f["posted"] = sum(1 for s in st if s == "posted")
    return f


# ------------------------------------------------------------- after approval
def mark_posted(conn: sqlite3.Connection, item_id: int) -> sqlite3.Row:
    """The founder says 'I posted it'. Hashtag and pasted posts are always posted by hand (the API can't).
    Mention replies (path B) can go through the API; they stay simulated unless IG_SEND_ENABLED=1."""
    row = inbox.get(conn, item_id)
    meta = json.loads(row["meta_json"] or "{}")
    if row["kind"] != "ig_comment":
        raise inbox.TransitionError(f"item #{item_id} isn't an Instagram comment")
    if meta.get("path") == "mention":
        if config.IG_SEND_ENABLED:                      # pragma: no cover - network
            send_mention_reply(meta, row["draft"])
            return inbox.mark_posted(conn, item_id, "sent via the Instagram API (reply to an @mention)")
        return inbox.mark_posted(conn, item_id, "posted (simulated): can be sent via the API when IG_SEND_ENABLED=1")
    return inbox.mark_posted(conn, item_id, "posted by hand on Instagram by the founder")


def send_mention_reply(meta: dict, text: str) -> None:  # pragma: no cover - network
    """POST /{ig-user-id}/mentions with media_id (and comment_id when replying to a comment)."""
    token, user_id = os.getenv("IG_ACCESS_TOKEN", ""), os.getenv("IG_USER_ID", "")
    if not (token and user_id and meta.get("media_id")):
        raise GraphError("mention replies need IG_ACCESS_TOKEN, IG_USER_ID and the mention's media_id")
    data = urllib.parse.urlencode({"media_id": meta["media_id"], "message": text, "access_token": token}).encode()
    url = f"https://graph.facebook.com/{config.IG_GRAPH_VERSION}/{user_id}/mentions"
    try:
        urllib.request.urlopen(urllib.request.Request(url, data=data, method="POST"), timeout=20).read()
    except urllib.error.HTTPError as exc:
        raise GraphError(f"HTTP {exc.code}: {_redact(exc.reason)}") from None
