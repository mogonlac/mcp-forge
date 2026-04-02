# mcp-forge

An MCP server that lets Cursor's agent create its own tools at runtime.

## 30-second setup

1. **Python 3.11+** and a virtualenv:

   ```bash
   python -m venv .venv
   .venv\Scripts\activate   # Windows
   # source .venv/bin/activate   # macOS/Linux
   pip install -e .
   ```

2. **Cursor** — add to `.cursor/mcp.json` (use the absolute path to `server.py` on your machine):

   ```json
   {
     "mcpServers": {
       "mcp-forge": {
         "command": "python",
         "args": ["C:/path/to/mcp-forge/server.py"]
       }
     }
   }
   ```

3. Restart MCP / Cursor if needed, then use the meta-tools: `create_tool`, `list_tools`, `remove_tool`, `update_tool`.

### White Circle (AI safety side quest)

Get an API token from [whitecircle.ai](https://whitecircle.ai), then expose it to the MCP process (host env or wrapper script):

| Env | Meaning |
|-----|---------|
| `WHITECIRCLE_API_TOKEN` | Enables policy checks on **every** `create_tool` / `update_tool` |
| `WHITECIRCLE_REGION` | `us` (default) or `eu` |
| `WHITECIRCLE_POLICIES` | Optional: `prompt-injection,hacking` etc., to match your **Policies** onboarding toggles; omit to use account defaults |

Use **`whitecircle_preview`** to dry-run a definition, **`forge_safety_status`** to show what is enabled. See [SAFETY.md](SAFETY.md) for the full model.

## Flow (GIF / screenshot)

_Add a short screen recording or GIF here that shows:_

1. A natural-language ask in Cursor (“create a tool that …”).
2. The agent calling `create_tool` with `name`, `description`, `parameters`, and `code`.
3. The same turn (or the next) calling the new tool with no server restart.

Until you capture that, follow the scripted walkthrough in [`examples/demo.md`](examples/demo.md).

## Example tools the agent might create

| Idea | What it does |
|------|----------------|
| **API fetcher** | HTTP GET to JSON APIs (e.g. JSONPlaceholder) using `urllib` in the tool body. |
| **Data parser** | Take raw text or CSV-ish input and return structured JSON via the stdlib. |
| **Code formatter / linter helper** | Wrap `textwrap`, `json`, or `ast` to normalize snippets you paste in. |

These illustrate “agent runtime tools”: the model discovers a gap, defines a tool, and uses it immediately in one session.

## Hackathon fit — “Agent Runtime Tools”

mcp-forge treats tools as **first-class runtime objects**: the agent extends its own capability surface through `create_tool` / `update_tool`, with the host notified via `notifications/tools/list_changed` so Cursor refreshes the tool list without config edits or process restarts. Everything is **in-memory** by design; persistence can be added later as optional meta-tools.

## Safety note

Dynamic code runs with normal Python `__builtins__` after a small string blocklist (e.g. no `subprocess`, nested `exec`, etc.). This matches **local dev** trust: same machine as your terminal. Do not expose this server untrusted input on a network.

## Meta-tools

- **`create_tool`** — Register a tool from a JSON parameter map and a **function body** (statements + `return`).
- **`list_tools`** — List dynamic tools (name, description, parameters).
- **`remove_tool`** — Unregister a dynamic tool.
- **`update_tool`** — Patch description, parameters, and/or code in place.
- **`forge_safety_status`** — Show local blocklist + whether White Circle is configured.
- **`whitecircle_preview`** — Dry-run [White Circle](https://whitecircle.ai) policy check on a proposed tool.

Reserved names include all meta-tools above; they cannot be used for dynamic tools.

## Definition of done (checklist)

- [x] `python server.py` runs over stdio for MCP.
- [x] `create_tool` registers tools; client can refresh after `tools/list_changed`.
- [x] `list_tools` lists dynamic tools.
- [x] `remove_tool` unregisters and notifies.
- [x] `update_tool` replaces registration in place.
- [x] Clear error strings for bad code, duplicates, and invalid parameters.
- [x] README + `examples/demo.md`.
- [x] Optional White Circle policy gate + `pytest` coverage for core validation.

Run tests: `pip install -e ".[dev]" && pytest tests/`
