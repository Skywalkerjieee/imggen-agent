from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from typing import Any

from app.config import get_settings


async def assign_legacy_owner(
    client: Any,
    collection: str,
    user_id: str,
    *,
    apply: bool = False,
    batch_size: int = 256,
) -> dict[str, int | bool]:
    """Preview or assign ownerless legacy memory points to one explicit user."""
    if not user_id.strip():
        raise ValueError("user_id must not be blank")
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")

    scanned = 0
    legacy_ids = []
    offset = None
    while True:
        points, offset = await client.scroll(
            collection_name=collection,
            limit=batch_size,
            offset=offset,
            with_payload=True,
            with_vectors=False,
        )
        for point in points:
            scanned += 1
            payload = point.payload or {}
            owner = payload.get("user_id")
            if not isinstance(owner, str) or not owner.strip():
                legacy_ids.append(point.id)
        if offset is None:
            break

    if apply:
        for start in range(0, len(legacy_ids), batch_size):
            await client.set_payload(
                collection_name=collection,
                payload={"user_id": user_id},
                points=legacy_ids[start : start + batch_size],
                wait=True,
            )
    return {
        "scanned": scanned,
        "ownerless": len(legacy_ids),
        "assigned": len(legacy_ids) if apply else 0,
        "applied": apply,
    }


async def _run(args: argparse.Namespace) -> None:
    from qdrant_client import AsyncQdrantClient

    settings = get_settings()
    collection = args.collection or settings.qdrant_collection
    client = AsyncQdrantClient(url=args.url or settings.qdrant_url)
    try:
        if not await client.collection_exists(collection):
            raise RuntimeError(f"Qdrant collection does not exist: {collection}")
        result = await assign_legacy_owner(
            client,
            collection,
            args.user_id,
            apply=args.apply,
        )
        mode = "applied" if args.apply else "preview"
        print(
            f"{mode}: scanned={result['scanned']}, "
            f"ownerless={result['ownerless']}, assigned={result['assigned']}"
        )
        if not args.apply:
            print("No data was changed. Re-run with --apply and --confirm-user-id to migrate.")
    finally:
        await client.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Preview or migrate Qdrant memories without an owner field."
    )
    parser.add_argument("--user-id", required=True, help="The explicit owner to assign")
    parser.add_argument("--collection", help="Defaults to QDRANT_COLLECTION")
    parser.add_argument("--url", help="Defaults to QDRANT_URL")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="Scan only; this is the default")
    mode.add_argument(
        "--apply", action="store_true", help="Write the selected owner to legacy records"
    )
    parser.add_argument(
        "--confirm-user-id",
        help="Must exactly match --user-id when --apply is selected",
    )
    args = parser.parse_args(argv)
    if args.apply and args.confirm_user_id != args.user_id:
        parser.error("--apply requires --confirm-user-id to exactly match --user-id")
    if not args.apply and args.confirm_user_id is not None:
        parser.error("--confirm-user-id is only valid with --apply")
    asyncio.run(_run(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
