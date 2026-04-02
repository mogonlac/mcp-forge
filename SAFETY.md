# Safety model (mcp-forge + White Circle)

## Threat model

mcp-forge runs **on your machine** with the same trust as any local script. Dynamic tools are compiled with full Python `__builtins__`. This is intentional for the hackathon prototype: the goal is **agent ergonomics**, not a browser sandbox.

## Layers

1. **Local blocklist** — Substrings such as `subprocess`, `os.system`, nested `exec(`, etc. are rejected before compile. This catches casual footguns; it is not a security boundary.

2. **White Circle** ([whitecircle.ai](https://whitecircle.ai)) — When `WHITECIRCLE_API_TOKEN` is set, every `create_tool` and `update_tool` sends the proposed **name**, **description**, and **code** to White Circle’s `/protect/check` API (same contract as the open-source `wcircle` CLI). If the API reports a violation, registration is **refused**. If the API is unreachable, registration is **refused** (fail-closed while configured).

3. **Dry-run** — Meta-tool `whitecircle_preview` runs the same check without registering, so agents can iterate safely.

4. **Status** — `forge_safety_status` returns blocklist + whether White Circle is active (for demos and judges).

## Environment

| Variable | Purpose |
|----------|---------|
| `WHITECIRCLE_API_TOKEN` | Bearer token; enables policy gate + preview |
| `WHITECIRCLE_REGION` | `us` (default) or `eu` |
| `WHITECIRCLE_ENDPOINT` | Optional full API base override |

API version header: `whitecircle-version: 2025-06-15` (aligned with White Circle CLI).

## Pitch line

**“Agents can mint MCP tools at runtime — but definitions are scanned by White Circle before they go live, with audit ids for anything blocked.”**
