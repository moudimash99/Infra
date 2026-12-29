# Pick up: the deals page says how fresh it is

**What this is.** `claude/deals-page-fresh` = `claude/lab-use-game-service` + the deals page showing BoardGameFinder's
`Output/run_status.json` (branch `claude/steady-runs` there) and, on each deal, when its ad was last seen. Not merged, not
deployed.

**What shows.** A line at the top of the deals page (a yellow box after a bad or failed run), "seen N days ago" on deals,
"May be gone" past one full round, and a "How fresh the deals are" card on Status. With no run status, a half written one, or
one older than 30 hours, the pages are as before.

**When deploying.** It can go live before `claude/steady-runs`: without the file nothing changes. It contains
`claude/lab-use-game-service`, so that branch's notes apply.

**Check.** From `lab/`: `PYTHONPATH=. python -m pytest -q tests/test_deals.py`
