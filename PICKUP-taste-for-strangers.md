# Taste Match's visitor page for strangers (`claude/taste-for-strangers`)

From `claude/hunt-lab`. Not merged, not deployed. The measuring half is the branch of the same name in bg-taste-match; either can go first.

- Says how sure it is: under 45 games the hosts have scored (30 with an older `score.py`), "Too few ratings to say", with how
  many it takes and which games to rate; above that, how usual "nobody yet" is. The numbers come from `score.CHANCES`.
- A wrong name, no ratings and "failed" are three different pages; a pasted profile address works; limits say when they end.
- `/u/{name}/share` makes a link that says only what is ticked, signed, nothing stored (`sources/share.py`; its key is in lab.db, so a
  new lab.db makes old links 404). "Read my ratings again" and "Delete it now" under each result.

Unproven: real BoardGameGeek answers, the open address itself. The limit of 60 new names an hour is unchanged (`PER_HOUR`).
