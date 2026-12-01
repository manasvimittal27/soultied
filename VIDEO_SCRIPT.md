# Demo video script (target 4:50, hard limit 5:00)

Screen-record the real app and terminal, not slides. Upload as **YouTube unlisted** (or Google Drive "anyone with
the link"), then open the link in a private window to check it plays without signing in.

The Stage 2 part was rehearsed end to end on the code. It pins the machine clock to **7 pm in Pune** first, so every
moment happens the same way whatever time you record.

## Before you record (about 15 minutes)

Terminal 1, a fresh database and the app:

```
cd ~/Downloads/soultied-gtm-v8/soultied-gtm
source .venv/bin/activate
mv data/soultied.db data/soultied-before-video.db
python -m scripts.machine reset-clock
python -m uvicorn soultied_gtm.web.app:app --reload
```

Terminal 2, pin the clock to 7 pm Pune and pre-run the Instagram listener (live AI, about a minute):

```
cd ~/Downloads/soultied-gtm-v8/soultied-gtm
source .venv/bin/activate
H=$(python -c "from soultied_gtm import db, machine; from zoneinfo import ZoneInfo; c=db.connect(); machine.ensure_schema(c); n=machine.now(c).astimezone(ZoneInfo('Asia/Kolkata')); print(round((19-n.hour-n.minute/60)%24,2))")
echo $H
python -m scripts.machine ff $H
python -m scripts.instagram --source sample --top-percent 10 --fresh
```

Then, in a normal browser window, make the **no-consent case**: at http://127.0.0.1:8000/ sign up as **Maya**, leave the
email box **unticked**, partner Dev, America/Toronto, "Send it as it is", then on the share page press **Copy link**.

Have ready: one **real public Reddit post** (r/LongDistance or r/studyabroad, one you've read the community rules for) and
its link, title and text in a note to paste from.

Tabs (one command): `open http://127.0.0.1:8000/demo http://127.0.0.1:8000/radar http://127.0.0.1:8000/instagram http://127.0.0.1:8000/inbox http://127.0.0.1:8000/ "http://127.0.0.1:8000/control?live=1"`,
plus one **private window** for Rohan. Every console page has the same nav bar, so you can also click between them.
Terminal font bigger (Cmd +), notifications off.

## The recording

| Time | Do | Say (roughly) |
|---|---|---|
| 0:00–0:12 | `/demo`: scroll from the headline to the three stage cards | "Soultied only works with two people: 840 rooms sat empty in 8 weeks. This is a machine that wins couples, not users: find, seat, keep. Here it is running." |
| 0:12–0:30 | Terminal 2: `python -m scripts.radar --fresh` (live) | "Stage 1, Find. The listener reads public posts. It never DMs anyone." |
| 0:30–1:00 | `/radar`: point at skip reasons (under 18, grief, no advice). Then **paste the real Reddit post**, tick the rules box, "Check it and draft" | "Reddit closed its API, so we don't scrape: I paste a real public post, and it goes through the same safety rules and drafts a reply." |
| 1:00–1:25 | `/instagram`: funnel strip, one card's two drafts (soft / with the pinned reel), then the "watched, not replied" table with the traps | "Instagram: top 10%, at most 8 a day, a teen post, a giveaway, a 'no brand comments' creator, all skipped. Comments go up by hand." |
| 1:25–1:35 | `/inbox`: approve one Reddit reply | "Nothing public goes out until a person says yes." |
| 1:35–1:55 | `/`: sign up as **Aanya** (tick email), partner **Rohan**, America/Toronto, decorate, "Send it as it is". Don't copy the link yet | "Stage 2, the core. Aanya decorates a card. That card is the ad Rohan will see." |
| 1:55–2:10 | `python -m scripts.machine ff 0.3` → approve nudge 1 in `/inbox` → `python -m scripts.machine send` | "15 minutes, not sent: one nudge, to Aanya only, with Rohan's local time in it." |
| 2:10–2:30 | Share page: **Copy link**. `python -m scripts.machine ff 25` → `⛔ blocked no_consent` for Maya, nudge 2 for Aanya. Approve, `python -m scripts.machine send` | "A day later, unopened: nudge 2. Maya never gave consent, so hers is blocked." |
| 2:30–2:42 | Private window: paste the invite link, the card flips, "your spot" pulses. Don't join yet | "Rohan opens it: his name, an empty spot." |
| 2:42–3:02 | `python -m scripts.machine ff 26` → `⏸ held … until 8 am`. Approve, then `python -m scripts.machine ff 10` → `■ stopped` and Sent 1 | "10 pm in Pune: the last nudge waits for morning. That's three, so it stops. And look at its score: an uplift model says a third email after Rohan already opened would lower his chance of joining. In shadow mode we log that; switched on, it's never sent." |
| 3:02–3:30 | Private window: **Take your spot**, join as Rohan. `python -m scripts.machine tick` → approve week_1 → `python -m scripts.machine ff 192` → Sent 8 | "2 of 2, the fire lights. One approval plans a first week for both, in each person's evening." |
| 3:30–3:45 | `python -m scripts.machine use 14` → 🔥 14 days, `grow_refer` for both | "Stage 3, keep and grow. Fourteen days of fire: we ask the happiest couples if they know another couple apart, because word of mouth seats 55% of partners." |
| 3:45–4:00 | `python -m scripts.machine drift 6`: the risk bar climbs day by day, ⚑ at risk on day 5, a bring-back letter for each. Flash `/quiet` | "And before a couple goes quiet: a small model spots the drift about a week early, and sends one gentle idea, never a guilt trip. It beats the obvious rule at twice the precision." |
| 4:00–4:35 | `/control?live=1`: the funnel, the three stage boxes, "Safety, counted" all 0 ✓, guards that fired, AI spend vs ₹4,000 | "The control room: the couples funnel, what each stage did, what's waiting for me, spend against the budget, and the safety numbers that must stay at zero." |
| 4:35–4:50 | `python -m pytest -q` → 177 passed | "177 tests, one for each rule. About ₹400 a month in AI, three to four founder hours a week." |

## If something goes wrong on camera
- OpenAI is slow or fails: the listeners fall back to safe templates with a warning. Say so; it's a real failure path.
- A wait is too long: cut it in editing and put "(sped up)" on screen.
- Start over: stop the app, `mv data/soultied.db data/soultied-take2.db`, then redo "Before you record".
