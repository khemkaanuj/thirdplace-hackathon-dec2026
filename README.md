# ThirdPlace

Advice from parents like you, ranked by how closely each advisor matches your values and situation. See [SUBMISSION.md](SUBMISSION.md) for the project summary and [docs/Vision.docx](docs/Vision.docx) for the vision.

---

# ThirdPlace: Cognee + Entire verification

A small test that proves the stack works end to end before we build the real
parenting copilot for the Agentic AI Hackathon 2.0.

## What this proves

1. **Two sources in Cognee.** Two invented notes in `samples/` go into separate
   datasets (`family_profile`, `advice_notes`), so every answer can name its source.
2. **Memory across a fresh start.** `load` and `ask` run as separate processes. The
   answer uses details that exist only in the samples (the baby's name, the
   co-sleeping setup, Mom D's chilled-washcloth tip).
3. **Runtime recall.** `ask` calls `cognee.recall` at run time for each dataset,
   then combines the excerpts into one answer with a `Sources:` line.
4. **Cognee MCP server.** `mcp_check.py` starts `cognee-mcp` over stdio, lists its
   tools and calls `recall` through MCP against the same graph.
5. **Built with Entire.** The commit that adds this is linked to an Entire
   checkpoint; see `entire checkpoint list`.

## Stretch goal: the app explains its own development

The explain excerpt of checkpoint `01M9XK4ZYNV08X5065GH1W4C91` lives in
`data/checkpoint_01M9XK4ZYNV08X5065GH1W4C91.md` and loads into its own dataset:

```bash
.venv/bin/python memory_app.py load-file data/checkpoint_01M9XK4ZYNV08X5065GH1W4C91.md dev_history
# new process:
.venv/bin/python memory_app.py ask "Why did we turn off Cognee's session cache, and which checkpoint shows it?"
```

The answer names the checkpoint ID and cites `dev_history`.

## Setup

```bash
uv venv .venv --python 3.12 && uv pip install --python .venv/bin/python -r requirements.txt
```

Put the provider settings in `.env` (never committed): `LLM_PROVIDER=anthropic`,
`LLM_MODEL`, `LLM_API_KEY`, and local embeddings via `EMBEDDING_PROVIDER=fastembed`.

## Run it

```bash
.venv/bin/python memory_app.py load
# new terminal / new process:
.venv/bin/python memory_app.py ask "What should this family try for teething, given their preferences?"
```

Load another source, such as an Entire checkpoint excerpt, into its own dataset:

```bash
.venv/bin/python memory_app.py load-file data/checkpoint_<id>.md dev_history
```

## Cognee MCP server

```bash
.venv/bin/python mcp_check.py                                   # list tools + recall over MCP
.venv/bin/cognee-mcp --transport stdio                          # for an MCP client such as Claude Code
.venv/bin/cognee-mcp --transport http --host 127.0.0.1 --port 8000
```

Run it from the repo root so it picks up `.env`. Tools: `remember`, `recall`,
`forget`, `code_search`, `search_tools`, `call_tool`.

## Notes

- `memory_app.py` sets `CACHING=false` so answers come from long-term memory, not
  from Cognee's session cache replaying earlier Q&A.
- Only fictional sample data is committed. Raw chat exports stay out of git.
