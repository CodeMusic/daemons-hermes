"""E-179 (the user, 2026-12-26): a chat in FIELDS with somebody from the contacts, who needs no account: it reaches them as
texts from RoverByte's number, each beginning with who is speaking, and while it is open what they text comes back to it.

Their own chat with RoverByte stays private: only what they write while a room is open goes to FIELDS, nothing from before,
and nothing that begins with "Rover", which RoverByte answers as always. The first text says all this, and that STOP leaves it.

A room is one person, by the numbers and emails on their card. Every text passes the last door (people.py) as one the owner
begins, and theirs are taken only while they may write in. A room closes when the owner closes it, when they leave, or after
a day with nothing said: FIELDS says so to them, and should FIELDS be gone, DAY and an hour ends it here all the same.

rooms.json (0600, under HERMES_HOME) keeps the open rooms and what FIELDS has not yet taken. Nothing here logs a name, a
number or a word. Every word said is DRAFT.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import functools
import json
import logging
import re
import threading
import time
from pathlib import Path

from . import texting
from .contacts import handle_of, write_private
from .people import Said

log = logging.getLogger("daemons_levels.rooms")

DAY, OVER, KEPT = 86400.0, 90000.0, 7 * 86400.0      # quiet this long: FIELDS closes it; it ends here; it is forgotten
OPEN_MOST, LINES_MOST, TEXT_MOST = 20, 500, 4000
LOOK, EVERY = 45.0, 5.0                              # a text that may have gone is looked for this long

OPENED = ("Rover here 🐾 {who} opened a chat with you{with_}. What you text back goes to them, not to me, until it closes. "
          "Start with “Rover” to talk to me, or text STOP to leave it.")
CLOSED = "{who} closed that chat. Texts here come to me again 🐾"
QUIET = "That chat went quiet, so it's closed. Texts here come to me again 🐾"
LEFT = "OK, you've left that chat. Texts here come to me again 🐾"
FILE = "(sent a picture or a file, which isn't shown here)"

_ROVER = re.compile(r"^\W*(?:(?:hey|hi|hello|ok|okay)\W+)?rover(?:byte)?(?!\w)", re.I)
_ID = re.compile(r"[0-9a-f-]{36}")


def default_rooms_path(home: Path) -> Path:
    return home / "plugins" / "daemons_levels" / "rooms.json"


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

    def _with(self, handle: str) -> dict | None:
        """The open room this handle is in; one gone quiet past OVER is ended on the way."""
        for r in self.rooms.values():
            if r["open"] and handle in r["handles"]:
                if self.clock() - r["last"] < OVER:
                    return r
                self._end(r, "quiet")
                self._save()
        return None

    # ---- on the gateway's loop, for the door
    def catch(self, sender: str, text: str, media: bool = False) -> str | None:
        """A text from one person: "kept" for FIELDS, "left" when it was STOP, None when it is RoverByte's as ever."""
        h = handle_of(sender)
        with self._lock:
            r = self._with(h) if h else None
            if r is None or _ROVER.match(text or ""):
                return None
            if re.sub(r"\W", "", text or "").lower() == "stop":
                self._end(r, "left")
                self._save()
                return "left"
            words = (text or "").strip()[:TEXT_MOST]
            if media:
                words = FILE if words in ("", "(attachment)") else f"{words}\n{FILE}"
            r["n"] += 1
            r["lines"] = [*r["lines"], {"n": r["n"], "text": words, "at": self.clock()}][-LINES_MOST:]
            r["to"], r["last"] = h, self.clock()        # an answer goes where they last wrote from
            self._save()
            return "kept"

    # ---- for FIELDS, on the people book's threads
    def _room(self, b: dict) -> str:
        if not isinstance(b.get("room"), str) or not _ID.fullmatch(b["room"]):
            raise Said("Ask with room.")
        return b["room"]

    def _text(self, to: str, words: str) -> bool | None:
        """True it went, False it did not, None it may have. It is never sent again."""
        if self.adapter is None or self.loop is None or not self.loop.is_running():
            raise Said("RoverByte isn't connected to its texting app just now.", 503)

        async def go():
            try:
                r = await self.send(self.adapter, to, re.sub(r"\n\s*\n", "\n", words))      # one bubble
            except Exception as e:
                log.warning("daemons_levels: a chat's text could not be sent (%s)", type(e).__name__)
                return False                        # it failed before it reached the texting app
            if not callable(r):
                return r
            waited, went = 0.0, await r()
            while went is None and waited < LOOK:
                await asyncio.sleep(EVERY)
                waited += EVERY
                went = await r()
            return went
        try:
            return asyncio.run_coroutine_threadsafe(go(), self.loop).result(timeout=LOOK + 75)
        except (concurrent.futures.TimeoutError, TimeoutError):
            return None

    def _begin(self, id_: str, b: dict) -> dict:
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
            if sum(r["open"] for r in self.rooms.values()) >= OPEN_MOST:
                raise Said("Too many chats are open. Close one first.", 409)
            now = self.clock()
            r = self.rooms[id_] = {"handles": handles, "to": to, "open": True, "why": "", "n": 0, "lines": [], "last": now, "who": ""}
            self._save()                            # before it goes: they may answer at once
        return r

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
            words = OPENED.format(who=who, with_=with_) + "\n" + words
        elif not r["open"]:
            raise Said("That chat is closed.", 410)
        else:                                       # asked again at the last door
            why = self.people.why(r["to"], "start")
            if why:
                raise Said(f"{why[:1].upper()}{why[1:]}.", 409)
        try:
            went = self._text(r["to"], words)
        except Said:
            went = False
            if not first:
                raise
        with self._lock:
            if went is False:
                if first:
                    self.rooms.pop(id_, None)
                    self._save()
                why = self.people.why(r["to"], "start")
                raise Said(f"{why[:1].upper()}{why[1:]}." if why else "RoverByte's texting app didn't send it.", 409 if why else 502)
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
            self._text(r["to"], QUIET if quiet else CLOSED.format(who=r["who"]))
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
                out[id_] = {"open": r["open"], "why": r["why"], "lines": r["lines"]}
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
