# Hermes, behind the hub (C-699)

[Hermes Agent](https://github.com/NousResearch/hermes-agent) (Nous Research's open agent) runs on roverbyteseer and
thinks with the Tiiny, through roverbyteseer's LiteLLM. `daemons_mcp.py` is the one door it has into the household's
DAEMONS: an MCP server over stdio, with no dependencies beyond Python 3.9.

| Here | What it is |
|---|---|
| `daemons_mcp.py` | the MCP server, and the morning brief's words |
| `daemons_brief.py` | the brief's job, copied into `~/.hermes/scripts/` |
| `plugin/` | the two plugins (who may text, each chat's memory), their installer and tests |
| `docs/` | the design: [HERMES](docs/HERMES.md), [the plugins](docs/HERMES-PLUGINS.md), and the plans it was built from |

The hub's half (`/api/hermes/*`, the HERMES book) is in [daemons-companion](https://github.com/CodeMusic/daemons-companion),
where this code lived until 16 December 2026. DAEMONS is said DAY-mons.

## What it can do

| tool | what it does | changes anything? |
|---|---|---|
| `daemons_meetings` | the recent meetings, each with its summary and its **open** action items | no |
| `daemons_meeting` | one meeting whole (its transcript only when asked) | no |
| `daemons_today` | the day as the app's front page shows it: the carried daemon, the day, the season | no |
| `daemons_ticket` | one ticket from Redmine | no |
| `daemons_lane_tickets` | a lane's open tickets | no |
| `daemons_waiting_on_you` | the questions the lanes have put to you in Redmine, still unanswered | no |
| `daemons_action` | a meeting's action item ticked done, or open again | **on the hub** |
| `daemons_ticket_new` | a new ticket, as lane `hermes` | **in Redmine**, only with its own lane key, ten a day at most |

**Never**: a paid model (this server calls no model at all), a device, driver or motor (DAEMONS EMBODIED's gate),
or a message sent on your behalf. Nothing personal goes into a ticket.

## Setting it up

1. **Pair it with the hub**, once: make a PAIR code on the hub (THE ENGINE ROOM, or the app's pairing), then on
   roverbyteseer:
   ```sh
   python3 daemons_mcp.py pair 123456
   ```
   Its own key is kept in `~/.hermes/daemons-companion.json` (0600), outside every repository. Forget **Hermes** in the
   hub's paired list to stop it at once.
2. **Give it a lane of its own** (optional; without one it reads tickets but never opens one): a Redmine user
   `lane-hermes`, and its key as `REDMINE_KEY_HERMES=` in `~/.redmine.env`.
3. **Register it with Hermes**, then restart Hermes's gateway:
   ```sh
   hermes mcp add daemons --command python3 --args "$HOME/Projects/daemons-hermes/daemons_mcp.py"
   ```
4. Check what it can reach: `python3 daemons_mcp.py check`.

Settings, from the environment: `DAEMONS_HUB` (default `http://daemons-hearth:4730`), `DAEMONS_REPO` (default
`~/Projects/DAEMONS`, for `tools/tickets.py` as its `origin/main` has it, copied to `~/.hermes/daemons-tools`), `DAEMONS_HERMES_KEYFILE`. Its log is `~/.hermes/logs/daemons-mcp.log`.

## Hermes by level (C-743 to C-747; `docs/HERMES.md`)

Who may text Hermes, and what each one may use, is kept on the hub (`/api/hermes/*`, home and tailnet only). The Owner
is TEXTING's trainer list; everyone else is a person the Owner added as Family, Friend or Acquaintance, and a stranger's
first text waits as a request. Two plugins carry it into Hermes: `plugin/daemons_levels` (the door and the tool gate,
failing closed when the hub cannot answer) and `plugin/daemons_pools` (each chat only its own memory pool).

**Install** (on the machine Hermes runs on, after the hub is deployed with `/api/hermes/*`):

1. Back up `~/.hermes/config.yaml`, `~/.hermes/.env` and `~/.hermes/memories/`.
2. `plugin/install.sh` (copies both plugins into `~/.hermes/plugins/`).
3. `python3 plugin/move_memory.py --write` (Hermes's own memory into the Owner's pool, a backup kept).
4. In `config.yaml`: `memory.memory_enabled: false`, `memory.user_profile_enabled: false`,
   `memory.provider: daemons_pools`, `memory.nudge_interval: 0`, `skills.creation_nudge_interval: 0`, and
   `daemons_levels` under `plugins.enabled`. In `.env`: `DAEMONS_LEVELS_MEDIA_DIRS` names ACE-Step's output folders.
5. The Owner's handles on TEXTING's trainer list (`POST /api/text/settings {"trainer": ...}`) and in
   `BLUEBUBBLES_ALLOWED_USERS` exactly as BlueBubbles sends them.
6. `launchctl kickstart -k gui/$(id -u)/ai.hermes.gateway`; `hermes plugins list` shows `daemons_levels` enabled and
   `hermes memory status` shows `daemons_pools`. After every Hermes update, check both again.

**Rollback**: put back the three backups, remove the two folders from `~/.hermes/plugins/`, restart the gateway.

**The commands** (C-748 to C-750; `docs/HERMES.md` 7) are answered by the plugin, without the model: `speak <words>`,
*show me what you look like*, *sing your song*, *which daemons*, `become <name>`, *back to RoverByte*, `@name: ...` for
one message, and stopping the new-daemon texts. **Updating**: deploy the hub first, copy `~/.hermes/plugins/daemons_levels`
aside, run `install.sh`, restart the gateway. To go back, put that copy in place and restart; the newer hub still serves
the older plugin.

**Who may be written to** (C-841; `plugin/daemons_levels/people.py`): the Contacts app on this Mac is the only list. Every text,
file and email Hermes sends is checked just before it goes: the person must have a card holding that very number or email, and
nothing in EUDAIMONIA's SETTINGS: PEOPLE may say no. Contacts that can't be read mean nothing is sent; the Owner's own handles
and Hermes's home chat (`BLUEBUBBLES_HOME_CHANNEL`) always work, with ALL MESSAGES OUT off too. A text Hermes begins by itself (its
`send_message` tool, a timed job) is asked about as "I can write to them", an answer as "can write to the daemons". Somebody the hub knows but no card holds is not read or answered. What was narrowed is in `people.json`, beside
`contacts.json`. The gateway answers EUDAIMONIA on `127.0.0.1:4797`, with the key it makes itself in `~/.daemons-people.json`
(0600). Deleting that file and restarting the gateway makes a new key. D-MAIL asks it too, before each email (`/people/may`), and for the
email on a card picked there (`/people/emails`, C-844).

**A chat in FIELDS with somebody from the contacts** (E-179; `plugin/daemons_levels/rooms.py`): FIELDS asks at the same address to text them
(`/rooms/say`), and the first text says what it is. While it is open, what that person texts goes to FIELDS (`/rooms/heard`) and not to RoverByte,
unless it begins with "Rover"; STOP leaves it. It closes when the owner closes it, or after a day with nothing said. Nothing they said to
RoverByte goes there. The open chats are in `rooms.json`, beside `people.json`. It can also be a group text
RoverByte is already in (C-846, `/rooms/groups`), when everyone in it may be texted; there, STOP from anyone closes it. BlueBubbles can't begin
a new group text on this Mac: that needs its Private API helper, which isn't connected.

**Texts to the owner** (C-847; `plugin/daemons_levels/notices.py`): EUDAIMONIA says what waits on them, a daemon's letter or a question on a
ticket (`/notices/tell`), and RoverByte tells it to them once, the daemon's name first. It never takes an address: the owner picks one from
their own card. All of it is off until turned on in SETTINGS: PEOPLE (`/notices/set`), and holds to their quiet hours and their most in a day.
The settings, and the keys of what was told, are in `notices.json`, beside `people.json`.

**The owner's replies** (C-850; `plugin/daemons_levels/answers.py`): in the owner's own chat, a swipe on a daemon's text goes to that daemon: a
letter is answered in D-MAIL, a question on its ticket (shown first, and waiting for "yes"), talk in FIELDS. So does a text that starts with its
name. Anything else is RoverByte's; within 15 minutes of a daemon's text it asks, once, "Was that for BOOTROM?". A thumbs-up is no answer.
"read it" brings the letter; "quiet today", "texts back on" and "stop texts from Bootrom" are the settings by text. `answers.json` keeps which
text was about what, by id, and never a word of it.

**When a contact answers** (C-858; `plugin/daemons_levels/passing.py`): when somebody answers a text the Owner had RoverByte send, RoverByte
chooses whether to say so: in its own words, with only a woof, or not at all. It may keep quiet, but a turn in which the Owner asks is told what came
back, so it never says nothing did; and what sounds like a confidence it keeps to itself (C-875). `passing.json`, beside `people.json`, holds who was texted and
whether they answered and whether it is to be kept, never what they wrote.

**Email** (C-769; `docs/HERMES.md` 11): `python3 plugin/mail_setup.py` takes an inbox's app password and tries
it, `--check` tries those it has, `--remove ADDRESS` takes one out. Restart the gateway after. With none, email is off. RoverByte also emails a
contact from that inbox when the owner asks, on their yes, and no other program on the Mac may email for him (C-865).

**The project's daemons** (C-767; `docs/HERMES.md` 13): `~/.daemons-text.json`, mode 0600, `{"key": "<64 random hex digits>",
"account": "<an admin's name on EUDAIMONIA>"}`, on the machine that runs Hermes, EUDAIMONIA and FIELDS. Without it only the ticket
commands work. Deleting it turns the rest off at once. What the Owner can text is in the wiki, *Texting RoverByte*.

## The morning brief

Every day at 07:30 Hermes sends a text to its iMessage home chat (BlueBubbles): the day, the meetings since yesterday
with their open action items, what is still open from earlier in the week, and the questions waiting on you in Redmine.
**No model writes it**: `daemons_mcp.py brief` writes the words, and the job delivers them as they are (`--no-agent`), so
nothing of a meeting goes to any model on the way (C-726). Try it with `python3 daemons_mcp.py brief`.

Set it up (once, on roverbyteseer):
```sh
cp daemons_brief.py ~/.hermes/scripts/
hermes cron create "30 7 * * *" --name "DAEMONS morning brief" --script daemons_brief.py --no-agent --deliver bluebubbles
```
`hermes cron list` shows it; `hermes cron pause <id>` stops it.
