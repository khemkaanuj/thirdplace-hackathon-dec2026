"""ThirdPlace: advice from parents like you.

Start the Cognee MCP server first (it owns the memory), then the app:
    .venv/bin/cognee-mcp --transport http --host 127.0.0.1 --port 8000
    .venv/bin/streamlit run app.py
"""

import asyncio
import json
import pathlib
import threading
import time
import uuid

import streamlit as st

import ui

from agents import AdvisorAgent, BuilderAgent, ParentProfile, PlanAgent, ProfilerAgent, parent_dataset
from mcp_memory import MemoryUnavailable


@st.cache_resource
def _loop() -> asyncio.AbstractEventLoop:
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    return loop


@st.cache_resource
def _agents() -> tuple[ProfilerAgent, AdvisorAgent, PlanAgent, BuilderAgent]:
    return ProfilerAgent(), AdvisorAgent(), PlanAgent(), BuilderAgent()


def run(coro, timeout: float = 240):
    try:
        return asyncio.run_coroutine_threadsafe(coro, _loop()).result(timeout)
    except MemoryUnavailable as exc:
        st.error(f"Memory is unavailable: {exc}")
        st.stop()


profiler, advisor, planner, builder = _agents()
HISTORY_DIR = pathlib.Path(__file__).resolve().parent / ".history"  # local transcript per parent, gitignored


def load_history(pid: str) -> list:
    path = HISTORY_DIR / f"{pid}.jsonl"  # pid already validated by parent_dataset()
    if not path.exists():
        return []
    turns = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            t = json.loads(line)
            turns.append((t["q"], t["result"], ParentProfile(**t["learned"]), t.get("standalone", t["q"]), True))
        except (ValueError, KeyError, TypeError):
            continue
    return turns


def save_turn(pid: str, q: str, result: dict, learned: ParentProfile, standalone: str) -> None:
    HISTORY_DIR.mkdir(exist_ok=True)
    with (HISTORY_DIR / f"{pid}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"q": q, "standalone": standalone, "result": result, "learned": learned.model_dump()}, default=list) + "\n")
st.set_page_config(page_title="ThirdPlace", page_icon="🌱", layout="wide")
ui.header()

def prefill_plan(plan: str) -> None:
    st.query_params.clear()
    st.session_state.ask_box = f"Update on my plan: {plan.rstrip('. ')}. Here's how it's going: "


# ---------------------------------------------------------------- who is asking
with st.sidebar:
    parent_id = st.text_input("Your parent ID", value="anuj", help="Your memory is kept separately under this ID.").strip().lower()
    try:
        parent_dataset(parent_id)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()

    if st.session_state.get("parent_id") != parent_id:
        with st.spinner("Recalling what I know about you from memory..."):
            st.session_state.profile = run(profiler.load_profile(parent_id))
        st.session_state.parent_id = parent_id
        st.session_state.session_id = f"{parent_id}-{uuid.uuid4().hex[:8]}"
        st.session_state.history = load_history(parent_id)
        st.session_state.rated = {}
        st.session_state.plans = {}

    profile: ParentProfile = st.session_state.profile
    if profile.active_plan:
        st.button(ui.plan_chip(profile.active_plan), key="welcome-chip", on_click=prefill_plan, args=(profile.active_plan,),
                  help="Click to write an update on this plan", use_container_width=True)
    ui.profile_panel(profile, _loop())
    st.caption(f"Remembered in Cognee (dataset `parent_{parent_id}`), learned from your questions and ratings.")

    with st.expander("Optional quick quiz"):
        with st.form("quiz"):
            kids = st.text_area("Your children, one per line: name, age or stage", "\n".join(f"{c.name}, {c.stage}" for c in profile.children))
            values = st.text_input("What matters most to you (comma separated)", ", ".join(profile.values))
            style = st.text_input("Parenting style", profile.parenting_style)
            location = st.text_input("Where you live", profile.location)
            constraints = st.text_input("Constraints (work, budget, family help...)", ", ".join(profile.constraints))
            if st.form_submit_button("Save to memory"):
                split = lambda s: [x.strip() for x in s.split(",") if x.strip()]  # noqa: E731
                children = [{"name": n.strip(), "stage": s.strip()} for n, _, s in (l.partition(",") for l in kids.splitlines() if l.strip())]
                quiz = ParentProfile(children=children, values=split(values),
                                     parenting_style=style, location=location, constraints=split(constraints))
                with st.spinner("Remembering..."):
                    run(profiler.save_quiz(parent_id, quiz))
                st.session_state.profile = profile.merge(quiz)
                st.rerun()

    if st.query_params.get("page") == "built":
        st.button("← Back to chat", key="nav-back", on_click=st.query_params.clear, use_container_width=True)
    else:
        st.button("🛠 How was ThirdPlace built?", key="nav-built", on_click=st.query_params.update, kwargs={"page": "built"}, use_container_width=True)

# ---------------------------------------------------------------- how it was built (its own page)
if st.query_params.get("page") == "built":
    st.html(ui.WIDE)
    st.header("How was ThirdPlace built?")
    st.caption("Every commit was recorded as an Entire checkpoint. The key decision checkpoint is stored in Cognee, and the Builder agent answers from it over MCP.")
    main_col, side_col = st.container(), st.container()
    with main_col:
        with st.form("build"):
            bq = st.text_input("Ask about the build", "Why does the app run Cognee through the MCP server?")
            if st.form_submit_button("Ask", type="primary") and bq.strip():
                with st.spinner("Recalling from build history..."):
                    st.session_state.build_answer = run(builder.ask(bq))
        if st.session_state.get("build_answer"):
            with st.container(border=True, key="advcard-build"):
                st.write(st.session_state.build_answer)
    with side_col:
        with st.container(border=True, key="advcard-source"):
            st.markdown("**Decision checkpoint**")
            st.code("01M9XMDMME43JXS0CX675388A6", language=None)
            st.markdown("**Source**")
            st.markdown("Cognee dataset `build_history`, loaded from "
                        "[the checkpoint notes on GitHub](https://github.com/khemkaanuj/thirdplace-hackathon-dec2026/blob/main/data/checkpoint_01M9XMDMME43JXS0CX675388A6.md)")
            st.markdown("**See it in Entire**")
            st.code("entire checkpoint explain 01M9XMDMME43JXS0CX675388A6", language="bash", wrap_lines=True)
    st.stop()

# ---------------------------------------------------------------- ask
async def answer_turn(pid: str, session_id: str, question: str, recent: list, profile: ParentProfile):
    full_q = await advisor.standalone(question, recent)
    learned = await profiler.learn_from_message(pid, full_q, profile.children)
    result = await advisor.ask(pid, session_id, full_q, profile.merge(learned))
    return full_q, learned, result


def enqueue() -> None:
    q = (st.session_state.ask_box or "").strip()
    if q:
        st.session_state.queue.append({"q": q, "pid": st.session_state.parent_id,
                                       "session_id": st.session_state.session_id, "future": None})


def process_queue() -> None:
    """Answer queued questions one at a time, in order. A new submission reruns the
    script, so the running answer lives in a future and the rerun picks it up again."""
    item = st.session_state.queue[0]
    same = item["pid"] == parent_id
    if item["future"] is None:
        recent = [(t[0], t[1]["answer"]) for t in st.session_state.history[-3:]] if same else []
        prof = st.session_state.profile if same else ParentProfile()
        item["future"] = asyncio.run_coroutine_threadsafe(
            answer_turn(item["pid"], item["session_id"], item["q"], recent, prof), _loop())
        item["started"] = time.monotonic()
    status = st.empty()
    while not item["future"].done():
        waited = int(time.monotonic() - item["started"])
        if waited > 240:
            item["future"].cancel()
            break
        status.caption(f"Profiler and advisor agents are working on your question... {waited}s")
        time.sleep(0.3)
    future = item["future"]
    st.session_state.queue.pop(0)
    try:
        full_q, learned, result = future.result(timeout=0)
    except (Exception, asyncio.CancelledError) as exc:
        st.session_state.ask_error = f"I couldn't answer \"{item['q']}\". Please send it again. ({type(exc).__name__}: {exc})"
        st.rerun()
    save_turn(item["pid"], item["q"], result, learned, full_q)
    if same:
        st.session_state.profile = st.session_state.profile.merge(learned)
        st.session_state.history.append((item["q"], result, learned, full_q, False))
    st.rerun()


st.session_state.setdefault("queue", [])


def ask_suggested(q: str) -> None:
    st.session_state.queue.append({"q": q, "pid": st.session_state.parent_id,
                                   "session_id": st.session_state.session_id, "future": None})


st.chat_input("Ask a parenting question, e.g. 'My 7 month old wakes every 2 hours, what helped other parents?'",
              key="ask_box", on_submit=enqueue)
if st.session_state.get("ask_error"):
    st.error(st.session_state.pop("ask_error"))


def _q(s: str) -> str:
    return '"' + str(s).replace('"', "'")[:60] + '"'


def _dot(lines: list[str]) -> str:
    head = ['digraph G {', 'rankdir=LR; bgcolor="transparent"; nodesep=0.15; ranksep=0.4;',
            'node [shape=box, style="rounded,filled", fontname=Helvetica, fontsize=12, fillcolor="#F3EEFE"];',
            'edge [fontname=Helvetica, fontsize=10, color="#999999", fontcolor="#999999"];']
    return "\n".join(head + lines + ["}"])


def cognee_walk(result: dict) -> str:
    """The triplets Cognee walked in its knowledge graph for this question."""
    return _dot([f'{_q(a)} -> {_q(b)} [label={_q(rel)}];' for a, rel, b in result.get("triplets", [])])


def memory_graph(result: dict) -> str:
    """You -> the advisors behind this answer (edge = similarity), their advice cards and topics."""
    p = result.get("profile_used") or {}
    stages = [c["stage"] for c in p.get("children") or [] if c.get("stage")]
    you = "You" + (f" ({', '.join(stages)})" if stages else "")
    lines = [f'{_q(you)} [fillcolor="#D8C7FF"];']
    for fact in (p.get("values") or [])[:3] + ([p["location"]] if p.get("location") else []):
        lines.append(f'{_q(you)} -> {_q(fact)} [label="holds"];')
        lines.append(f'{_q(fact)} [fillcolor="#FBE8F3"];')
    for c in [c for c in result["cards"] if c["relevance"] >= 0.3][:5]:
        lines.append(f'{_q(you)} -> {_q(c["advisor"])} [label="{c["similarity"]:.0%} similar", penwidth={1 + 3 * c["similarity"]:.1f}];')
        lines.append(f'{_q(c["advisor"])} [fillcolor="#E4D9FD"];')
        lines.append(f'{_q(c["advisor"])} -> {_q("card " + c["id"])} [label="gives_advice"];')
        lines.append(f'{_q("card " + c["id"])} -> {_q(c["topic"])} [label="about_topic"];')
    return _dot(lines)


def start_plan(question: str, card: dict) -> None:
    with st.spinner("Planner agent: turning this advice into your plan..."):
        st.session_state.plans[card["id"]] = run(planner.make_plan(parent_id, st.session_state.profile, question, card))


def rate(card: dict, helpful: bool) -> None:
    with st.spinner("Remembering your rating and improving memory..."):
        run(profiler.record_feedback(parent_id, st.session_state.session_id, card, helpful))
    st.session_state.rated[card["id"]] = helpful
    key = "liked_advisors" if helpful else "disliked_advisors"
    st.session_state.profile = st.session_state.profile.merge(ParentProfile(**{key: [card["advisor"]]}))


history = st.session_state.get("history", [])
if not history and not st.session_state.queue:
    ui.hero(ask_suggested)
if history and history[0][4]:
    st.caption(f"Earlier conversations with you ({sum(1 for t in history if t[4])} questions), restored after restart")
for n, (q, result, learned, full_q, earlier) in enumerate(history):
    if n > 0 and earlier is False and history[n - 1][4]:
        st.divider()
        st.caption("This session")
    with st.container(key=f"userturn-{n}"), st.chat_message("user", avatar="🙂"):
        st.write(q)
        if full_q != q:
            st.caption(f"Understood as: {full_q}")
        if not learned.is_empty():
            st.caption("Remembered about you: " + learned.as_text().replace("\n", " · "))
    with st.chat_message("assistant", avatar="🌱"):
        st.write(result["answer"])
        st.caption("Advice from other parents, not medical advice. For fevers, breathing problems, rashes or anything "
                   "urgent, call your pediatrician." + (f" {result['held_back']} cards were held back after a safety review." if result.get("held_back") else ""))
        with st.expander("🧠 Memory behind this answer"):
            st.caption("Datasets read: " + ", ".join(f"`{d}`" for d in result.get("datasets", [])))
            st.markdown("**You and the parents behind this answer** (thicker line = more similar to you)")
            st.graphviz_chart(memory_graph(result), use_container_width=True)
            if result.get("triplets"):
                st.markdown("**What Cognee walked in its knowledge graph for this question**")
                st.graphviz_chart(cognee_walk(result), use_container_width=True)
        relevant = [c for c in result["cards"] if c["relevance"] >= 0.3]
        if not relevant:
            st.caption("No closely matching advice in memory yet.")
        for c in relevant:
            with st.container(border=True, key=f"advcard-{n}-{c['id']}"):
                left, right = st.columns([5, 1])
                left.markdown(f"**{c['advisor']}** · {c['source_label']} · _{c['topic']}_")
                left.write(c["advice"])
                left.caption(f"Why: {c['why']}")
                with right:
                    ui.match_ring(c)
                plan = st.session_state.plans.get(c["id"])
                if plan:
                    p = plan["plan"]
                    left.success(f"**Plan saved to your memory: {p.title}**  \n" + "  \n".join(f"{i + 1}. {s}" for i, s in enumerate(p.steps)))
                    left.download_button("📅 Add check-in to my calendar", plan["ics"], file_name="thirdplace-checkin.ics",
                                         mime="text/calendar", key=f"ics-{n}-{c['id']}")
                    left.text_area("Message for your partner or caregiver", p.partner_message, key=f"msg-{n}-{c['id']}", height=90)
                rated = st.session_state.rated.get(c["id"])
                up, down, mk, _ = left.columns([1, 1, 4, 1])
                if plan is None:  # stays available after rating
                    mk.button("Make this my plan", key=f"plan-{n}-{c['id']}", on_click=start_plan, args=(full_q, c))
                if rated is None:
                    up.button("👍", key=f"up-{n}-{c['id']}", on_click=rate, args=(c, True), help="Helpful: trust parents like this more")
                    down.button("👎", key=f"dn-{n}-{c['id']}", on_click=rate, args=(c, False), help="Not for me")
                else:
                    left.caption("👍 remembered: I'll trust parents like this more" if rated else "👎 remembered: I'll rank this less for you")

for i, pending in enumerate(st.session_state.queue):
    with st.container(key=f"userturn-pending-{i}"), st.chat_message("user", avatar="🙂"):
        st.write(pending["q"])
        if i > 0:
            st.caption("Queued: I'll answer this right after the one above.")
if st.session_state.queue:
    process_queue()
