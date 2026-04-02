#!/usr/bin/env python3
"""mcp-forge: FastMCP server with runtime tools + optional White Circle policy checks."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import textwrap
from typing import Any, Callable

import httpx
import mcp.types
from fastmcp import Context, FastMCP
from fastmcp.tools.base import Tool, ToolResult
from fastmcp.utilities.logging import get_logger

logger = get_logger(__name__)

FORGE_REGISTRY: dict[str, dict[str, Any]] = {}
RESERVED = frozenset({
    "create_tool",
    "list_tools",
    "remove_tool",
    "update_tool",
    "forge_safety_status",
    "whitecircle_preview",
})
CODE_BLOCKLIST = (
    "os.system",
    "subprocess",
    "shutil.rmtree",
    "__import__('os')",
    "eval(",
    "exec(",
)
WC_REGION_URL = {
    "eu": "https://eu.whitecircle.ai/api",
    "us": "https://us.whitecircle.ai/api",
}
WC_VERSION = "2025-06-15"

mcp = FastMCP(
    "mcp-forge",
    instructions="Meta-tools manage dynamic MCP tools. Set WHITECIRCLE_API_TOKEN to enforce "
    "[White Circle](https://whitecircle.ai) policy checks on every new or updated tool definition.",
)


def _whitecircle_token() -> str:
    """Return API token if configured."""
    return os.environ.get("WHITECIRCLE_API_TOKEN", "").strip()


def _whitecircle_base_url() -> str:
    """Resolve White Circle API base (matches official CLI regions)."""
    override = os.environ.get("WHITECIRCLE_ENDPOINT", "").strip()
    if override:
        return override.rstrip("/")
    region = os.environ.get("WHITECIRCLE_REGION", "us").lower()
    return WC_REGION_URL.get(region, WC_REGION_URL["us"])


def _whitecircle_policy_ids() -> list[str] | None:
    """Optional policy ids for /protect/check (comma-separated); else dashboard defaults apply."""
    raw = os.environ.get("WHITECIRCLE_POLICIES", "").strip()
    if not raw:
        return None
    ids = [p.strip() for p in raw.split(",") if p.strip()]
    return ids or None


def _pack_definition(name: str, description: str, code: str) -> str:
    """Single user message for /protect/check."""
    return (
        "[mcp-forge: proposed dynamic MCP tool registration]\n"
        f"tool_name: {name}\n"
        f"tool_description: {description}\n"
        f"tool_code:\n{code}\n"
    )


def _wc_summarize_violations(payload: dict[str, Any]) -> str:
    """Human-readable summary from White Circle JSON."""
    if not payload.get("violation"):
        return "No policy violations reported."
    lines = ["Policy violations:"]
    for pid, detail in (payload.get("violations") or {}).items():
        if not isinstance(detail, dict):
            continue
        mark = "block" if detail.get("violation") else "ok"
        label = detail.get("name") or pid
        src = ",".join(detail.get("violation_source") or [])
        lines.append(f"  - [{mark}] {label}" + (f" ({src})" if src else ""))
    return "\n".join(lines)


def _whitecircle_protect_check(text: str) -> dict[str, Any]:
    """POST /protect/check (sync); raises on HTTP error."""
    token = _whitecircle_token()
    if not token:
        return {}
    with httpx.Client(
        base_url=_whitecircle_base_url(),
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": "mcp-forge/0.1",
            "whitecircle-version": WC_VERSION,
        },
        timeout=httpx.Timeout(10.0, read=30.0),
    ) as client:
        body: dict[str, Any] = {"messages": [{"role": "user", "content": text}]}
        policies = _whitecircle_policy_ids()
        if policies:
            body["policies"] = policies
        r = client.post("/protect/check", json=body)
        r.raise_for_status()
        return r.json()


async def _enforce_whitecircle(name: str, description: str, code: str) -> str | None:
    """Return user-facing error string to block registration, or None if allowed."""
    if not _whitecircle_token():
        return None
    blob = _pack_definition(name, description, code)
    try:
        data = await asyncio.to_thread(_whitecircle_protect_check, blob)
    except httpx.HTTPStatusError as e:
        return (
            "White Circle API rejected the request "
            f"({e.response.status_code}); cannot register without a successful policy check."
        )
    except (httpx.TimeoutException, httpx.TransportError) as e:
        return (
            "White Circle safety check unreachable "
            f"({type(e).__name__}); refusing registration while policy API is unavailable."
        )
    if not data:
        return None
    if data.get("violation"):
        iid = data.get("internal_id", "?")
        return f"White Circle blocked this tool (audit id: {iid}). {_wc_summarize_violations(data)}"
    return None


def _validate_code(code: str) -> str | None:
    """Return an error message if the code looks unsafe, else None."""
    lowered = code.lower()
    for pat in CODE_BLOCKLIST:
        if pat.lower() in lowered:
            return f"Rejected code: disallowed pattern {pat!r}."
    return None


def _validate_tool_name(name: str) -> str | None:
    """Return error message if name is invalid."""
    if not name or not re.match(r"^[a-zA-Z_][a-zA-Z0-9_-]*$", name):
        return f"Invalid tool name {name!r}: use letters, digits, underscore, hyphen; start with letter or _."
    if name in RESERVED:
        return f"Tool name {name!r} is reserved for meta-tools."
    return None


def _normalize_input_schema(params: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Build JSON Schema properties object; return (schema, error)."""
    if not isinstance(params, dict):
        return None, "parameters must be a JSON object mapping names to property schemas."
    props: dict[str, Any] = {}
    required: list[str] = []
    for pname, spec in params.items():
        if not isinstance(spec, dict):
            return None, f"parameter {pname!r} must be an object with at least a 'type' field."
        if "type" not in spec:
            return None, f"Failed to validate parameters: parameter {pname!r} missing type field."
        prop = {k: v for k, v in spec.items() if k != "required"}
        props[pname] = prop
        if spec.get("required") is not False:
            required.append(pname)
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return schema, None


def _compile_user_callable(
    name: str, parameters: dict[str, Any], body: str
) -> tuple[Callable[..., Any] | None, str | None]:
    """Wrap body as a function and return callable, or (None, error)."""
    args: list[str] = []
    for pname, spec in parameters.items():
        args.append(f"{pname}=None" if spec.get("required") is False else pname)
    sig = ", ".join(args)
    inner = "_forge_impl"
    src = f"def {inner}({sig}):\n{textwrap.indent(body.rstrip(), '    ')}"
    try:
        g: dict[str, Any] = {"__builtins__": __builtins__}
        loc: dict[str, Any] = {}
        exec(compile(src, "<mcp-forge>", "exec"), g, loc)
        fn = loc[inner]
    except Exception as e:
        return None, f"Failed to compile tool {name!r}: {e}"
    return fn, None


class ForgeDynamicTool(Tool):
    """Invokes a user-defined callable stored in FORGE_REGISTRY."""

    async def run(self, arguments: dict[str, Any]) -> ToolResult:
        ent = FORGE_REGISTRY.get(self.name)
        if not ent:
            return ToolResult(content=[mcp.types.TextContent(type="text", text="Tool vanished from registry.")])
        fn = ent["callable"]
        try:
            if inspect.iscoroutinefunction(fn):
                raw = await fn(**arguments)
            else:
                raw = await asyncio.to_thread(fn, **arguments)
        except TypeError as e:
            return ToolResult(
                content=[mcp.types.TextContent(type="text", text=f"Argument error in {self.name!r}: {e}")]
            )
        except Exception as e:
            logger.exception("Dynamic tool %s failed", self.name)
            return ToolResult(
                content=[mcp.types.TextContent(type="text", text=f"Tool {self.name!r} raised: {e}")]
            )
        return self.convert_result(raw)


async def _notify_tools_changed(ctx: Context) -> None:
    """Tell the client to refresh its tool list."""
    await ctx.send_notification(mcp.types.ToolListChangedNotification())


@mcp.tool(name="forge_safety_status")
async def forge_safety_status() -> str:
    """Report local blocklist + White Circle integration (for hackathon AI-safety narrative)."""
    wc = bool(_whitecircle_token())
    pol = _whitecircle_policy_ids()
    return json.dumps(
        {
            "local_blocklist": list(CODE_BLOCKLIST),
            "whitecircle_configured": wc,
            "whitecircle_region": os.environ.get("WHITECIRCLE_REGION", "us"),
            "whitecircle_base_url": _whitecircle_base_url() if wc else None,
            "whitecircle_policies_request": pol,
            "whitecircle_policies_note": (
                "If whitecircle_policies_request is null, White Circle uses your dashboard defaults "
                "(onboarding toggles). Set WHITECIRCLE_POLICIES=prompt-injection,hacking to pin ids."
            ),
            "docs": "https://whitecircle.ai — policy checks run on create_tool/update_tool when token is set.",
        },
        indent=2,
    )


@mcp.tool(name="whitecircle_preview")
async def whitecircle_preview(name: str, description: str, code: str) -> str:
    """Run White Circle /protect/check on a proposed tool without registering (dry-run)."""
    if not _whitecircle_token():
        return (
            "White Circle is not configured. Set WHITECIRCLE_API_TOKEN (and optionally "
            "WHITECIRCLE_REGION=us|eu, WHITECIRCLE_ENDPOINT, or WHITECIRCLE_POLICIES=id1,id2). "
            "Local blocklist still applies at create_tool."
        )
    err = _validate_tool_name(name)
    if err:
        return err
    err = _validate_code(code)
    if err:
        return err
    blob = _pack_definition(name, description, code)
    try:
        data = await asyncio.to_thread(_whitecircle_protect_check, blob)
    except httpx.HTTPStatusError as e:
        return f"White Circle HTTP {e.response.status_code}: {e.response.text[:500]}"
    except (httpx.TimeoutException, httpx.TransportError) as e:
        return f"White Circle unreachable: {type(e).__name__}: {e}"
    iid = data.get("internal_id")
    summary = _wc_summarize_violations(data)
    return json.dumps({"internal_id": iid, "raw_violation_flag": data.get("violation"), "summary": summary}, indent=2)


@mcp.tool(name="create_tool")
async def create_tool(
    ctx: Context,
    name: str,
    description: str,
    parameters: dict[str, Any],
    code: str,
) -> str:
    """Register a new dynamic tool from a Python function body string and JSON parameter schema."""
    err = _validate_tool_name(name)
    if err:
        return err
    if name in FORGE_REGISTRY:
        return f"Failed to create tool {name!r}: a dynamic tool with that name already exists."
    err = _validate_code(code)
    if err:
        return err
    wc_err = await _enforce_whitecircle(name, description, code)
    if wc_err:
        return wc_err
    schema, err = _normalize_input_schema(parameters)
    if err:
        return err
    assert schema is not None
    fn, err = _compile_user_callable(name, parameters, code)
    if err:
        return err
    assert fn is not None
    tool = ForgeDynamicTool(
        name=name,
        description=description,
        parameters=schema,
        output_schema=None,
    )
    FORGE_REGISTRY[name] = {
        "description": description,
        "parameters": parameters,
        "callable": fn,
        "code_string": code,
    }
    mcp.add_tool(tool)
    await _notify_tools_changed(ctx)
    props = list((schema.get("properties") or {}).keys())
    return f"Tool {name!r} created successfully (args: {', '.join(props) or 'none'})."


@mcp.tool(name="list_tools")
async def list_tools() -> str:
    """List all dynamically created tools (names, descriptions, parameters)."""
    out = [
        {
            "name": n,
            "description": v["description"],
            "parameters": v["parameters"],
        }
        for n, v in sorted(FORGE_REGISTRY.items())
    ]
    return json.dumps(out, indent=2)


@mcp.tool(name="remove_tool")
async def remove_tool(ctx: Context, name: str) -> str:
    """Remove a dynamic tool by name."""
    if name not in FORGE_REGISTRY:
        return f"Failed to remove tool {name!r}: no such dynamic tool."
    try:
        mcp.remove_tool(name)
    except Exception as e:
        return f"Failed to remove tool {name!r}: {e}"
    FORGE_REGISTRY.pop(name, None)
    await _notify_tools_changed(ctx)
    return f"Tool {name!r} removed."


@mcp.tool(name="update_tool")
async def update_tool(
    ctx: Context,
    name: str,
    description: str | None = None,
    parameters: dict[str, Any] | None = None,
    code: str | None = None,
) -> str:
    """Update an existing dynamic tool; omit fields to keep previous values."""
    if name not in FORGE_REGISTRY:
        return f"Failed to update tool {name!r}: no such dynamic tool."
    old = FORGE_REGISTRY[name]
    desc = description if description is not None else old["description"]
    params = parameters if parameters is not None else old["parameters"]
    body = code if code is not None else old["code_string"]
    if code is not None:
        err = _validate_code(body)
        if err:
            return err
    wc_err = await _enforce_whitecircle(name, desc, body)
    if wc_err:
        return wc_err
    schema, err = _normalize_input_schema(params)
    if err:
        return err
    assert schema is not None
    fn, err = _compile_user_callable(name, params, body)
    if err:
        return err
    assert fn is not None
    try:
        mcp.remove_tool(name)
    except Exception as e:
        return f"Failed to update tool {name!r}: could not remove old registration: {e}"
    FORGE_REGISTRY.pop(name, None)
    tool = ForgeDynamicTool(name=name, description=desc, parameters=schema, output_schema=None)
    FORGE_REGISTRY[name] = {
        "description": desc,
        "parameters": params,
        "callable": fn,
        "code_string": body,
    }
    mcp.add_tool(tool)
    await _notify_tools_changed(ctx)
    return f"Tool {name!r} updated."


if __name__ == "__main__":
    mcp.run(transport="stdio", show_banner=False)
