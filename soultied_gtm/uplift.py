"""Smarter nudges: send an empty-seat nudge only where it is likely to CHANGE the outcome.

The question is not "will this partner join?" but "how much more likely are they to join IF we nudge?"
That difference is the uplift. Four kinds of owner, in the usual uplift language:
  persuadable     the nudge helps                         -> nudge
  sure thing      they'd send and the partner would join anyway  -> save the message (and goodwill)
  lost cause      it won't happen either way              -> save the message
  do-not-disturb  nudging makes it LESS likely (nagging)  -> never nudge

How
    A T-learner: two logistic regressions (quiet.fit, plain Python), one on nudged places and one on
    not-nudged places, each predicting "partner joined within 7 days". Uplift = p(nudged) - p(not nudged).
    Uplift can only be learned from a randomised comparison, so the training data is a (simulated)
    experiment where half the places got the nudge. In production the same comes from the exploration
    share below: a few places are nudged at random, so the model can be retrained and checked honestly.

Rollout (config NUDGE_POLICY)
    shadow  (default) score every nudge and log what the policy WOULD do, but send as before.
    on      skip nudges with predicted uplift below the threshold, except a random 10% kept for learning.
    off     don't score.

Trained on what
    Simulated places (`simulate`), because the repo has no real nudge experiment. The assumptions are
    written there and on /uplift. Because the simulation knows each place's TRUE uplift, the evaluation
    can say exactly how much of the real benefit a policy keeps, which a real dataset never can.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import config, quiet

MODEL_PATH = config.DATA_DIR / "uplift_model.json"
POLICY = os.getenv("NUDGE_POLICY", "shadow").lower()          # shadow | on | off
EXPLORE_SHARE = 0.10                                           # of would-be skips, still nudged (randomised)
FEATURES = [
    ("seat_2", "nudge 2: shared, not opened"),
    ("seat_3", "nudge 3: last nudge"),
    ("decorated", "decorated the card (invested)"),
    ("word_of_mouth", "came by word of mouth"),
    ("product_hunt", "came from Product Hunt"),
    ("opened", "partner opened the invite"),
    ("overlap", "hours both awake (out of 6)"),
    ("tz_known", "partner's time zone known"),
    ("push", "allowed in-app notifications"),
    ("evening", "it's evening for the owner"),
    ("nag_risk", "a third nudge, by email, after the partner opened"),
]
NAMES = [n for n, _ in FEATURES]
SOURCES = ["search", "instagram", "reddit", "product_hunt", "direct"]
SOURCE_SHARE = [0.28, 0.21, 0.17, 0.14, 0.20]                  # the case's mix


# ---------------------------------------------------------------- simulation
def _truth(x: dict) -> tuple[float, float]:
    """(join chance without a nudge, uplift from the nudge) for a simulated place. The assumptions:
    invested, word-of-mouth owners mostly send anyway (sure things, small uplift); Product Hunt
    browsers rarely follow through (lost causes); a nudge helps most when the owner hasn't decided yet,
    the card is plain and the time-zone gap makes 'when to send' hard (persuadables); a third nudge to
    someone whose partner already opened and didn't join, by email, reads as nagging (do-not-disturb)."""
    base = (0.30 + 0.22 * x["decorated"] + 0.14 * x["word_of_mouth"] - 0.16 * x["product_hunt"]
            + 0.08 * x["overlap"] + 0.10 * x["opened"] - 0.06 * x["seat_2"] - 0.10 * x["seat_3"])
    tau = (0.05 + 0.10 * (1 - x["decorated"]) + 0.06 * (1 - x["overlap"]) - 0.08 * x["word_of_mouth"]
           - 0.06 * x["product_hunt"] + 0.03 * x["evening"] + 0.02 * x["push"] - 0.05 * x["seat_3"]
           - 0.09 * (x["seat_3"] * x["opened"] * (1 - x["push"])) - 0.04 * x["decorated"] * x["word_of_mouth"])
    base = min(0.95, max(0.02, base))
    tau = max(-base + 0.01, min(0.95 - base, tau))
    return base, tau


def _random_place(rng: random.Random) -> dict:
    trig = rng.choices(["seat_1", "seat_2", "seat_3"], weights=[50, 30, 20])[0]
    src = rng.choices(SOURCES, weights=SOURCE_SHARE)[0]
    tz_known = rng.random() < 0.85
    x = {"seat_2": float(trig == "seat_2"), "seat_3": float(trig == "seat_3"),
            "decorated": float(rng.random() < 0.55), "word_of_mouth": float(src == "direct"),
            "product_hunt": float(src == "product_hunt"),
            "opened": float(trig == "seat_3" and rng.random() < 0.5),
            "overlap": (rng.choice([0.5, 1, 1.5, 2, 3, 4, 5, 6]) / 6) if tz_known else 0.5,
            "tz_known": float(tz_known), "push": float(rng.random() < 0.4), "evening": float(rng.random() < 0.35)}
    x["nag_risk"] = x["seat_3"] * x["opened"] * (1 - x["push"])
    return x


def simulate(n: int = 8000, seed: int = 11):
    """A randomised experiment: each place nudged with probability 1/2. Returns rows of
    (features list, nudged 0/1, joined 0/1, true uplift)."""
    rng = random.Random(seed)
    rows = []
    for _ in range(n):
        x = _random_place(rng)
        base, tau = _truth(x)
        t = int(rng.random() < 0.5)
        y = int(rng.random() < base + t * tau)
        rows.append(([x[k] for k in NAMES], t, y, tau))
    return rows


# --------------------------------------------------------------------- model
@dataclass
class Model:
    treated: dict
    control: dict
    threshold: float
    metrics: dict
    trained_on: dict

    @staticmethod
    def _p(part: dict, x: list[float]) -> float:
        w, m, s = part["w"], part["mean"], part["std"]
        return quiet._sigmoid(w[0] + sum(wi * (xi - mi) / si for wi, xi, mi, si in zip(w[1:], x, m, s)))

    def predict(self, x: list[float]) -> tuple[float, float, float]:
        """(join chance if nudged, if not, uplift)."""
        p1, p0 = self._p(self.treated, x), self._p(self.control, x)
        return p1, p0, p1 - p0

    def to_json(self) -> dict:
        return {"features": NAMES, "treated": self.treated, "control": self.control, "threshold": self.threshold,
                "metrics": self.metrics, "trained_on": self.trained_on}

    @classmethod
    def from_json(cls, d: dict) -> "Model":
        if d.get("features") != NAMES:
            raise ValueError("model was trained on a different feature list; retrain it")
        return cls(d["treated"], d["control"], d["threshold"], d["metrics"], d["trained_on"])


def _fit_part(rows) -> dict:
    mean, std, w = quiet.fit([x for x, _, _, _ in rows], [y for _, _, y, _ in rows], l2=2.0)
    return {"mean": mean, "std": std, "w": w}


def qini(scored: list[tuple[float, int, int]], points: int = 10) -> list[tuple[float, float]]:
    """Incremental joins when nudging the top fraction by score, from randomised outcomes:
    joins among nudged - joins among not-nudged x (nudged / not-nudged), at each decile."""
    s = sorted(scored, key=lambda r: -r[0])
    out, nt, nc, yt, yc = [(0.0, 0.0)], 0, 0, 0, 0
    marks = {round(len(s) * k / points) for k in range(1, points + 1)}
    for i, (_, t, y) in enumerate(s, 1):
        if t:
            nt, yt = nt + 1, yt + y
        else:
            nc, yc = nc + 1, yc + y
        if i in marks:
            out.append((i / len(s), yt - (yc * nt / nc if nc else 0.0)))
    return out


def _area(curve: list[tuple[float, float]]) -> float:
    return sum((x2 - x1) * (y1 + y2) / 2 for (x1, y1), (x2, y2) in zip(curve, curve[1:]))


def train(n: int = 8000, seed: int = 11, min_uplift: float = 0.05) -> Model:
    rows = simulate(n, seed)
    cut = int(n * 0.7)
    tr, te = rows[:cut], rows[cut:]
    m = Model(_fit_part([r for r in tr if r[1]]), _fit_part([r for r in tr if not r[1]]), min_uplift, {}, {})
    preds = [m.predict(x)[2] for x, _, _, _ in te]
    truth = [tau for *_, tau in te]
    curve = qini([(p, t, y) for p, (_, t, y, _) in zip(preds, te)])
    total = curve[-1][1]
    random_area = total / 2                                     # straight line from 0 to everyone
    # The policy: nudge only where predicted uplift >= min_uplift. Its value is measured with the TRUE
    # uplift the simulation knows (incremental joins kept) and against nudging everyone.
    nudge = [p >= min_uplift for p in preds]
    kept = sum(t for t, n_ in zip(truth, nudge) if n_)
    all_gain = sum(truth)
    best = sum(t for t in truth if t > 0)
    harmed = sum(1 for t, n_ in zip(truth, nudge) if n_ and t < 0)
    harmed_all = sum(1 for t in truth if t < 0)
    m.metrics = {
        "test_places": len(te), "uplift_corr": round(_corr(preds, truth), 3),
        "qini_area_ratio": round(_area(curve) / random_area, 3) if random_area else 0.0,
        "share_nudged": round(sum(nudge) / len(nudge), 3),
        "messages_saved": round(1 - sum(nudge) / len(nudge), 3),
        "incremental_kept_vs_nudge_all": round(kept / all_gain, 3) if all_gain else 0.0,
        "incremental_kept_vs_best_possible": round(kept / best, 3) if best else 0.0,
        "do_not_disturb_nudged": harmed, "do_not_disturb_total": harmed_all,
        "avg_true_uplift": round(sum(truth) / len(truth), 3),
        "qini": [[round(a, 2), round(b, 1)] for a, b in curve],
    }
    m.trained_on = {"data": "simulated randomised nudge experiment (see uplift.simulate)", "places": n, "seed": seed,
                    "train_places": cut, "test_places": n - cut,
                    "trained_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    return m


ROBUST_SEEDS = (4, 11, 21, 33, 47)


def robustness(n: int = 8000, min_uplift: float = 0.05, seeds=ROBUST_SEEDS) -> dict:
    """The same experiment on several simulated populations. Report the worst and best, never just one."""
    runs = [train(n, s, min_uplift).metrics for s in seeds]
    keys = ("uplift_corr", "qini_area_ratio", "share_nudged", "incremental_kept_vs_nudge_all")
    out = {k: [min(r[k] for r in runs), max(r[k] for r in runs)] for k in keys}
    dnd = [r["do_not_disturb_nudged"] / r["do_not_disturb_total"] for r in runs if r["do_not_disturb_total"]]
    out["do_not_disturb_nudged_share"] = [round(min(dnd), 3), round(max(dnd), 3)]
    out["seeds"] = list(seeds)
    return out


def _corr(a: list[float], b: list[float]) -> float:
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return num / den if den else 0.0


_cache: dict = {}


def save(m: Model, path: Path = MODEL_PATH) -> None:
    path.write_text(json.dumps(m.to_json(), indent=1))
    _cache.clear()


def load(path: Path = MODEL_PATH) -> Model:
    key = str(path)
    if key not in _cache:
        try:
            _cache[key] = Model.from_json(json.loads(path.read_text()))
        except (FileNotFoundError, ValueError, KeyError, json.JSONDecodeError):
            m = train(n=4000)
            try:
                save(m, path)
            except OSError:
                pass
            _cache[key] = m
    return _cache[key]


# ------------------------------------------------------------------- serving
def live_features(st, trig: str, at: datetime) -> list[float]:
    owner, tz_b = st.owner, st.partner_tz
    local = at.astimezone(ZoneInfo(owner["timezone"]))
    x = {"seat_2": float(trig == "seat_2"), "seat_3": float(trig == "seat_3"),
         "decorated": float("card_decorated" in st.first),
         "word_of_mouth": float(owner["source"] in ("direct", "referral")),
         "product_hunt": float(owner["source"] == "product_hunt"),
         "opened": float("invite_opened" in st.first),
         "overlap": min(quiet.overlap_hours(owner["timezone"], tz_b, at.date()), 6) / 6 if tz_b else 0.5,
         "tz_known": float(bool(tz_b)), "push": float(bool(owner["consent_push"])),
         "evening": float(18 <= local.hour < 22)}
    x["nag_risk"] = x["seat_3"] * x["opened"] * (1 - x["push"])
    return [x[k] for k in NAMES]


def segment(p1: float, p0: float, u: float, thr: float) -> str:
    if u < 0:
        return "do-not-disturb"
    if u >= thr:
        return "persuadable"
    if p0 >= 0.5:
        return "sure thing"
    return "lost cause"


def explore(place_id: str, trig: str) -> bool:
    """Deterministic 'coin flip' per place and nudge, so a share of would-be skips still get nudged.
    Keeps a randomised comparison alive for retraining and for checking the model honestly."""
    h = int(hashlib.sha256(f"explore:{place_id}:{trig}".encode()).hexdigest()[:8], 16)
    return (h % 1000) / 1000 < EXPLORE_SHARE


@dataclass
class Decision:
    uplift: float
    p_nudge: float
    p_none: float
    segment: str
    skip: bool              # would the policy skip this nudge?
    explored: bool          # skip overridden for learning
    mode: str

    @property
    def note(self) -> str:
        base = f"uplift {self.uplift:+.0%} ({self.segment}; join {self.p_none:.0%} → {self.p_nudge:.0%} if nudged)"
        if not self.skip:
            return base
        if self.mode == "shadow":
            return base + "; shadow: would skip"
        return base + ("; kept for learning (random 10%)" if self.explored else "")


def decide(st, trig: str, at: datetime, mode: str | None = None, model: Model | None = None) -> Decision | None:
    mode = (mode or POLICY).lower()
    if mode == "off":
        return None
    m = model or load()
    p1, p0, u = m.predict(live_features(st, trig, at))
    seg = segment(p1, p0, u, m.threshold)
    skip = u < m.threshold
    explored = skip and explore(st.place["place_id"], trig)
    return Decision(round(u, 3), round(p1, 3), round(p0, 3), seg, skip, explored, mode)


def acts(d: Decision | None) -> bool:
    """True when the policy actually skips the nudge (mode 'on', below threshold, not explored)."""
    return bool(d and d.mode == "on" and d.skip and not d.explored)
