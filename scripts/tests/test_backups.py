"""The nightly backup script (k8s/apps/backups/backups.yaml), run whole on made-up folders:
python -m pytest scripts/tests/test_backups.py"""
import datetime, json, pathlib, re, shutil, sqlite3, subprocess, sys

import pytest
import yaml

MANIFEST = pathlib.Path(__file__).parents[2] / "k8s/apps/backups/backups.yaml"
START = datetime.date(2026, 1, 1)


def day(n): return str(START + datetime.timedelta(days=n))


def make_db(path, rows=2000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    c = sqlite3.connect(path)
    c.execute("create table t (id integer primary key, x text)")
    c.executemany("insert into t (x) values (?)", [("row " * 20,)] * rows)
    c.commit(); c.close()


SMALL_DISK = """import os, shutil, types
shutil.disk_usage = lambda _: types.SimpleNamespace(free={room} - sum(
    os.path.getsize(os.path.join(r, f)) for r, _, files in os.walk("{folder}") for f in files))
"""


@pytest.fixture
def box(tmp_path):
    """The mounts of both CronJobs under one temporary folder, and run(mode, day number)."""
    src = tmp_path / "src"
    apps = src / "apps"
    for db in ("cat-weight/cat_data.db", "boardxplorer/db.sqlite3", "boardgamefinder/data/Games.db",
               "bg-taste-match/bgtaste.db"):
        make_db(apps / db)
    make_db(src / "freemotion-hub/hub.db")
    for f in ("apps/unmatched/a.json", "apps/bg-taste-match/captions/a.txt", "apps/email-remove/a.txt",
              "apps/frigate/config/config.yml", "apps/cat-monitor/a.txt", "fm-data/data/freemotion-submissions.tsv",
              "fm-data/data/applications.md", "fm-data/config/a.yml", "fm-home/.gitconfig", "tracking-data/a.json",
              "k3s-token"):
        (src / f).parent.mkdir(parents=True, exist_ok=True)
        (src / f).write_text("made up\n")
    for d in ("src/k3s-storage", "src/k3s-snapshots", "textfile", "backup", "private", "local"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    docs = yaml.safe_load_all(MANIFEST.read_text(encoding="utf-8"))
    code = next(d for d in docs if d["kind"] == "ConfigMap")["data"]["backup.py"]
    code = re.sub(r'(?<=")/(backup|private|local|src|textfile)\b', lambda m: f"{tmp_path}/{m[1]}", code)
    script = tmp_path / "backup.py"

    def run(mode, n, room=None):   # room: the disk is this many bytes, for the nights in backup/acer
        for old in (src / "k3s-snapshots").iterdir(): old.unlink()
        (src / f"k3s-snapshots/etcd-snapshot-{n}").write_bytes(b"s" * 50000)   # a new name every night
        disk = "" if room is None else SMALL_DISK.format(folder=tmp_path / "backup/acer", room=room)
        script.write_text(disk + re.sub(r"(?m)^DAY = .*$", f'DAY = "{day(n)}"', code), encoding="utf-8")
        r = subprocess.run([sys.executable, str(script), mode], capture_output=True, text=True)
        assert "failed" in r.stdout, r.stderr   # it got to its last line
        return r.returncode, json.loads(r.stdout.splitlines()[-1])["failed"], r.stdout
    run.root, run.src = tmp_path, src
    return run


def nights(folder): return sorted(p.name for p in folder.iterdir() if p.is_dir())


def good(folder): return sorted(p.parent.name for p in folder.glob("*/good.json"))


def test_a_week_of_emptied_databases_keeps_every_good_night(box):
    acer = box.root / "backup/acer"
    for n in range(8): assert box("server", n)[0] == 0 and box("acer", n)[0] == 0
    seven = [day(n) for n in range(1, 8)]
    for place in ("backup/acer", "backup/server", "private", "local/server"):
        assert nights(box.root / place) == good(box.root / place) == seven, place
    make_db(box.src / "apps/cat-weight/cat_data.db", rows=0)   # opens, passes its check, and is empty
    for n in range(8, 18):
        code, failed, out = box("acer", n)
        assert code == 1 and failed == ["Acer night checked"], out
        assert "cat-weight/cat_data.db" in out
    assert good(acer) == seven
    assert nights(acer) == seven + [day(n) for n in range(11, 18)]   # and only the newest 7 bad ones


def test_unmarked_nights_stay_until_there_are_seven_good_ones(box):
    old = box.root / "backup/acer"
    for n in range(10): make_db(old / day(n) / "cat-weight/cat_data.db")   # nights from before the marks
    for n in range(10, 17):
        assert len(nights(old)) == n   # all still there
        box("server", n); assert box("acer", n)[0] == 0
    assert good(old) == nights(old) == [day(n) for n in range(10, 17)]   # older than the oldest good one: gone
    box("acer", 17)
    (box.src / "apps/boardxplorer/db.sqlite3").unlink(); box("acer", 18)
    assert len(good(old)) == 7 and nights(old) == good(old) + [day(18)]   # a newer one stays


def test_first_marked_night_is_compared_with_the_one_before(box):
    make_db(box.root / "backup/acer" / day(0) / "cat-weight/cat_data.db", rows=9000)
    code, failed, out = box("acer", 1)
    assert code == 1 and "Acer night checked" in failed and good(box.root / "backup/acer") == []


def test_rows_deleted_without_a_vacuum_are_seen_and_can_be_accepted(box):
    acer = box.root / "backup/acer"
    box("server", 0); assert box("acer", 0)[0] == 0
    c = sqlite3.connect(box.src / "apps/boardxplorer/db.sqlite3"); c.execute("delete from t"); c.commit(); c.close()
    box("server", 1); assert box("acer", 1)[0] == 1
    (acer / "accept-change").touch()
    box("server", 2); assert box("acer", 2)[0] == 0
    assert good(acer) == [day(0), day(2)] and not (acer / "accept-change").exists()


def test_an_empty_folder_is_not_a_backup(box):
    (box.src / "tracking-data/a.json").unlink()
    code, failed, out = box("server", 0)
    assert code == 1 and failed == ["server night checked"] and "no files in it" in out
    assert good(box.root / "backup/server") == [] and good(box.root / "private") == [day(0)]
    code, failed, out = box("acer", 0)   # the Acer keeps a copy of it, not marked good
    assert code == 1 and failed == [f"server night {day(0)} checked on the Acer"]
    assert nights(box.root / "local/server") == [day(0)] and good(box.root / "local/server") == []


def test_a_broken_database_fails_the_night(box):
    db = box.src / "apps/boardgamefinder/data/Games.db"
    box("server", 0); assert box("acer", 0)[0] == 0
    raw = bytearray(db.read_bytes()); raw[8192:12288] = b"\xff" * 4096; db.write_bytes(raw)
    box("server", 1); assert box("acer", 1)[0] == 1
    assert good(box.root / "backup/acer") == [day(0)]


STOPPED_APP = """import os, sqlite3, sys
c = sqlite3.connect(sys.argv[1]); c.execute("pragma journal_mode=wal")
c.execute("create table if not exists t (id integer primary key, k text, x text)")
c.execute("create index if not exists i on t (k)")
for i in range(int(sys.argv[2])):
    c.execute("insert into t (k, x) values (?, ?)", (str(i * 7919 % 1009), "x" * (i * 31 % 900))); c.commit()
    if i % 3 == 0: c.execute("delete from t where id = (select id from t order by k limit 1)"); c.commit()
os.kill(os.getpid(), 9)   # like the hub, which never closes its database: the -wal stays behind
"""


def test_the_written_restore_works_over_a_stopped_app(box, tmp_path):
    live = box.src / "freemotion-hub/hub.db"; live.unlink()
    subprocess.run([sys.executable, "-c", STOPPED_APP, live, "1500"])
    assert box("server", 0)[0] == 0
    copy = box.root / "backup/server" / day(0) / "freemotion-hub/hub.db"
    want = sqlite3.connect(f"file:{copy}?immutable=1", uri=True).execute("select count(*) from t").fetchone()
    subprocess.run([sys.executable, "-c", STOPPED_APP, live, "900"])
    left = [live.with_name(live.name + x) for x in ("-wal", "-shm")]
    assert all(f.exists() for f in left)
    root = MANIFEST.parents[3]
    for f in (MANIFEST, root / "README.md", root / "services.yaml"):   # the three places that say how to restore
        said = re.search(r"Restore: (?:stop|scale) the app.*?copy the file back", re.sub(r"\s*\n(?:# )?", " ", f.read_text(encoding="utf-8")))
        assert said and "-wal" in said[0] and "-shm" in said[0], f.name
    for f in left: f.unlink()
    shutil.copyfile(copy, live)
    c = sqlite3.connect(live)
    assert c.execute("pragma integrity_check").fetchone() == ("ok",)
    assert c.execute("select count(*) from t").fetchone() == want


def used(folder): return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())


def test_a_copy_that_always_fails_keeps_at_most_14_nights(box):
    acer = box.root / "backup/acer"
    make_db(acer / day(0) / "cat-weight/cat_data.db")   # from before the marks
    (box.src / "apps/boardxplorer/db.sqlite3").unlink()
    for n in range(1, 26): assert "boardxplorer" in box("acer", n)[1]
    assert good(acer) == [] and nights(acer) == [day(0)] + [day(n) for n in range(13, 26)]


def test_seven_good_nights_are_reached_with_room_for_five_more(box):
    acer = box.root / "backup/acer"
    for n in range(7): box("acer", n)
    for f in acer.glob("*/good.json"): f.unlink()   # from before the marks
    room = used(acer) // 7 * 12
    for n in range(7, 21):
        had = good(acer); box("acer", n, room)
        assert used(acer) <= room and set(had) - set(good(acer)) <= set(had[:-6])
    assert good(acer) == [day(n) for n in range(14, 21)]


def test_no_good_night_goes_to_make_room(box):
    acer = box.root / "backup/acer"
    for n in range(7): box("acer", n)
    seven = good(acer); assert len(seven) == 7
    (box.src / "apps/boardxplorer/db.sqlite3").unlink()
    for n in range(7, 12):
        box("acer", n, 0)   # not a byte left
        assert good(acer) == seven
    assert nights(acer) == seven + [day(10), day(11)]


def test_an_emptied_database_never_becomes_good_by_waiting(box):
    acer = box.root / "backup/acer"
    for n in range(3): make_db(acer / day(n) / "cat-weight/cat_data.db")   # from before the marks
    make_db(box.src / "apps/cat-weight/cat_data.db", rows=0)
    for n in range(3, 23):
        code, failed, out = box("acer", n)
        assert "Acer night checked" in failed and f"in the {day(0)} copy" in out
    assert good(acer) == [] and day(0) in nights(acer)
    (acer / "accept-change").touch(); box("acer", 23)
    assert good(acer) == [day(23)]


def test_accept_change_does_not_wait_for_a_later_collapse(box):
    acer = box.root / "backup/acer"
    box("server", 0); assert box("acer", 0)[0] == 0
    (acer / "accept-change").touch()   # nothing changed
    box("server", 1); assert box("acer", 1)[0] == 0
    assert not (acer / "accept-change").exists()
    make_db(box.src / "apps/bg-taste-match/bgtaste.db", rows=0)
    box("server", 2); assert box("acer", 2)[1] == ["Acer night checked"]


def test_a_source_that_is_rightly_empty_can_be_accepted_once(box):
    server, acer = box.root / "backup/server", box.root / "backup/acer"
    (box.src / "tracking-data/a.json").unlink()
    (box.src / "apps/lab").mkdir(); c = sqlite3.connect(box.src / "apps/lab/lab.db"); c.execute("pragma user_version=1"); c.close()
    assert "personal-website-tracking-data.tar.gz: no files in it" in box("server", 0)[2]
    assert "lab/lab.db: no tables in it" in box("acer", 0)[2]
    assert good(server) == good(acer) == []
    for place in (server, acer): (place / "accept-change").touch()
    for n in range(1, 4): assert box("server", n)[0] == 0 and box("acer", n)[0] == 0
    assert good(server) == good(acer) == good(box.root / "local/server") == [day(n) for n in range(1, 4)]
    make_db(box.src / "apps/lab/lab.db"); box("server", 4); assert box("acer", 4)[0] == 0   # filled: fine
    make_db(box.src / "apps/bg-taste-match/bgtaste.db", rows=0)   # another one emptied: still refused
    box("server", 5); assert box("acer", 5)[1] == ["Acer night checked"]


def test_frigates_own_clean_up_does_not_stop_good_nights(box):
    db = box.src / "apps/frigate/config/frigate.db"; make_db(db, rows=9000)
    box("server", 0); assert box("acer", 0)[0] == 0
    make_db(db, rows=900); box("server", 1); assert box("acer", 1)[0] == 0
    db.unlink(); box("server", 2); assert "frigate/frigate.db: missing" in box("acer", 2)[2]


def content(night): return {f: (f.stat().st_mtime_ns, f.read_bytes()) for f in night.rglob("*") if f.is_file()}


def test_a_second_try_leaves_a_good_night_as_it_is(box):
    server, private, acer, local = (box.root / x for x in ("backup/server", "private", "backup/acer", "local/server"))
    box("server", 0); assert box("acer", 0)[0] == 0
    login = box.src / "fm-home/.gitconfig"; login.unlink()   # only the server-only night is bad
    cat = box.src / "apps/cat-weight/cat_data.db"; make_db(cat, rows=100); (acer / "accept-change").touch()
    assert box("server", 1)[1] == ["server-only night checked"]
    stamps = box.root / "textfile"; shutil.rmtree(stamps)   # the Acer's copy of the server's night can't be stamped
    assert len(box("acer", 1)[1]) == 2
    assert good(server) == good(acer) == [day(0), day(1)] and good(private) == good(local) == [day(0)]
    before = content(server / day(1)), content(acer / day(1))
    login.write_text("made up\n"); stamps.mkdir(); cat.unlink()   # a rewrite would now fail
    assert box("server", 1)[0] == 0 and box("acer", 1)[0] == 0
    assert (content(server / day(1)), content(acer / day(1))) == before
    assert good(private) == good(local) == [day(0), day(1)]
    before = content(private / day(1)), content(local / day(1))
    assert box("server", 1)[0] == 0 and box("acer", 1)[0] == 0
    assert (content(private / day(1)), content(local / day(1))) == before


@pytest.mark.parametrize("cut", ["", '{"day": "2026-01-02", "cop', "[]"])
def test_a_good_json_cut_short_is_not_a_good_night(box, cut):
    server = box.root / "backup/server"
    for n in range(2): assert box("server", n)[0] == 0
    (server / day(1) / "good.json").write_text(cut)
    assert box("acer", 1)[1] == [f"server night {day(1)} checked on the Acer"]
    for n in range(2, 5): assert box("server", n)[0] == 0   # compared with the good night before it
    (server / day(4) / "good.json").write_text(cut); assert box("server", 4)[0] == 0   # tonight's own is made anew
    assert [json.loads((server / day(n) / "good.json").read_text())["day"] for n in (0, 2, 3, 4)] == [day(n) for n in (0, 2, 3, 4)]


def test_a_night_dated_in_the_future_is_left_out(box):
    server, local = box.root / "backup/server", box.root / "local/server"
    box("server", 0); box("acer", 0)
    box("server", 1500); box("acer", 1500)   # the clock was wrong for one night
    for n in range(1, 10): assert box("server", n)[0] == 0 and box("acer", n)[0] == 0
    seven = [day(n) for n in range(3, 10)] + [day(1500)]
    assert good(server) == good(local) == good(box.root / "backup/acer") == seven


def test_a_copy_cut_short_does_not_stay_on_the_acer(box):
    local = box.root / "local/server"
    make_db(local / f"{day(0)}.part" / "freemotion-hub/hub.db")
    box("server", 1); assert box("acer", 1)[0] == 0
    assert nights(local) == [day(1)]


def test_an_old_night_that_can_t_be_read_does_not_stop_the_backup(box):
    old = box.root / "backup/acer" / day(0); old.mkdir(parents=True)
    (old / "cat-weight.tar.gz").symlink_to("gone")   # its size can't be read, like a file on a damaged disk
    box("server", 1); assert box("acer", 1)[0] == 0
