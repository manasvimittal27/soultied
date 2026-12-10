# GTM Agent (research → content plan → drafts)

Built by **[siddo120](https://github.com/siddo120)** in [siddo120/soultied-gtm](https://github.com/siddo120/soultied-gtm)
([PR #1, "GTM Agent v2"](https://github.com/siddo120/soultied-gtm/pull/1)), merged here so the whole team's
work lives in one repo. The console shows its latest run at **`/gtm-agent`**.

## What it does

| Stage | Module | Output (in `gtm_agent/data/exports/`) |
|---|---|---|
| Radar: what people search | `src.discover` | `discovery_keywords_*.csv/xlsx` |
| Radar: who gets cited, in what format | `src.competitors` | `competitors_*.csv`, `content_formats_*.csv` |
| Radar: where the conversations are | `src.map_channels` | `channels_*.csv/xlsx` |
| Content plan, P0/P1/P2, founder-editable | `src.content_plan` | `content_plan_*.xlsx/json` |
| Studio: blogs for Soultied's own site (AEO-checked) | `src.gen_article` | `articles/*.html` |
| Studio: Reddit reply drafts (AEO + honesty checked) | `src.gen_reddit` | `reddit_content_*.xlsx` |

`/gtm` (in `.claude/commands/gtm.md`) runs it end to end in Claude Code and **stops at the founder gate**:
nothing is written until the plan is approved, and nothing is ever posted.

## Run it

From the repo root, with the repo's virtualenv active:

```
cd gtm_agent
python -m src.discover
python -m src.competitors
python -m src.map_channels
python -m src.content_plan build
python -m src.gen_article --from-plan
python -m src.gen_reddit --from-plan
cd ..
python -m scripts.build_gtm_showcase
```

Keys (`OPENAI_API_KEY`, `TAVILY_API_KEY`) are read from the repo's `.env`, or from `gtm_agent/soultied.env`.
Without keys, or offline: `python -m scripts.build_gtm_showcase --run-offline` runs every step on the bundled
sample of search results (`data/synthetic/tavily_*.json`, placeholder sources) with the template writers.

## What changed when it was merged

- **No seed posts, no personas.** The original also wrote Reddit *posts* in made-up personas' voices
  (`personas/*.md`). Starting threads as pretend couples is astroturfing and breaks the case rules, so
  `gen_reddit` now drafts **replies only**, for threads where a real person has already asked, in the
  team's own voice. `personas/`, `persona_intake`, `generate_posts` and `generate_comments` were not brought over.
- **Disclosure.** In brandable categories the only Soultied mention allowed is
  *"Full disclosure: I'm on a student team working on growth ideas for Soultied."* Empathy categories carry
  no brand. `honesty_check()` rejects fake lived experience ("my boyfriend", "what worked for us"), links,
  staff claims and undisclosed mentions; a dishonest LLM draft is never kept.
- **One key file.** `src/envload.py` also reads the main repo's `.env`.
- **Not brought over:** his v1 Reddit scraper pipeline (`pipeline`, `scrape`, `reddit_client`, `draft`, …),
  because this repo already has its own Radar (`soultied_gtm/radar.py`).

Everything else is his code as written.
