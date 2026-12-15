"""One-off ingestion of the advice cards into Cognee (the "curator" step).

Datasets
    fremont_moms_chat, reddit_new_parents   advice cards, one dataset per source
    parent_<id>                              written at runtime by the agents in agents.py

Run this with the MCP server stopped (it opens Cognee's database directly):
    python memory.py ingest      # cards -> Cognee, grounded in ontology/parenting.owl
"""

import asyncio
import os
import pathlib
import sys

os.environ.setdefault("CACHING", "false")
os.environ.setdefault("LITELLM_LOG", "ERROR")

from cards import SOURCES, card_to_text, load_cards  # noqa: E402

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



if __name__ == "__main__":
    if sys.argv[1:2] == ["ingest"]:
        asyncio.run(ingest(use_ontology="--no-ontology" not in sys.argv))
    else:
        sys.exit(__doc__)
