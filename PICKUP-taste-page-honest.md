# Taste Match pages: only claim a match the data supports
What: the site (`lab/app/sources/taste.py`, templates in `lab/app/templates/tastematch/`) shows what bg-taste-match's
newer `score.py` says about each match: its range, its words ("too few shared games to tell"), a ranking by channel,
and the games worth rating next (`rate_next.py`). Only hosts with enough shared games (`score.ENOUGH`, 30) are ranked.
Home says "Nobody yet" when no host or channel is a sure match.

State: working. With an older `score.py` or no `rate_next.py` the pages show what they did before: hosts ranked from
5 shared games, words by the number. So this can merge before or after the bg-taste-match branches. Visitor results
already saved (kept a day) are read the old way too.

Seen by everyone on a phone, whatever the data: a host's name keeps its place in lists; the "+3 team" count stays on
wide screens and on the host's games list.

Check: from `lab/`, `PYTHONPATH=. python -m pytest -q`. By eye: run `site_bgt.app` with BGT_DIR set to a folder that
holds `score.py`, `rate_next.py`, `config.py`, `db.py` and `bgtaste.db`.

Next: merge bg-taste-match `claude/match-confidence`, then `claude/rate-next-list` (they conflict in `build_results.py`
and `results_template.html`: keep both sides), then send the code to the Acer with its `deploy/push_code.sh`.
