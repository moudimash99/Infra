#!/usr/bin/env python3
"""Is everything at home up, and is it running the latest code? Read-only.

Reads Infra/services.yaml and checks each service's `probes` against what is really running:
  {k8s: ns/Kind/name}            Deployment / StatefulSet / DaemonSet: all replicas ready
  {k8s: ns/Deployment/name, on_demand: true}   started and stopped by a waker: 0 copies is fine, a start
                                 that takes over 10 minutes is a WARN (no room on the Acer?)
  {k8s: ns/CronJob/name, max_age_h: N}   last good run within N hours, and no run stuck longer than that
  {k8s: ns/CronJob/name, paused_on_purpose: true}   expected to be suspended
  {k8s: ns/Deployment/name, paused_on_purpose: true}   expected at 0 copies (more than 0 is a WARN)
  {nodes: all}                   every k3s node Ready
  {docker: name}                 container running in Docker on the server
  {systemd: unit}                unit active on the server
  {pc_task: "\\Task"}            Windows scheduled task enabled, last result 0
  {file_age: path, max_age_min: N}   file on this PC written within N minutes
  {file_age: path, host: acer, max_age_min: N}   the same for a file on a node (read over ssh); a * or ? in the
                                 file name means the newest match
  {file_match: acer:/path, repo_file: path}   a file copied by hand to a node is the repo's file as git stores it
                                 at HEAD (md5); repo_file is absolute or relative to the Coding folder
  {oldest_day: acer:/dir, max_days: N}   the oldest YYYY-MM-DD folder in dir is at most N days old (a clean-up that
                                 stopped, like Frigate's recordings)
  Node probes: one ssh call per host, 5 s to connect; a node that can't be read is a WARN, never a FAIL.
  {http: url, expect: [200]}     answers with one of those codes (from this PC)
Then lists what runs but is not in the catalog, what the catalog names but is missing, code that is newer than
the image that runs (the image tag's date against the repo's commits, also for code.libs), commits not pushed, and
mistakes in the catalog's own fields (system, lifecycle, depends_on). The full output shows each service's running
images (services.yaml no longer keeps tags). Exit code 1 when anything FAILs.

Run on the PC: python Infra/scripts/status.py   (--json for machine output, --quiet to show only problems)
"""
import datetime as dt
import fnmatch
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

import yaml

INFRA = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CTX = "homelab"
SERVER = "moudimash99@192.168.1.116"
HOSTS = {"server": SERVER, "acer": "moudimash99@192.168.1.93"}   # names node probes may use
NOW = dt.datetime.now(dt.timezone.utc)
SEV = {"OK": 0, "WARN": 1, "FAIL": 2}


def run(cmd, timeout=90):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def ago(ts):
    """Hours since an ISO time (UTC 'Z' or with offset)."""
    t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.astimezone()
    return (NOW - t).total_seconds() / 3600


def human(h):
    return f"{h * 60:.0f} min" if h < 1 else f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} days"


# ---------------------------------------------------------------- gather the live state once
def gather():
    s = {"errors": []}
    rc, out, err = run(["kubectl", "--context", CTX, "get", "deploy,sts,ds,cronjob,job", "-A", "-o", "json"])
    s["k8s"] = {}
    s["jobs"] = []
    if rc == 0:
        for it in json.loads(out)["items"]:
            key = f'{it["metadata"]["namespace"]}/{it["kind"]}/{it["metadata"]["name"]}'
            if it["kind"] == "Job":
                s["jobs"].append(it)
            else:
                s["k8s"][key] = it
    else:
        s["errors"].append("kubectl: " + err.strip()[:200])
    rc, out, err = run(["kubectl", "--context", CTX, "get", "nodes", "-o", "json"])
    s["nodes"] = json.loads(out)["items"] if rc == 0 else None

    marker = "=====SYSTEMD"
    rc, out, err = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", SERVER,
                        f"docker ps -a --format '{{{{.Names}}}}\t{{{{.State}}}}'; echo {marker}; "
                        "for u in nfs-server tailscaled k3s; do echo \"$u $(systemctl is-active $u)\"; done"])
    s["docker"], s["systemd"] = {}, {}
    if rc == 0 and marker in out:
        dpart, spart = out.split(marker, 1)
        for line in dpart.strip().splitlines():
            n, _, st = line.partition("\t")
            s["docker"][n] = st
        for line in spart.strip().splitlines():
            u, _, st = line.partition(" ")
            s["systemd"][u] = st
    else:
        s["docker"] = s["systemd"] = None
        s["errors"].append("ssh to the server: " + (err.strip() or out.strip())[:200])

    ps = ("Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\\Microsoft\\*' } | ForEach-Object { "
          "$i = $_ | Get-ScheduledTaskInfo; [pscustomobject]@{ name = $_.TaskPath + $_.TaskName; "
          "state = [string]$_.State; last = $i.LastRunTime.ToString('o'); result = $i.LastTaskResult } } | ConvertTo-Json")
    s["tasks"] = None
    if os.name == "nt":
        rc, out, err = run(["powershell", "-NoProfile", "-Command", ps])
        if rc == 0 and out.strip():
            t = json.loads(out)
            s["tasks"] = {x["name"]: x for x in (t if isinstance(t, list) else [t])}
    return s


# ---------------------------------------------------------------- probes
def probe_k8s(p, s):
    ref = p["k8s"]
    ns, kind, name = ref.split("/", 2)
    keys = [k for k in s["k8s"] if fnmatch.fnmatch(k, ref)]
    if not keys:
        return "FAIL", f"{kind} {name}: not found in the cluster", keys
    it = s["k8s"][keys[0]]
    st, spec = it.get("status", {}), it.get("spec", {})
    if kind in ("Deployment", "StatefulSet"):
        want, ready = spec.get("replicas", 1), st.get("readyReplicas", 0)
        if p.get("on_demand"):
            if want == 0:
                return "OK", f"{name}: stopped (starts on demand)", keys
            if ready >= want:
                return "OK", f"{name}: running (on demand)", keys
            avail = next((c for c in st.get("conditions", []) if c.get("type") == "Available"), {})
            mins = ago(avail["lastTransitionTime"]) * 60 if avail.get("lastTransitionTime") else 0
            if mins > 10:
                return "WARN", f"{name}: not ready for {int(mins)} min after a start (no room on the Acer?)", keys
            return "OK", f"{name}: starting (on demand)", keys
        if p.get("paused_on_purpose"):
            return (("OK", f"{name}: paused (on purpose)", keys) if want == 0 else
                    ("WARN", f"{name}: RUNNING ({ready}/{want} ready), though it is meant to stay paused", keys))
        if want == 0:
            return "WARN", f"{name}: scaled to 0", keys
        return ("OK" if ready >= want else "FAIL"), f"{name}: {ready}/{want} ready", keys
    if kind == "DaemonSet":
        want, ready = st.get("desiredNumberScheduled", 0), st.get("numberReady", 0)
        return ("OK" if ready >= want and want > 0 else "FAIL"), f"{name}: {ready}/{want} ready", keys
    if kind == "CronJob":
        suspended = spec.get("suspend", False)
        if p.get("paused_on_purpose"):
            return ("OK" if suspended else "WARN"), f"{name}: {'paused (on purpose)' if suspended else 'RUNNING, though it is meant to stay paused'}", keys
        if suspended:
            return "FAIL", f"{name}: paused", keys
        msgs, sev = [], "OK"
        limit = p.get("max_age_h", 26)
        last = st.get("lastSuccessfulTime")
        if not last:
            sev, msg = "FAIL", "never ran successfully"
        else:
            h = ago(last)
            msg = f"last good run {human(h)} ago"
            if h > limit:
                sev, msg = "FAIL", msg + f" (expected within {limit} h)"
        msgs.append(msg)
        for j in s["jobs"]:
            own = (j["metadata"].get("ownerReferences") or [{}])[0]
            if own.get("name") == name and j["metadata"]["namespace"] == ns and j.get("status", {}).get("active"):
                h = ago(j["status"]["startTime"]) if j["status"].get("startTime") else 0
                if h > limit:
                    sev = "FAIL"
                    msgs.append(f"a run has been stuck for {human(h)} ({j['metadata']['name']}) and blocks the next ones")
                else:
                    msgs.append(f"running now ({human(h)})")
        return sev, f"{name}: " + "; ".join(msgs), keys
    return "WARN", f"{ref}: kind not handled", keys


def probe(p, s):
    """Returns (severity, message, k8s keys it covers)."""
    if "k8s" in p:
        return probe_k8s(p, s)
    if "nodes" in p:
        if s["nodes"] is None:
            return "FAIL", "nodes: kubectl failed", []
        bad = [n["metadata"]["name"] for n in s["nodes"]
               if not any(c["type"] == "Ready" and c["status"] == "True" for c in n["status"]["conditions"])]
        return ("FAIL" if bad else "OK"), (f"not Ready: {', '.join(bad)}" if bad else f"{len(s['nodes'])} nodes Ready"), []
    if "docker" in p:
        if s["docker"] is None:
            return "FAIL", f"docker {p['docker']}: server not reachable", []
        st = s["docker"].get(p["docker"])
        return ("OK" if st == "running" else "FAIL"), f"docker {p['docker']}: {st or 'not found'}", []
    if "systemd" in p:
        if s["systemd"] is None:
            return "FAIL", f"{p['systemd']}: server not reachable", []
        st = s["systemd"].get(p["systemd"], "not checked")
        return ("OK" if st == "active" else "FAIL"), f"{p['systemd']}: {st}", []
    if "pc_task" in p:
        if s["tasks"] is None:
            return "WARN", f"{p['pc_task']}: not on the PC, not checked", []
        t = s["tasks"].get(p["pc_task"])
        if not t:
            return "FAIL", f"{p['pc_task']}: no such task", []
        if t["state"] == "Disabled":
            return "FAIL", f"{p['pc_task']}: disabled", []
        res = t["result"]
        when = f"last run {human(ago(t['last']))} ago" if t["last"] and not t["last"].startswith("0001") else "never run"
        if res not in (0, 267009, 267011):   # 0 = ok, 0x41301 running, 0x41303 not yet run
            return "WARN", f"{p['pc_task']}: {when}, last result 0x{res & 0xFFFFFFFF:X} (failed)", []
        return "OK", f"{p['pc_task']}: {when}, ok", []
    if "file_match" in p or "oldest_day" in p or ("file_age" in p and "host" in p):
        return probe_node(p, s)
    if "file_age" in p:
        path, limit = p["file_age"], p.get("max_age_min", 60)
        if not os.path.exists(path):
            return ("WARN" if os.name != "nt" else "FAIL"), f"{os.path.basename(path)}: missing", []
        m = (NOW.timestamp() - os.path.getmtime(path)) / 60
        return ("OK" if m <= limit else "FAIL"), f"{os.path.basename(path)} written {m:.0f} min ago (limit {limit})", []
    if "http" in p:
        url, expect = p["http"], p.get("expect", [200])
        try:
            code = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "infra-status"}), timeout=10).status
        except urllib.error.HTTPError as e:
            code = e.code
        except Exception as e:   # noqa: BLE001
            return "FAIL", f"{url}: {type(e).__name__}", []
        return ("OK" if code in expect else "FAIL"), f"{url}: HTTP {code}", []
    return "WARN", f"unknown probe {p}", []


# ---------------------------------------------------------------- files on a node (one ssh call per host)
NODE_KEYS = ("file_match", "oldest_day")
SAFE_NAME = re.compile(r"^[A-Za-z0-9._*?-]+$")


def node_target(p):
    """(host name, path on it) of a node probe, or None."""
    if "file_age" in p and "host" in p:
        return p["host"], p["file_age"]
    for k in NODE_KEYS:
        if k in p:
            host, _, path = str(p[k]).partition(":")
            return host, path
    return None


def node_cmd(p, path):
    """The read-only shell command for one probe; prints '<mtime> <md5 or -> <name>' lines or day folder names."""
    q = shlex_quote
    if "oldest_day" in p:
        return f"ls -1 {q(path)}"
    folder, name = os.path.dirname(path) or "/", os.path.basename(path)
    if not SAFE_NAME.match(name):
        return "echo 'bad file name' >&2; false"
    files = name if ("*" in name or "?" in name) else q(name)
    md5 = "md5sum" if "file_match" in p else "true"
    return (f"cd {q(folder)} && for f in {files}; do [ -e \"$f\" ] || continue; "
            f"m=$({md5} \"$f\" 2>/dev/null || sudo -n {md5} \"$f\"); echo \"$(stat -c %Y \"$f\") ${{m%% *}} $f\"; done")


def shlex_quote(x):
    return "'" + str(x).replace("'", "'\\''") + "'"


def node_reads(services):
    """Runs every node probe's command, one ssh call per host. Returns {probe key: (ok, output)}."""
    by_host = {}
    for svc in services:
        for p in svc.get("probes") or []:
            t = node_target(p)
            if t:
                by_host.setdefault(t[0], []).append(p)
    out = {}
    for host, ps in by_host.items():
        keys = [json.dumps(p, sort_keys=True) for p in ps]
        if host not in HOSTS:
            out.update({k: (False, f"unknown host {host!r} (known: {', '.join(HOSTS)})") for k in keys})
            continue
        script = "; ".join(f"echo =====P{i}; ( {node_cmd(p, node_target(p)[1])} ) 2>&1; echo =====E{i} $?"
                           for i, p in enumerate(ps))
        rc, text, err = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", HOSTS[host], script], timeout=15)
        for i, k in enumerate(keys):
            m = re.search(rf"=====P{i}\n(.*?)=====E{i} (\d+)", text, re.S)
            if not m:
                out[k] = (False, f"could not reach {host}: {(err.strip() or 'no answer')[:120]}")
            else:
                out[k] = (m.group(2) == "0", m.group(1).strip())
    return out


def repo_blob(repo_file):
    """(md5, date of the last commit on it) of a file as git stores it at HEAD, or (None, why)."""
    path = repo_file if os.path.isabs(repo_file) else os.path.join(os.path.dirname(INFRA), repo_file)
    folder = os.path.dirname(path)
    top = git(folder, "rev-parse", "--show-toplevel")
    if not top:
        return None, f"{repo_file}: not in a git checkout"
    rel = os.path.relpath(path, top).replace("\\", "/")
    try:
        blob = subprocess.run(["git", "-C", top, "show", f"HEAD:{rel}"], capture_output=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        blob = b""
    if not blob:
        return None, f"{rel} is not in {os.path.basename(top)}'s HEAD"
    import hashlib
    return hashlib.md5(blob).hexdigest(), git(top, "log", "-1", "--format=%cs", "--", rel)


def day(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).astimezone().strftime("%Y-%m-%d")


def probe_node(p, s):
    host, path = node_target(p)
    ok, text = s.get("node", {}).get(json.dumps(p, sort_keys=True), (False, "not read"))
    where = f"{host}:{path}"
    if not ok and not text.startswith(("could not", "unknown")):
        return "WARN", f"could not read {where}: {text[:120] or 'no answer'}", []
    if not ok:
        return "WARN", f"{where}: {text}", []
    if "oldest_day" in p:
        days = sorted(d for d in text.split() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d))
        if not days:
            return "WARN", f"{where}: no day folders", []
        old = (NOW.astimezone().date() - dt.date.fromisoformat(days[0])).days
        limit = p.get("max_days", 15)
        return (("OK" if old <= limit else "WARN"),
                f"{where}: oldest day {days[0]}, {old} days kept (limit {limit}){'' if old <= limit else ': the clean-up has stopped'}", [])
    rows = [ln.split(" ", 2) for ln in text.splitlines() if ln.count(" ") >= 2]
    rows = [r for r in rows if r[0].isdigit()]
    if not rows:
        return "FAIL" if "file_age" in p else "WARN", f"{where}: missing on {host}", []
    mtime, md5, name = max(rows, key=lambda r: int(r[0]))
    if "file_age" in p:
        limit, m = p.get("max_age_min", 60), (NOW.timestamp() - int(mtime)) / 60
        return (("OK" if m <= limit else "FAIL"),
                f"{name} on {host} written {human(m / 60)} ago, on {day(int(mtime))} (limit {human(limit / 60)})", [])
    want, when = repo_blob(p.get("repo_file", ""))
    if want is None:
        return "WARN", f"{where}: {when}", []
    if md5 == want:
        return "OK", f"{name} on {host} is the repo's file (last changed {when})", []
    return ("WARN", f"{name} on {host} is not the repo's file: the repo last changed it on {when}, "
                    f"the copy on {host} is dated {day(int(mtime))}", [])


# ---------------------------------------------------------------- code against what really runs
def is_repo(path):
    return os.path.isdir(os.path.join(path, ".git")) or os.path.isfile(os.path.join(path, ".git"))


def git(path, *args):
    return run(["git", "-C", path, *args])[1].strip()


def images(keys, s):
    """Image tags of the workloads a service's probes found, as they run now."""
    out = set()
    for k in keys:
        spec = s["k8s"][k]["spec"]
        pod = (spec.get("jobTemplate", {}).get("spec", {}).get("template", {}).get("spec")
               or spec.get("template", {}).get("spec", {}))
        out.update(c.get("image", "") for c in pod.get("containers", []))
    return sorted(out)


def code_check(svc, s, keys):
    """How the PC's repo compares with what runs, by the service's code.version_check:
      (default) image: the code is built into the image; compare the image tag (a date or a commit) with the
                repo's current branch (HEAD), never other branches.
      checkout <ssh-host>:<path>: the service runs from a git checkout there; compare its HEAD with the PC's HEAD
                (a path ending in a folder of checkouts is matched per repo by folder name, for repo globs like fm-*).
      none ...: no automatic comparison (e.g. code pushed as files); only uncommitted changes are reported.
    code.libs: library repos built into the image (e.g. bgg-core), always compared the image way.
    code.not_in_image: files the service fetches itself at start-up; commits that change only them are not counted.
    Every repo: commits on its branch not pushed to origin (its upstream, or origin/<branch>)."""
    code = svc.get("code") or {}
    if not isinstance(code, dict):
        return None
    glob = __import__("glob").glob
    how = str(code.get("version_check") or "image").strip()
    def repos(entry):
        pat = str(entry or "").split(" (")[0].strip()
        return [p for p in (glob(pat) if "*" in pat else [pat]) if pat and is_repo(p)]

    pattern = str(code.get("repo") or "").split(" (")[0].strip()
    own = repos(code.get("repo"))
    todo = [(p, how) for p in own] + [(p, "image") for lib in code.get("libs") or [] for p in repos(lib)]
    if not todo:
        return None
    # Commits that change only README.md (e.g. its "Where it runs" section, scripts/readmes.py), .gitignore or
    # .github/ (GitHub's workflows) don't count: none of them changes what is built or what runs.
    code_only = ["--", ".", ":(exclude)README.md", ":(exclude).gitignore", ":(exclude).github"]
    # Nor do files the service fetches itself at start-up (code.not_in_image, e.g. unmatched's weekly stats).
    code_only += [f":(exclude){f}" for f in (code.get("not_in_image") or [])]
    notes = []
    for path, check in todo:
        label = os.path.basename(path) + ": " if len(todo) > 1 else ""
        n_dirty = len([x for x in git(path, "status", "--porcelain").splitlines() if x.strip()])
        unpushed = git(path, "rev-list", "--count", "@{upstream}..HEAD")
        if not unpushed.isdigit():   # no upstream set: compare with origin's branch of the same name
            branch = git(path, "branch", "--show-current")
            unpushed = git(path, "rev-list", "--count", f"origin/{branch}..HEAD") if branch else ""
        if unpushed.isdigit() and unpushed != "0":
            notes.append(f"{label}{unpushed} commit(s) not pushed to origin")
        if check.startswith("checkout "):
            host, _, where = check.split(None, 1)[1].partition(":")
            remote = where if len(own) == 1 else f"{where.rstrip('/')}/{os.path.basename(path)}"
            rc, out, _ = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", host,
                              f"git -C '{remote}' rev-parse HEAD 2>/dev/null"])
            there, here = out.strip(), git(path, "rev-parse", "HEAD")
            if rc == 0 and there and there != here:
                # Same rule as for images: commits that change only README.md, .gitignore or .github/ don't count.
                ahead = git(path, "rev-list", "--count", f"{there}..HEAD", *code_only)
                behind = git(path, "rev-list", "--count", f"HEAD..{there}", *code_only)
                if ahead not in ("", "0") or behind not in ("", "0"):
                    notes.append(f"{label}runs {there[:7]}; the PC is {ahead or '?'} commit(s) ahead"
                                 + (f", {behind} behind" if behind not in ("", "0") else ""))
        elif check == "image":
            tags = {i.rsplit(":", 1)[-1] for i in images(keys, s)}
            for t in sorted(tags):
                if re.fullmatch(r"[0-9a-f]{7,40}", t) and git(path, "cat-file", "-t", t) == "commit":
                    newer = git(path, "rev-list", "--count", f"{t}..HEAD", *code_only)
                elif re.match(r"\d{4}-\d{2}-\d{2}", t):
                    # A tag with a build time (unmatched's 2026-11-22-1252) counts commits after that minute, read in
                    # the PC's time zone (deploy.sh's `date` gave Paris time: the image was created 11:53 UTC); a date
                    # alone (2026-11-22, 2026-11-22b) only those after its day, so a same-day commit goes unseen.
                    hm = re.fullmatch(r"(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})", t)
                    after = f"{hm[1]} {hm[2]}:{hm[3]}" if hm else f"{t[:10]} 23:59"
                    newer = git(path, "rev-list", "--count", "HEAD", f"--after={after}", *code_only)
                else:
                    continue
                if newer not in ("", "0"):
                    notes.append(f"{label}{newer} commit(s) on {git(path, 'branch', '--show-current') or 'HEAD'} newer than the image ({t})")
        if n_dirty:
            notes.append(f"{label}{n_dirty} uncommitted change(s)")
    return {"repo": pattern, "check": how.split(" (")[0], "notes": notes}


LIFECYCLES = {"production", "experimental", "deprecated"}
OWNERS = {"free-motion", "games-web", "cats-mail", "platform", "secretary", "tech-lead"}  # the agents; services.yaml header


def catalog_problems(services):
    """The catalog's own fields: every entry has a system, a known owner and a known lifecycle, and depends_on names entries."""
    names, out = {svc["name"] for svc in services}, []
    for svc in services:
        n = svc["name"]
        if not svc.get("system"):
            out.append(f"{n}: no system")
        if svc.get("owner") not in OWNERS:
            out.append(f"{n}: owner {svc.get('owner')!r} is not one of {', '.join(sorted(OWNERS))}")
        if svc.get("lifecycle") not in LIFECYCLES:
            out.append(f"{n}: lifecycle {svc.get('lifecycle')!r} is not one of {', '.join(sorted(LIFECYCLES))}")
        out += [f"{n}: depends_on {d!r} is not an entry" for d in svc.get("depends_on") or [] if d not in names]
    return out


# ---------------------------------------------------------------- main
def main():
    as_json, quiet = "--json" in sys.argv, "--quiet" in sys.argv
    services = yaml.safe_load(open(os.path.join(INFRA, "services.yaml"), encoding="utf-8"))
    s = gather()
    s["node"] = node_reads(services)
    covered, results = set(), []
    for svc in services:
        rows, keys = [], []
        for p in svc.get("probes") or []:
            sev, msg, ks = probe(p, s)
            rows.append((sev, msg))
            keys += ks
        covered.update(keys)
        worst = max((r[0] for r in rows), key=SEV.get, default="WARN")
        results.append({"name": svc["name"], "status": worst if rows else "WARN",
                        "checks": [{"status": a, "detail": b} for a, b in rows] or [{"status": "WARN", "detail": "no probes"}],
                        "images": images(keys, s),
                        "code": code_check(svc, s, keys)})
    named_docker = {p["docker"] for svc in services for p in (svc.get("probes") or []) if "docker" in p}
    unknown = sorted(k for k in s["k8s"] if k not in covered)
    stopped_docker = sorted(n for n, st in (s["docker"] or {}).items() if n not in named_docker and st == "running")
    report = {"time": NOW.astimezone().strftime("%Y-%m-%d %H:%M"), "services": results,
              "not_in_catalog": unknown + [f"docker/{n}" for n in stopped_docker],
              "catalog_problems": catalog_problems(services), "errors": s["errors"]}
    if as_json:
        print(json.dumps(report, indent=1))
    else:
        counts = {k: sum(r["status"] == k for r in results) for k in SEV}
        print(f"Home services, {report['time']}: {counts['OK']} OK, {counts['WARN']} WARN, {counts['FAIL']} FAIL\n")
        for r in sorted(results, key=lambda r: -SEV[r["status"]]):
            if quiet and r["status"] == "OK":
                continue
            print(f"{r['status']:<4}  {r['name']}")
            for c in r["checks"]:
                if not quiet or c["status"] != "OK":
                    print(f"        {'' if c['status'] == 'OK' else c['status'] + ': '}{c['detail']}")
            if r["images"] and not quiet:
                print(f"        runs {', '.join(r['images'])}")
        stale = [(r["name"], r["code"]) for r in results if r["code"] and r["code"]["notes"]]
        if stale:
            print("\nCode on the PC that is not what runs (newer commits, or changes never committed):")
            for n, c in stale:
                print(f"  {n:<18} {'; '.join(c['notes'])}   [{c['repo']}]")
        if report["not_in_catalog"]:
            print("\nRunning but not in services.yaml (add them):")
            for k in report["not_in_catalog"]:
                print("  " + k)
        if report["catalog_problems"]:
            print("\nMistakes in services.yaml:")
            for k in report["catalog_problems"]:
                print("  " + k)
        for e in report["errors"]:
            print("\nCould not check: " + e)
    sys.exit(1 if any(r["status"] == "FAIL" for r in results) or s["errors"] else 0)


if __name__ == "__main__":
    main()
