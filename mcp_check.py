"""Check that the local Cognee MCP server is up and serves the same memory.

Starts `cognee-mcp` over stdio (same venv and .env as memory_app.py), lists its
tools, then calls the `recall` tool. Usage: python mcp_check.py ["question"]
"""

import asyncio
import os
import pathlib
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = pathlib.Path(sys.executable).with_name("cognee-mcp")
QUESTION = "What teething tip does Mom D give for 6 to 9 month olds?"


async def main(question: str) -> None:
    params = StdioServerParameters(
        command=str(SERVER),
        args=["--transport", "stdio"],
        cwd=str(pathlib.Path.cwd()),
        env={**os.environ, "CACHING": "false"},  # long-term memory only, as in memory_app.py
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = sorted(t.name for t in (await session.list_tools()).tools)
            print("MCP tools:", ", ".join(tools))
            missing = {"remember", "recall"} - set(tools)
            if missing:
                sys.exit(f"Missing expected tools: {missing}")
            result = await session.call_tool("recall", {"query": question})
            text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
            print(f"\nrecall via MCP -> {question}\n{text.strip() or '(empty)'}")


if __name__ == "__main__":
    asyncio.run(main(" ".join(sys.argv[1:]) or QUESTION))
