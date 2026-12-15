"""ThirdPlace memory layer: everything the app knows lives in Cognee.

Datasets
    fremont_moms_chat, reddit_new_parents   advice cards, one dataset per source
    parent_<id>                              what we learned about one parent (isolated per parent)

Usage:
    python memory.py ingest                      # cards -> Cognee, grounded in ontology/parenting.owl
    python memory.py ask <parent_id> "question"  # learn from the question, recall, rank by similarity
"""

import asyncio
import json
import os
import pathlib
import re
import sys

from pydantic import BaseModel, Field

os.environ.setdefault("CACHING", "false")
os.environ.setdefault("LITELLM_LOG", "ERROR")

from cards import SOURCE_LABEL, SOURCES, card_to_text, load_cards  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parent
ONTOLOGY = REPO_ROOT / "ontology" / "parenting.owl"
CARD_DATASETS = list(SOURCES)


async def ingest(use_ontology: bool = True) -> None:
    import cognee

    cards = load_cards()
    if not cards:
        sys.exit("No cards yet: run `python cards.py extract` first")
    for dataset in CARD_DATASETS:
        texts = [card_to_text(c) for c in cards if c["source"] == dataset]
        await cognee.add(texts, dataset_name=dataset, node_set=["advice_card", dataset])
        print(f"Added {len(texts)} cards -> {dataset}")
    kwargs = {"ontology_file_path": str(ONTOLOGY)} if use_ontology else {}
    await cognee.cognify(datasets=CARD_DATASETS, **kwargs)
    print("Cognified" + (" with the parenting ontology" if use_ontology else ""))



# ---------------------------------------------------------------- parent profile

PARENT_ID = re.compile(r"^[a-z0-9_-]{1,40}$")


class ParentProfile(BaseModel):
    child_name: str = Field("", description="child's name or nickname, if mentioned")
    child_stage: str = Field("", description="child's age or stage, e.g. '7 months', 'toddler (2y)', 'pregnant, 30 weeks'")
    values: list[str] = Field(default_factory=list)
    beliefs: list[str] = Field(default_factory=list)
    parenting_style: str = ""
    location: str = ""
    constraints: list[str] = Field(default_factory=list)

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


def parent_dataset(parent_id: str) -> str:
    if not PARENT_ID.match(parent_id):
        raise ValueError("parent id must be 1-40 lowercase letters, digits, '_' or '-'")
    return f"parent_{parent_id}"


LEARN_PROMPT = (
    "A parent wrote the message below to a parenting-advice app. Extract only facts the message "
    "states or clearly implies about THIS parent and their child: child's name, child's age or stage "
    "(including pregnancy), values, beliefs, parenting style, location, constraints (work, budget, "
    "health, family support...). Leave fields empty when the message says nothing about them."
)


async def learn_from_message(parent_id: str, message: str) -> ParentProfile:
    """Pick out profile facts from what the parent just said and remember them in
    the parent's own dataset, so they survive a restart."""
    import cognee
    from cognee.infrastructure.llm.LLMGateway import LLMGateway

    facts = await LLMGateway.acreate_structured_output(
        text_input=message, system_prompt=LEARN_PROMPT, response_model=ParentProfile
    )
    if not facts.is_empty():
        await cognee.remember(
            f"Facts about parent {parent_id} (learned from their question):\n{facts.as_text()}",
            dataset_name=parent_dataset(parent_id),
        )
    return facts


async def save_quiz(parent_id: str, profile: ParentProfile) -> None:
    import cognee

    await cognee.remember(
        f"Facts about parent {parent_id} (from the parent's own quiz answers):\n{profile.as_text()}",
        dataset_name=parent_dataset(parent_id),
    )


async def load_profile(parent_id: str) -> ParentProfile:
    """Rebuild the parent's profile from Cognee memory (works in a fresh process)."""
    import cognee
    from cognee.infrastructure.llm.LLMGateway import LLMGateway

    try:
        results = await cognee.recall(
            f"What do we know about parent {parent_id} and their child: child's name and age or stage, "
            "values, beliefs, parenting style, location, constraints?",
            datasets=[parent_dataset(parent_id)],
            only_context=True,
        )
    except Exception:  # dataset not created yet: a brand-new parent
        return ParentProfile()
    context = "\n".join(_text(r) for r in results or [])
    if not context.strip():
        return ParentProfile()
    return await LLMGateway.acreate_structured_output(
        text_input=context,
        system_prompt="Summarize these remembered facts into the parent's profile. Use only what is stated; later facts win.",
        response_model=ParentProfile,
    )


# ---------------------------------------------------------------- ask

CARD_ID = re.compile(r"Advice card ((?:fr|re)-\d{4})")


def _text(entry) -> str:
    for field in ("text", "content", "answer", "search_result"):
        value = getattr(entry, field, None)
        if value:
            return value if isinstance(value, str) else json.dumps(value, default=str)
    return str(entry)


class RankedCard(BaseModel):
    card_id: str
    relevance: float = Field(description="0-1: how directly the advice answers the question")
    similarity: float = Field(description="0-1: how similar the advisor is to this parent (values, beliefs, style, location, child stage, constraints)")
    why: str = Field(description="one short sentence on why this advisor's situation matches or differs from the parent's")


class Ranking(BaseModel):
    ranked: list[RankedCard]
    answer: str = Field(description="3-5 sentence answer for this parent, leaning on the best-matching advisors and naming them, e.g. (Mom D)")


RANK_PROMPT = (
    "You help a parent find advice from parents like them. Given the parent's profile, their question "
    "and advice cards recalled from memory (each card describes the advisor's values, beliefs, style, "
    "location, child age and constraints), score every card for relevance to the question and for how "
    "similar the advisor is to this parent. When the profile is thin, judge similarity on whatever is "
    "known and say so. Then write a short answer that prefers advice from the most similar advisors, "
    "notes where advice from less similar parents may not apply, and never gives medical diagnoses."
)


async def recall_cards(question: str, top_k: int = 10) -> list[dict]:
    """Runtime recall: ask Cognee for the advice cards closest to the question."""
    import cognee
    from cognee import SearchType

    by_id = {c["id"]: c for c in load_cards()}
    found: list[dict] = []
    for dataset in CARD_DATASETS:
        try:
            results = await cognee.recall(question, query_type=SearchType.CHUNKS, datasets=[dataset], top_k=top_k)
        except Exception as exc:
            print(f"[{dataset}] recall failed: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        for r in results or []:
            for cid in CARD_ID.findall(_text(r)):
                if cid in by_id and by_id[cid] not in found:
                    found.append(by_id[cid])
    return found


async def ask(parent_id: str, question: str, profile: ParentProfile) -> dict:
    from cognee.infrastructure.llm.LLMGateway import LLMGateway

    cards = await recall_cards(question)
    if not cards:
        return {"answer": "I couldn't find advice on that in memory yet.", "cards": []}
    card_block = "\n\n".join(card_to_text(c) for c in cards)
    ranking = await LLMGateway.acreate_structured_output(
        text_input=f"Parent profile:\n{profile.as_text()}\n\nQuestion: {question}\n\nRecalled advice cards:\n{card_block}",
        system_prompt=RANK_PROMPT,
        response_model=Ranking,
    )
    by_id = {c["id"]: c for c in cards}
    ranked = []
    for r in ranking.ranked:
        if r.card_id in by_id:
            score = round(0.5 * r.relevance + 0.5 * r.similarity, 2)
            ranked.append({**by_id[r.card_id], "relevance": r.relevance, "similarity": r.similarity,
                           "score": score, "why": r.why, "source_label": SOURCE_LABEL[by_id[r.card_id]["source"]]})
    ranked.sort(key=lambda c: c["score"], reverse=True)
    return {"answer": ranking.answer, "cards": ranked}


if __name__ == "__main__":
    if sys.argv[1:2] == ["ingest"]:
        asyncio.run(ingest(use_ontology="--no-ontology" not in sys.argv))
    elif sys.argv[1:2] == ["ask"] and len(sys.argv) >= 4:
        async def _cli(pid: str, q: str) -> None:
            profile = await load_profile(pid)
            print("Profile from memory:\n" + profile.as_text())
            profile = profile.merge(await learn_from_message(pid, q))
            out = await ask(pid, q, profile)
            print("\nAnswer:\n" + out["answer"])
            for c in out["cards"][:5]:
                print(f"  {c['score']:.2f}  {c['advisor']} ({c['source_label']}): {c['advice']}\n        why: {c['why']}")
        asyncio.run(_cli(sys.argv[2], " ".join(sys.argv[3:])))
    else:
        sys.exit(__doc__)
