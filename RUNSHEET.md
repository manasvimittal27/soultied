# Soultied GTM machine: run sheet

The machine drafts and schedules; a person approves anything public.

## What runs when

| When | What runs | Who approves | Founder time |
|---|---|---|---|
| Every 15 min | `scripts.machine tick`: seat nudges to A (max 3), a week-1 plan when B joins; Stage 3: referral after a 14-day fire, one Plus offer, India renewal, a bring-back letter when the went-quiet model flags drift | Templates approved once; each week-1 plan and opt-in email in `/inbox` (~1 min each) | ~10 min |
| Every 15 min | `scripts.machine send`: rules gate (consent, quiet hours 22–08 recipient time, 24 h apart), then send | – | 0 |
| Daily, 9 am | `scripts.radar`: public posts → safety filters → top 10 disclosed reply drafts | Founder in `/inbox`, posts by hand | ~5 min |
| Daily, 6 pm | `scripts.instagram`: public LDR posts → safety → top 10%, max 8 → 2 drafts each | Founder approves on `/instagram`, posts by hand | ~10 min |
| Monday | `scripts.content`: 3 carousels from the moment calendar, labelled "made with AI" | Founder, posts by hand | ~20 min |
| Friday | `/control`: second-seat rate, joined in 72 h, safety counts at 0, spend | – | ~30 min |

**About 3–4 founder hours a week.** Post text is purged after 30 days.

## Monthly cost (budget ₹4,000, no ads)

| Item | ₹ / month |
|---|---|
| Listener, daily: measured ≈ ₹5 a run (₹0.45–0.60 a reply) | ~150 |
| Post maker and opt-in emails (estimate) | ~50 |
| Stage 2 words: templates free, AI-tailored ≈ ₹0.5 each (estimate) | 0–400 |
| Instagram listener, daily: ≈ ₹7 a run (estimate until your first live run prints it) | ~210 |
| Hosting: free tier or a small VM (estimate) | 0–450 |
| **Total** | **~410–1,260** |

## What breaks first at 10×

1. **The approval queue.** Auto-send approved templates to people who consented; humans stay on public posts.
2. **AI cost.** Cap replies; nudges fall back to templates.
3. **SQLite and a 15-minute tick.** Move to Postgres and a job queue.
4. **Post sources.** Reddit's API needs manual approval: paste mode until then.
5. **Manual Instagram posting.** The API can't post these comments, so grow mention replies (API-sendable) and reposts made with permission, not more comments.

**Hard rules, each with a test:** no cold messages · B never messaged before joining · consent per channel · disclosed replies and comments · minors and grief skipped · nothing posted without approval.
