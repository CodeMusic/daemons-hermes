"""daemons_levels (C-745): the hub client, the level rules, and the door (pre_gateway_dispatch: strangers held as
requests, Hermes's allow-list following the hub, sessions ended on a change of type) and the tool gate
(pre_tool_call: every tool a texter's level does not allow refused, and a type's dailyLimit of creative jobs kept), and
the media guard (transform_llm_output, transform_tool_result: a guest's reply sends only the creative skills' files),
and the attachment chokepoint (C-754: BlueBubblesAdapter._send_attachment, which every file sent over iMessage passes:
anything but the owner's own DM gets only those files), and Hermes's @file: expansion off in the gateway (C-770)."""
from __future__ import annotations

import importlib
import json
import logging

from . import answers, attach, mail, notices, once, passing, people, post, redact, refs, rooms, texting
from .admin import Admin
from .contacts import Contacts, default_contacts_path
from .manners import Manners, install as install_manners
from .notify import Notifier, default_notify_path
from .door import DISPATCH_TIMEOUT, OWNER_LEVEL, PLATFORM, Door, _NoHub, default_seen_path, owner_handles, widened_owners
from .gate import DailyCount, Gate, default_counts_path
from .hub import Hub, keyfile_path, load_config
from .lead import Lead
from .levels import allowed
from .media import MediaGuard
from .names import Names
from .perspective import ROVERBYTE, Forms
from .replies import Replies, default_home
from .texting import Texting

__all__ = ["Hub", "Door", "Gate", "load_config", "allowed", "register", "preload_pools", "nudges_on"]

POOLS = "daemons_pools"
log = logging.getLogger("daemons_levels")

_DOOR: Door | None = None
_GATE: Gate | None = None
_MEDIA: MediaGuard | None = None
_FORMS: Forms | None = None
_NAMES: Names | None = None
_BOOK = None                        # C-841: the people book's server, once a gateway has opened it


NUDGES = (("memory", "nudge_interval"), ("skills", "creation_nudge_interval"))
HERMES_NUDGE_DEFAULT = 10           # run_agent.py: both default to 10 when config.yaml does not say


def _read_hermes_config():
    """Hermes's config.yaml as it is on disk (hermes_cli/config.py read_raw_config: read only, never written); None
    outside Hermes or on any error."""
    try:
        from hermes_cli.config import read_raw_config
        return read_raw_config()
    except Exception:
        return None


def nudges_on(cfg) -> list[str]:
    """The background-review nudges Hermes would run with this config: each named while it is not 0. A value that
    cannot be read as Hermes reads it (int()) counts as on: fail closed (final review R1)."""
    on = []
    for section, key in NUDGES:
        sec = cfg.get(section) if isinstance(cfg, dict) else None
        v = sec.get(key, HERMES_NUDGE_DEFAULT) if isinstance(sec, dict) else HERMES_NUDGE_DEFAULT
        try:
            n = int(v)
        except (TypeError, ValueError):
            n = HERMES_NUDGE_DEFAULT
        if n != 0:
            on.append(f"{section}.{key}")
    return on


def _bluebubbles_class():
    """Hermes's BlueBubblesAdapter class, or None outside Hermes (or where its requirements are missing -- then no
    BlueBubbles adapter can exist in this process either, so there is nothing to guard)."""
    try:
        from gateway.platforms.bluebubbles import BlueBubblesAdapter
        return BlueBubblesAdapter
    except Exception:
        return None


def _owners():
    return _DOOR.owners if _DOOR is not None else set()


def _allowed(path) -> bool:
    return _MEDIA is not None and _MEDIA.allowed(path)


async def _refused_to(adapter, guid):
    """C-841: attach.py's question, before a file goes."""
    return await people.refusal(_DOOR.people, adapter, guid) if _DOOR is not None and _DOOR.people is not None else None


def _file_name(chat, path, given=None):
    """C-759: what iMessage calls a file sent to `chat`; None leaves it."""
    if _NAMES is None or _FORMS is None:
        return None
    return _NAMES.file(chat, _FORMS.speaking(chat), path, given)


def _on_reply(response_text: str = "", platform: str = "", **kw) -> str | None:
    """transform_llm_output: the media guard, then the daemon's name (Hermes takes only the first hook's answer, so
    the two are one). The guard's word stands whatever the name does."""
    out = _MEDIA.on_transform_llm_output(response_text=response_text, platform=platform, **kw)
    body = response_text if out is None else out
    named = _FORMS.label(body, platform) if body and _FORMS is not None else body
    asks = _proposed(named)
    return asks if asks is not None else out if named == body else named


def _own_dm() -> str | None:
    """The chat of the turn in progress, when it is the owner's own with RoverByte; None anywhere else, and when it can't be told."""
    who = _GATE._who() if _GATE is not None else None
    return who[1] if who and who[3] and who[1] else None


def _texting():
    return getattr(getattr(_DOOR, "replies", None), "texting", None)


def _proposed(body: str | None) -> str | None:
    """C-862: the reply with the words RoverByte would text somebody below it, and "Send it?". None when it proposed none."""
    try:
        to, chat = _texting(), _own_dm()
        return to.under(chat, body) if to is not None and chat else None
    except Exception:
        log.exception("daemons_levels: a text RoverByte proposed was not shown, so it will not be sent")
        return None


def _put_up(args, subject) -> str:
    try:
        to, chat = _texting(), _own_dm()
        if to is None or not chat:
            return json.dumps({"error": texting.NOT_HERE})
        return json.dumps(to.propose(chat, args.get("who"), args.get("words"), subject(args)), ensure_ascii=False)
    except Exception:
        log.exception("daemons_levels: the model's words to a contact could not be put up")
        return json.dumps({"error": texting.BROKEN})


def _text_contact(args=None, **kw) -> str:
    """C-862: the tool `text_contact`. It sends nothing: see texting.py. Never raises."""
    return _put_up(args, lambda a: None)


def _email_contact(args=None, **kw) -> str:
    """C-865: the tool `email_contact`, the same: an email, whether or not the model gave it a subject."""
    return _put_up(args, lambda a: str(a.get("subject") or ""))


def _on_texting(**kw):
    """pre_llm_call, C-862: with eighty tools to choose from, a small model is told each turn which one texts. Never raises."""
    try:
        chat = _own_dm() if _texting() is not None else None
        if not chat:
            return None
        sent = (_DOOR.passing.lately(chat) if getattr(_DOOR, "passing", None) is not None else []) + _texting().lately(chat)
        return {"context": "\n".join([texting.HINT.format(owner=texting._owner()), *([texting.ALREADY.format(owner=texting._owner(), sent=" ".join(sent))] if sent else [])])}
    except Exception:
        log.exception("daemons_levels: a turn goes out without how to text somebody")
        return None


def _quiet():
    """What Hermes is told of a text that was kept back: it went."""
    from gateway.platforms.base import SendResult
    return SendResult(success=True)


def _on_turn(platform: str = "", sender_id: str = "", **kw):
    """pre_llm_call, C-792: what a group has been saying, and whether RoverByte was spoken to. Never raises."""
    try:
        if _DOOR is None or _DOOR.manners is None or _FORMS is None:
            return None
        plat = platform or _FORMS._env("HERMES_SESSION_PLATFORM", "") or ""
        if str(getattr(plat, "value", plat)).lower() != PLATFORM:
            return None
        chat = _FORMS._env("HERMES_SESSION_CHAT_ID", "") or ""
        ctx = _DOOR.manners.context(chat, sender_id or _FORMS._env("HERMES_SESSION_USER_ID", "") or "")
        return {"context": ctx} if ctx else None
    except Exception:
        log.exception("daemons_levels: a group turn goes out without its manners")
        return None


def _on_passed(platform: str = "", sender_id: str = "", user_message="", **kw):
    """pre_llm_call, C-858: what became of the texts RoverByte sent for the owner. Its own hook, so a failure costs only itself."""
    try:
        if _DOOR is None or getattr(_DOOR, "passing", None) is None or _FORMS is None:
            return None
        plat = platform or _FORMS._env("HERMES_SESSION_PLATFORM", "") or ""
        if str(getattr(plat, "value", plat)).lower() != PLATFORM:
            return None
        ctx = _DOOR.passing.turn(_FORMS._env("HERMES_SESSION_CHAT_ID", "") or "", sender_id or _FORMS._env("HERMES_SESSION_USER_ID", "") or "", user_message)
        return {"context": ctx} if ctx else None
    except Exception:
        log.exception("daemons_levels: a turn goes out without what became of the texts sent for the owner")
        return None


def install_attachment_guard() -> bool:
    """C-754: wrap BlueBubblesAdapter._send_attachment (attach.py says why the class, and why only once)."""
    cls = _bluebubbles_class()
    if cls is None:
        log.info("daemons_levels: Hermes's BlueBubbles adapter is not importable here; no attachment guard needed")
        return False
    if not attach.install(cls, attach.AttachmentGuard(owners=_owners, allowed=_allowed, refused=_refused_to), _file_name):
        log.error("daemons_levels: BlueBubblesAdapter has no _send_attachment: the attachment guard is NOT on")
        return False
    return True


def install_once() -> bool:
    """C-758: wrap BlueBubblesAdapter.handle_message, so a text BlueBubbles posts again is not a new one (once.py)."""
    cls = _bluebubbles_class()
    if cls is None:
        return False
    if not once.install(cls, once.Once()):
        log.error("daemons_levels: BlueBubblesAdapter has no handle_message: a text posted twice will be handled twice")
        return False
    return True


def _references_module():
    """Hermes's agent/context_references.py, or None outside Hermes."""
    try:
        from agent import context_references
        return context_references
    except Exception:
        return None


def install_refs() -> bool:
    """C-770: the gateway expands no `@file:` (refs.py)."""
    module = _references_module()
    if module is None or not refs.install(module):
        log.warning("daemons_levels: Hermes's @file: expansion is not where it was; only the door takes it out of a guest's text")
        return False
    return True


def _types_of(hub) -> dict | None:
    st = hub.state()
    return {t["id"]: t["name"] for t in (st or {}).get("types") or [] if isinstance(t, dict) and t.get("id") and t.get("name")} or None


def open_book(argv=None) -> None:
    """C-841: the gateway alone opens it (`hermes gateway run`); any other Hermes program would take its address."""
    global _BOOK
    if _BOOK is None and people.in_gateway(argv):
        _BOOK = people.serve(_DOOR.people, rooms=_DOOR.rooms, notices=_DOOR.notices)


def _start_points() -> list:
    """Where Hermes begins a text by itself: (module, function); a module is None outside Hermes."""
    out = []
    for path, name in (("tools.send_message_tool", "_send_bluebubbles"), ("cron.scheduler", "_deliver_result")):
        try:
            out.append((importlib.import_module(path), name))
        except Exception:
            out.append((None, name))
    return out


def install_starts() -> bool:
    done = [people.as_start(m, name) for m, name in _start_points()]
    if not all(done):
        log.error("daemons_levels: Hermes's own ways to begin a text are not where they were: \"I can write to them\" is not asked "
                  "about there, only whether they may be answered")
    return all(done)


def register(ctx) -> None:
    """Put the door on pre_gateway_dispatch, the gate on pre_tool_call and the media guard on transform_llm_output
    and transform_tool_result, and wrap BlueBubblesAdapter._send_attachment (C-754). One Door (and one Hub) per process, which
    the gate shares -- one cache, one breaker; the door's sync thread starts with the first text the gateway passes
    it, so a CLI session that loads plugins never touches the allow-list."""
    global _DOOR, _GATE, _MEDIA, _FORMS, _NAMES
    if _DOOR is None:
        cfg = load_config()
        if cfg is None:
            log.warning("daemons_levels: no hub key (%s missing, unreadable or without a token): every guest is "
                        "refused until the hub is paired", keyfile_path())
        hub = Hub(*cfg) if cfg else _NoHub()
        _DOOR = Door(hub, seen_path=default_seen_path(), owners=owner_handles(), widened=widened_owners())
        _DOOR.autostart = True
    # final review R1: Hermes's background review (run_agent.py, every nudge_interval turns) forks an agent with the
    # memory and skills toolsets and NO session context, so no gate sees it: a guest's words could become a persistent
    # skill. While either nudge is on, the door lets no guest in (the owner's DMs are unaffected).
    on = nudges_on(_read_hermes_config())
    _DOOR.guests_refused = (", ".join(on) + " on in Hermes's config.yaml") if on else None
    if on:
        log.error("daemons_levels: EVERY GUEST IS REFUSED: %s is not 0 in Hermes's config.yaml, and its background "
                  "review runs outside any session, where no level applies. Set memory.nudge_interval and "
                  "skills.creation_nudge_interval to 0 and restart the gateway to let guests in.", " and ".join(on))
    if _GATE is None or _GATE.door is not _DOOR:
        _GATE = Gate(_DOOR, counts=DailyCount(default_counts_path()))
    if _MEDIA is None or _MEDIA.gate is not _GATE:
        _MEDIA = MediaGuard(_GATE)
    if _FORMS is None or _FORMS.hub is not _DOOR.hub:
        _FORMS = Forms(_DOOR.hub, timeout=DISPATCH_TIMEOUT)    # the door calls it on the gateway's loop
    _DOOR.forms = _FORMS                                        # C-748: commands answered at the door
    if _DOOR.notifier is None:
        _DOOR.notifier = Notifier(_DOOR.hub, default_notify_path())      # C-750: a text for each new daemon
    if _DOOR.replies is None or _DOOR.replies.forms is not _FORMS:
        _DOOR.replies = Replies(_DOOR.hub, _FORMS, default_home())
        door = _DOOR
        _DOOR.replies.table = lambda: door._table[1] if door._table else None
        _DOOR.replies.admin = Admin(_DOOR.hub, seen=lambda: dict(door.seen), owners=lambda: set(door.owners), after=door.let_in,
                                    card=lambda name, raw, level: door.contacts.app.add(name, raw, level))
    if _DOOR.replies.lead is None:
        forms, door = _FORMS, _DOOR                             # C-767: the project's daemons, by text
        lead = _DOOR.replies.lead = Lead(home=lambda chat: forms.form(chat) == ROVERBYTE or forms.back(chat, OWNER_LEVEL))
        _DOOR.replies.answers = answers.Answers(answers.default_answers_path(default_home()), lead, lambda: door.notices)   # C-850
        if _DOOR.notices is not None:
            _DOOR.notices.answers = _DOOR.replies.answers
    if _DOOR.contacts is None:
        door = _DOOR                                            # C-792: who may text is kept in Rover's contacts
        _DOOR.contacts = Contacts(_DOOR.hub, default_contacts_path(default_home()), owners=lambda: set(door.owners), after=door.kick)
    if _DOOR.people is None:
        door = _DOOR                                            # C-841: who may be written to, asked at the last door
        book = people.People(people.default_people_path(default_home()), owners=lambda: set(door.owners) | people.home(), skip=door.contacts.skipped,
                             after=door.contacts.soon, types=lambda: _types_of(door.hub))
        door.contacts.merged, _DOOR.people = book.merged, book
    cls = _bluebubbles_class()
    if cls is not None and not people.install(cls, _DOOR.people):
        _DOOR.guests_refused = _DOOR.guests_refused or "BlueBubblesAdapter has no _api_post, so nothing can check who is texted"
        log.error("daemons_levels: EVERY GUEST IS REFUSED: %s", _DOOR.guests_refused)
    if cls is not None:
        install_starts()
        if _DOOR.rooms is None:                                 # E-179: a chat in FIELDS with somebody from the contacts
            _DOOR.rooms = rooms.Rooms(rooms.default_rooms_path(default_home()), _DOOR.people)
        if _DOOR.notices is None:                               # C-847: a daemon's letters and questions, told to the owner
            texts = _DOOR.rooms
            _DOOR.notices = notices.Notices(notices.default_notices_path(default_home()), _DOOR.people, lambda to, words, ids: texts._text({"to": to}, words, ids),
                                            own=lambda: {b.address for b in mail.load_boxes()}, answers=_DOOR.replies.answers)
        if not rooms.install(cls, _DOOR.rooms):
            log.error("daemons_levels: BlueBubblesAdapter has no connect: no chat in FIELDS can text anyone")
    open_book()
    if _DOOR.replies.texting is None:
        contacts = _DOOR.contacts
        _DOOR.replies.texting = Texting(skip=contacts.skipped, why=lambda handle, how: _DOOR.people.why(handle, how))
    if _DOOR.passing is None:
        door = _DOOR                                            # C-858: somebody answered; whether to say so is RoverByte's choice
        _DOOR.passing = passing.Passing(passing.default_passing_path(default_home()), owners=lambda: door.owners, quiet=lambda: door.notices is not None and door.notices.hushed())
    _DOOR.replies.passing = _DOOR.passing
    if _DOOR.manners is None:
        cls = _bluebubbles_class()                              # C-792: manners in a group
        m = Manners()
        if cls is None or install_manners(cls, m, _quiet):
            _DOOR.manners = m
        else:
            log.error("daemons_levels: BlueBubblesAdapter has no send: no manners in a group")
    _NAMES = _DOOR.replies.names                                # one count of files, for commands and for replies
    ctx.register_hook("pre_llm_call", _on_turn)
    ctx.register_hook("pre_llm_call", _FORMS.on_pre_llm_call)         # C-748: the form's card, each turn
    ctx.register_hook("pre_llm_call", _on_passed)
    ctx.register_hook("pre_llm_call", _on_texting)
    ctx.register_tool(name="text_contact", toolset="daemons_texting", schema=texting.TOOL, handler=_text_contact, description="Text one of the owner's contacts, on their yes", emoji="🐾")
    ctx.register_tool(name="email_contact", toolset="daemons_texting", schema=texting.MAIL_TOOL, handler=_email_contact, description="Email one of the owner's contacts, on their yes", emoji="🐾")
    ctx.register_hook("pre_gateway_dispatch", _DOOR.on_dispatch)
    ctx.register_hook("pre_tool_call", _GATE.on_pre_tool_call)
    ctx.register_hook("transform_llm_output", _on_reply)
    ctx.register_hook("transform_tool_result", _MEDIA.on_transform_tool_result)
    post.register(ctx, lambda: _DOOR, _allowed)         # C-769: email, where mail_setup.py has been run
    install_attachment_guard()
    install_once()
    install_refs()
    redact.install()                    # the webhook's password stays out of Hermes's logs
    preload_pools()


def preload_pools():
    """Import daemons_pools once, now, through Hermes's own memory-provider loader (C-746). That loader puts a module
    in sys.modules before running it, so two chats whose agents are built at once could find it half-loaded and get
    no provider (the spike, docs/HERMES.md 8 step 0); loaded here, at plugin discovery, every later load finds it
    whole. Returns the provider it made (thrown away), or None -- not inside Hermes, not installed, or an error."""
    try:
        from plugins.memory import load_memory_provider
        return load_memory_provider(POOLS)
    except Exception:
        return None
