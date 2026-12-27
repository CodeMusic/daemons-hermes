"""C-850 (the user, 2026-12-26): the owner's reply to a daemon's text goes to that daemon. In this order:

  1. a swipe on a text goes to whoever sent it: a letter is answered in D-MAIL, a question on its ticket, talk in FIELDS
  2. a name first ("Bootrom, sounds good") goes to that daemon: to what it texted in the last 15 minutes, or else to its chat
  3. in a 1:1 with a daemon everything is its own (lead.py)
  4. all else is RoverByte's. Within 15 minutes of a daemon's text RoverByte asks, once for that text, "Was that for BOOTROM?"
     Nothing is passed on by guessing: a "no" gives RoverByte the words, as if it had not asked.

And "read it", "quiet today", "texts back on", "stop texts from Bootrom", "start texts from Bootrom".

Only ever in an owner's own DM (the door calls `read` and `wonder` there and nowhere else). An answer to a question is shown and
waits for "yes" (lead.py), since tickets are public. A tap back (a thumbs-up) is no answer. `read` and `wonder` run on the gateway's
loop and call nothing; `answer` runs on replies.py's worker threads.

answers.json (0600, under HERMES_HOME) keeps which text was about what: ids, lanes and daemons' names, never a word or an address.
Every word said is DRAFT.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from pathlib import Path

from .commands import at_name, normalise
from .contacts import write_private
from .lead import DOWN, FIELDS, KEPT, MOST, PUBLIC, WORDS_ONLY, Told, Unsure, Wrong
from .names import shown_name
from .people import Said
from .rooms import _ROVER
from .texting import NO, YES

log = logging.getLogger("daemons_levels.answers")

COMMAND = "reply"
RECENT, READABLE, TTL, KEPT_FOR, ROWS, LETTER_MOST = 900.0, 43200.0, 600.0, 30 * 86400.0, 200, 1500

WAS_THAT = "Was that for {name}? (yes or no)"
WAS_THAT_ANSWER = "Was that for {name}? It would answer {t}, “{q}”, with:\n“{words}”{public}\n(yes or no)"
WAS_THAT_ONE = "Was that for {names}? Say which, or no"
WHICH = "That was about more than one thing. {how}"
WHICH_LETTER = "For the letter, open D-MAIL"
WHICH_TICKET = "for {t}, text 'answer {t}: your words'"
WHICH_NAME = "Start with a name: {names}"
ANSWER = "Answer {t}, “{q}”, with:\n“{words}”"
WROTE = "{name} has your answer, in D-MAIL 🐾"
LETTER = "{name}: “{subject}”\n{body}"
CUT = "… The rest is in D-MAIL"
HUSHED = "OK, quiet until {hour} tomorrow. Text 'texts back on' to change that 🐾"
BACK_ON = "OK, they can text you again 🐾"
STOPPED = "OK, no more texts from {name}. Text 'start texts from {name}' to change that"
STARTED = "OK, {name} can text you 🐾"

_POLITE = r"(?:(?:hey|hi|ok|okay|please|rover|roverbyte)[\s,!]+)*"
_END = r"(?:\s+(?:please|thanks|thank you))?[\s.!?]*"
_QUIET = re.compile(_POLITE + r"(?:(?:be\s+)?quiet\s+(?:for\s+)?(?:today|the\s+day)|quiet\s+(?:un)?till?\s+(?:tomorrow|morning)|no\s+more\s+texts\s+today)" + _END, re.I)
_BACK = re.compile(_POLITE + r"(?:turn\s+)?texts\s+back\s+on" + _END, re.I)
_FROM = re.compile(_POLITE + r"(?P<on>stop|start)\s+(?:the\s+|all\s+)?texts?\s+from\s+(?:the\s+)?(?P<who>\S.{0,40}?)" + _END, re.I)
_READ = re.compile(r"(?:please\s+)?read\s+(?:it|that|this|(?:me\s+)?(?:the|that|it's|its)\s+letter|it\s+to\s+me|it\s+here)" + _END, re.I)
_NAMED = re.compile(r"\s*(?:(?:hey|hi|hello|ok|okay)[\s,!]+)?(?P<who>[A-Za-z][\w-]{1,30})\s*[,:]\s*(?P<words>\S.*)", re.S)


def default_answers_path(home: Path) -> Path:
    return home / "plugins" / "daemons_levels" / "answers.json"


def about_of(x: dict) -> dict:
    """What a told letter or question (notices.py) is, for a reply to it."""
    out = {"kind": x["kind"], "lane": x["lane"], "name": x["name"].rstrip(",")}
    return {**out, "ticket": x["ticket"]} if x["kind"] == "questions" else {**out, "letter": int(x["key"].rsplit(":", 1)[-1])}


def swiped(event) -> tuple[str | None, bool]:
    """(the id of the text this one answers, whether it is only a tap back on it)"""
    raw = getattr(event, "raw_message", None)
    d = raw.get("data") if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else raw
    tapped = isinstance(d, dict) and d.get("associatedMessageType") not in (None, "", 0, "0")
    id_ = getattr(event, "reply_to_message_id", None)
    return (id_ if isinstance(id_, str) and id_ else None), tapped


class Answers:
    def __init__(self, path: Path | str, lead, notices=lambda: None, clock=time.time):
        self.path, self.lead, self.notices, self.clock = Path(path), lead, notices, clock
        self._lock = threading.RLock()
        self._waiting: dict[str, tuple[float, dict]] = {}       # chat -> a text RoverByte asked about, not yet said yes to
        self._held: dict[str, str] = {}                         # chat -> its words, once the owner went on to something else
        self.rows = self._load()

    # ---- answers.json: {at, ids, about: [...], told: a letter or a question, asked: "Was that for" was said}
    def _load(self) -> list:
        try:
            d = json.loads(self.path.read_text())
            if isinstance(d, list) and all(isinstance(r, dict) and isinstance(r.get("ids"), list) and isinstance(r.get("about"), list) and r["about"]
                                           and isinstance(r.get("at"), (int, float)) for r in d):
                return d
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            pass
        log.error("daemons_levels: what the daemons' texts were about could not be read: a reply to an old one needs a name")
        return []

    def _save(self) -> None:
        now = self.clock()
        self.rows = [r for r in self.rows if now - r["at"] < KEPT_FOR][-ROWS:]
        try:
            write_private(self.path, json.dumps(self.rows, sort_keys=True))
        except OSError as e:
            log.error("daemons_levels: what a daemon's text was about could not be kept (%s)", type(e).__name__)

    def begin(self, about: list[dict], told: bool = True) -> dict:
        """A daemon's text is about to go: kept first, since it may be answered before it is known to have gone."""
        with self._lock:
            row = {"at": self.clock(), "ids": [], "about": about, "told": told, "asked": False}
            self.rows.append(row)
            self._save()
            return row

    def done(self, row: dict, ids: list[str], went: bool | None = True) -> None:
        with self._lock:
            if went is False:
                self.rows = [r for r in self.rows if r is not row]
            else:
                row["ids"] = list(dict.fromkeys(ids))
            self._save()

    def _of(self, id_: str | None) -> dict | None:
        with self._lock:
            return next((r for r in reversed(self.rows) if id_ in r["ids"]), None) if id_ else None

    def _recent(self, within: float = RECENT) -> list[dict]:
        """what was told in the last 15 minutes, the newest first"""
        with self._lock:
            now = self.clock()
            return [r for r in reversed(self.rows) if r["told"] and now - r["at"] < within]

    # ---- on the gateway's loop
    def read(self, chat: str, text: str, to: str | None = None, media: bool = False, tapped: bool = False) -> tuple[str, dict] | None:
        hit = self._read(chat, text, to, media, tapped)
        if hit is not None and hit[1]["do"] == "to":            # answered, so the next words are not wondered about
            with self._lock:
                for r in self.rows:
                    r["asked"] = r["asked"] or any(x in r["about"] for x in hit[1]["about"])
                self._save()
        return hit

    def _read(self, chat: str, text: str, to: str | None = None, media: bool = False, tapped: bool = False) -> tuple[str, dict] | None:
        """What this text answers or asks for here, or None. {"do": "rover"}: RoverByte is to have `words` after all."""
        if tapped:
            return None
        with self._lock:
            w = self._waiting.pop(chat, None)                   # any text at all: a later "yes" is to something else
            self._held.pop(chat, None)
        text = text.replace("’", "'")
        t = normalise(text)
        if w is not None and self.clock() - w[0] < TTL and not to:
            a = w[1]
            if not media and t in ("no", "n", "nope"):
                return COMMAND, {"do": "rover", "words": a["words"]}
            if not media and t in NO:
                return COMMAND, {"do": "kept"}
            if not media and len(a["about"]) == 1 and t in YES:
                return COMMAND, {"do": "to", "about": a["about"], "words": a["words"], "change": a.get("change")}
            named = [x for x in a["about"] if t == normalise(x["name"])]
            if not media and named:
                return COMMAND, {"do": "to", "about": named, "words": a["words"]}
            self._held[chat] = a["words"]
        row = self._of(to)
        if row is not None:
            got = None if media else self.lead.grammar.read(text)
            if got and got["do"] in ("answer", "question", "questions"):
                return None                                     # it says which itself
            named = self._named(text)
            about = [x for x in row["about"] if named and x["lane"] == named[0]]
            return COMMAND, {"do": "to", "about": about or row["about"], "words": named[1] if about else text.strip(), "media": media}
        if media:
            return None
        for rx, do in ((_QUIET, "hush"), (_BACK, "unhush")):
            if rx.fullmatch(text.strip()):
                return COMMAND, {"do": do}
        m = _FROM.fullmatch(text.strip())
        lane = m and self.lead.grammar.lanes.get(m.group("who").lower())
        if lane:
            return COMMAND, {"do": "tick", "lane": lane, "on": m.group("on").lower() == "start"}
        if _READ.fullmatch(text.strip()) and not to:            # plain enough to be known hours later
            told = self._recent(READABLE)
            letters = [x for x in (told[0]["about"] if told else []) if x["kind"] == "letters"]
            return (COMMAND, {"do": "to", "about": letters, "words": text.strip()}) if letters else None
        named = self._named(text)
        if named is None:
            return None
        about = next((got for got in ([x for x in r["about"] if x["lane"] == named[0]] for r in self._recent(READABLE if _READ.fullmatch(named[1]) else RECENT)) if got), None)
        return COMMAND, {"do": "to", "about": about or [{"kind": "talk", "lane": named[0], "name": self.lead.team[named[0]]}], "words": named[1]}

    def _named(self, text: str) -> tuple[str, str] | None:
        """(lane, the words after) for a text that opens with a daemon's name. RoverByte's own name is the RoverByte who texts."""
        m = _NAMED.fullmatch(text)
        who = m.group("who").upper() if m else ""
        lane = next((l for l, n in self.lead.team.items() if n and n.upper() == who and who != "ROVERBYTE"), None)
        return (lane, m.group("words").strip()) if lane else None

    def wonder(self, chat: str, text: str, to: str | None = None, media: bool = False, tapped: bool = False) -> tuple[str, dict] | None:
        """A text nobody else took. Was it for the daemon who texted just now? Asked once for each of its texts."""
        if media or tapped or not re.search(r"\w", text) or _ROVER.match(text) or at_name(text) or chat in self._held:
            return None
        with self._lock:
            recent = self._recent()
            if not recent or recent[0]["asked"] or (to and all(r["ids"] for r in recent)):
                return None                                     # a swipe on something else is to RoverByte
            recent[0]["asked"] = True
            self._save()
        return COMMAND, {"do": "wonder", "ask": {"about": recent[0]["about"], "words": text.strip()}}

    def held(self, chat: str) -> str | None:
        """The words RoverByte asked about and was not answered on: they were RoverByte's to hear."""
        return self._held.pop(chat, None)

    def leave(self, chat: str) -> None:
        with self._lock:
            self._waiting.pop(chat, None)
            self._held.pop(chat, None)

    # ---- on a worker thread
    def answer(self, chat: str, a: dict) -> tuple[str, dict | None]:
        """(what to say, what that text is about when it is a daemon's own)"""
        try:
            got = getattr(self, "_" + a["do"])(chat, a)
            return got if isinstance(got, tuple) else (got, None)
        except Unsure:
            return self.lead.told(Unsure()), None
        except (Wrong, Said) as e:
            return self.lead.told(e if isinstance(e, Wrong) else Told(str(e))), None

    def _kept(self, chat, a):
        return KEPT

    def _wonder(self, chat, a):
        said = self._was_that(a["ask"])
        if said is None:
            return self._which(a["ask"]["about"])
        with self._lock:                                        # only now is there a question for a "yes" to answer
            self._waiting[chat] = (self.clock(), a["ask"])
        return said

    def _was_that(self, ask: dict) -> str | None:
        about, words = ask["about"], ask["words"]
        if len(about) > 1:
            names = list(dict.fromkeys(x["name"] for x in about))
            if len(names) > 1:
                return WAS_THAT_ONE.format(names=" or ".join([", ".join(names[:-1]), names[-1]]))
            return None
        x = about[0]
        if x["kind"] == "questions":
            try:
                q, change = self._change(x["ticket"], words)
                ask["change"] = change
                return WAS_THAT_ANSWER.format(name=x["name"], t=x["ticket"], q=q, words=change["choice"] or change["words"], public=PUBLIC)
            except (Wrong, Unsure):
                pass                                            # still asked: a yes looks again, and shows it then
        return WAS_THAT.format(name=x["name"])

    def _change(self, t: str, words: str) -> tuple[str, dict]:
        k = self.lead._look(t)
        choice, words = self.lead.pick([str(c) for c in k.get("choices") or []], words)
        q = " ".join(str(k.get("question") or k.get("title") or "").split())
        return (q if len(q) <= 120 else q[:119].rstrip() + "…"), {"do": "answer", "t": t, "words": "" if choice else words, "choice": choice}

    def _to(self, chat, a):
        about, words = a["about"], a["words"].strip()[:MOST]
        if a.get("media"):
            return WORDS_ONLY.format(who=shown_name(about[0]["name"])).split(". ")[0]
        if len(about) > 1 and _READ.fullmatch(words):
            letters = [x for x in about if x["kind"] == "letters"]
            about = letters or about
        if len(about) > 1:
            return self._which(about)
        x = about[0]
        if x["kind"] == "talk":
            return self.lead._once(chat, {"who": x["lane"], "words": words}), x
        if x["kind"] == "letters":
            if _READ.fullmatch(words):
                return self._letter(x)
            self.lead.call("POST", FIELDS + "/api/dmail", {"re": x["letter"], "body": words})
            return WROTE.format(name=x["name"])
        if a.get("change"):                                     # shown already, and said yes to
            return self.lead._yes(chat, {"change": a["change"]})
        q, change = self._change(x["ticket"], words)
        return self.lead._show(chat, ANSWER.format(t=x["ticket"], q=q, words=change["choice"] or change["words"]), change, public=True)

    @staticmethod
    def _which(about: list[dict]) -> str:
        names = list(dict.fromkeys(shown_name(x["name"]) for x in about))
        if len(names) > 1:
            return WHICH.format(how=WHICH_NAME.format(names=", ".join(names)))
        how = [WHICH_TICKET.format(t=x["ticket"]) for x in about if x["kind"] == "questions"]
        if any(x["kind"] == "letters" for x in about):
            how.insert(0, WHICH_LETTER)
        how = "; ".join(how)
        return WHICH.format(how=how[:1].upper() + how[1:])

    def _letter(self, x: dict) -> tuple[str, dict]:
        got = self.lead.call("POST", FIELDS + "/api/dmail", {"do": "letter", "id": x["letter"]}).get("letter")
        if not isinstance(got, dict):
            raise Wrong(DOWN)
        body = re.sub(r"\n\s*\n+", "\n", re.sub(r"https?://\S+", "(link)", str(got.get("body") or "").strip()))
        body = body if len(body) <= LETTER_MOST else body[:LETTER_MOST].rstrip() + CUT
        return LETTER.format(name=x["name"], subject=" ".join(str(got.get("subject") or "").split()), body=body), x

    def _settings(self):
        n = self.notices()
        if n is None:
            raise Wrong(DOWN)
        return n

    def _hush(self, chat, a):
        until = time.localtime(self._settings().hush(True)).tm_hour
        return HUSHED.format(hour=f"{until % 12 or 12} {'am' if until < 12 else 'pm'}")

    def _unhush(self, chat, a):
        self._settings().hush(False)
        return BACK_ON

    def _tick(self, chat, a):
        self._settings().change({"lane": a["lane"], "on": a["on"]})
        return (STARTED if a["on"] else STOPPED).format(name=shown_name(self.lead.team.get(a["lane"]) or a["lane"]))
