"""Standard stdio MCP server for Skydive Browser (works with Claude Desktop, Cursor, Codex, etc.)."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict

from skydive.engine import SkydiveEngine, verify_model_switch


async def run_mcp_stdio() -> None:
    from mcp.server import Server
    from mcp.server.stdio import stdio_server
    from mcp.types import TextContent, Tool

    server = Server("skydive-browser")

    @server.list_tools()
    async def list_tools():
        return [
            Tool(
                name="skydive_observe",
                description="Observe a web page (controls, bounding boxes, visible text) via Playwright or Chrome extension.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "driver": {"type": "string", "enum": ["server", "chrome"]},
                    },
                },
            ),
            Tool(
                name="skydive_run",
                description="Run a Decision-2 click-verified browser task with a switchable execution model (default glm-5.3-flash).",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "url": {"type": "string"},
                        "model": {"type": "string"},
                        "driver": {"type": "string", "enum": ["server", "chrome"]},
                        "mode": {"type": "string", "enum": ["safety", "autonomous"]},
                        "max_steps": {"type": "integer"},
                    },
                    "required": ["task"],
                },
            ),
            Tool(
                name="skydive_verify_model_switch",
                description="Prove model switching by running the same task with two different execution models and live Decision 2.",
                inputSchema={
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "url": {"type": "string"},
                        "model_a": {"type": "string"},
                        "model_b": {"type": "string"},
                    },
                    "required": ["task", "url"],
                },
            ),
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: Dict[str, Any]):
        args = arguments or {}
        if name == "skydive_verify_model_switch":
            res = await asyncio.to_thread(
                verify_model_switch,
                args["task"],
                args["url"],
                model_a=args.get("model_a") or "glm-5.3-flash",
                model_b=args.get("model_b") or "glm-5.4",
            )
            return [TextContent(type="text", text=json.dumps(res, default=str))]

        def _sync():
            eng = SkydiveEngine(
                execution_model=args.get("model") or "glm-5.3-flash",
                driver_type=args.get("driver") or "server",
                mode=args.get("mode") or "autonomous",
            )
            try:
                if name == "skydive_observe":
                    if args.get("url"):
                        eng.driver.navigate(args["url"])
                    f = eng.observe()
                    return {"url": f.url, "title": f.title, "controls": [c.to_dict() for c in f.controls[:60]]}
                return eng.run(task=args["task"], start_url=args.get("url") or None, max_steps=int(args.get("max_steps") or 12))
            finally:
                eng.close()

        res = await asyncio.to_thread(_sync)
        return [TextContent(type="text", text=json.dumps(res, default=str))]

    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())
