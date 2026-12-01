"""Went-quiet prediction: spot a couple drifting BEFORE the fire goes out, so Stage 3 can send one gentle,
low-effort bring-back letter while it still helps.

What it predicts
    For a couple who showed up together at least once in the last 7 days (the fire is still warm):
    the chance they will have NO shared day in the next 7 days (the case's `went_quiet`).

How
    7 behaviour features from their own events (no message content, no personal data) -> a logistic
    regression, written in plain Python (no new dependencies), fitted with Newton's method + L2.
    Simple on purpose: every weight can be read and explained, and it runs anywhere for free.

Trained on what
    Soultied has no real couple-level history in this repo, so the model is trained and evaluated on
    SIMULATED couples (`simulate`) whose behaviour is described below and stated on /quiet. It is a
    working pipeline with an honest placeholder dataset: retrain on real events once there are a few
    hundred seated couples (`python -m scripts.quiet train --from-events`) and check calibration monthly.

How it's used (grow.py)
    Risk >= the model's threshold -> one bring-back letter to each partner who consented, through the
    same rules gate (quiet hours, approval, once per 14 days). The letter never mentions a prediction,
    never says who has been less active, never guilts: it offers one small thing to do together.
"""
from __future__ import annotations

import json
import math
import random
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import awake, config

MODEL_PATH = config.DATA_DIR / "quiet_model.json"
SHOW_UP = ("letter_opened", "movie_night")
HORIZON = 7                       # "quiet" = no shared day in the next 7 days
FEATURES = [
    ("days_since_both", "days since you both showed up (out of 7)"),
    ("both_7", "share of the last 7 days you both showed up"),
    ("both_prev7", "share of the 7 days before that"),
    ("balance", "how even the two of you are (1 = equal)"),
    ("streak", "current fire streak (out of 14)"),
    ("movies_14", "movie nights in the last 14 days (out of 4)"),
    ("overlap", "hours you're both awake (out of 6)"),
]
NAMES = [f for f, _ in FEATURES]


# ------------------------------------------------------------------ features
@dataclass
class Day:
    a: bool
    b: bool
    movie: bool = False

    @property
    def both(self) -> bool:
        return self.a and self.b


def features(days: list[Day], overlap_hours: float) -> list[float]:
    """Features as of the end of the last day in `days` (oldest first). Pure function, used for both
    simulated and live couples, so training and serving can't drift apart."""
    last7, prev7, last14 = days[-7:], days[-14:-7], days[-14:]
    since = 0
    for d in reversed(days):
        if d.both:
            break
        since += 1
    streak = 0
    for d in reversed(days):
        if not d.both:
            break
        streak += 1
    a7, b7 = sum(d.a for d in last7), sum(d.b for d in last7)
    both7 = sum(d.both for d in last7) / 7
    bothp = (sum(d.both for d in prev7) / 7) if prev7 else both7
    return [
        min(since, 7) / 7,
        both7,
        bothp,
        (min(a7, b7) / max(a7, b7)) if max(a7, b7) else 1.0,
        min(streak, 14) / 14,
        min(sum(d.movie for d in last14), 4) / 4,
        min(max(overlap_hours, 0.0), 6.0) / 6,
    ]


def warm(days: list[Day]) -> bool:
    """The fire is still warm: at least one shared day in the last 7. Only then do we predict."""
    return any(d.both for d in days[-7:])


# ---------------------------------------------------------------- simulation
def simulate(n: int = 2000, days: int = 60, seed: int = 7) -> list[tuple[list[Day], float, dict]]:
    """Simulated couples. Assumptions (stated on /quiet, change them here):
      * each person shows up on a given day with their own base rate, 60-95%;
      * showing up is contagious: if one does, the other is more likely to that day;
      * 25-55% of couples start to drift at a random day (more likely with little awake overlap);
        drift is usually one-sided (70%) and decays that person's rate by 5-25% a day;
      * movie nights happen on some shared days, more often with more overlap;
      * random bad weeks (a trip, exams) lower both rates for 3-6 days without drift."""
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        overlap = rng.choice([0.5, 1, 1.5, 2, 3, 4, 5, 6])
        pa, pb = rng.uniform(0.6, 0.95), rng.uniform(0.6, 0.95)
        drifts = rng.random() < 0.25 + 0.30 * (1 - overlap / 6)
        d0, rate = rng.randint(12, 48), rng.uniform(0.05, 0.25)
        who = rng.choices(["a", "b", "both"], weights=[35, 35, 30])[0]
        bad = set()
        if rng.random() < 0.3:
            s = rng.randint(5, 50)
            bad = set(range(s, s + rng.randint(3, 6)))
        hist = []
        for t in range(days):
            fa = fb = 1.0
            if drifts and t >= d0:
                f = math.exp(-rate * (t - d0))
                fa = f if who in ("a", "both") else 1.0
                fb = f if who in ("b", "both") else 1.0
            dip = 0.6 if t in bad else 1.0
            a = rng.random() < pa * fa * dip
            b = rng.random() < min(1.0, pb * fb * dip + (0.08 if a else -0.05))
            movie = a and b and rng.random() < 0.08 + 0.05 * overlap / 6 * 2
            hist.append(Day(a, b, movie))
        out.append((hist, overlap, {"drifts": drifts, "d0": d0, "who": who}))
    return out


def snapshots(hist: list[Day], overlap: float, step: int = 2, start: int = 14):
    """(features, label, t) for each warm day t with a full 7-day future."""
    for t in range(start, len(hist) - HORIZON, step):
        past = hist[: t + 1]
        if not warm(past):
            continue
        label = int(not any(d.both for d in hist[t + 1 : t + 1 + HORIZON]))
        yield features(past, overlap), label, t


# -------------------------------------------------------------------- model
def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-z)) if z > -35 else 0.0


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (the matrices here are 10 x 10)."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        for r in range(c + 1, n):
            f = m[r][c] / m[c][c]
            for k in range(c, n + 1):
                m[r][k] -= f * m[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][k] * x[k] for k in range(r + 1, n))) / m[r][r]
    return x


def fit(X: list[list[float]], y: list[int], l2: float = 1.0, iters: int = 12):
    """Logistic regression by Newton's method (IRLS). Returns (means, stds, weights incl. intercept)."""
    k = len(X[0])
    mean = [sum(r[j] for r in X) / len(X) for j in range(k)]
    std = [math.sqrt(sum((r[j] - mean[j]) ** 2 for r in X) / len(X)) or 1.0 for j in range(k)]
    Z = [[1.0] + [(r[j] - mean[j]) / std[j] for j in range(k)] for r in X]
    w = [0.0] * (k + 1)
    for _ in range(iters):
        g = [0.0] * (k + 1)
        H = [[0.0] * (k + 1) for _ in range(k + 1)]
        for z, t in zip(Z, y):
            p = _sigmoid(sum(wi * zi for wi, zi in zip(w, z)))
            e, v = t - p, p * (1 - p)
            for i in range(k + 1):
                g[i] += e * z[i]
                vi = v * z[i]
                for j in range(i, k + 1):
                    H[i][j] += vi * z[j]
        for i in range(k + 1):
            for j in range(i):
                H[i][j] = H[j][i]
            if i:
                g[i] -= l2 * w[i]
                H[i][i] += l2
        step = _solve(H, g)
        w = [wi + si for wi, si in zip(w, step)]
        if max(abs(s) for s in step) < 1e-6:
            break
    return mean, std, w


@dataclass
class Model:
    mean: list[float]
    std: list[float]
    w: list[float]
    threshold: float
    metrics: dict
    trained_on: dict

    def risk(self, x: list[float]) -> float:
        z = self.w[0] + sum(wi * (xi - m) / s for wi, xi, m, s in zip(self.w[1:], x, self.mean, self.std))
        return _sigmoid(z)

    def drivers(self, x: list[float], top: int = 3) -> list[tuple[str, float]]:
        """Which features push this couple's risk up the most (weight x standardised value)."""
        c = [(NAMES[i], self.w[i + 1] * (x[i] - self.mean[i]) / self.std[i]) for i in range(len(x))]
        return sorted((t for t in c if t[1] > 0), key=lambda t: -t[1])[:top]

    def to_json(self) -> dict:
        return {"features": NAMES, "mean": self.mean, "std": self.std, "weights": self.w,
                "threshold": self.threshold, "metrics": self.metrics, "trained_on": self.trained_on}

    @classmethod
    def from_json(cls, d: dict) -> "Model":
        if d.get("features") != NAMES:
            raise ValueError("model was trained on a different feature list; retrain it")
        return cls(d["mean"], d["std"], d["weights"], d["threshold"], d["metrics"], d["trained_on"])


def auc(scores: list[float], labels: list[int]) -> float:
    """Area under the ROC curve via ranks (ties averaged)."""
    pairs = sorted(zip(scores, labels))
    ranks, i = [0.0] * len(pairs), 0
    while i < len(pairs):
        j = i
        while j + 1 < len(pairs) and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        for k in range(i, j + 1):
            ranks[k] = (i + j) / 2 + 1
        i = j + 1
    pos = sum(l for _, l in pairs)
    neg = len(pairs) - pos
    if not pos or not neg:
        return 0.5
    return (sum(r for r, (_, l) in zip(ranks, pairs) if l) - pos * (pos + 1) / 2) / (pos * neg)


def _pr(scores, labels, thr):
    tp = sum(1 for s, l in zip(scores, labels) if s >= thr and l)
    fp = sum(1 for s, l in zip(scores, labels) if s >= thr and not l)
    fn = sum(1 for s, l in zip(scores, labels) if s < thr and l)
    return (tp / (tp + fp) if tp + fp else 0.0), (tp / (tp + fn) if tp + fn else 0.0), tp + fp


def baseline_score(x: list[float]) -> float:
    """The rule a founder would write by hand: the longer since a shared day, the riskier."""
    return x[0]


def train(n: int = 2000, seed: int = 7, target_precision: float = 0.5) -> Model:
    couples = simulate(n, seed=seed)
    split = int(n * 0.7)
    tr = [s for h, o, _ in couples[:split] for s in snapshots(h, o)]
    te = [s for h, o, _ in couples[split:] for s in snapshots(h, o)]
    mean, std, w = fit([x for x, _, _ in tr], [y for _, y, _ in tr])
    m = Model(mean, std, w, 0.5, {}, {})
    scores = [m.risk(x) for x, _, _ in te]
    labels = [y for _, y, _ in te]
    # Threshold: the lowest that keeps precision >= target, so most letters go to couples who need them.
    thr = 0.5
    for t in [i / 100 for i in range(5, 96)]:
        p, r, k = _pr(scores, labels, t)
        if p >= target_precision and k >= 20:
            thr = t
            break
    p, r, flagged = _pr(scores, labels, thr)
    base = [baseline_score(x) for x, _, _ in te]
    bp, br, _ = _pr(base, labels, 2 / 7)              # the hand rule: 2+ days without a shared day
    early = lead_times(m, couples[split:], thr)
    m.threshold = thr
    m.metrics = {
        "auc": round(auc(scores, labels), 3), "baseline_auc": round(auc(base, labels), 3),
        "precision": round(p, 3), "recall": round(r, 3), "flagged": flagged,
        "baseline_rule": "2+ days without a shared day", "baseline_precision": round(bp, 3), "baseline_recall": round(br, 3),
        "test_snapshots": len(te), "positive_rate": round(sum(labels) / len(labels), 3), **early,
    }
    m.trained_on = {"data": "simulated couples (see quiet.simulate)", "couples": n, "seed": seed,
                    "train_couples": split, "test_couples": n - split, "train_snapshots": len(tr),
                    "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    return m


def lead_times(m: Model, couples, thr: float) -> dict:
    """For test couples that went quiet: were they flagged while still warm, and how many days before
    their last shared day? Daily scoring, as the machine would do it."""
    caught, leads, went = 0, [], 0
    for hist, overlap, _ in couples:
        onset = next((t for t in range(14, len(hist) - HORIZON)
                      if hist[t].both and not any(d.both for d in hist[t + 1 : t + 1 + HORIZON])), None)
        if onset is None:
            continue
        went += 1
        flag = next((t for t in range(14, onset + 1) if warm(hist[: t + 1]) and m.risk(features(hist[: t + 1], overlap)) >= thr), None)
        if flag is not None:
            caught += 1
            leads.append(onset - flag)
    leads.sort()
    return {"went_quiet_couples": went, "caught_before_quiet": round(caught / went, 3) if went else 0.0,
            "median_days_warning": leads[len(leads) // 2] if leads else 0}


# --------------------------------------------------------------- persistence
_cache: dict = {}


def save(m: Model, path: Path = MODEL_PATH) -> None:
    path.write_text(json.dumps(m.to_json(), indent=1))
    _cache.clear()


def load(path: Path = MODEL_PATH) -> Model:
    """The trained model, or a fresh one trained (and saved) on first use."""
    key = str(path)
    if key not in _cache:
        try:
            _cache[key] = Model.from_json(json.loads(path.read_text()))
        except (FileNotFoundError, ValueError, KeyError, json.JSONDecodeError):
            m = train(n=800)
            try:
                save(m, path)
            except OSError:
                pass
            _cache[key] = m
    return _cache[key]


# ------------------------------------------------------------------- serving
def live_days(conn: sqlite3.Connection, place_id: str, a_id: str, b_id: str, tz: str, at: datetime,
              n: int = 21) -> list[Day]:
    """The couple's last `n` days (owner's calendar), oldest first, from real events."""
    z = ZoneInfo(tz)
    a, b, mv = set(), set(), set()
    for e in conn.execute(f"SELECT event, user_id, at FROM events WHERE place_id=? AND event IN ({','.join('?' * len(SHOW_UP))})",
                          (place_id, *SHOW_UP)):
        d = datetime.fromisoformat(e["at"]).astimezone(z).date()
        (a if e["user_id"] == a_id else b if e["user_id"] == b_id else set()).add(d)
        if e["event"] == "movie_night":
            mv.add(d)
    today = at.astimezone(z).date()
    return [Day(d in a, d in b, d in mv) for d in (today - timedelta(days=i) for i in range(n - 1, -1, -1))]


def overlap_hours(tz_a: str, tz_b: str, day: date | None = None) -> float:
    return awake.overlap(tz_a, tz_b, day=day).total_minutes / 60


@dataclass
class Assessment:
    risk: float
    at_risk: bool
    warm: bool
    drivers: list[tuple[str, float]]
    x: list[float]


def assess(conn: sqlite3.Connection, place_id: str, owner, partner, at: datetime, model: Model | None = None) -> Assessment:
    m = model or load()
    days = live_days(conn, place_id, owner["user_id"], partner["user_id"], owner["timezone"], at)
    x = features(days, overlap_hours(owner["timezone"], partner["timezone"], at.date()))
    r = m.risk(x)
    is_warm = warm(days)
    return Assessment(round(r, 3), is_warm and r >= m.threshold, is_warm, m.drivers(x), x)
