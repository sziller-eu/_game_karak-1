# Proving Grounds

Play or generate single fights on the **real game engine**. Open it from the navigation
bar of any Karak page, or at `/phase9`. A single-user developer tool: it answers only on
the server machine and is not offered at all on a central host.

**Manual** – pick heroes, gear, HP, monster, who stands nearby; type the dice (or press
random); switch skills and scrolls; answer the curse, poison, fountain and loot choices.
*All 36 rolls* plays your setup once for every roll. *Copy scenario* gives the fight as
JSON, which *Load scenario* replays exactly.

**Automated** – thousands of random fights (seeded, so repeatable), optionally pinned to a
hero, monster or Arena opponent. Click any row to step through it.

## The rules column

`rules.py` states the fight rules a second time, independently of the engine, and compares
each fight with them. A ✗ means the two disagree: look at the fight, then fix whichever
is wrong.

## Files

| file | what it does |
|---|---|
| `arena.py` | builds a `DungeonGraph` from a scenario and replays its steps |
| `rules.py` | the expected rules |
| `generate.py` | random fights, the 36-roll sweep |
| `../routers/router_phase9_provinggrounds.py` | the API, under `/api/provinggrounds` |
| `../templates/phase9_provinggrounds.html`, `../static/{js,css}/phase9_provinggrounds.*` | the page |

It builds its own throw-away games: a running game is never read or changed.
