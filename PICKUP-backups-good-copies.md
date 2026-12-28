# Pickup: keep the last 7 good backups, not the last 7 folders

**Merging this to main deploys it by itself: Flux applies `k8s/apps/backups/backups.yaml`. There is no separate step.**

- **What:** the nightly backup kept the 7 newest folders, whatever was in them, so a week of empty or broken nights
  deleted every good one. Now each copy is read back (databases: integrity_check and at least one table; archives: read
  to the end, not empty), compared with the last good night (under half the size, or gone = not good), and only a night
  where all of it passed gets a `good.json`. Nothing is deleted until 7 good nights exist. After that the 7 newest good
  ones and the 7 newest others stay.
- **When a night isn't good:** the job fails and its log names the copy; the BackupsMissed alert follows after 26 h.
- **State:** done on this branch, tested only on made-up folders. Not run on the real machines.
- **How to check:** `python -m pytest scripts/tests/test_backups.py` (about a minute). After the merge, by hand:
  `kubectl -n apps create job --from=cronjob/backup-server backup-check`, then its log; then the same for backup-acer.
- **Expect:** nights from before the merge have no mark, so nothing is deleted for the first 7 good nights: up to twice
  the disk space for that week, about 3 GB more on the server going by the sizes in `services.yaml` (more if nights keep failing before then). Check free space on both machines first.
- **Something shrank, was retired or is empty on purpose:** `touch accept-change` in that place's folder
  (e.g. `/srv/backups/nightly/server/accept-change`); the next good night uses it up.
- **Next step:** look at how long the first real run takes. Reading every copy back is extra work, mostly over the
  network for the Acer, and a run is stopped after an hour.
