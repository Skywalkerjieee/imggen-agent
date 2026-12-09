from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence
from typing import Any

from app.config import get_settings

MEMORY_FILTER_INDEXES = ("user_id", "session_id", "memory_type", "kind", "id")


def _schema_data_type(value: Any) -> str | None:
    data_type = (
        value.get("data_type") if isinstance(value, dict) else getattr(value, "data_type", None)
    )
    return getattr(data_type, "value", data_type)


async def ensure_memory_payload_indexes(client: Any, collection: str, *, apply: bool = False):
    """Preview or create keyword indexes used by memory filters."""
    info = await client.get_collection(collection_name=collection)
    schema = info.payload_schema or {}
    existing, missing = [], []
    for field in MEMORY_FILTER_INDEXES:
        field_info = schema.get(field)
        if field_info is None:
            missing.append(field)
            continue
        data_type = _schema_data_type(field_info)
        if data_type != "keyword":
            raise ValueError(f"Payload index for {field!r} must be keyword, found {data_type!r}")
        existing.append(field)

    created = []
    if apply:
        from qdrant_client.http import models

        for field in missing:
            await client.create_payload_index(
                collection_name=collection,
                field_name=field,
                field_schema=models.PayloadSchemaType.KEYWORD,
                wait=True,
            )
            created.append(field)
    return {"existing": existing, "missing": missing, "created": created, "applied": apply}


async def _run(args: argparse.Namespace) -> None:
    from qdrant_client import AsyncQdrantClient

    settings = get_settings()
    collection = args.collection or settings.qdrant_collection
    if args.apply and args.confirm_collection != collection:
        raise ValueError("--apply requires --confirm-collection to exactly match the collection")
    if not args.apply and args.confirm_collection is not None:
        raise ValueError("--confirm-collection is only valid with --apply")

    client = AsyncQdrantClient(url=args.url or settings.qdrant_url)
    try:
        if not await client.collection_exists(collection):
            raise RuntimeError(f"Qdrant collection does not exist: {collection}")
        result = await ensure_memory_payload_indexes(client, collection, apply=args.apply)
        mode = "applied" if args.apply else "preview"
        print(
            f"{mode}: collection={collection}, existing={result['existing']}, missing={result['missing']}, created={result['created']}"
        )
        if not args.apply:
            print(
                "No schema was changed. Re-run with --apply and --confirm-collection to create indexes."
            )
    finally:
        await client.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Preview or create Qdrant payload indexes used by memory filters."
    )
    parser.add_argument("--collection", help="Defaults to QDRANT_COLLECTION")
    parser.add_argument("--url", help="Defaults to QDRANT_URL")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true", help="Inspect only; this is the default")
    mode.add_argument("--apply", action="store_true", help="Create missing keyword indexes")
    parser.add_argument(
        "--confirm-collection",
        help="Must exactly match the selected collection when --apply is used",
    )
    args = parser.parse_args(argv)
    try:
        asyncio.run(_run(args))
    except (RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
