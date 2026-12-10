# Soultied GTM — Scaling Plan (beyond the current stage)

> Soultied is a cosy shared pixel-art room for long-distance couples: watch in sync, play
> games for two, leave daily letters — a place that persists. The product's unit is a **couple**,
> so growth is inherently two-sided: acquire partner #1, convert partner #2, retain both.

This plan picks up where the current agent ends. Today we have a working **demand-capture engine**
(Reddit + AEO content, founder-gated). This document is the roadmap for turning that wedge into a
compounding, multi-channel growth system — sequenced by the constraints that actually gate each step
(budget, domain access, revenue), not by wishful thinking.

---

## 1. Where we are — Phase 1 (shipped)

**The wedge: zero-budget demand *capture* on the surfaces AI answer engines already cite.**

| Built | What it does |
|---|---|
| Radar (research) | keyword/intent discovery → community mapping → competitor & content-format research |
| Content Plan | a ranked, **founder-editable** queue of opportunities (the human judgment gate) |
| Studio (generation) | AEO-gated Reddit comments + branded blogs, with inline UTM-tagged CTAs |
| `/gtm` | one command orchestrating all of the above with a conversational approve/edit gate |

**Why this is the right Phase 1 — not a budget consolation:**
- **Capture beats generate at $0.** Someone asking *"best app to watch movies with my long-distance
  girlfriend"* is already in-market. Intercepting high-intent demand is the highest-ROI motion a
  pre-revenue startup can run — you **harvest existing demand before you pay to generate new demand.**
- **It compounds for free.** A Reddit thread or AEO answer cited by ChatGPT/Perplexity keeps acquiring
  at ~$0 marginal cost for months. A TikTok decays in 48 hours and must be re-bought.
- **Spend goes to signal, not reach.** The only paid line is Reddit scrapers (~$50/mo) that sharpen
  *what to say and where* — buying the data flywheel, not a megaphone.

**Current economics:** ~$50/mo (scrapers). $0 paid acquisition. Human-in-the-loop before anything ships.

---

## 2. Scaling thesis

Three principles govern every phase below:

1. **Capture → Generate → Amplify.** Exhaust free high-intent capture first; add demand generation
   only once we know what converts; pay to amplify only proven winners.
2. **Spend on intelligence before distribution.** Every dollar first buys signal (what message, which
   community, which format). Reach is funded only after signal says it will pay back.
3. **Phase 1 is R&D for Phase 2.** The winning keywords, formats, and hooks the engine mines *are* the
   scripts, ad creative, and influencer briefs for paid channels — so early organic work **de-risks**
   every dollar of later paid spend.

---

## 3. Phased roadmap (gated by real unlocks, not dates)

### Phase 1.5 — Widen the free footprint + close the loop  ·  *unlock: none (do now), still ~$50/mo*
- **Add Quora + long-form (Medium) as content homes.** We don't have `soultied.app/blog` yet, so AEO
  content needs a crawlable home. Quora and Reddit are the UGC surfaces AI engines cite *most*; our
  answer-first format is already perfect for them. This turns the no-domain constraint into another
  AEO-native choice.
- **Close the measurement loop (Stage C — see §4).** UTM attribution is already in the blogs; add
  AI-citation tracking so Radar re-ranks the plan from real outcomes instead of guessing.
- **Exit criteria:** a repeatable weekly `/gtm` run, first attributed signups, a ranked list of
  message/format winners.

### Phase 2 — Add demand *generation* using proven angles  ·  *unlock: first revenue OR domain access*
- **Own-domain blog + SEO** once `soultied.app/blog` opens: republish the AEO blogs there (canonical),
  add schema markup, build domain authority — which in turn strengthens AI citations.
- **UGC short-form (TikTok/Reels).** LDR content is enormous here. Scripts come *free* from Phase 1's
  proven hooks — we already know which angles convert. Budget it against proven CAC, not hope
  (intern UGC ≈ $30/video).
- **Micro-influencer seeding** (LDR creators, couple YouTubers) using the same proven messaging.
- **Exit criteria:** a positive-contribution channel beyond organic; blended CAC under target.

### Phase 3 — Amplify winners + engineer virality  ·  *unlock: seed funding*
- **Paid amplification** of the specific creatives/keywords Phase 1–2 proved, not cold bets.
- **ASO** if/when there's a mobile app — store search is core discovery for this demographic.
- **Referral / two-sided virality** — the real scaling multiplier (see §5), tightly coupled to
  Manasvi's 2nd-partner loop.
- **Partnerships** (study-abroad orgs, student communities, LDR creators) for distribution at scale.

---

## 4. The measurement loop (Stage C — the engine's missing half)

Today the agent is input-only: it researches and generates, but never learns whether it worked.
Scaling requires closing that loop:

```
UTM-tagged CTAs  ─┐
AI-citation checks ├─▶  outcomes (clicks, signups, citations)  ─▶  re-rank the Content Plan
Reddit/Quora signal┘                                                 (double down on winners)
```

- **Attribution (built):** every blog CTA carries `utm_source/medium/campaign/content` →
  which blog, which section, which feature drove each click.
- **Citation tracking (to build):** periodically probe ChatGPT/Perplexity/Google AI Overviews for our
  target prompts; record whether Soultied content is cited. That *is* the AEO scoreboard.
- **Feedback:** winning topics/formats/communities raise their priority in the next Radar run.

**KPIs by phase:** Phase 1 — citations won, attributed signups, cost-per-signal. Phase 2 — blended CAC,
channel contribution. Phase 3 — payback period, viral coefficient (k).

---

## 5. Two-sided growth — the SidK ↔ Manasvi handoff

Soultied's unit is a couple, so acquisition and retention are one system, split across the team:

```
  SidK (this engine)                 Manasvi
  ──────────────────                 ───────────────────────
  Acquire PARTNER #1   ──hand off──▶ Convert PARTNER #2  ──▶  Retention / habit loop
  (demand capture)                   (2nd-partner signup)      (the room they come back to)
```

The seam is **messaging for the inviter.** Our content should target the partner who *discovers*
Soultied and make them want to pull their SO in — "set up the room, send the invite." That invite is
Manasvi's entry point. When the 2nd-partner loop works, every acquired user brings a second for free:
that's the **viral coefficient** that makes Phase 3 paid spend compound instead of leak.

---

## 6. Brand-safety policy (a moat, not a footnote)

Running AI-assisted content in the exact communities we court (r/LongDistance, Quora) is a reputational
landmine if done cynically. Our safeguards *are* the policy — state them:
- **Human gate** before anything ships (the `/gtm` approve step).
- **Genuine-participation ratio** — help/empathy content with *no* brand mention outnumbers brand touches.
- **Subtle, honest mentions** — name-only, never links on Reddit, never hype; empathy-only categories
  carry zero brand.
This turns a risk into credibility — and credibility is what gets content cited in the first place.

---

## 7. Budget ladder (tied to unlocks)

| Phase | Trigger | Spend | Added channels |
|---|---|---|---|
| 1 (now) | — | ~$50/mo (scrapers) | Reddit + AEO blogs |
| 1.5 | none | ~$50/mo | + Quora, Medium, citation tracking |
| 2 | first revenue / domain | + UGC (~$30/video), small | + own-blog SEO, TikTok/Reels, micro-influencers |
| 3 | seed | paid budget | + paid amplification, ASO, referral/virality, partnerships |

Nothing scales on hope: each phase unlocks only when the prior one proves payback.

---

## 8. Risks & mitigations

| Risk | Mitigation |
|---|---|
| No owned domain for AEO | Phase 1.5 uses Reddit/Quora/Medium — the surfaces AI cites most — until the domain opens |
| Community backlash to brand content | human gate + genuine-participation ratio + subtle, honest mentions |
| Short-form content decays / is costly | fund it only from Phase-1-proven angles, measured against real CAC |
| Loop never closes (can't prove ROI) | Stage C citation tracking + UTM attribution make outcomes visible |
| One-sided growth (partner #2 never joins) | tight SidK→Manasvi handoff; inviter-targeted messaging; viral-k as a Phase 3 KPI |

---

### TL;DR
Phase 1 is **zero-budget demand capture on the surfaces AI engines cite** — correct even with money,
because you harvest intent before you buy attention. We spend only on signal, close the loop so the
engine learns, and let the proven winners become the creative brief that de-risks paid channels in
Phase 2–3. The real multiplier is the two-sided loop: SidK captures partner #1, Manasvi converts
partner #2, and growth compounds.
