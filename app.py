"""ThirdPlace: advice from parents like you.

Start the Cognee MCP server first (it owns the memory), then the app:
    .venv/bin/cognee-mcp --transport http --host 127.0.0.1 --port 8000
    .venv/bin/streamlit run app.py
"""

import asyncio
import threading
import uuid

import streamlit as st

from agents import AdvisorAgent, ParentProfile, ProfilerAgent, parent_dataset
from mcp_memory import MemoryUnavailable


@st.cache_resource
def _loop() -> asyncio.AbstractEventLoop:
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    return loop


@st.cache_resource
def _agents() -> tuple[ProfilerAgent, AdvisorAgent]:
    return ProfilerAgent(), AdvisorAgent()


def run(coro, timeout: float = 240):
    try:
        return asyncio.run_coroutine_threadsafe(coro, _loop()).result(timeout)
    except MemoryUnavailable as exc:
        st.error(f"Memory is unavailable: {exc}")
        st.stop()


profiler, advisor = _agents()
st.set_page_config(page_title="ThirdPlace", page_icon="🌱", layout="wide")
st.title("ThirdPlace")
st.caption("Advice from parents like you, ranked by how much their values and situation match yours.")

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
        st.session_state.history = []
        st.session_state.rated = {}

    profile: ParentProfile = st.session_state.profile
    st.subheader("What I know about you")
    st.text(profile.as_text())
    st.caption(f"Remembered in Cognee (dataset `parent_{parent_id}`), learned from your questions and ratings.")

    with st.expander("Optional quick quiz"):
        with st.form("quiz"):
            child = st.text_input("Child's name", profile.child_name)
            stage = st.text_input("Child's age or stage (or pregnancy week)", profile.child_stage)
            values = st.text_input("What matters most to you (comma separated)", ", ".join(profile.values))
            style = st.text_input("Parenting style", profile.parenting_style)
            location = st.text_input("Where you live", profile.location)
            constraints = st.text_input("Constraints (work, budget, family help...)", ", ".join(profile.constraints))
            if st.form_submit_button("Save to memory"):
                split = lambda s: [x.strip() for x in s.split(",") if x.strip()]  # noqa: E731
                quiz = ParentProfile(child_name=child, child_stage=stage, values=split(values),
                                     parenting_style=style, location=location, constraints=split(constraints))
                with st.spinner("Remembering..."):
                    run(profiler.save_quiz(parent_id, quiz))
                st.session_state.profile = profile.merge(quiz)
                st.rerun()

# ---------------------------------------------------------------- ask
question = st.chat_input("Ask a parenting question, e.g. 'My 7 month old wakes every 2 hours, what helped other parents?'")
if question:
    with st.spinner("Profiler agent: learning about you from your question..."):
        learned = run(profiler.learn_from_message(parent_id, question))
        st.session_state.profile = st.session_state.profile.merge(learned)
    with st.spinner("Advisor agent: recalling advice from parent memory and ranking it for you..."):
        result = run(advisor.ask(parent_id, st.session_state.session_id, question, st.session_state.profile))
    st.session_state.history.insert(0, (question, result, learned))
    st.rerun()


def rate(card: dict, helpful: bool) -> None:
    with st.spinner("Remembering your rating and improving memory..."):
        run(profiler.record_feedback(parent_id, st.session_state.session_id, card, helpful))
    st.session_state.rated[card["id"]] = helpful
    key = "liked_advisors" if helpful else "disliked_advisors"
    st.session_state.profile = st.session_state.profile.merge(ParentProfile(**{key: [card["advisor"]]}))


for n, (q, result, learned) in enumerate(st.session_state.get("history", [])):
    with st.chat_message("user"):
        st.write(q)
        if not learned.is_empty():
            st.caption("Remembered about you: " + learned.as_text().replace("\n", " · "))
    with st.chat_message("assistant"):
        st.write(result["answer"])
        relevant = [c for c in result["cards"] if c["relevance"] >= 0.3]
        if not relevant:
            st.caption("No closely matching advice in memory yet.")
        for c in relevant:
            with st.container(border=True):
                left, right = st.columns([5, 1])
                left.markdown(f"**{c['advisor']}** · {c['source_label']} · _{c['topic']}_")
                left.write(c["advice"])
                left.caption(f"Why: {c['why']}")
                right.metric("Match", f"{int(c['score'] * 100)}%")
                right.caption(f"similar {c['similarity']:.0%} · relevant {c['relevance']:.0%}")
                rated = st.session_state.rated.get(c["id"])
                if rated is None:
                    up, down = right.columns(2)
                    up.button("👍", key=f"up-{n}-{c['id']}", on_click=rate, args=(c, True), help="Helpful: trust parents like this more")
                    down.button("👎", key=f"dn-{n}-{c['id']}", on_click=rate, args=(c, False), help="Not for me")
                else:
                    right.caption("👍 remembered" if rated else "👎 remembered")
