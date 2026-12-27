"""E-179 (the user, 2026-12-26): a chat in FIELDS with somebody from the contacts, who needs no account: it reaches them as
texts from RoverByte's number, each beginning with who is speaking, and while it is open what they text comes back to it.

Their own chat with RoverByte stays private: only what they write while a room is open goes to FIELDS, nothing from before,
and nothing that begins with "Rover", which RoverByte answers as always. The first text says all this, and that STOP leaves it.

A room is one person, by the numbers and emails on their card, or one group text RoverByte is already in (C-846): the texting app on
this Mac cannot begin a new one. Everyone in a group must be let, asked again with who is in it now before each line, and STOP from
any of them closes it for all, as a line there reaches them all.

Every text passes the last door (people.py) as one the owner begins, and theirs are taken only while they may write in. A room
closes when the owner closes it, when they leave, or after a day with nothing said: FIELDS says so to them, and should FIELDS be gone, DAY and an hour ends it here all the same.

rooms.json (0600, under HERMES_HOME) keeps the open rooms and what FIELDS has not yet taken. Nothing here logs a name, a
number or a word. Every word said is DRAFT.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path

from . import texting
from .contacts import handle_of, write_private
from .people import NOTED, Said, members

log = logging.getLogger("daemons_levels.rooms")

DAY, OVER, KEPT = 86400.0, 90000.0, 7 * 86400.0      # quiet this long: FIELDS closes it; it ends here; it is forgotten
OPEN_MOST, LINES_MOST, TEXT_MOST = 20, 500, 4000
LOOK, EVERY = 45.0, 5.0                              # a text that may have gone is looked for this long

OPENED = ("Rover here 🐾 {who} opened a chat with you{with_}. What you text back goes to them, not to me, until it closes. "
          "Start with “Rover” to talk to me, or text STOP to leave it.")
CLOSED = "{who} closed that chat. Texts here come to me again 🐾"
QUIET = "That chat went quiet, so it's closed. Texts here come to me again 🐾"
GROUP = ("Rover here 🐾 {who} opened a chat with this group{with_}. What you all text here goes to it, not to me, until it closes. "
         "Start with “Rover” to talk to me, or text STOP to close it.")
STOPPED = "OK, that chat is closed. Texts here come to me again 🐾"
UNKNOWN = "somebody not in your contacts"
LEFT = "OK, you've left that chat. Texts here come to me again 🐾"
FILE = "(sent a picture or a file, which isn't shown here)"

_ROVER = re.compile(r"^\W*(?:(?:hey|hi|hello|ok|okay)\W+)?rover(?:byte)?(?!\w)", re.I)
_ID = re.compile(r"[0-9a-f-]{36}")


def default_rooms_path(home: Path) -> Path:
    return home / "plugins" / "daemons_levels" / "rooms.json"


async def _none() -> dict:
    return {}


def _same(kept: str | None, chat: str) -> bool:
    """Hermes may name a group by its guid or by the last part of it."""
    return bool(kept) and kept.lower().split(";+;")[-1] == chat.lower().split(";+;")[-1]


def _words(v, most: int) -> str:
    return v.strip() if isinstance(v, str) and 0 < len(v.strip()) <= most else ""


class Rooms:
    def __init__(self, path: Path | str, people, send=texting.send, clock=time.time):
        self.path, self.people, self.send, self.clock = Path(path), people, send, clock
        self.adapter = self.loop = None
        self._lock = threading.RLock()
        self.rooms = self._load()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text())
            return d if isinstance(d, dict) and all(isinstance(r, dict) and isinstance(r.get("handles"), list) for r in d.values()) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            log.error("daemons_levels: the open chats could not be read, so none is open")
            return {}

    def _save(self) -> None:
        now = self.clock()
        self.rooms = {i: r for i, r in self.rooms.items() if r["open"] or now - r["last"] < KEPT}
        try:
            write_private(self.path, json.dumps(self.rooms, sort_keys=True))
        except OSError as e:
            log.error("daemons_levels: the open chats could not be kept (%s)", type(e).__name__)

    def here(self, adapter, loop) -> None:
        self.adapter, self.loop = adapter, loop

    def _end(self, r: dict, why: str) -> None:
        r["open"], r["why"], r["last"] = False, why, self.clock()

    def _with(self, handle: str | None, chat: str | None = None) -> dict | None:
        """The open room this group is, or else this handle's own; one gone quiet past OVER is ended on the way."""
        for r in self.rooms.values():
            if r["open"] and (_same(r.get("chat"), chat) if chat else not r.get("chat") and handle in r["handles"]):
                if self.clock() - r["last"] < OVER:
                    return r
                self._end(r, "quiet")
                self._save()
        return None

    # ---- on the gateway's loop, for the door
    def catch(self, sender: str, text: str, media: bool = False, chat: str | None = None) -> str | None:
        """A text from one person, or from one in the group `chat`: "kept" for FIELDS, "left" when it was STOP, None when it is RoverByte's as ever."""
        h = handle_of(sender)
        with self._lock:
            r = self._with(h, chat) if h else None
            if r is None or _ROVER.match(text or ""):
                return None
            if re.sub(r"\W", "", text or "").lower() == "stop":
                self._end(r, "left")
                r["by"] = self._name(h, r)
                self._save()
                return "left"
            words = (text or "").strip()[:TEXT_MOST]
            if media:
                words = FILE if words in ("", "(attachment)") else f"{words}\n{FILE}"
            r["n"] += 1
            r["lines"] = [*r["lines"], {"n": r["n"], "who": self._name(h, r), "text": words, "at": self.clock()}][-LINES_MOST:]
            r["last"] = self.clock()
            if not chat:
                r["to"] = h                             # an answer goes where they last wrote from
            self._save()
            return "kept"

    def _name(self, h: str, r: dict) -> str:
        """Who wrote, as their card has it; the owner as they are called in the chat."""
        if self.people.owner(h):
            return r["who"]
        try:
            return next((c.name for c in (self.people.book() or [()])[0] if h in c.handles), "") or UNKNOWN.capitalize()
        except Exception:
            return UNKNOWN.capitalize()

    # ---- for FIELDS, on the people book's threads
    def _room(self, b: dict) -> str:
        if not isinstance(b.get("room"), str) or not _ID.fullmatch(b["room"]):
            raise Said("Ask with room.")
        return b["room"]

    def _on(self, coro, wait: float):
        """Run this on the gateway's loop, and wait for it."""
        if self.adapter is None or self.loop is None or not self.loop.is_running():
            coro.close()
            raise Said("RoverByte isn't connected to its texting app just now.", 503)
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=wait)

    def _text(self, r: dict, words: str, ids: list | None = None) -> bool | None:
        """True it went, False it did not, None it may have. It is never sent again. `ids` is given the id of each text."""

        async def go():
            NOTED.set(ids)                              # this task's alone
            try:
                one = re.sub(r"\n\s*\n", "\n", words)        # one bubble
                got = await (self.send(self.adapter, "", one, chat=r["chat"]) if r.get("chat") else self.send(self.adapter, r["to"], one))
            except Exception as e:
                log.warning("daemons_levels: a chat's text could not be sent (%s)", type(e).__name__)
                return False                        # it failed before it reached the texting app
            if not callable(got):
                return got
            waited, went = 0.0, await got()
            while went is None and waited < LOOK:
                await asyncio.sleep(EVERY)
                waited += EVERY
                went = await got()
            return went
        try:
            return self._on(go(), LOOK + 75)
        except (concurrent.futures.TimeoutError, TimeoutError):
            return None

    def _why(self, r: dict) -> str | None:
        """Why this room may not be texted now. A group is asked about with who is in it now."""
        if not r.get("chat"):
            why = self.people.why(r["to"], "start")
            return f"{why[:1].upper()}{why[1:]}." if why else None
        try:
            now = self._on(members(self.adapter, r["chat"]), 40)
        except (concurrent.futures.TimeoutError, TimeoutError):
            now = None
        if not now:
            return "Who is in that group could not be read just now."
        r["handles"] = [handle_of(h) or h for h in now]
        return self._let(now)

    def _let(self, handles: list) -> str | None:
        if all(self.people.owner(h) for h in handles):
            return "There is nobody else in that group."
        why = self.people.why(handles, "start") or self.people.why(handles, "in")
        return f"Not everyone in that group may be texted: {why}." if why else None

    def _groups(self) -> list:
        """The group texts RoverByte is in, the last used first: (its id here, guid, its name, who is in it, when it was last used)."""
        try:
            got = self._on(self.adapter._api_post("/api/v1/chat/query", {"limit": 1000, "offset": 0, "with": ["participants", "lastMessage"]})
                           if self.adapter is not None else _none(), 40)
        except Said:
            raise
        except Exception as e:
            log.warning("daemons_levels: the group texts could not be read (%s)", type(e).__name__)
            raise Said("The group texts could not be read just now.", 503) from None
        book = self.people.book()
        if book is None:
            raise Said("The Contacts app on that Mac could not be read, so nobody can be texted.", 503)
        names = {h: c.name for c in book[0] for h in c.handles}
        out = []
        for c in got.get("data") or []:
            guid = c.get("guid") or ""
            hs = [p.get("address") for p in c.get("participants") or [] if isinstance(p.get("address"), str) and p["address"].strip()]
            others = [h for h in hs if not self.people.owner(h)]
            if ";+;" not in guid or not others:
                continue
            who = list(dict.fromkeys(names.get(handle_of(h)) or UNKNOWN for h in others))
            name = " ".join(str(c.get("displayName") or "").split())[:80] or ", ".join(who)
            out.append((hashlib.sha256(guid.encode()).hexdigest()[:32], guid, name, hs, who, (c.get("lastMessage") or {}).get("dateCreated") or 0))
        return sorted(out, key=lambda g: -g[5])

    def groups(self, _b: dict) -> dict:
        return {"groups": [{"id": i, "name": name, "people": who, "last": last, "may": self._let(hs) is None} for i, _, name, hs, who, last in self._groups()]}

    def _begin_group(self, id_: str, b: dict) -> dict:
        g = next((g for g in self._groups() if g[0] == b["group"]), None)
        if g is None:
            raise Said("RoverByte isn't in that group now.", 404)
        r = {"chat": g[1], "handles": [], "to": ""}
        why = self._why(r)
        if why:
            raise Said(why, 409)
        with self._lock:
            if self._with(None, g[1]):
                raise Said("That group is in another chat that is still open. Close that one first.", 409)
            return self._open(id_, r)

    def _open(self, id_: str, r: dict) -> dict:
        if sum(x["open"] for x in self.rooms.values()) >= OPEN_MOST:
            raise Said("Too many chats are open. Close one first.", 409)
        self.rooms[id_] = r = {**r, "open": True, "why": "", "n": 0, "lines": [], "last": self.clock(), "who": ""}
        self._save()                                # before it goes: they may answer at once
        return r

    def _begin(self, id_: str, b: dict) -> dict:
        if b.get("group"):
            return self._begin_group(id_, b)
        got = self.people.book()
        if got is None:
            raise Said("The Contacts app on that Mac could not be read, so nobody can be texted.", 503)
        card = next((c for c in got[0] if c.id == b.get("card")), None)
        if card is None:
            raise Said("That person isn't in the contacts now.", 404)
        skip = self.people.skip()
        handles = [h for h in card.handles if h not in skip]
        if any(self.people.owner(h) for h in handles):
            raise Said("That is your own card.", 409)
        to = next((h for h in handles if "@" not in h), None)
        if to is None:
            raise Said(f"There is no number on {card.name}'s card.", 409)
        why = self.people.why(to, "start") or self.people.why(to, "in")
        if why:
            raise Said(f"{why[:1].upper()}{why[1:]}.", 409)
        with self._lock:
            if any(self._with(h) for h in handles):
                raise Said(f"{card.name} is in another chat that is still open. Close that one first.", 409)
            return self._open(id_, {"handles": handles, "to": to})

    def say(self, b: dict) -> dict:
        """One line of a chat, as a text. The first opens it, and says so to them."""
        id_, who, text = self._room(b), " ".join(_words(b.get("who"), 80).split()), _words(b.get("text"), TEXT_MOST)
        if not who or not text:
            raise Said("Ask with who is speaking, and their words.")
        with self._lock:
            r = self.rooms.get(id_)
        words, first = f"{who}: {text}", r is None
        if first:
            names = [n for n in (_words(n, 40) for n in b.get("daemons") or [] if isinstance(n, str)) if n]
            r = self._begin(id_, b)
            r["who"] = who
            with_ = f", with {' and '.join(names)}, from the daemons" if names else ""
            words = (GROUP if r.get("chat") else OPENED).format(who=who, with_=with_) + "\n" + words
        elif not r["open"]:
            raise Said("That chat is closed.", 410)
        else:                                       # asked again at the last door
            why = self._why(r)
            if why:
                raise Said(why, 409)
        try:
            went = self._text(r, words)
        except Said:
            went = False
            if not first:
                raise
        if went is False:
            if first:
                with self._lock:
                    self.rooms.pop(id_, None)
                    self._save()
            why = self._why(r)
            raise Said(why or "RoverByte's texting app didn't send it.", 409 if why else 502)
        with self._lock:
            r["last"] = self.clock()
            self._save()
        return {"went": went}

    def close(self, b: dict) -> dict:
        id_, quiet = self._room(b), b.get("why") == "quiet"
        with self._lock:
            r = self.rooms.get(id_)
            if r is None or not r["open"]:
                return {"ok": True}
            self._end(r, "quiet" if quiet else "closed")
            self._save()
        try:
            self._text(r, QUIET if quiet else CLOSED.format(who=r["who"]))
        except Said:
            pass                                    # closed all the same
        return {"ok": True}

    def heard(self, b: dict) -> dict:
        """What was said in these rooms since FIELDS last took any: {rooms: {id: the last n it has}}."""
        asked = b.get("rooms")
        if not isinstance(asked, dict) or len(asked) > 100 or not all(isinstance(n, int) and not isinstance(n, bool) for n in asked.values()):
            raise Said("Ask with rooms.")
        out = {}
        with self._lock:
            kept = False
            for id_, n in asked.items():
                r = self.rooms.get(id_)
                if r is None:
                    out[id_] = {"open": False, "why": "gone", "lines": []}
                    continue
                if any(x["n"] <= n for x in r["lines"]):
                    r["lines"], kept = [x for x in r["lines"] if x["n"] > n], True
                out[id_] = {"open": r["open"], "why": r["why"], "lines": r["lines"], **({"by": r["by"]} if r.get("by") else {})}
            if kept:
                self._save()
        return {"rooms": out}


def install(cls, rooms: Rooms) -> bool:
    """Wrap the adapter class's `connect`, to know the adapter and its loop before anyone has texted."""
    was = getattr(cls, "connect", None)
    if was is None:
        return False
    if getattr(was, "_daemons_rooms", None) is not None:
        was._daemons_rooms[0] = rooms
        return True
    held = [rooms]

    @functools.wraps(was)
    async def connect(self, *a, **kw):
        ok = await was(self, *a, **kw)
        if ok:
            held[0].here(self, asyncio.get_running_loop())
        return ok

    connect._daemons_rooms = held
    cls.connect = connect
    return True
