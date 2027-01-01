"""C-841 (the user, 2026-12-26): who may be written to is one list, the Contacts app on this Mac, checked at the last door.

A text or an email leaves only if, at that moment, its person has a card holding that very number or email and nothing in
SETTINGS: PEOPLE says no. The card is read again each time, so taking one out works at once. Contacts that cannot be read,
or settings that cannot, mean nothing is sent. The owner's own handles always work: they are how the owner is told.

people.json (0600, under HERMES_HOME) holds only what was narrowed, against the card's id:
  {"out": true, "cards": {"<card id>": {"in": bool, "start": bool, "ask": bool}}}
    in     they may write to the daemons, and be answered
    start  the owner may have a message begun to them
    ask    a daemon may ask the owner to pass one on (off until ticked)

EUDAIMONIA asks over this Mac's own address (`serve`), with a key this program made in a file only this account can read.
Numbers and emails leave here masked. Nothing here logs a name, a number or an email. Every word said is DRAFT.
"""
from __future__ import annotations

import contextvars
import functools
import hmac
import json
import logging
import os
import re
import secrets
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import contacts
from .contacts import ADMIN, handle_of, level_of

log = logging.getLogger("daemons_levels.people")

PORT = 4797
TICKS = {"in": True, "start": True, "ask": False}           # until an admin says otherwise
NAMES = {ADMIN: "Admin", "family": "Family", "friend": "Friend", "acquaintance": "Acquaintance"}

OFF = "all messages out are switched off"
UNREAD = "the contacts could not be read"
UNKEPT = "the settings for people could not be read"
NO_CARD = "no contact card holds that number or email"
NOT_LET = "the settings do not allow that person"
NO_MEMBERS = "who is in that group is not known"
HELD = "daemons_levels held it"         # opens every refusal, so a sender can tell it from a failure

STARTING: contextvars.ContextVar[str] = contextvars.ContextVar("daemons_levels_people", default="in")


# C-850: a list here is given the id of each text sent meanwhile, so that a swipe on it can be known
NOTED: contextvars.ContextVar[list | None] = contextvars.ContextVar("daemons_levels_noted", default=None)


class Held(Exception):
    def __init__(self, why: str):
        super().__init__(f"{HELD}: {why}")


class Said(Exception):
    """What the settings page is told, in plain words."""
    def __init__(self, words: str, status: int = 400):
        super().__init__(words)
        self.status = status


def default_people_path(home: Path) -> Path:
    return home / "plugins" / "daemons_levels" / "people.json"


def keyfile(env=None) -> Path:
    env = os.environ if env is None else env
    return Path(env.get("DAEMONS_PEOPLE_KEY") or Path.home() / ".daemons-people.json")


def home(env=None) -> set[str]:
    """Hermes's own home chat, where its timed messages go: the owner set it on this Mac, as they did their own handles.
    A group is not one: everyone in it needs a card, as in any other."""
    raw = ((os.environ if env is None else env).get("BLUEBUBBLES_HOME_CHANNEL") or "").strip()
    return set() if not raw or ";+;" in raw else {raw.split(";-;")[-1]}


def masked(handle: str) -> dict:
    if "@" in handle:
        name, _, at = handle.partition("@")
        return {"way": "email", "shown": f"{name[:1]}…@{at}"}
    return {"way": "text", "shown": f"…{handle[-4:]}"}


class People:
    def __init__(self, path: Path | str, owners=lambda: set(), book=contacts.read_book, app=None, types=lambda: None,
                 skip=lambda: set(), after=lambda: None):
        self.path, self.owners, self.book, self.types = Path(path), owners, book, types
        self.app, self.skip, self.after = app or contacts.App(), skip, after
        self._lock = threading.Lock()

    # ---- people.json
    def _load(self) -> dict | None:
        """None when it is there and cannot be read: that is never the same as nothing narrowed."""
        try:
            d = json.loads(self.path.read_text())
        except FileNotFoundError:
            return {"out": True, "cards": {}}
        except (OSError, ValueError):
            return None
        if not isinstance(d, dict) or not isinstance(d.get("out"), bool) or not isinstance(d.get("cards"), dict):
            return None
        if any(not isinstance(t, dict) or any(not isinstance(v, bool) for v in t.values()) for t in d["cards"].values()):
            return None
        return d

    def _save(self, d: dict) -> None:
        contacts.write_private(self.path, json.dumps(d, indent=1, sort_keys=True))

    @staticmethod
    def _ticks(kept: dict, id_: str) -> dict:
        return {**TICKS, **kept["cards"].get(id_, {})}

    # ---- the check
    def owner(self, handle: str | None) -> bool:
        h = handle_of(handle)
        return bool(h) and h in {handle_of(o) for o in self.owners()}

    def why(self, handles, how: str = "in") -> str | None:
        """Why a message may not go to all of these, or None when it may. One reading of the contacts for them all."""
        handles = [handles] if isinstance(handles, str) else list(handles or ())
        if not handles:
            return NO_CARD
        others = [handle_of(h) for h in handles if not self.owner(h)]
        if not others:
            return None
        if None in others:
            return NO_CARD
        kept = self._load()
        if kept is None:
            return UNKEPT
        if not kept["out"]:
            return OFF
        try:
            got, skip = self.book(), self.skip()
        except Exception:
            got = None
        if got is None:
            return UNREAD
        for h in others:
            on = [c for c in got[0] if h in c.handles] if h not in skip else []
            if not on:
                return NO_CARD
            if not all(self._ticks(kept, c.id).get(how) is True for c in on):
                return NOT_LET
        return None

    # ---- the settings page
    def view(self) -> dict:
        kept, got = self._load(), self.book()
        if got is None:
            raise Said("The Contacts app on that Mac could not be read, so nothing is sent to anyone.", 503)
        if kept is None:
            raise Said("The settings for people could not be read, so nothing is sent to anyone.", 503)
        cards, groups = got
        types, skip = self._types(), self.skip()
        rows = []
        for c in cards:
            level = level_of(c.note, types)
            rows.append({"id": c.id, "name": c.name, "level": types.get(level), "own": any(self.owner(h) for h in c.handles),
                         "ways": [masked(h) for h in c.handles if h not in skip], **self._ticks(kept, c.id)})
        here = {c.id for c in cards}
        return {"out": kept["out"], "people": sorted(rows, key=lambda r: r["name"].lower()),
                "groups": [{"id": g.id, "name": g.name, "people": [i for i in g.people if i in here]} for g in groups],
                "levels": [n for i, n in types.items() if i != ADMIN]}

    def _types(self) -> dict:
        got = self.types()
        return {ADMIN: NAMES[ADMIN], **{i: n for i, n in (got or NAMES).items() if i != ADMIN}}

    def set(self, to: dict) -> dict:
        with self._lock:
            kept = self._load()
            if kept is None:
                raise Said("The settings for people could not be read, so none can be changed.", 503)
            if "out" in to:
                if not isinstance(to["out"], bool) or set(to) != {"out"}:
                    raise Said("out is true or false.")
                kept["out"] = to["out"]
            else:
                ticks = {k: v for k, v in to.items() if k != "id"}
                if not ticks or not set(ticks) <= set(TICKS) or not all(isinstance(v, bool) for v in ticks.values()):
                    raise Said("A tick is in, start or ask, and true or false.")
                got = self.book()
                if got is None:
                    raise Said("The Contacts app on that Mac could not be read, so nothing was changed.", 503)
                if not isinstance(to.get("id"), str) or to["id"] not in {c.id for c in got[0]}:
                    raise Said("That person isn't in the contacts now.", 404)
                kept["cards"][to["id"]] = {**self._ticks(kept, to["id"]), **ticks}
            self._save(kept)
        return self.view()

    def merged(self, keep: str, drop: str) -> None:
        """Two cards became one: what was off on either stays off."""
        with self._lock:
            kept = self._load()
            if kept is None or not (keep in kept["cards"] or drop in kept["cards"]):
                return
            a, b = self._ticks(kept, keep), self._ticks(kept, drop)
            kept["cards"][keep] = {k: a[k] and b[k] for k in TICKS}
            kept["cards"].pop(drop, None)
            self._save(kept)

    def add(self, who: dict) -> dict:
        name, ways = who.get("name"), who.get("ways")
        name = " ".join(name.split()) if isinstance(name, str) else ""
        if not 1 <= len(name) <= 80 or not name.isprintable():
            raise Said("Type their name.")
        level = next((n for i, n in self._types().items() if i != ADMIN and n == who.get("level")), None)
        if level is None:
            raise Said("Choose a level. Admin can only be given on that Mac.")
        if not isinstance(ways, list) or not 1 <= len(ways) <= 10 or not all(isinstance(w, str) and len(w) <= 200 for w in ways):
            raise Said("Type a number or an email.")
        handles = [handle_of(w) for w in ways]
        if None in handles:
            raise Said("One of those isn't a whole number, with its area code, or an email.")
        handles = list(dict.fromkeys(handles))
        if set(handles) & self.skip():
            raise Said("One of those is kept on that Mac as an old one, so it would not be used. Take it off there first.", 409)
        got = self.book()
        if got is None:
            raise Said("The Contacts app on that Mac could not be read, so nobody was added.", 503)
        if any(h in c.handles for c in got[0] for h in handles) or any(self.owner(h) for h in handles):
            raise Said("One of those is on a card already.", 409)
        if not self.app.add_card(name, level, handles):
            raise Said("The Contacts app didn't take the card. Add them in the Contacts app on that Mac.", 502)
        self.after()
        return {"ok": True}


# ---- the last door for texts: Hermes's BlueBubbles adapter, whoever is sending through it

def _sending(path: str) -> bool:
    return path == "/api/v1/chat/new" or (path.startswith("/api/v1/message/") and not path.startswith("/api/v1/message/query"))


def note(m) -> None:
    ids, id_ = NOTED.get(), m.get("guid") if isinstance(m, dict) else None
    if ids is not None and isinstance(id_, str) and id_:
        ids.append(id_)


async def members(adapter, guid: str) -> list | None:
    """Who a chat is with: the one handle in its name, or a group's members as BlueBubbles has them now."""
    if ";-;" in guid and ";+;" not in guid:
        return [guid.split(";-;")[-1]]
    if ";+;" not in guid:
        return None
    info = await adapter.get_chat_info(guid)
    got = [a for a in (info or {}).get("participants") or [] if isinstance(a, str) and a.strip()]
    return got or None


async def refusal(people, adapter, guid) -> str | None:
    """Why nothing may be sent to this chat now, or None. Whatever goes wrong here is a no."""
    import asyncio
    try:
        to = await members(adapter, guid) if isinstance(guid, str) else None
        return NO_MEMBERS if to is None else await asyncio.to_thread(people.why, to, STARTING.get())
    except Exception as e:
        log.error("daemons_levels: the check on who may be written to failed (%s): nothing is sent", type(e).__name__)
        return UNREAD


def install(cls, people) -> bool:
    """Wrap the adapter class's `_api_post`, which every text passes. Files pass attach.py's guard, which asks here too."""
    import asyncio
    was = getattr(cls, "_api_post", None)
    if was is None:
        return False
    if getattr(was, "_daemons_people", None) is not None:
        was._daemons_people[0] = people
        return True
    held = [people]

    @functools.wraps(was)
    async def _api_post(self, path, payload, *a, **kw):
        if _sending(path):
            to = payload.get("addresses") if path == "/api/v1/chat/new" else None
            why = (await asyncio.to_thread(held[0].why, to, STARTING.get())) if to else await refusal(held[0], self, payload.get("chatGuid"))
            if why:
                log.warning("daemons_levels: a text was not sent: %s", why)
                raise Held(why)
        got = await was(self, path, payload, *a, **kw)
        if path == "/api/v1/message/text":
            note(got.get("data") if isinstance(got, dict) else None)
        return got

    _api_post._daemons_people = held
    cls._api_post = _api_post
    return True


# ---- what Hermes begins by itself, not in answer: its send_message tool, and a timed job's delivery

def as_start(module, name: str) -> bool:
    """Make everything sent inside `module.name` ask the last door as "start". False when it is not there."""
    import asyncio
    was = getattr(module, name, None)
    if was is None:
        return False
    if getattr(was, "_daemons_start", False):
        return True
    if asyncio.iscoroutinefunction(was):
        @functools.wraps(was)
        async def begun(*a, **kw):
            t = STARTING.set("start")
            try:
                return await was(*a, **kw)
            finally:
                STARTING.reset(t)
    else:
        @functools.wraps(was)
        def begun(*a, **kw):
            t = STARTING.set("start")
            try:
                return was(*a, **kw)
            finally:
                STARTING.reset(t)
    begun._daemons_start = True
    setattr(module, name, begun)
    return True


def in_gateway(argv=None) -> bool:
    """Is this the gateway itself (`hermes gateway run`), and not Hermes in a terminal?"""
    argv = sys.argv if argv is None else argv
    return "gateway" in argv and "run" in argv


# ---- Hermes's own model has a shell, and programs there that text anyone at all. This stops the known ones, not a will to

_AROUND = re.compile(r"\bimsg\b[^|;&]*\b(?:send|rpc|react|typing)\b|\btell\s+app(?:lication)?\b[^\n]{0,20}\bMessages\b|\bApplication\(\s*[\"']Messages\b"
                     r"|\bcom\.apple\.(?:MobileSMS|iChat)\b|/api/v1/(?:message/(?!query)|chat/new)", re.I)
USE_TEXT = "Texts go only to people in the contacts. Tell the owner to text: text NAME: the words"
USE_TOOL = "No text goes that way, and no other program will send one. Call the tool text_contact with who and the words."     # C-862: in the owner's own chat


# C-865: and the ones that email. A command is read where one begins, so reading mail, or a file that speaks of it, is left alone. Every run is
# bounded: a long file must not hold the gateway up
_AT = (r"(?:^|[\n|;&({!]|(?:-l?c|[(\[,=])\s{0,9}[rfb]?[\"']{1,3}|\b(?:sudo|env|xargs|exec|nohup|command|then|do|else|if|while|until|time|timeout(?:[ \t]-\S{1,20}(?:[ \t]\d\S{0,9})?){0,3}[ \t]\S{1,20})[ \t])"
       r"[ \t]{0,40}(?:-\S{1,40}[ \t]{1,9}){0,4}(?:\w{1,40}=\S{0,200}[ \t]{1,9}){0,4}(?:[^\s|;&()\"'=]{0,200}/)?")
_TO = r"[\"']?[\s,]{1,40}[\"']?(?:-%s[-\w]|\$|[^\s\"'|;&]{1,100}@)"
_MAILS = re.compile("|".join((
    _AT + r"(?i:mail)" + _TO % r"(?![Hefu]\b)",                # -H, -e, -f and -u only read
    _AT + r"(?i:sendmail|mailx|s-nail|mutt|neomutt|msmtp|ssmtp|swaks|sendemail)" + _TO % "",
    r"\bhimalaya\b[^|;&\n]{0,200}\b(?:send|reply|forward|write)\b", r"\bgmail\s(?:\w{1,20}\s)?(?:send|reply|forward)\b[^|;&\n]{0,200}\s-", r"\bgog\s(?:-\S{1,40}\s){0,4}send\s",
    r"\b(?:import|from)\s{1,9}(?:[\w., ]{1,200},\s{0,9})?(?:aio)?smtplib\b", r"\bsmtplib\s{0,9}\.\s{0,9}[SL]MTP", r"\bimport\w{0,20}\(\s{0,9}[\"'](?:aio)?smtplib", r"[\"']nodemailer[\"']",
    r"(?i:\bsmtps?://|-starttls\s{1,9}smtp\b)")))
_MAIL_APP = re.compile(r"\b(?:app(?:lication)?|process)\s{0,9}(?:id\s{1,9})?\(?\s{0,9}[\"'](?:Mail|com\.apple\.mail|Microsoft Outlook)[\"']", re.I)
_SENDS = re.compile(r"\b(?:outgoing\s{0,9}message|send|reply|forward|redirect|keystroke)\b", re.I)
USE_MAIL_TOOL = ("No email goes that way, and no other program will send one. Call the tool email_contact with who, the subject and the words: the owner is shown them, and "
                 "their yes sends it.")
USE_MAIL = "No email goes that way: one goes only when the owner says yes to it, in their own chat with you. Don't try another way."


def _whole(v) -> str:
    """One thing a tool was given, as one text: a list is a command and its words."""
    if isinstance(v, dict):
        v = list(v.values())
    return " ".join(map(_whole, v)) if isinstance(v, (list, tuple, set)) else "" if v is None else str(v)


def mails(args) -> bool:
    """Would this email somebody? Each named argument is read by itself."""
    for v in args.values() if isinstance(args, dict) else [args]:
        text = re.sub(r"\\[nr]", "\n", re.sub(r"\\\r?\n", " ", _whole(v))).replace("\\", "")
        app = _MAIL_APP.search(text)
        if _MAILS.search(text) or (app and _SENDS.search(text, app.end())):
            return True
    return False


def _strings(v):
    if isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, (list, tuple, set)):
        for x in v:
            yield from _strings(x)
    elif v is not None:
        yield str(v)


def around(args) -> bool:
    """C-862: read as it was written, never as JSON: there a line's end is a letter n, and "ntell application" is no word of AppleScript's."""
    flat = re.sub(r"\\[nrt]|\s", " ", " ".join(_strings(args)))
    return bool(_AROUND.search(flat.replace("\\", "")))


# ---- for EUDAIMONIA, on this Mac alone

def make_key(path: Path, port: int) -> str | None:
    """The key in `path`, made the first time. None when others could read it, or it holds none."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w") as f:
            json.dump({"key": secrets.token_urlsafe(32), "url": f"http://127.0.0.1:{port}"}, f)
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        log.error("daemons_levels: %s can be read by others, so the people book is not opened: chmod 600 it", path)
        return None
    try:
        key = json.loads(path.read_text()).get("key")
    except (ValueError, AttributeError):
        key = None
    return key if isinstance(key, str) and len(key) >= 32 else None


def _handler(people, key: str, rooms=None, notices=None):
    class Handler(BaseHTTPRequestHandler):
        timeout, server_version, sys_version = 10, "people", ""

        def log_message(self, *a):
            pass

        def _say(self, status: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            for k, v in (("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _do(self, work) -> None:
            try:
                if not hmac.compare_digest((self.headers.get("X-People-Key") or "").encode(), key.encode()):
                    return self._say(401, {"error": "That key opens nothing here."})
                self._say(200, work())
            except Said as e:
                self._say(e.status, {"error": str(e)})
            except Exception as e:
                log.error("daemons_levels: the people book could not answer (%s)", type(e).__name__)
                self._say(500, {"error": "The people book could not answer."})

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 300_000:
                raise Said("Nothing was asked.")
            try:
                got = json.loads(self.rfile.read(n))
            except ValueError:
                got = None
            if not isinstance(got, dict):
                raise Said("That could not be read.")
            return got

        def _none(self):
            raise Said("There is nothing there.", 404)

        def do_GET(self):
            self._do(people.view if self.path == "/people" else self._none)

        def do_POST(self):
            work = {"/people/set": people.set, "/people/add": people.add, "/people/may": lambda b: may(people, b),
                    "/people/emails": lambda b: emails(people, b),
                    **({"/rooms/say": rooms.say, "/rooms/groups": rooms.groups, "/rooms/close": rooms.close, "/rooms/heard": rooms.heard} if rooms else {}),
                    **({"/notices": notices.view, "/notices/set": notices.set, "/notices/tell": notices.tell} if notices else {})}.get(self.path)
            self._do(lambda: work(self._body()) if work else self._none())
    return Handler


def may(people, b: dict) -> dict:
    """May one message go? For a sender on this Mac that is not Hermes (D-MAIL). Asked just before it is sent."""
    if not isinstance(b.get("to"), str) or b.get("how") not in TICKS:
        raise Said("Ask with to, and how: in, start or ask.")
    why = people.why(b["to"], b["how"])
    # wait: the no is not about them, so what they wrote is still to be read once it passes
    return {"may": why is None, **({"why": why, "wait": why in (OFF, UNREAD, UNKEPT)} if why else {})}


def emails(people, b: dict) -> dict:
    """The email each picked card is written to: the first it holds. For D-MAIL, which sends by its own program (C-844)."""
    ids = b.get("ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= 10 or not all(isinstance(i, str) for i in ids):
        raise Said("Ask with ids: one to ten cards.")
    got, skip = people.book(), people.skip()
    if got is None:
        raise Said("The Contacts app on that Mac could not be read, so nobody can be picked.", 503)
    cards, out = {c.id: c for c in got[0]}, []
    for i in dict.fromkeys(ids):
        if i not in cards:
            raise Said("That person isn't in the contacts now.", 404)
        email = next((h for h in cards[i].handles if "@" in h and h not in skip), None)
        if email is None:
            raise Said(f"There is no email on {cards[i].name}'s card.", 409)
        out.append({"id": i, "email": email})
    return {"emails": out}


def serve(people, path: Path | None = None, port: int = PORT, rooms=None, notices=None):
    """Open the book on 127.0.0.1. None, and nothing opened, when it cannot be: EUDAIMONIA then says so."""
    try:
        key = make_key(path or keyfile(), port)
        if key is None:
            return None
        s = ThreadingHTTPServer(("127.0.0.1", port), _handler(people, key, rooms, notices))
    except OSError as e:
        log.error("daemons_levels: the people book could not be opened: %s", type(e).__name__)
        return None
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, name="daemons_levels-people", daemon=True).start()
    log.info("daemons_levels: the people book is open to this Mac")
    return s
