"""Rebuild the Qdrant memory projection from PostgreSQL-authoritative records."""

from __future__ import annotations

import asyncio
from collections import defaultdict

from sqlalchemy import select

from app.config import get_settings
from app.db.models import MemoryRecord
from app.db.session import create_database_engine, create_session_factory
from app.memory.factory import build_memory_store
from app.memory.postgres import _as_item


async def rebuild() -> int:
    settings = get_settings()
    if not settings.p0_database_url:
        raise RuntimeError("P0_DATABASE_URL is required")
    if settings.memory_backend != "qdrant":
        raise RuntimeError("MEMORY_BACKEND=qdrant is required to rebuild the projection")

    engine = create_database_engine(settings.p0_database_url)
    projection = build_memory_store(settings)
    try:
        factory = create_session_factory(engine)
        with factory() as db:
            records = list(db.scalars(select(MemoryRecord).order_by(MemoryRecord.id)))
        owners: dict[str, list[MemoryRecord]] = defaultdict(list)
        for record in records:
            external_user_id = (record.memory_metadata or {}).get("external_user_id")
            owners[external_user_id or str(record.user_id)].append(record)

        for external_user_id, owner_records in owners.items():
            for memory_type in ("working", "episodic", "semantic", "perceptual"):
                await projection.delete(memory_type=memory_type, user_id=external_user_id)
            for record in owner_records:
                await projection.add(_as_item(record, external_user_id))
        print(f"memory_projection_records={len(records)} owners={len(owners)}")
        return len(records)
    finally:
        close = getattr(projection, "close", None)
        if close is not None:
            await close()
        engine.dispose()


if __name__ == "__main__":
    asyncio.run(rebuild())
