"""Compact declarative builders for OpenAI function-calling and MCP JSON-RPC tool schemas."""
from __future__ import annotations

from typing import Any


def prop(kind: str, description: str = "", **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"type": kind}
    if description:
        out["description"] = description
    if extra:
        out.update(extra)
    return out


def array_prop(items: dict[str, Any], description: str = "", **extra: Any) -> dict[str, Any]:
    return prop("array", description, items=items, **extra)


def obj_schema(properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": properties or {}}
    if required:
        schema["required"] = list(required)
    return schema


def openai_tool(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": obj_schema(properties, required),
        },
    }


def mcp_tool(
    name: str,
    description: str,
    properties: dict[str, Any] | None = None,
    required: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": obj_schema(properties, required),
    }
