"""Tests for the FastMCP wrapper layer in mcp_server.app.

The per-handler tests (test_tools.py, test_update_brief_status.py) call
the pure handlers directly. This module exercises the ``@mcp.tool`` /
``@mcp.resource`` registrations themselves so a typo in a
``ToolAnnotations`` field name (silently dropped by pydantic's default
``extra='ignore'``) can't ship undetected.
"""

from mcp_server import app


def _tool(name: str):
    return app.mcp._tool_manager._tools[name]  # noqa: SLF001 — registry access


def test_search_knowledge_registered_as_read_only():
    tool = _tool("search_knowledge")
    ann = tool.annotations
    assert ann is not None
    assert ann.readOnlyHint is True
    assert ann.openWorldHint is False


def test_update_brief_status_registered_with_write_annotations():
    tool = _tool("update_brief_status")
    ann = tool.annotations
    assert ann is not None
    assert ann.readOnlyHint is False
    assert ann.destructiveHint is False
    assert ann.idempotentHint is False
    assert ann.openWorldHint is False


def test_update_brief_status_input_schema_enumerates_status_values():
    """status: Literal['drafted','done','dropped'] must emit a JSON-schema
    enum so the LLM doesn't guess invalid values at generation time."""
    tool = _tool("update_brief_status")
    schema = tool.parameters
    status_prop = schema["properties"]["status"]
    assert status_prop.get("enum") == ["drafted", "done", "dropped"]
