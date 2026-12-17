# daemons-hermes

Hermes, the house's texting agent: our plugins and MCP server for Nous Research's
[Hermes Agent](https://github.com/NousResearch/hermes-agent). Its lane is `hub`; its tickets are the companion's `C-` ids.

- **Public: nothing personal, no key.** People in tests are example.com and 555 numbers only. Whoever texts, their
  contacts, the memory and every key live in `~/.hermes` on the machine that runs it, never here.
- **An edit here does not change the live agent.** `plugin/install.sh` copies the plugins into `~/.hermes/plugins/`; the
  gateway restarts after. `daemons_mcp.py` is run from this checkout, so it changes the next time Hermes starts it.
- **The gate fails closed**: when the hub cannot answer, nobody but the Owner gets in. Keep it so.
- D-MAIL (daemons-eudaimonia `fields/src/dmail/postman.py`) loads the installed `daemons_levels/mail.py`: keep its
  functions' names, or change both.
- The hub's routes are daemons-companion's `server/src/damagotchi/hermesbook.ts`. A change to both: deploy the hub first.
- The plans in `docs/superpowers/` are history: the paths in them are the companion's old ones.
- Tests: `python3 -m pytest -q -W error`.
