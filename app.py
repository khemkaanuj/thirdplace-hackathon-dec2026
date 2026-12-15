"""ThirdPlace: advice from parents like you.

Run:  .venv/bin/streamlit run app.py
"""

import asyncio
import threading

import streamlit as st

import memory
from memory import ParentProfile


@st.cache_resource
def _loop() -> asyncio.AbstractEventLoop:
    """One long-lived event loop for Cognee, so its database clients survive reruns."""
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    return loop


def run(coro, timeout: float = 240):
    return asyncio.run_coroutine_threadsafe(coro, _loop()).result(timeout)


st.set_page_config(page_title="ThirdPlace", page_icon="🌱", layout="wide")
st.title("ThirdPlace")
st.caption("Advice from parents like you, ranked by how much their values and situation match yours.")

# ---------------------------------------------------------------- who is asking
with st.sidebar:
    parent_id = st.text_input("Your parent ID", value="anuj", help="Your memory is kept separately under this ID.").strip().lower()
    try:
        memory.parent_dataset(parent_id)
    except ValueError as exc:
        st.error(str(exc))
        st.stop()

    if st.session_state.get("parent_id") != parent_id:
        with st.spinner("Recalling what I know about you from memory..."):
            st.session_state.profile = run(memory.load_profile(parent_id))
        st.session_state.parent_id = parent_id
        st.session_state.history = []

    profile: ParentProfile = st.session_state.profile
    st.subheader("What I know about you")
    st.text(profile.as_text())
    st.caption("Learned from your questions and stored in Cognee (dataset `parent_%s`)." % parent_id)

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
                    run(memory.save_quiz(parent_id, quiz))
                st.session_state.profile = profile.merge(quiz)
                st.rerun()

# ---------------------------------------------------------------- ask
question = st.chat_input("Ask a parenting question, e.g. 'My 7 month old wakes every 2 hours, what helped other parents?'")
if question:
    with st.spinner("Learning about you from your question..."):
        learned = run(memory.learn_from_message(parent_id, question))
        st.session_state.profile = st.session_state.profile.merge(learned)
    with st.spinner("Recalling advice from parent memory and ranking it for you..."):
        result = run(memory.ask(parent_id, question, st.session_state.profile))
    st.session_state.history.insert(0, (question, result, learned))
    st.rerun()

for q, result, learned in st.session_state.get("history", []):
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
