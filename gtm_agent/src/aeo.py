"""AEO (Answer Engine Optimization) rules + validator.

These are the STRICT guidelines all Soultied content must pass before it ships, encoded as
runnable checks so generation is gated, not vibes. Based on how AI answer engines pick what
to cite: answer-first, bite-sized standalone passages, high-intent formats, specific entities.

    from .aeo import RULES, validate_article, validate_reddit
    report = validate_article(article)   # -> {"passed": bool, "checks": [...], "metrics": {}}
    if not report["passed"]: ...regenerate / repair...

Every check returns (name, passed, detail). `passed` is True only when all REQUIRED checks
pass. Generators call this, and on failure re-prompt the LLM with the failing details.
"""
from __future__ import annotations

import re

from .soultied_facts import KNOWN_ENTITIES

# --------------------------------------------------------------------------- the rules
RULES = {
    "answer_first": "Start each article and section with a direct 30-80 word answer before "
                    "backstory or nuance.",
    "bite_sized": "Keep sections focused — about 100-150 words under clear, descriptive or "
                  "question-style headings.",
    "standalone": "Each section must make sense on its own when pulled out of context; no "
                  "dangling pronouns referring to earlier text.",
    "high_intent_format": "Use high-citation formats: comparison, alternatives, pricing "
                          "breakdowns, step-by-step guides, original research, FAQ blocks.",
    "specific_entities": "Name exact products, features, prices, numbers and dates — never "
                         "vague pronouns or generic labels.",
    "faq": "Include an FAQ block of direct question/answer pairs AI engines can lift.",
}

ALLOWED_TYPES = {"listicle", "comparison", "alternatives", "how_to", "guide", "faq", "research"}
GENERIC_HEADINGS = {"introduction", "intro", "overview", "conclusion", "summary", "about",
                    "details", "more", "other", "misc", "background"}
_DANGLING = re.compile(r"^(this|it|they|these|those|however|also|that|there|he|she|their)\b",
                       re.I)
_WORD = re.compile(r"\b[\w'+-]+\b")
_SENT = re.compile(r"(?<=[.!?])\s+")
_ENTITY_RE = re.compile("|".join(re.escape(e) for e in sorted(KNOWN_ENTITIES, key=len,
                        reverse=True)), re.I)
_PRICE = re.compile(r"[₹$]\s?\d|(\b\d+%)|\b\d{4}\b|\b\d+\s?(games|rooms|songs|services|"
                    r"nights|days|months)\b", re.I)
_CAP_ENTITY = re.compile(r"\b([A-Z][a-zA-Z0-9+.]+(?:\s[A-Z][a-zA-Z0-9+.]+)?)\b")


def wc(text: str) -> int:
    return len(_WORD.findall(text or ""))


def lead(text: str, max_sentences: int = 3) -> str:
    return " ".join(_SENT.split((text or "").strip())[:max_sentences])


def entity_count(text: str) -> int:
    n = len(_ENTITY_RE.findall(text or "")) + len(_PRICE.findall(text or ""))
    return n


def _check(name: str, passed: bool, detail: str) -> dict:
    return {"name": name, "passed": bool(passed), "detail": detail}


# --------------------------------------------------------------------------- article
def validate_article(a: dict, require_backlink: bool = True) -> dict:
    checks: list[dict] = []
    sections = a.get("sections", [])
    faq = a.get("faq", [])

    # 1. answer-first intro, 30-80 words (tolerance 25-90)
    aw = wc(a.get("answer", ""))
    checks.append(_check("answer_first_intro", 25 <= aw <= 90,
                         f"intro answer = {aw} words (target 30-80)"))

    # 2. format is high-intent
    checks.append(_check("high_intent_format", a.get("type") in ALLOWED_TYPES,
                         f"type={a.get('type')} (allowed: {sorted(ALLOWED_TYPES)})"))

    # 3. sections: answer-first + length + heading + standalone
    bad_lead, bad_len, bad_head, bad_alone = [], [], [], []
    for s in sections:
        h = (s.get("heading") or "").strip()
        body = s.get("body") or ""
        lead_w = wc(lead(body))
        body_w = wc(body)
        if not (18 <= lead_w <= 90):
            bad_lead.append(f"{h!r}={lead_w}w")
        if not (60 <= body_w <= 200):
            bad_len.append(f"{h!r}={body_w}w")
        hl = h.lower().rstrip("?")
        if hl in GENERIC_HEADINGS or len(h.split()) < 2 and not h.endswith("?"):
            bad_head.append(h or "(empty)")
        first = lead(body, 1)
        if _DANGLING.match(first.strip()) or entity_count(body) < 1:
            bad_alone.append(h or "(empty)")

    checks.append(_check("sections_answer_first", not bad_lead,
                         "all section leads 18-90w" if not bad_lead
                         else f"off: {', '.join(bad_lead)}"))
    checks.append(_check("sections_bite_sized", not bad_len,
                         "all sections 60-200w" if not bad_len
                         else f"off: {', '.join(bad_len)}"))
    checks.append(_check("descriptive_headings", not bad_head,
                         "headings descriptive/question-style" if not bad_head
                         else f"generic/thin: {', '.join(bad_head)}"))
    checks.append(_check("standalone_sections", not bad_alone,
                         "sections standalone + entity-bearing" if not bad_alone
                         else f"weak: {', '.join(bad_alone)}"))

    # 4. specific entities across the article
    full = " ".join([a.get("title", ""), a.get("answer", "")] +
                    [f"{s.get('heading','')} {s.get('body','')}" for s in sections])
    ents = entity_count(full)
    checks.append(_check("specific_entities", ents >= 4,
                         f"{ents} specific entities/numbers named (need >=4)"))

    # 5. FAQ block
    checks.append(_check("faq_present", len(faq) >= 3,
                         f"{len(faq)} FAQ pairs (need >=3)"))

    # 6. Soultied backlink visible (in-house only)
    if require_backlink:
        bl = a.get("backlinks", [])
        has = bool(bl) and all(b.get("url") and b.get("anchor") for b in bl)
        checks.append(_check("backlink_present", has,
                             f"{len(bl)} visible Soultied backlink(s)" if has
                             else "no visible Soultied backlink"))

    passed = all(c["passed"] for c in checks)
    metrics = {"intro_words": aw, "sections": len(sections), "faq": len(faq),
               "entities": ents}
    return {"passed": passed, "checks": checks, "metrics": metrics}


# --------------------------------------------------------------------------- reddit
def validate_reddit(text: str, kind: str = "comment", max_brand: int = 1) -> dict:
    """Lighter AEO for Reddit: answer-first, specific, right length, subtle brand."""
    checks: list[dict] = []
    t = text or ""
    w = wc(t)
    first = lead(t, 1).strip()

    # answer-first: opens with a statement, not only a question or a greeting
    opens_answer = bool(first) and not first.endswith("?") and \
        not re.match(r"^(hi|hey|hello|lol|haha)\b", first, re.I)
    checks.append(_check("answer_first", opens_answer,
                         "opens with a direct answer" if opens_answer
                         else f"weak opener: {first[:50]!r}"))

    # length band by kind
    lo, hi = (25, 160) if kind == "comment" else (40, 320)
    checks.append(_check("length_band", lo <= w <= hi,
                         f"{w} words (target {lo}-{hi})"))

    # names something specific
    ents = entity_count(t)
    checks.append(_check("specific_entities", ents >= 1,
                         f"{ents} specific thing(s) named"))

    # subtle brand: Soultied mentioned at most `max_brand` times (comment), 0 for a seed post
    brand = len(re.findall(r"soultied", t, re.I))
    ok_brand = brand <= max_brand if kind == "comment" else brand == 0
    checks.append(_check("subtle_brand", ok_brand,
                         f"Soultied mentioned {brand}x "
                         f"(limit {max_brand if kind=='comment' else 0})"))

    passed = all(c["passed"] for c in checks)
    return {"passed": passed, "checks": checks, "metrics": {"words": w, "entities": ents,
            "brand_mentions": brand}}


def summarize(report: dict) -> str:
    fails = [c["name"] for c in report["checks"] if not c["passed"]]
    return "PASS" if report["passed"] else "FAIL(" + ",".join(fails) + ")"
