"""C-841: who may be written to. Only 555 numbers and @example.com; no test reads this Mac's contacts or sends."""
import asyncio
import json
import sqlite3
import stat
import urllib.error
import urllib.request

import pytest

from daemons_levels import attach, contacts, mail, people as p, texting
from daemons_levels.contacts import Card, Contacts, Group

KIM, KIM2, SAM, HOME, ME, OUT = "+16135550101", "kim@example.com", "+16135550102", "+16135550103", "+16135550100", "+16135550199"


@pytest.fixture
def w(tmp_path):
    class W:
        pass
    w = W()
    w.cards = [Card("k", "Kim Example", "Family", (KIM, KIM2)), Card("s", "Sam Example", "Friend", (SAM,)), Card("m", "Me", "Admin", (ME,))]
    w.groups, w.made, w.takes, w.skip, w.again = [Group("g", "Band", ("k", "s", "gone"))], [], True, set(), []

    class App:
        def add_card(self, *a):
            w.made.append(a)
            return w.takes
    w.path = tmp_path / "people.json"
    w.p = p.People(w.path, lambda: {"(613) 555-0100"}, lambda: None if w.cards is None else (w.cards, w.groups), App(), skip=lambda: w.skip,
                   after=lambda: w.again.append(1))
    return w


def test_a_card_is_needed_and_read_again_each_time(w):
    assert w.p.why(KIM) is None and w.p.why(" Kim@Example.com ") is None and w.p.why("(613) 555-0101") is None
    assert w.p.why(OUT) == p.NO_CARD and w.p.why("stranger@example.com", "start") == p.NO_CARD
    for bad in (None, "", [], "nobody", [KIM, None], [KIM, OUT]):
        assert w.p.why(bad) == p.NO_CARD, bad
    w.cards = [c for c in w.cards if c.id != "k"]
    assert w.p.why(KIM) == p.NO_CARD                       # taken out a moment ago
    w.skip = {SAM}
    assert w.p.why(SAM) == p.NO_CARD                       # an old number still on a card


def test_contacts_or_settings_that_cannot_be_read_mean_no(w):
    cards, w.cards = w.cards, None
    assert w.p.why(KIM) == p.UNREAD
    w.cards = cards
    for bad in ("{", "[]", '{"out": 1, "cards": {}}', '{"out": true}', '{"out": true, "cards": {"k": {"in": "yes"}}}', '{"out": true, "cards": {"k": 0}}'):
        w.path.write_text(bad)
        assert w.p.why(KIM) == p.UNKEPT, bad
        with pytest.raises(p.Said):
            w.p.set({"out": True})
        assert w.path.read_text() == bad                    # never written over

    def boom():
        raise RuntimeError
    w.path.unlink()
    w.p.book = boom
    assert w.p.why(KIM) == p.UNREAD


def test_the_ticks_and_the_switch(w):
    assert w.p.why(KIM, "ask") == p.NOT_LET                 # off until ticked
    w.p.set({"id": "k", "ask": True, "start": False})
    assert w.p.why(KIM, "ask") is None and w.p.why(KIM, "start") == p.NOT_LET and w.p.why(KIM) is None and w.p.why(KIM2, "start") == p.NOT_LET
    w.p.set({"id": "k", "in": False})
    assert w.p.why([SAM, KIM]) == p.NOT_LET and w.p.why(SAM) is None
    w.p.set({"out": False})
    assert w.p.why(SAM) == p.OFF and w.p.why(ME) is None and w.p.why([ME, SAM]) == p.OFF
    assert stat.S_IMODE(w.path.stat().st_mode) == 0o600
    v = w.p.set({"out": True})
    assert v["out"] is True and next(r for r in v["people"] if r["id"] == "k")["in"] is False   # the ticks outlast the switch
    for bad in ({}, {"id": "k"}, {"id": "k", "in": 1}, {"id": "k", "admin": True}, {"out": "no"}, {"out": False, "id": "k", "in": True}):
        with pytest.raises(p.Said):
            w.p.set(bad)
    with pytest.raises(p.Said):
        w.p.set({"id": "nobody", "in": True})


def test_a_handle_on_two_cards_needs_both(w):
    w.cards += [Card("a", "A", "", (HOME,)), Card("b", "B", "", (HOME,))]
    assert w.p.why(HOME) is None
    w.p.set({"id": "b", "in": False})
    assert w.p.why(HOME) == p.NOT_LET


def test_merged_cards_keep_what_was_off(w, tmp_path):
    w.p.set({"id": "s", "start": False})
    w.p.merged("k", "s")
    assert w.p.why(KIM, "start") == p.NOT_LET and "s" not in json.loads(w.path.read_text())["cards"]
    app = type("A", (), {"vcard": lambda s, i: "BEGIN:VCARD\nN:x\nEND:VCARD\n", "merge": lambda s, a, b: True})()
    c, seen = Contacts(None, tmp_path / "c.json", app=app), []
    c.merged = lambda a, b: seen.append((a, b))
    assert c._merged(w.cards[0], w.cards[1]) and seen == [("k", "s")]


def test_the_page_never_shows_a_whole_number_or_email(w):
    v = w.p.view()
    raw = json.dumps(v, ensure_ascii=False)
    for h in (KIM, KIM2, SAM, ME):
        assert h not in raw and h[2:] not in raw
    kim = next(r for r in v["people"] if r["id"] == "k")
    assert kim["ways"] == [{"way": "text", "shown": "…0101"}, {"way": "email", "shown": "k…@example.com"}]
    assert (kim["level"], kim["own"], kim["in"], kim["start"], kim["ask"]) == ("Family", False, True, True, False)
    assert next(r for r in v["people"] if r["id"] == "m")["own"] is True
    assert v["groups"] == [{"id": "g", "name": "Band", "people": ["k", "s"]}] and v["levels"] == ["Family", "Friend", "Acquaintance"]


def test_adding_someone_makes_a_card_and_only_a_card(w):
    assert w.p.add({"name": " Lee  Example ", "level": "Friend", "ways": ["613-555-0104", "Lee@Example.com", "(613) 555 0104"]}) == {"ok": True}
    assert w.made == [("Lee Example", "Friend", ["+16135550104", "lee@example.com"])] and w.again == [1] and not w.path.exists()
    for bad in ({"name": "", "level": "Friend", "ways": [OUT]}, {"name": "x", "level": "Admin", "ways": [OUT]}, {"name": "x", "level": "owner", "ways": [OUT]},
                {"name": "x", "level": "Friend", "ways": []}, {"name": "x", "level": "Friend", "ways": ["555-0101"]}, {"name": "x", "level": "Friend", "ways": [OUT, SAM]},
                {"name": "x", "level": "Friend", "ways": [ME]}, {"name": "x", "level": "Friend", "ways": OUT}):
        with pytest.raises(p.Said):
            w.p.add(bad)
    assert len(w.made) == 1
    w.takes = False
    with pytest.raises(p.Said, match="didn't take"):
        w.p.add({"name": "x", "level": "Friend", "ways": [OUT]})


def test_a_new_card_is_looked_at_shortly(tmp_path):
    t = [1e9]
    c = Contacts(None, tmp_path / "contacts.json", now=lambda: t[0])
    c._write(c.path, json.dumps({"at": t[0], "on": {}, "told": []}))
    assert not c.due()
    c.soon()
    assert not c.due()
    t[0] += 11
    assert c.due()


class Result:
    def __init__(self, success, error=None):
        self.success, self.error, self.message_id = success, error, "1"


def adapter(parts=()):
    class A:                                                # what Hermes's own does, no more
        def __init__(self):
            self.went, self.files = [], []

        async def _api_post(self, path, payload):
            if path.endswith("/query"):
                return {"data": [{"guid": f"iMessage;-;{KIM}"}]}
            self.went.append((path, payload))
            return {"data": {"guid": "1"}}

        async def get_chat_info(self, guid):
            return {"participants": list(parts)}

        async def _resolve_chat_guid(self, target):
            return target if ";" in target else f"iMessage;-;{target}"

        async def send(self, guid, words):
            try:
                await self._api_post("/api/v1/message/text", {"chatGuid": guid, "message": words})
                return Result(True)
            except Exception as e:
                return Result(False, str(e))

        async def _create_chat_for_handle(self, handle, words):
            try:
                await self._api_post("/api/v1/chat/new", {"addresses": [handle], "message": words})
                return Result(True)
            except Exception as e:
                return Result(False, str(e))

        async def _send_attachment(self, chat_id, file_path, filename=None):
            self.files.append(chat_id)
            return Result(True)
    return A


def run(x):
    return asyncio.run(x)


def test_every_text_passes_the_last_door(w):
    A = adapter()
    assert p.install(A, w.p) and p.install(A, w.p)
    a = A()
    assert run(a.send(f"iMessage;-;{KIM}", "hi")).success and run(a.send(f"SMS;-;{ME}", "hi")).success
    for guid in (f"iMessage;-;{OUT}", f"any;-;{OUT}", OUT, "", None, "nonsense"):
        r = run(a.send(guid, "hi"))
        assert not r.success and p.HELD in r.error and OUT not in r.error, guid
    assert not run(a._create_chat_for_handle(OUT, "hi")).success
    assert len(a.went) == 2
    w.p.set({"out": False})
    assert not run(a.send(f"iMessage;-;{KIM}", "hi")).success and run(a.send(f"iMessage;-;{ME}", "hi")).success


def test_hermes_own_home_chat_is_the_owners_choice():
    assert p.home({"BLUEBUBBLES_HOME_CHANNEL": f"iMessage;-;{ME}"}) == {ME} and p.home({"BLUEBUBBLES_HOME_CHANNEL": " rover@example.com "}) == {"rover@example.com"}
    assert p.home({}) == set() and p.home({"BLUEBUBBLES_HOME_CHANNEL": "iMessage;+;chat1"}) == set()


def test_a_group_needs_everyone_in_it(w):
    for parts, ok in (([KIM, SAM, ME], True), ([KIM, OUT], False), ([], False)):
        A = adapter(parts)
        p.install(A, w.p)
        assert run(A().send("iMessage;+;chat1", "hi")).success is ok, parts
    A = adapter([KIM])
    p.install(A, w.p)
    A.get_chat_info = lambda self, g: (_ for _ in ()).throw(RuntimeError("x"))
    assert not run(A().send("iMessage;+;chat1", "hi")).success


def test_files_pass_the_same_door(w):
    A = adapter()
    attach.install(A, attach.AttachmentGuard(lambda: {ME}, lambda f: True, lambda ad, g: p.refusal(w.p, ad, g)))
    a = A()
    assert run(a._send_attachment(f"iMessage;-;{KIM}", "/x")).success and run(a._send_attachment(f"iMessage;-;{ME}", "/x")).success
    assert not run(a._send_attachment(f"iMessage;-;{OUT}", "/x")).success
    assert a.files == [f"iMessage;-;{KIM}", f"iMessage;-;{ME}"]


def test_the_owner_starting_a_text_is_asked_about_as_that(w):
    A = adapter()
    p.install(A, w.p)
    a = A()
    assert run(texting.send(a, KIM, "hi")) is True
    w.p.set({"id": "k", "start": False})
    assert run(texting.send(a, KIM, "hi")) is False and run(texting.send(a, OUT, "hi")) is False     # a no, never "still checking"
    assert run(a.send(f"iMessage;-;{KIM}", "an answer")).success                                    # they may still be answered
    t = texting.Texting(reader=lambda: w.cards, why=w.p.why)
    assert t.answer("c", "text", "text Kim: hello") == [("text", texting.NOT_LET.format(name="Kim Example"))]


def test_a_program_that_texts_by_itself_is_closed():
    for bad in ({"command": f"imsg send --to {OUT} --text hi"}, {"command": "/opt/homebrew/bin/imsg  send --to x"},
                {"command": "osascript -e 'tell application \"Messages\" to send \"hi\"'"}, {"code": "post('/api/v1/message/text')"}, {"code": "/api/v1/chat/new"}):
        assert p.around(bad), bad
    for ok in ({"command": "imsg chats --limit 10"}, {"command": "imsg history; mail send"}, {"text": "send Kim a messages list"}, {"p": "/api/v1/message/query"}, None):
        assert not p.around(ok), ok


def test_the_switch_stops_email_too(tmp_path, monkeypatch):
    f = tmp_path / "people.json"
    assert not mail.out_is_off(f)
    for text, off in (('{"out": true}', False), ('{"out": false}', True), ("{", True), ("[]", True), ("{}", True)):
        f.write_text(text)
        assert mail.out_is_off(f) is off, text
    monkeypatch.setattr(mail, "out_is_off", lambda: True)
    with pytest.raises(PermissionError):
        mail.send(None, None, lambda host: pytest.fail("a box was opened"))


@pytest.fixture
def served(w, tmp_path):
    key = tmp_path / "key.json"
    s = p.serve(w.p, key, 0)
    assert s.server_address[0] == "127.0.0.1"

    def ask(path, body=None, k=None):
        r = urllib.request.Request(f"http://127.0.0.1:{s.server_address[1]}{path}", None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode()),
                                   {"X-People-Key": json.loads(key.read_text())["key"] if k is None else k})
        try:
            with urllib.request.urlopen(r, timeout=5) as got:
                return got.status, json.loads(got.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    w.key = key
    yield ask
    s.shutdown()
    s.server_close()


def test_the_book_answers_only_to_its_key(w, served):
    assert stat.S_IMODE(w.key.stat().st_mode) == 0o600
    assert served("/people")[0] == 200 and served("/people", k="no")[0] == 401 and served("/people/set", {"out": False}, k="")[0] == 401
    assert w.p.why(KIM) is None
    assert served("/people/set", {"id": "k", "in": False})[1]["people"][0]["in"] is False
    assert served("/people/may", {"to": KIM, "how": "in"}) == (200, {"may": False, "why": p.NOT_LET, "wait": False})
    assert served("/people/may", {"to": SAM, "how": "start"}) == (200, {"may": True})
    assert [served(*a)[0] for a in (("/people/may", {"to": SAM}), ("/people/set", b"{"), ("/people/set", b"[]"), ("/other", {"a": 1}), ("/other",))] == [400, 400, 400, 404, 404]
    w.cards = None
    assert served("/people")[0] == 503


def test_a_no_that_is_only_for_now_says_so(w, served):
    assert served("/people/may", {"to": OUT, "how": "in"})[1] == {"may": False, "why": p.NO_CARD, "wait": False}
    w.p.set({"out": False})
    assert served("/people/may", {"to": KIM2, "how": "in"})[1] == {"may": False, "why": p.OFF, "wait": True}
    assert served("/people/may", {"to": ME, "how": "start"})[1] == {"may": True}
    w.p.set({"out": True})
    w.cards = None
    assert served("/people/may", {"to": KIM2, "how": "in"})[1]["wait"] is True


def test_a_picked_card_gives_its_first_email(w, served):
    w.cards.append(Card("t", "Two", "Friend", ("old@example.com", "new@example.com")))
    w.skip = {"old@example.com"}
    assert served("/people/emails", {"ids": ["k", "t", "k"]}) == (200, {"emails": [{"id": "k", "email": KIM2}, {"id": "t", "email": "new@example.com"}]})
    assert served("/people/emails", {"ids": ["k"]}, k="no")[0] == 401
    assert [served("/people/emails", b)[0] for b in ({"ids": ["s"]}, {"ids": ["gone"]}, {"ids": []}, {"ids": "k"}, {"ids": ["k"] * 11}, {"ids": [1]})] == [409, 404, 400, 400, 400, 400]
    w.cards = None
    assert served("/people/emails", {"ids": ["k"]})[0] == 503


def test_a_key_others_can_read_opens_nothing(w, tmp_path):
    key = tmp_path / "k.json"
    key.write_text(json.dumps({"key": "x" * 40}))
    key.chmod(0o644)
    assert p.serve(w.p, key, 0) is None
    key.chmod(0o600)
    key.write_text("{}")
    assert p.serve(w.p, key, 0) is None


def test_groups_are_read_from_the_address_book(tmp_path):
    d = tmp_path / "Sources" / "A"
    d.mkdir(parents=True)
    db = sqlite3.connect(d / "AddressBook-v22.abcddb")
    db.executescript("""
      CREATE TABLE Z_PRIMARYKEY (Z_ENT, Z_NAME); INSERT INTO Z_PRIMARYKEY VALUES (19,'ABCDGroup'),(22,'ABCDContact');
      CREATE TABLE ZABCDRECORD (Z_PK, Z_ENT, ZUNIQUEID, ZFIRSTNAME, ZLASTNAME, ZORGANIZATION, ZNAME);
      INSERT INTO ZABCDRECORD VALUES (1,22,'u1','Kim','Example',NULL,NULL),(2,22,'u2','No','Handle',NULL,NULL),(3,19,'g1',NULL,NULL,NULL,'Band'),(4,19,'g2',NULL,NULL,NULL,'card');
      CREATE TABLE ZABCDPHONENUMBER (Z_PK, ZOWNER, ZFULLNUMBER, ZORDERINGINDEX); INSERT INTO ZABCDPHONENUMBER VALUES (1,1,'613 555 0101',0);
      CREATE TABLE ZABCDEMAILADDRESS (Z_PK, ZOWNER, ZADDRESS, ZORDERINGINDEX); CREATE TABLE ZABCDNOTE (ZCONTACT, ZTEXT);
      CREATE TABLE Z_22PARENTGROUPS (Z_22CONTACTS, Z_19PARENTGROUPS1); INSERT INTO Z_22PARENTGROUPS VALUES (1,3),(2,3),(1,4);""")
    db.commit()
    cards, groups = contacts.read_book(tmp_path)
    assert [c.id for c in cards] == ["u1"] and groups == [Group("g1", "Band", ("u1",))]
    db.execute("DROP TABLE Z_22PARENTGROUPS")
    db.commit()
    db.close()
    assert contacts.read_book(tmp_path)[1] == [] and len(contacts.read(tmp_path)) == 1       # no groups, but the cards still count


# ---- where it is joined to the rest

class Known:
    """A hub that knows everybody, whoever they are."""
    level = {"id": "family", "tools": "creative", "dailyLimit": None}

    def ask(self, handle, chat, members=None, timeout=None):
        return {"known": True, "level": self.level, "pool": "x", "person": {"id": "p1", "name": "x"}, "hash": handle}, True

    def cached(self, *a):
        return None


def test_the_door_reads_nobody_it_could_not_answer(w, tmp_path):
    from types import SimpleNamespace as NS
    from daemons_levels.door import Door, _participants_in  # noqa: F401
    d = Door(Known(), seen_path=tmp_path / "seen.json", owners={ME})
    d.people = w.p
    say = lambda who, chat=None, kind="dm": d.on_dispatch(NS(source=NS(platform="bluebubbles", user_id=who, chat_id=chat or f"iMessage;-;{who}", chat_type=kind),   # noqa: E731
                                                            text="hello", raw_message=None, reply_to_message_id=None))
    refused = lambda r: isinstance(r, dict) and r.get("action") == "skip" and "could not be answered" in r.get("reason", "")   # noqa: E731
    assert not refused(say(KIM)) and refused(say(OUT)) and not refused(say(ME))
    w.p.set({"id": "k", "in": False})
    assert refused(say(KIM))
    for parts, no in (([SAM, ME], False), ([SAM, KIM], True)):
        d._cache_members("iMessage;+;c", d.clock(), parts)
        assert refused(say(SAM, "iMessage;+;c", "group")) is no
    assert not d._bark("h", OUT)                            # not even the one line a stranger used to get


def test_an_email_is_asked_about_too(w, tmp_path):
    from types import SimpleNamespace as NS
    from daemons_levels.post import Post
    hub = Known()
    post = Post(NS(hub=hub, guests_refused=None, people=w.p), lambda f: True, boxes=[], marks=tmp_path / "m.json")
    assert post.known(KIM2) is True and post.known("stranger@example.com") is False
    w.p.set({"id": "k", "in": False})
    assert post.known(KIM2) is False
    cards, w.cards = w.cards, None
    assert post.known(KIM2) is None                         # it cannot be said: tried again, never sent
    hub.level = {"id": "owner"}
    assert post.known("me@example.com") is True


def test_register_puts_the_check_on_and_opens_the_book_only_in_a_gateway(tmp_path, monkeypatch):
    import daemons_levels as d
    monkeypatch.setenv("DAEMONS_HERMES_KEYFILE", str(tmp_path / "missing.json"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(d, "_read_hermes_config", lambda: {"memory": {"nudge_interval": 0}, "skills": {"creation_nudge_interval": 0}})
    for name in ("_DOOR", "_GATE", "_MEDIA", "_FORMS", "_BOOK"):
        monkeypatch.setattr(d, name, None)
    opened, joined = [], []
    monkeypatch.setattr(d.people, "serve", lambda x, rooms=None, notices=None: opened.append(x) or joined.append(rooms) or "open")
    A = adapter()
    monkeypatch.setattr(d, "_bluebubbles_class", lambda: A)
    ctx = type("C", (), {"register_hook": lambda *a: None, "register_tool": lambda *a, **kw: None})()
    d.register(ctx)
    assert d._DOOR.guests_refused is None and hasattr(A._api_post, "_daemons_people") and opened == []
    monkeypatch.setenv("BLUEBUBBLES_HOME_CHANNEL", "rover@example.com")
    assert d._DOOR.people.why("rover@example.com") is None and d._DOOR.people.why(OUT) is not None
    assert d._DOOR.people.path == tmp_path / "home" / "plugins" / "daemons_levels" / "people.json"
    d.open_book(["hermes", "chat"])
    assert opened == []
    d.open_book(["main.py", "gateway", "run", "--replace"])
    assert joined == [d._DOOR.rooms] and d._DOOR.rooms.people is d._DOOR.people          # E-179
    d.open_book(["main.py", "gateway", "run", "--replace"])
    assert opened == [d._DOOR.people]
    monkeypatch.setattr(d, "_bluebubbles_class", lambda: type("Moved", (), {}))
    d.register(ctx)
    assert "nothing can check" in d._DOOR.guests_refused    # a Hermes that moved it: nobody is answered unchecked


def test_the_owners_shell_cannot_text_a_stranger(monkeypatch):
    from types import SimpleNamespace as NS
    from daemons_levels.gate import Gate
    g = Gate(NS(owners={ME}, gateway=None))
    monkeypatch.setattr(g, "_who", lambda: (ME, "c", False, True))
    assert p.USE_TOOL in json.dumps(g.on_pre_tool_call("terminal", {"command": f"imsg send --to {OUT}"}))
    assert g.on_pre_tool_call("terminal", {"command": "ls"}) is None


# ---- what the review of C-841 found

def test_what_hermes_begins_by_itself_is_asked_about_as_that(w):
    """Its send_message tool, on an adapter of its own, and a timed job, from a thread and on the gateway's loop."""
    from types import SimpleNamespace as NS
    A = adapter()
    p.install(A, w.p)
    guid = f"iMessage;-;{KIM}"

    async def tool(extra, chat, words):
        return await A().send(chat, words)
    m = NS(tool=tool, job=lambda chat, loop: asyncio.run_coroutine_threadsafe(A().send(chat, "hi"), loop).result(5))
    for _ in (1, 2):
        assert p.as_start(m, "tool") and p.as_start(m, "job")
    assert not p.as_start(m, "gone")

    async def both(chat):
        return (await m.tool({}, chat, "hi")).success, (await asyncio.to_thread(m.job, chat, asyncio.get_running_loop())).success
    assert run(both(guid)) == (True, True)
    w.p.set({"id": "k", "start": False})
    assert run(both(guid)) == (False, False) and run(both(f"iMessage;-;{ME}")) == (True, True)
    assert run(A().send(guid, "an answer")).success


def test_register_marks_both_of_hermes_own_ways_to_begin(tmp_path, monkeypatch, caplog):
    from types import SimpleNamespace as NS
    import daemons_levels as d
    m = NS(_send_bluebubbles=lambda: p.STARTING.get(), _deliver_result=lambda: p.STARTING.get())
    monkeypatch.setattr(d, "_start_points", lambda: [(m, "_send_bluebubbles"), (m, "_deliver_result")])
    assert d.install_starts() and (m._send_bluebubbles(), m._deliver_result(), p.STARTING.get()) == ("start", "start", "in")
    monkeypatch.setattr(d, "_start_points", lambda: [(m, "_moved"), (None, "_deliver_result")])
    assert not d.install_starts() and "I can write to them" in caplog.text


def test_messages_by_another_name_is_closed_too():
    for bad in ({"command": "osascript -l JavaScript -e 'Application(\"Messages\").send(\"hi\", {to: b})'"}, {"command": "osascript -e \"Application('Messages').send('hi')\""},
                {"command": "osascript -e 'tell application id \"com.apple.MobileSMS\" to send \"hi\"'"}, {"code": "subprocess.run(['imsg', 'send', '--to', 'x'])"}):
        assert p.around(bad), bad
    assert not p.around({"text": "the application (Messages) is open"})


def test_nobody_with_a_shell_has_another_way_out(monkeypatch):
    from types import SimpleNamespace as NS
    from daemons_levels import gate
    level = {"id": "x", "tools": "owner"}
    door = NS(owners={ME}, gateway=None, answer=lambda *a: {"known": True, "level": level, "hash": "h"}, members_of=lambda c: [ME])
    g, bad = gate.Gate(door, session_env=lambda k, d="": "bluebubbles" if k == "HERMES_SESSION_PLATFORM" else d), {"command": f"imsg send --to {OUT}"}
    refused = lambda: p.USE_TEXT in json.dumps(g.on_pre_tool_call("terminal", bad))   # noqa: E731
    monkeypatch.setattr(g, "_who", lambda: (ME, "iMessage;+;c", True, False))        # an owner's level, but not the owner's own chat
    assert refused() and g.on_pre_tool_call("terminal", {"command": "ls"}) is None
    monkeypatch.setattr(g, "_who", lambda: None)                                    # a timed job or a webhook, in the gateway
    monkeypatch.setattr(gate, "in_gateway", lambda: True)
    assert refused() and g.on_pre_tool_call("terminal", {"command": "ls"}) is None
    monkeypatch.setattr(gate, "in_gateway", lambda: False)                          # the owner at this Mac's own keyboard
    assert not refused()


def test_an_old_number_is_not_said_to_be_added(w):
    w.skip = {OUT}
    with pytest.raises(p.Said, match="old one"):
        w.p.add({"name": "Back Again", "level": "Friend", "ways": [OUT]})
    assert w.made == []


def test_the_switch_never_stops_the_owners_own_email(w, tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from daemons_levels.post import Post
    went = []

    class Smtp:
        def __getattr__(self, n):
            return lambda *a, **k: went.append(n)
    hub = Known()
    post = Post(NS(hub=hub, guests_refused=None, people=w.p), lambda f: True, boxes=[], marks=tmp_path / "m.json", smtp=lambda h: Smtp())
    monkeypatch.setattr(mail, "out_is_off", lambda *a: True)
    monkeypatch.setattr(mail, "reply", lambda *a: "m")
    post.inbox = NS(done=lambda letter: None)
    to = lambda who: NS(sender=who, box=NS(address="r@example.com", password="x", kind="t", doors={"smtp": "h"}))   # noqa: E731
    assert not post._deliver(to(KIM2), "hi", []) and "send_message" not in went
    hub.level = {"id": "owner"}
    assert post._deliver(to("me@example.com"), "hi", []) and "send_message" in went
    hub.level = Known.level
    went.clear()
    assert not post._deliver(to("me@example.com"), "hi", []) and "send_message" not in went      # no longer the owner's


# ---- C-862: what a model found on 2026-12-31, when it was refused once and went on trying

def test_the_ways_round_that_were_found_are_closed():
    say = '{"jsonrpc":"2.0","id":1,"method":"send","params":{"to":"%s","text":"hi"}}' % OUT
    for bad in ({"command": f"echo '{say}' | timeout 10 imsg rpc --json 2>&1"}, {"code": f"msg = {say!r}\nsubprocess.run(\n    ['imsg', 'rpc', '--json'],\n    input=msg)"},
                {"command": "python3 -c \"\nimport subprocess\nscript = '''\ntell application \\\"Messages\\\"\n    send \\\"hi\\\" to b\nend tell\n'''\n\""},
                {"code": "s = 'activate\\ntell application \"Messages\"'"}, {"command": "imsg react --chat-id 1"}, {"argv": ["imsg", "send", "--to", OUT]},
                {"code": "subprocess.run(['imsg',\n  'send'])"}):
        assert p.around(bad), bad
    for ok in ({"command": "imsg chats --limit 30 --json | python3 -c \"print('rpc')\""}, {"command": "timeout 10 imsg --help 2>&1"}, {"command": "imsg history --chat-id 3"},
               {"pattern": "sendmail"}, {"text": "intel application notes, Messages and all"}):
        assert not p.around(ok), ok


def test_the_owners_own_chat_is_told_of_the_tool_and_a_timed_job_is_not(monkeypatch):
    from types import SimpleNamespace as NS
    from daemons_levels import gate
    g, bad = gate.Gate(NS(owners={ME}, gateway=None)), {"command": f"imsg send --to {OUT}"}
    monkeypatch.setattr(g, "_who", lambda: (ME, "c", False, True))
    assert "text_contact" in json.dumps(g.on_pre_tool_call("terminal", bad))
    monkeypatch.setattr(g, "_who", lambda: None)
    monkeypatch.setattr(gate, "in_gateway", lambda: True)
    assert "text_contact" not in json.dumps(g.on_pre_tool_call("terminal", bad))


# ---- C-865: and no program on the Mac emails by itself

SCRIPT = 'tell application "Mail"\n set m to make new outgoing message with properties {subject:"hi"}\n send m\nend tell'


@pytest.mark.parametrize("bad", [
    {"command": "echo 'hi there' | mail -s 'Hello' kim@example.com"}, {"command": "mail kim@example.com < /tmp/x"}, {"command": "cd /tmp && /usr/bin/mail -s hi \"$TO\" <<< hi"},
    {"command": "TO=x mail -s hi $TO"}, {"command": "Mail -s hi kim@example.com"}, {"command": "sudo -n mail -s hi kim@example.com"}, {"command": "mail \\\n  -s hi kim@example.com"},
    {"command": "bash -c \"mail -s hi kim@example.com\""}, {"command": "if true; then\nmail -s hi kim@example.com\nfi"}, {"command": "(echo Subject: hi; echo; echo hi) | sendmail -t kim@example.com"},
    {"command": "/usr/sbin/sendmail kim@example.com < m.txt"}, {"command": "echo hi | mailx -s hi kim@example.com"}, {"command": "echo hi | mutt -s hi kim@example.com"}, {"command": "msmtp -t < m.txt"},
    {"code": "import subprocess\nsubprocess.run(['mail', '-s', 'hi', 'kim@example.com'], input='hi')"}, {"code": "subprocess.run(['/usr/sbin/sendmail', '-t'], input=m)"},
    {"code": "os.system('mail -s hi kim@example.com < x')"}, {"argv": ["mail", "-s", "hi", "kim@example.com"]},
    {"code": "import smtplib\nwith smtplib.SMTP('smtp.example.com', 587) as s: s.send_message(m)"}, {"code": "from smtplib import SMTP_SSL"}, {"path": "send.py", "content": "import email, smtplib\n"},
    {"command": "echo hi | timeout -k 5 10 mail -s hi kim@example.com"}, {"code": "import importlib\nimportlib.import_module('smtplib')"}, {"code": "const m = require('nodemailer')"},
    {"command": "curl --url smtps://smtp.example.com:465 --mail-from a@example.com -T m.txt"}, {"command": "openssl s_client -starttls smtp -connect smtp.example.com:587"},
    {"command": "himalaya template send < m.txt"}, {"command": "himalaya message reply 4"}, {"command": "gog gmail send --to kim@example.com --subject hi --body hi"},
    {"command": "python3 ~/skills/google_api.py gmail send --to kim@example.com"}, {"command": "$GAPI gmail send --to kim@example.com"},
    {"command": f"osascript -e '{SCRIPT}'"}, {"command": "osascript -e \"tell application id \\\"com.apple.mail\\\" to send theMessage\""}, {"code": f"s = {SCRIPT!r}"},
    {"command": "osascript -l JavaScript -e 'Application(\"Mail\").OutgoingMessage({subject: \"hi\"}).send()'"}])
def test_a_program_that_emails_by_itself_is_closed(bad):
    assert p.mails(bad), bad


@pytest.mark.parametrize("ok", [
    {"command": "ls /var/mail -la"}, {"command": "mail -H"}, {"command": "mail"}, {"command": "which mail sendmail"}, {"command": "man mail"}, {"command": "grep -rn 'mail -s' docs"},
    {"command": "cat plugin/daemons_levels/mail.py"}, {"command": "git log --grep mail -s"}, {"command": "git commit -m 'mail: a fix'"}, {"pattern": "sendmail"}, {"pattern": "smtplib"},
    {"command": "himalaya envelope list"}, {"command": "gog gmail search 'from:kim send'"}, {"command": "gog calendar create x --send-updates none"}, {"text": "check the mail, then send Kim a note"},
    {"command": "osascript -e 'tell application \"Mail\" to get unread count of inbox'"}, {"content": "Mail is slow today. Send it tomorrow."}, {"command": "echo voicemail -s"}, {"n": 4}, None])
def test_reading_mail_or_speaking_of_it_is_left_alone(ok):
    assert not p.mails(ok), ok


def test_a_long_file_is_read_in_a_moment():
    """The gateway waits while this reads, so no text may make it slow."""
    import time
    at = time.monotonic()
    for s, n in (("\n", 20000), ("-a\n", 20000), ("a=b\n", 20000), ("from a, b ", 8000), ("gmail send ", 12000), ("himalaya ", 12000), ("timeout -k ", 12000), ('application "Mail" ', 4000),
                 ("/", 100000), ("mail ", 30000), ("'", 50000), ("QUJD", 80000), ("sudo -n ", 15000), (" ", 50000)):
        assert not p.mails({"content": s * n}), s
    assert time.monotonic() - at < 10                                               # about a second here; one of these took 74


def test_every_shell_in_the_gateway_is_refused_an_email_and_the_owners_own_chat_is_told_of_the_tool(monkeypatch):
    from types import SimpleNamespace as NS
    from daemons_levels import gate
    level = {"id": "x", "tools": "owner"}
    door = NS(owners={ME}, gateway=None, answer=lambda *a: {"known": True, "level": level, "hash": "h"}, members_of=lambda c: [ME])
    g, bad = gate.Gate(door, session_env=lambda k, d="": "bluebubbles" if k == "HERMES_SESSION_PLATFORM" else d), {"command": "echo hi | mail -s hi kim@example.com"}
    said = lambda tool="terminal", args=bad: (g.on_pre_tool_call(tool, args) or {}).get("message")      # noqa: E731
    monkeypatch.setattr(g, "_who", lambda: (ME, "c", False, True))
    assert said() == p.USE_MAIL_TOOL and "email_contact" in p.USE_MAIL_TOOL
    for tool in ("text_contact", "email_contact"):                                  # these send nothing, and their words are only words
        assert said(tool, {"who": "Kim", "subject": "x", "words": "mail kim@example.com the form; mail -s is a flag"}) is None
    monkeypatch.setattr(g, "_who", lambda: (ME, "iMessage;+;c", True, False))       # an owner's level, but not the owner's own chat
    assert said() == p.USE_MAIL and "email_contact" not in p.USE_MAIL
    monkeypatch.setattr(g, "_who", lambda: None)                                    # a timed job or a webhook: nobody is there to say yes
    monkeypatch.setattr(gate, "in_gateway", lambda: True)
    assert said() == p.USE_MAIL and said(args={"command": "ls"}) is None
    monkeypatch.setattr(gate, "in_gateway", lambda: False)                          # the owner at this Mac's own keyboard
    assert said() is None
