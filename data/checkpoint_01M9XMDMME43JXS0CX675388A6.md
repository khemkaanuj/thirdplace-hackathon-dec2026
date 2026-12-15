Entire checkpoint 01M9XMDMME43JXS0CX675388A6
Commit: 26cab7e "Route all runtime memory through the Cognee MCP server; add profiler and advisor agents"
Session: Claude Code, 2026-12-15. Inspect with: entire checkpoint explain 01M9XMDMME43JXS0CX675388A6

Decision: make the Cognee MCP server the single owner of ThirdPlace's memory, and have every agent read and write through it, instead of calling the Cognee Python SDK from the app and scripts.

What we tried first: the first working version called the Cognee SDK directly from the CLI and Streamlit app (cognee.recall, cognee.remember). It worked on its own.

What went wrong: while the ingestion job was building the knowledge graph, a recall from another process failed with "Could not set lock on file ... Lock is held by PID ...". Cognee's embedded graph database allows only one process at a time, so the app, the CLI and the MCP server could never all hold it. Running the app next to any other script would break the demo.

What we learned: let one process own the database and make everything else a client. The Cognee MCP server (cognee-mcp, HTTP transport, all tools enabled) exposes remember, recall, improve and forget. It also happens to be a bonus criterion: agents read and write memory through MCP, not only the Python SDK.

What changed in the project:
- mcp_memory.py: a small MCP client (CogneeMCP), one named client per agent (profiler, advisor, planner), with a clear error if the server is not running.
- agents.py: ProfilerAgent learns the parent's profile (child name and stage, values, beliefs, style, location, constraints) from each question, the quiz and thumbs up/down, and stores it in that parent's own dataset parent_<id> (per-parent isolation). AdvisorAgent recalls advice cards from the shared datasets fremont_moms_chat and reddit_new_parents and ranks them by how similar the advisor is to the parent.
- Thumbs up/down are remembered permanently and then improve() runs on the session, so the memory learns from ratings.
- memory.py was cut down to the one-off ingestion step, run with the server stopped.

Earlier decisions (checkpoint 01M9XK4ZYNV08X5065GH1W4C91): recall per dataset then combine; CACHING=false so answers come from long-term memory; attach the session to Entire manually because it started above the repo folder.
