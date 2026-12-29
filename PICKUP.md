# The lab: honest matches, visitors through our game service, and how fresh the deals are

`claude/ready-to-merge` = `claude/taste-page-honest` + `claude/lab-use-game-service` + `claude/deals-page-fresh` + `claude/hunt-lab`. Not
merged, nothing applied. It replaces them; their longer notes and measurements are in the history (fca4a26, 4146eb4).
`claude/game-service-on-cluster` is NOT in it: Flux would start a pod whose image does not exist. It merges on top without conflicts; every `BGG_API`
line there is commented out.

- **Pages** (`lab/app/sources/taste.py`, `lab/app/templates/tastematch/`): a match shows its range and says "too few shared games to tell"; only hosts
  with 30 or more shared games are ranked; a ranking by channel; the games worth rating next. With an older `score.py` the pages stay as they were, so
  this can go before or after bg-taste-match's branch.
- **Visitors** (`lab/app/sources/visitors.py`): with `BGG_API` (a commented line in `k8s/tools/lab.yaml`) each visitor waits for BoardGameGeek on
  their own and the page says what it is waiting for. Unset, as before.
- **Deals page** (`lab/app/sources/bgf.py`): says how good BoardGameFinder's last run was and when each ad was last seen, from its
  `data/Output/run_status.json`. Without that file (today's BoardGameFinder) nothing changes, so it can go first. Tried with the files that
  BoardGameFinder's combined code writes in a normal, a cut off and resumed, and two failed nights. **Found that way, fixed here:** a night killed after
  it had read the pages and before it ranked the deals looked like a normal day above an earlier night's deals; the page now says so.
- **Bugs a second reader found in all pages of the lab**, one commit each: kills for memory counted on the day they happened, new listings stay new
  until the next night, ads marked to be ignored left out of a game's page, unread alarms no longer "0 alarms", a silent Prometheus no longer holds a
  page for minutes. No new setting. The homelab pages ask Prometheus three new questions.

**Check.** From `lab/`: `PYTHONPATH=. python -m pytest -q` (118 tests).
**Unproven.** The real BoardGameGeek, the real matching on the Acer, the page in a real browser.
**Next.** One list per visitor instead of two would halve the wait when many come at once; needs one real call to check.
**Open.** Box art (`sources/bgf.py`) comes from api.geekdo.com, which the service does not cover.
