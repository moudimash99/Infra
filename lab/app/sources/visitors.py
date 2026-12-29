"""Anyone's matches: a visitor gives a BGG username, the lab fetches the games they rated from BGG's XML API
(token in BGG_TOKEN, Secret tools/lab-bgg), scores every host against them with bg-taste-match's score.py (a child
process on the read-only database, taste.run_score) and keeps the result in lab.db for a day.

One job at a time (each runs score.py's bootstraps for every host, on a machine whose memory is booked), at most
QUEUE_MAX waiting, and at most PER_HOUR new names an hour from the whole site. bgtaste.db is never written: the
visitor's ratings live only in lab.db, next to their result.

With BGG_API set, BGG is asked through our own game service (repo bgg-core, docs/game-service-design.md): it has the
token, the pace and the asking again. Then every visitor's ratings are waited for on their own (state "waiting"), and only
who has them queues for the matching, so one slow answer holds up nobody else. Without BGG_API one worker does both.
"""
import json
import logging
import os
import queue
import re
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import contextmanager

from .. import store
from . import taste

log = logging.getLogger("lab")
API = "https://boardgamegeek.com/xmlapi2/collection"
USER_AGENT = "TasteMatch/1.0 (board game reviewer matching)"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\- ]{1,39}")     # BGG usernames: letters, digits, _ . - and spaces
KEEP_S = 86400              # a result is reused for a day
QUEUE_MAX = 20
PER_HOUR = 60
PER_CLIENT_HOUR = 8         # new names one client (IP) may ask for in an hour
# With our game service (BGG_API), in seconds:
FIRST_WAIT = 2              # per question at first: both are then being prepared, and the page can say so
LONG_WAIT = 60              # per question after that; the service answers as soon as BGG does
PAUSE = 1                   # between two rounds
GIVE_UP = 16 * 60           # the service itself gives up after 15 minutes
MAX_AGE = 3600              # a copy older than this is asked for again: somebody may have just rated their first games
SCHEMA = """CREATE TABLE IF NOT EXISTS visitors (key TEXT PRIMARY KEY, name TEXT, state TEXT, step TEXT, error TEXT,
            asked REAL, done REAL, rated INTEGER, ratings TEXT, result TEXT)"""


OUR_FAULT = "Something went wrong on our side. Try again in a while."
NO_USER = "There is no BoardGameGeek user with that name."
NO_RATINGS = "This BoardGameGeek user hasn't rated any games yet (or the collection is private)."
NO_GAMES = "None of the games you rated are in Taste Match's data yet."
BUSY = ("waiting", "queued", "working")    # waiting: for BGG; queued: for the matching; working: being matched


class VisitorError(Exception):
    """Something to tell the visitor in plain words."""


def key_of(name):
    return " ".join(name.split()).lower()


def typed(text):
    """The username in what somebody typed: the name itself, or the address of their BoardGameGeek page."""
    m = re.match(r"\s*(?:https?://)?(?:www\.)?boardgamegeek\.com/(?:user|profile|collection/user)/([^/?#]+)", text, re.I)
    return " ".join((urllib.parse.unquote(m.group(1)) if m else text).split())


def valid(name):
    return bool(name) and bool(NAME.fullmatch(" ".join(name.split())))


# ---- BGG ------------------------------------------------------------------------------------------------------------

def _service():
    """The address of our game service, e.g. http://bgg:8790/xmlapi2, or "" to ask BGG itself."""
    return os.environ.get("BGG_API", "").strip().rstrip("/")


def _ask_service(params, wait):
    """One question to the game service. The XML, or None while BGG is still preparing it. No asking again here: the
    service does that, and says 503 when BGG is down or refuses."""
    req = urllib.request.Request(f"{_service()}/collection?" + urllib.parse.urlencode(params), headers={
        "User-Agent": USER_AGENT, "Prefer": f"wait={wait}", "Cache-Control": f"max-age={MAX_AGE}"})
    try:
        with urllib.request.urlopen(req, timeout=wait + 15) as r:
            if r.status == 202:
                return None
            root = ET.fromstring(r.read())
    except urllib.error.HTTPError as e:
        raise VisitorError("BoardGameGeek isn't answering right now. Try again in a few minutes.") from e
    except (OSError, ET.ParseError) as e:
        log.warning("game service: %s", e)
        raise VisitorError("Our connection to BoardGameGeek isn't working right now. Try again later.") from e
    if root.tag not in ("items", "errors"):      # anything else must not read as "rated nothing"
        raise VisitorError("BoardGameGeek gave an answer we can't read. Try again in a few minutes.")
    return root


def _from_service(questions, still_waiting):
    """The ratings of each question, all being prepared at the same time. Calls still_waiting() when BGG needs longer."""
    answers, end, wait = {}, time.monotonic() + GIVE_UP, FIRST_WAIT
    while True:
        for i, params in enumerate(questions):
            if i not in answers:
                root = _ask_service(params, wait)
                if root is not None:
                    answers[i] = parse_ratings(root)
        if len(answers) == len(questions):
            return [answers[i] for i in range(len(questions))]
        if time.monotonic() > end:
            raise VisitorError("BoardGameGeek still hasn't prepared your ratings. Try again in an hour.")
        still_waiting()
        wait = LONG_WAIT
        time.sleep(PAUSE)


def _get(params, tries=8):
    token = os.environ.get("BGG_TOKEN", "")
    if not token:
        raise VisitorError("The connection to BoardGameGeek isn't set up yet.")
    url = API + "?" + urllib.parse.urlencode(params)
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read()
                if r.status == 202:          # BGG queues collection requests: ask again shortly
                    time.sleep(3 * (attempt + 1))
                    continue
            return ET.fromstring(body)
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(6 * (attempt + 1))
                continue
            raise VisitorError(f"BoardGameGeek answered {e.code}.") from e
        except (urllib.error.URLError, TimeoutError, ET.ParseError):
            time.sleep(5 * (attempt + 1))
    raise VisitorError("BoardGameGeek is busy right now. Try again in a few minutes.")


def parse_ratings(root):
    """A collection's XML -> {bgg_id: rating out of 10} for the items the user rated."""
    if root.tag == "errors":
        msg = root.findtext("error/message") or ""
        raise VisitorError(NO_USER if "invalid username" in msg.lower()
                           else f"BoardGameGeek: {msg or 'an error'}")
    out = {}
    for it in root.findall("item"):
        node = it.find("stats/rating")
        try:
            value = float(node.get("value")) if node is not None else None
        except (TypeError, ValueError):
            value = None                     # "N/A": not rated
        if value:
            out[int(it.get("objectid"))] = value
    return out


def fetch_ratings(name, still_waiting=lambda: None):
    """Games and expansions the user rated (BGG wants them asked for separately)."""
    questions = [{"username": name, "rated": 1, "stats": 1, **params} for params in (
        {"subtype": "boardgame", "excludesubtype": "boardgameexpansion"}, {"subtype": "boardgameexpansion"})]
    ratings = {}
    for part in _from_service(questions, still_waiting) if _service() else (parse_ratings(_get(q)) for q in questions):
        ratings.update(part)
    return ratings


# ---- the queue ------------------------------------------------------------------------------------------------------

_q = queue.Queue()
_lock = threading.Lock()
_worker = None
_waiting = set()        # keys whose ratings are being waited for, each in its own thread (only with BGG_API)
_recent = []            # times of new requests, for PER_HOUR
_by_client = {}         # client -> times of their new requests, for PER_CLIENT_HOUR
_current = None         # the name being worked on now
_took = []              # seconds the last matches took, for "about 2 minutes" in the queue
_parsed = {}            # key -> (done, built result): the pages read the same result many times


def _db():
    c = store.conn()
    c.execute(SCHEMA)
    return c


def _set(key, **cols):
    with _db() as c:
        sets = ", ".join(f"{k} = ?" for k in cols)
        c.execute(f"UPDATE visitors SET {sets} WHERE key = ?", (*cols.values(), key))


def _held(key):
    """Is anyone still working on this name? Not when its last step could not be written to lab.db."""
    with _q.mutex:
        return key in _q.queue or key in _waiting or key == _current


def status(name):
    """The visitor's row as a dict (without the big columns), or None."""
    with _db() as c:
        r = c.execute("SELECT key, name, state, step, error, asked, done, rated FROM visitors WHERE key = ?",
                      (key_of(name),)).fetchone()
    if not r:
        return None
    out = dict(r)
    if out["state"] in BUSY and time.time() - (out["asked"] or 0) > 60 and not (
            _held(out["key"]) or time.sleep(.05) or _held(out["key"])):     # twice: it may be changing hands
        out.update(state="error", step="", error=OUR_FAULT)
    if out["state"] == "queued":
        with _q.mutex:
            waiting = list(_q.queue)
        out["ahead"] = (waiting.index(out["key"]) if out["key"] in waiting else 0) + (1 if _current else 0)
        if len(_took) >= 3:
            out["about"] = round((out["ahead"] + 1) * statistics.median(_took))
    return out


def result(name):
    """The built result (as taste.build makes it) for a finished name, cached in memory."""
    key = key_of(name)
    with _db() as c:
        r = c.execute("SELECT done, result, name FROM visitors WHERE key = ? AND state = 'done' AND done >= ?",
                      (key, time.time() - KEEP_S)).fetchone()
    if not r or not r["result"]:
        return None
    hit = _parsed.get(key)
    if hit and hit[0] == r["done"]:
        return hit[1]
    built = taste.build(json.loads(r["result"]), r["name"])
    built["at"] = r["done"]
    if len(_parsed) > 30:
        _parsed.clear()
    _parsed[key] = (r["done"], built)
    return built


def purge():
    """Forget visitors after KEEP_S: their BGG ratings and result go, as the pages say, and who asked after an hour."""
    now = time.time()
    for key, (done, _built) in list(_parsed.items()):
        if done < now - KEEP_S:
            _parsed.pop(key, None)
    for client, times in list(_by_client.items()):
        if not times or now - times[-1] > 3600:
            _by_client.pop(client, None)
    with _db() as c:
        c.execute("""DELETE FROM visitors WHERE state NOT IN ('waiting', 'queued', 'working')
                     AND COALESCE(done, asked, 0) < ?""", (now - KEEP_S,))


def forget(name):
    """Delete a visitor's ratings and result now. False while their match is still being made."""
    key = key_of(name)
    st = status(name)
    if st and st["state"] in BUSY:
        return False
    with _db() as c:
        c.execute("DELETE FROM visitors WHERE key = ?", (key,))
    _parsed.pop(key, None)
    return True


def _minutes(until, now):
    n = max(1, round((until - now) / 60))
    return f"about {n} minutes" if n > 1 else "a minute"


def ask(name, client=None, fresh=False):
    """Start (or reuse) a match for name. Returns the status; raises VisitorError when it can't be taken now.
    client: who asks (their IP), for PER_CLIENT_HOUR. fresh: read the ratings again though a result is kept."""
    name = " ".join(name.split())
    if not valid(name):
        raise VisitorError("That looks like an e-mail address. Use the name on your BoardGameGeek profile." if "@" in name else
                           "That doesn't look like a BoardGameGeek username: 2 to 40 letters, digits, spaces and _ . - signs.")
    key, now = key_of(name), time.time()
    with _lock:
        purge()
        st = status(name)
        if st and (st["state"] in BUSY or (st["state"] == "done" and not fresh and now - (st["done"] or 0) < KEEP_S)):
            return st
        _recent[:] = [t for t in _recent if now - t < 3600]
        if len(_recent) >= PER_HOUR:
            raise VisitorError("Lots of people are matching right now, and we ask BoardGameGeek for only so many lists an "
                               f"hour. Try again in {_minutes(_recent[-PER_HOUR] + 3600, now)}.")
        if _q.qsize() + len(_waiting) >= QUEUE_MAX:
            raise VisitorError("Lots of people are matching right now, and the queue is full. Try again in a few minutes.")
        if client:
            mine = _by_client[client] = [t for t in _by_client.get(client, []) if now - t < 3600]
            if len(mine) >= PER_CLIENT_HOUR:
                raise VisitorError("You've started a lot of matches in the last hour. Try again in "
                                   f"{_minutes(mine[-PER_CLIENT_HOUR] + 3600, now)}.")
            mine.append(now)
            for c in [c for c, ts in _by_client.items() if not ts or now - ts[-1] > 3600]:
                del _by_client[c]
        _recent.append(now)
        with _db() as c:
            c.execute("""INSERT INTO visitors (key, name, state, step, error, asked) VALUES (?, ?, 'queued', '', '', ?)
                         ON CONFLICT(key) DO UPDATE SET name = excluded.name, state = 'queued', step = '', error = '',
                         asked = excluded.asked, ratings = NULL""", (key, name, now))
        _enter(key)
    return status(name)


def _enter(key):
    """Into the queue for the matching; with the game service, by way of waiting for the ratings first."""
    if _service():
        _set(key, state="waiting", step="Asking BoardGameGeek for your ratings")
        _waiting.add(key)
        threading.Thread(target=_wait_for_ratings, args=(key,), name=f"ratings {key}", daemon=True).start()
    else:
        _q.put(key)
    _start()


def _wait_for_ratings(key):
    try:
        name = _row(key)["name"]
        with _telling(key, name):
            ratings = _rated(fetch_ratings(name, lambda: _set(key, step="BoardGameGeek is still preparing your ratings")))
            _set(key, state="queued", step="Your ratings are here. Waiting for a free slot", rated=len(ratings),
                 ratings=json.dumps(ratings))
            _q.put(key)
    except Exception:          # noqa: BLE001 - e.g. lab.db can't be written
        log.exception("visitor %s failed", key)
    finally:
        _waiting.discard(key)


def _start():
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = threading.Thread(target=_work, name="visitors", daemon=True)
        _worker.start()


def _work():
    global _current
    while True:
        key = _q.get()
        _current = key
        began = time.monotonic()
        try:
            run(key)
            _took[:] = [*_took[-9:], time.monotonic() - began]
        except Exception:      # noqa: BLE001 - one visitor's failure must not stop the queue
            log.exception("visitor %s failed", key)
        finally:
            _current = None
            _q.task_done()


def _row(key):
    with _db() as c:
        return c.execute("SELECT name, ratings FROM visitors WHERE key = ?", (key,)).fetchone()


def _rated(ratings):
    if not ratings:
        raise VisitorError(NO_RATINGS)
    return ratings


@contextmanager
def _telling(key, name):
    """What goes wrong inside ends in the visitor's row, in plain words."""
    try:
        yield
    except VisitorError as e:
        _set(key, state="error", step="", error=str(e))
    except Exception as e:     # noqa: BLE001
        log.warning("visitor %s: %s", name, e)
        _set(key, state="error", step="", error=OUR_FAULT)


def run(key):
    """One match. The ratings are already in the row when they were waited for (_wait_for_ratings)."""
    row = _row(key)
    if not row:
        return
    name = row["name"]
    with _telling(key, name):
        if row["ratings"]:
            ratings = {int(g): v for g, v in json.loads(row["ratings"]).items()}
        else:
            _set(key, state="working", step="Asking BoardGameGeek for your ratings")
            ratings = _rated(fetch_ratings(name))
        _set(key, state="working", step=f"Comparing your {len(ratings):,} ratings with every reviewer", rated=len(ratings),
             ratings=json.dumps(ratings))
        raw = taste.run_score(ratings=ratings, timeout=300)
        if not raw.get("user"):
            raise VisitorError(NO_GAMES)
        _set(key, state="done", step="", done=time.time(), result=json.dumps(raw))


def resume():
    """After a restart: forget what is over a day old, put back what was waiting or half done."""
    purge()
    with _db() as c:
        keys = [r[0] for r in c.execute("SELECT key FROM visitors WHERE state IN ('waiting', 'queued', 'working') ORDER BY asked")]
    for k in keys:
        _set(k, state="queued", step="", ratings=None)
        _enter(k)
