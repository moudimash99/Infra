"""What the command's exit code does to its item, against a fake queue (no HTTP, no hub): done, a counted try,
failed for good, a heat stop that puts the item back untried and pauses the machine, an interruption, a kind's own
mapping, and the .tmp files a cut-off run leaves. Run: python -m pytest -q gpu-queue/tests"""
import json
import os
import sys
import time

import pytest

import worker
from worker import Gates, run

# Stands in for transcribe_one.py: writes <out>.tmp, then (exit 0 only) renames it to <out>; exits with the code given.
FAKE = """
import os, sys
inp, out, code = sys.argv[1], sys.argv[2], int(sys.argv[3])
open(out + ".tmp", "w").write("{}")
if code == 0 and sys.argv[4:] != ["no-output"]:
    os.replace(out + ".tmp", out)
sys.exit(code)
"""


class FakeQueue:
    """The hub's side, faked: lends the items given in order, serves a small input, records every call."""

    def __init__(self, *keys):
        self.items = [{"id": n, "kind": "whisper", "key": k, "lease": f"L{n}", "attempt": 1}
                      for n, k in enumerate(keys, 1)]
        self.calls = []

    def claim(self, worker_name, kinds, newest_first):
        return self.items.pop(0) if self.items else None

    def call(self, method, path, body=None, lease=None, raw=False, to_file=None):
        self.calls.append((path.rsplit("/", 1)[-1], body))
        if to_file:
            with open(to_file, "wb") as f:
                f.write(b"audio")
            return path.split("/")[2] + ".m4a"
        if method == "PUT":
            return {"ok": True, "kept_existing": False}
        return {}

    def ends(self):
        """The call that ended each item: ("result", None), ("fail", final) or ("release", reason)."""
        out = []
        for name, body in self.calls:
            if name == "result":
                out.append(("result", None))
            elif name == "fail":
                out.append(("fail", body["final"]))
            elif name == "release":
                out.append(("release", body["reason"]))
        return out


def make_conf(tmp_path, code, *extra, exit_codes=None):
    fake = tmp_path / "fake_transcribe_one.py"
    fake.write_text(FAKE)
    kind = {"command": [sys.executable, str(fake), "{input}", "{output}", str(code), *extra], "output_ext": ".json3"}
    if exit_codes is not None:
        kind["exit_codes"] = exit_codes
    return {**worker.DEFAULTS, "hub": "http://unused", "worker": "pc-test", "check_s": 0.05, "heartbeat_s": 60,
            "pause_file": str(tmp_path / "pause"), "work_dir": str(tmp_path / "work"), "kinds": {"whisper": kind}}


@pytest.mark.parametrize("code,end,counts", [
    (0, ("result", None), {"done": 2}),
    (1, ("fail", False), {"failed": 2}),                    # counts a try; failed for good after 3 (workqueue.py)
    (2, ("fail", True), {"failed for good": 2}),            # wrong arguments: trying again can't help
    (66, ("fail", True), {"failed for good": 2}),           # the input is missing or empty
    (9, ("fail", False), {"failed": 2}),                    # a code nobody named counts a try, as 1
])
def test_exit_codes_that_end_the_item_and_go_on(tmp_path, code, end, counts):
    q = FakeQueue("a", "b")
    conf = make_conf(tmp_path, code)
    assert run(conf, q, Gates(conf)) == counts
    assert q.ends() == [end, end]


@pytest.mark.parametrize("code", [75, 76])
def test_a_heat_stop_puts_the_item_back_untried_and_pauses_the_machine(tmp_path, code):
    q = FakeQueue("a", "b")
    conf = make_conf(tmp_path, code)
    assert run(conf, q, Gates(conf)) == {"stopped": 1}      # the run ends: b is not claimed
    [(name, reason)] = q.ends()
    assert name == "release" and reason.startswith(f"heat stop (exit {code}), no work until ")
    until = worker.heat_pause_until(conf["work_dir"])
    assert abs(until - (time.time() + 30 * 60)) < 60      # heat_pause_minutes, 30 by default
    why = Gates(conf).why_not(starting=True)
    assert why.startswith("cooling down after a heat stop, until ")
    assert run(conf, q, Gates(conf)) == {}                  # the next run claims nothing
    assert len(q.items) == 1
    assert Gates(conf, wall=lambda: until + 1).why_not(starting=True) is None   # and after the pause, work again


def test_an_interrupted_command_puts_the_item_back_untried_and_ends_the_run(tmp_path):
    q = FakeQueue("a", "b")
    conf = make_conf(tmp_path, 130)
    assert run(conf, q, Gates(conf)) == {"stopped": 1}
    assert q.ends() == [("release", "interrupted (exit 130)")]
    assert worker.heat_pause_until(conf["work_dir"]) is None   # no pause: the next run may work
    assert Gates(conf).why_not(starting=True) is None


def test_exit_0_without_output_counts_a_try(tmp_path):
    q = FakeQueue("a")
    conf = make_conf(tmp_path, 0, "no-output")
    assert run(conf, q, Gates(conf)) == {"failed": 1}
    assert q.ends() == [("fail", False)]
    assert "exit 0, no output" in q.calls[-1][1]["error"]


def test_a_kind_can_change_what_a_code_means(tmp_path):
    q = FakeQueue("a", "b")
    conf = make_conf(tmp_path, 75, exit_codes={"75": "retry", "1": "give-up"})
    assert run(conf, q, Gates(conf)) == {"failed": 2}
    assert q.ends() == [("fail", False), ("fail", False)]
    assert worker.heat_pause_until(conf["work_dir"]) is None
    q = FakeQueue("c")
    conf = make_conf(tmp_path, 1, exit_codes={"1": "give-up"})
    assert run(conf, q, Gates(conf)) == {"failed for good": 1}


def test_exit_action_defaults():
    kind = {}
    assert [worker.exit_action(kind, c) for c in (0, 1, 2, 66, 75, 76, 130, 3221225786, -15, 42)] == [
        "done", "retry", "give-up", "give-up", "pause", "pause", "release", "release", "release", "retry"]
    assert worker.exit_action({"exit_codes": {42: "give-up"}}, 42) == "give-up"   # int or str keys alike


def test_a_bad_action_in_the_config_is_refused(tmp_path):
    path = tmp_path / "w.json"
    path.write_text(json.dumps({"hub": "http://x", "kinds": {"whisper": {"command": ["x"],
                                                                         "exit_codes": {"75": "ignore"}}}}))
    with pytest.raises(SystemExit) as e:
        worker.load_conf(str(path))
    assert "75" in str(e.value) and "ignore" in str(e.value)


def test_tmp_files_left_by_a_cut_off_run_are_deleted(tmp_path):
    conf = make_conf(tmp_path, 1)                            # the command leaves <out>.tmp and fails
    os.makedirs(conf["work_dir"])
    old = os.path.join(conf["work_dir"], "zzz.json3.tmp")      # from a run killed before its cleanup
    open(old, "w").write("half")
    q = FakeQueue("a")
    assert run(conf, q, Gates(conf)) == {"failed": 1}
    left = sorted(os.listdir(conf["work_dir"]))
    assert left == ["a.log", "worker.lock"]                  # neither zzz.json3.tmp nor a.json3.tmp


def test_ctrl_c_on_the_worker_puts_the_item_back_untried(tmp_path):
    fake = tmp_path / "slow.py"
    fake.write_text("import time; time.sleep(30)")
    conf = {**make_conf(tmp_path, 0), "kinds": {"whisper": {"command": [sys.executable, str(fake)],
                                                            "output_ext": ".json3"}}}

    class CtrlC(Gates):
        def why_not(self, starting):
            if not starting:
                raise KeyboardInterrupt
            return super().why_not(starting)
    q = FakeQueue("a")
    t0 = time.monotonic()
    with pytest.raises(KeyboardInterrupt):
        run(conf, q, CtrlC(conf))
    assert time.monotonic() - t0 < 15                       # the command was stopped, not waited for
    assert q.ends() == [("release", "the worker was interrupted")]


def test_inputs_and_outputs_left_by_a_killed_worker_are_deleted_and_nothing_else(tmp_path, capsys):
    conf = make_conf(tmp_path, 0)
    conf["kinds"]["other"] = {"command": ["unused"]}           # no output_ext: run_item writes <key>.out
    work = conf["work_dir"]
    os.makedirs(work)
    gone = ["k1.input", "k2.m4a", "K-3_x.WEBM", "k4.json3", "k5.json3.tmp", "k6.out", "k7.m4a.tmp", "zzz.json3.tmp"]
    kept = ["worker.log", "old.log", "notes.txt", "bad key!.m4a", "k8.json", "readme.md", "x.y.m4a", "k9.json3.bak"]
    for name in gone + kept:
        with open(os.path.join(work, name), "wb") as f:
            f.write(b"x" * 2048)
    with open(os.path.join(work, worker.HEAT_FILE), "w") as f:  # a heat stop that is over: the gate lets it work
        f.write("1\n")
    os.makedirs(os.path.join(work, "d.m4a"))                   # a folder, even one with a leftover's name
    old = time.time() - 5 * 3600
    os.utime(os.path.join(work, "k2.m4a"), (old, old))
    q = FakeQueue("a")
    assert run(conf, q, Gates(conf)) == {"done": 1}
    assert sorted(os.listdir(work)) == sorted(kept + [worker.HEAT_FILE, "d.m4a", "a.log", "worker.lock"])
    out = capsys.readouterr().out
    assert "deleted k2.m4a (0.0 MiB, 5.0 h old)" in out
    assert "deleted 8 leftover files, 0.0 MiB in all" in out


def test_is_leftover_only_takes_the_workers_own_names():
    conf = {"kinds": {"whisper": {"output_ext": ".json3"}, "bare": {"output_ext": "json3"}}}
    s = worker.leftover_suffixes(conf)
    assert ".log" not in s and "json3" not in s and ".json3.tmp" in s and ".out" in s
    for name in ("abc.input", "abc.json3", "abc.opus", "abc.json3.tmp", "a_b-C.mp3"):
        assert worker.is_leftover(name, s), name
    for name in ("worker.lock", "worker.log", "heat-pause", "abc.log", "abcjson3", "a.b.json3", ".json3", "a b.mp3",
                 "x" * 65 + ".mp3", "abc.txt", "abc.json3.part"):
        assert not worker.is_leftover(name, s), name
