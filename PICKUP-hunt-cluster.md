# Pickup: timed jobs, backups and restarts, looked at on 2026-12-29

**Merging deploys both changes by itself (Flux, `k8s/monitoring`); node-exporter and Prometheus restart once.** Nothing ran
on the machines: YAML rendered with `kubectl kustomize`, the counting script run on a made-up folder, the changed Taste
Match query read against the live numbers. Not run: `promtool check rules` (README, "Alerts"; do it before merging).
Merges without conflict with `claude/ready-to-merge`, `claude/game-service-on-cluster` and `claude/backups-good-copies`.

- The alarm "downloads haven't completed a pass" stays quiet while Taste Match's download job is paused.
- New alarm `NodeFilesystemDamaged`. It will fire for the Acer right after the merge: one email, listed until the repair.

## By hand, in this order
1. **Merge `claude/backups-good-copies` first.** Its restore steps are the right ones; those on main leave the old `-wal`
   file in place, and SQLite then plays the old changes over the restored file (tried on a small copy: the restore was
   undone without any error). Free Motion's hub has such a file of 21 MB. Its size estimate is too low: an Acer night now
   takes about 1.2 GB, not 380 MB, so up to 14 extra nights are about 16 GB. The server has 80 GB free (84% used).
2. **Repair the Acer's disk, with a screen and keyboard at the laptop.** Do not restart it from afar: the check at the last
   restart (2026-11-20) stopped and waited for a manual `fsck`, and until that is done nothing on the Acer runs. Look at that
   morning's `backup-acer` log first. The count goes back to 0 after the repair.
3. After it: check that Frigate deletes old recordings again (it stopped on 2026-12-05; 39 days are there, 14 are wanted).
4. `/var/ssd-rescue` on the Acer (a 128 GB image from 2026-11-20, "delete after a week") is still there.
   The Acer's disk loses about 3.7 GB a day. At 85% used (147 GB free, about mid-February) k3s deletes images that no
   running pod uses, and the jobs with `imagePullPolicy: Never` (BoardGameFinder, the cat jobs, Taste Match) can't start then.
