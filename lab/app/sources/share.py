"""A visitor's result as a link that says only what they ticked. Everything it says is inside the link itself, signed with
a key of this lab, so nothing about the visitor is stored for it and nobody can write a result of their own into one. It
goes on working after the result is deleted (a day); a lab.db made anew makes old links unreadable.

Always in it: the match (or that there was none), its range, on how many shared games, the day. Only when ticked: their
BoardGameGeek name; up to three kinds of game they rate above BGG. Never: single ratings, or anything that leads to them.
"""
import base64
import datetime as dt
import hashlib
import hmac
import json
import secrets

from .. import store
from . import taste

TOKEN = r"[A-Za-z0-9_-]{16,700}\.[A-Za-z0-9_-]{22}"


def _key():
    with store.conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS share_key (id INTEGER PRIMARY KEY CHECK (id = 1), key TEXT)")
        c.execute("INSERT OR IGNORE INTO share_key (id, key) VALUES (1, ?)", (secrets.token_hex(32),))
        return bytes.fromhex(c.execute("SELECT key FROM share_key").fetchone()[0])


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _sign(body):
    return _b64(hmac.new(_key(), body.encode(), hashlib.sha256).digest()[:16])


def says(s, with_name=False, kinds=()):
    """What the link will say, as the shared page shows it."""
    top = taste.lead(s)
    out = {"day": dt.date.fromtimestamp(s["at"]).isoformat(), "hosts": len(s["reviewers"])}
    if top:
        out["match"] = {"id": top["id"], "who": top["name"], "of": top.get("channel_name") or "", "m": round(top["match"], 2),
                        "low": round(top["low"], 2), "high": round(top["high"], 2), "n": top["n"]}
    if with_name:
        out["name"] = s["username"]
    if kinds:
        out["kinds"] = list(kinds)[:3]
    return out


def pack(what):
    body = _b64(json.dumps(what, separators=(",", ":"), ensure_ascii=False).encode())
    return f"{body}.{_sign(body)}"


def unpack(token):
    """What a link says, or None when it isn't one of ours."""
    body, _, sig = token.partition(".")
    if not hmac.compare_digest(sig.encode(), _sign(body).encode()):
        return None
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
