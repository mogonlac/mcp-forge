#!/usr/bin/env python3
"""mcp-forge: one-file FastMCP server with runtime tool registration."""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import textwrap
from typing import Any, Callable

import mcp.types
from fastmcp import Context, FastMCP
from fastmcp.tools.base import Tool, ToolResult
from fastmcp.utilities.logging import get_logger

logger = get_logger(__name__)

FORGE_REGISTRY: dict[str, dict[str, Any]] = {}
RESERVED = frozenset({"create_tool", "list_tools", "remove_tool", "update_tool"})
CODE_BLOCKLIST = (
    "os.system",
    "subprocess",
    "shutil.rmtree",
    "__import__('os')",
    "eval(",
    "exec(",
)

mcp = FastMCP(
    "mcp-forge",
    instructions="Meta-tools create_tool, list_tools, remove_tool, and update_tool manage session-scoped dynamic tools.",
)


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
