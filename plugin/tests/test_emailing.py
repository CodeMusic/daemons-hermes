"""C-865: the owner has RoverByte email a contact, and it goes only on their yes. Only 555 numbers and @example.com addresses."""
import asyncio
import json
import smtplib
from types import SimpleNamespace

import pytest

from daemons_levels import door as door_mod
from daemons_levels import mail
from daemons_levels import texting as t
from daemons_levels.contacts import Card
from daemons_levels.replies import Replies
from test_door import KIM, OWNER
from test_texting import CARDS, CHAT, M, OLD, S1, Adapter, _wired, say

BOX = mail.Box("rover@example.com", "app-pw", "gmail")
MOM = "mom@example.com"


@pytest.fixture
def x():
    went = []
    x = t.Texting(lambda: CARDS, lambda: {OLD}, lambda p: "hi", lambda: x.t[0], boxes=lambda: [BOX], mailer=lambda box, m: went.append((box, m)))
    x.t, x.went = [0.0], went
    return x


def yes(x, tmp_path):
    """What the owner reads after their yes."""
    r, a = Replies(None, None, tmp_path), Adapter([])
    r.texting = x
    try:
        asyncio.run(r.answer(a, CHAT, OWNER, *x.read(CHAT, "yes"), door_mod.OWNER_LEVEL))
    finally:
        r.close()
    return [words for _, words in a.sent]


def test_it_is_shown_first_and_goes_on_the_yes_once(x, tmp_path):
    assert say(x, "can you email Mom a happy new year?") is None                        # talk: it goes to the model
    got = x.propose(CHAT, "Mom", "Happy new year!\n\nLove,\nRover", "Happy  New\nYear")
    assert got["ready"] is True and got["sent"] is False and x.went == []
    out = x.under(CHAT, "Woof!")
    assert out == "Woof!\n\n" + t.DRAFT_MAIL.format(name="Mom", handle=MOM, subject="Happy New Year", words="Happy new year!\nLove,\nRover") and x.went == []
    assert yes(x, tmp_path) == [t.EMAILED.format(name="Mom")]
    (box, m), = x.went
    assert box is BOX and (m["To"], m["Subject"], m["From"]) == (MOM, "Happy New Year", "RoverByte <rover@example.com>")
    assert m.get_content().strip() == "Happy new year!\n\nLove,\nRover"                 # as it was written, blank lines and all
    assert not m["Message-ID"].startswith("<dmail.") and m["Cc"] is None and m["Bcc"] is None
    assert x.read(CHAT, "yes") is None


@pytest.mark.parametrize("answer", ["no", "make it shorter", "yes?"])
def test_anything_but_a_yes_sends_nothing(x, answer):
    x.propose(CHAT, "Mom", "hi", "Hello")
    x.under(CHAT, "")
    say(x, answer)
    assert x.read(CHAT, "yes") is None and x.went == []


def test_an_email_nobody_was_shown_never_goes(x):
    x.propose(CHAT, "Mom", "hi", "Hello")
    assert x.read(CHAT, "yes") is None and x.under(CHAT, "ok") is None and x.went == []


@pytest.mark.parametrize("who, to", [("mom", MOM), ("Mom Ng", MOM), ("MOM@example.com", MOM), (M, MOM)])
def test_it_goes_to_an_address_on_their_card(x, who, to):
    assert x.propose(CHAT, who, "hi", "Hello")["ready"] and f"({to})" in x.under(CHAT, "")


@pytest.mark.parametrize("who, words, says", [("stranger@example.com", "hi", "Nobody"), ("Zed", "hi", "Nobody"), ("Sam Lee", "hi", "no email"), ("Mom", " ", "words")])
def test_a_stranger_no_address_or_no_words_is_told_to_the_model_and_shown_to_nobody(x, who, words, says):
    got = x.propose(CHAT, who, words, "Hello")
    assert says in got["error"] and "ready" not in got and x.under(CHAT, "hm") is None


def test_an_old_address_is_not_written_to(x):
    x.skip = lambda: {MOM}
    assert "no email" in x.propose(CHAT, "Mom", "hi", "Hello")["error"]


def test_with_no_inbox_of_its_own_it_says_so(x):
    x.boxes = lambda: []
    assert x.propose(CHAT, "Mom", "hi", "Hello") == {"error": t.NO_BOX}


def test_no_subject_gets_one_the_owner_sees(x):
    for subject in ("", " \n"):
        x.propose(CHAT, "Mom", "hi", subject)
        assert f"Subject: {t.SUBJECT}\n" in x.under(CHAT, "")


def test_an_email_and_a_text_wait_their_turn(x):
    assert x.propose(CHAT, "Mom", "hi", "Hello")["ready"] and "one at a time" in x.propose(CHAT, "Mom", "hi")["error"].lower()
    assert x.under(CHAT, "").startswith("Email to Mom")


def test_the_settings_are_asked_when_it_is_put_up_and_again_as_it_goes(x, tmp_path):
    no = []
    x.why = lambda handle, how: "no" if (handle, how) in no else None
    x.propose(CHAT, "Mom", "hi", "Hello")
    x.under(CHAT, "")
    no.append((MOM, "start"))
    assert yes(x, tmp_path) == [t.NOT_EMAILED.format(name="Mom")] and x.went == []
    assert x.propose(CHAT, "Mom", "hi", "Hello") == {"error": t.NOT_LET.format(name="Mom Ng")}


@pytest.mark.parametrize("trouble, said", [(smtplib.SMTPAuthenticationError(535, b"no"), t.NOT_EMAILED), (smtplib.SMTPRecipientsRefused({}), t.NOT_EMAILED),
                                           (PermissionError("off"), t.NOT_EMAILED), (ConnectionRefusedError(), t.NOT_EMAILED),
                                           (smtplib.SMTPServerDisconnected("gone"), t.UNSURE_MAIL), (TimeoutError(), t.UNSURE_MAIL)])
def test_the_owner_is_told_the_truth_when_it_did_not_go_or_may_have(x, tmp_path, caplog, trouble, said):
    def broken(box, m):
        raise trouble
    x.mailer = broken
    x.propose(CHAT, "Mom", "hi", "Hello")
    x.under(CHAT, "")
    assert yes(x, tmp_path) == [said.format(name="Mom")] and x.lately(CHAT) == []
    assert MOM not in caplog.text and "app-pw" not in caplog.text


def test_the_model_is_told_for_half_an_hour_what_it_emailed(monkeypatch, x, tmp_path):
    d = _wired(monkeypatch, x, (OWNER, CHAT, False, True))
    assert "email_contact" in d._on_texting()["context"] and "already sent" not in d._on_texting()["context"]
    x.propose(CHAT, "Mom", "hi there", "Hello")
    x.under(CHAT, "")
    assert "already sent" not in d._on_texting()["context"]                             # shown is not sent
    yes(x, tmp_path)
    ctx = d._on_texting()["context"]
    assert "already sent" in ctx and "email to Mom" in ctx and "hi there" in ctx and x.lately("another chat") == []
    x.t[0] += 1800
    assert "already sent" not in d._on_texting()["context"]


def test_the_tool_works_in_an_owners_own_dm_and_nowhere_else(monkeypatch, x):
    d = _wired(monkeypatch, x, (OWNER, CHAT, False, True))
    args = {"who": "Mom", "subject": "Hello", "words": "hi"}
    assert json.loads(d._email_contact(args, task_id="t"))["ready"] is True
    assert d._on_reply(response_text="Woof", platform="bluebubbles") == "Woof\n\n" + t.DRAFT_MAIL.format(name="Mom", handle=MOM, subject="Hello", words="hi")
    assert "ready" in json.loads(d._email_contact({"who": "Mom", "words": "hi"})) and x.under(CHAT, "")      # no subject is still an email
    assert "error" in json.loads(d._email_contact(None))
    for who in (None, (KIM, f"any;-;{KIM}", False, False), (OWNER, "any;+;group1", True, False), ("", "", False, False)):
        monkeypatch.setattr(d, "_GATE", SimpleNamespace(_who=lambda who=who: who))
        assert json.loads(d._email_contact(args)) == {"error": t.NOT_HERE} and x._proposed == {}


def test_hermes_is_given_the_tool(tmp_path, monkeypatch):
    from pathlib import Path
    import daemons_levels as d
    from test_register import Ctx
    monkeypatch.setenv("DAEMONS_HERMES_KEYFILE", str(tmp_path / "missing.json"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(d, "_DOOR", None)
    ctx = Ctx()
    d.register(ctx)
    toolset, schema, handler = ctx.tools["email_contact"]
    assert toolset == ctx.tools["text_contact"][0] and schema["name"] == "email_contact" and handler is d._email_contact
    assert set(schema["parameters"]["required"]) == {"who", "subject", "words"}
    assert "  - email_contact\n" in (Path(d.__file__).parent / "plugin.yaml").read_text()


def test_it_is_the_owners_yes_that_sends_and_the_model_is_told_so(x, monkeypatch):
    monkeypatch.setenv("DAEMONS_OWNER_NAME", "Alex")
    for got in (x.propose(CHAT, "Mom", "hi"), x.under(CHAT, "") and x.propose(CHAT, "Mom", "hi", "Hello")):
        assert "only Alex's yes sends it" in got["note"] and "Mom is not asked" in got["note"]


@pytest.mark.parametrize("words", ["Love,\nChris and [Your Name]", "Hi [Name], it's Rover", "See you at <insert time>", "Hi {name}!", "Love, [my name here]", "Dear [Recipient's Name],"])
def test_a_blank_left_in_the_words_goes_back_to_the_model(x, words):
    for more in ({}, {"subject": "Hello"}):
        got = x.propose(CHAT, "Mom", words, **more)
        assert got == {"error": t.BLANK} and x.under(CHAT, "") is None
    assert x.propose(CHAT, "Mom", "hi", words) == {"error": t.BLANK}


@pytest.mark.parametrize("words", ["See you [maybe] at six", "I <3 you", "Your name came up at supper", "a [name tag] for the dog"])
def test_and_brackets_that_are_only_brackets_go(x, words):
    assert x.propose(CHAT, "Mom", words, "Hello")["ready"]


@pytest.mark.parametrize("line", ["It's all set to go, no approval needed.", "She'll receive it shortly 💛", "Mom will approve it on her phone", "They will get it soon", "Mom should have it in a minute"])
def test_a_line_that_says_it_goes_without_the_owner_is_taken_out(x, line):
    """What a small model said over words that were still waiting for a yes."""
    for more in ({}, {"subject": "Hello"}):
        x.propose(CHAT, "Mom", "hi", **more)
        out = x.under(CHAT, f"Woof!\n{line}")
        assert out.startswith("Woof!\n\n") and line not in out and out.endswith("Send it? (yes or no)")


def test_the_model_is_told_whose_name_to_write_in():
    """It signed a text "from, the agent"."""
    assert all("as Rover" in tool["description"] for tool in (t.TOOL, t.MAIL_TOOL)) and "Rover" in t.BLANK
