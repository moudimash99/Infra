# Pick up: the deals page says what was checked

**What this is.** deals.machaka.net shows, per deal, whether the LLM checked the ad and how old the ad is, and the
scorecard's line ("Last 30 days: ..."). Best deals are ordered: still for sale, then newest, then biggest saving.

**State.** Branch `claude/deals-page-checks`, not merged. Tests pass; seen at phone size on made-up data only.
Merging to main deploys it. It can go before or after BoardGameFinder's `claude/honest-deal-checks`: with today's
files the page shows no check and no scorecard line, and only the order and the ad's age change.

**Where it comes from** (`lab/app/sources/bgf.py`)

- The check: the last column, `Check`, of `deals.csv` and `scored.csv`. The words and their meaning are in `CHECKS`.
- The scorecard line: read out of `Output/deals.html`, the only file that holds it. If its wording changes there
  ("Last N days: "), the line disappears here. A small text file written by BoardGameFinder would be sturdier.
- An ad the check refused shows no saving and moves to "Everything else that's new".

**Check it.** From `lab/`: `PYTHONPATH=. python -m pytest -q tests/test_deals.py`

**Next step.** After BoardGameFinder's branch has run one night, open the page on a phone and compare it with the email.
