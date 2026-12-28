# Pickup: keep the last 7 good backups, not the last 7 folders

**Merging this to main deploys it by itself: Flux applies `k8s/apps/backups/backups.yaml`. There is no separate step.**

- **What:** each night's copies are read back and compared with the last good night. Only a night where all of it passed
  gets a `good.json`. The 7 newest good nights stay, plus at most 14 others (7 or fewer once there are 7 good ones).
- **State:** done on this branch. **Nothing ran on the real machines:** only tests and simulations on made-up folders, not
  over NFS, not timed. `python -m pytest scripts/tests/test_backups.py` takes about 15 seconds.
- **Before merging, on the server:** `df -h /srv/backups` and `du -sh /srv/backups/nightly/*/* /srv/backups/server-only/*`.
  6 GB free is enough for the worst case (13 more nights of about 450 MB, sizes from `services.yaml`). With less it still
  works, down to about 1 GB: the oldest unmarked nights then go first. Look at the oldest night in each folder too: it
  must be complete, because new nights are compared with it until one is good. On the Acer: `df -h /var/backups` (1 GB).
- **After merging, by hand:** `kubectl -n apps create job --from=cronjob/backup-server backup-check`, read its log, then
  the same for backup-acer. Not between 02:40 and 04:20 Paris time: two runs at once can still mark a half-written night.
  Compare how long they take with the one-hour limit (both tries together).
- **When a night isn't good:** the job fails, its log names the copy, and the BackupsMissed alert follows after 26 h.
- **Something shrank, was retired or is empty on purpose:** `touch accept-change` in that place's folder, after the change
  (e.g. `/srv/backups/nightly/server/accept-change`); the next good night uses it up.
- **To make a good night anew:** delete its `good.json`, then run the job; otherwise a second run leaves it as it is.
- **Known and left:** backup-server is skipped on 2027-03-28 (02:40 doesn't exist that night), so one false alert.
- **Next step:** the check of the server's disk above, then the merge.
