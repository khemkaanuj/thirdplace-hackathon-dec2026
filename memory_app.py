"""Tiny Cognee memory app: load two sample notes, then answer questions from memory.

Usage:
    python memory_app.py load
    python memory_app.py ask "your question"
    python memory_app.py load-file <path> <dataset>   # e.g. an Entire checkpoint excerpt

Each source goes into its own dataset so every answer can say where it came from.
Memory lives on disk (Cognee's local stores), so `ask` works in a fresh process.
"""

import asyncio
import os
import pathlib
import sys

# Answers should come from long-term memory only, not from earlier Q&A turns that
# Cognee's session cache would otherwise feed back in as "previous conversation".
os.environ.setdefault("CACHING", "false")
os.environ.setdefault("LITELLM_LOG", "ERROR")

SAMPLES = {
    "family_profile": pathlib.Path("samples/family_profile.md"),
    "advice_notes": pathlib.Path("samples/advice_note.md"),
}
EXTRA_DATASETS_FILE = pathlib.Path(".memory_datasets")  # local, gitignored
USAGE = 'Usage: python memory_app.py load | ask "your question" | load-file <path> <dataset>'


def known_datasets() -> list[str]:
    names = list(SAMPLES)
    if EXTRA_DATASETS_FILE.exists():
        names += [n for n in EXTRA_DATASETS_FILE.read_text().split() if n not in names]
    return names


async def remember_file(cognee, path: pathlib.Path, dataset: str) -> None:
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"{path} is empty")
    await cognee.remember(f"Source: {path.name}\n\n{text}", dataset_name=dataset)
    print(f"Loaded {path.name} -> dataset '{dataset}'")


async def load() -> None:
    import cognee

    missing = [str(p) for p in SAMPLES.values() if not p.exists()]
    if missing:
        sys.exit(f"Missing sample files: {', '.join(missing)}")
    for dataset, path in SAMPLES.items():
        await remember_file(cognee, path, dataset)
    print("Done. Memory is on disk; you can quit and run `ask` in a new process.")


async def load_file(path: pathlib.Path, dataset: str) -> None:
    import cognee

    if not path.exists():
        sys.exit(f"No such file: {path}")
    await remember_file(cognee, path, dataset)
    if dataset not in known_datasets():
        with EXTRA_DATASETS_FILE.open("a") as f:
            f.write(dataset + "\n")


SYSTEM_PROMPT = (
    "You answer a parent's question using only the memory excerpts given. Each excerpt "
    "is labelled with the dataset it came from. Combine them into one short, practical "
    "answer, and end with a line 'Sources: <dataset names you used>'. If the excerpts "
    "do not answer the question, say so."
)


def _text(entry) -> str:
    for field in ("answer", "text"):
        value = getattr(entry, field, None)
        if value:
            return value if isinstance(value, str) else str(value)
    return str(entry)


async def ask(question: str) -> None:
    import cognee
    from cognee.infrastructure.llm.LLMGateway import LLMGateway

    # Recall context from each dataset separately so the answer can name its sources.
    excerpts: dict[str, str] = {}
    for dataset in known_datasets():
        try:
            results = await cognee.recall(question, datasets=[dataset], only_context=True)
        except Exception as exc:  # e.g. this dataset was never loaded
            print(f"[{dataset}] skipped: {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        context = "\n".join(t for t in (_text(e).strip() for e in results or []) if t)
        if context:
            excerpts[dataset] = context

    if not excerpts:
        print("No memory matched that question. Did you run `python memory_app.py load` first?")
        return

    print("Memory used:")
    for dataset, context in excerpts.items():
        print(f"  - {dataset}: {len(context)} chars of graph context")
    labelled = "\n\n".join(f"### dataset: {d}\n{c}" for d, c in excerpts.items())
    answer = await LLMGateway.acreate_structured_output(
        text_input=f"Question: {question}\n\nMemory excerpts:\n{labelled}",
        system_prompt=SYSTEM_PROMPT,
        response_model=str,
    )
    print(f"\nAnswer:\n{answer}")


def main(argv: list[str]) -> None:
    command = argv[1] if len(argv) > 1 else ""
    if command == "load":
        asyncio.run(load())
    elif command == "ask":
        question = " ".join(argv[2:]).strip()
        if not question:
            sys.exit(USAGE)
        asyncio.run(ask(question))
    elif command == "load-file" and len(argv) == 4:
        asyncio.run(load_file(pathlib.Path(argv[2]), argv[3]))
    else:
        sys.exit(USAGE)


if __name__ == "__main__":
    main(sys.argv)
