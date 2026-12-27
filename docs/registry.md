# The cluster's registry: build, push, commit the tag (Infra#16)

Status 2026-12-27: **step 1 is done (merged as 4403fd5); the rest is not.** The registry answers on
`192.168.1.116:5000` and is empty, neither node has a `registries.yaml`, and nothing pulls from it. The steps below are
for the owner, in this order.

> **The lab has moved on since this was written.** Steps 3 and 5 and the held commit (33d079a, on the PC's local branch
> `claude/registry-prep`) name `lab:2026-12-05-noportainer`. In steps 3 and 5 use the tag that `k8s/tools/lab.yaml` has
> on `main` that day (`2026-12-25-nocatmonitor` on 2026-12-27). In step 6 don't merge that commit as it is: it would
> conflict, or put the old lab back. Make the same change on `main` with the current tag.

## Runbook

> **The Flux trap.** Flux applies `k8s/` from `main` every 10 minutes. The branch's **last commit** switches the lab
> to the registry (`k8s/tools/lab.yaml`). The lab is `strategy: Recreate`: if that commit reaches `main` before the
> Acer can pull from the registry, Flux stops the working lab pod first, and the new one waits in `ImagePullBackOff`.
> That takes down every lab site, including the public Taste Match and Deals pages and the PC report intake. **Merge
> everything except the last commit first (step 1), and merge the last commit only after step 5 passes.** Every
> earlier `k8s/` change is applied as soon as it is merged too (step 1 says what that does).

0. **Check first:** `python scripts/status.py --quiet` (the registry entry is OK).

1. **Merge all but the last commit** and push:
   ```
   git log --oneline main..claude/registry-prep      # the top line is "lab: pull from the registry -- APPLY ONLY AFTER ..."
   git merge claude/registry-prep~1 && git push       # on main: everything but that top commit
   ```
   Within 10 minutes Flux applies `k8s/cluster/registry.yaml`: the idle registry pod restarts once and then answers
   on `192.168.1.116:5000` only (no longer on the server's Tailscale address or its localhost). Check from the PC:
   `curl -s http://192.168.1.116:5000/v2/_catalog` gives `{"repositories":[]}`; status.py now probes it too. The
   menu (`homepage-menu.yaml`) does not change, so Homepage needs no restart.

2. **Docker on the server may push to it** (once). Docker talks HTTPS to any registry except localhost, so it needs
   `192.168.1.116:5000` in `insecure-registries`. Docker reloads that setting on SIGHUP: **reload, never restart
   Docker**: a restart would also restart nginx and cloudflared, and with them every public site. On the server:
   ```
   sudo cp -p /etc/docker/daemon.json /etc/docker/daemon.json.bak-$(date +%F) 2>/dev/null || true
   sudo python3 - <<'EOF'
   import json, os
   p = "/etc/docker/daemon.json"
   d = json.load(open(p)) if os.path.exists(p) else {}
   regs = d.setdefault("insecure-registries", [])
   if "192.168.1.116:5000" not in regs:
       regs.append("192.168.1.116:5000")
   json.dump(d, open(p, "w"), indent=2)
   print(json.dumps(d, indent=2))
   EOF
   sudo systemctl reload docker
   docker info 2>/dev/null | grep -A3 "Insecure Registries"     # lists 192.168.1.116:5000
   ```
   It keeps whatever else `daemon.json` holds. If the reload is refused (a typo in the file), Docker keeps running
   with the old settings: put the backup back. If `docker info` doesn't list the registry after the reload, stop
   there: a Docker restart is a planned outage of nginx and cloudflared, never a quick fix. (Docker's dockerd
   reference, "Configuration reload behavior", lists `insecure-registries` among the settings a reload changes.)

3. **Push the image the lab runs now**, unchanged, so the switch changes only where it comes from. On the server:
   ```
   docker image inspect lab:2026-12-05-noportainer >/dev/null && echo still here
   docker tag lab:2026-12-05-noportainer 192.168.1.116:5000/lab:2026-12-05-noportainer
   docker push 192.168.1.116:5000/lab:2026-12-05-noportainer
   ```
   Check from the PC: `curl -s http://192.168.1.116:5000/v2/lab/tags/list` lists the tag. If the server no longer
   has that image, build a new one instead (`sh lab/build.sh <new-tag>` from the PC, which builds and pushes) and
   change the tag in the last commit to match before merging it.

4. **Point both nodes at the registry, between Free Motion rounds** (`burn.mjs off`, wait for "FM: DONE"). From the
   PC, Infra root, one node at a time; the first run of each only shows what it would change:
   ```
   python scripts/registry_nodes.py server            # read the plan
   python scripts/registry_nodes.py server --apply    # write registries.yaml, restart k3s (API and Flux away ~20 s)
   python scripts/registry_nodes.py acer
   python scripts/registry_nodes.py acer --apply      # restart k3s-agent; the pods keep running
   ```
   Then `burn.mjs on`. The script stops without changing anything if a node already has a different
   `registries.yaml` (the Acer's was never checked): look at what it holds before `--replace`, which backs it up.
   Running it again on a node that is done changes nothing.

5. **The gate: the Acer pulls from the registry.**
   ```
   ssh moudimash99@192.168.1.93 sudo k3s crictl pull 192.168.1.116:5000/lab:2026-12-05-noportainer
   ```
   It must print `Image is up to date for sha256:...`. Do not go on until it does. (The same on the server is a
   good extra check: `ssh moudimash99@192.168.1.116 sudo k3s crictl pull ...`.)

6. **Merge the last commit** and push: `git merge claude/registry-prep && git push`. Flux applies it within
   10 minutes (or at once: `kubectl -n flux-system annotate --overwrite gitrepository/infra
   reconcile.fluxcd.io/requestedAt="$(date +%s)"`). The lab restarts once. Check:
   `kubectl -n tools get pod -l app=lab -o wide` (Running on acer-laptop, image `192.168.1.116:5000/lab:...`) and
   `python scripts/status.py --quiet`.
   **To undo:** `git revert <that commit> && git push`. The lab goes back to `imagePullPolicy: Never` and the image
   already on the Acer. So don't delete the old `docker.io/library/lab:*` images from the Acer until the new path has
   worked for a while.

7. **From then on a lab deploy is** `sh lab/build.sh TAG` (build, push, print the image line), then set that line in
   `k8s/tools/lab.yaml`, commit and push. `LOAD=1 sh lab/build.sh TAG` is the old load-on-the-Acer path, for when the
   registry is down (set `imagePullPolicy: Never` with it). Then move the other apps one by one (Infra#16 step 5),
   each with its `deploy` line in services.yaml; done when the lab and one other app deploy without SSH to the Acer.

## What the branch holds

Commits, in order (each `k8s/` change takes effect when it reaches `main`):
1. The registry on the home network only (`hostIP: 192.168.1.116` on its hostPort), `scripts/registries.yaml`,
   `scripts/registry_nodes.py` with its offline tests (`python -m pytest -q scripts/tests`), `lab/build.sh` pushing
   (old path behind `LOAD=1`), this file, and the services.yaml and README notes.
2. **Last, apply only after step 5:** `k8s/tools/lab.yaml` pulls `192.168.1.116:5000/lab:2026-12-05-noportainer`
   with `imagePullPolicy: IfNotPresent`, and the lab's services.yaml entry says how it deploys now.

## The address

- `192.168.1.116:5000`, plain HTTP, no login. A hostPort on the server pinned to its home-network address (`hostIP`),
  so it answers on that interface only: not on Tailscale, not on `localhost`. The Acer's Frigate also uses port 5000,
  on the Acer's own address; they don't meet.
- It was already a hostPort before Infra#16 (the issue's step 1 asked for a NodePort or a hostPort). A NodePort would
  have opened it on the Acer too and changed the name images carry.
- Pods name images `192.168.1.116:5000/<name>:<tag>`. Each node's `/etc/rancher/k3s/registries.yaml` tells k3s's
  containerd to use plain HTTP for that name; k3s turns it into
  `<data folder>/agent/etc/containerd/certs.d/192.168.1.116:5000/hosts.toml` when it starts (the server:
  `/var/lib/rancher/k3s`; the Acer: `/srv/k3s`), which is what `registry_nodes.py` waits for. The file itself is
  always `/etc/rancher/k3s/registries.yaml`, whatever the data folder.

## Storage and keeping it small

- The registry keeps its files in `/srv/apps/registry` on the server. Images are 0.1-8 GB each (fm about 8 GB);
  layers shared between tags are stored once. Look before pushing a big one: `ssh moudimash99@192.168.1.116 df -h
  /srv/apps/registry`.
- **Keep the tag in use plus the one before** (the issue's rule); delete the rest now and then. From the PC:
  ```
  R=http://192.168.1.116:5000
  curl -s $R/v2/_catalog; curl -s $R/v2/lab/tags/list
  A='Accept: application/vnd.docker.distribution.manifest.v2+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.oci.image.manifest.v1+json, application/vnd.oci.image.index.v1+json'
  D=$(curl -sI -H "$A" $R/v2/lab/manifests/<old-tag> | tr -d '\r' | awk 'tolower($1)=="docker-content-digest:" {print $2}')
  curl -s -X DELETE $R/v2/lab/manifests/$D            # 202 = deleted; every tag on that same image goes with it
  kubectl --context homelab -n kube-system exec deploy/registry -- registry garbage-collect /etc/docker/registry/config.yml
  ```
  Deleting a manifest only unlinks it; `garbage-collect` frees the space. Run it when no push is under way, and
  without `--delete-untagged` (registry 2.8 can remove the parts of a multi-platform image with it).
- **The nodes' disks:** pulled images land in each node's containerd store, under k3s's data folder (on the Acer that
  is the 1 TB hard drive, which also holds everything else there). The kubelet deletes unused images when that disk
  is 85% full. With `imagePullPolicy: Never` a deleted
  image meant `ErrImageNeverPull`; with the registry and `IfNotPresent`, the node pulls it again.
