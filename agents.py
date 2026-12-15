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

from pydantic import BaseModel, Field

os.environ.setdefault("LITELLM_LOG", "ERROR")

from cards import SOURCE_LABEL, SOURCES, card_to_text, load_cards  # noqa: E402
from mcp_memory import CogneeMCP  # noqa: E402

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


class ParentProfile(BaseModel):
    child_name: str = Field("", description="child's name or nickname, if mentioned")
    child_stage: str = Field("", description="child's age or stage, e.g. '7 months', 'toddler (2y)', 'pregnant, 30 weeks'")
    values: list[str] = Field(default_factory=list)
    beliefs: list[str] = Field(default_factory=list)
    parenting_style: str = ""
    location: str = ""
    constraints: list[str] = Field(default_factory=list)
    liked_advisors: list[str] = Field(default_factory=list, description="advisors whose advice the parent rated helpful")
    disliked_advisors: list[str] = Field(default_factory=list, description="advisors whose advice the parent rated not helpful")

    def is_empty(self) -> bool:
        return not any(self.model_dump().values())

    def as_text(self) -> str:
        d = self.model_dump()
        return "\n".join(f"{k}: {', '.join(v) if isinstance(v, list) else v}" for k, v in d.items() if v) or "(nothing known yet)"

    def merge(self, other: "ParentProfile") -> "ParentProfile":
        merged = self.model_dump()
        for k, v in other.model_dump().items():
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

    async def learn_from_message(self, parent_id: str, message: str) -> ParentProfile:
        facts = await llm(message, LEARN_PROMPT, ParentProfile)
        facts.liked_advisors, facts.disliked_advisors = [], []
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
                "parenting style, location, constraints, and which advisors they rated helpful or not helpful?",
                datasets=parent_dataset(parent_id), only_context=True,
            )
        except Exception:  # no dataset yet: a brand-new parent
            return ParentProfile()
        if "Facts about parent" not in context and "rated advice card" not in context:
            return ParentProfile()
        return await llm(context, "Summarize these remembered facts into the parent's profile. Use only what is stated.", ParentProfile)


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


class AdvisorAgent:
    def __init__(self) -> None:
        self.mem = CogneeMCP("advisor")
        self.cards = {c["id"]: c for c in load_cards()}

    async def recall_cards(self, question: str, top_k: int = 8) -> list[dict]:
        found: list[dict] = []
        for dataset in CARD_DATASETS:
            text = await self.mem.recall(question, datasets=dataset, search_type="CHUNKS", top_k=top_k)
            for cid in CARD_ID.findall(text):
                if cid in self.cards and self.cards[cid] not in found:
                    found.append(self.cards[cid])
        return found

    async def ask(self, parent_id: str, session_id: str, question: str, profile: ParentProfile) -> dict:
        cards = await self.recall_cards(question)
        if not cards:
            return {"answer": "I couldn't find advice on that in memory yet.", "cards": []}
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
        return {"answer": ranking.answer, "cards": ranked}


if __name__ == "__main__":
    if sys.argv[1:2] == ["ask"] and len(sys.argv) >= 4:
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
