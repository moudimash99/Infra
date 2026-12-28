# Infra

Everything that runs at home. "The server" below is the old laptop, 192.168.1.116 (Ubuntu, 8 threads,
7.6 GB): control plane, Traefik, Docker. The Acer laptop, 192.168.1.93, is the worker. The server keeps
a clone of this repo in `~/Infra`; Docker runs from there.

```
internet ─ Cloudflare (DNS, Access login) ─ tunnel ─ cloudflared ─ nginx ─┬─ Docker containers (proxy_net)
                                                                          └─ k3s Traefik :80 ─ pods, by host name
```

- **Docker** (`docker-compose.yml`, `nginx/`): cloudflared, nginx, cAdvisor, node-exporter. The Free
  Motion hub ran in Docker too (`~/freemotion-hub`) until it moved to k3s on 2026-11-10; its stopped
  container `freemotion` and volume stay for going back. Never start it while the pod runs.
- **Kubernetes** (`k8s/`): k3s, two nodes: `moudimash99` (the server) and `acer-laptop` (worker). The
  desktop (WSL2) joins later.
- `Prometheus/`: the old setup for an EC2 machine, not used.
- **`services.yaml`**: the catalog of everything that runs, one entry per service (where, code, data, deploy,
  checks, drift). `scripts/status.py` checks it against what runs; `scripts/menu.py` makes the home page's menu
  from it; `scripts/readmes.py` writes each repo's "Where it runs" README section from it (run it after changing
  an entry, then commit and push each repo it touched). `scripts/kuma.js` adds Uptime Kuma checks.
- **One branch everywhere:** each repo is on main (master for BoardXplorer and BoardGameFinder), the same commit on
  the PC, GitHub and the server's clones. Private repos can't be pulled on the server (no GitHub login there): push
  from the PC to the clone's `refs/remotes/origin/<branch>` over SSH, then `git merge --ff-only` there.

## Network

**The router** has been a Bouygues Bbox Wi-Fi 6E (https://mabbox.bytel.fr, 192.168.1.254) since about 2026-11-16,
when it replaced the Free box. The swap cut the Acer off for three days. Its DHCP pool is .1–.200. Fixed addresses
(Réglages avancés → DHCP IPv4 → Attribution d'adresse IP statique, set 2026-11-20): the server .116 (`8c:c6:81:c8:a0:5f`),
the Acer .93 (`3c:95:09:a0:1e:b5`), the PC .26 (`d4:5d:64:f1:e7:61`). After any router or DNS change, restart CoreDNS
(`kubectl -n kube-system rollout restart deploy/coredns`). It keeps the upstream DNS it started with, so until then pods
can't resolve outside names: alert mail, Cloudflare login checks and the drivers' API calls all fail.

The server runs on Wi-Fi (`wlo1`, 192.168.1.116, fixed on the router). The Ethernet cable (`eno2`,
192.168.1.135) is bad since 2026-10-27 and waits to be replaced. k3s has `--node-ip 192.168.1.116`, so
its database, its API and Traefik's outside address all follow that address. To change it: stop k3s,
change the flag in `k3s.service`, run `k3s server --cluster-reset` with the same flags, start k3s.
Since 2026-11-24 `/etc/rancher/k3s/config.yaml` on the server adds only memory-pressure eviction (`kubelet-arg`:
soft below 500 MiB free for 30 s, hard below 200 MiB; lower than the Acer's, see "Memory on the Acer": its 7-day low
was 724 MiB free). Restarting k3s there keeps the pods running but takes the API and Flux away for ~20 s. No memory is
reserved for the system on the server, and pods book ~60% of it, so its bookings were left as they were. With
eviction on, the first to go there are homelab-normal pods over their booking (llm-gateway, uptime-kuma).

Nothing uses `.135` any more: Uptime Kuma moved on 2026-11-23, Beszel on 2026-12-04, and Portainer was retired on
2026-12-05, so the forwarder `k8s/cluster/old-address.yaml` was deleted (Infra#15).

## The Acer worker

`acer-laptop`, Aspire VX5-591G (Ubuntu 24.04, i5-7300HQ, 4 threads, 7.6 GB), joined on 2026-11-02 as a
k3s agent. It runs on Wi-Fi (`wlp2s0`, MAC `3c:95:09:a0:1e:b5`); Ethernet (`enp3s0`, MAC
`fc:45:96:e7:c8:23`) is not plugged in.

- **Disks:** everything is on the 1 TB hard drive (SMR, `sdb`), and `/` uses all of it (914 GB): k3s data in
  `/srv/k3s`, app data in `/srv/apps/<app>`, Frigate's recordings in `/var/lib/frigate/media`.
  - **Until 2026-11-19, `/srv` was the 128 GB SSD** (`sda`, UUID `6d0b8651-…`). At the 2026-11-19 reboot its SATA link
    kept dropping ("SATA link down", then detached), even though its SMART is clean. That points to the connector or
    caddy, not the flash. Its fstab line is commented out (backup in `/etc/fstab.bak-2026-11-19`).
  - On 2026-11-20 the SSD read fine after a cold start. A full image was taken (`/var/ssd-rescue/sda.img`, 128 GB),
    its journal was replayed on the image, and `/srv/apps` and `/srv/k3s` were restored from it onto the hard drive.
    Nothing was lost.
  - Kept for now: the image, a plain copy at `/var/ssd-rescue/apps` (made without the journal), and the empty k3s
    folder k3s made on 2026-11-19 (`/srv/k3s.fresh-2026-11-20`). Delete them once everything has run well for a week.
  - Left in place: `/root/ssd-rescue.sh` and its service (disabled), and `libata.force=1:noncq,1:nolpm` in GRUB, which
    only touches the SSD's port.
  - The system disk's own check on 2026-11-20 needed a manual `fsck` (one damaged inode, nothing lost; SMART clean,
    0 reallocated sectors).
- **k3s-killall.sh misses containers here:** after it ran, the pods that had been running stayed up as orphans and
  held their host ports. node-exporter then crash-looped with ":9110 address already in use". After a killall, check
  `ps -eo pid,lstart,args | grep containerd-shim` and stop shims older than the agent's start.
- **k3s:** `/etc/rancher/k3s/config.yaml` sets the data folder, the label `role=worker`, the taint
  `dedicated=worker:NoSchedule`, the reserved memory (768Mi system, 256Mi k3s) and, since 2026-11-24, the memory
  eviction thresholds (see "Memory on the Acer"). A change there needs `sudo systemctl restart k3s-agent`; pods keep
  running through it. Only pods with that toleration run there, plus DaemonSets that
  tolerate everything. The join address and token are in `/etc/systemd/system/k3s-agent.service.env`.
- **Firewall (ufw):** SSH from anywhere; from 192.168.1.0/24: 10250/tcp (kubelet), 8472/udp (flannel),
  9110/tcp (node-exporter), 45876/tcp (Beszel), 5000/tcp, 8554/tcp and 8555 tcp+udp (Frigate); everything
  from 10.42.0.0/16 and 10.43.0.0/16.
- **Laptop settings:** sleep masked, lid ignored, Wi-Fi power saving off. Swap since 2026-11-21: zswap (zstd, zsmalloc,
  at most 25% of RAM, no writeback shrinker; `zswap-setup.service`) in front of a 6 GB `/swapfile` on the hard disk
  (the SSD is the one that failed), and the kubelet drop-in `/srv/k3s/agent/etc/kubelet.conf.d/50-swap.conf`
  (`memorySwap.swapBehavior: LimitedSwap`)
  (`wifi-powersave-off.service`), screen off (`screen-off.service`).
- **GPUs:** the Intel HD 630 is Frigate's (VA-API decoding, OpenVINO detection) and the only display device in
  `/dev/dri`. The GeForce GTX 1050 (4 GB) is for CUDA only. `nouveau` is blacklisted (2026-11-02), and since
  2026-11-10 NVIDIA's own driver 580 runs without its display modules: `/etc/modprobe.d/nvidia-compute-only.conf`
  blocks `nvidia_drm` and `nvidia_modeset`, so only `nvidia` and `nvidia_uvm` load. Otherwise a second `renderD`
  device appears and the numbering can swap at boot, taking Frigate's GPU. Installed with
  `ubuntu-drivers install --gpgpu nvidia:580` (Ubuntu's signed modules, so Secure Boot stays on;
  `linux-modules-nvidia-580-<kernel>` must exist for each kernel) plus nvidia-container-toolkit, which k3s picked up
  as the `nvidia` runtime. A pod gets the GPU with `runtimeClassName: nvidia` and env `NVIDIA_VISIBLE_DEVICES=all`.
  No device plugin, so Kubernetes doesn't count the GPU: the GPU jobs take turns through a lock file
  (`/srv/apps/gpu-lock`). Not 470, Ubuntu's "recommended": it stops at CUDA 11.4, and Whisper and PyTorch need CUDA 12.
- **Restarts:** on 2026-11-02 a reboot stuck in the BIOS until it was fixed by hand. After that fix, a
  restart with nobody there took 49 s, and the three apps were back within a minute.

## nginx

`nginx/conf.d/site.conf`. A name moved into the cluster has `proxy_pass http://192.168.1.116:80`
(Traefik). The `*.machaka.net` catch-all also goes to Traefik, so a new app in the cluster needs only
its Ingress and a DNS record. After a change: `docker exec nginx nginx -s reload`.

## Kubernetes (`k8s/`)

The kubeconfig context on the PC is `homelab`.

**GitOps since 2026-11-23 (Flux, `k8s/flux/`):** Flux applies `k8s/cluster`, `k8s/tools`, `k8s/monitoring` and
`k8s/apps` from `main` on GitHub (fetched every 5 minutes, applied every 10). So a change is a commit pushed to `main`:
- **An apply that isn't pushed gets undone** at the next run. Pushing first and then applying by hand (for an
  immediate effect) is fine: Flux then finds nothing to change.
- **prune is off:** Flux never deletes. To remove something, delete it by hand and then commit the removal.
- **Not touched by Flux** (annotation `kustomize.toolkit.fluxcd.io/reconcile: disabled`): `fm-controller`,
  `fm-browser-acer`, `fm-browser-server` and `freemotion-hub`. A change to them restarts them, so they are applied by hand between rounds
  (`burn.mjs off`, wait for "FM: DONE", apply, `burn.mjs on`); the dashboard deploys through `deploy.mjs`.
- **Fields other tools set stay** (server-side apply): the replicas the wakers set, the restart time of the
  unmatched-restart CronJob. On the first Flux apply some Deployments restarted once, because Flux took over an old
  `kubectl rollout restart` timestamp; a `rollout restart` today may likewise be followed by one more restart.
- **Status:** `kubectl -n flux-system get gitrepository,kustomization` (all Ready, with the commit applied).
  To apply now rather than in up to 10 minutes:
  `kubectl -n flux-system annotate --overwrite gitrepository/infra reconcile.fluxcd.io/requestedAt="$(date +%s)"`.
- **Flux itself** (`k8s/flux/gotk-components.yaml`, `sync.yaml`) is applied by hand:
  `kubectl apply --server-side -f k8s/flux/gotk-components.yaml`, then `kubectl apply -f k8s/flux/sync.yaml`.

By hand (the folders, as Flux applies them):

```
kubectl apply -f k8s/cluster/
kubectl apply -R -f k8s/apps/
kubectl apply -f k8s/tools/
```

Leave `k8s/monitoring/` to Flux: a hand apply of it conflicts with Flux over the Prometheus config volume (seen
2026-11-26). Push, then ask Flux to apply now (above).

What is off on purpose (Taste Match, BoardGameFinder's monthly review) is off in its manifest too.

`k8s/cluster/traefik-config.yaml` makes Traefik keep the X-Forwarded-For / X-Real-IP /
X-Forwarded-Proto that nginx sets; without it every visitor looks like 10.42.0.1 to the apps.

### Apps (namespace `apps`)

| App | Host | Runs on | Data (hostPath) |
|---|---|---|---|
| cat-weight | cat.machaka.net | Acer | `/srv/apps/cat-weight` |
| boardxplorer | boardxplorer.machaka.net | Acer | `/srv/apps/boardxplorer` |
| unmatched | unmatched.machaka.net | Acer | `/srv/apps/unmatched` |
| couch-games | couch.machaka.net (no Cloudflare login on purpose: the site asks for its own password) | server | `/srv/apps/couch-games` |
| website | machaka.net, mohammad.machaka.net | server | `~/Personal-Website/tracking-data` |
| frigate | http://192.168.1.93:5000 (home network only) | Acer | `/srv/apps/frigate/config`, `/var/lib/frigate/media` |
| freemotion-hub | freemotion.machaka.net; agents on port 8791 of the server (hostPort, over Tailscale) | server | `/srv/apps/freemotion-hub` |
| spirit-island | spirit.machaka.net (public, no login) | server | none: a static page in ConfigMap `spirit-island-site`, published by `deploy.sh` in the planner project on another laptop (see the manifest) |

The Free Motion hub (dashboard) moved from Docker on 2026-11-10. Its image is always `freemotion-hub:live`, built and
loaded only by fm-orchestrator's `freemotion-hub/test/deploy.mjs` after its tests; applying the manifest never changes the
code. Going back to an earlier build, or to Docker, is at the top of `k8s/apps/freemotion-hub/freemotion-hub.yaml`.

**Free Motion itself** (moved from the PC on 2026-11-11, plan on moudimash99/fm-orchestrator#1). The PC's copies are
disabled and blocked by `%USERPROFILE%\.fm-moved.json`: never run both (two writers of the never-apply-twice ledger).
- `fm-controller` (server): every script and every driver CLI in one container, run by fm-orchestrator's
  `scheduled.mjs daemon` (Task Scheduler's stand-in). One container keeps the code's process-id locks working. Code:
  the fm-* repos checked out in `/srv/apps/freemotion/ws` (pushed there from the PC into bare repos in
  `/srv/apps/freemotion/git` until the server can reach GitHub). Data: `/srv/apps/freemotion/fm-data`. Drivers' logins
  and transcripts: `/srv/apps/freemotion/home`. Limit 4 GiB.
- `fm-browser-acer` (Acer, priority batch-high): one pod per lane, Camoufox behind `@playwright/mcp` on :8931, only the
  controller may connect. fm-data reaches them by NFS at the controller's own path (`/fm/fm-data`), so file names and
  uploads mean the same file on both sides. The server exports it to the Acer only (`/etc/exports`). Each pod's
  browser profile stays on its node, `/srv/apps/freemotion-browser/<pod>`.
- `fm-browser-server` (server, since 2026-12-08): one more browser pod, the third lane, in the same manifest.
- The PC worker (`fm-agent/pc-worker`, Windows boot task "Free Motion PC worker"): one more lane, on the PC, used when
  fm-data's `config/pc-worker` says on.
- `fm-webllm` (Acer): the ChatGPT and Gemini websites behind `fm-llm/lib/web-llm-serve.py` on :8933, for the
  controller's writers and bg-taste-match's night rating. **On demand since 2026-11-20:** callers use
  `http://fm-webllm:8933`, which is `fm-webllm-waker`, a 20 MB gatekeeper that starts the helper when a call or a
  `/health` comes in, holds the call until it answers (up to 5 min, else 503 = busy) and stops it after 30 min without
  calls, so its 1 GiB is free the rest of the time. Its log shows each start and stop.
- The image (`images/fm`, both roles): Node 24, Python 3.13 with RenderCV 2.8 and Camoufox (browser 152.0.4-beta.31,
  the one its disguise names), Chromium, claude, codex, copilot, agy, gh. Built on the server, about 9 GB; loaded into
  each node with `docker save fm:<tag> | ssh <node> sudo k3s ctr images import -` until the registry is in use.
- The registry (`k8s/cluster/registry.yaml`) runs but the nodes don't use it yet: each needs `registries.yaml` and a
  restart of k3s (server) or k3s-agent (Acer). Wiring them, and moving the lab first, is the runbook in
  `docs/registry.md` (Infra#16): `scripts/registry_nodes.py` per node, then "build, push, commit the tag".

Scheduled jobs (CronJobs, no web page), moved from the Windows PC on 2026-11-10. The PC stays as a backup: its copies
of the code and data stopped updating that day.

| Job | Schedule | Runs on | Data (hostPath) |
|---|---|---|---|
| boardgamefinder-fetch | from 10:00 to 04:00 Paris, one Okkazeo page at a time | Acer | `/srv/apps/boardgamefinder/{data,Log}` |
| boardgamefinder | daily 04:30 Paris: reads the saved pages, prices, emails the deals | Acer | the same |
| boardgamefinder-monthly-review | 06:30 Paris on the 1st to 10th, **suspended** (not live yet) | Acer | the same |
| cat-flash | 00:20 and 19:20 Paris, ~4 min, CPU | Acer | `/srv/apps/cat-monitor/flash`; reads `/var/lib/frigate/media/recordings` |
| cat-mail (namespace `tools`) | daily 07:30 Paris: emails yesterday's eating estimate and the flash of the day | Acer | `/srv/apps/cat-monitor/{eating,flash}`; reads the recordings |
| cat-feeding (namespace `tools`) | daily 22:02 Paris: emails the day's visits to the bowls, on video | Acer | `/srv/apps/cat-monitor/eating`; reads the recordings |
| bg-taste-match-fetch / -gpu / -speakers / -llm | every 2 h / hourly / hourly / hourly 20:45-08:45; **all four paused since 2026-12-08** (the Acer was short of memory) | Acer | `/srv/apps/bg-taste-match` (code + data), audio in `/var/lib/bg-taste-match/audio` (1 TB disk) |
| email-remove (the Gmail archiver) | every 3 min (moved from the PC on 2026-11-20) | Acer | `/srv/apps/email-remove` (code + private data); Secret `email-remove` |
| mail-open-review | only from the button on lab.machaka.net/mail-review; its CronJob is suspended on purpose | Acer | `/srv/apps/email-remove` |
| unmatched-restart | Mondays 08:00 UTC: restarts the Unmatched site for the week's win rates | server | none |
| backup-server / backup-acer | daily 02:40 / 03:20 Paris, see "Backups" | server / Acer | `/srv/backups/nightly` on the server, `/var/backups/nightly` on the Acer |

**Memory on the Acer** (6.3 GiB of bookings for pods since 2026-11-24, was 6.6: the hard eviction threshold comes
out of it): two separate questions.
- *Placing pods* uses bookings (memory requests), not real use; the bookings were full long before the memory. Ranks
  (`k8s/cluster/priority.yaml`) decide who gives way: cat-flash and BoardGameFinder (`batch-make-room`) may stop lower
  pods to start, in practice the mail classifier (`steps-aside`) and the bg-taste-match shell; they come back by
  themselves, and the archiver asks again about the emails it could not classify. No *job* can push out Free Motion
  (`batch-high`); Frigate, the sites and monitoring (homelab ranks) rank above everything.
- *Running* uses real memory, which only the limits cap per pod. With Free Motion idle, the busiest normal hour used
  ~4.7 GB; with Free Motion applying (2026-11-12/13) the pods reached ~6.0 GiB, and at full speed with its website
  writer in use they reach the 6.6 GiB cap.
- **Memory-pressure eviction, since 2026-11-24** (`kubelet-arg` in the Acer's `/etc/rancher/k3s/config.yaml`; backup
  of the old file next to it): when less than 700 MiB is really free for 30 s, or less than 300 MiB at once, the
  kubelet pushes pods out before the kernel has to kill anything. Order: pods using more than they book first, among
  them the lowest rank first, then whoever is furthest over its booking. In practice the bg-taste-match downloads and
  shell, then Whisper, then the classifier, then cat-flash; Free Motion's pods late; Frigate, the sites and monitoring
  book what they use and stay. Pushed-out pods come back by themselves (services restart, jobs run at their next slot).
  It reacts in ~10 s and only watches the whole Acer: a very fast spike, or a pod past its own limit, still meets the
  kernel's OOM kill (whole containers, `memory.oom.group=1`, by size plus a small booking: `oom_score_adj` = 1000 -
  1000 x request / 7809 Mi). In the 7 days before, free memory never went below 1,648 MiB.
- **Bookings follow that** (2026-11-24, from 7 days of Prometheus): pods that must stay book their normal use (lab
  384Mi, Frigate 1.5Gi, the browsers 1152Mi, fm-webllm 512Mi); low-rank jobs book below their use on purpose, so they
  fit when the Acer is nearly full and give way first (Whisper 64Mi, downloads 128Mi, the classifier 400Mi). Before,
  the Acer was ~100% booked and the archiver, fm-webllm and Whisper often waited 15-30 min for room. To check a
  pod: `quantile_over_time(0.9, ...container_memory_working_set_bytes...[7d:5m])` against its request.
- Since 2026-11-21 two things soften that: **swap** (see "Laptop settings": a pod past its own limit or a full Acer
  compresses its cold pages, ~2.5:1, instead of being killed; each Burstable container may swap request/7809 Mi of
  the 6 GB, e.g. 805 MiB per Free Motion browser, ~100 MiB for a 128 Mi pod; a container gets it when it is created),
  and **the classifier asleep at night when idle** (`mail-classifier-waker`, 23:00-07:00, in
  `Email-remove/ml/service/mail-classifier.yaml`), which frees its 0.7-1.1 GiB for the night jobs and Free Motion.
- Whisper (`bg-taste-match-gpu`, paused since 2026-12-08) has a heat guard inside the job (`heat_guard.py` in
  that repo: pause at GPU 87 C / CPU 90 C, hard stop at 93 / 95, stop if unreadable), a 64 Mi booking and a 2 Gi
  limit, so it uses spare memory and is killed first. Speaker separation is a job of its own, `bg-taste-match-speakers`,
  with the same guard and booking and a 3 Gi limit (also paused). The cat monitor was removed on 2026-11-24.

bg-taste-match also has an idle `bg-taste-match-shell` pod with the same mounts (0 copies while Taste Match is
paused), for stages run by hand
(`kubectl -n apps exec deploy/bg-taste-match-shell -- python score.py <user>`). Its image holds only the environment:
the code is sent with `deploy/push_code.sh` in that repo, which never touches the live `bgtaste.db`.

**LLM calls** from the cluster go to fm-llm's gateway on the server (`k8s/apps/llm-gateway`, since 2026-11-10):
`FM_LLM_URL=http://192.168.1.116:8792`, home network only. `GET /healthz` answers 200 when it can take work.
`POST /v1/ask` takes JSON `{"model", "prompt", "system"?, "project", "purpose"}` and answers `{"text", "model"}` (plus
`seconds` and token counts). 503 means no model is free or signed in now (callers treat it as "out of usage" and try
later). Models: `gemma` (the default), `gemini-pro`, `gemini-flash` and any Gemini API model by name, through the key in
fm-data's `.env`; `claude-haiku` and `claude-sonnet` through `claude -p` (tools off) on the Claude login
`GATEWAY_CLAUDE_DIR` names; `claude-haiku-api`, `claude-sonnet-api` and `claude-opus-api` on the Anthropic API credit,
for Free Motion only (other projects get 403), 503 once the credit is spent or over. `GET /healthz` lists them. Every
call is one usage event (`/srv/apps/freemotion/home/.fm-llm/spool`).

All moved from Docker on 2026-10-24; the first three moved to the Acer on 2026-11-02. Their old data
folders on the server (`~/Cat-Weight/data`, `~/BoardXplorer/data`, `~/unmatched_matcher/data`) stopped
updating that day: they are a fallback only.

Frigate moved from Docker to the Acer on 2026-11-02. Its container on the server (`~/frigate`) is stopped:
never start it while the pod runs. Its old recordings copy slowly to the Acer through
`frigate-copy.service` there, which pulls from the temporary `frigate-rsyncd` on the server (read-only,
stops by itself after 48 hours). `/var/lib/frigate/copy-done` on the Acer means it finished. After that,
`~/frigate/storage` on the server can go.

Images are built on the server and loaded by hand until each app moves to the registry (`docs/registry.md`, the lab
first). For the website:
`docker save <image> | sudo k3s ctr images import -`. For an app on the Acer:

```
docker save <image> -o /tmp/image.tar
scp /tmp/image.tar 192.168.1.93:/tmp/
ssh -t 192.168.1.93 sudo k3s ctr images import /tmp/image.tar
```

unmatched-tournament is retired (the tournaments live in unmatched); nginx answers
unmatchedtournament.machaka.net with a 301 to https://unmatched.machaka.net/tournaments.

Never `docker compose up` an app that runs in the cluster: two copies would write the same SQLite file.

**Undo a move** (cat-weight as the example):
1. In `nginx/conf.d/site.conf`, put back `proxy_pass http://cat_weight:8002;`, then reload nginx.
2. `kubectl -n apps scale deploy/cat-weight --replicas=0` (SQLite: never two copies at once).
3. `cd ~/Cat-Weight && docker compose start cat_weight`.

### Tools (namespace `tools`)

| Tool | Address | Login | What it does |
|---|---|---|---|
| Beszel | beszel.machaka.net | owner's email | CPU, memory, disk, network and Docker containers per machine, with history. One agent per node |
| Uptime Kuma | status.machaka.net | `admin` | Checks each site and tool every minute; its status page `homelab` feeds the home page |
| Home page | lab.machaka.net | (Cloudflare only) | Homepage (`k8s/tools/homepage.yaml`): the menu, one tile per entry in `services.yaml`, grouped by system, made by `scripts/menu.py` into `k8s/tools/homepage-menu.yaml` (edit the entries' `menu:` blocks, run it, apply, restart Homepage). Job tiles show the time since the last good run; Taste Match, Deals and Cat cam read the lab's `/api/summary/*` |
| Taste Match, Deals, Cat cam | tastematch., deals., catcam.machaka.net (login); tastematch-public., deals-public.machaka.net (no login: visitor and deal pages only) | (Cloudflare only) | A multi-page site per job on one design (`lab/`, `k8s/tools/lab.yaml`; `/_kit` on a development machine shows every piece): Taste Match (your closest reviewers, their games, videos, the pipeline); Deals (best Okkazeo deals now, new listings, price drops, bundles, every followed game's price history, run status); Cat cam (the flash of the day from CronJob `cat-flash`, live camera and look-back, food, weights, status). Box art goes through the lab (`lab/app/images.py`). Each checks the Access token itself; a name not yet in the Access application signs in through lab.machaka.net's login (the bridge at lab.machaka.net/lab-sso, `lab/app/access.py`) |
| Alertmanager | `kubectl -n tools port-forward svc/alertmanager 9093:9093` | none | Emails Prometheus's alerts (`k8s/tools/alertmanager.yaml`); silence an alert in its page |

**Alerts** go by email to the owner's Gmail (the `to` key of the Secret below), sent through Gmail SMTP with the same Gmail sender
as the Free Motion night emails (Secret `tools/alert-smtp`). Their settings live in each tool's own
database, not in this repo:

- Uptime Kuma: notification "Email (Gmail)", on every check (and the default for new ones): a
  site down after 3 failed checks, and back up.
- Beszel, for every machine: down for 2 min; CPU or memory above 90% for 10 min; disk above 85%.
  Settings → Notifications in Beszel to change them. On the Acer its agent is the NVIDIA variant, so Beszel
  also shows the GTX 1050's load, memory, temperature and power.
- Prometheus (since 2026-11-10): 60 rules in `k8s/monitoring/alert-rules.yml`, sent by Alertmanager. Its config
  is in the repo, but the addresses aren't: an init container copies `user` and `to` from the Secret into it.
  Critical alerts repeat every 3 hours while they last, warnings every 12, and each one mails again once resolved.
  The rules cover what Beszel can't see:
  - machines: down, NotReady, memory 90/97%, any kernel out-of-memory kill, CPU busy or load high for 30 min,
    disk under 10%/4% free or full within a day, a disk gone read-only, sensors above 90/97 °C;
  - the GPU: no metrics (exporter down, or the driver didn't load after a kernel update), memory above 92%,
    above 85/92 °C, flat out for two days;
  - Kubernetes: a container killed for memory or near its limit, crash loops, a pod that can't start (missing
    image, bad config) or stays Pending, a Deployment or DaemonSet short of pods, a scrape target down;
  - scheduled jobs: any Job that fails (or runs past its time limit), BoardGameFinder with no good run in 26 h
    (quiet while its CronJob is suspended on purpose),
    bg-taste-match downloads stalled 12 h, any other Job running over 6 h;
  - Frigate: camera below 1 fps, no metrics, detector slower than 100 ms, storage under 10%;
  - Free Motion (since 2026-11-26, from `fm-metrics`): the live check crashing, rounds getting almost no jobs while
    hundreds are kept, applications sent under 30% of a usual day, over 40% of tries failing (and twice the usual),
    no pool built in a day, the dashboard's agent silent 7.5 h, Gmail OVERQUOTA, a score loop's heap abort, a daemon
    job failing 3 times in 24 h, the daemon stalled, no writer or no driver able to work, a login signed out, progress
    emails lost, an end-of-round step failing, the agent inbox piling up, and its own numbers broken, missing or
    frozen. "A usual day" is computed by fm-metrics from Free Motion's files (the last 14 normal days), not learned by Prometheus;
  - itself: emails failing, broken rules, Prometheus unable to reach Alertmanager.

  Change a threshold in `alert-rules.yml`, check it with
  `kubectl -n monitoring exec -i deploy/prometheus -- sh -c 'cat > /tmp/r.yml && promtool check rules /tmp/r.yml' < k8s/monitoring/alert-rules.yml`,
  then commit and push: Flux applies `k8s/monitoring` (to apply now, annotate `gitrepository/infra` as in
  "Kubernetes" above). A hand `kubectl apply -k k8s/monitoring/ --server-side` now conflicts with Flux over the
  Prometheus config volume (seen 2026-11-26).

### Monitoring (namespace `monitoring`)

Prometheus collects every 30 s and keeps 15 days (at most 4 GB); Grafana (grafana.machaka.net, `admin`)
draws it. What is collected is all in `k8s/monitoring/prometheus.yml`:

| Job | What | From |
|---|---|---|
| node-exporter | each machine: CPU, memory, disks, network, temperatures; the backups' stamps (textfile folder `/var/lib/node-exporter/textfile`) | DaemonSet, port 9110 on every node |
| process-exporter | each machine: memory per program, outside containers | DaemonSet, port 9256 on each pod |
| kubelet-cadvisor | each pod's containers | the kubelets, through the API server |
| kube-state-metrics | pods up, restarts, requests and limits | Deployment |
| cadvisor-docker | the Docker containers on the server | cAdvisor in `docker-compose.yml`, port 8081 |
| frigate | camera fps, detector speed | Frigate's `/api/metrics` |
| pods | any pod annotated `prometheus.io/scrape: "true"` (Traefik, the GPU exporter) | the pods |
| (pods) nvidia-gpu-exporter | the Acer's GTX 1050: load, memory, temperature, clocks (`nvidia_smi_*`) | DaemonSet on the Acer, port 9835, `gpu-exporter.yaml` |
| (pods) fm-metrics | Free Motion: applications by outcome, the live check, each pool build, daemon jobs, the dashboard agent (`fm_*`) | Deployment on the server, port 9838, `fm-metrics.yaml` (reads only the files it names, read-only) |
| alertmanager | whether alert emails go out | Alertmanager in `tools` |

**Dashboards made here** (folder Homelab), generated by `k8s/monitoring/dashboards/make.py` (edit it, run it, apply):
phone first, so each reads top to bottom as answers, details in collapsed rows, each machine in its own colour.

- **Homelab** (Grafana opens on it): is anything wrong? Alerts firing (and which), both machines up, failed job runs and
  out-of-memory kills in 24 h, then each machine's CPU, memory, fullest disk and hottest sensor, the GPU and what's on it.
- **What is using the machines** (pick a machine): memory and CPU per app or job, the GPU per program (from the
  `gpu-procs` collector), programs outside containers, Docker on the server; then the same over time.
- **Scheduled jobs**: time since each job's last good run, what's paused or running, every run of the last 7 days
  (when, how long, result) read back from Prometheus, run times, memory against the limit, out-of-memory kills.
- **Who gets in** (`/d/scheduling`, pick a machine; made 2026-11-21): one row per app, blue while it runs, orange while
  it waits for room (Pending), red for 10 minutes after it fails; purple markers where a pod was pushed out
  (preempted or evicted) and red ones for memory kills. Job runs are drawn from their start and end times read 1 minute
  ahead, so 20-second runs between two 30 s scrapes still show (the last minute lags). Then booked against really used
  memory, who is waiting now, and each running pod's rank, booking, use and limit.
- **Ranks and memory** (`/d/ranks`, made 2026-11-24): the ranks highest first (from `k8s/cluster/priority.yaml`: number,
  may it push out lower ranks, who can push it out), then one section per machine (the Acer first): room for pods,
  booked, really used now and its 24 h peak; every app that ran there in the last 24 h with its rank, what it is
  (`APP_NOTES` in make.py, else the first sentence of its services.yaml `what`), booked, limit, used now, peak and a
  small graph of its real memory over 24 h; and the apps' memory stacked against the room for pods. Paused jobs last.
- **Free Motion** (`/d/free-motion`, made 2026-11-26): is it applying? Its alerts firing, sent today, the last 24 h
  against a usual day, the share of tries failing, live-check crashes, jobs in the last list, drivers free to apply, the
  dashboard agent's last report; then each of those over 7 days against the line its alert uses.
- **PC jobs**: the Windows PC's scheduled tasks and its jobs' numbers (archived today, FreeMotion, Upwork), from the
  reports `lab/pc-report/report.ps1` sends to the lab every 10 minutes (scheduled task `lab-report`, set up with
  `lab/pc-report/install.ps1`, running since 2026-11-23). They leave out what no longer runs on the PC: the archiver
  (on the Acer), Free Motion (on the server) and disabled tasks.

`gpu-procs.yaml` is the per-process GPU collector: `nvidia-smi` per process plus each process's cgroup, which names
its pod (`gpu_process_memory_bytes`, `gpu_process_sm_percent`; join `pod_uid` to `kube_pod_info`'s `uid`).

The dashboards from grafana.com sit in the folder **More detail** (Node Exporter Full, Kubernetes / Views / Global and
Pods, Traefik, Docker containers), with Node temperatures (made here: every sensor). The Docker one had its Compose
filter removed, because cAdvisor here does not keep container labels. Each folder is its own mounted volume:
Grafana doesn't follow the directory links of one projected volume with subfolders.

Without Cloudflare: `kubectl -n monitoring port-forward svc/grafana 3000:80` (http://localhost:3000)
and `kubectl -n monitoring port-forward svc/prometheus 9090:80` (no login, so no Ingress).

The Docker node-exporter (port 9100) is no longer read: it only sees its own container's network.

Memory (2026-10-25): tools ~250 MB, Prometheus ~120 MB, Grafana ~300-450 MB.

### Publishing a name

1. An Ingress in the cluster (host name, class `traefik`).
2. Cloudflare DNS: a CNAME to the tunnel, proxied (or one wildcard `*` record for all).
3. Cloudflare Zero Trust → Access: add the name to the self-hosted app, so it asks for the login first.
4. A check in Uptime Kuma: `scripts/kuma.js add-site <name> <url>` (how to run it is in its header), and an entry in
   `services.yaml` with its `menu:` block. Optional: a card or page in the lab for a job.

### Secrets

Not in this repo. Made on the server with `sudo k3s kubectl create secret ...`:

| Secret | From |
|---|---|
| apps/boardxplorer-env | `~/BoardXplorer/.env` (quotes stripped) |
| apps/unmatched-env | `~/unmatched_matcher/.env` |
| apps/website-env | `~/Personal-Website/.env` |
| apps/couch-games-env | PASSWORD_HASH, made by `node scripts/password.js` in couch-games on the PC (asks for the password, stores its hash) |
| apps/freemotion-hub | `~/freemotion-hub/.env`: AGENT_KEYS, CF_TEAM, CF_AUD, ALLOWED_EMAILS |
| tools/beszel-agent | KEY: the Beszel hub's public key (from `id_ed25519` in its volume) |
| tools/tool-logins | passwords of Beszel, Uptime Kuma |
| monitoring/grafana-admin | admin-user, admin-password |
| tools/alert-smtp | user, password (Gmail app password), to |
| tools/lab-bgg | BGG_TOKEN, the same as in bg-taste-match's `.env` on the Acer (Taste Match's "Find yours" reads visitors' BGG ratings with it) |
| tools/homepage-env | optional, absent since 2026-12-06 (it held only the retired Portainer's key); `HOMEPAGE_VAR_*` keys for Homepage widgets |
| tools/lab-intake | token: the PC's reports to the lab (the PC keeps it in %USERPROFILE%\.lab-token; `lab/pc-report/install.ps1` makes both) |

Read a password in your own terminal:

```
kubectl -n tools get secret tool-logins -o go-template='{{range $k,$v := .data}}{{$k}}: {{$v | base64decode}}{{"\n"}}{{end}}'
kubectl -n monitoring get secret grafana-admin -o go-template='{{index .data "admin-password" | base64decode}}{{"\n"}}'
```

## Backups

Before the move to k3s: `~/backups/pre-k3s-20261024-1641/` on the server, and a copy on the PC.
Tools and monitoring keep their data on local-path volumes (`/var/lib/rancher/k3s/storage/`).
k3s takes its own database snapshot every 12 hours and keeps 5, in `/var/lib/rancher/k3s/server/db/snapshots/`.
A restore also needs `/var/lib/rancher/k3s/server/token`.

**Nightly, since 2026-11-23** (`k8s/apps/backups/backups.yaml`, entry `backups` in `services.yaml`): each machine's data
is copied onto the other. `backup-server` (02:40) writes the server's data to `/srv/backups/nightly/server/<day>`;
`backup-acer` (03:20) writes the Acer's to `/srv/backups/nightly/acer/<day>` over NFS, then copies the server's latest
night to the Acer's `/var/backups/nightly/server/<day>`. SQLite is copied with its backup API, the last 7 good nights are kept
(a night is good, and gets a `good.json`, when every copy in it reads back and none collapsed in size) plus at most 14
others, and
the copies hold email text (700/600, uid 1000; the driver logins and the k3s snapshot and token stay in the
server-only `/srv/backups/server-only/<day>`, because any pod on the Acer can reach the NFS export). Restore: scale the app to 0,
delete the old database's `-wal` and `-shm` files if they are there (left there, SQLite plays the old `-wal` over the restored file and breaks
it), copy the file back, scale it up. Nothing leaves the house yet. Older one-off copies: `~/backups/pre-k3s-20261024-1641/`, the Acer's 2026-11-02 copy
in `~/homelab-backup/2026-11-02/` on the PC, and `/srv/backups/git-branches` on the server (bundles of the
branches deleted on 2026-11-22; the user: keep about a month, delete after 2026-12-24). The other one-off copies in
`/srv/backups` were deleted on 2026-11-24.

**Free Motion's records** (since 2026-12-02): `backup-server` also packs the record files of
`/srv/apps/freemotion/fm-data` (the never-apply-twice ledger, the tracker, the status log, the other `.tsv`, `.json`,
`.jsonl` and `.md` files directly in `data/`, `data/lessons-weekly/` and `config/`; about 5 MB packed) into
`freemotion-records.tar.gz` in the night's folder, with a manifest `freemotion-records.json`. Only `data/` and
`config/` are mounted, so `.env` never is; the site logins, the posting texts, `output/`, the screenshots and the
browser profiles are never copied. `backup-acer` checks the copy on the Acer against the manifest and writes a stamp
that node-exporter reads (its textfile folder `/var/lib/node-exporter/textfile` on each machine); alert
`FreeMotionRecordsNotCopied` fires 26 h after the last checked copy. The only copy outside the
house is still the hand-made git snapshots of `fm-data`.
