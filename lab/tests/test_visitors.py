"""Anyone's matches: BGG's collection XML, the queue, and the pages.
Run from Infra/lab: PYTHONPATH=. python -m pytest -q tests/test_visitors.py"""
import time
import xml.etree.ElementTree as ET

import pytest

from app import store
from app.sources import Reading, taste, visitors

XML = """<items totalitems="3"><item objectid="13" subtype="boardgame"><name>Catan</name>
<stats><rating value="6.5"><average value="7.1"/></rating></stats></item>
<item objectid="822" subtype="boardgame"><stats><rating value="N/A"><average value="7.4"/></rating></stats></item>
<item objectid="31260" subtype="boardgame"><stats><rating value="9"><average value="8.0"/></rating></stats></item></items>"""


class Fixed:
    def __init__(self, data):
        self.data = data

    def get(self, *args):
        return Reading(True, self.data, "", time.time())


def raw_result():
    pts = {str(g): [5 if g % 2 else 2, 3.5, 1.0] for g in range(1, 10)}
    host = {"id": "susd:paul", "name": "paul", "n": 6, "rated": 8, "corr": 0.8, "match": 0.3, "low": 0.2, "high": 0.4,
            "evidence": 6.0, "counts": 0.375, "rres": {str(g): (0.6 if g % 2 else -0.4) for g in range(1, 10)}, "points": pts}
    return {"user": {str(g): [8 if g % 2 else 4, 7, 1] for g in range(1, 7)},
            "ures": {str(g): (1.0 if g % 2 else -1.0) for g in range(1, 7)}, "reviewers": [host]}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "LAB_DB", str(tmp_path / "lab.db"))
    store.init()
    monkeypatch.setattr(visitors, "_q", __import__("queue").Queue())
    monkeypatch.setattr(visitors, "_recent", [])
    monkeypatch.setattr(visitors, "_parsed", {})
    monkeypatch.setattr(visitors, "_start", lambda: None)           # the tests run the queue by hand
    monkeypatch.setattr(taste, "channel_info", Fixed({"susd": {"name": "Shut Up & Sit Down", "url": ""}}))
    return tmp_path


def test_parse_ratings():
    assert visitors.parse_ratings(ET.fromstring(XML)) == {13: 6.5, 31260: 9.0}
    with pytest.raises(visitors.VisitorError, match="no BoardGameGeek user"):
        visitors.parse_ratings(ET.fromstring("<errors><error><message>Invalid username specified</message></error></errors>"))


def test_names():
    assert visitors.valid("moudimash99") and visitors.valid("Tom  Vasel") and visitors.key_of(" Tom  Vasel ") == "tom vasel"
    assert not visitors.valid("") and not visitors.valid("x") and not visitors.valid("<script>") and not visitors.valid("a" * 41)


def test_queue_runs_a_match(lab, monkeypatch):
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5, 31260: 9.0})
    seen = {}
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: seen.setdefault("r", ratings) and raw_result())
    st = visitors.ask("Some Body")
    assert st["state"] == "queued" and visitors.ask("some body")["state"] == "queued"   # same name, one job
    visitors.run(visitors._q.get())
    assert seen["r"] == {13: 6.5, 31260: 9.0}
    st = visitors.status("SOME BODY")
    assert st["state"] == "done" and st["rated"] == 2
    res = visitors.result("some body")
    assert res["username"] == "Some Body" and res["ranked"][0]["id"] == "susd:paul" and res["ranked"][0]["rank"] == 1
    assert visitors.ask("Some Body")["state"] == "done"                                   # reused for a day


def test_queue_errors_in_plain_words(lab, monkeypatch):
    def nobody(name):
        raise visitors.VisitorError("There is no BoardGameGeek user with that name.")
    monkeypatch.setattr(visitors, "fetch_ratings", nobody)
    visitors.ask("ghost99")
    visitors.run(visitors._q.get())
    assert visitors.status("ghost99")["error"] == "There is no BoardGameGeek user with that name."
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {})
    visitors.ask("empty99")
    visitors.run(visitors._q.get())
    assert "hasn't rated" in visitors.status("empty99")["error"]
    monkeypatch.setattr(visitors, "PER_HOUR", 2)
    with pytest.raises(visitors.VisitorError, match="Lots of people"):
        visitors.ask("third99")


def test_pages(lab, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_bgt
    monkeypatch.setattr(taste, "stats", Fixed({"verdicts": 9000, "videos": 1200, "week": 5, "channels": 25}))
    monkeypatch.setattr(taste, "things", Fixed({1: {"name": "Brass", "average": 8, "year": 2018}}))
    monkeypatch.setattr(taste, "host_verdicts", Fixed({"host": {"channel": "susd", "name": "paul"}, "verdicts": [
        {"score": 5, "game": "Brass", "game_name": "Brass", "gid": 1, "video_id": "v1", "title": "Brass", "quote": ""}]}))
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    c = TestClient(site_bgt.app)
    t = c.get("/find").text
    assert "Which board game reviewers share your taste?" in t and "9,000 verdicts" in t
    assert "doesn" in c.get("/find?name=%3Cx%3E").text                      # not a username: said on the page
    r = c.get("/find?name=Some+Body", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/u/Some%20Body"
    t = c.get("/u/Some Body").text
    assert "Finding your reviewers" in t and 'aria-live="polite"' in t and "/u/Some%20Body/status" in t
    visitors.run(visitors._q.get())
    t = c.get("/u/Some Body").text
    assert "Some Body's reviewers" in t and "Your closest match" in t and "/reviewers/susd:paul?u=Some%20Body" in t
    assert "Games your matches love" not in t                  # one recommendation section: Picked for you
    t = c.get("/reviewers/susd:paul?u=Some%20Body").text
    assert "Match with Some Body&#39;s taste" in t and "Some Body's reviewers" in t and "Traceback" not in t
    assert c.get("/u/%3Cx%3E").status_code == 404
    t = c.get("/about").text
    assert "How it works" in t and "38%" in t and "language model" in t


def test_a_match_nobody_works_on_can_be_asked_again(lab, monkeypatch):
    """lab.db can't be written at the moment a match ends (disk full, locked): the row stays "working"."""
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    visitors.ask("bad luck")
    key = visitors._q.get()
    write = visitors._set

    def full(key, **cols):
        if cols["state"] != "working":
            raise __import__("sqlite3").OperationalError("database or disk is full")
        write(key, **cols)
    monkeypatch.setattr(visitors, "_set", full)
    with pytest.raises(Exception, match="full"):                    # the worker logs it and goes on
        visitors.run(key)
    monkeypatch.setattr(visitors, "_set", write)
    with visitors._db() as c:
        c.execute("UPDATE visitors SET asked = asked - 120")
    assert visitors.status("bad luck")["state"] == "error"          # not "comparing your ratings" for ever
    assert visitors.ask("bad luck")["state"] == "queued"
    with visitors._db() as c:
        c.execute("UPDATE visitors SET asked = asked - 120")
    assert visitors.status("bad luck")["state"] == "queued"         # a long queue is not a lost match
    visitors.run(visitors._q.get())
    assert visitors.status("bad luck")["state"] == "done"


def test_visitors_are_forgotten_after_a_day(lab, monkeypatch):
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    visitors.ask("old timer")
    visitors.run(visitors._q.get())
    assert visitors.result("old timer")
    with visitors._db() as c:
        c.execute("UPDATE visitors SET done = done - 2 * 86400, asked = asked - 2 * 86400")
    assert visitors.result("old timer") is None                     # stale results are not shown
    visitors.purge()
    with visitors._db() as c:
        assert c.execute("SELECT COUNT(*) FROM visitors").fetchone()[0] == 0   # ratings and result deleted


def test_open_name_serves_only_the_visitor_pages(lab, monkeypatch):
    """On a name without a login, every owner page is 404 and the public ones carry none of the owner's data."""
    from starlette.applications import Starlette
    from starlette.routing import Host
    from starlette.testclient import TestClient
    from app import access, site_bgt
    access.OPEN_HOSTS.add("open.test")
    try:
        monkeypatch.setattr(taste, "stats", Fixed({"verdicts": 9000, "videos": 1200, "week": 5, "channels": 25}))
        monkeypatch.setattr(taste, "things", Fixed({1: {"name": "Brass", "average": 8, "year": 2018}}))
        monkeypatch.setattr(taste, "host_verdicts", Fixed({"host": {"channel": "susd", "name": "paul"}, "verdicts": [
            {"score": 5, "game": "Brass", "game_name": "Brass", "gid": 1, "video_id": "abcdefghijk", "title": "B", "quote": ""}]}))
        monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
        monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
        visitors.ask("Some Body")
        visitors.run(visitors._q.get())
        gate = access.AccessGate(Starlette(routes=[Host("open.test", app=site_bgt.app)]))
        c = TestClient(gate, base_url="https://open.test")
        r = c.get("/", follow_redirects=False)
        assert r.status_code in (302, 303, 307) and r.headers["location"] == "/find"
        for path in ["/reviewers", "/reviewers/susd:paul", "/games", "/games/1", "/videos", "/v/abcdefghijk",
                     "/pipeline", "/results", "/census", "/search?q=brass", "/img/../pipeline", "/static/../site_bgt.py"]:
            assert c.get(path, follow_redirects=False).status_code == 404, path
        for path in ["/find", "/about", "/u/Some Body", "/reviewers/susd:paul?u=Some%20Body"]:
            r = c.get(path)
            assert r.status_code == 200, path
            t = r.text
            assert taste.USER not in t, path                                  # the owner's name appears nowhere
            for private in ('href="/pipeline"', 'href="/games/', 'href="/v/', 'href="/videos"', "Machaka lab", "lab.machaka.net"):
                assert private not in t, (path, private)
        t = c.get("/reviewers/susd:paul?u=Some%20Body").text
        assert "https://boardgamegeek.com/boardgame/" in t and "https://www.youtube.com/watch?v=abcdefghijk" in t
        r = c.get("/reviewers/susd:paul?u=nobody99", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/u/nobody99"     # never the owner's match instead
    finally:
        access.OPEN_HOSTS.discard("open.test")


def fake_facts():
    games = {1: {"name": "Brass", "year": 2018, "average": 8.0, "n": 50000, "weight": 3.9, "min_p": 2, "max_p": 4,
                 "time": 120, "links": {("category", "Economic"), ("designer", "Martin Wallace")}, "expansion": False},
             2: {"name": "Ark", "year": 2019, "average": 8.1, "n": 40000, "weight": 3.7, "min_p": 1, "max_p": 4,
                 "time": 150, "links": {("category", "Animals"), ("category", "Party Game")}, "expansion": False},
             7: {"name": "Concordia", "year": 2013, "average": 7.9, "n": 30000, "weight": 3.0, "min_p": 2, "max_p": 5,
                 "time": 100, "links": {("category", "Economic")}, "expansion": False},
             8: {"name": "Dixit", "year": 2008, "average": 7.2, "n": 60000, "weight": 1.2, "min_p": 3, "max_p": 6,
                 "time": 30, "links": {("category", "Party Game")}, "expansion": False},
             9: {"name": "Brass: Extra", "year": 2020, "average": 9.5, "n": 500, "weight": 3, "min_p": 2, "max_p": 4,
                 "time": 60, "links": {("category", "Economic")}, "expansion": True},
             **{g: {"name": f"G{g}", "year": 2000, "average": 7, "n": 5000, "weight": 2, "min_p": 2, "max_p": 4,
                    "time": 60, "expansion": False,
                    "links": {("category", "Economic")} if g % 2 else {("category", "Party Game")}} for g in (3, 4, 5, 6)}}
    return {"games": games, "typical": 7.0}

def test_insights_profile_picks_discover(lab, monkeypatch):
    from app.sources import insights
    monkeypatch.setattr(insights, "facts", Fixed(fake_facts()))
    s = taste.build(raw_result(), "x")
    prof = insights.taste_profile(s)
    assert [i["name"] for i in prof["category"]["up"]] == ["Economic"] and prof["category"]["up"][0]["n"] == 3
    assert [i["name"] for i in prof["category"]["down"]] == ["Party Game"]
    picks = insights.for_you(s)
    assert [e["gid"] for e in picks] == [7, 8] and picks[0]["why"][0]["name"] == "Economic"   # 9, an expansion: never
    assert picks[0]["likely"] > picks[1]["likely"] and all(1 <= e["likely"] <= 5 for e in picks)
    assert [e["gid"] for e in insights.for_you(s, players=6)] == [8]
    assert [e["gid"] for e in insights.for_you(s, weight="light")] == [8]
    assert insights.for_you(s, max_time=60)[0]["gid"] == 8
    d = insights.discover(s, min_hosts=1)
    assert d["games"] == 8 and d["gems"] and d["gems"][0]["above"] > 0 and d["overrated"][0]["above"] < 0


def test_new_pages_owner_and_visitor_and_open(lab, monkeypatch):
    from starlette.applications import Starlette
    from starlette.routing import Host
    from starlette.testclient import TestClient
    from app import access, site_bgt
    from app.sources import insights
    monkeypatch.setattr(insights, "facts", Fixed(fake_facts()))
    monkeypatch.setattr(taste, "stats", Fixed({"verdicts": 9000, "videos": 1200, "week": 5, "channels": 25}))
    monkeypatch.setattr(taste, "things", Fixed({1: {"name": "Brass", "average": 8, "year": 2018}}))
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    owner = taste.build(raw_result(), taste.USER)
    owner["at"] = time.time()
    monkeypatch.setattr(taste, "scores", Fixed(owner))
    visitors.ask("Some Body")
    visitors.run(visitors._q.get())
    c = TestClient(site_bgt.app)
    for path in ["/for-you", "/for-you?players=6", "/for-you?weight=light&time=60", "/for-you?weight=bogus&players=99",
                 "/discover", "/for-you?u=Some%20Body", "/discover?u=Some%20Body"]:
        r = c.get(path)
        assert r.status_code == 200 and "Traceback" not in r.text, path
    assert "Concordia" in c.get("/for-you").text and "Dixit" in c.get("/for-you?players=6").text
    assert "Concordia" not in c.get("/for-you?players=6").text and "u=Some%20Body" in c.get("/for-you?u=Some%20Body").text
    assert "Hidden gems" in c.get("/discover").text
    t = c.get("/u/Some Body").text
    assert "Picked for you" not in t and "Your taste profile" in t and "Economic" in t   # For you is in development
    assert c.get("/for-you?u=nobody99", follow_redirects=False).headers["location"] == "/u/nobody99"
    access.OPEN_HOSTS.add("open.test")
    try:
        o = TestClient(access.AccessGate(Starlette(routes=[Host("open.test", app=site_bgt.app)])), base_url="https://open.test")
        assert o.get("/for-you", follow_redirects=False).status_code == 404      # the owner's picks: never public
        assert o.get("/discover", follow_redirects=False).status_code == 200     # the same for everyone
        for path in ["/for-you?u=Some%20Body", "/discover"]:
            t = o.get(path).text
            assert taste.USER not in t and 'href="/games/' not in t, path
            assert "boardgamegeek.com/boardgame/" in t or "discover" in path, path   # one host here: no Discover rows
    finally:
        access.OPEN_HOSTS.discard("open.test")


def test_team_verdicts_and_unnamed_are_not_extra_opinions():
    from app.sources import insights
    paul = {"name": "Paul", "rres": {1: 1.0, 2: -1.0, 3: 0.5}, "points": {1: (5, 7, 1), 2: (2, 7, 1), 3: (4, 7, 0.4)},
            "sources": {3: [{"from": "team"}], 1: [{"from": "own"}, {"from": "team"}]}}
    unknown = {"name": "unknown 3", "rres": {1: 1.0, 2: 0.0, 3: 0.2}, "points": {1: (5, 7, 1), 2: (3, 7, 1), 3: (4, 7, 1)}}
    said = insights._reviewed({"reviewers": [paul, unknown]})
    assert set(said) == {1, 2} and len(said[1]) == 1          # game 3 was only the team's word; 'unknown' is nobody


def test_bgg_average_counts_less_when_few_rated_it():
    from app.sources import insights
    big = {"average": 9.0, "n": 100000}
    backers = {"average": 9.0, "n": 300}
    assert round(insights.bgg_average(big, 7.12), 2) == 9.0
    assert round(insights.bgg_average(backers, 7.12), 1) == 8.5         # as the For you page says
    assert insights.bgg_average({"average": 9.0, "n": 0}, 7.12) == 7.12


def test_likely_for_you_is_out_of_5_with_reasons(lab, monkeypatch):
    from app.sources import insights
    monkeypatch.setattr(insights, "facts", Fixed(fake_facts()))
    s = taste.build(raw_result(), "x")
    econ, party = insights.likely(s, 7), insights.likely(s, 8)
    assert 1 <= party["value"] < econ["value"] <= 5 and econ["why"][0]["name"] == "Economic"
    assert econ["bgg"] == insights.bgg_average(fake_facts()["games"][7], 7.0) / 2
    assert insights.likely(s, 12345) is None
    prof = insights.taste_profile(s)
    assert 0 < prof["category"]["up"][0]["lean"] <= 2.5                    # points out of 5


def test_game_page_cards_and_not_a_verdict(lab, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_bgt
    from app.sources import bgt, insights
    import re as _re
    monkeypatch.setattr(insights, "facts", Fixed(fake_facts()))
    owner = taste.build(raw_result(), taste.USER)
    owner["at"] = time.time()
    monkeypatch.setattr(taste, "scores", Fixed(owner))
    monkeypatch.setattr(taste, "profile", Fixed({"games": {1: {"rating": 8}}}))
    monkeypatch.setattr(taste, "canonical", Fixed({}))
    monkeypatch.setattr(bgt, "channel_info", Fixed({"susd": {"name": "Shut Up & Sit Down", "url": ""}}))
    monkeypatch.setattr(bgt, "video_kinds", Fixed([("anticipated", _re.compile("most anticipated", _re.I), 0.0)]))
    base = {"id": 7, "name": "Concordia", "year": 2013, "rank": 30, "average": 7.9, "average_weight": 3.0,
            "min_players": 2, "max_players": 5, "playing_time": 100, "description": "", "designers": [],
            "mechanics": [], "categories": [], "min_time": None, "max_time": None, "min_age": None, "users_rated": 30000}
    verdicts = [{"video_id": "a", "rid": "susd:paul", "score": 5, "confidence": "high", "quote": "great",
                 "attribution": "own", "rated_at": "", "host": "Paul", "channel": "susd", "title": "Concordia review",
                 "duration": 600},
                {"video_id": "b", "rid": "susd:paul", "score": 1, "confidence": "high", "quote": "can't wait",
                 "attribution": "own", "rated_at": "", "host": "Paul", "channel": "susd",
                 "title": "Our most anticipated games", "duration": 600}]
    for v in verdicts:
        v["kind"], w = bgt.kind_of(v["title"])
        v["not_a_verdict"] = bgt.NOT_A_VERDICT.get(v["kind"]) if w == 0 else None
    monkeypatch.setattr(taste, "game", Fixed({**base, "verdicts": verdicts}))
    t = TestClient(site_bgt.app).get("/games/7").text
    assert "Traceback" not in t and "Likely for you" in t and "Your matches" not in t
    assert "hoping, before playing it" in t                    # the anticipated list is labelled...
    assert "average 5.0 out of 5" in t                          # ...and left out of the reviewers' average
    monkeypatch.setattr(taste, "game", Fixed({**base, "id": 1, "name": "Brass", "verdicts": verdicts}))
    t = TestClient(site_bgt.app).get("/games/1").text
    assert "Likely for you" not in t and "Reviewers" in t     # a game you rated: your score, not a guess



def _open_client():
    from starlette.applications import Starlette
    from starlette.routing import Host
    from starlette.testclient import TestClient
    from app import access, site_bgt
    return TestClient(access.AccessGate(Starlette(routes=[Host("open.test", app=site_bgt.app)])),
                      base_url="https://open.test")


def _owner_with_data(monkeypatch):
    """The owner's match with a marker no visitor result has: game 1 rated 2.2 out of 10 (shown "1.1")."""
    raw = raw_result()
    raw["user"]["1"] = [2.2, 7, 1]
    owner = taste.build(raw, taste.USER)
    owner["at"] = time.time()
    monkeypatch.setattr(taste, "scores", Fixed(owner))


def test_open_name_never_falls_back_to_the_owner(lab, monkeypatch):
    """The review's first finding: any ?u= that isn't a ready visitor must not show the owner's match there."""
    from app import access
    from app.sources import insights
    monkeypatch.setattr(insights, "facts", Fixed(fake_facts()))
    monkeypatch.setattr(taste, "host_verdicts", Fixed({"host": {"channel": "susd", "name": "paul"}, "verdicts": []}))
    monkeypatch.setattr(taste, "things", Fixed({}))
    monkeypatch.setattr(taste, "stats", Fixed({"verdicts": 1, "videos": 1, "week": 0, "channels": 1}))
    _owner_with_data(monkeypatch)
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    visitors.ask("Some Body")
    visitors.run(visitors._q.get())
    access.OPEN_HOSTS.add("open.test")
    try:
        o = _open_client()
        for path in ["/reviewers/susd:paul?u=", "/reviewers/susd:paul?u=%20", "/reviewers/susd:paul?menu=1",
                     "/reviewers/susd:paul?u=Some%20Body&u=", "/for-you?u=", "/for-you?menu=1", "/for-you?u=%3Cx%3E"]:
            r = o.get(path, follow_redirects=False)
            assert r.status_code == 404, (path, r.status_code)
        r = o.get("/reviewers/susd:paul?u=nobody99", follow_redirects=False)     # a name without a match yet
        assert r.status_code == 303 and r.headers["location"] == "/u/nobody99"
        t = o.get("/reviewers/susd:paul?u=&u=Some%20Body").text                  # the last ?u= is the one read
        assert "Match with Some Body" in t and "You <b>4.0</b>" in t and "<b>1.1</b>" not in t
        monkeypatch.setattr(taste, "games", Fixed({1: {}}))
        assert o.get("/img/424242-s.jpg", follow_redirects=False).status_code == 404   # not a reviewed game
    finally:
        access.OPEN_HOSTS.discard("open.test")


def test_only_find_starts_a_match_and_old_ones_are_forgotten(lab, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_bgt
    monkeypatch.setattr(taste, "stats", Fixed({"verdicts": 1, "videos": 1, "week": 0, "channels": 1}))
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    c = TestClient(site_bgt.app)
    t = c.get("/u/bot01").text                       # a crawler visiting /u/... starts nothing
    assert visitors._q.qsize() == 0 and "No result for bot01 right now" in t and "/find?name=bot01" in t
    assert c.get("/u/bot01/status").json() == {"state": None, "step": None, "ahead": None, "about": None, "error": None}
    c.get("/find?name=old+timer")
    visitors.run(visitors._q.get())
    assert c.get("/u/old timer/status").json()["state"] == "done"
    with visitors._db() as conn:
        conn.execute("UPDATE visitors SET done = done - 2 * 86400, asked = asked - 2 * 86400")
    t = c.get("/u/old timer").text                    # a day later: no 404, a clear way to start again
    assert "No result for old timer right now" in t and visitors._q.qsize() == 0
    visitors.purge()
    with visitors._db() as conn:
        assert conn.execute("SELECT COUNT(*) FROM visitors").fetchone()[0] == 0


def test_queue_position_and_per_client_limit(lab, monkeypatch):
    first = visitors.ask("first one")
    second = visitors.ask("second one")
    assert first["ahead"] == 0 and second["ahead"] == 1                # not counting yourself
    monkeypatch.setattr(visitors, "_current", "someone else")
    assert visitors.status("first one")["ahead"] == 1                   # plus the match being worked on
    monkeypatch.setattr(visitors, "PER_CLIENT_HOUR", 2)
    visitors.ask("aaa1", client="1.2.3.4")
    visitors.ask("aaa2", client="1.2.3.4")
    with pytest.raises(visitors.VisitorError, match="a lot of matches"):
        visitors.ask("aaa3", client="1.2.3.4")
    assert visitors.ask("bbb1", client="5.6.7.8")["state"] == "queued"   # another client isn't held back


def test_six_plus_players_includes_bigger_games(lab, monkeypatch):
    from app.sources import insights
    f = fake_facts()
    f["games"][8].update(min_p=7, max_p=10)                               # Dixit, as a 7-10 player game here
    monkeypatch.setattr(insights, "facts", Fixed(f))
    s = taste.build(raw_result(), "x")
    assert 8 in [e["gid"] for e in insights.for_you(s, players=6)]



def test_ranking_counts_team_verdicts_by_weight(lab):
    """Option 2: the team inference stands; a guest lent only the team's verdicts (tiny weight) isn't ranked."""
    raw = raw_result()
    guest = dict(raw["reviewers"][0], id="rahdo:nato", name="NATO", n=0, lent=5, rank_n=0.29, match=-0.01)
    regular = dict(raw["reviewers"][0], id="susd:paul", n=4, lent=3, rank_n=5.4, match=0.3)
    raw["reviewers"] = [regular, guest]
    s = taste.build(raw, "x")
    assert s["by_id"]["susd:paul"]["ranked"] and not s["by_id"]["rahdo:nato"]["ranked"]
    assert [r["id"] for r in s["ranked"]] == ["susd:paul"]


def test_discover_leaves_out_your_games_unless_asked(lab, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_bgt
    from app.sources import insights
    monkeypatch.setattr(insights, "facts", Fixed(fake_facts()))
    owner = taste.build(raw_result(), taste.USER)
    owner["at"] = time.time()
    monkeypatch.setattr(taste, "scores", Fixed(owner))
    row = {"gid": 1, "name": "Brass", "bgg": 4.0, "n": 50000, "hosts": 3, "above": 0.8, "spread": 1.2, "mean": 4.5,
           "high": ({"name": "Paul"}, 5), "low": ({"name": "Tom"}, 3), "facts": {"year": 2018}}
    other = dict(row, gid=7, name="Concordia")
    monkeypatch.setattr(insights, "discover", lambda s: {"gems": [dict(row), dict(other)], "overrated": [], "divisive": [], "games": 2})
    c = TestClient(site_bgt.app)
    t = c.get("/discover").text                     # the owner rated game 1 (Brass): left out
    assert "Concordia" in t and "Brass" not in t and "Games you rated are left out (1 here)" in t
    t = c.get("/discover?rated=1").text
    assert "Brass" in t and "Hide them" in t


def test_video_scores_say_out_of_5_and_expansions_are_labelled(lab, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_bgt
    from app.sources import bgt, insights
    monkeypatch.setattr(insights, "facts", Fixed(fake_facts()))
    owner = taste.build(raw_result(), taste.USER)
    owner["at"] = time.time()
    monkeypatch.setattr(taste, "scores", Fixed(owner))
    monkeypatch.setattr(taste, "profile", Fixed({"games": {}}))
    monkeypatch.setattr(taste, "canonical", Fixed({}))
    monkeypatch.setattr(bgt, "channel_info", Fixed({"susd": {"name": "Shut Up & Sit Down", "url": ""}}))
    monkeypatch.setattr(bgt, "video_kinds", Fixed([]))
    base = {"id": 7, "name": "Concordia", "year": 2013, "rank": 30, "average": 7.9, "average_weight": 3.0,
            "min_players": 2, "max_players": 5, "playing_time": 100, "description": "", "designers": [],
            "mechanics": [], "categories": [], "min_time": None, "max_time": None, "min_age": None, "users_rated": 30000}
    vs = [{"video_id": "a", "rid": "susd:paul", "score": 3, "confidence": "high", "quote": "fine", "attribution": "own",
           "rated_at": "", "host": "Paul", "channel": "susd", "title": "Concordia review", "duration": 600, "game": "Concordia",
           "kind": "review", "not_a_verdict": None},
          {"video_id": "b", "rid": "susd:paul", "score": 1, "confidence": "high", "quote": "meh", "attribution": "own",
           "rated_at": "", "host": "Paul", "channel": "susd", "title": "Concordia: Salsa", "duration": 600,
           "game": "Concordia: Salsa Expansion", "kind": "review", "not_a_verdict": "about an expansion, not counted here"}]
    monkeypatch.setattr(taste, "game", Fixed({**base, "verdicts": vs}))
    t = TestClient(site_bgt.app).get("/games/7").text
    assert '3<i>/5</i>' in t and 'title="Score in this video, out of 5"' in t
    assert "about an expansion, not counted here" in t and "average 3.0 out of 5" in t
    t = TestClient(site_bgt.app).get("/for-you").text
    assert "In development" in t


def test_page_names_no_match_without_support(lab, monkeypatch):
    """With score.py's words: 6 shared games rank nobody, and the channels stand under the hosts without links."""
    from starlette.testclient import TestClient
    from app import site_bgt
    raw = raw_result()
    raw["reviewers"][0]["says"] = "too few shared games to tell"
    raw.update(enough=30, shrink=25, channels=[{**{k: v for k, v in raw["reviewers"][0].items() if k not in ("rres", "points")},
                                                "id": "susd", "name": "susd", "n": 40, "says": "shares your taste"}])
    monkeypatch.setattr(taste, "stats", Fixed({}))
    monkeypatch.setattr(taste, "things", Fixed({}))
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {g: 6.5 for g in range(1, 7)})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw)
    visitors.ask("Some Body")
    visitors.run(visitors._q.get())
    c = TestClient(site_bgt.app)
    t = c.get("/u/Some Body").text
    assert "The whole channel" in t and "Shut Up &amp; Sit Down</h2>" in t and "By channel" in t       # a channel is sure
    assert "You share fewer than 30 rated games with every host" in t and "/reviewers?show" not in t
    assert "likely between +0.20 and +0.40" in t
    raw["channels"][0]["says"] = "no clear match either way"
    monkeypatch.setattr(visitors, "_parsed", {})
    monkeypatch.setattr(visitors, "result", lambda name: taste.build({**raw_result(), **raw}, name))
    t = c.get("/u/Some Body").text
    assert "Too few ratings to say" in t and "scored 6 of your 6 rated games. Under 30," in t       # by counting alone
    assert "Who scored your games" in t and "By channel" not in t and "in 100" not in t             # an older score.py
    raw["chances"] = [[45, 1], [80, 7], [None, 53]]
    t = c.get("/u/Some Body").text
    assert "Under 45," in t and "takes about 50 rated games" in t and '<small>45 to 79 games</small><b>7 in 100</b>' in t
    assert 'class="res"><small>under 45 games' in t and "80 or more games" in t


def test_what_can_be_said_grows_with_the_games_the_hosts_scored():
    s = {"rules": {"honest": True, "enough": 30, "shrink": 25, "chances": [[45, 1], [80, 7], [None, 53]]}, "ranked": [], "channels": []}
    look = lambda n, **more: {k: v for k, v in taste.outlook({**s, **more}, n).items() if k in ("few", "limit", "chance")}
    assert look(44) == {"few": True, "limit": 45, "chance": 1} and look(45) == {"few": False, "limit": 45, "chance": 7}
    assert look(500)["chance"] == 53
    assert look(40, channels=[{"says": "shares your taste", "match": .5}])["few"] is False     # a sure match is said anyway
    older = {**s, "rules": {"honest": True, "enough": 30, "shrink": 25}}
    assert taste.outlook(older, 29) == {"few": True, "limit": 30, "chance": None}
    assert taste.outlook(older, 30)["few"] is False


def test_with_enough_games_and_no_sure_match_the_page_says_how_usual_that_is(lab, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_bgt
    raw, many = raw_result(), range(1, 61)
    raw.update(enough=30, shrink=25, chances=[[45, 1], [80, 7], [None, 53]], user={str(g): [8, 7, 1] for g in many},
               ures={str(g): 1.0 for g in many})
    raw["reviewers"][0].update(says="no clear match either way", n=60, rank_n=60, rres={str(g): .5 for g in many},
                               points={str(g): [4, 3.5, 1.0] for g in many})
    monkeypatch.setattr(taste, "things", Fixed({}))
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw)
    visitors.ask("Some Body")
    visitors.run(visitors._q.get())
    t = TestClient(site_bgt.app).get("/u/Some Body").text
    assert "Nobody yet" in t and "for about 7 people in 100" in t and 'class="res"><small>45 to 79 games' in t
    assert "the order of the others can be chance" in t


# ---- through our own game service (BGG_API) -------------------------------------------------------------------------

START = visitors._start                 # the real one; the lab fixture swaps it out


class Service:
    """Our game service as the lab sees it: 202 while a name is in `slow`, 503 when `down`, otherwise `body`."""

    def __init__(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs, urlsplit
        me = self
        self.slow, self.down, self.body, self.asked = set(), False, XML, []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                name = parse_qs(urlsplit(self.path).query)["username"][0]
                me.asked.append((name, self.path, dict(self.headers)))
                code = 503 if me.down else 202 if name in me.slow else 200
                body = (me.body if code == 200 else "<message>not now</message>").encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/xmlapi2/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def service(lab, monkeypatch):
    s = Service()
    monkeypatch.setenv("BGG_API", s.url)
    monkeypatch.delenv("BGG_TOKEN", raising=False)
    monkeypatch.setattr(visitors, "PAUSE", 0.05, raising=False)
    monkeypatch.setattr(visitors, "_waiting", set(), raising=False)
    monkeypatch.setattr(visitors, "_worker", None)
    monkeypatch.setattr(visitors, "_start", START)                  # the real worker
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    yield s
    s.slow, s.down = set(), True                                    # lets go of who still waits
    s.server.shutdown()
    s.server.server_close()


def until(name, *states, seconds=5):
    end = time.time() + seconds
    while time.time() < end:
        st = visitors.status(name)
        if st["state"] in states:
            return st
        time.sleep(0.02)
    raise AssertionError(f"{name} is still {st}")


def test_our_service_needs_no_token(service):
    visitors.ask("Some Body")
    assert until("some body", "done", "error")["state"] == "done"
    assert visitors.status("some body")["rated"] == 2
    name, path, headers = service.asked[0]
    assert path.startswith("/xmlapi2/collection?") and "Authorization" not in headers and "wait=" in headers["Prefer"]


def test_who_waits_for_bgg_holds_up_nobody(service):
    service.slow.add("slow one")
    visitors.ask("slow one")
    visitors.ask("fast one")
    assert until("fast one", "done", "error")["state"] == "done"    # while the first is still being prepared
    st = visitors.status("slow one")
    assert st["state"] == "waiting" and "still preparing" in st["step"]
    assert {("subtype=boardgameexpansion" in p.split("excludesubtype")[0]) or "excludesubtype" not in p
            for n, p, _ in service.asked if n == "slow one"} == {True, False}     # both lists are being prepared
    service.slow.clear()
    assert until("slow one", "done", "error")["state"] == "done"


def test_the_page_says_what_it_waits_for(service):
    from starlette.testclient import TestClient
    from app import site_bgt
    service.slow.add("slow one")
    c = TestClient(site_bgt.app)
    c.get("/find?name=slow+one", follow_redirects=False)
    until("slow one", "waiting")
    t = c.get("/u/slow one").text
    assert 'id="tm-usual" hidden' in t and 'id="tm-bgg">' in t and "starts by itself" in t
    assert c.get("/u/slow one/status").json()["state"] == "waiting"


def test_bgg_down_is_said_at_once(service):
    service.down = True
    visitors.ask("some body")
    st = until("some body", "done", "error")
    assert st["state"] == "error" and "isn't answering right now" in st["error"]
    assert len(service.asked) == 1                                  # the service does the asking again, not the lab
    service.down = False
    visitors.ask("some body")                                       # and trying again works
    assert until("some body", "done", "error")["state"] == "done"


def test_an_unreadable_answer_is_not_no_ratings(service):
    service.body = "<message>please wait</message>"
    visitors.ask("some body")
    assert "can't read" in until("some body", "done", "error")["error"]
    service.body = '<items totalitems="0"/>'
    visitors.ask("some body")
    assert "hasn't rated" in until("some body", "done", "error", seconds=5)["error"]


def test_who_waits_counts_for_the_limit_and_survives_a_restart(service, monkeypatch):
    service.slow.add("slow one")
    monkeypatch.setattr(visitors, "QUEUE_MAX", 1)
    visitors.ask("slow one")
    until("slow one", "waiting")
    with pytest.raises(visitors.VisitorError, match="Lots of people"):
        visitors.ask("next one")
    with visitors._db() as c:                                       # as a stopped lab leaves it
        c.execute("INSERT INTO visitors (key, name, state, asked) VALUES ('left over', 'Left Over', 'waiting', ?)", (time.time(),))
    visitors.resume()
    assert until("left over", "done", "error")["state"] == "done"


def test_without_the_setting_bgg_itself_is_asked_as_before(lab, monkeypatch):
    import io
    asked = []

    class Answer(io.BytesIO):
        status = 200

    monkeypatch.delenv("BGG_API", raising=False)
    monkeypatch.setenv("BGG_TOKEN", "test-token")
    monkeypatch.setattr(visitors.urllib.request, "urlopen",
                        lambda req, timeout: asked.append((req, timeout)) or Answer(XML.encode()))
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    assert visitors.ask("some body")["state"] == "queued" and not asked        # nothing is asked outside the worker
    visitors.run(visitors._q.get())
    assert visitors.status("some body")["state"] == "done" and len(asked) == 2
    for req, timeout in asked:
        assert req.full_url.startswith("https://boardgamegeek.com/xmlapi2/collection?") and timeout == 60
        assert req.get_header("Authorization") == "Bearer test-token" and not req.get_header("Prefer")


# ---- names, limits, links -------------------------------------------------------------------------------------------

def test_a_pasted_profile_address_is_the_name():
    assert visitors.typed("https://boardgamegeek.com/user/Some%20Body?x=1") == "Some Body"
    assert visitors.typed(" boardgamegeek.com/profile/somebody ") == "somebody" and visitors.typed(" Some  Body ") == "Some Body"


def test_a_wrong_name_can_be_corrected_on_the_page(lab, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_bgt
    c = TestClient(site_bgt.app)
    for name, error, title in (("ghost99", visitors.NO_USER, "BoardGameGeek doesn't know this name"),
                               ("empty99", visitors.NO_RATINGS, "No ratings to compare yet")):
        def fails(_name, why=error):
            raise visitors.VisitorError(why)
        monkeypatch.setattr(visitors, "fetch_ratings", fails)
        visitors.ask(name)
        visitors.run(visitors._q.get())
        t = c.get(f"/u/{name}").text
        assert title in t and 'action="/find"' in t and "That didn't work" not in t
    monkeypatch.setattr(taste, "stats", Fixed({}))
    assert "e-mail address" in c.get("/find?name=me%40example.org").text


def test_the_limit_says_when_it_ends(lab, monkeypatch):
    monkeypatch.setattr(visitors, "PER_HOUR", 2)
    visitors._recent[:] = [time.time() - 1800, time.time() - 60]
    with pytest.raises(visitors.VisitorError, match="about 30 minutes"):
        visitors.ask("third99")


def test_the_queue_says_how_long(lab, monkeypatch):
    monkeypatch.setattr(visitors, "_took", [])
    for name in ("one1", "two2", "three3"):
        visitors.ask(name)
    assert "about" not in visitors.status("three3")                 # nothing measured yet: no figure
    monkeypatch.setattr(visitors, "_took", [20, 40, 30])
    assert visitors.status("three3")["ahead"] == 2 and visitors.status("three3")["about"] == 90


def test_read_again_and_delete_now(lab, monkeypatch):
    from starlette.testclient import TestClient
    from app import site_bgt
    monkeypatch.setattr(taste, "stats", Fixed({}))
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw_result())
    c = TestClient(site_bgt.app)
    visitors.ask("Some Body")
    visitors.run(visitors._q.get())
    assert visitors.ask("Some Body")["state"] == "done"
    assert c.post("/u/Some Body/again", follow_redirects=False).status_code == 303
    assert visitors.status("Some Body")["state"] == "queued" and not visitors.forget("Some Body")   # not while it is made
    visitors.run(visitors._q.get())
    assert c.get("/u/Some Body/forget").status_code == 405                                         # a link can't delete
    assert "are deleted" in c.post("/u/Some Body/forget").text
    assert visitors.status("Some Body") is None and visitors.result("Some Body") is None


def test_a_shared_link_says_only_what_was_ticked(lab, monkeypatch):
    import html
    import re
    from starlette.testclient import TestClient
    from app import access, site_bgt
    from app.sources import insights, share
    raw = raw_result()
    raw["reviewers"][0].update(says="shares your taste", n=60, rank_n=60)
    raw.update(enough=30, shrink=25)
    monkeypatch.setattr(taste, "things", Fixed({}))
    monkeypatch.setattr(insights, "taste_profile", lambda s: {k: {"up": [{"name": "Economic", "lean": .5, "n": 9}], "down": []}
                                                              for k in ("category", "designer", "mechanic")})
    monkeypatch.setattr(visitors, "fetch_ratings", lambda name: {13: 6.5})
    monkeypatch.setattr(taste, "run_score", lambda ratings=None, timeout=0, **k: raw)
    visitors.ask("Some Body")
    visitors.run(visitors._q.get())
    c = TestClient(site_bgt.app)
    link = lambda q="": html.unescape(re.search(r'id="tm-link" value="[^"]*?(/s/[^"]+)"', c.get("/u/Some Body/share" + q).text)[1])
    plain, full = link(), link("?who=1&kinds=1")
    assert set(share.unpack(plain[3:])) == {"day", "hosts", "match"}
    visitors.forget("Some Body")                                            # the link outlives the result
    t = c.get(plain).text
    assert "Paul" in t and "On 60 games" in t and "Some Body" not in t and "Economic" not in t and "/u/" not in t
    t = c.get(full).text
    assert "Some Body and Paul rate games alike" in t and "Economic" in t
    assert share.unpack(share.pack({"day": "2026-12-29"})) == {"day": "2026-12-29"} and share.unpack("x." + plain[-22:]) is None
    assert "Worked out on 29 December 2026" in c.get("/s/" + share.pack({"day": "2026-12-29", "hosts": 38})).text
    assert c.get(plain[:-1] + ("A" if plain[-1] != "A" else "B")).status_code == 404                # nobody writes their own
    assert access.open_path(full) and access.open_path("/u/Some Body/share") and not access.open_path("/s/../pipeline")
    assert c.get("/u/Some Body/share", follow_redirects=False).headers["location"] == "/u/Some%20Body"
