---
description: Run the Soultied GTM agent end-to-end — Radar research, then a founder-gated Content Plan, then Studio content generation (Reddit + branded blogs).
argument-hint: "[optional: reddit-only | articles-only | P0 | refresh]"
---

You are driving the **Soultied GTM Agent**. Orchestrate the full pipeline below in order.
Work from the `gtm_agent/` folder of the Soultied repo (`cd gtm_agent`) and run Python with the
repo's virtualenv (`../.venv/bin/python`, written below as `.venv/bin/python`). The OpenAI and
Tavily keys are read from the repo's `.env` (or `gtm_agent/soultied.env`). The founder's argument (if any) is: **$ARGUMENTS** — read it as a
focus hint (`reddit-only`, `articles-only`, a priority like `P0`, or `refresh` to force new research).

## Hard rules
- **Never skip the gate in STEP 3.** Stage B must not run until the founder has approved the plan.
  This is the whole point of the agent — his eyes on the plan before anything is drafted.
- Never commit, push, or post anything. This produces review artifacts only; nothing goes live.
- Reddit: replies only, never seed posts, never a made-up persona. A reply may name Soultied
  only in the disclosure sentence ("Full disclosure: I'm on a student team working on growth
  ideas for Soultied."); empathy categories carry no brand. Any row whose Honesty column is not
  PASS is dropped, not shipped.
- Secrets live in `soultied.env` / `.env` — never print, echo, or commit them.
- If a step errors, stop and show the founder the error; do not fabricate output or fall back silently.

---

## STEP 1 — Radar (research, Stage A)
First check whether today's research already exists:
`ls -t data/exports/discovery_keywords_*.csv data/exports/content_formats_*.csv data/exports/channels_*.csv 2>/dev/null | head`

- If all three are dated **today** and the argument is **not** `refresh`: tell the founder research
  is fresh and ask if he wants to reuse it or re-run. Reuse by default.
- Otherwise run the three Radar agents (each writes CSV/xlsx to `data/exports/`):
  ```
  ../.venv/bin/python -m src.discover
  ../.venv/bin/python -m src.competitors
  ../.venv/bin/python -m src.map_channels
  ```
  Run them as background commands if they are slow; report a one-line summary of each
  (keywords found, competitor formats, channels mapped). Do not dump raw output.

## STEP 2 — Build the Content Plan
`../.venv/bin/python -m src.content_plan build`
(use `build --merge` instead if a plan already exists today and the founder has prior edits to keep).

Then read `data/exports/content_plan_<TODAY>.json` and render it to the founder **as a compact
Markdown table in chat**, grouped by Channel, sorted P0 → P2, with columns:
**Priority · Channel · Format/Category · Topic/Angle · Why**. Keep topics short. Below the table,
note the counts (e.g. "8 in-house, 19 Reddit; 7 are P0").

## STEP 3 — THE GATE (approve or edit) — STOP HERE
End your turn with exactly this ask, then **wait for the founder's reply**:

> Here's your Content Plan. **Approve it as-is, or tell me your edits** — e.g. "skip the two
> Soultied-vs-Between comparisons," "rewrite the listicle to target people who hate video calls,"
> "add a note to the date-ideas Reddit row: keep it playful," or "only do P0 this week."

When he replies:
- **If he approves** → go to STEP 4.
- **If he gives edits** → translate each into a structured edit and apply them with ONE call:
  ```
  .venv/bin/python -c "import json,src.content_plan as cp; print(cp.apply_edits(json.loads('''<EDITS_JSON>''')))"
  ```
  where `<EDITS_JSON>` is a list of objects, each targeting a row by `id` (from the JSON, exact)
  or by `match` (a punctuation-insensitive substring of the id or topic), setting any of:
  `decision` ("Skip"/"Include"), `topic_override`, `format_override`,
  `priority_override` ("P0"/"P1"/"P2"), `notes`. Matching rules:
  - For a **precise per-row change** (especially `topic_override`), target by `id` — one row.
  - For a **bulk action** across several rows (e.g. "skip all comparisons"), add `"all": true`
    so every matching row is changed, not just the first.
  Example: `[{"match":"comparison","decision":"Skip","all":true},{"id":"inhouse-listicle-...","topic_override":"7 apps for couples who hate video calls","notes":"Funny; lead with the no-call angle; mention async letters"}]`
  Report what applied vs unmatched, re-render the changed rows, and **ask once more** to approve
  or keep editing. Only proceed to STEP 4 on an explicit approval.

## STEP 4 — Studio (generation, Stage B)
Drain the founder-approved plan. Honor the `$ARGUMENTS` focus hint:
- Reddit (unless `articles-only`):
  `../.venv/bin/python -m src.gen_reddit --from-plan` (add `--priority P0` if he scoped it)
- In-house blogs (unless `reddit-only`):
  `../.venv/bin/python -m src.gen_article --from-plan` (add `--priority P0` / `--max N` if he scoped it)

Both generators enforce the AEO gate and will loudly warn if the LLM fails (expired key etc.) —
if you see that warning, stop and tell the founder; do not present template output as real.

## STEP 5 — Deliver
Summarize what was produced and surface the files with the file tool:
- `data/exports/content_plan_<TODAY>.xlsx` — the plan he approved (durable record)
- `data/exports/reddit_content_<TODAY>.xlsx` — the Reddit reply worksheet (thread to look for, draft,
  AEO + Honesty checks, review cols)
- `data/exports/articles/*.html` — the branded blogs (open one to show the on-brand render + backlink)

Report AEO and Honesty pass counts honestly, note anything that failed, and remind him nothing was posted —
these are review artifacts for him to approve and ship himself. For a Reddit reply, a person
finds a real thread where someone asked, reads it, and posts from their own account.

To refresh the console's GTM Agent tab afterwards: `cd .. && .venv/bin/python -m scripts.build_gtm_showcase`.
