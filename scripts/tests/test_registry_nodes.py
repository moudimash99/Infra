"""registry_nodes.py against a fake node (no SSH): a dry run changes nothing, --apply writes and restarts once, a second
run is a no-op, and a file that holds something else is left alone unless --replace.
Run: python -m pytest -q scripts/tests"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import registry_nodes as rn  # noqa: E402

WANTED = open(rn.TEMPLATE, encoding="utf-8").read()


class FakeNode:
    """A node's registries.yaml and k3s, in memory. took_it() is true once k3s restarted after the file was written."""
    nodes = {}

    def __init__(self, target, unit, data_dir):
        self.target, self.unit, self.data_dir = target, unit, data_dir
        self.file, self.files, self.restarts, self.active, self.fresh = None, {}, 0, True, False
        FakeNode.nodes[target] = self

    def read(self):
        return self.file

    def unit_active(self):
        return self.active

    def write(self, text, backup):
        if backup:
            self.files[backup] = self.file
        self.file, self.fresh = text, False

    def restart(self):
        self.restarts += 1
        self.fresh = self.file is not None

    def took_it(self):
        return self.fresh


def run(args, setup=None):
    FakeNode.nodes = {}

    def make(target, unit, data_dir):
        n = FakeNode(target, unit, data_dir)
        if setup:
            setup(n)
        return n
    code = rn.main(args, node_for=make, sleep=lambda s: None, wait_s=0)
    return code, next(iter(FakeNode.nodes.values()))


def test_dry_run_changes_nothing(capsys):
    code, node = run(["acer"])
    assert code == 0 and node.file is None and node.restarts == 0
    out = capsys.readouterr().out
    assert "missing; would write:" in out and "Nothing changed (dry run)" in out
    assert node.unit == "k3s-agent" and node.target.endswith("@192.168.1.93") and node.data_dir == "/srv/k3s"


def test_apply_writes_restarts_and_a_second_run_does_nothing(capsys):
    code, node = run(["server", "--apply"])
    assert code == 0 and node.file == WANTED and node.restarts == 1 and node.unit == "k3s"
    assert node.data_dir == "/var/lib/rancher/k3s"
    assert "done:" in capsys.readouterr().out

    def already(n):
        n.file, n.fresh = WANTED, True
    code, node = run(["server", "--apply"], already)
    assert code == 0 and node.restarts == 0
    assert "nothing to change, no restart" in capsys.readouterr().out


def test_same_file_but_k3s_never_restarted_is_reported(capsys):
    def written_not_restarted(n):
        n.file = WANTED
    code, node = run(["acer"], written_not_restarted)
    assert code == 1 and node.restarts == 0
    assert "has not started since the file was written" in capsys.readouterr().out


def test_a_different_file_is_left_alone_without_replace(capsys):
    other = 'mirrors:\n  "docker.io":\n    endpoint: ["https://mirror.example"]\n'

    def has_other(n):
        n.file = other
    code, node = run(["acer", "--apply"], has_other)
    assert code == 1 and node.file == other and node.restarts == 0
    assert "Not touching it" in capsys.readouterr().out
    code, node = run(["acer", "--apply", "--replace"], has_other)
    assert code == 0 and node.file == WANTED and node.restarts == 1
    [(backup, old)] = node.files.items()
    assert backup.startswith(rn.REMOTE + ".bak-") and old == other


def test_nothing_happens_when_k3s_is_down(capsys):
    def down(n):
        n.active = False
    code, node = run(["acer", "--apply"], down)
    assert code == 1 and node.file is None and node.restarts == 0


def test_the_template_names_the_registry_over_http():
    assert f'"{rn.REGISTRY}":' in WANTED and f'"http://{rn.REGISTRY}"' in WANTED


@pytest.mark.parametrize("node", ["server", "acer"])
def test_the_failure_to_take_the_mirror_is_reported_with_the_undo(capsys, node):
    def never_takes(n):
        n.restart = lambda: setattr(n, "restarts", n.restarts + 1)
    code, n = run([node, "--apply"], never_takes)
    assert code == 1 and n.restarts == 1
    out = capsys.readouterr().out
    assert f"FAIL: no {n.data_dir}/agent/etc/containerd/certs.d/192.168.1.116:5000/hosts.toml" in out
    assert f"sudo rm {rn.REMOTE}" in out


def test_the_real_node_checks_its_own_data_folder():
    assert rn.Node(*rn.NODES["acer"]).hosts_toml == "/srv/k3s/agent/etc/containerd/certs.d/192.168.1.116:5000/hosts.toml"
