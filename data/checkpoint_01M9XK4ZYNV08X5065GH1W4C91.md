Entire checkpoint 01M9XK4ZYNV08X5065GH1W4C91
Commit: 463a8c9 "Add Cognee memory test: two sample sources, fresh-process recall, MCP check"
Session: Claude Code, 2026-12-15. Inspect with: entire checkpoint explain 01M9XK4ZYNV08X5065GH1W4C91

Intent: a small verification task proving Cognee memory and Entire tracking work, while meeting the hackathon's bonus criteria.

Decisions recorded in this checkpoint:
1. Recall per dataset, then combine. A single cognee.recall over both datasets returned one separate answer per dataset, and each said the other half was missing. We switched to recalling context from each dataset with only_context=True and asking the LLM once over the labelled excerpts, so the answer combines both sources and ends with a Sources line.
2. Turn off Cognee's session cache (CACHING=false). With it on, recall context included "Previous conversation" Q&A from earlier runs, so answers could come from old answers instead of the stored notes. Long-term memory only keeps the restart test honest.
3. Attach the session to Entire manually. The Claude Code session started one folder above the repo, so Entire's hooks never fired and no session was tracked. We used `entire session attach` (with Anuj's OK) to turn the transcript into this checkpoint, and noted that future sessions should start inside the repo folder.
4. Verify the Cognee MCP server with a real client. mcp_check.py starts cognee-mcp over stdio, lists its tools (remember, recall, forget, code_search, search_tools, call_tool) and calls recall against the same graph.
