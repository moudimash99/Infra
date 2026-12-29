"""deals.machaka.net against a small BoardGameFinder folder built here: what counts as new and cheap, the games list,
the picture rule, and every page rendering. Run: PYTHONPATH=. python -m pytest -q tests/test_deals.py (from lab/)."""
import csv
import datetime as dt
import json
import sqlite3
import time

import pytest

from app.config import TZ
from app.sources import Reading, bgf

NOW = dt.datetime.now(TZ)


def paris(hours_ago):
    return (NOW - dt.timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S.%f")


class Fixed:
    """Stands in for a source: always this reading."""
    def __init__(self, data):
        self.data = data

    def get(self, *args):
        return Reading(True, self.data, "", time.time())


@pytest.fixture
def bgf_dir(tmp_path, monkeypatch):
    """Games.db with two games: Ark (BGG 1) with four live copies, Bundle Game (BGG 2) with a lot to judge."""
    (tmp_path / "Output").mkdir()
    db = sqlite3.connect(tmp_path / "Games.db")
    db.executescript("""
        CREATE TABLE BGG_Games (ID, Rank, Name, URL, French_Name, Year, Produced, Is_Legacy, Image_URL);
        CREATE TABLE Game_main_page_link (BG_Id, Link, Language, Name, Announcments, Automatic, Ignore, Verified,
                                          Is_Expansion, Image_URL);
        CREATE TABLE Post (BG_ID, Link, Price, Is_Online, Date_Last_Viewed, Ignore, Post_Date, Is_Extension, Is_Bundle,
                           Is_Special_Edition, Condition, Ad_Language, Can_Ship, Listing_Text, First_Seen, Alerted_At,
                           Postcode, Location, Seller_Description);
        CREATE TABLE Price_History (Link, Price, Date);
    """)
    db.execute("INSERT INTO BGG_Games VALUES (1, 12, 'Ark', 'https://boardgamegeek.com/boardgame/1', 'Arche', 2021, 1, 0, '')")
    db.execute("INSERT INTO BGG_Games VALUES (2, 300, 'Bundle Game', '', NULL, 2015, 1, 0, '')")
    for bg, name in ((1, "Ark"), (2, "Bundle Game"), (3, "Nothing For Sale")):
        db.execute("INSERT INTO Game_main_page_link VALUES (?, ?, 'English', ?, 0, 1, 0, 1, 0, '')",
                   (bg, f"https://www.okkazeo.com/jeux/view/{bg}/x", name))
    posts = [  # link, game, price, hours since first seen, bundle, extension
        ("a-cheap", 1, 20.0, 1, 0, 0), ("a-tiny-saving", 1, 34.0, 2, 0, 0), ("a-unvalued", 1, 40.0, 3, 0, 0),
        ("a-old", 1, 30.0, 60, 0, 0), ("a-parts", 1, 5.0, 100, 0, 1), ("b-lot", 2, 90.0, 5, 1, 0)]
    for link, bg, price, h, bundle, ext in posts:
        db.execute("""INSERT INTO Post (BG_ID, Link, Price, Is_Online, Ignore, Post_Date, Is_Extension, Is_Bundle,
                      Is_Special_Edition, Condition, Ad_Language, Can_Ship, Listing_Text, First_Seen, Location)
                      VALUES (?, ?, ?, 1, 0, ?, ?, ?, 0, 'etat_excellent', 'VF', 1, 'Jeu', ?, 'Toulouse (31000)\n01/11/2026')""",
                   (bg, f"https://www.okkazeo.com/annonces/{link}", price, paris(h)[:10] + " 00:00:00", ext, bundle, paris(h)))
    # a drop: 'a-unvalued' was 48 two checks ago
    db.execute("INSERT INTO Price_History VALUES ('https://www.okkazeo.com/annonces/a-unvalued', 48, ?)", (paris(50),))
    db.execute("INSERT INTO Price_History VALUES ('https://www.okkazeo.com/annonces/a-unvalued', 40, ?)", (paris(1),))
    db.execute("INSERT INTO Post (BG_ID, Link, Price, Is_Online, Ignore, Date_Last_Viewed, Condition, First_Seen) "
               "VALUES (1, 'https://www.okkazeo.com/annonces/a-sold', 26, 0, 0, ?, 'neuf_cello', ?)", (paris(30), paris(400)))
    db.commit()
    db.close()
    cols = ["Name", "Price", "Net", "Edge", "Baseline", "Sold_Comps", "Condition", "Language", "Bundle", "Ships", "Link",
            "Post_Date", "BG_ID"]
    rows = [["Ark", "20.00", "12.00", "20.00", "40.00", "3", "etat_excellent", "VF", "", "yes",
             "https://www.okkazeo.com/annonces/a-cheap", "2026-11-09", "1"],
            ["Ark", "34.00", "0.40", "6.00", "40.00", "3", "etat_excellent", "VF", "", "yes",
             "https://www.okkazeo.com/annonces/a-tiny-saving", "2026-11-09", "1"]]
    for name, keep in (("scored.csv", rows), ("deals.csv", rows[:1])):
        with open(tmp_path / "Output" / name, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(cols)
            w.writerows(keep)
    (tmp_path / "Output" / "review_pending.json").write_text(json.dumps(
        [{"link": "https://www.okkazeo.com/annonces/b-lot", "price": 90, "bg_id": 2}]), encoding="utf-8")
    monkeypatch.setattr(bgf, "BGF_DIR", str(tmp_path))
    monkeypatch.setattr(bgf, "_bgg_picture", lambda bg_id: None)            # no call to BGG from tests
    for s in (bgf.scored, bgf.deals, bgf.new_listings, bgf.new_deals, bgf.drops, bgf.market, bgf.bundles, bgf.games,
              bgf.game, bgf.image_map, bgf.seen):
        s._cache.clear()
    return tmp_path


def test_words():
    assert bgf.cond("etat_excellent") == "Excellent" and bgf.cond("abime") == "Damaged" and bgf.cond("") == ""
    assert bgf.edition("VF") == "French" and bgf.edition(None) == ""
    now = NOW.timestamp()
    assert bgf.age(now, now) == "today" and bgf.age(now - 86400, now) == "yesterday"
    assert bgf.age(now - 5 * 86400, now) == "5 days ago" and bgf.age(None) == ""
    assert bgf._place("Paris (75013)\n08/11/2026") == "Paris (75013)"


def test_picture_rule(monkeypatch):
    """Okkazeo pictures named after the game page's number are often another game's box: never shown."""
    monkeypatch.setattr(bgf, "_bgg_picture", lambda bg_id: None)
    monkeypatch.setattr(bgf, "image_map", Fixed({1: "https://www.okkazeo.com/images/jeux/5576.jpg",
                                                 2: "https://www.okkazeo.com/images/jeux/65e8782c41eab3.69816426.jpg"}))
    assert bgf.image_url(1) is None
    assert bgf.image_url(2).endswith("65e8782c41eab3.69816426.jpg")
    monkeypatch.setattr(bgf, "_bgg_picture", lambda bg_id: "https://cf.geekdo-images.com/x__original/img/y=/0x0/pic1.jpg")
    assert bgf.image_url(1).startswith("https://cf.geekdo-images.com/")       # BGG's first


def test_new_and_cheap(bgf_dir):
    day = bgf.new_listings.fn(1)
    assert [x["link"].rsplit("/", 1)[1] for x in day["cheap"]] == ["a-cheap"]          # a 0.40 € saving isn't one
    assert {x["link"].rsplit("/", 1)[1] for x in day["rest"]} == {"a-tiny-saving", "a-unvalued", "b-lot"}
    cheap = day["cheap"][0]
    assert cheap["net"] == 12 and cheap["saving_pct"] == 30 and cheap["place"] == "Toulouse (31000)"
    assert bgf.new_listings.fn(3)["total"] == 5                                        # the 60-hour-old one too


def test_new_in_the_evening(bgf_dir):
    """Pages are read by day and taken in at 04:30: at 21:00 the newest one is over 24 hours old. Yesterday's new ads
    stay "new" until the next night's, but not for days when nothing is taken in any more."""
    def shift(hours):       # the newest page read `hours` ago, one new ad seen three hours before it
        db = sqlite3.connect(bgf_dir / "Games.db")
        db.execute("DELETE FROM Price_History")
        db.execute("INSERT INTO Price_History VALUES ('x', 40, ?)", (paris(hours),))
        db.execute("UPDATE Post SET First_Seen = ?", (paris(1000),))
        db.execute("UPDATE Post SET First_Seen = ? WHERE Link LIKE '%a-cheap'", (paris(hours + 3),))
        db.commit()
        db.close()
        return bgf.new_listings.fn(1)["total"], bgf.market.fn()["n_new"]
    assert shift(26) == (1, 1)
    assert shift(24 * 5) == (0, 0)


def test_new_before_scored_exists(bgf_dir):
    """Until BoardGameFinder writes scored.csv, everything new is listed, nothing called cheap."""
    (bgf_dir / "Output" / "scored.csv").unlink()
    bgf.scored._cache.clear()
    day = bgf.new_listings.fn(1)
    assert not day["available"] and day["cheap"] == [] and len(day["rest"]) == 4


def test_games_and_game(bgf_dir):
    games = {g["bg_id"]: g for g in bgf.games.fn()}
    ark = games[1]
    assert ark["live"] == 5 and ark["cheapest"] == 20 and ark["typical"] == 32       # the 5 € parts don't count
    assert ark["usual"] == 40 and ark["under"] == 38 and games[3]["live"] == 0
    g = bgf.game.fn(1)
    assert g["cheapest"] == 20 and g["usual"] == 40 and len(g["listings"]) == 5
    assert [x["price"] for x in g["gone"]] == [26]
    assert bgf.game.fn(999) is None


def test_ignored_ads_are_left_out_everywhere(bgf_dir):
    """Post.Ignore: ads BoardGameFinder is told to leave out. A game's page must agree with the games list."""
    db = sqlite3.connect(bgf_dir / "Games.db")
    db.execute("""INSERT INTO Post (BG_ID, Link, Price, Is_Online, Ignore, First_Seen)
                  VALUES (1, 'another-game', 9, 1, 1, ?)""", (paris(300),))
    db.execute("INSERT INTO Price_History VALUES ('another-game', 15, ?)", (paris(50),))
    db.execute("INSERT INTO Price_History VALUES ('another-game', 9, ?)", (paris(1),))
    db.commit()
    db.close()
    ark, g = next(x for x in bgf.games.fn() if x["bg_id"] == 1), bgf.game.fn(1)
    assert g["cheapest"] == ark["cheapest"] == 20 and len(g["listings"]) == ark["live"] == 5
    assert min(h["low"] for h in g["history"]) == 40 and g["low30"] == 40
    assert "another-game" not in [d["link"] for d in bgf.drops.fn(3)]


def test_an_unreadable_date_is_not_a_recent_sale(bgf_dir):
    """66 old ads have a date like '58:55.6' (Games.db, 29 December), which sorts after every real one."""
    db = sqlite3.connect(bgf_dir / "Games.db")
    db.execute("""INSERT INTO Post (BG_ID, Link, Price, Is_Online, Ignore, Date_Last_Viewed, First_Seen)
                  VALUES (1, 'years-ago', 9, 0, 0, '58:55.6', '58:55.6')""")
    db.commit()
    db.close()
    assert [x["price"] for x in bgf.game.fn(1)["gone"]] == [26]


def test_bundles_and_drops(bgf_dir):
    b = bgf.bundles.fn()
    assert b["items"][0]["kind"] == "Bundle" and b["kinds"] == {"Bundle": 1}
    drops = bgf.drops.fn(3)
    assert len(drops) == 1 and drops[0]["before"] == 48 and drops[0]["off_pct"] == 17


def test_checked_is_the_night_run(bgf_dir, monkeypatch):
    """'Checked' comes from the 04:30 run's last cycle line, with how many games it read; without the file it falls
    back to the newest price row."""
    m = bgf.market.fn()
    assert m["last_scrape"] and m["games_read"] is None
    (bgf_dir / "fetch").mkdir()
    at = (NOW - dt.timedelta(hours=40)).strftime("%Y-%m-%d %H:%M:%S")
    (bgf_dir / "fetch" / "cycles.jsonl").write_text(
        json.dumps({"cycle": "old", "parsed_at": "2026-01-01 04:32:00", "games_complete": 9}) + "\n"
        + json.dumps({"cycle": "new", "parsed_at": at, "games_complete": 27}) + "\n", encoding="utf-8")
    m = bgf.market.fn()
    assert m["games_read"] == 27 and abs(m["last_scrape"] - (time.time() - 40 * 3600)) < 5
    from app import site_deals
    assert site_deals._health(Fixed(m).get()) == "stale"
    from starlette.testclient import TestClient
    from app import store
    monkeypatch.setattr(store, "LAB_DB", str(bgf_dir / "lab.db"))
    store.init()
    monkeypatch.setattr(bgf, "run", Fixed({"steps": [], "detail": None, "deal_log": [], "runs": [], "cron": None}))
    client = TestClient(site_deals.app)
    for path in ["/", "/status"]:
        r = client.get(path)
        assert r.status_code == 200 and "27 of " in r.text and "games read" in r.text, path


def test_half_a_cycle_line_is_skipped(bgf_dir):
    """A run stopped while writing its line: "checked" stays the last night that read pages (it became the newest
    price row, so 40 hours old looked fresh)."""
    (bgf_dir / "fetch").mkdir()
    at = (NOW - dt.timedelta(hours=40)).strftime("%Y-%m-%d %H:%M:%S")
    (bgf_dir / "fetch" / "cycles.jsonl").write_text(
        json.dumps({"cycle": "a", "parsed_at": at, "games_complete": 27}) + '\n{"cycle": "b", "parsed_', encoding="utf-8")
    m = bgf.market.fn()
    assert m["games_read"] == 27 and abs(m["last_scrape"] - (time.time() - 40 * 3600)) < 5


def test_half_written_bundles_are_not_none(bgf_dir, monkeypatch):
    """review_pending.json is written in place: caught half-way, the page keeps the bundles it had and says so."""
    from starlette.testclient import TestClient
    from app import site_deals, store
    monkeypatch.setattr(store, "LAB_DB", str(bgf_dir / "lab.db"))
    store.init()
    monkeypatch.setattr(bgf, "run", Fixed({"steps": [], "detail": None, "deal_log": [], "runs": [], "cron": None}))
    monkeypatch.setattr(bgf.bundles, "ttl", 0)
    pending = bgf_dir / "Output" / "review_pending.json"
    client, whole = TestClient(site_deals.app), pending.read_text(encoding="utf-8")
    pending.write_text(whole[:30], encoding="utf-8")
    first = client.get("/").text                                         # nothing read yet
    assert "Couldn&#39;t read the bundles" in first and "Nothing to judge" not in first
    pending.write_text(whole, encoding="utf-8")
    assert "annonces/b-lot" in client.get("/bundles").text
    pending.write_text(whole[:30], encoding="utf-8")
    for path in ("/", "/bundles"):
        text = client.get(path).text
        assert "annonces/b-lot" in text and "Showing the last good read" in text, path


def test_pages_render(bgf_dir, tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_deals, store, summary
    monkeypatch.setattr(store, "LAB_DB", str(tmp_path / "lab.db"))
    store.init()
    run = {"steps": [{"key": k, "label": label, "critical": c, "llm": k in bgf.LLM_STEPS, "failures": 0}
                     for k, label, c in bgf.STEPS],
           "detail": {"steps": [{"at": "2026-11-10 07:00:01", "label": "Scraping prices", "key": "price_finder",
                                 "failed": False, "code": None, "errors": []},
                                {"at": "2026-11-10 07:50:00", "label": "Classifying listings with the LLM",
                                 "key": "classify_postings_with_llm", "failed": True, "code": 1,
                                 "errors": ["fm: fm-llm unreachable at http://192.168.1.116:8792"]}]},
           "deal_log": [], "runs": [{"name": "boardgamefinder-1", "start": time.time() - 3600,
                                     "end": time.time() - 100, "state": "ok"}], "cron": None}
    monkeypatch.setattr(bgf, "run", Fixed(run))
    client = TestClient(site_deals.app)
    for path in ["/", "/new", "/new?days=7", "/drops", "/bundles", "/bundles?kind=Bundle", "/games",
                 "/games?q=ark&sort=price", "/games?show=all&sort=name&p=9", "/game/1", "/game/2", "/status"]:
        r = client.get(path)
        assert r.status_code == 200, path
        assert "Traceback" not in r.text and 'data-site="deals"' in r.text, path
    home = client.get("/").text
    assert "Best deals right now" in home and "Save 12 €" in home and "/img/1-m.jpg" in home
    assert "Waiting for fm-llm" in client.get("/status").text
    assert client.get("/game/999").status_code == 404
    assert client.get("/file/nope").status_code == 404
    tiles = summary.deals()
    assert tiles["deals"] == "1" and tiles["new"] == "1" and tiles["bundles"] == "1"


def test_only_a_finished_run_went_through(bgf_dir, monkeypatch):
    """A run that is still going, was stopped, or left no log has not put "every step" through, and another run's
    steps are not its own."""
    from starlette.testclient import TestClient
    from app import site_deals, store
    from app.sources import k8s
    monkeypatch.setattr(store, "LAB_DB", str(bgf_dir / "lab.db"))
    store.init()
    step = {"at": "2026-11-10 07:00:01", "label": "Scraping prices", "key": "price_finder", "failed": False,
            "code": None, "errors": []}
    client = TestClient(site_deals.app)

    def home(state, detail):
        monkeypatch.setattr(bgf, "run", Fixed({"steps": [], "deal_log": [], "cron": None, "detail": detail,
                                               "runs": [{"name": "b-2", "start": time.time() - 600, "end": None, "state": state}]}))
        return client.get("/").text
    every = "Every step went through"
    assert every in home("ok", {"steps": [step]})
    assert "Running now" in home("running", {"steps": [step]}) and every not in home("running", {"steps": [step]})
    assert "It stopped before its end" in home("failed", {"steps": [step]}) and every not in home("failed", None)
    assert "No step log saved" in home("ok", None) and every not in home("ok", None)
    monkeypatch.undo()

    monkeypatch.setattr(store, "LAB_DB", str(bgf_dir / "lab.db"))
    monkeypatch.setattr(bgf, "BGF_DIR", str(bgf_dir))
    store.save_log({"uid": "u1", "name": "boardgamefinder-1", "cronjob": "boardgamefinder"}, {"steps": [step]}, "")
    monkeypatch.setattr(k8s, "runs_of", lambda cj: [{"name": "boardgamefinder-2", "state": "failed"}])
    monkeypatch.setattr(k8s, "pods_of_job", lambda job: [])
    monkeypatch.setattr(k8s, "jobs", Fixed({}))
    assert bgf.run.fn()["detail"] is None
    monkeypatch.setattr(k8s, "runs_of", lambda cj: [{"name": "boardgamefinder-1", "state": "ok"}])
    assert bgf.run.fn()["detail"]["steps"] == [step]


def test_open_name_shows_deals_only(bgf_dir, tmp_path, monkeypatch):
    """Deals without a login (access.DEALS_OPEN_HOSTS): the deal pages, never Status, the run's files or other sites."""
    from starlette.applications import Starlette
    from starlette.routing import Host
    from starlette.testclient import TestClient
    from app import access, site_deals, store
    monkeypatch.setattr(store, "LAB_DB", str(tmp_path / "lab.db"))
    store.init()
    monkeypatch.setattr(bgf, "run", Fixed({"steps": [], "detail": None, "deal_log": [], "runs": [], "cron": None}))
    access.DEALS_OPEN_HOSTS.add("deals-open.test")
    try:
        o = TestClient(access.AccessGate(Starlette(routes=[Host("deals-open.test", app=site_deals.app)])),
                       base_url="https://deals-open.test")
        for path in ["/", "/new", "/drops", "/bundles", "/games", "/game/1"]:
            r = o.get(path, follow_redirects=False)
            assert r.status_code == 200, path
            assert 'href="/status"' not in r.text and "/file/" not in r.text and "Other sites" not in r.text, path
        for path in ["/status", "/file/digest", "/file/bundle-review", "/api/summary/deals", "/static/../access.py"]:
            assert o.get(path, follow_redirects=False).status_code == 404, path
        # any other name still needs the login
        closed = TestClient(access.AccessGate(Starlette(routes=[Host("deals.machaka.net", app=site_deals.app)])),
                            base_url="https://deals.machaka.net")
        assert closed.get("/", follow_redirects=False).status_code in (302, 403)
    finally:
        access.DEALS_OPEN_HOSTS.discard("deals-open.test")


# --- how fresh: Output/run_status.json (BoardGameFinder's run_status.py) and each ad's last sighting ---

def status_file(folder, hours_ago=2, **change):
    """A made-up run_status.json: a normal day, a full round in 18 days."""
    status = {"night": str(NOW.date()), "written_at": paris(hours_ago)[:19], "state": "full", "game_pages": 63,
              "game_pages_due": 58, "games_read": 41, "why": [], "bad_nights": 0,
              "coverage": {"games": 687, "pages": 1149, "never_read": 0, "oldest_days": 17, "median_days": 9,
                           "pages_a_day": 63.4, "days_for_all": 18.0},
              "searches_unreadable_since": None, "deals": 15, "new": 4, "mail": "deals", **change}
    (folder / "Output" / "run_status.json").write_text(json.dumps(status), encoding="utf-8")


def seen_days_ago(folder, link, days):
    db = sqlite3.connect(folder / "Games.db")
    db.execute("UPDATE Post SET Date_Last_Viewed = ? WHERE Link = ?",
               (paris(24 * days), f"https://www.okkazeo.com/annonces/{link}"))
    db.commit()
    db.close()


@pytest.fixture
def pages(bgf_dir, monkeypatch):
    """pages(path) -> its HTML. a-cheap (a best deal) seen today, a-tiny-saving 19 days ago."""
    from starlette.testclient import TestClient
    from app import site_deals, store
    monkeypatch.setattr(store, "LAB_DB", str(bgf_dir / "lab.db"))
    store.init()
    monkeypatch.setattr(bgf, "run", Fixed({"steps": [], "detail": None, "deal_log": [], "runs": [], "cron": None}))
    seen_days_ago(bgf_dir, "a-cheap", 0)
    seen_days_ago(bgf_dir, "a-tiny-saving", 19)
    seen_days_ago(bgf_dir, "a-unvalued", 3)                              # the one price drop
    client = TestClient(site_deals.app)

    def get(path):
        for s in (bgf.seen, bgf.market):
            s._cache.clear()
        r = client.get(path)
        assert r.status_code == 200, path
        return r.text
    return get


def says_nothing_new(pages):
    for path in ["/", "/new", "/drops", "/game/1", "/status"]:
        html = pages(path)
        for words in ("Last run 2 h ago", ">seen ", "May be gone", "How fresh", "full round", "bad one"):
            assert words not in html, (path, words)


def test_normal_day(pages, bgf_dir):
    status_file(bgf_dir)
    home = pages("/")
    assert "41 games read. Every followed game is read once in about 18 days." in home
    assert "seen today" in home and "May be gone" not in home and "bad one" not in home
    assert "Okkazeo · checked" not in home                              # said once, in the line
    game = pages("/game/1")
    assert "seen 19 days ago" in game and game.count("May be gone") == 1      # 19 > 18; a-cheap isn't marked
    seen_days_ago(bgf_dir, "a-tiny-saving", 18)                           # one round exactly: not yet
    assert "May be gone" not in pages("/game/1")
    for path in ["/new?days=7", "/drops"]:
        assert ">seen " in pages(path), path
    status = pages("/status")
    for words in ("How fresh the deals are", "A normal day", "63 game pages read of about 58",
                  "All 687 followed games read in the last 17 days", "A full round takes about 18 days"):
        assert words in status, words


def test_bad_day(pages, bgf_dir):
    status_file(bgf_dir, state="half", game_pages=20, bad_nights=2, why=["Okkazeo refused the fetcher's requests"],
                searches_unreadable_since="cycle-20261212-1000")
    home = pages("/")
    assert "was a bad one: only 20 of about 58 game pages were read (Okkazeo refused the fetcher&#39;s requests), so " \
           "new bargains may be missing. Every followed game is read once in about 18 days." in home
    status = pages("/status")
    assert "2 bad runs in a row" in status and "unreadable since 12 Dec" in status
    status_file(bgf_dir, state="none", game_pages=0)
    assert "was a bad one: no game page was read, so" in pages("/")


def test_failed_run(pages, bgf_dir):
    """A failed run's file can hold little more than the step's name: no round, so nothing is marked."""
    (bgf_dir / "Output" / "run_status.json").write_text(json.dumps(
        {"night": str(NOW.date()), "written_at": paris(2)[:19], "state": "failed",
         "why": ["the step 'price_finder' failed"], "bad_nights": 1}), encoding="utf-8")
    home = pages("/")
    assert "stopped early (the step &#39;Scrape listings&#39; failed), so these deals are from an earlier one." in home
    assert "full round" not in home and "May be gone" not in pages("/game/1")


def test_a_run_cut_off_before_the_deals_is_no_normal_day(pages, bgf_dir):
    """run_status.json is written after the pages are read. BoardGameFinder adds the number of deals at the end of the
    run, and a run that was cut off is not started again by itself: the deals shown are then an earlier night's."""
    status_file(bgf_dir, hours_ago=1, deals=None)
    home = pages("/")
    assert "41 games read. Every followed game" in home and "those below are from an earlier one" in home
    status_file(bgf_dir, hours_ago=6, deals=None)
    home = pages("/")
    assert "stopped early (it was cut off before it ranked the deals), so these deals are from an earlier one." in home
    assert "The run stopped early" in pages("/status")
    status_file(bgf_dir, hours_ago=6, deals=0, new=0, mail=None)         # no deals is an answer
    home = pages("/")
    assert "stopped early" not in home and "those below are" not in home


def test_no_status_file(pages):
    says_nothing_new(pages)


def test_half_written_status_file(pages, bgf_dir):
    for text in ('{"state": "full", "written_at": "20', '[]', '{"state": "full"}'):
        (bgf_dir / "Output" / "run_status.json").write_text(text, encoding="utf-8")
        says_nothing_new(pages)


def test_old_status_file(pages, bgf_dir):
    status_file(bgf_dir, hours_ago=31)
    says_nothing_new(pages)
    status_file(bgf_dir, hours_ago=20)                    # recent, but a later run read pages and did not write it
    (bgf_dir / "fetch").mkdir()
    (bgf_dir / "fetch" / "cycles.jsonl").write_text(
        json.dumps({"parsed_at": paris(1)[:19], "games_complete": 9}), encoding="utf-8")
    assert bgf.run_status() is None
