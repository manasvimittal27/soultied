"""The AI writer: draft -> brand check -> rewrite once -> safe template.

Why this shape:
  * Claude does what it is good at (warm, specific words). Code decides what is
    allowed (brand.rules_check) before any AI check runs.
  * One rewrite, then a safe template. Unbounded retry loops burn budget and
    hide problems; a template is boring but always on-brand.
  * DRY-RUN (no ANTHROPIC_API_KEY) gives deterministic drafts, so demos and tests
    never depend on the network.
  * Every call reports tokens and cost in USD and INR, so the run sheet's monthly
    cost is measured, not guessed.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from . import brand, config

KINDS = ("reply", "post", "email", "nudge", "ig_comment")

TASKS = {
    "reply": ("Write a reply to a public post by someone in or entering a long-distance relationship. "
              "Be genuinely helpful first: 1-2 concrete tips that work with ANY app. Then one honest line, "
              "exactly: 'Full disclosure: I'm on a student team working on growth ideas for Soultied.' "
              "Never claim to work for Soultied or to make it (no 'our app', no 'we make'). Then what Soultied "
              "does that's relevant, with exactly one link: soultied.app/tour (an 18-second look at how it works). Under 120 words. No hashtags. Sound like a kind person, not an ad."),
    "post": ("Write an Instagram carousel: exactly 3 slides, each a short headline (max 7 words) and one "
             "line (max 14 words), then a caption (max 60 words) and 3-5 hashtags. Return JSON with keys "
             "slides:[{headline,line}], caption, hashtags."),
    "email": ("Write a short email to someone who opted in to Soultied's long-distance tips. Subject line "
              "first as 'Subject: ...'. Warm, useful, max 150 words, one link to the 60-second tour video "
              "placeholder {video_url}, and end with 'Unsubscribe: {unsubscribe_url}'."),
    "nudge": ("Write a short in-app or email nudge to a Soultied user (max 45 words). Kind, specific, "
              "no pressure, one clear next step."),
    "ig_comment": ("Write a comment from the brand account @soultied.app on someone's public Instagram post about "
                   "their long-distance relationship. 1-2 sentences, at most 200 characters, warm and specific to "
                   "THEIR caption (react to one concrete detail, never quote it back). Lowercase is fine. At most one "
                   "emoji. No hashtags, no links or web addresses, no 'DM us', no 'link in bio', no claims about "
                   "saving or fixing relationships. You are obviously the brand, never a fellow user: don't talk "
                   "about 'my partner'. {variant_rule}"),
}

IG_VARIANT_RULES = {
    "soft": "Do NOT mention Soultied or any product. Just be kind and human about their moment.",
    "reel": ("Be kind first, then end with a light pointer to the pinned reel, like: 'we made a tiny 18-sec reel "
             "about this, it's pinned on our profile 🤍'. Use that heart as the only emoji."),
}

# ESTIMATED list prices (USD per million tokens: input, output). Check them on
# your provider's pricing page; they only feed the cost shown in the inbox,
# control room and run sheet. Unknown models fall back to a cautious default.
PRICE_PER_MTOK = {
    "claude-sonnet-5-5": (3.00, 15.00),
    "claude-haiku-5-5": (1.00, 5.00),
    "gpt-5.4": (2.50, 15.00),
    "gpt-5-mini": (0.25, 2.00),
}
USD_TO_INR = float(os.getenv("SOULTIED_USD_INR", "88"))


class LLMClient(Protocol):
    def complete(self, *, model: str, system: str, prompt: str, max_tokens: int) -> tuple[str, int, int]:
        """Return (text, input_tokens, output_tokens)."""


class AnthropicClient:
    """Thin wrapper so tests can swap in a fake without touching the network."""

    def __init__(self, api_key: str):
        import anthropic  # imported lazily: dry-run needs no SDK
        # A hung call must not freeze the machine: short timeout, one retry.
        self._c = anthropic.Anthropic(api_key=api_key, timeout=45.0, max_retries=1)

    def complete(self, *, model: str, system: str, prompt: str, max_tokens: int) -> tuple[str, int, int]:
        r = self._c.messages.create(model=model, max_tokens=max_tokens, system=system,
                                    messages=[{"role": "user", "content": prompt}])
        text = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
        return text, r.usage.input_tokens, r.usage.output_tokens


class OpenAIClient:
    """Same interface for OpenAI's Chat Completions API (the case allows ChatGPT too)."""

    def __init__(self, api_key: str):
        import openai  # imported lazily
        self._c = openai.OpenAI(api_key=api_key, timeout=45.0, max_retries=1)
        # Reasoning models think before answering. For short marketing copy and
        # labels, "low" effort is plenty and much faster. Models that don't accept
        # the setting get it switched off automatically after the first refusal.
        self._effort: str | None = os.getenv("SOULTIED_OPENAI_REASONING", "low") or None

    def complete(self, *, model: str, system: str, prompt: str, max_tokens: int) -> tuple[str, int, int]:
        import openai
        kwargs = dict(model=model, max_completion_tokens=max(max_tokens * 4, 2000),
                      messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}])
        if self._effort:
            kwargs["reasoning_effort"] = self._effort
        try:
            r = self._c.chat.completions.create(**kwargs)
        except openai.BadRequestError as exc:
            if self._effort and "reasoning" in str(exc).lower():
                self._effort = None
                kwargs.pop("reasoning_effort", None)
                r = self._c.chat.completions.create(**kwargs)
            else:
                raise
        text = r.choices[0].message.content or ""
        return text, r.usage.prompt_tokens, r.usage.completion_tokens


def pick_provider() -> tuple[str, str]:
    """Return (provider, api_key). provider is anthropic | openai | dry_run."""
    keys = {"anthropic": os.getenv("ANTHROPIC_API_KEY", "").strip(), "openai": os.getenv("OPENAI_API_KEY", "").strip()}
    choice = config.LLM_PROVIDER
    if choice in keys:
        return (choice, keys[choice]) if keys[choice] else ("dry_run", "")
    for name in ("anthropic", "openai"):
        if keys[name]:
            return name, keys[name]
    return "dry_run", ""


@dataclass
class Draft:
    kind: str
    text: str
    mode: str                     # live | dry_run | template
    verdict: brand.Verdict
    attempts: list[dict[str, Any]] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0

    @property
    def cost_inr(self) -> float:
        return round(self.cost_usd * USD_TO_INR, 4)


def _cost(model: str, tin: int, tout: int) -> float:
    pin, pout = PRICE_PER_MTOK.get(model, (3.0, 15.0))
    return tin / 1e6 * pin + tout / 1e6 * pout


def _fmt(template: str, ctx: dict[str, Any]) -> str:
    """Fill {name} placeholders only; leaves JSON braces and unknown names alone."""
    return re.sub(r"\{(\w+)\}", lambda m: str(ctx[m.group(1)]) if m.group(1) in ctx else m.group(0), template)


# Deterministic drafts for dry-run AND the safe fallback. Every one passes rules_check.
TEMPLATES = {
    "reply": ("That first stretch apart is the hardest part, and it does get easier with a rhythm. "
              "Two things that help a lot: pick one fixed time a day that's evening for both of you, "
              "and do something together, not just talk: a show, a game, the same question to answer. "
              "Full disclosure: I'm on a student team working on growth ideas for Soultied. It's a little "
              "shared room for couples who live apart, with daily questions and watch parties. soultied.app/tour has an 18-second look "
              "if it's useful. Either way, you two have got this."),
    "post": json.dumps({
        "slides": [
            {"headline": "Same couch, different cities", "line": "A little room that's only yours, wherever you both are."},
            {"headline": "A letter a day", "line": "Three quick cards you both answer. See theirs after yours."},
            {"headline": "Movie night, together", "line": "Watch the same show in sync, from two cities."},
        ],
        "caption": "Long distance is hard. Small rituals help. Soultied is a shared pixel room for two, "
                   "free to start, never any ads.",
        "hashtags": ["#longdistance", "#ldr", "#studyabroad", "#pixelart"],
    }),
    "email": ("Subject: A little place for the two of you\n\n"
              "Hi{name_part},\n\nThanks for asking for our long-distance tips. Here's the first one: pick a "
              "time that's evening for both of you, and make it a small ritual, not a chore.\n\n"
              "If you'd like to see Soultied, here's an 18-second tour: {video_url}\n\n"
              "Warmly,\nthe Soultied team\n\nUnsubscribe: {unsubscribe_url}"),
    "nudge": "Your card for {partner} is ready. It's {partner_time} for them, a kind time to send it.",
    "ig_comment": "sending you both a lot of warmth. the distance is temporary, the effort you're putting in shows.",
}

# Instagram comment templates by "variant:intent". Every one passes the ig_comment rules (tested).
REEL_TAIL = " we made a tiny 18-sec reel about this, it's pinned on our profile 🤍"
IG_SOFT = {
    "going_ldr": "the first weeks apart are the strangest part, and they do settle. a fixed call time that's evening for you both helps a lot.",
    "watch_together": "movie nights across time zones are so worth it. pick something short and save the best part for the chat after.",
    "ldr_struggle": "that gap is hard and you're clearly showing up anyway. a few protected overlap hours a week can feel better than daily scrambling.",
    "mention": "this made our day, thank you for bringing us into your evenings together 🤍",
}
IG_REEL = {
    "going_ldr": "the first weeks apart are the strangest part, and they do settle." + REEL_TAIL,
    "watch_together": "movie nights across two cities are so worth the effort." + REEL_TAIL,
    "ldr_struggle": "time zones are rough and you're clearly making it work." + REEL_TAIL,
    "mention": "this made our day. if you want ideas for your next night together, there's a tiny 18-sec reel pinned on our profile 🤍",
}


# Intent-specific versions of a template (dry-run and fallback). Same rules apply.
VARIANTS = {
    ("reply", "watch_together"): (
        "Counting down on a call works, but you'll drift a few seconds. What helps most is a watch-party "
        "tool that keeps both players in sync, plus a separate voice or text chat so the film keeps full "
        "quality instead of being screen-shared. Full disclosure: I'm on a student team working on growth "
        "ideas for Soultied. Its browser extension runs watch parties on Netflix, Prime Video, JioHotstar and more, inside a little shared "
        "room for two (laptop or desktop). There's an 18-second look at soultied.app/tour if it helps. Enjoy movie night."),
    ("reply", "ldr_struggle"): (
        "That gap is one of the hardest parts, and you're not doing anything wrong. Something that helps a "
        "lot of couples: stop trying to overlap every day and protect two or three fixed times a week that "
        "work for both of you, then leave little things for each other in between, like a voice note or a "
        "question to answer when they wake up. Full disclosure: I'm on a student team working on growth "
        "ideas for Soultied. It's a shared room for couples apart where you can leave notes and answer the same daily questions in your own "
        "time. There's an 18-second look at soultied.app/tour if it's useful. Hang in there."),
}

# Moment-specific carousels for dry-run demos (live mode writes fresh ones).
VARIANTS[("post", 'cosy_season')] = "{\"slides\": [{\"headline\": \"Movie night, two cities\", \"line\": \"Same film, same second, one blanket each.\"}, {\"headline\": \"Pick it together\", \"line\": \"Short and cosy beats long and epic on a school night.\"}, {\"headline\": \"Talk after the credits\", \"line\": \"The best part is the five minutes after it ends.\"}], \"caption\": \"Long evenings are made for movie nights, even across two cities. Soultied keeps the film in sync and the chat in one little room. Free to start, never any ads.\", \"hashtags\": [\"#longdistance\", \"#movienight\", \"#ldr\", \"#pixelart\"]}"
VARIANTS[("post", 'Everyday long distance')] = "{\"slides\": [{\"headline\": \"One fixed evening\", \"line\": \"A time that's evening for both of you, every week.\"}, {\"headline\": \"Leave little things\", \"line\": \"A doodle, a note, a question to answer when they wake.\"}, {\"headline\": \"Same couch, different cities\", \"line\": \"A little room that's only yours, wherever you both are.\"}], \"caption\": \"Small rituals do the heavy lifting in long distance. Soultied is a shared pixel room for two: daily questions, notes and movie nights. Free to start, never any ads.\", \"hashtags\": [\"#longdistance\", \"#ldr\", \"#couplegoals\", \"#pixelart\"]}"
VARIANTS[("post", 'winter_goodbyes')] = "{\"slides\": [{\"headline\": \"The drive home from the airport\", \"line\": \"The quiet after a visit is the hardest part.\"}, {\"headline\": \"Plan the first week now\", \"line\": \"Put the next call and one movie night on the calendar.\"}, {\"headline\": \"Count down together\", \"line\": \"Days until the next visit feel shorter when you share them.\"}], \"caption\": \"Back apart after the holidays? Be gentle with yourselves this week. Soultied is a little shared room for two, with daily questions and movie nights. Free to start.\", \"hashtags\": [\"#longdistance\", \"#ldr\", \"#airportgoodbye\", \"#pixelart\"]}"

for _intent, _t in IG_SOFT.items():
    VARIANTS[("ig_comment", f"soft:{_intent}")] = _t
for _intent, _t in IG_REEL.items():
    VARIANTS[("ig_comment", f"reel:{_intent}")] = _t

# Context defaults so templates never show raw {placeholders}.
DEFAULTS = {
    "email": {"name_part": "", "video_url": "https://soultied.app/tour", "unsubscribe_url": "https://soultied.app/unsubscribe"},
    "nudge": {"partner": "your person", "partner_time": "evening"},
    "ig_comment": {"variant": "soft"},
}


class Writer:
    def __init__(self, client: LLMClient | None = None, *, dry_run: bool | None = None,
                 provider: str | None = None):
        if client is not None:                       # tests / custom clients
            self.provider = provider or "anthropic"
            self.dry_run = bool(dry_run)
            self.client = client
        else:
            name, key = pick_provider()
            if dry_run:
                name = "dry_run"
            self.provider, self.dry_run = name, name == "dry_run"
            self.client = None if self.dry_run else (AnthropicClient(key) if name == "anthropic" else OpenAIClient(key))
        self.draft_model, self.lint_model = config.MODELS.get(self.provider, config.MODELS["anthropic"])
        self.api_error: str | None = None   # set if the provider fails; we then degrade to dry-run

    def call(self, *, model: str, system: str, prompt: str, max_tokens: int) -> tuple[str, int, int] | None:
        """One guarded provider call. A bad key, no credit or an outage must never crash
        the machine: we note the error once, switch to dry-run, and keep working."""
        if self.dry_run or self.client is None:
            return None
        try:
            return self.client.complete(model=model, system=system, prompt=prompt, max_tokens=max_tokens)
        except Exception as exc:  # provider SDKs raise many error types
            self.api_error = f"{type(exc).__name__}: {str(exc)[:160]}"
            self.dry_run = True
            return None

    # ------------------------------------------------------------------ write
    def write(self, kind: str, context: dict[str, Any]) -> Draft:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}")
        context = {**DEFAULTS.get(kind, {}), **context}
        if kind == "ig_comment":
            context.setdefault("variant_rule", IG_VARIANT_RULES.get(context["variant"], IG_VARIANT_RULES["soft"]))
            context.setdefault("variant_key", f"{context['variant']}:{context.get('intent', '')}")
            template = VARIANTS.get((kind, context["variant_key"]), TEMPLATES[kind])
        else:
            template = VARIANTS.get((kind, context.get("intent") or context.get("variant_key")), TEMPLATES[kind])
        source = str(context.get("caption", "")) if kind == "ig_comment" else ""
        if self.dry_run:
            text = _fmt(template, context)
            return Draft(kind, text, "dry_run", brand.rules_check(text, kind, source),
                         attempts=[{"step": "dry_run_template", "passed": True}])
        d = Draft(kind, "", "live", brand.Verdict(False))
        feedback: list[str] = []
        for attempt in (1, 2):
            text = self._draft(kind, context, feedback, d)
            if text is None:                       # provider failed: safe template, clearly labelled
                text = _fmt(template, context)
                d.text, d.mode, d.verdict = text, "template", brand.rules_check(text, kind, source)
                d.attempts.append({"step": "api_error_fallback", "passed": d.verdict.passed, "error": self.api_error})
                return d
            verdict = self.brand_check(text, kind, d, source=source)
            d.attempts.append({"step": f"draft_{attempt}", "passed": verdict.passed, "reasons": verdict.reasons})
            if verdict.passed:
                d.text, d.verdict = text, verdict
                return d
            feedback = verdict.reasons
        # Two strikes: fall back to the safe template rather than looping.
        text = _fmt(template, context)
        d.text, d.mode, d.verdict = text, "template", brand.rules_check(text, kind, source)
        d.attempts.append({"step": "fallback_template", "passed": d.verdict.passed})
        return d

    # --------------------------------------------------------------- internals
    def _draft(self, kind: str, ctx: dict[str, Any], feedback: list[str], d: Draft) -> str | None:
        system = f"You write for Soultied.\n\n{brand.VOICE}\n\n{brand.FACTS}"
        prompt = _fmt(TASKS[kind], ctx) + "\n\nContext:\n" + json.dumps(ctx, ensure_ascii=False, indent=1)
        if feedback:
            prompt += "\n\nYour last draft failed the brand check. Fix these and rewrite:\n- " + "\n- ".join(feedback)
        prompt += "\n\nReturn only the text to publish."
        out = self.call(model=self.draft_model, system=system, prompt=prompt, max_tokens=700)
        if out is None:
            return None
        text, tin, tout = out
        self._bill(d, self.draft_model, tin, tout)
        return text.strip() or "(empty draft)"

    def brand_check(self, text: str, kind: str, d: Draft | None = None, source: str = "") -> brand.Verdict:
        """Rules first (free). Only rule-clean drafts get the Claude check."""
        verdict = brand.rules_check(text, kind, source)
        if not verdict.passed or self.dry_run or self.client is None:
            return verdict
        system = ("You are Soultied's brand and honesty reviewer. Be strict but fair.\n\n"
                  f"{brand.VOICE}\n\n{brand.FACTS}")
        prompt = (f"Review this {kind}. Fail it if it: invents a feature, price or number not in the facts; "
                  "presents Aanya/Rohan as real; sounds like hype or an ad; pressures; is explicit; is unkind "
                  "about long distance; or (for a reply) isn't helpful before mentioning Soultied; or (for an "
                  "ig_comment) pretends to be a user, over-claims, or isn't about the person's own moment.\n\n"
                  f"---\n{text}\n---\n\nAnswer ONLY with JSON: {{\"pass\": true|false, \"reasons\": [\"...\"]}}")
        out = self.call(model=self.lint_model, system=system, prompt=prompt, max_tokens=300)
        if out is None:   # reviewer unavailable: rules passed, but we say so honestly
            return brand.Verdict(verdict.passed, ["AI review unavailable; rules check only"] if verdict.passed else verdict.reasons)
        raw, tin, tout = out
        if d is not None:
            self._bill(d, self.lint_model, tin, tout)
        m = re.search(r"\{.*\}", raw, re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
            return brand.Verdict(bool(data.get("pass")), [str(r) for r in data.get("reasons", [])], "rules+claude")
        except json.JSONDecodeError:
            # An unreadable review is a fail, never a silent pass.
            return brand.Verdict(False, ["brand reviewer returned unreadable output"], "rules+claude")

    @staticmethod
    def _bill(d: Draft, model: str, tin: int, tout: int) -> None:
        d.tokens_in += tin
        d.tokens_out += tout
        d.cost_usd += _cost(model, tin, tout)
