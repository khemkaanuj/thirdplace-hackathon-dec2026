"""Thin client for the Cognee MCP server, which is the single owner of ThirdPlace's memory.

Cognee's embedded graph database takes a file lock, so only one process can hold
it. Instead of every agent opening the database through the Python SDK, the
Cognee MCP server holds it and each agent reads and writes memory over MCP
under its own client name.

Start the server first (from the repo root, so it picks up .env):
    .venv/bin/cognee-mcp --transport http --host 127.0.0.1 --port 8000
"""

import os
import re

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import Implementation

MCP_URL = os.getenv("THIRDPLACE_MCP_URL", "http://127.0.0.1:8000/mcp")
_DATASET = re.compile(r"^[A-Za-z0-9_-]{1,64}(,[A-Za-z0-9_-]{1,64}){0,9}$")  # one name or a comma list


class MemoryUnavailable(RuntimeError):
    """The Cognee MCP server could not be reached or returned an error."""


class CogneeMCP:
    """One agent's connection to shared memory. `agent` names the MCP client, so
    the server's logs show which agent read or wrote what."""

    def __init__(self, agent: str):
        self.agent = agent

    async def _call(self, tool: str, args: dict) -> str:
        for key in ("dataset_name", "datasets", "dataset"):
            if args.get(key) is not None and not _DATASET.match(str(args[key])):
                raise ValueError(f"bad dataset name: {args[key]!r}")
        try:
            async with streamablehttp_client(MCP_URL) as (read, write, _):
                async with ClientSession(
                    read, write, client_info=Implementation(name=f"thirdplace-{self.agent}", version="0.1")
                ) as session:
                    await session.initialize()
                    result = await session.call_tool(tool, {k: v for k, v in args.items() if v is not None})
        except Exception as exc:  # connection refused, timeouts, protocol errors
            raise MemoryUnavailable(
                f"Cognee MCP server not reachable at {MCP_URL} ({type(exc).__name__}). "
                "Start it with: .venv/bin/cognee-mcp --transport http --port 8000"
            ) from exc
        text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
        if result.isError or text.startswith("Error:"):
            raise MemoryUnavailable(f"{tool} failed: {text[:300]}")
        return text

    async def remember(self, data: str, dataset_name: str | None = None, session_id: str | None = None,
                       background: bool = False, node_set: list[str] | None = None) -> str:
        return await self._call("remember", {"data": data, "dataset_name": dataset_name, "session_id": session_id,
                                             "background": background, "node_set": node_set})

    async def recall(self, query: str, datasets: str | None = None, search_type: str | None = None,
                     top_k: int | None = None, only_context: bool = False, session_id: str | None = None) -> str:
        return await self._call("recall", {"query": query, "datasets": datasets, "search_type": search_type,
                                           "top_k": top_k, "only_context": only_context, "session_id": session_id})

    async def improve(self, dataset_name: str, session_ids: str | None = None) -> str:
        return await self._call("improve", {"dataset_name": dataset_name, "session_ids": session_ids})

    async def forget(self, dataset: str) -> str:
        return await self._call("forget", {"dataset": dataset})
