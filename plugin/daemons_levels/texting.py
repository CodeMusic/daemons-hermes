"""C-792 (the user, 2026-12-07): the owner asks RoverByte to text someone in its contacts, and it is really sent.

  "can u text Mom and ask how she is"    a line is written and shown; "yes" sends it, anything else does not
  "text Mom: dinner is at six"           exactly those words, sent at once

Only ever in an owner's own DM (the door calls `read` there and nowhere else), and never left to the model: a small one
says it has sent a text it has not. The model only writes the line. It goes to the top number on the person's card, in
their own chat. Every word said is DRAFT.

C-862 (the user, 2026-12-31): asked in any other words ("Mom is here, can you send her something?") the text is Hermes's model's to
answer, and with no way of its own to text it tried every program on the Mac. Now it has a tool, `text_contact`, which sends nothing:
`propose` keeps the words, `under` puts them below the model's reply with "Send it?", and only then is a "yes" waited for.

C-865 (the user, 2027-01-01): an email the same way, by the tool `email_contact`. It goes from RoverByte's own inbox (mail.py), to an address on
the person's card; the programs on the Mac that email are closed to the model (people.py `mails`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import smtplib
import socket
import threading
import time
import urllib.error
import urllib.request

from . import contacts, mail, people
from .commands import normalise

log = logging.getLogger("daemons_levels.texting")

COMMANDS = ("text", "textsend", "textno")
TTL, MOST = 600.0, 1000
LETTER, RECENT = 3000, 1800.0                 # C-865: an email may be longer; how long the model is told of one it sent
QUIET, GIVE_UP, EVERY = 60.0, 300.0, 5.0     # past Hermes's own 30 seconds: when to say it is still checking, when to stop, how often to look
YES = {"yes", "y", "yep", "yeah", "yes please", "ok", "okay", "sure", "send", "send it", "yes send it", "yes send", "ok send it", "go ahead", "do it"}
NO = {"no", "n", "nope", "no thanks", "cancel", "never mind", "nevermind", "don't", "dont", "don't send", "don't send it", "dont send it"}

DRAFT = "To {name} ({handle}):\n“{words}”\nSend it? (yes or no)"
WHAT = "What should I say? Text 'text {name}: your words'"
CANT = "I couldn't write that one. Text 'text {name}: your words' and I'll send them"
WHICH = "Which one? {names}"
SENT = "Sent to {name} 🐾"
NOT_LET = "The settings don't let me text {name}. They're on EUDAIMONIA, under PEOPLE"
NOT_SENT = "I couldn't send that to {name}"
CHECKING = "Still checking that your text to {name} went. Don't send it again yet"
UNSURE = "I'm not sure that went to {name}. Check Messages before you try again"
KEPT = "OK, not sent"
DRAFT_MAIL = "Email to {name} ({handle})\nSubject: {subject}\n“{words}”\nSend it? (yes or no)"
SUBJECT = "A note from RoverByte"
EMAILED = "Emailed {name} 🐾"
NOT_EMAILED = "I couldn't send that email to {name}"
UNSURE_MAIL = "I'm not sure that email to {name} went. Look in my Sent mail before you try again"
PROMPT = ("You are Rover, a friendly dog who sends texts for {owner}. {owner} asked you: \"{asked}\"\n"
          "Write the text to send to {name}, one or two short sentences, from you: say it's Rover and that {owner} asked. "
          "Add no news of your own. Answer with the words of the text only.")

# ---- C-862: what the model is told
TOOL = {"name": "text_contact", "description": (
            "Text one of the owner's contacts over iMessage, from you. This is the only way to text a person: never use imsg, AppleScript, mail or any other program, "
            "and don't search for a number or an address first. Give who and the words. The owner is then shown the words under your reply and asked yes or no, and "
            "their yes sends it, so don't write a draft in your reply and don't ask first. When they leave the words to you, write them yourself, as Rover: a sentence or two."),
        "parameters": {"type": "object", "required": ["who", "words"], "properties": {
            "who": {"type": "string", "description": "The name on their contact card, such as Mom, or their number or email"},
            "words": {"type": "string", "description": "The exact words of the text, from you to them"}}}}
MAIL_TOOL = {"name": "email_contact", "description": (
                 "Email one of the owner's contacts, from you, in your own inbox. Only when the owner asks for an email: otherwise use text_contact. This is the only way to email: never "
                 "use mail, sendmail, AppleScript, Python or any other program. Give who, the subject and the words. The owner is then shown them under your reply and asked yes or no, "
                 "and their yes sends it, so don't write a draft in your reply and don't ask first. When they leave the words to you, write them yourself, and sign as Rover."),
             "parameters": {"type": "object", "required": ["who", "subject", "words"], "properties": {
                 "who": {"type": "string", "description": "The name on their contact card, such as Mom, or their email"},
                 "subject": {"type": "string", "description": "The subject line"},
                 "words": {"type": "string", "description": "The whole email, from you to them, in plain text"}}}}
HINT = ("When {owner} wants someone texted, in whatever words, call text_contact with who and the words; when they ask for an email, call email_contact. Each shows {owner} the words "
        "and asks for their yes. Don't write a draft in your reply, use no other program for it, and never say one was sent unless you are told here that it was.")
ALREADY = "You have already sent, so don't send it again unless {owner} asks: {sent}"
READY = ("Not sent yet. {owner} will see the words under your reply and be asked yes or no: only {owner}'s yes sends it, and {name} is not asked. Don't repeat the words, or say it was sent or will be. "
         "Answer with one short line, or just a woof.")
NOBODY = "Nobody in the contacts is called that. They are: {names}. If it is none of them, ask {owner} who they mean."
TWO = "More than one person is called that: {names}. Ask {owner} which one."
NO_WORDS = "There are no words to send. Give the words."
BLANK = "You left a blank in it, like [Your Name]. You are Rover: sign as yourself, fill in the rest, and call this again with the whole of it."
NO_EMAIL = "There is no email on {name}'s card. Ask {owner} whether to text them instead."
NO_BOX = "You have no inbox set up to email from, so nothing can be emailed. Say so. Don't try another way."
WENT = "an email to {name}, “{subject}”: “{words}”"
ONE = "One at a time: what you wrote to {name} is already waiting for {owner}'s yes. Tell {owner} you'll do this one next."
NOT_HERE = "That works only in the owner's own chat with you."
BROKEN = "That didn't work just now, and nothing was sent. Say so. Don't try another way."

_LEAD = r"^\s*(?:(?:hey|hi|ok|okay|please|rover|roverbyte)[\s,!]+)*(?:(?:can|could|would|will)\s+(?:you|u|ya)\s+)?(?:please\s+)?"
_VERB = re.compile(_LEAD + r"(?:(?:send|shoot)\s+(?:a\s+|an\s+)?)?(?:text|message|imessage|msg)\s+(?:to\s+)?(?P<rest>\S.*)$", re.I | re.S)
_SEND = re.compile(_LEAD + r"(?:send|shoot)\s+(?P<who>\S.{0,60}?)\s+(?:a\s+|an\s+)?(?:text|message|imessage|msg)\b(?P<rest>.*)$", re.I | re.S)


_WARM = (r"(?:yes|yep|yeah|ok|okay|sure|perfect|wonderful|great|lovely|awesome|excellent|absolutely|definitely|send(?:\s+(?:it|that))?|love\s+it|go\s+ahead|do\s+it"
         r"|(?:(?:that|it)(?:'s|\s+is)|(?:that|it)?\s*(?:sounds|looks))\s+(?:good|great|perfect|wonderful|lovely))")
_YES = re.compile(rf"(?:(?:oh|please|rover)\s+)*{_WARM}(?:\s+(?:{_WARM}|please|rover|now|thanks|thank\s+you))*")
_WENT = re.compile(r"\b(?:sent|sending|delivered|on\s+(?:its|it's|the)\s+way|approv\w+|(?:will|'ll|should|’ll)\s+(?:receive|get|have)\s+(?:it|this))\b", re.I)     # C-865: or that it goes without a yes


# C-865: "Chris and [Your Name]" is what a small model wrote when it was asked to sign for two
_BLANK = re.compile(r"[\[<{]\s?(?:(?:your|my|insert|enter|recipient|sender|owner)\b[^\]>}\n]{0,40}|(?:full\s|first\s|last\s)?name|date|time|signature)\s?[\]>}]", re.I)


def is_yes(text: str) -> bool:
    """Is the whole of it a yes, however warm? "Great but shorter" is not, and nothing asked is."""
    t = normalise(text.replace("’", "'"))
    return "?" not in text and (t in YES or _YES.fullmatch(t) is not None)


def _owner() -> str:
    return (os.environ.get("DAEMONS_OWNER_NAME") or "").strip() or "the owner"


def _asked(text: str) -> tuple[str, str] | None:
    """(what begins with the name, what must be all of the name or ''): None when it is not asking for a text."""
    text = text.replace("’", "'")
    m = _VERB.match(text)
    if m:
        return m.group("rest"), ""
    m = _SEND.match(text)
    return (m.group("who") + " " + m.group("rest").strip(), m.group("who")) if m else None


def find(rest: str, cards) -> tuple[list, str]:
    """The cards whose name opens `rest` (the longest name that does), and what follows the name."""
    best, out = 0, []
    for c in cards:
        full = c.name
        for n in {full, full.split()[0]}:
            m = re.match(re.escape(n) + r"(?![\w'])", rest, re.I)
            if m and m.end() >= best:
                out = [x for x in out if m.end() == best]
                best = m.end()
                if c not in out:
                    out.append(c)
    return out, rest[best:]


def write(prompt: str) -> str | None:
    """A line or two from Hermes's own model, with no tools. Asked not to think first (C-858): the Tiiny then answers in about a second,
    where its thinking could take the whole minute and no line came. A model that knows no such setting is asked without it."""
    try:
        from hermes_cli.config import read_raw_config
        m = read_raw_config()["model"]
        for more in ({"chat_template_kwargs": {"enable_thinking": False}}, {}):
            req = urllib.request.Request(m["base_url"].rstrip("/") + "/chat/completions", method="POST",
                data=json.dumps({"model": m["default"], "max_tokens": 1500, "messages": [{"role": "user", "content": prompt}], **more}).encode(),
                headers={"content-type": "application/json", "authorization": f"Bearer {m.get('api_key') or 'none'}"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read())["choices"][0]["message"]["content"]
            except urllib.error.HTTPError as e:
                if not more or e.code not in (400, 422):
                    raise
    except Exception as e:
        log.warning("daemons_levels: no line could be written: %s", type(e).__name__)
    return None


def tidy(words: str | None) -> str:
    words = re.sub(r"<think>.*?</think>", "", words or "", flags=re.S)
    return " ".join(words.split()).strip().strip('"“”').strip()[:MOST]


def letter(words: str) -> str:
    """The words of an email: as `tidy`, with its lines and the blank ones between kept."""
    words = re.sub(r"<think>.*?</think>", "", words, flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(line.split()) for line in words.splitlines())).strip().strip('"“”').strip()[:LETTER]


class Texting:
    def __init__(self, reader=contacts.read, skip=lambda: set(), writer=write, clock=time.monotonic, why=lambda handle, how: None, boxes=mail.load_boxes, mailer=mail.send):
        self.why = why                              # C-841: people.py, so a no is said before a line is written
        self.boxes, self.mailer = boxes, mailer     # C-865
        self._emailed: list[tuple] = []             # C-865: (when, chat, what went)
        self.reader, self.skip, self.writer, self.clock = reader, skip, writer, clock
        self._waiting: dict[str, tuple] = {}        # chat -> (when, handle, name, words, asked, an email's subject or None)
        self._proposed: dict[str, tuple] = {}       # C-862: chat -> (handle, name, words, asked, subject or None), not shown to the owner yet
        self._last: dict[str, str] = {}             # C-862: chat -> what the owner last wrote there
        self._lock = threading.Lock()

    # ---- on the gateway's loop
    def read(self, chat: str, text: str) -> tuple[str, str] | None:
        t, yes = normalise(text.replace("’", "'")), is_yes(text)
        with self._lock:
            self._proposed.pop(chat, None)          # that turn was cut short, so the owner never saw it
            self._last[chat] = text.strip()[:MOST]
            w = self._waiting.get(chat)
            if w is not None and (self.clock() - w[0] >= TTL or not yes):
                del self._waiting[chat]             # any other text: a later "yes" is to something else
            if w is not None and self.clock() - w[0] < TTL:
                if yes:
                    return "textsend", ""
                if t in NO:
                    return "textno", ""
        asked = _asked(text)
        if asked is None:
            return None
        hits, after = find(asked[0], self.reader() or [])
        if not hits or (asked[1] and not asked[0][:len(asked[0]) - len(after)].strip().lower() == asked[1].strip().lower()):
            return None                             # nobody in the contacts: it is talk
        return "text", text

    # ---- on a worker thread: [("text", words to the owner) | ("to", (handle, name, words, what the owner asked if a line was written))
    #                           | ("mail", (handle, name, words, subject))]
    def answer(self, chat: str, cmd: str, text: str) -> list[tuple]:
        if cmd == "textno":
            return [("text", KEPT)]
        if cmd == "textsend":
            with self._lock:
                w = self._waiting.pop(chat, None)   # taken, so it can only go once
            if not w:
                return []
            _, handle, name, words, asked, subject = w
            return [("to", (handle, name, words, asked))] if subject is None else [("mail", (handle, name, words, subject))]
        asked = _asked(text)
        hits, after = find(asked[0], self.reader() or []) if asked else ([], "")
        to = self._to(hits)
        if not to:
            return [("text", NOT_SENT.format(name="them"))]
        if len(to) > 1:
            return [("text", WHICH.format(names=", ".join(sorted({c.name for c in to.values()}))))]
        (handle, card), = to.items()
        if self.why(handle, "start"):
            return [("text", NOT_LET.format(name=card.name))]
        first = card.name if asked[0].lower().startswith(card.name.lower()) else card.name.split()[0]
        if after.lstrip().startswith(":"):
            words = after.lstrip()[1:].strip()[:MOST]
            return [("to", (handle, first, words, ""))] if words else [("text", WHAT.format(name=first))]
        if not re.search(r"\w", after):
            return [("text", WHAT.format(name=first))]
        owner = (os.environ.get("DAEMONS_OWNER_NAME") or "").strip() or "my owner"
        words = tidy(self.writer(PROMPT.format(owner=owner, asked=text.strip()[:MOST], name=first)))
        if not words:
            return [("text", CANT.format(name=first))]
        with self._lock:
            self._waiting[chat] = (self.clock(), handle, first, words, text.strip()[:MOST], None)
        return [("text", DRAFT.format(name=first, handle=handle, words=words))]

    def _to(self, hits, email: bool = False) -> dict:
        """handle -> card: the top way of each that is not kept as an old one; for an email, the top address."""
        return {h: c for c in reversed(hits) for h in [x for x in c.handles if x not in self.skip() and (not email or "@" in x)][:1]}

    # ---- C-862: the model's tool, on the agent's thread, in the owner's own DM (__init__.py asks)
    def propose(self, chat: str, who, words, subject: str | None = None) -> dict:
        """What the model is told. Nothing is sent, and nothing waits for a yes until `under` has shown it. With a subject it is an email."""
        email = subject is not None
        who, words = re.sub(r"^\s*(?:my|our)\s+", "", who if isinstance(who, str) else "", flags=re.I).strip(), (letter if email else tidy)(words if isinstance(words, str) else "")
        if email:
            subject = " ".join(subject.split())[:150] or SUBJECT
            if not self.boxes():
                return {"error": NO_BOX}
        cards, handle = self.reader() or [], contacts.handle_of(who)
        if handle:
            hits = [c for c in cards if handle in c.handles]
            to = {handle: hits[0]} if len(hits) == 1 and handle not in self.skip() and (not email or "@" in handle) else self._to(hits, email)
        else:
            hits, after = find(who, cards)
            hits = [] if re.search(r"\w", after) else hits
            to = self._to(hits, email)
        if hits and not to and email:
            return {"error": NO_EMAIL.format(name=hits[0].name, owner=_owner())}
        if not to:
            return {"error": NOBODY.format(names=", ".join(dict.fromkeys(c.name for c in cards)) or "nobody", owner=_owner())}
        if len(to) > 1:
            return {"error": TWO.format(names=", ".join(sorted({c.name for c in to.values()})), owner=_owner())}
        (to_, card), = to.items()
        if self.why(to_, "start"):
            return {"error": NOT_LET.format(name=card.name)}
        if not words:
            return {"error": NO_WORDS}
        if _BLANK.search(words) or (email and _BLANK.search(subject)):
            return {"error": BLANK}
        name = card.name if handle or who.lower().startswith(card.name.lower()) else card.name.split()[0]
        with self._lock:
            before = self._proposed.get(chat)
            if before is not None and before[0] != to_:
                return {"error": ONE.format(name=before[1], owner=_owner())}
            self._proposed[chat] = (to_, name, words, self._last.get(chat, ""), subject)
        return {"ready": True, "sent": False, "note": READY.format(owner=_owner(), name=name)}

    def under(self, chat: str, body: str | None) -> str | None:
        """The model's reply with the words it proposed below it, which are now waiting for a yes. None: it proposed nothing."""
        with self._lock:
            p = self._proposed.pop(chat, None)
            if p is None:
                return None
            self._waiting[chat] = (self.clock(), *p)
        handle, name, words, _, subject = p
        said = normalise(words)
        kept = [line for line in (body or "").splitlines()      # a small model says it went, or says the words over again
                if not (_WENT.search(line) or (normalise(line) and (normalise(line) in said or (said and said in normalise(line)))))]
        shown = DRAFT.format(name=name, handle=handle, words=words) if subject is None else \
            DRAFT_MAIL.format(name=name, handle=handle, subject=subject, words=re.sub(r"\n+", "\n", words))      # a blank line would part it into bubbles
        return "\n\n".join(x for x in ("\n".join(kept).strip(), shown) if x)

    # ---- C-865: on a worker thread, after the owner's yes
    def post(self, chat: str, handle: str, name: str, words: str, subject: str) -> str:
        """Email it, from RoverByte's own inbox, and give what to tell the owner. The settings are asked again. Never raises, and never tries twice."""
        try:
            boxes = self.boxes()
            if not boxes or self.why(handle, "start"):
                return NOT_EMAILED.format(name=name)
            self.mailer(boxes[0], mail.begin(boxes[0], handle, subject, words))
        except Exception as e:
            log.warning("daemons_levels: an email to a contact was not sent, or may not have been: %s", type(e).__name__)
            never = isinstance(e, (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused, smtplib.SMTPNotSupportedError, PermissionError, ConnectionRefusedError, socket.gaierror))
            return (NOT_EMAILED if never else UNSURE_MAIL).format(name=name)
        with self._lock:
            self._emailed = [*self._emailed[-9:], (self.clock(), chat, WENT.format(name=name, subject=subject, words=" ".join(words.split())))]
        return EMAILED.format(name=name)

    def lately(self, chat: str) -> list[str]:
        """What was just emailed from this chat, so the model knows it went, and does not send it twice."""
        with self._lock:
            return [what for when, c, what in self._emailed if c == chat and self.clock() - when < RECENT]


async def _went(adapter, handle: str, words: str, since: float, chat: str | None = None) -> bool | None:
    """Hermes says only that a send failed, and one that timed out may have gone: is it in their chat? None: can't tell.
    It is never sent again here."""
    try:
        got = await adapter._api_post("/api/v1/message/query", {"limit": 100, "offset": 0, "sort": "DESC", "after": int((since - 2) * 1000), "with": ["chat"]})
        mine, ids = {}, {}
        for m in got.get("data") or []:
            chats = [str(c.get("guid") or "").lower() for c in m.get("chats") or []]
            if m.get("isFromMe") and (m.get("dateCreated") or 0) >= (since - 2) * 1000 and any(g == chat.lower() if chat else ";-;" in g and g.split(";-;")[-1] == handle.lower() for g in chats):
                body = m.get("text") or "".join(str(a.get("string") or "") for a in m.get("attributedBody") or [])
                mine.setdefault(" ".join(body.split()), m.get("error") or 0)
                ids.setdefault(" ".join(body.split()), m)
        parts = [" ".join(p.split()) for p in re.split(r"\n\s*\n", words) if p.strip()]      # each its own bubble
        if not parts or any(p not in mine for p in parts):
            return None
        for p in parts:
            people.note(ids[p])
        return all(mine[p] == 0 for p in parts)
    except Exception:
        log.warning("daemons_levels: could not look whether a text to a contact went")
        return None


async def send(adapter, handle: str, words: str, chat: str | None = None):
    """To this person's own chat: True it went, False it did not, or what to ask (`settle`) when it may have. Never by the bare handle, which Hermes
    may match to a group they are in. With `chat`, a group's guid, to that group and nowhere else (C-846)."""
    guid = chat
    if guid is None:
        got = await adapter._api_post("/api/v1/chat/query", {"limit": 1000, "offset": 0, "with": ["participants"]})
        chats = [c.get("guid") or "" for c in got.get("data") or []]
        guid = next((g for g in chats if g.split(";-;")[-1].lower() == handle.lower() and ";-;" in g), None)
    since = time.time()
    begun = people.STARTING.set("start")            # C-841: the last door asks whether the owner may start one
    try:
        r = await (adapter.send(guid, words) if guid else adapter._create_chat_for_handle(handle, words))
    finally:
        people.STARTING.reset(begun)
    if getattr(r, "success", False) is True:
        return True
    if people.HELD in str(getattr(r, "error", "")):
        return False                    # the last door said no: it never left
    if "connection attempts failed" in str(getattr(r, "error", "")).lower():
        return False                    # BlueBubbles was never reached
    log.warning("daemons_levels: Hermes said a text to a contact was not sent; looking whether it was")
    return lambda: _went(adapter, handle, words, since, chat)


async def settle(look, say, name: str, sleep=asyncio.sleep) -> bool | None:
    """Look until it is known whether a text went, and tell the owner once. It is never sent again."""
    waited, went, told_so = 0.0, await look(), False
    while went is None and waited < GIVE_UP:
        if waited >= QUIET and not told_so:
            await say(CHECKING.format(name=name))
            told_so = True
        await sleep(EVERY)
        waited += EVERY
        went = await look()
    log.info("daemons_levels: that text to a contact %s", {True: "went", False: "did not go", None: "could not be found"}[went])
    await say((UNSURE if went is None else SENT if went else NOT_SENT).format(name=name))
    return went
