"""Offline tests for mcp-forge (no White Circle network calls)."""

from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def clear_wc_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WHITECIRCLE_API_TOKEN", raising=False)
    monkeypatch.delenv("WHITECIRCLE_ENDPOINT", raising=False)


def test_blocklist_rejects_subprocess() -> None:
    import server as s

    assert s._validate_code("import subprocess") is not None
    assert s._validate_code("x = 1 + 2") is None


def test_reserved_names() -> None:
    import server as s

    assert s._validate_tool_name("create_tool") is not None
    assert s._validate_tool_name("my_tool") is None


def test_normalize_schema_requires_type() -> None:
    import server as s

    schema, err = s._normalize_input_schema({"x": {"description": "nope"}})
    assert schema is None and err and "type" in err


def test_whitecircle_base_url_default_us() -> None:
    import server as s

    assert "us.whitecircle.ai" in s._whitecircle_base_url()


def test_whitecircle_policy_ids_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    import server as s

    monkeypatch.delenv("WHITECIRCLE_POLICIES", raising=False)
    assert s._whitecircle_policy_ids() is None

    monkeypatch.setenv("WHITECIRCLE_POLICIES", " prompt-injection , hacking ")
    assert s._whitecircle_policy_ids() == ["prompt-injection", "hacking"]


def test_enforce_whitecircle_skips_without_token() -> None:
    import server as s

    assert os.environ.get("WHITECIRCLE_API_TOKEN") is None

    async def _run() -> None:
        assert await s._enforce_whitecircle("t", "d", "return 1") is None

    import asyncio

    asyncio.run(_run())
