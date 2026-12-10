# Soultied GTM machine

A working prototype of a go-to-market machine for Soultied, built for Case Union 4.0
(AI & Analytics Wing). It wins **couples, not users**. The focus is Stage 2 (SEAT):
getting the partner into the second seat and making the first week good.

> All user data is mocked, in the starter-pack event format. Aanya and Rohan are
> Soultied's fictional demo couple. Nothing here contacts real people.

**Team:** Manasvi Mittal ([@manasvimittal27](https://github.com/manasvimittal27)) and
siddo120 ([@siddo120](https://github.com/siddo120)), co-author: the synthetic Reddit day
(`scripts/make_synthetic.py`) and the Excel review sheet design (`scripts/review_sheet.py`)
come from his Stage 1 engine, and the GTM Agent (`gtm_agent/`, console tab `/gtm-agent`) is his
research-to-content agent.

## Start here (2 minutes)

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
python -m uvicorn soultied_gtm.web.app:app --reload
open http://127.0.0.1:8000/demo
```

**Hosted demo:** `render.yaml` deploys it on Render's free plan in dry-run (no AI key, so nobody can
spend money through it). Fictional demo data is loaded on every boot by `python -m scripts.seed_demo`;
the free plan sleeps when idle, so the first visit can take about a minute.

`/demo` tells the whole story in demo order, shows live numbers, and maps each judging criterion to the page that
proves it. The app has two faces, kept apart on purpose:

| | Pages | Who sees it |
|---|---|---|
| **The product** | `/` sign-up → card → share → `/invite/<token>` (what the partner opens) · `/awake` · `/tour` | couples; no machine links, ever |
| **The console** | `/demo` start here · `/control` control room · ① Find `/radar` `/instagram` · ② Seat `/uplift` · ③ Keep `/quiet` · `/inbox` approvals · `/admin/events` | the founder (and judges), with one shared nav bar |

## Submission files

| File | What it is |
|---|---|
| `submission/Soultied_deck.pdf` | The 10-slide deck |
| `submission/Soultied_run_sheet.pdf` · `RUNSHEET.md` | One page: what runs when, approvals, hours, cost, what breaks at 10× |
| `VIDEO_SCRIPT.md` | The demo story, rehearsed on this code, with every command |

## Status

| Phase | What | State |
|---|---|---|
| 1 | Repo, SQLite schema, idempotent event writer, simulator, funnel | ✅ done |
| 2 | Mock web app + invite card page + link-preview image | ✅ done |
| 3a | Stage 1 core: AI writer (draft → brand check → rewrite → template) + approval inbox | ✅ done |
| 3b | Stage 1: the listener (signal radar) | ✅ done |
| 3c | Stage 1: "When are we both awake?" tool + post maker | ✅ done |
| 4a | Stage 2: the machine (triggers, rules gate, nudges, first-week plan, scheduled sends) | ✅ done |
| 3d | Stage 1: the Instagram listener (sample, paste, Graph API; manual posting) | ✅ done |
| 4c | Stage 3 keep & grow (referral, Plus offer, India renewal) + control room | ✅ done |
| 4b | Telegram approvals, scripted demo mode | next |
| 5 | Tests for every hard rule, cost estimate, RUNSHEET.md | |

## Setup (about 2 minutes)

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # keys are optional until Phase 3
```

## Run Phase 1

```bash
python -m pytest -q                       # 11 tests: idempotency, validation, baseline fidelity
python -m scripts.simulate                # 300 couples, baseline vs machine
python -m scripts.simulate --couples 2000 --seed 7
python -m scripts.simulate --scenario baseline --export data/events.jsonl
```

The same arguments always produce the same data (`run_id = scenario-seed-couples`).

## Run Phase 2: the mock app

```bash
uvicorn soultied_gtm.web.app:app --reload
```

Open http://127.0.0.1:8000 and walk the flow as Aanya:
sign up → build a place → decorate the card → send. Then open the invite link in a
**private/incognito window** (that's Rohan) → flip the card → take your spot.

| URL | What it is |
|---|---|
| `/` | sign up (consent boxes start unticked) |
| `/place/{id}/card` | decorate the invite: colour, scene, name, one line, with a live preview |
| `/place/{id}/share` | send on WhatsApp / iMessage / copy, plus "it's 3 AM for them" advice |
| `/invite/{token}` | the public invite: card back → 3D flip → your spot → take your spot |
| `/invite/{token}/preview.png` | the 1200×630 link-preview image chat apps show |
| `/place/{id}` | the owner's view: card state + this place's event log |
| `/admin/events` | every live event, plus anything ignored and why |
| `/api/events` | the same stream as starter-pack JSON |

**To see the real WhatsApp preview**, the link has to be public. Run a tunnel such as
`cloudflared tunnel --url http://localhost:8000` or `ngrok http 8000`, start uvicorn with
`--proxy-headers --forwarded-allow-ips='*'`, and share the tunnel's invite link.

### Built into the invite (each one is tested)

- **Preview bots don't count as opens.** WhatsApp, iMessage and others fetch the link to
  build the preview, and those visits are not logged as `invite_opened`.
- **First person wins the spot.** A forwarded link can't seat two people (a conditional update).
- **Invites expire after 14 days.** The page says so kindly and asks for a fresh one.
- **Owner pages are private** (mock cookie auth), and invite pages are `noindex`.
- **One source of pixel art.** `web/pixel.py` feeds both the SVG card and the Pillow
  preview, so the link preview always matches the page.
- **Brand:** Pixelify Sans is bundled (SIL Open Font License, `static/fonts/OFL.txt`),
  ligatures are off, and only the 8 palette colours are used. Motion stops under reduced-motion settings.

## Run Stage 1 core: the AI writer + approval inbox

```bash
python -m scripts.inbox demo        # writes 4 sample drafts: a reply, a post, an email, a nudge
python -m uvicorn soultied_gtm.web.app:app --reload
# open http://127.0.0.1:8000/inbox  -> approve / edit / reject / mark posted
```

Put **one** AI key in `.env`: `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` (the case allows Claude, ChatGPT or Gemini).
With `SOULTIED_LLM_PROVIDER=auto` it uses whichever key is set; with no key, everything runs in dry-run mode.
Check the model names and prices in `.env.example` / `ai.py` against your account.

**How a draft is made (`soultied_gtm/ai.py`):** Claude drafts → **free rules check**
(banned hype words, length, links, "stitches"/"After dark" explained, replies must say
they're from a student team working on growth ideas for Soultied, never "the Soultied team") → **Claude brand + honesty review** against a facts sheet
(`brand.py`), so it can't invent features, prices or "real couple" quotes → if it fails,
**one rewrite** using the reasons → if that fails too, a **safe template**. Every call logs
tokens and ₹ cost.

**The inbox (`soultied_gtm/inbox.py`):** every draft lands as `pending`. Only `approved`
or `edited` items can be marked `posted`, so no code path can publish without a human.
Founder edits are re-checked against the brand rules and flagged, but the human has the
final say. Every action is written to `decisions` as a plain-language audit trail.

## Run Stage 1: the listener

```bash
python -m scripts.radar --source real     # 3 real public posts in data/real_posts.json (r/LongDistance, 9 Dec 2026)
python -m scripts.radar --source sample   # 60 fictional public posts -> scored -> top 10 replies drafted
python -m scripts.radar --fresh    # re-run the demo from scratch
# then open /radar (what it heard and why) and /inbox (approve the replies)
```

**Real posts first (Reddit, 10 Dec 2026):** the deployed demo seeds `data/real_posts.json`, not the
fictional sample. Three real r/LongDistance posts from 9 Dec 2026, found via the public RSSAmp mirror
(Reddit itself blocked the live-browser check that day — "blocked by network security", then "Too Many
Requests" — so the bodies are the excerpts as listed there; read the full post on Reddit before replying
by hand). All three are r/LongDistance, which bans self-promotion, so the radar correctly saves them as
**content ideas with no Soultied reply drafted** — the inbox is empty on a fresh deploy until a real post from a
promo-allowed community is added. Each real post does carry a **help-only draft** (`draft_reply` in
`data/real_posts.json`, shown in the Draft column on `/radar`): no brand, no link, max 90 words, for the
founder to copy by hand if she chooses to reply. It is stored on the radar row, never submitted to the
inbox, and nothing is posted automatically. A fourth candidate ("What do I do?", 9 Dec) was held out: two mirror
reads showed different excerpts, the second suggesting fear the relationship is ending, so it needs a
full human read before any use. A fifth candidate ("Hey do you use any LDR apps?", 10 Dec) was left out:
one line, no problem stated, nothing to classify on. The keyword classifier was also widened for real
language (awkward / disconnected / lost chemistry, "what should we do", "what do I do", leaving) — the
fictional posts were written to match the old keywords, real posts were not, and three of the four were
first scored `not_relevant`.

The pipeline is **fetch → classify → safety filters → rank → draft top 10 → approval inbox**.

- **Classify:** intent (`going_ldr`, `watch_together`, `ldr_struggle`, `not_relevant`), moment
  (visa, airport goodbye, study abroad, move-in, job move) and a 0–1 score for "a helpful reply would
  be welcome here." Dry-run uses a transparent keyword model; with a key, the cheaper AI model labels
  posts. Keyword safety flags are always merged in, so the AI can only make it *more* cautious.
- **Safety, before any drafting:** posts from people who may be under 18, breakups, grief, spam,
  "no advice please" and off-topic posts are skipped with a reason. Communities that ban
  self-promotion get **no reply**; their questions are saved as content ideas.
- **Fast and cheap with a real key:** obvious noise and safety cases are decided by the free keyword
  pass (no AI call). The rest are labelled 8 at a time, replies are drafted in parallel, every call
  has a 45 s timeout, and OpenAI reasoning models run at low effort. Live progress is shown.
- **Rank:** score, then newest. No intent gets more than 6 of the 10 slots, so the founder sees a mix.
- **Honest replies:** helpful tip first, then "Full disclosure: I'm on a student team working on growth ideas
  for Soultied.", at most one link. A reply that claims to be Soultied staff ("I'm on the Soultied team",
  "our app", "we make") fails the brand check: we are students, not the company.
- **Privacy:** only link, text, community, time and scores are stored, with no usernames or profiles.
  Raw posts are purged after 30 days, and the same post is never drafted twice.
- **Real data:** `RedditSource` reads public posts through Reddit's official API (keys in `.env`). Read
  Reddit's Data API terms and each community's rules first, and fill its promotion allow-list yourself.
- **Paste mode (real data, no API, no scraping):** Reddit closed self-service API access in Nov 2025, so
  until access is approved the founder reads a public post in their own browser and pastes its link, title
  and text on `/radar` (or `python -m scripts.radar --source paste --add URL --title "..." --body "..." --promo-ok`).
  The post runs through the same classify → safety → rank → draft pipeline. Only what was pasted is stored,
  never usernames. The founder ticks "I checked this community's rules" only after reading them; unticked,
  the post becomes a content idea with no reply. We never scrape Reddit or use unofficial data dumps.

Sample posts live in `data/sample_posts.json` (made by `scripts/data_src/make_sample_posts.py`).
They're fictional, and their links use the reserved `sample.invalid` domain. They are still used by
`--source sample` and by the tests; the deployed demo no longer seeds them (see `scripts/seed_demo.py`).

### A busy day: the synthetic source (by siddo120)

```bash
python -m scripts.radar --source synthetic --fresh   # 222 fictional posts across 13 subreddits
python -m scripts.make_synthetic                     # regenerate data/synthetic_reddit_posts.json (seed 7)
```

The 60 sample posts show each rule once; the synthetic day shows them **at volume**: 13 subreddits, with
off-topic noise, posts from minors, breakups and crisis posts mixed in the way a real daily pull looks. Each
subreddit carries a promotion level (`open`, `strict`, `unknown`). Only `open` gets a disclosed reply;
`strict` and `unknown` are treated as "no", so those questions become content ideas. In dry-run, 222 posts
give **3 replies, 58 content ideas and 161 skips**, every one with a reason on `/radar`. Timestamps are
re-based so the newest post is always "now". No usernames are stored, even fake ones.

Running it found a gap: there was no rule for someone in crisis. Posts that mention self-harm, suicide or
wanting to die are now flagged **`distress`** by the free keyword pass, before any AI call, and skipped on
Reddit and Instagram. The AI may add this flag but can never remove it.

### The review sheet: the inbox in Excel (design by siddo120)

```bash
python -m scripts.review_sheet export                 # pending drafts -> data/exports/review_<time>.xlsx
python -m scripts.review_sheet import data/exports/review_<time>.xlsx
```

For a founder working offline or on a phone: one row per pending draft (where, what the post was about, why
it was drafted, the draft, its brand check), then a yellow **Approve / Edit / Reject** dropdown, "your edit"
and "reject reason". Import applies the decisions through the same inbox state machine as `/inbox`, logged
as "founder (sheet)". Items already decided on `/inbox` are reported as already handled, blank rows stay
pending, and nothing is ever posted from the sheet.

## The GTM Agent: research, a content plan, and drafts (by siddo120)

`gtm_agent/` is siddo120's agent from [siddo120/soultied-gtm PR #1](https://github.com/siddo120/soultied-gtm/pull/1).
It researches what long-distance couples search for, which competitors get cited and where the conversations
are, ranks that into a P0/P1/P2 content plan the founder edits, then drafts blogs for Soultied's own site
(AEO-checked) and Reddit replies. `/gtm` in Claude Code runs it and stops at the founder gate.

```
python -m scripts.build_gtm_showcase --run-offline
```

runs it offline (bundled sample of search results, template writers, no key) and refreshes the console's
**GTM Agent** tab at `/gtm-agent`. With `OPENAI_API_KEY` and `TAVILY_API_KEY` in `.env`, run the steps in
`gtm_agent/README.md` and then `python -m scripts.build_gtm_showcase`.

When we merged it, the Reddit side was changed to fit the case rules: **no seed posts and no personas**
(it drafts replies only, for threads where someone already asked, in the team's own voice), and the only
Soultied mention allowed is *"Full disclosure: I'm on a student team working on growth ideas for Soultied."*
`honesty_check()` enforces it. Details in `gtm_agent/README.md`.

## Run Stage 1: the Instagram listener

```bash
python -m scripts.instagram --source sample --top-percent 10 --fresh
python -m scripts.instagram --source real --top-percent 100 --fresh   # 5 real public posts in data/real_instagram.json
python -m uvicorn soultied_gtm.web.app:app --reload
# open http://127.0.0.1:8000/instagram
```

**Real posts first (Instagram, 10 Dec 2026):** the deployed demo seeds `data/real_instagram.json`,
not the fictional sample. Five real public posts from 7–9 Dec 2026, captions verified by direct
lookup. Each carries a human-written `draft_comment` (max 25 words, no link, no Soultied mention)
for the founder to copy by hand; the run uses that supplied comment for both variants and always
recommends the soft one, so no product push is invented. Honest limits, stated in the file: only
1 of the 5 is a clean help-seeker (repeating the same questions on calls); the others are genuine
missing-you / goodbye posts, and no clean P1 (time zones) or P3 (watching together) post was found
in the 72-hour window — the P3 space was mostly competing watch-app ads, and P1 was mostly
advice/quote accounts. Two further candidates were left out: one with an app affiliation in its
bio, one advice account. Short Instagram captions rarely contain the keyword classifier's words,
so a real post with a supplied draft is not skipped as "off-topic" — a person vetted it, not the
keywords — while every other safety check (ads, giveaways, "no brands", under-18, distress, older
than 72 h) still applies. The seed runs Instagram with `--top-percent 100`, so all 5 safe real
posts get a comment drafted.

It finds recent public posts and reels about long distance, keeps the few where a kind comment from
**@soultied.app** would be welcome, and drafts two versions: **soft** (no product) and **with the pinned
reel** ("we made a tiny 18-sec reel about this, it's pinned on our profile 🤍"). A person approves every
comment and **posts it by hand**.

**Pipeline** (`soultied_gtm/instagram.py`, reusing the listener's classifiers, the AI writer, the brand
rules and the approval inbox): fetch → classify → safety → score → top P% → daily cap and intent mix →
2 drafts each → `/instagram`.

- **Skipped, with a reason:** may be under 18 (school signs), breakup/grief/abuse, explicit, giveaways,
  ads and other apps' promotions, "no brand comments", "no advice", older than 72 h, an account we already
  commented on in the last 30 days. Non-English posts become content ideas.
- **Score** = 0.55 × relevance (AI or keyword confidence) + 0.25 × freshness (fades over 72 h) +
  0.20 × conversation (comment count, plus a question or a pain we solve). Likes only break ties.
- **Limits:** the top `IG_TOP_PERCENT` (10%) of fetched posts, never more than `IG_DAILY_CAP` (8) comments
  a day, at most half from one intent. Everything else is listed as "watched, not replied", with the reason.
- **Comment rules** (`brand.rules_check(..., "ig_comment")`): ≤ 220 characters, no links or web
  addresses, no hashtags, ≤ 1 emoji, no "link in bio" / "DM us" / over-claiming, never a fake user voice,
  never copying their caption back. A draft that fails gets one rewrite, then a safe template.
- **Privacy:** permalink, caption, counts and scores only. A handle (from a paste or a mention) is stored
  only as a salted hash, so "one comment per account per 30 days" works without knowing who. Captions are
  deleted after 30 days.

**Sources**

| Source | What it is | Status |
|---|---|---|
| `sample` | 50 fictional posts and reels with 9 traps, plus 3 @mentions (`data/sample_instagram.json`) | default, still used by tests |
| `real` | 5 real public posts, 7–9 Dec 2026, each with a human-written comment (`data/real_instagram.json`) | deployed demo; run with `--top-percent 100` |
| `paste` | the founder pastes a public post's link and caption on `/instagram` | real data, no API needed |
| `graph` | Meta's Instagram Graph API hashtag search | off until set up; falls back to sample with a ⚠ |
| mentions | posts that @mention @soultied.app (path B) | sample-backed; live needs Meta's webhook |

**Setting up the official API** (only path we use: no scraping, no unofficial APIs, no browser automation):
1. Make @soultied.app an Instagram **Business or Creator** account linked to a Facebook Page.
2. Create a Meta app, add the Instagram Graph API, and request **"Instagram Public Content Access"**
   through **App Review** (Meta reviews the use case; allow days to weeks).
3. Put `IG_ACCESS_TOKEN` and `IG_USER_ID` in `.env` (never in chat or code; the token is redacted from every log).
4. Limits we enforce: **30 unique hashtags per rolling 7 days** (the 31st is refused, with a reason),
   50 results a page, backoff on rate limits. Hashtag search returns no usernames, so the 30-day account
   rule applies to pasted posts and mentions; for API posts we never comment twice on the same post.

**What stays manual, and why:** the API can't comment on media found through hashtag search, so a person
copies the approved comment, opens the post and pastes it. Replies where someone @mentions us *can* go through
the API (`POST /{ig-user-id}/mentions`); they show "can be sent via API" and stay simulated unless
`IG_SEND_ENABLED=1`. Comments are text only: "video attached" means pointing to our pinned reel, and the
card shows the video so the founder can share it on our own story if the post invites that. Never DMs.

## Run Stage 1: the free tool and the post maker

```bash
python -m scripts.content
python -m uvicorn soultied_gtm.web.app:app --reload
```
Then open `/awake` (the free tool) and `/inbox` (the carousels and any opt-in emails).

**"When are we both awake?" (`/awake`).** Two cities and awake hours give the overlap, half-hour
bars for both people, and a shareable 1080×1350 pixel card (`/awake/card.png`, with Open Graph tags so a shared
link previews the card). Under it: "Make a place for two" and an **optional** email opt-in.
- The maths walks a real day minute by minute, so it stays right across daylight saving, half-hour zones
  and windows past midnight. No overlap gets a kind suggestion, not an error.
- Using the tool stores **no names or emails**. Events record only a random visitor id and the two time zones.
- An email is stored **only** if the box is ticked, with the exact consent words and a one-click
  unsubscribe. The welcome email is drafted into `/inbox` for approval, never auto-sent. Unsubscribing
  withdraws anything still waiting.

**Post maker (`python -m scripts.content`).** `data/moments.json` is the moment calendar (winter-break
goodbyes, Valentine's, admission results, the Indian fall intake, move-in week…). Each carousel is
3 slides + caption + hashtags, written by the AI, brand-checked, then **drawn as pixel art from the same
art data as the product**. Every slide carries a "made with AI" label. Text is drawn without anti-aliasing,
so every pixel is a brand colour, and a test checks it. Carousels wait in `/inbox` with their slides.
Use `--date 2027-01-03` to preview another season, or `--theme india_fall_intake`.

`python -m scripts.radar --fresh` now also withdraws the previous run's unapproved drafts, so the inbox
only shows the latest run. Brand-check notes appear only when something is flagged.

## The 18-second invite-story video

```bash
python -m scripts.video.render_story
```
This renders `media/video/soultied_invite_story_9x16.mp4` (reels, WhatsApp), `..._4x5.mp4` (feed, email)
and a poster PNG, all from `pixel.py`: the same pixel art as the product. It's 24 fps and silent on purpose
(no music without rights), with captions on screen. Scenes: Two cities → One little invite → There's a spot for
you → Same couch, different cities → "A little place for the two of you · soultied.app". `/tour` plays it, and
the opt-in email links there. Don't use it in Reddit replies (one link, no ads).

## Run Stage 2: the machine that fills the second seat

```bash
python -m scripts.machine tick         # look at every place once; draft what's due
python -m scripts.machine ff 24        # fast-forward 24 h (demo time machine), tick, send what's due
python -m scripts.machine send         # "send" approved messages whose time has come
python -m scripts.machine status       # clock, recent decisions, schedule
python -m scripts.machine reset-clock
```
The web app follows the machine's clock, so you can build a place, fast-forward, open the invite and
watch nudges fire in order.

| Trigger | When | To | What |
|---|---|---|---|
| `seat_1` | place built, invite not sent after 15 min | the builder | "your card is ready", with honest advice about the partner's local time |
| `seat_2` | invite sent, unopened after 24 h | the builder | add a P.S. (fresh preview) or send at their evening |
| `seat_3` | opened but no join after 24 h (or 72 h unopened) | the builder | share the 18-second look (`soultied.app/tour`) |
| stop | after 3 nudges, or the moment the partner joins | | pending nudges are withdrawn |
| `week_1` | partner joined | both, if they consented | ONE approval schedules day 1 letter · day 3 game · Friday movie night · day 7 fire, each at an evening both are awake |

**Rules are code, and each one is tested (`tests/test_machine.py`):** the partner is never messaged before joining;
messages go only on channels people allowed (otherwise blocked, logged as `nudge_blocked`, reason `no_consent`);
quiet hours 22:00–08:00 in the recipient's zone defer a message to 8:00 rather than drop it; at most 3 empty-seat
nudges, at least 24 h apart; never the same trigger twice; nothing is sent without approval; consent is re-checked
at send time; and an unsent nudge older than 12 h expires, because "it's 4 am for them now" goes stale.

## Smarter nudges: nudge only where it changes the outcome

Some owners would send the invite anyway, some never will, and a few are put off by one more message. The uplift
model (`soultied_gtm/uplift.py`, page `/uplift`) estimates, for each empty-seat nudge, how much it raises the chance the
partner joins: two logistic regressions (nudged / not nudged), uplift = the difference (a T-learner), in plain Python.
It is trained on a **simulated randomised experiment** (half of 8,000 places nudged; assumptions in `uplift.simulate`).

| Policy: nudge only if uplift ≥ 5 points | Nudge everyone | Smarter nudges (worst – best of 5 populations) |
|---|---|---|
| Places nudged | 100% | 63–73% |
| Extra joins kept | 100% | 90–100% |
| Owners a nudge puts off ("do-not-disturb"), still nudged | 100% | 0–13% |

Rollout is safest-first via `NUDGE_POLICY` in `.env`: **shadow** (default) scores every nudge and logs what it would skip
but sends as before; **on** skips low-uplift nudges, keeping a random 10% of would-be skips so a live randomised
comparison keeps the model honest and retrainable; **off**. The model can only remove nudges: consent, quiet hours,
the 3-nudge cap and approval are unchanged, and the partner is never contacted.

```bash
python -m scripts.uplift train       # simulate the experiment, fit, evaluate across 5 populations, save
python -m scripts.uplift score       # what the policy says for each empty seat now
```

## Run Stage 3: keep & grow, and the control room

Stage 3 runs inside the same `tick` and the same rules gate as Stage 2 (`soultied_gtm/grow.py`): consent per
person and channel, quiet hours (held, never dropped), once per trigger per person, approval before anything sends.

| Trigger | Message | Why |
|---|---|---|
| Both showed up 14 days in a row (the fire) | "Know another couple who just went long-distance?" with the couple's own link, `soultied.app/r/<code>` | word of mouth has the best seat rate (55%) |
| The couple used all 3 free movie nights | one Plus offer: one of you pays, you both get it, the right price for their country | at most once per 30 days; never if they already have Plus |
| India, monthly Plus, 5 days before it ends | "Nothing renews by itself, so nothing will be charged", and the yearly plan (Rs 1,199, about 8 months' price) | Indian plans never auto-renew, so a reminder keeps couples who want to stay |

| The went-quiet model says a still-warm couple is drifting (or they already went quiet) | one gentle bring-back letter each: a voice note they'll wake up to, a 3-card letter, or one short game, picked from what's driving their risk | at most every 14 days; never mentions a prediction or who's been less active |

**The went-quiet model** (`soultied_gtm/quiet.py`, page `/quiet`): for a couple who shared at least one day this
week, the chance of no shared day in the next 7. Seven behaviour features from their own events (shared days this
week and last, days since a shared day, balance between the two, streak, movie nights, awake overlap), a logistic
regression in plain Python, so every weight is readable and there are no new dependencies. Trained and tested on
**simulated** couples (assumptions in `quiet.simulate`): on 600 held-out couples it reaches AUC 0.88 against 0.79 for
the hand rule "2+ days without a shared day", with twice its precision (50% vs 24%), and flags 38% of couples who go
quiet while their fire is still warm, a median 7 days before their last shared day. Retrain on real events once a
few hundred couples are seated, and use a holdout before claiming it brings anyone back.

```bash
python -m scripts.quiet train        # simulate, fit, evaluate, save data/quiet_model.json
python -m scripts.quiet score        # every seated couple's risk now
python -m scripts.machine drift 6    # demo: one partner stops showing up; watch the risk climb until a letter is drafted
```

No discounts or rewards we don't offer, no fake urgency. Referral sign-ups arrive with source `referral`
and the referring place's code; we never record who clicked.

Demo helpers stand in for real app use (the mock app has no letters or payments):

```bash
python -m scripts.machine use 14      # both open the daily letter 14 days running, then tick
python -m scripts.machine limit       # the couple hits the free movie-night limit, then tick
python -m scripts.machine plus        # the owner starts monthly Plus (India), then tick
python -m scripts.machine ff 600      # 25 days later: the renewal reminder
```

**The control room** (`/control`, add `?live=1` to refresh every 4 s): the couples funnel from live events,
what each stage did, what's waiting for a person, AI spend against the Rs 4,000 budget, the safety counts
that should always be 0 (messages to a partner before they joined, inside quiet hours, without consent,
anything out without approval), the guards that fired, and the latest decisions. `/api/control` gives the
same as JSON.

## What Phase 1 proves

- **One door for events.** Everything goes through `write_event`, which validates the
  event and enforces idempotency. A retried webhook (same event + place + timestamp) is
  ignored *and logged* in `event_rejections`, so the demo can show the rule working.
- **A faithful baseline.** With 2,000 couples, the simulated funnel reproduces the
  case's illustrative numbers: ~75% build a place, **42.6% second seat**, ~43% back
  in week 2, ~7% Plus.
- **Fair comparison.** Couple *i* gets identical random draws in both scenarios
  (common random numbers), so the machine only flips couples who were on the edge.
- **Messy data on purpose:** ~2% duplicate events, ~6% owners with no consent at all,
  and 5 invites that land at ~3 AM for the partner. Phases 3–4 show the machine handling them.

## The assumptions (all in `soultied_gtm/config.py`)

| Assumption | Value | Why |
|---|---|---|
| A sends the invite after building | 70% | case gives only place → joined; we split it |
| B opens the link | 75% | same |
| B joins after opening | derived (~81%) | makes the baseline hit the case's 42.6% |
| Uplift: A sends (decorated card, evening nudge) | ×1.10 | hypothesis |
| Uplift: B opens (card link preview) | ×1.10 | hypothesis |
| Uplift: B joins ("your spot" hook, nudges to A) | ×1.05 | hypothesis |
| Uplift: both back in week 2 (first-week plan) | ×1.15 | hypothesis |

The combined second-seat lift is about ×1.27, taking 42.6% to roughly 53%. That's just
under the 55% that word-of-mouth couples already reach in the case data, so the target
has already been shown to be possible. **Machine numbers are projections from these
assumptions, not measured results.** The deck shows them as a sensitivity table.

## Layout

```
soultied_gtm/
  config.py     case numbers, assumptions, models, budget, rule limits
  db.py         SQLite schema (users, places, events, rejections, decisions, messages)
  events.py     Event model, validation, idempotent writer
  simulator.py  mock couples -> events (baseline / machine, with edge cases)
  funnel.py     funnel metrics computed only from events
  web/
    app.py        FastAPI mock app (pages, invite, preview, event API)
    pixel.py      pixel art as data (scenes, sprites, frames)
    preview.py    Pillow link-preview renderer (cached per card design)
    templates/    Jinja pages; _card.html is the couple card
    static/       style.css, Pixelify Sans font files
scripts/simulate.py   CLI
scripts/make_synthetic.py  the synthetic Reddit day (by siddo120)
scripts/review_sheet.py    the inbox as an Excel sheet (export / import)
scripts/build_gtm_showcase.py  snapshot the GTM Agent's run for /gtm-agent
gtm_agent/            siddo120's GTM Agent (research -> content plan -> drafts), see its README
data/gtm_agent/       the snapshot the /gtm-agent tab shows
tests/                test_phase1.py (events, simulator), test_web.py (app + invite rules)
```

## Hard rules the machine will enforce (Phases 3–5)

1. Never message the partner (B); empty-seat nudges go to A only.
2. Consent per channel, or the message is blocked with the reason `no_consent`.
3. Quiet hours 22:00–08:00 in the recipient's time zone: the message is deferred.
4. At most 3 empty-seat nudges per place, at least 24h apart.
5. Duplicate events are ignored and logged (done in Phase 1).
6. Every AI-written message waits for the founder's approval; sending is simulated.
7. Brand lint: cosy, clear, no hype, Soultied words explained.
8. Mock or public data only.
