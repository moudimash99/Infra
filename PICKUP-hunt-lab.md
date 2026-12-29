# Pick up: bugs found in the lab's pages

**What this is.** `claude/hunt-lab` = `claude/ready-to-merge` + one commit per bug found on 2026-12-29 in `lab/`. Each
commit message says what the page showed and why. Not merged, not deployed.

**When deploying.** Only the lab's image changes: no new setting, no new data, nothing to do by hand. The homelab pages ask
Prometheus three new questions (when a container was last killed for memory, which pods have no room, why a container waits);
all three were tried on the live Prometheus.

**What looks different.** Fewer kills for memory in "the last 24 hours" (old ones are gone from the list), more new listings
in the afternoon, fewer copies on a game's page (ads marked to be ignored are left out, as in the lists), a smaller picture on
a deal's card on phones up to 400 px wide.

**Check.** From `lab/`: `PYTHONPATH=. python -m pytest -q tests`
