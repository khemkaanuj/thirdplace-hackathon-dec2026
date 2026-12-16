# ThirdPlace: advice from parents like you

**Track:** 2, Persistent Personal Agent. **Decision checkpoint:** `01M9XMDMME43JXS0CX675388A6` (run `entire checkpoint explain 01M9XMDMME43JXS0CX675388A6`).

**Submitted snapshot:** git tag [`submission-v1`](https://github.com/khemkaanuj/thirdplace-hackathon-dec2026/tree/submission-v1).

## The problem
Parents of children under 10 get advice from ChatGPT, YouTube, friends and group chats, but most of it doesn't fit them: advisors differ in values, beliefs, parenting style, location and constraints. ThirdPlace finds advice from parents who are similar to you and ranks answers by that similarity, with a "why this fits you" note. The full vision is in [docs/Vision.docx](docs/Vision.docx).

## How it works
1. **Advice cards.** `cards.py` turns two sources, a Fremont moms' WhatsApp group and a Reddit new-parent forum, into 172 short paraphrased cards (advisor pseudonym, topic, question, advice, plus inferred values, beliefs, style, location, child age, constraints). Only the cards are in this repo; raw text stays local.
2. **Cognee datasets.** `memory.py ingest` loads the cards into `fremont_moms_chat` and `reddit_new_parents`, grounded in our parenting ontology (`ontology/parenting.owl`: Parent, Advisor, Child, Advice, Topic, Value, Belief, ParentingStyle, Location, Constraint, AgeStage). Each parent gets their own dataset `parent_<id>`, and the Entire checkpoint notes live in `build_history`.
3. **Runtime memory over MCP.** The Cognee MCP server owns the memory. Four agents (`agents.py`) are MCP clients: **Profiler** learns the parent (child name and stage, values, ...) from their questions, quiz and ratings; **Advisor** recalls cards (`recall` with CHUNKS and graph context), then ranks them by relevance and advisor similarity; **Planner** turns chosen advice into a saved plan, a calendar check-in and a partner message; **Builder** answers questions about how the app was built.
4. **Fresh start.** Restart the app and the parent's profile, plan and ratings come back from Cognee; the transcript is restored per parent.

## Mandatory requirements
| # | Requirement | Where |
|---|---|---|
| 1 | Two sources in Cognee | Two card datasets, plus parent and build datasets |
| 2 | Runtime recall | Every question calls Cognee `recall` over MCP |
| 3 | Memory across a fresh start | Profile, plans and ratings rebuilt from `parent_<id>` after restart |
| 4 | Built with Entire, decision checkpoint | Every commit has a checkpoint; decision `01M9XMDMME43JXS0CX675388A6` |
| 5 | Load-bearing | Without Cognee there are no advice cards and no profile |

## Bonus criteria
- **Explains its own development:** the "How was ThirdPlace built?" page answers from checkpoint excerpts in `build_history`.
- **Memory that learns:** 👍/👎 are stored permanently, then `improve` runs; liked advisors rank higher next time.
- **Cognee MCP server:** all reads and writes go through it (`mcp_memory.py`).
- **Ontology grounding:** `cognify(ontology_file_path=...)`.
- **Multi-agent shared memory:** Profiler, Advisor, Planner and Builder share one graph, with a dataset per parent for isolation.
- **Agent actions:** "Make this my plan" saves a plan to memory and produces a calendar file and a message for a partner.
- **Visible memory:** each answer has a "Memory behind this answer" graph of you, the advisors and the Cognee triplets walked.
- **Entire Trails and review agents:** [Trail 1](https://entire.com/gh/khemkaanuj/-/trails/1) on `review/thirdplace-app`. The code-review agent raised 8 findings; we fixed and resolved 5 (including a hazardous bleach-and-vinegar card that could reach answers, now held back by a safety review), and dismissed 1 with a reason. The security-review agent is not included in Entire's free plan.
- **Snyk:** Snyk Code is enabled and the earlier path-traversal finding was fixed.

## Decision story (checkpoint `01M9XMDMME43JXS0CX675388A6`)
Tried: calling the Cognee SDK directly from the app and CLI. Learned: Cognee's embedded graph database allows one process, so a recall during ingestion failed with a file-lock error. Changed: the Cognee MCP server became the single owner of memory and every agent became an MCP client. Earlier decisions are in `01M9XK4ZYNV08X5065GH1W4C91`.

## Restart the demo (two commands)
If the app says "Memory is unavailable", run these from the repo folder. Already set up, so nothing else is needed.

1. Cognee MCP server:
```bash
nohup env COGNEE_MCP_TOOL_MODE=all .venv/bin/cognee-mcp --transport http --host 127.0.0.1 --port 8000 > .logs/mcp.log 2>&1 &
```
2. Streamlit (skip if http://localhost:8501 already loads):
```bash
nohup .venv/bin/streamlit run app.py --server.headless true --server.port 8501 > .logs/streamlit.log 2>&1 &
```

## Run it (first time)
```bash
uv venv .venv --python 3.12 && uv pip install --python .venv/bin/python -r requirements.txt   # .env holds the LLM key, never committed
.venv/bin/python memory.py ingest                                       # once: loads cards/advice_cards.jsonl into Cognee (stop the MCP server first)
.venv/bin/python agents.py load-checkpoint data/checkpoint_01M9XMDMME43JXS0CX675388A6.md   # once: build history for the self-explaining panel
.venv/bin/cognee-mcp --transport http --host 127.0.0.1 --port 8000   # terminal 1, owns memory
.venv/bin/streamlit run app.py                                          # terminal 2, http://localhost:8501
```
Parent IDs separate memory but are not logins; this demo has no authentication.
Demo: ask "My 6 month old wakes at night and we co-sleep, what helped other parents?", rate an answer, restart both processes, reopen with the same parent ID.
