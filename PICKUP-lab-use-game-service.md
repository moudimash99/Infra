# Taste Match's "Find yours" on the shared game service

Branch `claude/lab-use-game-service`, from `claude/taste-page-honest`. Not merged, not deployed; the service itself runs nowhere yet.

**The switch** is `BGG_API` (the service's address, `http://<host>:8790/xmlapi2/`; a commented line in `k8s/tools/lab.yaml`).
Unset, visitors are handled as before: one worker, the token, BoardGameGeek itself. Code: `lab/app/sources/visitors.py`.
Set, no token is needed, each visitor waits for BoardGameGeek on their own, and only who has their ratings queues for the matching.
The page then says that BoardGameGeek is still preparing the list, how long that can take, and that the comparison starts by itself.

Two visitors one second apart, against a stand-in for BoardGameGeek (bgg-core `tests/standin.py`), matching replaced by a 5 s sleep,
29 December 2026. Seconds from entering the name to the result, first visitor / second visitor:

| BoardGameGeek | Before | With `BGG_API` |
|---|---|---|
| first list takes 45 s, second is ready | 95 / 99 | 60 / 12 |
| refuses (429) | "busy" after 218 / 433 (run at 20 times the speed) | "isn't answering right now" after 3 / 2 |
| down (503) | same code as refusing, not run | the same, 3 / 2 |
| our service itself is down | - | "our connection isn't working" after 2 / 2 |

20 new visitors in the same second, each list taking 20 s, a 1 s matching: first result after 151 s, middle 176, last 213, none failed.
That is the pace of one call per 2.5 s: 80 calls, 2 lists per visitor and one more look at each.

The first visitor gains too: BoardGameGeek wants games and expansions asked for separately, and both are now prepared at the same time.

**Check.** From `lab/`: `PYTHONPATH=. python -m pytest -q`. New tests at the end of `tests/test_visitors.py`; 6 of the 7 fail on the old code,
the seventh holds the behaviour without the setting.
**Unproven.** The real BoardGameGeek, the real matching (its time and memory on the Acer), the page in a real browser.
**Next.** Try one list per visitor instead of two, which would halve the wait when many come at once: as far as I remember, BoardGameGeek
answers a question without `subtype` with games and expansions together, and the lab mixes both anyway. Needs one real call to check.
**Open.** Box art (`sources/bgf.py`) comes from api.geekdo.com, which the service does not cover. At most 20 visitors wait at once, as before,
now counting who waits for BoardGameGeek.
