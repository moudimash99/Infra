# The game service's place in the cluster

Branch `claude/game-service-on-cluster`, from `claude/lab-use-game-service` (which has main of 29 December in it). Nothing applied.
`k8s/apps/game-service/game-service.yaml`, its entry in `services.yaml`, the menu made from it, and a commented `BGG_API` line in the
manifests of BoardXplorer, BoardGameFinder (the 04:30 run), Taste Match (the llm job and the shell) and the lab.

**Before it reaches main** (Flux applies it within 10 minutes): build the image from bgg-core's `Dockerfile` (branch
`claude/one-game-service`), load it on the Acer, set its tag, and make the folder (the two commands are at the top of the file).
Otherwise the pod cannot start and Prometheus mails about it; nothing else would notice, since every `BGG_API` line is commented out.

**Turning an app on** is its `BGG_API` line, and an image whose code knows it: older images ignore it silently. Taste Match's image
needs the new bgg-core inside.

**Acer, not server** (looked at on 29 December, 10:31): all four apps run there, so no call crosses the Wi-Fi, and the service can only
be missed when they are off too. Room: the Acer has 5,432 of 6,485 MB booked and 3,558 in use, the server 5,964 booked (78%) and
4,813 in use (63%). The service books 64 MB.

**Memory**, the real process on the PC (Windows, Python 3.13) with the 2,484 real games Taste Match has stored, behind a stand-in:
28 MB empty, 56 at most while 9 people load 300 games each, 62 with 125 questions at once, 126 with five questions for 1,000 games in
the same second. Hence 64 MB booked, 256 MB limit. The database was 40 MB.

**Probes.** Slow is not broken: a busy service gets a minute before the apps lose it and five before a restart, a first start five minutes.

**When the service does not run and `BGG_API` is set** (measured with nobody at the address):

| App | What people get | Today, when BoardGameGeek is down |
|---|---|---|
| BoardXplorer | "BoardGameGeek is not answering right now" after 2 s; shelves searched in the last 12 hours still work (read in the code) | 65 s, then an error page |
| Lab | "Our connection to BoardGameGeek isn't working right now" after 2 s | "busy" after 3 minutes (read in the code) |
| BoardGameFinder, nightly | the owned games of the last good night, old ranks; the run goes on after some minutes of trying | the same |
| Taste Match's jobs | stop with an error after 2.5 minutes of trying, nothing changed in the database | the same |

So nobody is worse off than on a night when BoardGameGeek is down. What is new: the four now depend on one program. It is one pod, restarted by
the cluster when `/status` fails, and it holds nothing that cannot be fetched again; the way back is the `BGG_API` line.

**Check.** `python scripts/status.py`: no mistakes in the catalog; it says FAIL for game-service until it runs, which is right.
**Not tried.** The image (Docker is not running on the PC), the manifest in the cluster, the memory on Linux, the real BoardGameGeek.
