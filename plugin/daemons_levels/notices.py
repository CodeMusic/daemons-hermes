"""C-847 (the user, 2026-12-26): TEXTS TO ME. A daemon's letter to the owner, or its question, told to them by text, its name first.

The one way a daemon's words reach the owner's phone first, and it reaches nobody else: EUDAIMONIA says what waits on them (`tell`),
and never where to. The address is one the owner picked from their own card, looked at again before each text. Everything is off
until they turn it on. Then, each time EUDAIMONIA asks:
  - only what came after its kind was turned on, and only from daemons not unticked
  - each once, ever: it is kept as told before it goes, and one that may have gone is not sent again
  - in the quiet hours nothing goes: what still waits when they end goes as one text
  - past the day's most, nothing more goes; it is where it always was, in D-MAIL or on its ticket

notices.json (0600, under HERMES_HOME) keeps the settings and what was told, by its key, never its words. Nothing here logs a word, a
name or an address. Every word said is DRAFT.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path

from .answers import about_of
from .contacts import handle_of, write_private
from .people import Said, masked

log = logging.getLogger("daemons_levels.notices")

KINDS = ("letters", "questions")
START = {"on": {}, "off": [], "to": None, "quiet": [21, 8], "most": 5, "told": {}, "held": [], "day": "", "n": 0, "last": None, "hush": 0}
MOST, ITEMS, WORDS, LINES, CHOICES = 20, 200, 300, 8, 8
KEPT, AGAIN = 90 * 86400.0, 600.0           # what was told is remembered this long after it last waited; a text that failed waits this long

LETTER = "{name} sent you a letter: “{words}”. It's in D-MAIL"
ASKS = "{name} asks ({ticket}): {words}"
READ = "Swipe on this and say 'read it' to have it here, or say your answer"
HOW = "Swipe on this to answer, or text 'answer {ticket}: your words'"
NUMBER = " (or a number)"
MORNING = "Rover here 🐾 While it was quiet:"
OPEN = "Text 'open questions' to answer"
MORE = "and {n} more, in D-MAIL and on your tickets"

UNREAD = "The settings for texts to you could not be read, so none is sent."
_LINK = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_KEY, _LANE, _TICKET = re.compile(r"[\w:.\-]{1,120}"), re.compile(r"[a-z0-9-]{1,40}"), re.compile(r"[A-Z]-\d{1,6}")


def default_notices_path(home: Path) -> Path:
    return home / "plugins" / "daemons_levels" / "notices.json"


def way_id(handle: str) -> str:
    return hashlib.sha256(handle.encode()).hexdigest()[:16]


def flat(v, most: int) -> str:
    """One line, with no link in it: a phone would open a picture of the page."""
    s = "".join(c for c in v if c.isprintable() or c.isspace()) if isinstance(v, str) else ""     # hidden first: one can break a link
    s = " ".join(_LINK.sub("(link)", s).split())
    return s if len(s) <= most else s[:most - 1].rstrip() + "…"


def _hour(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 23


class Notices:
    def __init__(self, path: Path | str, people, text, own=lambda: set(), clock=time.time, answers=None):
        """`answers`: what each text was about is kept there, for the replies (answers.py).
        `text(handle, words, ids)`: `ids` is given the texts' ids. True it went, False it did not, None it may have. `own`: RoverByte's own addresses, never the owner's."""
        self.path, self.people, self.text, self.own, self.clock = Path(path), people, text, own, clock
        self.answers = answers
        self._lock, self._telling = threading.RLock(), threading.Lock()
        self._wait = 0.0

    # ---- notices.json
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text())
        except FileNotFoundError:
            d = {}
        except (OSError, ValueError):
            raise Said(UNREAD, 503) from None
        d = {**START, **d} if isinstance(d, dict) else {}
        q = d.get("quiet")
        if not (d and isinstance(d["on"], dict) and isinstance(d["told"], dict) and isinstance(d["off"], list) and isinstance(d["held"], list)
                and isinstance(q, list) and len(q) == 2 and all(map(_hour, q)) and type(d["most"]) is int and type(d["n"]) is int and isinstance(d["hush"], (int, float))
                and all(isinstance(v, (int, float)) for v in [*d["on"].values(), *d["told"].values()])):
            raise Said(UNREAD, 503)
        return {**d, "on": dict(d["on"]), "told": dict(d["told"]), "off": list(d["off"]), "held": list(d["held"])}

    def _save(self, d: dict) -> None:
        try:
            write_private(self.path, json.dumps(d, sort_keys=True))
        except OSError:
            raise Said("The settings for texts to you could not be kept.", 503) from None

    # ---- where to
    def _ways(self) -> list[str]:
        """The numbers and emails on the owner's own card, theirs first, then numbers. A handle on two cards is nobody's,
        so a card sharing one with the owner's (a home email) is not theirs, and neither is that handle."""
        got = self.people.book()
        if got is None:
            raise Said("The Contacts app on that Mac could not be read, so no text goes to you.", 503)
        out = self.people.skip() | {handle_of(h) for h in self.own()}
        cards = got[0]
        seen: dict[str, int] = {}
        for c in cards:
            for h in set(c.handles):
                seen[h] = seen.get(h, 0) + 1
        alone = [[h for h in c.handles if h not in out and seen[h] == 1] for c in cards]
        hs = [h for c in alone if any(self.people.owner(h) for h in c) for h in c]
        return sorted(dict.fromkeys(hs), key=lambda h: (not self.people.owner(h), "@" in h))

    @staticmethod
    def _today(now: float) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(now))

    def _quiet(self, d: dict, now: float) -> bool:
        if now < d.get("hush", 0):
            return True                                 # "quiet today"
        (a, b), h = d["quiet"], time.localtime(now).tm_hour
        return a <= h < b if a <= b else h >= a or h < b

    # ---- the settings page
    def view(self, _b: dict | None = None) -> dict:
        d, now = self._load(), self.clock()
        return {"on": {k: k in d["on"] for k in KINDS}, "off": d["off"], "quiet": d["quiet"], "most": d["most"],
                "ways": [{"id": way_id(h), **masked(h), "picked": h == d["to"]} for h in self._ways()],
                "today": d["n"] if d["day"] == self._today(now) else 0, "last": d["last"],
                "hush": int(d["hush"] * 1000) if now < d["hush"] else None}

    def set(self, b: dict) -> dict:
        self.change(b)
        return self.view()

    def hush(self, on: bool) -> float:
        """Quiet until the morning after today, or not: when it ends."""
        with self._lock:
            d = self._load()
            t, (a, b) = time.localtime(self.clock()), d["quiet"]
            d["hush"] = time.mktime((t.tm_year, t.tm_mon, t.tm_mday + 1, START["quiet"][1] if a == b else b, 0, 0, 0, 0, -1)) if on else 0
            self._save(d)
            return d["hush"]

    def hushed(self) -> bool:
        """"Quiet today" was said, and it is not yet morning. Settings that cannot be read are quiet too."""
        try:
            return self.clock() < self._load()["hush"]
        except Said:
            return True

    def change(self, b: dict) -> None:
        """One setting at a time: {kind, on} | {lane, on} | {quiet: [from, until]} | {most} | {to} | {hush: false}"""
        if b == {"hush": False}:
            self.hush(False)
            return
        with self._lock:
            d, on = self._load(), b.get("on")
            if set(b) == {"kind", "on"} and b["kind"] in KINDS and isinstance(on, bool):
                if on:
                    ways = self._ways()
                    if d["to"] not in ways:
                        if not ways:
                            raise Said("There is no number or email on your own card.", 409)
                        d["to"] = ways[0]
                    d["on"].setdefault(b["kind"], self.clock())
                else:
                    d["on"].pop(b["kind"], None)
            elif set(b) == {"lane", "on"} and isinstance(b["lane"], str) and _LANE.fullmatch(b["lane"]) and isinstance(on, bool):
                d["off"] = sorted({*d["off"], b["lane"]} - ({b["lane"]} if on else set()))
            elif set(b) == {"quiet"} and isinstance(b["quiet"], list) and len(b["quiet"]) == 2 and all(map(_hour, b["quiet"])):
                d["quiet"] = b["quiet"]                 # the same hour twice: no quiet hours
            elif set(b) == {"most"} and type(b["most"]) is int and 1 <= b["most"] <= MOST:
                d["most"] = b["most"]
            elif set(b) == {"to"}:
                d["to"] = next((h for h in self._ways() if way_id(h) == b["to"]), None)
                if d["to"] is None:
                    raise Said("That isn't on your own card now.", 404)
            else:
                raise Said("That isn't one of these settings.")
            self._save(d)

    # ---- what waits on the owner, from EUDAIMONIA
    @staticmethod
    def _item(x) -> dict | None:
        if not isinstance(x, dict) or x.get("kind") not in KINDS or not isinstance(x.get("at"), (int, float)):
            return None
        key, lane, name, words, ticket = x.get("key"), x.get("lane"), flat(x.get("name"), 40).upper(), flat(x.get("words"), WORDS), x.get("ticket")
        if not (isinstance(key, str) and _KEY.fullmatch(key) and isinstance(lane, str) and _LANE.fullmatch(lane) and name and words):
            return None
        if x["kind"] == "questions" and not (isinstance(ticket, str) and _TICKET.fullmatch(ticket)):
            return None
        if name == "ROVERBYTE":                         # no name in front means the RoverByte who texts
            name = f"ROVERBYTE, for the {lane},"
        got = x.get("choices")
        choices = [flat(c, 80) or "…" for c in (got if isinstance(got, list) else [])[:CHOICES]]     # each keeps its number
        return {"key": key, "kind": x["kind"], "lane": lane, "at": x["at"] / 1000, "name": name, "words": words, "ticket": ticket, "choices": choices}

    @staticmethod
    def _line(x: dict) -> str:
        return LETTER.format(**x) if x["kind"] == "letters" else ASKS.format(**x)

    def _said(self, items: list[dict]) -> str:
        if len(items) == 1:
            x = items[0]
            if x["kind"] == "letters":
                return self._line(x) + "\n" + READ
            return "\n".join([self._line(x), *(f"{i} {c}" for i, c in enumerate(x["choices"], 1)), HOW.format(**x) + (NUMBER if x["choices"] else "")])
        more = len(items) - LINES
        return "\n".join([MORNING, *map(self._line, items[:LINES]), *([MORE.format(n=more)] if more > 0 else []), *([OPEN] if any(x["kind"] == "questions" for x in items) else [])])

    def tell(self, b: dict) -> dict:
        """All that waits on the owner now, the oldest first. At most one text goes for each asking."""
        got = b.get("items")
        if not isinstance(got, list) or len(got) > ITEMS:
            raise Said("Ask with items.")
        if not self._telling.acquire(blocking=False):
            return {"sent": False}                      # the one before is still going
        try:
            return {"sent": self._tell([x for x in map(self._item, got) if x])}
        finally:
            self._telling.release()

    def _tell(self, items: list[dict]) -> bool:
        with self._lock:
            d, now = self._load(), self.clock()
            if not d["on"]:
                return False
            was = json.dumps(d, sort_keys=True)
            if d["day"] != self._today(now):
                d["day"], d["n"] = self._today(now), 0
            here = {x["key"] for x in items}
            d["told"] = {k: now if k in here else t for k, t in d["told"].items() if k in here or now - t < KEPT}
            new = [x for x in items if x["key"] not in d["told"] and x["at"] >= d["on"].get(x["kind"], float("inf"))]
            for x in [x for x in new if x["lane"] in d["off"]]:
                d["told"][x["key"]] = now               # ticking them again tells nothing old
            new = [x for x in new if x["lane"] not in d["off"]]
            go = []
            if self._quiet(d, now):
                d["held"] = [x["key"] for x in new]
            else:
                held = [x for x in new if x["key"] in d["held"]]
                go = held or new[:1]
                if not go:
                    d["held"] = []
                elif d["n"] >= d["most"]:
                    d["told"].update({x["key"]: now for x in new})
                    d["held"], go = [], []
            to = d["to"]
            if go and (now < self._wait or to not in self._ways() or self.people.why(to, "start")):
                go = []
            if go:
                before = json.loads(json.dumps(d))
                d["told"].update({x["key"]: now for x in go})
                d["n"] += 1
                d["last"] = {"at": int(now * 1000), "went": None}
                d["held"] = []
            # told by the minute is near enough: the file is written when more than that has changed
            if go or self._changed(was, d):
                self._save(d)
        if not go:
            return False
        ids: list = []
        row = self.answers.begin([about_of(x) for x in go]) if self.answers is not None else None
        try:
            went = self.text(to, self._said(go), ids)
        except Said as e:                               # refused before anything began
            log.warning("daemons_levels: a text to the owner could not be sent (%s)", type(e).__name__)
            went = False
        except Exception as e:                          # a stopping gateway: it may already be with the texting app
            log.warning("daemons_levels: a text to the owner may not have gone (%s)", type(e).__name__)
            went = None
        if row is not None:
            self.answers.done(row, ids, went)
        with self._lock:
            d = self._load()
            if went is False:                           # it never left: later, as if it had not been tried
                self._wait = now + AGAIN
                for x in go:
                    d["told"].pop(x["key"], None)
                d["n"], d["held"] = max(0, d["n"] - 1), before["held"]
            d["last"] = {"at": int(now * 1000), "went": went}
            self._save(d)
        return went is not False

    @staticmethod
    def _changed(was: str, d: dict) -> bool:
        old = json.loads(was)
        return any(old[k] != d[k] for k in ("held", "day", "n")) or set(old["told"]) != set(d["told"]) or any(d["told"][k] - old["told"][k] > 86400 for k in old["told"])
