"""Turn raw parent conversations into paraphrased "advice cards".

Each card holds one piece of advice plus what we can infer about the parent who
gave it (values, beliefs, parenting style, location, child's age, constraints).
Only the cards are committed; the raw chat and forum text stays in data/ and is
never printed.

Usage:
    python cards.py extract      # data/*.txt -> cards/advice_cards.jsonl
"""

import asyncio
import csv
import json
import os
import pathlib
import sys

from pydantic import BaseModel, Field

os.environ.setdefault("LITELLM_LOG", "ERROR")

REPO_ROOT = pathlib.Path(__file__).resolve().parent
DATA = REPO_ROOT / "data"
CARDS_FILE = REPO_ROOT / "cards" / "advice_cards.jsonl"

SOURCES = {
    # dataset name in Cognee -> raw file in data/ (gitignored)
    "fremont_moms_chat": DATA / "anonymized_chat_scrubbed.txt",
    "reddit_new_parents": DATA / "Reddit 700 lines_scrubbed.txt",
}
SOURCE_LABEL = {
    "fremont_moms_chat": "Fremont moms' WhatsApp group (2024)",
    "reddit_new_parents": "Reddit new-parent forum",
}


class AdvisorTraits(BaseModel):
    values: list[str] = Field(default_factory=list, description="e.g. natural remedies, evidence-based, gentle parenting, frugal")
    beliefs: list[str] = Field(default_factory=list, description="e.g. co-sleeping is safe, sleep training is fine")
    parenting_style: str = Field("", description="e.g. attachment, structured/routine, free-range, unknown")
    location: str = Field("", description="city/region or culture if stated or strongly implied, else empty")
    child_age: str = Field("", description="age or stage of the advisor's child, e.g. '4 months', 'toddler', 'pregnant'")
    constraints: list[str] = Field(default_factory=list, description="e.g. working parent, twins, budget, no family nearby")
    confidence: float = Field(0.5, description="0-1, how sure you are about these traits")


class AdviceCard(BaseModel):
    advisor: str = Field(description="The pseudonym exactly as written in the text (e.g. 'Mom D' or a username). Never invent a real name.")
    topic: str = Field(description="one or two words: sleep, feeding, teething, solids, daycare, health, potty, behavior, gear, activities, postpartum, other")
    question: str = Field(description="the parent question this advice answers, paraphrased in one sentence")
    advice: str = Field(description="the advice paraphrased in your own words, 1-2 sentences, no quotes, no names of people")
    traits: AdvisorTraits


class CardBatch(BaseModel):
    cards: list[AdviceCard]


EXTRACT_PROMPT = (
    "You read an excerpt of real parent conversations (names are already pseudonyms). "
    "Find concrete pieces of parenting advice, tips or recommendations that one parent gives "
    "(answers, experiences that imply a recommendation). Skip greetings, logistics and chit-chat. "
    "For each, write an advice card: paraphrase in your own words (never copy sentences), keep the "
    "advisor pseudonym exactly as written, and infer the advisor's values, beliefs, parenting style, "
    "location, child's age and constraints from anything they say in the excerpt. Leave a field empty "
    "when there is no evidence. Return at most 6 of the most useful cards; return an empty list if none."
)


def chat_chunks(path: pathlib.Path, size: int = 110) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return ["\n".join(lines[i : i + size]) for i in range(0, len(lines), size)]


def reddit_chunks(path: pathlib.Path, size: int = 35) -> list[str]:
    with path.open(encoding="utf-8") as f:
        rows = [r for r in csv.reader(f) if len(r) >= 5][1:]
    chunks = []
    for i in range(0, len(rows), size):
        part = rows[i : i + size]
        chunks.append("\n\n".join(f"[{r[3]}] {r[0] or 'anon'}: {r[2]} {r[4]}".strip() for r in part))
    return chunks


async def extract() -> None:
    from cognee.infrastructure.llm.LLMGateway import LLMGateway

    jobs = []
    for dataset, path in SOURCES.items():
        if not path.exists():
            sys.exit(f"Missing {path.relative_to(REPO_ROOT)} (raw data stays local, see README)")
        chunks = chat_chunks(path) if dataset == "fremont_moms_chat" else reddit_chunks(path)
        jobs += [(dataset, i, c) for i, c in enumerate(chunks)]

    sem = asyncio.Semaphore(6)

    async def run(dataset: str, i: int, chunk: str):
        async with sem:
            try:
                batch = await LLMGateway.acreate_structured_output(
                    text_input=chunk, system_prompt=EXTRACT_PROMPT, response_model=CardBatch
                )
                return dataset, i, batch.cards, True
            except Exception as exc:  # reported below; the run then refuses to overwrite the file
                print(f"  {dataset} chunk {i}: failed ({type(exc).__name__})", file=sys.stderr)
                return dataset, i, [], False

    print(f"Extracting cards from {len(jobs)} chunks...")
    results = await asyncio.gather(*(run(*j) for j in jobs))

    failed = [(d, i) for d, i, cards, ok in results if not ok]
    if failed:  # keep the existing cards rather than overwrite them with a partial run
        sys.exit(f"{len(failed)} of {len(jobs)} chunks failed ({failed[:5]}...); left {CARDS_FILE.name} untouched")
    results = [(d, i, cards) for d, i, cards, _ in results]
    CARDS_FILE.parent.mkdir(exist_ok=True)
    n = 0
    tmp = CARDS_FILE.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as out:
        for dataset, i, cards in sorted(results, key=lambda r: (r[0], r[1])):
            for card in cards:
                n += 1
                record = {"id": f"{dataset[:2]}-{n:04d}", "source": dataset, **card.model_dump()}
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
    tmp.replace(CARDS_FILE)
    print(f"Wrote {n} cards to {CARDS_FILE.relative_to(REPO_ROOT)}")


def load_unsafe_ids() -> set[str]:
    """Cards held back from answers after a safety review (cards/unsafe_cards.json).
    Card ids depend on extraction order, so rerunning `extract` means rerunning the safety review."""
    path = REPO_ROOT / "cards" / "unsafe_cards.json"
    return {u["card_id"] for u in json.loads(path.read_text())} if path.exists() else set()


def load_cards() -> list[dict]:
    if not CARDS_FILE.exists():
        return []
    return [json.loads(line) for line in CARDS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]


def card_to_text(card: dict) -> str:
    """The text we remember in Cognee: one small document per card, id first so
    recalled chunks can be traced back to the card."""
    t = card["traits"]
    return (
        f"Advice card {card['id']}\n"
        f"Source: {SOURCE_LABEL.get(card['source'], card['source'])}\n"
        f"Advisor: {card['advisor']}\n"
        f"Topic: {card['topic']}\n"
        f"Question: {card['question']}\n"
        f"Advice: {card['advice']}\n"
        f"Advisor values: {', '.join(t['values']) or 'unknown'}\n"
        f"Advisor beliefs: {', '.join(t['beliefs']) or 'unknown'}\n"
        f"Parenting style: {t['parenting_style'] or 'unknown'}\n"
        f"Location: {t['location'] or 'unknown'}\n"
        f"Advisor's child age: {t['child_age'] or 'unknown'}\n"
        f"Constraints: {', '.join(t['constraints']) or 'none stated'}\n"
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["extract"]:
        asyncio.run(extract())
    else:
        sys.exit(__doc__)
