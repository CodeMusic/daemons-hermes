"""C-850: the owner's reply to a daemon's text goes to that daemon. Only 555 numbers; nothing here sends, or reaches FIELDS or EUDAIMONIA."""
import asyncio
import json
import stat
import time
from types import SimpleNamespace

import pytest

from daemons_levels import answers as a, lead as l, notices as n, people as p, rooms, texting
from daemons_levels.replies import Replies
from test_door import KIM, OWNER, cworld, dispatch, dm, group  # noqa: F401

CHAT = f"any;-;{OWNER}"
ART = {"kind": "letters", "lane": "art", "name": "ARTSAI", "letter": 7}
OPS = {"kind": "questions", "lane": "ops", "name": "UPTIME", "ticket": "T-912"}
TALK = {"kind": "talk", "lane": "game", "name": "BOOTROM"}


class Quiet:
    def __init__(self):
        self.did = []

    def hush(self, on):
        self.did.append(on)
        return time.mktime((2026, 6, 11, 8, 0, 0, 0, 0, -1)) if on else 0

    def change(self, b):
        self.did.append(b)


@pytest.fixture
def x(tmp_path):
    x = SimpleNamespace(now=1000.0, called=[], fail=None, settings=Quiet(), path=tmp_path / "answers.json",
                        letter={"letter": {"from": "art", "subject": "The pier", "body": "Three ways.\n\nSee https://example.com/x"}},
                        ticket={"ticket": {"question": "Clear the old backups?", "choices": ["Now", "Wait"]}})

    def call(method, url, body=None, key=True, timeout=0):
        x.called.append((method, url.split("127.0.0.1:")[1], body))
        if x.fail:
            raise x.fail
        path = url.split("/api/")[1]
        if path == "dmail":
            return x.letter if (body or {}).get("do") == "letter" else {"ok": True}
        return x.ticket if path.startswith("ticket/") and method == "GET" else {"answers": [{"lane": (body or {}).get("lane"), "text": "hello"}]} if path == "turn" else {}
    x.lead = l.Lead(lambda *a: "", call, clock=lambda: x.now, today=lambda: "2026-06-10")
    x.make = lambda: a.Answers(x.path, x.lead, lambda: x.settings, clock=lambda: x.now)
    x.a = x.make()
    x.posts = lambda: [c for c in x.called if c[0] == "POST"]

    def told(*about, id_="g1", told=True):
        x.a.done(x.a.begin(list(about), told), [id_])

    def say(text, to=None, **kw):
        """As the door does: what is said back, or ("rover", words) when RoverByte is to have it."""
        own, did = x.a.read(CHAT, text, to, **kw), x.lead.read(CHAT, text)
        hit = own or did or x.lead.talk(CHAT, text)
        if own and own[1]["do"] == "rover":
            return "rover", own[1]["words"]
        hit = hit or x.a.wonder(CHAT, text, to, **kw)
        if hit is None:
            held = x.a.held(CHAT)
            return "rover", f"{held}\n{text}" if held else text
        return x.a.answer(CHAT, hit[1])[0] if hit[0] == a.COMMAND else x.lead.answer(CHAT, hit[1])
    x.told, x.say = told, say
    return x


def test_a_swipe_on_a_letter_answers_that_letter_days_later_and_after_a_restart(x):
    x.told(ART)
    x.told(OPS, id_="g2")
    x.now += 5 * 86400
    x.a = x.make()
    assert x.say("I like the second", "g1") == a.WROTE.format(name="ARTSAI")
    assert x.posts() == [("POST", "4743/api/dmail", {"re": 7, "body": "I like the second"})]
    assert stat.S_IMODE(x.path.stat().st_mode) == 0o600


def test_read_it_brings_the_letter_with_no_link_and_the_next_reply_is_to_it(x):
    x.told(ART)
    x.now += 3600
    assert x.say("Read it!") == "ARTSAI: “The pier”\nThree ways.\nSee (link)"
    assert x.say("read it please", "g1").startswith("ARTSAI:")
    assert x.say("Artsai, read it").startswith("ARTSAI:") and all(c[2] == {"do": "letter", "id": 7} for c in x.posts())
    x.letter["letter"]["body"] = "a" * 5000
    assert x.say("read it").endswith(a.CUT)
    x.now += a.READABLE
    assert x.say("read it") == ("rover", "read it")


def test_a_question_is_answered_only_on_yes_and_shows_what_it_was(x):
    x.told(OPS)
    out = x.say("2", "g1")
    assert "T-912" in out and "Clear the old backups?" in out and "“Wait”" in out and "public" in out and x.posts() == []
    assert x.say("yes").startswith("Done")
    assert x.posts() == [("POST", "4741/api/ticket/T-912/answer", {"text": "", "choice": "Wait"})]
    assert x.say("yes") == ("rover", "yes")
    x.say("only the oldest", "g1")
    assert x.say("no") == l.KEPT and len(x.posts()) == 1


def test_once_answered_the_next_words_are_not_asked_about(x):
    x.told(OPS)
    x.say("2", "g1")
    x.say("yes")
    assert x.say("what's the weather") == ("rover", "what's the weather")
    x.told(ART, id_="g2")
    x.say("Artsai, sounds good")
    assert x.say("what's the weather") == ("rover", "what's the weather")


def test_answer_by_its_ticket_still_says_which_even_in_a_swipe(x):
    x.told(OPS)
    assert "Answer T-6:" in x.say("answer T-6: 1", "g1")


def test_a_name_first_goes_to_what_it_texted_just_now_or_to_its_chat(x):
    x.told(ART)
    x.told(OPS, id_="g2")
    assert x.say("Artsai, sounds good") == a.WROTE.format(name="ARTSAI")
    assert "“Now”" in x.say("hey Uptime: now")
    assert x.say("Bootrom, how is it going?") == "Bootrom (game): hello" and x.posts()[-1] == ("POST", "4743/api/turn", {"lane": "game", "text": "how is it going?"})
    x.now += a.RECENT
    x.say("artsai: sounds good")
    assert x.posts()[-1] == ("POST", "4743/api/turn", {"lane": "art", "text": "sounds good"})


@pytest.mark.parametrize("text", ["Rover, hello", "RoverByte, hello", "Mom, hello", "Bootrom", "Bootrom,", "I saw Bootrom, nice", "art: a word", "stop texts from mom", "is it quiet today?", "read it to the kids", "read it"])
def test_what_is_not_theirs_is_roverbytes(x, text):
    assert x.say(text) == ("rover", text) and x.called == []


def test_an_unnamed_text_never_reaches_a_daemon_without_a_yes_and_is_asked_about_once(x):
    x.told(ART)
    assert x.say("the second one") == "Was that for ARTSAI? (yes or no)" and x.called == []
    assert x.say("no") == ("rover", "the second one") and x.called == []
    assert x.say("what's the weather") == ("rover", "what's the weather")
    x.told(ART, id_="g2")
    x.say("the third one")
    assert x.say("Yes please") == a.WROTE.format(name="ARTSAI") and x.posts() == [("POST", "4743/api/dmail", {"re": 7, "body": "the third one"})]
    assert x.say("yes") == ("rover", "yes") and len(x.posts()) == 1


def test_asked_about_and_not_answered_roverbyte_hears_both(x):
    x.told(ART)
    x.say("the second one")
    assert x.say("what time is it") == ("rover", "the second one\nwhat time is it")
    assert x.say("yes") == ("rover", "yes") and x.called == []
    x.told(ART)
    x.say("hm")
    assert x.say("cancel") == l.KEPT
    x.told(ART)
    x.say("hm")
    x.now += a.TTL
    assert x.say("yes") == ("rover", "yes") and x.called == []


def test_a_question_asked_about_shows_the_answer_so_one_yes_is_enough(x):
    x.told(OPS)
    out = x.say("now")
    assert out.endswith("(yes or no)") and "Was that for UPTIME?" in out and "“Now”" in out and "public" in out and x.posts() == []
    assert x.say("yes").startswith("Done") and x.posts() == [("POST", "4741/api/ticket/T-912/answer", {"text": "", "choice": "Now"})]


def test_one_that_could_not_be_looked_up_is_shown_after_the_yes(x):
    x.told(OPS)
    x.fail = l.Wrong(l.DOWN)
    assert x.say("now") == "Was that for UPTIME? (yes or no)"
    x.fail = None
    assert "“Now”" in x.say("yes") and x.posts() == []


@pytest.mark.parametrize("text", ["Rover, hi", "hey rover what's up", "@Packet: hi", "👍", " "])
def test_it_does_not_ask_about_what_is_plainly_not_an_answer(x, text):
    x.told(ART)
    assert x.a.wonder(CHAT, text) is None


def test_no_asking_after_15_minutes_nor_about_talk_nor_for_a_swipe_on_something_else(x):
    x.told(TALK, told=False)
    assert x.say("thanks") == ("rover", "thanks")
    x.told(ART)
    assert x.say("thanks", "one-of-rovers") == ("rover", "thanks")
    x.now += a.RECENT
    assert x.say("thanks") == ("rover", "thanks")


def test_a_reply_before_the_text_is_known_to_have_gone_is_asked_about(x):
    row = x.a.begin([ART])
    assert x.say("lovely", "g1").startswith("Was that for ARTSAI")
    x.a.done(row, ["g1"], None)
    assert x.say("lovely", "g1") == a.WROTE.format(name="ARTSAI")
    x.a.done(x.a.begin([OPS]), ["g9"], False)
    assert x.a._of("g9") is None


def test_a_swipe_on_talk_goes_on_with_that_daemon_even_in_a_1to1_with_another(x):
    x.told(TALK, told=False)
    x.say("speak with art")
    x.lead._with[CHAT] = (x.now, "art")
    assert x.say("and then?", "g1") == "Bootrom (game): hello"
    x.say("and you?")
    assert x.posts()[-1][2] == {"lane": "art", "text": "and you?"}


def test_a_thumbs_up_is_no_answer(x):
    x.told(OPS)
    assert x.a.read(CHAT, "Liked “UPTIME asks”", "g1", tapped=True) is None and x.a.wonder(CHAT, "Liked “UPTIME asks”", "g1", tapped=True) is None
    ev = lambda **d: SimpleNamespace(raw_message={"type": "new-message", "data": d}, reply_to_message_id="g1")
    assert a.swiped(ev(associatedMessageType="like")) == ("g1", True) and a.swiped(ev(associatedMessageType=2001)) == ("g1", True)
    assert a.swiped(ev(associatedMessageType=None)) == ("g1", False) and a.swiped(ev()) == ("g1", False)
    assert a.swiped(SimpleNamespace(raw_message=None, reply_to_message_id=None)) == (None, False)


def test_the_mornings_text_was_about_several(x):
    x.told(ART, OPS)
    assert x.say("the second one", "g1") == "That was about more than one thing. Start with a name: Artsai, Uptime" and x.called == []
    assert x.say("Uptime: now", "g1").startswith("Answer T-912")
    assert x.say("read it", "g1").startswith("ARTSAI:")
    x.told(ART, OPS, id_="g2")
    assert x.say("sounds good") == "Was that for ARTSAI or UPTIME? Say which, or no"
    assert x.say("yes") == ("rover", "sounds good\nyes")
    x.told(ART, OPS, id_="g3")
    x.say("sounds good")
    assert x.say("Artsai") == a.WROTE.format(name="ARTSAI") and x.posts()[-1][2] == {"re": 7, "body": "sounds good"}
    x.told(OPS, {**OPS, "ticket": "T-913"}, id_="g4")
    n_ = len(x.called)
    assert x.say("now", "g4") == "That was about more than one thing. For T-912, text 'answer T-912: your words'; for T-913, text 'answer T-913: your words'" and len(x.called) == n_


def test_a_picture_is_not_passed_on(x):
    x.told(ART)
    assert x.say("(attachment)", "g1", media=True) == "Artsai only reads words" and x.called == []
    assert x.say("(attachment)", media=True) == ("rover", "(attachment)")


def test_quiet_today_and_one_daemon_stopped(x):
    assert x.say("quiet today").startswith("OK, quiet until 8 am tomorrow")
    assert x.say("Texts back on please") == a.BACK_ON
    assert "Bootrom" in x.say("stop texts from Bootrom") and "Bootrom" in x.say("Start texts from game.")
    assert x.settings.did == [True, False, {"lane": "game", "on": False}, {"lane": "game", "on": True}]
    x.settings.hush = lambda on: (_ for _ in ()).throw(p.Said("could not be kept.", 503))
    assert x.say("quiet today") == "could not be kept."


def test_nothing_kept_holds_a_word_and_what_cannot_be_read_is_empty(x):
    x.told(ART)
    x.say("a secret thing")
    assert "secret" not in x.path.read_text() and "pier" not in x.path.read_text()
    for bad in ("{", '{"a": 1}', '[{"at": 1}]'):
        x.path.write_text(bad)
        assert x.make().rows == []
    x.a.rows = []
    for i in range(a.ROWS + 20):
        x.told(ART, id_=f"i{i}")
    assert len(json.loads(x.path.read_text())) == a.ROWS


# ---- notices.py: what each text was about, and quiet for today

def test_a_told_text_is_kept_with_its_ids(x, tmp_path):
    at = time.mktime((2026, 6, 10, 12, 0, 0, 0, 0, -1))
    from daemons_levels.contacts import Card
    book = p.People(tmp_path / "people.json", lambda: {OWNER}, lambda: ([Card("m", "Me", "Admin", (OWNER,))], []), object())
    went = [True]
    x.now, sent = at, []
    k = n.Notices(tmp_path / "n.json", book, lambda to, words, ids: sent.append(words) or ids.append("g5") or went[0], clock=lambda: x.now, answers=x.a)
    for kind in n.KINDS:
        k.change({"kind": kind, "on": True})
    item = {"key": "letter:7", "kind": "letters", "lane": "hub", "name": "ROVERBYTE", "words": "Hi", "at": at * 1000}
    q = {"key": "question:T-912:x", "kind": "questions", "lane": "ops", "name": "UPTIME", "ticket": "T-912", "words": "Now?", "at": at * 1000}
    assert k.tell({"items": [item]})["sent"]
    assert x.a._of("g5")["about"] == [{"kind": "letters", "lane": "hub", "name": "ROVERBYTE, for the hub", "letter": 7}]
    went[0] = False
    assert not k.tell({"items": [q]})["sent"] and len(x.a.rows) == 1
    went[0], x.now = True, at + n.AGAIN
    until = k.hush(True)
    assert time.localtime(until)[:4] == (2026, 6, 11, 8) and k.view()["hush"] == int(until * 1000)
    assert not k.tell({"items": [q]})["sent"]
    x.now = until + 1
    assert k.view()["hush"] is None and k.tell({"items": [q]})["sent"] and x.a.rows[-1]["about"] == [OPS]
    k.hush(True)
    assert k.set({"hush": False})["hush"] is None
    k.change({"quiet": [9, 9]})
    assert time.localtime(k.hush(True)).tm_hour == 8
    with pytest.raises(p.Said):
        k.change({"hush": True})


# ---- through the door and out again

class Adapter:
    def __init__(self):
        self.sent = []

    async def send(self, chat, words, **kw):
        self.sent.append(words)
        p.note({"guid": f"out{len(self.sent)}"})
        return SimpleNamespace(success=True)


def test_through_the_door_the_owner_alone_and_a_no_reaches_roverbyte(x, cworld):
    d, _, gw, store, _ = cworld
    d.replies.lead, d.replies.answers = x.lead, x.a
    x.told(ART)
    seen = []

    async def answer(adapter, chat, sender, cmd, arg, level):
        seen.append((cmd, arg["do"]))
        if cmd == a.COMMAND:
            x.a.answer(chat, arg)
    d.replies.answer = answer

    def text(event, to=None, **raw):
        event.reply_to_message_id = to
        if raw:
            event.raw_message = {"data": raw}
        return dispatch(d, gw, store, event)
    assert text(dm(OWNER, "I like it"), "g1")["action"] == "skip" and seen[-1] == (a.COMMAND, "to")
    count = len(seen)
    text(dm(OWNER, "Liked “that”"), "g1", associatedMessageType="like")
    text(dm(KIM, "I like it"), "g1")
    text(group(OWNER, "I like it", [OWNER, KIM]), "g1")
    assert len(seen) == count
    x.told(ART, id_="g2")
    assert text(dm(OWNER, "the second"))["action"] == "skip" and seen[-1] == (a.COMMAND, "wonder")
    assert text(dm(OWNER, "no")) == {"action": "rewrite", "text": "the second"}


def test_a_daemons_words_are_kept_with_every_bubbles_id(x, tmp_path):
    r = Replies(SimpleNamespace(), None, tmp_path)
    r.lead, r.answers = x.lead, x.a
    out, own = Adapter(), {"id": "owner"}
    asyncio.run(r.answer(out, CHAT, OWNER, l.COMMAND, {"do": "once", "who": "game", "words": "hi"}, own))
    assert x.a._of("out1")["about"] == [TALK] and not x.a._of("out1")["told"]
    asyncio.run(r.answer(out, CHAT, OWNER, a.COMMAND, {"do": "to", "about": [ART], "words": "read it"}, own))
    assert x.a._of("out2")["about"] == [ART] and x.a._of("out2")["told"]
    asyncio.run(r.answer(out, CHAT, OWNER, a.COMMAND, {"do": "kept"}, own))
    assert x.a._of("out3") is None and out.sent[-1] == l.KEPT
    r._busy.add(CHAT)
    asyncio.run(r.answer(out, CHAT, OWNER, a.COMMAND, {"do": "wonder", "ask": {"about": [ART], "words": "hm"}}, own))
    assert out.sent[-1] == l.MOMENT and x.a._waiting == {}      # never asked, so a "yes" is to nothing
    r.close()


def test_the_last_door_notes_the_id_of_what_it_sent_and_so_does_a_look_afterwards():
    class A:
        async def _api_post(self, path, payload):
            if path.endswith("query"):
                return {"data": [{"guid": "late", "text": "hello", "isFromMe": True, "dateCreated": 9e15, "chats": [{"guid": CHAT}]}]}
            return {"data": {"guid": f"id-{payload['message']}"}}
    p.install(A, SimpleNamespace(why=lambda *a: None))

    async def go():
        ids = []
        p.NOTED.set(ids)
        for m in ("a", "b"):
            await A()._api_post("/api/v1/message/text", {"chatGuid": CHAT, "message": m})
        await A()._api_post("/api/v1/chat/new", {"addresses": [OWNER], "message": "c"})
        assert await texting._went(A(), OWNER, "hello", 1000.0) is True
        p.NOTED.set(None)
        await A()._api_post("/api/v1/message/text", {"chatGuid": CHAT, "message": "d"})
        return ids
    assert asyncio.run(go()) == ["id-a", "id-b", "late"]
