"""E-179: a chat in FIELDS with somebody from the contacts. Only 555 numbers and @example.com; nothing here sends."""
import asyncio
import json
import stat
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from daemons_levels import door as door_mod, people as p, rooms as r, texting
from daemons_levels.contacts import Card
from test_door import dispatch, dm, group, world  # noqa: F401
from test_people import adapter

ME, KIM, KIM2, SAM = "+16135550100", "+16135550101", "kim@example.com", "+16135550102"
A, B = "00000000-0000-4000-8000-00000000000a", "00000000-0000-4000-8000-00000000000b"


@pytest.fixture
def w(tmp_path):
    w = SimpleNamespace(cards=[Card("k", "Kim Example", "Family", (KIM, KIM2)), Card("s", "Sam Example", "Friend", (SAM,)),
                               Card("e", "Email Only", "Friend", ("only@example.com",)), Card("m", "Me", "Admin", (ME,))],
                        sent=[], went=True, now=1000.0, skip=set())
    w.people = p.People(tmp_path / "people.json", lambda: {ME}, lambda: None if w.cards is None else (w.cards, []), object(), skip=lambda: w.skip)

    async def send(adapter, to, words):
        w.sent.append((to, words))
        if isinstance(w.went, Exception):
            raise w.went
        return w.went
    w.make = lambda: r.Rooms(tmp_path / "rooms.json", w.people, send, lambda: w.now)
    w.rooms, w.path = w.make(), tmp_path / "rooms.json"
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    w.loop = loop
    w.rooms.here(object(), loop)
    yield w
    loop.call_soon_threadsafe(loop.stop)
    t.join()
    loop.close()


def say(w, text="hi", room=A, card="k", who="Alex", **kw):
    return w.rooms.say({"room": room, "card": card, "who": who, "text": text, **kw})


def lines(w, n=0, room=A):
    got = w.rooms.heard({"rooms": {room: n}})["rooms"][room]
    return got["open"], got["why"], [x["text"] for x in got["lines"]]


def no(w, status, **kw):
    with pytest.raises(p.Said) as e:
        say(w, **kw)
    assert e.value.status == status, str(e.value)
    return str(e.value)


def test_the_first_text_says_what_it_is_and_the_rest_say_who_speaks(w):
    assert say(w, "are you\n\nin?", daemons=["UPTIME"]) == {"went": True}
    say(w, "Yes.", who="UPTIME")
    opened = r.OPENED.format(who="Alex", with_=", with UPTIME, from the daemons")
    assert w.sent == [(KIM, f"{opened}\nAlex: are you\nin?"), (KIM, "UPTIME: Yes.")]
    assert "STOP" in opened and "“Rover”" in opened
    assert stat.S_IMODE(w.path.stat().st_mode) == 0o600


def test_only_what_is_said_while_it_is_open_reaches_fields(w):
    assert w.rooms.catch(KIM, "before") is None
    say(w)
    assert w.rooms.catch(KIM, "sure") == "kept" and w.rooms.catch(SAM, "hello") is None
    for mine in ("Rover, what's the weather?", "hey rover", "@roverbyte help", "ROVER"):
        assert w.rooms.catch(KIM, mine) is None, mine
    assert w.rooms.catch(KIM, "is Rover there too?") == "kept" and w.rooms.catch(KIM, "the Rovers won") == "kept"
    assert w.rooms.catch(KIM, "(attachment)", True) == "kept"
    assert lines(w) == (True, "", ["sure", "is Rover there too?", "the Rovers won", r.FILE])
    assert lines(w, 2) == (True, "", ["the Rovers won", r.FILE]) and lines(w)[2] == ["the Rovers won", r.FILE]      # taken once
    w.rooms.close({"room": A})
    assert w.rooms.catch(KIM, "after") is None and lines(w, 4) == (False, "closed", [])
    assert w.sent[-1] == (KIM, r.CLOSED.format(who="Alex"))


def test_an_answer_goes_where_they_last_wrote_from(w):
    say(w)
    w.rooms.catch(" Kim@Example.com", "from my laptop")
    say(w, "ok")
    assert w.sent[-1] == (KIM2, "Alex: ok")


def test_stop_leaves_it(w):
    say(w)
    assert w.rooms.catch(KIM, " Stop. ") == "left" and w.rooms.catch(KIM, "hi") is None
    assert lines(w) == (False, "left", []) and "closed" in no(w, 410)
    w.rooms.close({"room": A})
    assert len(w.sent) == 1                                     # and is not told twice


def test_a_day_and_it_ends_here_even_without_fields(w):
    say(w)
    w.now += r.DAY + 60
    assert w.rooms.catch(KIM, "still here") == "kept"
    w.now += r.OVER
    assert w.rooms.catch(KIM, "hello?") is None and lines(w)[:2] == (False, "quiet")
    say(w, room=B)
    w.rooms.close({"room": B, "why": "quiet"})
    assert w.sent[-1] == (KIM, r.QUIET)
    w.now += r.KEPT
    say(w, room=B.replace("b", "c"))
    assert set(json.loads(w.path.read_text())) == {B.replace("b", "c")}       # old ones are forgotten


def test_who_may_not_be_texted(w):
    assert "isn't in the contacts" in no(w, 404, card="x")
    assert "own card" in no(w, 409, card="m") and "no number" in no(w, 409, card="e")
    for tick in ({"start": False}, {"start": True, "in": False}):
        w.people.set({"id": "k", **tick})
        assert "do not allow" in no(w, 409)
    w.people.set({"id": "k", "in": True})
    w.people.set({"out": False})
    assert "switched off" in no(w, 409)
    cards, w.cards = w.cards, None
    no(w, 503)
    w.cards = cards
    w.people.set({"out": True})
    w.skip = {KIM}
    assert "no number" in no(w, 409)
    for bad in ({"room": "x"}, {"who": ""}, {"text": " "}, {"text": "x" * 4001}):
        no(w, 400, **bad)
    assert w.sent == [] and not w.path.exists()


def test_one_open_chat_with_a_person_at_a_time(w):
    say(w)
    assert "another chat" in no(w, 409, room=B)
    say(w, room=B, card="s")
    w.rooms.close({"room": A})
    say(w, room=A.replace("a", "c"))


def test_what_did_not_go_is_said_and_opens_nothing(w):
    w.went = False
    no(w, 502)
    w.went = RuntimeError()
    no(w, 502)
    assert w.rooms.catch(KIM, "hi") is None
    w.went = True
    say(w)
    n = len(w.sent)
    w.people.set({"out": False})
    assert "switched off" in no(w, 409) and len(w.sent) == n and w.rooms.catch(KIM, "hi") == "kept"     # not even tried
    w.people.set({"out": True})
    w.went = False
    no(w, 502)
    w.rooms.adapter = None
    no(w, 503)
    w.rooms.close({"room": A})
    assert lines(w, 1)[:2] == (False, "closed")                # closed, though it could not be told


def test_one_that_may_have_gone_is_looked_for_and_not_sent_again(w, monkeypatch):
    monkeypatch.setattr(r, "EVERY", 0.01)
    monkeypatch.setattr(r, "LOOK", 0.03)
    looks = []

    async def look():
        looks.append(1)
        return True if len(looks) == 3 else None
    w.went = look
    assert say(w) == {"went": True} and len(w.sent) == 1
    looks[:] = [1] * 9
    assert say(w) == {"went": None} and len(w.sent) == 2


def test_it_outlives_a_restart_and_a_broken_file_opens_none(w):
    say(w)
    w.rooms.catch(KIM, "one")
    w.rooms = w.make()
    assert lines(w) == (True, "", ["one"])
    w.path.write_text("[")
    w.rooms = w.make()
    assert lines(w) == (False, "gone", [])


def test_at_the_door(world, w):  # noqa: F811
    d, hub, gw, sessions, _ = world
    d.people, d.rooms = w.people, w.rooms
    say(w)
    asked = []
    d.answer = lambda *a: asked.append(a)                       # the hub is not needed for it, nor any model
    out = dispatch(d, gw, sessions, dm(KIM, "yes!"))
    assert out == {"action": "skip", "reason": "daemons_levels: a chat open in FIELDS"} and asked == []
    dispatch(d, gw, sessions, dm(KIM, "Rover, hi"))
    dispatch(d, gw, sessions, dm(SAM, "hi"))
    dispatch(d, gw, sessions, group(KIM, "hi all", participants=[KIM, SAM]))
    assert len(asked) == 3 and lines(w)[2] == ["yes!"]
    w.people.set({"id": "k", "in": False})
    dispatch(d, gw, sessions, dm(KIM, "and now?"))
    assert len(asked) == 4 and lines(w)[2] == ["yes!"]          # not read while they may not write in
    w.people.set({"id": "k", "in": True})
    dispatch(d, gw, sessions, dm(KIM, "STOP"))
    assert gw.adapter.sent[-1] == (f"iMessage;-;{KIM}", r.LEFT)
    assert door_mod.PLATFORM == "bluebubbles"


def test_over_this_macs_own_address(w, tmp_path):
    key = tmp_path / "key.json"
    s = p.serve(w.people, key, 0, rooms=w.rooms)
    k = json.loads(key.read_text())["key"]

    def ask(path, body, key=k):
        q = urllib.request.Request(f"http://127.0.0.1:{s.server_port}{path}", json.dumps(body).encode(), {"X-People-Key": key})
        try:
            with urllib.request.urlopen(q, timeout=10) as a:
                return a.status, json.loads(a.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    try:
        first = {"room": A, "card": "k", "who": "Alex", "text": "é" * 4000}
        assert ask("/rooms/say", first, "no")[0] == 401 and w.sent == []
        assert ask("/rooms/say", first) == (200, {"went": True})
        got = ask("/rooms/heard", {"rooms": {A: 0, B: 0}})
        assert got == (200, {"rooms": {A: {"open": True, "why": "", "lines": []}, B: {"open": False, "why": "gone", "lines": []}}})
        assert ask("/rooms/heard", {"rooms": [A]})[0] == 400
        assert ask("/rooms/close", {"room": A}) == (200, {"ok": True})
    finally:
        s.shutdown()
        s.server_close()


def test_the_adapter_is_known_once_it_connects(w):
    class C:
        ok = True

        async def connect(self):
            return self.ok
    w.rooms.here(None, None)
    assert r.install(C, w.rooms) and r.install(C, w.rooms)
    c = C()
    c.ok = False
    asyncio.run(c.connect())
    assert w.rooms.adapter is None
    c.ok = True
    asyncio.run(c.connect())
    assert w.rooms.adapter is c


def test_every_text_still_passes_the_last_door(w, tmp_path):
    """The real sending, on an adapter with the check on it, whose settings say no while the chat's own say yes."""
    A, last = adapter(), p.People(tmp_path / "last.json", lambda: {ME}, lambda: (w.cards, []), object())
    assert p.install(A, last)
    a = A()
    w.rooms.send = texting.send
    w.rooms.here(a, w.loop)
    say(w)
    say(w, "two")
    assert [x[1]["message"].rsplit("\n")[-1] for x in a.went] == ["Alex: hi", "Alex: two"]
    last.set({"out": False})
    no(w, 502)
    w.rooms.close({"room": "00000000-0000-4000-8000-00000000000a"})
    assert len(a.went) == 2


BAND, PAIR, ODD = "any;+;chat01", "any;+;chat02", "any;+;chat03"


@pytest.fixture
def g(w):
    """RoverByte in three groups, one with somebody who has no card; the real sending, behind the real last door."""
    w.chats = {BAND: ["The Band", [KIM, SAM, ME], 300], PAIR: [None, [KIM2, SAM], 200], ODD: ["Odd", [KIM, "+16135550199"], 400],
               "any;+;chat04": [None, [ME], 500], f"any;-;{KIM}": [None, [KIM], 600]}

    class Ad(adapter()):
        async def _api_post(self, path, payload):
            if path == "/api/v1/chat/query":
                return {"data": [{"guid": k, "displayName": n, "participants": [{"address": a} for a in hs], "lastMessage": {"dateCreated": d}}
                                 for k, (n, hs, d) in w.chats.items()]}
            return await super()._api_post(path, payload)

        async def get_chat_info(self, guid):
            return {"participants": w.chats[guid][1]}
    assert p.install(Ad, w.people)
    w.ad = Ad()
    w.rooms.send = texting.send
    w.rooms.here(w.ad, w.loop)
    w.id = {x["name"]: x["id"] for x in w.rooms.groups({})["groups"]}
    w.told = lambda: [(x[1]["chatGuid"], x[1]["message"]) for x in w.ad.went]
    return w


def test_the_groups_roverbyte_is_in_the_last_used_first(g):
    got = g.rooms.groups({})["groups"]
    assert [(x["name"], x["people"], x["may"]) for x in got] == [
        ("Odd", ["Kim Example", r.UNKNOWN], False), ("The Band", ["Kim Example", "Sam Example"], True), ("Kim Example, Sam Example", ["Kim Example", "Sam Example"], True)]
    assert "chat0" not in json.dumps(got) and "555" not in json.dumps(got)          # neither its guid nor a number
    g.people.set({"id": "s", "in": False})
    assert [x["may"] for x in g.rooms.groups({})["groups"]] == [False] * 3
    g.rooms.adapter = None
    with pytest.raises(p.Said) as e:
        g.rooms.groups({})
    assert e.value.status == 503


def test_a_group_is_told_once_and_everyone_in_it_is_heard(g):
    say(g, card=None, group=g.id["The Band"], daemons=["UPTIME"])
    say(g, "two", card=None, group=g.id["The Band"])
    assert g.told() == [(BAND, r.GROUP.format(who="Alex", with_=", with UPTIME, from the daemons") + "\nAlex: hi"), (BAND, "Alex: two")]
    catch = g.rooms.catch
    assert catch(KIM, "yes", chat=BAND) == catch(SAM, "me too", chat="chat01") == catch(ME, "from my phone", chat=BAND) == "kept"
    assert catch(KIM, "elsewhere", chat=PAIR) is None and catch(KIM, "to Rover alone") is None and catch(SAM, "rover?", chat=BAND) is None
    got = g.rooms.heard({"rooms": {A: 0}})["rooms"][A]["lines"]
    assert [(x["who"], x["text"]) for x in got] == [("Kim Example", "yes"), ("Sam Example", "me too"), ("Alex", "from my phone")]
    say(g, "ok", card=None)
    assert g.told()[-1] == (BAND, "Alex: ok")                    # still the group, whoever wrote last


def test_stop_from_anyone_closes_a_group(g):
    say(g, card=None, group=g.id["The Band"])
    assert g.rooms.catch(SAM, "STOP", chat=BAND) == "left"
    got = g.rooms.heard({"rooms": {A: 0}})["rooms"][A]
    assert (got["open"], got["why"], got["by"]) == (False, "left", "Sam Example")


def test_who_is_in_a_group_is_asked_before_each_line(g):
    say(g, card=None, group=g.id["The Band"])
    g.chats[BAND][1].append("+16135550199")
    assert "Not everyone in that group" in no(g, 409, card=None) and len(g.told()) == 1
    g.chats[BAND][1] = []
    assert "could not be read" in no(g, 409, card=None) and len(g.told()) == 1
    g.chats[BAND][1] = [KIM, SAM]
    say(g, "again", card=None)
    assert "Not everyone" in no(g, 409, room=B, card=None, group=g.id["Odd"])
    assert "another chat" in no(g, 409, room=B, card=None, group=g.id["The Band"])
    assert "isn't in that group" in no(g, 404, room=B, card=None, group="x")
    say(g, room=B)                                               # Kim alone, beside it
    assert g.rooms.catch(KIM, "just us") == "kept" and [x["text"] for x in g.rooms.heard({"rooms": {A: 0}})["rooms"][A]["lines"]] == []


def test_a_group_line_that_may_have_gone_is_looked_for_in_the_group(g, monkeypatch):
    seen = {"data": [{"isFromMe": True, "dateCreated": 9e15, "text": "Alex: hi", "chats": [{"guid": f"any;-;{KIM}"}]}]}
    a = SimpleNamespace(_api_post=lambda *x: asyncio.sleep(0, seen))
    assert asyncio.run(texting._went(a, "", "Alex: hi", 0, BAND)) is None
    seen["data"][0]["chats"] = [{"guid": BAND}]
    assert asyncio.run(texting._went(a, "", "Alex: hi", 0, BAND)) is True


def test_a_group_at_the_door(world, g):  # noqa: F811
    d, hub, gw, sessions, _ = world
    d.people, d.rooms = g.people, g.rooms
    say(g, card=None, group=g.id["The Band"])
    asked = []
    d.answer = lambda *a: asked.append(a)
    ev = lambda who, text, inside=(KIM, SAM): group(who, text, chat=BAND, participants=list(inside))
    assert dispatch(d, gw, sessions, ev(KIM, "hello"))["reason"].endswith("a chat open in FIELDS") and asked == []
    dispatch(d, gw, sessions, ev(KIM, "Rover, hi"))
    dispatch(d, gw, sessions, ev(KIM, "with a stranger here", (KIM, SAM, "+16135550199")))
    dispatch(d, gw, sessions, group(KIM, "another group", chat=PAIR, participants=[KIM, SAM]))
    assert len(asked) == 3 and [x["text"] for x in g.rooms.heard({"rooms": {A: 0}})["rooms"][A]["lines"]] == ["hello"]
    dispatch(d, gw, sessions, ev(SAM, "stop"))
    assert gw.adapter.sent[-1] == (BAND, r.STOPPED)
