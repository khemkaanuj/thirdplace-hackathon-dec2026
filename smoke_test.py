"""Tiny Cognee remember/recall smoke test."""
import asyncio
import cognee

async def main():
    await cognee.remember(
        "Maya is 4 years old. She refuses to sleep unless her stuffed rabbit Bun is in the bed.",
        dataset_name="smoke_test",
    )
    answer = await cognee.recall("What does Maya need in order to fall asleep?", datasets=["smoke_test"])
    print("RECALL:", answer)

asyncio.run(main())
