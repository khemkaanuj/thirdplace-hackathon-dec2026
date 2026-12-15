"""ThirdPlace's agents. Both read and write the same Cognee graph through the
Cognee MCP server, each under its own MCP client name.

ProfilerAgent  learns about one parent from what they say, the quiz and their
               ratings, and keeps it in that parent's own dataset (parent_<id>),
               so parents never see each other's memory.
AdvisorAgent   recalls advice cards from the shared card datasets, ranks them
               by how similar each advisor is to the parent, and answers.

CLI:  python agents.py ask <parent_id> "question"
"""

import asyncio
import os
import re
import sys

from pydantic import BaseModel, Field, model_validator

os.environ.setdefault("LITELLM_LOG", "ERROR")

from cards import SOURCE_LABEL, SOURCES, card_to_text, load_cards, load_unsafe_ids  # noqa: E402
from mcp_memory import CogneeMCP, MemoryUnavailable  # noqa: E402

CARD_DATASETS = list(SOURCES)
PARENT_ID = re.compile(r"^[a-z0-9_-]{1,40}$")
CARD_ID = re.compile(r"Advice card ((?:fr|re)-\d{4})")


async def llm(text: str, system: str, model: type[BaseModel]):
    from cognee.infrastructure.llm.LLMGateway import LLMGateway

    return await LLMGateway.acreate_structured_output(text_input=text, system_prompt=system, response_model=model)


def parent_dataset(parent_id: str) -> str:
    if not PARENT_ID.match(parent_id):
        raise ValueError("parent id must be 1-40 lowercase letters, digits, '_' or '-'")
    return f"parent_{parent_id}"


class Child(BaseModel):
    name: str = Field("", description="the child's name, or a label such as 'first child' or 'second child' if no name is known")
    stage: str = Field("", description="this child's age or stage, e.g. '7 months', 'toddler (2y)', 'pregnant, 30 weeks'")
    context: list[str] = Field(default_factory=list, description="short facts specific to THIS child: what the parent is trying to do with them, struggles, routines, likes, health notes, e.g. 'trying to drop the afternoon nap'")


class ParentProfile(BaseModel):
    children: list[Child] = Field(default_factory=list, description="one entry per child; never combine two children into one entry")
    values: list[str] = Field(default_factory=list)
    beliefs: list[str] = Field(default_factory=list)
    parenting_style: str = ""
    location: str = ""
    constraints: list[str] = Field(default_factory=list)
    family_context: list[str] = Field(default_factory=list, description="short facts that are generic to the parent or whole family and not about one child, e.g. 'planning a trip to India', 'trying to get more time with partner'")
    liked_advisors: list[str] = Field(default_factory=list, description="advisors whose advice the parent rated helpful")
    disliked_advisors: list[str] = Field(default_factory=list, description="advisors whose advice the parent rated not helpful")
    active_plan: str = Field("", description="the most recent plan the parent started, with its check-in date, if any")

    @model_validator(mode="before")
    @classmethod
    def _single_child_history(cls, data):
        """Transcripts saved before profiles held several children have child_name/child_stage."""
        if isinstance(data, dict) and not data.get("children") and (data.get("child_name") or data.get("child_stage")):
            data = {**data, "children": [{"name": data.get("child_name") or "", "stage": data.get("child_stage") or ""}]}
        return data

    def is_empty(self) -> bool:
        return not any(self.model_dump().values())

    def as_text(self) -> str:
        d = self.model_dump()
        lines = []
        for c in self.children:
            lines.append((c.name or "child") + (f" ({c.stage})" if c.stage else ""))
            lines += [f"  - {x}" for x in c.context]
        d.pop("children")
        family = d.pop("family_context")
        if family:
            lines.append("family (generic):")
            lines += [f"  - {x}" for x in family]
        lines += [f"{k}: {', '.join(v) if isinstance(v, list) else v}" for k, v in d.items() if v]
        return "\n".join(lines) or "(nothing known yet)"

    def merge(self, other: "ParentProfile") -> "ParentProfile":
        merged = self.model_dump()
        children = [c.model_copy() for c in self.children]
        for new in other.children:
            same = next((c for c in children if c.name.strip().lower() == new.name.strip().lower()), None)
            if same:
                same.stage = new.stage or same.stage
                same.context = list(dict.fromkeys(same.context + new.context))
            else:
                children.append(new.model_copy())
        merged["children"] = [c.model_dump() for c in children]
        for k, v in other.model_dump().items():
            if k == "children":
                continue
            if isinstance(v, list):
                merged[k] = list(dict.fromkeys(merged[k] + v))
            elif v:
                merged[k] = v
        return ParentProfile(**merged)


# ---------------------------------------------------------------- profiler

LEARN_PROMPT = (
    "A parent wrote the message below to a parenting-advice app. Extract only facts the message "
    "states or clearly implies about THIS parent and their child: child's name, child's age or stage "
    "(including pregnancy), values, beliefs, parenting style, location, constraints (work, budget, "
    "health, family support...). Leave fields empty when the message says nothing about them."
)


class ProfilerAgent:
    def __init__(self) -> None:
        self.mem = CogneeMCP("profiler")

    async def learn_from_message(self, parent_id: str, message: str, known: list[Child] | None = None) -> ParentProfile:
        kids = "; ".join(f"{c.name or 'child'} ({c.stage or 'age unknown'})" for c in known or []) or "none yet"
        facts = await llm(
            f"Children already known: {kids}\n\nMessage: {message}",
            LEARN_PROMPT + " The parent may have several children: return one entry per child the message is about. "
            "Reuse the exact name or label of an already known child when the message is about that child. "
            "A different or additional child gets their own name, or a new label such as 'second child'. "
            "Also save what this interaction reveals, including what the parent is asking about or trying to do, as short context items: "
            "put it in that child's `context` when it is about one child, and in `family_context` when it is generic to the parent or family. "
            "Never put the same item in both. If it is about a child and only one child is known, attach it to that child.",
            ParentProfile,
        )
        facts.liked_advisors, facts.disliked_advisors, facts.active_plan = [], [], ""
        if not facts.is_empty():
            await self.mem.remember(
                f"Facts about parent {parent_id} (learned from their question):\n{facts.as_text()}",
                dataset_name=parent_dataset(parent_id), background=True,
            )
        return facts

    async def save_quiz(self, parent_id: str, profile: ParentProfile) -> None:
        await self.mem.remember(
            f"Facts about parent {parent_id} (from the parent's own quiz answers):\n{profile.as_text()}",
            dataset_name=parent_dataset(parent_id), background=True,
        )

    async def record_feedback(self, parent_id: str, session_id: str, card: dict, helpful: bool) -> str:
        """A thumbs up/down becomes a permanent fact in the parent's graph, then
        improve() folds this conversation's session memory into that graph."""
        verdict = "helpful" if helpful else "not helpful"
        await self.mem.remember(
            f"Parent {parent_id} rated advice card {card['id']} from advisor {card['advisor']} "
            f"({card['topic']}) as {verdict}. Advice: {card['advice']}",
            dataset_name=parent_dataset(parent_id),
        )
        return await self.mem.improve(parent_dataset(parent_id), session_ids=session_id)

    async def load_profile(self, parent_id: str) -> ParentProfile:
        """Rebuild the profile from Cognee memory alone (works after a restart)."""
        try:
            context = await self.mem.recall(
                f"What do we know about parent {parent_id} and their child: name, age or stage, values, beliefs, "
                "parenting style, location, constraints, which advisors they rated helpful or not helpful, and any plan they started? "
                "The parent may have more than one child: include every child, the context remembered for each child, and generic family context.",
                datasets=parent_dataset(parent_id), only_context=True,
            )
        except MemoryUnavailable as exc:
            if "DatasetNotFoundError" in str(exc):  # confirmed: a brand-new parent
                return ParentProfile()
            raise  # an outage must not look like an empty profile
        if not any(k in context for k in ("Facts about parent", "rated advice card", "started a plan")):
            return ParentProfile()
        return await llm(context, "Summarize these remembered facts into the parent's profile. Use only what is stated. A parent can have several children: different names, or ages that cannot belong to one child, are different children, not a conflict. Return one entry per child with only that child's name (or a label like 'second child'), age or stage, and that child's own context items, with no commentary. Keep generic parent or family items in family_context.", ParentProfile)


# ---------------------------------------------------------------- advisor

class RankedCard(BaseModel):
    card_id: str
    relevance: float = Field(description="0-1: how directly the advice answers the question")
    similarity: float = Field(description="0-1: how similar the advisor is to this parent (values, beliefs, style, location, child stage, constraints, past ratings)")
    why: str = Field(description="one short sentence on why this advisor's situation matches or differs from the parent's")


class Ranking(BaseModel):
    ranked: list[RankedCard]
    answer: str = Field(description="3-5 sentence answer for this parent, leaning on the best-matching advisors and naming them, e.g. (Mom D)")


RANK_PROMPT = (
    "You help a parent find advice from parents like them. Given the parent's profile, their question "
    "and advice cards recalled from memory (each card describes the advisor's values, beliefs, style, "
    "location, child age and constraints), score every card for relevance to the question and for how "
    "similar the advisor is to this parent. Advisors the parent rated helpful before count as more similar, "
    "ones rated not helpful as less. When the profile is thin, judge on whatever is known. Then write a "
    "short answer that prefers advice from the most similar advisors, notes where advice from less similar "
    "parents may not apply, and never gives medical diagnoses."
)


TRIPLET = re.compile(r"^(.+?) --\[(.+?)\]--> (.+?)(?:\s{2}\(|$)")


def _node_name(raw: str) -> str:
    raw = raw.strip()
    m = CARD_ID.search(raw)
    if m:
        return f"card {m.group(1)}"
    return raw.split(" [")[0].split(" Source:")[0][:40]


def parse_triplets(context: str, limit: int = 25) -> list[tuple[str, str, str]]:
    """Pull 'node --[relation]--> node' lines out of Cognee's graph context."""
    out = []
    for line in context.split("Connections:", 1)[-1].splitlines():
        m = TRIPLET.match(line.strip())
        if m:
            out.append((_node_name(m.group(1)), m.group(2), _node_name(m.group(3))))
    return list(dict.fromkeys(out))[:limit]


class Standalone(BaseModel):
    query: str = Field(description="the parent's latest message rewritten as a self-contained question")


REWRITE_PROMPT = (
    "Rewrite the parent's latest message as one self-contained question, resolving words like 'it', "
    "'that' or 'this' from the earlier turns of the conversation. Keep the parent's wording and details. "
    "If it is already self-contained, return it unchanged."
)


class AdvisorAgent:
    async def standalone(self, question: str, recent: list[tuple[str, str]]) -> str:
        """Conversation continuity: turn a follow-up ('how long should it be?') into a full
        question using the last few turns, before recalling from memory."""
        if not recent:
            return question
        convo = "\n".join(f"Parent: {q}\nThirdPlace: {a[:400]}" for q, a in recent[-3:])
        try:
            return (await llm(f"Earlier turns:\n{convo}\n\nLatest message: {question}", REWRITE_PROMPT, Standalone)).query
        except Exception:
            return question

    def __init__(self) -> None:
        self.mem = CogneeMCP("advisor")
        unsafe = load_unsafe_ids()
        self.cards = {c["id"]: c for c in load_cards() if c["id"] not in unsafe}
        self.held_back = len(unsafe)

    async def recall_cards(self, question: str, top_k: int = 8) -> list[dict]:
        found: list[dict] = []
        for dataset in CARD_DATASETS:
            text = await self.mem.recall(question, datasets=dataset, search_type="CHUNKS", top_k=top_k)
            for cid in CARD_ID.findall(text):
                if cid in self.cards and self.cards[cid] not in found:
                    found.append(self.cards[cid])
        return found

    async def graph_context(self, question: str) -> list[tuple[str, str, str]]:
        """The slice of the knowledge graph Cognee walks for this question (for the 'why' panel)."""
        try:
            text = await self.mem.recall(question, datasets=",".join(CARD_DATASETS), search_type="GRAPH_COMPLETION",
                                         only_context=True, top_k=6)
        except Exception:
            return []
        return parse_triplets(text)

    async def ask(self, parent_id: str, session_id: str, question: str, profile: ParentProfile) -> dict:
        cards, triplets = await asyncio.gather(self.recall_cards(question), self.graph_context(question))
        if not cards:
            return {"answer": "I couldn't find advice on that in memory yet.", "cards": [], "triplets": triplets}
        card_block = "\n\n".join(card_to_text(c) for c in cards)
        ranking = await llm(
            f"Parent profile:\n{profile.as_text()}\n\nQuestion: {question}\n\nRecalled advice cards:\n{card_block}",
            RANK_PROMPT, Ranking,
        )
        ranked = []
        for r in ranking.ranked:
            if r.card_id in self.cards:
                c = self.cards[r.card_id]
                ranked.append({**c, "relevance": r.relevance, "similarity": r.similarity,
                               "score": round(0.5 * r.relevance + 0.5 * r.similarity, 2), "why": r.why,
                               "source_label": SOURCE_LABEL[c["source"]]})
        ranked.sort(key=lambda c: c["score"], reverse=True)
        # Session memory: this conversation's Q&A, folded into the long-term graph by improve().
        top = "; ".join(f"{c['id']} ({c['advisor']})" for c in ranked[:3])
        await self.mem.remember(f"Parent {parent_id} asked: {question}\nThirdPlace answered: {ranking.answer}\nTop advice: {top}",
                                session_id=session_id, dataset_name=parent_dataset(parent_id))
        return {"answer": ranking.answer, "cards": ranked, "triplets": triplets,
                "profile_used": profile.model_dump(), "held_back": self.held_back, "datasets": CARD_DATASETS + [parent_dataset(parent_id)]}


# ---------------------------------------------------------------- build history

class BuilderAgent:
    """Answers questions about how ThirdPlace itself was built, from Entire
    checkpoint excerpts that were loaded into Cognee (dataset build_history)."""

    DATASET = "build_history"

    def __init__(self) -> None:
        self.mem = CogneeMCP("builder")

    async def load_checkpoint(self, path) -> None:
        import pathlib

        data_dir = (pathlib.Path(__file__).resolve().parent / "data").resolve()
        match = [p for p in data_dir.glob("checkpoint_*.md") if p.resolve() == pathlib.Path(path).resolve()]
        if not match:
            raise ValueError("only data/checkpoint_*.md files can be loaded")
        await self.mem.remember(match[0].read_text(encoding="utf-8"), dataset_name=self.DATASET)

    async def ask(self, question: str) -> str:
        context = await self.mem.recall(question, datasets=self.DATASET, only_context=True)
        return (await llm(
            f"Question about how this app was built: {question}\n\nEntire checkpoint notes recalled from memory:\n{context[:6000]}",
            "Answer from the checkpoint notes only, in a few sentences. Name the checkpoint ID(s) that show it and "
            "what was tried, what was learned and what changed. If the notes do not say, say so.", Answer)).text


class Answer(BaseModel):
    text: str


# ---------------------------------------------------------------- actions

class Plan(BaseModel):
    title: str = Field(description="short name, e.g. 'Gentle bedtime check-ins'")
    steps: list[str] = Field(description="3 concrete steps adapted to this parent's situation")
    check_in_days: int = Field(description="days until a sensible check-in, 3-14")
    partner_message: str = Field(description="a 2-3 sentence message the parent could send their partner or caregiver to get on the same page")


class PlanAgent:
    """Turns a piece of recalled advice into an action: a plan saved to the
    parent's memory, a calendar reminder to check in, and a message to share."""

    def __init__(self) -> None:
        self.mem = CogneeMCP("planner")

    async def make_plan(self, parent_id: str, profile: ParentProfile, question: str, card: dict) -> dict:
        import datetime as dt

        plan = await llm(
            f"Parent profile:\n{profile.as_text()}\n\nTheir question: {question}\n\nAdvice they chose (from {card['advisor']}):\n{card['advice']}",
            "Turn the chosen advice into a short, gentle, practical plan for this parent. No medical claims.", Plan,
        )
        today = dt.date.today()
        check_in = today + dt.timedelta(days=max(3, min(14, plan.check_in_days)))
        await self.mem.remember(
            f"Parent {parent_id} started a plan on {today.isoformat()}: {plan.title}, based on advice card {card['id']} "
            f"from {card['advisor']}. Steps: {' / '.join(plan.steps)}. Check in on {check_in.isoformat()}.",
            dataset_name=parent_dataset(parent_id), background=True,
        )
        return {"plan": plan, "check_in": check_in, "ics": _ics(plan, check_in)}


def _ics(plan: Plan, day) -> str:
    stamp = day.strftime("%Y%m%d")
    desc = "\\n".join(f"{i + 1}. {s}" for i, s in enumerate(plan.steps)).replace(",", "\\,").replace(";", "\\;")
    title = plan.title.replace(",", "\\,").replace(";", "\\;")
    return "\r\n".join([
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ThirdPlace//EN", "BEGIN:VEVENT",
        f"UID:{stamp}-{abs(hash(plan.title))}@thirdplace", f"DTSTAMP:{stamp}T000000Z", f"DTSTART;VALUE=DATE:{stamp}",
        f"SUMMARY:ThirdPlace check-in: {title}", f"DESCRIPTION:How is it going?\\n{desc}",
        "END:VEVENT", "END:VCALENDAR", "",
    ])


if __name__ == "__main__":
    if sys.argv[1:2] == ["load-checkpoint"] and len(sys.argv) == 3:
        asyncio.run(BuilderAgent().load_checkpoint(sys.argv[2]))
        print("Loaded into build_history")
    elif sys.argv[1:2] == ["build"] and len(sys.argv) >= 3:
        print(asyncio.run(BuilderAgent().ask(" ".join(sys.argv[2:]))))
    elif sys.argv[1:2] == ["ask"] and len(sys.argv) >= 4:
        async def _cli(pid: str, q: str) -> None:
            profiler, advisor = ProfilerAgent(), AdvisorAgent()
            profile = await profiler.load_profile(pid)
            print("Profile from memory:\n" + profile.as_text())
            profile = profile.merge(await profiler.learn_from_message(pid, q))
            out = await advisor.ask(pid, f"cli-{pid}", q, profile)
            print("\nAnswer:\n" + out["answer"])
            for c in out["cards"][:5]:
                print(f"  {c['score']:.2f}  {c['advisor']} ({c['source_label']}): {c['advice']}\n        why: {c['why']}")
        asyncio.run(_cli(sys.argv[2], " ".join(sys.argv[3:])))
    else:
        sys.exit(__doc__)
