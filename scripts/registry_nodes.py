#!/usr/bin/env python3
"""Points one k3s node at the cluster's own registry (Infra#16): writes /etc/rancher/k3s/registries.yaml from
scripts/registries.yaml, then restarts k3s on that node (k3s reads the file only when it starts), so the node can pull
images named 192.168.1.116:5000/<name>:<tag>.

Runs on the PC, over the keyed SSH the PC already has to both nodes (sudo there needs no password; every command
uses sudo -n, so it fails rather than asks). Without --apply it only reads the node and prints what it would change.
Safe to run again: a node whose file already matches is left alone, with no restart.

  python scripts/registry_nodes.py server|acer              show what would change (reads only)
  python scripts/registry_nodes.py acer --apply             write the file, restart k3s-agent, check containerd
  python scripts/registry_nodes.py acer --apply --replace   the same when the node already has a different file
                                                            (it is copied to registries.yaml.bak-<time> first)

Restarting k3s keeps the pods running (their containers outlive it); on the server the API and Flux are away ~20 s.
Run it between Free Motion rounds (burn.mjs off, wait for "FM: DONE", run it, burn.mjs on). Afterwards, prove a pull
on that node: ssh <node> sudo k3s crictl pull 192.168.1.116:5000/<name>:<tag>. docs/registry.md has the whole order.
"""
import argparse
import difflib
import os
import subprocess
import sys
import time

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "registries.yaml")
REMOTE = "/etc/rancher/k3s/registries.yaml"
REGISTRY = "192.168.1.116:5000"
# k3s turns registries.yaml into containerd's per-registry config, <k3s data folder>/agent/etc/containerd/certs.d/
# <registry>/hosts.toml, each time it starts: that file appearing means containerd has the mirror. The Acer's data
# folder is /srv/k3s (its config.yaml, see the README's "The Acer worker"); the server's is k3s's default.
HOSTS_TOML = "{data_dir}/agent/etc/containerd/certs.d/" + REGISTRY + "/hosts.toml"
NODES = {"server": ("moudimash99@192.168.1.116", "k3s", "/var/lib/rancher/k3s"),
         "acer": ("moudimash99@192.168.1.93", "k3s-agent", "/srv/k3s")}
MISSING = "__no_registries_yaml__"


class NodeError(Exception):
    pass


class Node:
    """One node over SSH. Bytes in and out, so Windows never turns the file's line ends into CRLF."""

    def __init__(self, target, unit, data_dir):
        self.target, self.unit = target, unit
        self.hosts_toml = HOSTS_TOML.format(data_dir=data_dir)

    def sh(self, command, stdin=None):
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", self.target, command],
                           input=stdin.encode("utf-8") if stdin is not None else None, capture_output=True,
                           timeout=180, **({} if stdin is not None else {"stdin": subprocess.DEVNULL}))
        dec = lambda b: b.decode("utf-8", "replace").replace("\r\n", "\n")
        return r.returncode, dec(r.stdout), dec(r.stderr)

    def _ok(self, what, command, stdin=None):
        code, out, err = self.sh(command, stdin)
        if code:
            raise NodeError(f"{what}: {(err or out).strip()[:300] or f'exit {code}'}")
        return out

    def read(self):
        """The node's registries.yaml, or None when it has none."""
        out = self._ok(f"reading {REMOTE}",
                       f"sudo -n sh -c 'if [ -e {REMOTE} ]; then cat {REMOTE}; else echo {MISSING}; fi'")
        return None if out.strip() == MISSING else out

    def unit_active(self):
        return self.sh(f"systemctl is-active {self.unit}")[1].strip() == "active"

    def write(self, text, backup):
        steps = ["set -e"]
        if backup:
            steps.append(f"sudo -n cp -p {REMOTE} {backup}")
        steps += ["sudo -n mkdir -p /etc/rancher/k3s", f"sudo -n tee {REMOTE}.new >/dev/null",
                  f"sudo -n chmod 600 {REMOTE}.new", f"sudo -n mv {REMOTE}.new {REMOTE}"]
        self._ok(f"writing {REMOTE}", "; ".join(steps), stdin=text)

    def restart(self):
        self._ok(f"restarting {self.unit}", f"sudo -n systemctl restart {self.unit}")

    def took_it(self):
        """True when the unit runs and containerd has the registry's hosts.toml."""
        out = self.sh(f"systemctl is-active --quiet {self.unit} && sudo -n test -f '{self.hosts_toml}' && echo took-it")[1]
        return out.strip().endswith("took-it")


def indent(text):
    return "".join("    " + line for line in text.splitlines(True))


def main(argv=None, node_for=Node, sleep=time.sleep, wait_s=120):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("node", choices=sorted(NODES))
    ap.add_argument("--apply", action="store_true", help="make the change (default: only show it)")
    ap.add_argument("--replace", action="store_true", help="back up and replace a registries.yaml that holds "
                                                           "something else")
    a = ap.parse_args(argv)
    with open(TEMPLATE, encoding="utf-8") as f:              # text mode: a CRLF checkout still reads as LF
        wanted = f.read()
    target, unit, data_dir = NODES[a.node]
    node = node_for(target, unit, data_dir)
    hosts_toml = HOSTS_TOML.format(data_dir=data_dir)
    print(f"{a.node} ({target}), {REMOTE}:")
    try:
        current = node.read()
        if current == wanted:
            print("  already the same as scripts/registries.yaml: nothing to change, no restart")
            if not node.took_it():
                print(f"  WARN: but containerd has no {hosts_toml}: k3s has not started since the file was written,"
                      f" or {unit} is down. `ssh {target} sudo systemctl restart {unit}` (between Free Motion rounds)")
                return 1
            return 0
        backup = None
        if current is None:
            print("  missing; would write:")
            print(indent(wanted), end="")
        else:
            print("  holds something else; the difference with scripts/registries.yaml:")
            print(indent("".join(difflib.unified_diff(current.splitlines(True), wanted.splitlines(True),
                                                      "on the node", "scripts/registries.yaml"))), end="")
            if not a.replace:
                print("  Not touching it: find out what it is for first. --replace backs it up and writes ours.")
                return 1 if a.apply else 0
            backup = f"{REMOTE}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
            print(f"  would copy it to {backup} first")
        print(f"  then restart {unit} (pods keep running" + ("; the API and Flux are away ~20 s" if a.node == "server"
                                                              else "") + f") and wait for containerd's hosts.toml")
        if not a.apply:
            print("Nothing changed (dry run). Between Free Motion rounds, run it again with --apply.")
            return 0

        if not node.unit_active():
            print(f"  {unit} is not active on {a.node}: changing nothing")
            return 1
        node.write(wanted, backup)
        if node.read() != wanted:
            raise NodeError(f"{REMOTE} does not read back as written")
        print("  written" + (f" (old file: {backup})" if backup else ""))
        node.restart()
        print(f"  {unit} restarted; waiting for containerd to take the mirror")
        end = time.monotonic() + wait_s
        while not node.took_it():
            if time.monotonic() >= end:
                print(f"  FAIL: no {hosts_toml} after {wait_s} s. Look at `ssh {target} sudo journalctl -u {unit}"
                      f" -n 50` (if `ssh {target} sudo k3s crictl pull {REGISTRY}/<name>:<tag>` works anyway, this"
                      f" k3s keeps that file elsewhere and the mirror took). To undo: " + (f"sudo cp -p {backup} {REMOTE}" if backup else f"sudo rm {REMOTE}")
                      + f", then sudo systemctl restart {unit}.")
                return 1
            sleep(5)
        print(f"  done: {a.node} pulls {REGISTRY}/... over plain HTTP. Prove it before any manifest uses it:\n"
              f"    ssh {target} sudo k3s crictl pull {REGISTRY}/<name>:<tag>")
        return 0
    except NodeError as e:
        print(f"  FAIL: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
