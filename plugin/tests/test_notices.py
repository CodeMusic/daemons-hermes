"""C-847: a daemon's letters and questions, told to the owner by text. Only 555 numbers and @example.com; nothing here sends."""
import json
import stat
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from daemons_levels import notices as n, people as p
from daemons_levels.contacts import Card

ME, MINE, ROVER, KIM = "+16135550100", "me@example.com", "rover@example.com", "+16135550101"


def at(hour, day=10, minute=0):
    return time.mktime((2026, 6, day, hour, minute, 0, 0, 0, -1))


@pytest.fixture
def w(tmp_path):
    w = SimpleNamespace(cards=[Card("m", "Me", "Admin", (MINE, ME)), Card("r", "Rover", "Admin", (ROVER,)), Card("k", "Kim Example", "Family", (KIM,))],
                        sent=[], went=True, now=at(12), skip=set(), path=tmp_path / "notices.json")
    w.people = p.People(tmp_path / "people.json", lambda: {ME, ROVER}, lambda: None if w.cards is None else (w.cards, []), object(), skip=lambda: w.skip)

    def text(to, words, ids):
        ids.append(f"g{len(w.sent) + 1}")
        w.sent.append((to, words))
        if isinstance(w.went, Exception):
            raise w.went
        return w.went
    w.make = lambda: n.Notices(w.path, w.people, text, own=lambda: {ROVER}, clock=lambda: w.now)
    w.n = w.make()
    return w


def letter(w, k=1, lane="art", name="ARTSAI", words="Three ways the pier could look", when=None):
    return {"key": f"letter:{k}", "kind": "letters", "lane": lane, "name": name, "words": words, "at": (w.now if when is None else when) * 1000}


def question(w, k=1, words="Clear the old backups now, or wait?", choices=("Now", "Wait"), when=None, **kw):
    return {"key": f"question:T-{k}:x", "kind": "questions", "lane": "ops", "name": "Uptime", "ticket": f"T-{k}", "words": words,
            "choices": list(choices), "at": (w.now if when is None else when) * 1000, **kw}


def on(w, *kinds):
    for k in kinds or n.KINDS:
        w.n.set({"kind": k, "on": True})


def tell(w, *items):
    return w.n.tell({"items": list(items)})["sent"]


def test_nothing_goes_until_it_is_turned_on_and_nothing_from_before(w):
    assert tell(w, letter(w), question(w)) is False and not w.path.exists()
    old = letter(w, 1, when=w.now - 60)
    on(w, "letters")
    assert tell(w, old, question(w)) is False and w.sent == []
    w.now += 5
    assert tell(w, old, letter(w, 2)) is True
    assert w.sent == [(ME, "ARTSAI sent you a letter: “Three ways the pier could look”. It's in D-MAIL\n" + n.READ)]
    assert stat.S_IMODE(w.path.stat().st_mode) == 0o600 and "pier" not in w.path.read_text()


def test_a_question_has_its_choices_and_how_to_answer(w):
    on(w)
    tell(w, question(w, 912))
    assert w.sent[0][1] == "UPTIME asks (T-912): Clear the old backups now, or wait?\n1 Now\n2 Wait\nSwipe on this to answer, or text 'answer T-912: your words' (or a number)"
    tell(w, question(w, 913, "What key?", ()))
    assert w.sent[1][1] == "UPTIME asks (T-913): What key?\nSwipe on this to answer, or text 'answer T-913: your words'"
    from daemons_levels.lead import Grammar, TEAM
    assert Grammar(TEAM).read("open questions")["do"] == "questions" and "open questions" in n.OPEN
    assert Grammar(TEAM).read("answer T-912: 2")["do"] == "answer"


def test_each_goes_once_even_after_a_restart_and_one_at_a_time(w):
    on(w)
    items = [letter(w, 1), letter(w, 2), question(w, 3)]
    assert [tell(w, *items) for _ in range(5)] == [True, True, True, False, False]
    w.n = w.make()
    assert tell(w, *items) is False
    assert tell(w) is False and tell(w, *items) is False        # gone for a moment, and back
    w.now += 60 * 86400
    assert tell(w, *items) is False
    w.now += 60 * 86400                                         # it waited all along
    assert tell(w, *items) is False and len(w.sent) == 3


def test_quiet_hours_hold_what_still_waits_for_one_text(w):
    on(w)
    w.now = at(23)
    a, b, c = letter(w, 1), question(w, 2), letter(w, 3)
    assert tell(w, a, b, c) is False
    w.now = at(3, 11)
    assert tell(w, a, b, c) is False and w.sent == []
    w.now = at(8, 11)
    d = letter(w, 4)
    assert tell(w, a, b, d) is True                             # c was read in the night
    assert w.sent == [(ME, "\n".join([n.MORNING, n.Notices._line(n.Notices._item(a)), n.Notices._line(n.Notices._item(b)), n.OPEN]))]
    assert tell(w, a, b, d) is True and "sent you a letter" in w.sent[1][1] and tell(w, a, b, d) is False
    assert json.loads(w.path.read_text())["n"] == 2


def test_one_alone_in_the_morning_is_said_as_any_other_and_many_are_cut(w):
    on(w)
    w.now = at(22)
    a = question(w, 1)
    tell(w, a)
    w.now = at(9, 11)
    tell(w, a)
    assert w.sent[-1][1].startswith("UPTIME asks (T-1)") and "answer T-1" in w.sent[-1][1]
    w.now = at(22, 11)
    many = [letter(w, i) for i in range(10, 22)]
    tell(w, *many)
    w.now = at(9, 12)
    tell(w, *many)
    assert w.sent[-1][1].splitlines()[-1] == n.MORE.format(n=4) and len(w.sent[-1][1].splitlines()) == 10


@pytest.mark.parametrize("quiet,hours", [([21, 8], {21, 0, 7}), ([1, 7], {1, 6}), ([9, 9], set())])
def test_the_quiet_hours_are_the_owners(w, quiet, hours):
    d = {"quiet": quiet}
    assert {h for h in (0, 1, 6, 7, 8, 9, 20, 21) if w.n._quiet(d, at(h))} >= hours
    assert not any(w.n._quiet(d, at(h)) for h in (8, 9, 20))


def test_past_the_days_most_nothing_more_goes_that_day_or_later(w):
    on(w)
    w.n.set({"most": 2})
    items = [letter(w, i) for i in range(4)]
    assert [tell(w, *items) for _ in range(4)] == [True, True, False, False]
    w.now = at(12, 11)
    assert tell(w, *items) is False and tell(w, letter(w, 9)) is True and len(w.sent) == 3


def test_an_unticked_daemon_says_nothing_and_nothing_old_when_ticked_again(w):
    on(w)
    w.n.set({"lane": "art", "on": False})
    a = letter(w, 1)
    assert tell(w, a, question(w, 2)) is True and w.sent[0][1].startswith("UPTIME")
    w.n.set({"lane": "art", "on": True})
    assert tell(w, a) is False and tell(w, letter(w, 5)) is True


def test_one_that_did_not_go_is_tried_later_and_one_that_may_have_is_not(w):
    on(w)
    a = letter(w, 1)
    for bad in (False, p.Said("RoverByte isn't connected", 503)):
        w.went = bad
        assert tell(w, a) is False
        assert w.n.view()["today"] == 0 and w.n.view()["last"]["went"] is False
        assert tell(w, a) is False
        w.now += n.AGAIN + 1
    assert len(w.sent) == 2
    w.went = None
    assert tell(w, a) is True and tell(w, a) is False
    assert w.n.view()["last"]["went"] is None and w.n.view()["today"] == 1 and len(w.sent) == 3


def test_a_night_that_could_not_be_told_is_still_one_text_later(w):
    on(w)
    w.now = at(23)
    a, b = letter(w, 1), letter(w, 2)
    tell(w, a, b)
    w.now, w.went = at(8, 11), False
    tell(w, a, b)
    w.now, w.went = at(9, 11), True
    assert tell(w, a, b) is True and w.sent[-1][1].startswith(n.MORNING)


def test_it_goes_only_to_the_owners_own_card(w):
    assert [(x["way"], x["shown"]) for x in w.n.view()["ways"]] == [("text", "…0100"), ("email", "m…@example.com")]     # never RoverByte's
    for bad in (n.way_id(KIM), n.way_id(ROVER), KIM, ME, None):
        with pytest.raises(p.Said):
            w.n.set({"to": bad})
    on(w)
    w.n.set({"to": n.way_id(MINE)})
    tell(w, letter(w, 1))
    assert w.sent[-1][0] == MINE
    w.cards[0] = Card("m", "Me", "Admin", (ME,))                # taken off the card
    assert tell(w, letter(w, 2)) is False and not any(x["picked"] for x in w.n.view()["ways"])
    assert "0100" not in json.dumps(w.n.view(), ensure_ascii=False).replace("…0100", "")


def test_no_address_can_be_given_with_what_waits(w):
    on(w)
    tell(w, {**letter(w, 1), "to": KIM, "handle": KIM, "address": KIM})
    assert w.sent[0][0] == ME


def test_contacts_that_cannot_be_read_and_settings_that_cannot_mean_no_text(w):
    on(w)
    cards, w.cards = w.cards, None
    with pytest.raises(p.Said):
        tell(w, letter(w, 1))
    w.cards = cards
    for broken in ("{", "[]", '{"quiet": [99, 1]}', '{"on": 3}', '{"on": {"letters": "x"}}', '{"most": true}'):
        w.path.write_text(broken)
        with pytest.raises(p.Said):
            tell(w, letter(w, 1))
        with pytest.raises(p.Said):
            w.n.set({"most": 3})
    assert w.sent == []


def test_it_works_with_all_messages_out_off_as_every_text_to_the_owner_does(w):
    on(w)
    w.people.set({"out": False})
    assert tell(w, letter(w, 1)) is True


def test_words_are_one_line_with_no_link_and_the_hubs_daemon_is_told_apart(w):
    on(w)
    tell(w, letter(w, 1, words="see\n\nhttps://example.com/x  now\u202e " + "a" * 400))
    said = w.sent[0][1].removesuffix("\n" + n.READ)
    assert "\n" not in said and "http" not in said and "(link) now" in said and "…”" in said and "\u202e" not in said
    tell(w, letter(w, 2, lane="hub", name="RoverByte"))
    assert w.sent[1][1].startswith("ROVERBYTE, for the hub, sent you")


def test_what_is_not_well_formed_is_left_out(w):
    on(w)
    good = letter(w, 1)
    for bad in (None, 3, {}, {**good, "kind": "words"}, {**good, "key": "a b"}, {**good, "lane": "../x"}, {**good, "words": ""}, {**good, "name": 4},
                {**good, "at": "now"}, {**question(w), "ticket": "nope"}):
        assert tell(w, bad) is False, bad
    for bad in (None, {}, [good] * 201):
        with pytest.raises(p.Said):
            w.n.tell({"items": bad})
    for bad in ({}, {"kind": "words", "on": True}, {"kind": "letters", "on": 1}, {"most": 0}, {"most": 21}, {"most": True}, {"quiet": [1]}, {"quiet": [1, 24]},
                {"lane": "A B", "on": False}, {"most": 3, "to": "x"}):
        with pytest.raises(p.Said):
            w.n.set(bad)
    assert w.sent == []


def test_two_askings_at_once_send_one_text(w):
    on(w)
    a = letter(w, 1)
    inner = []
    real = w.n.text
    w.n.text = lambda to, words, ids: (inner.append(tell(w, a, letter(w, 2))), real(to, words, ids))[1]
    assert tell(w, a) is True and inner == [False] and len(w.sent) == 1


def test_eudaimonia_asks_with_the_key(w, tmp_path):
    s = p.serve(w.people, tmp_path / "key.json", 0, notices=w.n)
    try:
        key = json.loads((tmp_path / "key.json").read_text())["key"]

        def ask(path, body, k=key):
            q = urllib.request.Request(f"http://127.0.0.1:{s.server_port}{path}", json.dumps(body, ensure_ascii=False).encode(), {"X-People-Key": k})
            try:
                with urllib.request.urlopen(q, timeout=10) as a:
                    return a.status, json.load(a)
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)
        assert ask("/notices", {}, "no")[0] == 401
        assert ask("/notices/set", {"kind": "letters", "on": True})[1]["on"] == {"letters": True, "questions": False}
        big = [letter(w, i, words="é" * 300) for i in range(200)]
        assert ask("/notices/tell", {"items": big}) == (200, {"sent": True})
    finally:
        s.shutdown()
        s.server_close()


def test_a_text_cut_off_on_its_way_may_have_gone_and_is_not_sent_again(w):
    import concurrent.futures
    on(w)
    a = letter(w, 1)
    w.went = concurrent.futures.CancelledError()            # the gateway stopping while BlueBubbles may have it
    assert tell(w, a) is True
    assert w.n.view()["last"]["went"] is None and w.n.view()["today"] == 1
    w.went, w.n = True, w.make()                             # the next gateway
    w.now += n.AGAIN + 1
    assert tell(w, a) is False and len(w.sent) == 1


def test_a_card_sharing_an_address_with_the_owners_is_never_offered(w):
    w.cards.insert(0, Card("f", "Pat Example", "Family", ("+16135550102", MINE)))     # listed first, the home email on both
    ways = [x["shown"] for x in w.n.view()["ways"]]
    assert ways == ["…0100"]                                 # neither Pat's number nor the shared email
    on(w)
    tell(w, letter(w, 1))
    assert w.sent[-1][0] == ME


def test_the_owners_own_handle_is_the_default(w):
    w.cards[0] = Card("m", "Me", "Admin", ("+16135550103", MINE, ME))
    assert w.n.view()["ways"][0]["shown"] == "…0100"
    on(w)
    tell(w, letter(w, 1))
    assert w.sent[-1][0] == ME


@pytest.mark.parametrize("link", ["HTTPS://example.com/x", "www.example.com/x", "Http://example.com", "ht\u200btps://example.com/x"])
def test_no_link_comes_through_in_any_case_or_broken_by_a_hidden_character(w, link):
    assert n.flat(f"see {link} now", 300) == "see (link) now"


def test_an_empty_choice_keeps_its_number(w):
    on(w)
    tell(w, question(w, 1, choices=("Now", "\u200b", "Wait")))
    lines = w.sent[0][1].split("\n")
    assert "1 Now" in lines and "2 …" in lines and "3 Wait" in lines


def test_quiet_today_can_be_asked_about_and_settings_that_cannot_be_read_are_quiet(w):
    """C-858: RoverByte says nothing of an answer meanwhile."""
    assert w.n.hushed() is False
    until = w.n.hush(True)
    assert w.n.hushed() is True
    w.now = until + 1
    assert w.n.hushed() is False
    w.path.write_text("{")
    assert w.n.hushed() is True
