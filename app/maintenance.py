"""Preview-first asset expiration and orphan-object maintenance commands."""

from __future__ import annotations

import argparse
import hashlib
from datetime import UTC, datetime, timedelta

from app.config import get_settings
from app.db.repositories import AssetRepository, OutboxRepository, transaction
from app.db.session import create_database_engine, create_session_factory
from app.object_store import ObjectStoreError, build_object_store


def expire_assets(*, apply: bool = False, batch_size: int = 500) -> int:
    settings = get_settings()
    if not settings.p0_database_url:
        raise RuntimeError("P0_DATABASE_URL is required")
    engine = create_database_engine(settings.p0_database_url)
    try:
        factory = create_session_factory(engine)
        with transaction(factory) as db:
            expired = AssetRepository(db).list_expired(now=datetime.now(UTC), limit=batch_size)
            if apply:
                assets = AssetRepository(db)
                outbox = OutboxRepository(db)
                for item in expired:
                    assets.mark_deleted(item.user_id, item.id)
                    outbox.enqueue(
                        event_type="asset.cleanup",
                        aggregate_type="asset",
                        aggregate_id=item.id,
                        payload={"asset_id": str(item.id)},
                        deduplication_key=f"asset:{item.id}:cleanup",
                    )
        print(f"expired_assets={len(expired)} mode={'apply' if apply else 'preview'}")
        return len(expired)
    finally:
        engine.dispose()


def scan_orphans(*, apply: bool = False, grace_hours: int = 24) -> int:
    settings = get_settings()
    if not settings.p0_database_url:
        raise RuntimeError("P0_DATABASE_URL is required")
    store = build_object_store(settings)
    if store is None:
        raise RuntimeError("Object storage is not configured")
    engine = create_database_engine(settings.p0_database_url)
    try:
        factory = create_session_factory(engine)
        with factory() as db:
            known_keys = AssetRepository(db).list_all_object_keys()
        cutoff = datetime.now(UTC) - timedelta(hours=grace_hours)
        orphan_keys = []
        for key in store.list_keys("assets/"):
            if key in known_keys:
                continue
            try:
                stat = store.head(key)
            except ObjectStoreError:
                continue
            modified_at = stat.modified_at
            if modified_at is None:
                continue
            if modified_at.tzinfo is None:
                modified_at = modified_at.replace(tzinfo=UTC)
            if modified_at <= cutoff:
                orphan_keys.append(key)
        if apply:
            for key in orphan_keys:
                store.delete(key)
        hashes = [hashlib.sha256(key.encode()).hexdigest()[:12] for key in orphan_keys[:10]]
        print(
            f"orphan_objects={len(orphan_keys)} mode={'apply' if apply else 'preview'} "
            f"key_hashes={','.join(hashes)}"
        )
        return len(orphan_keys)
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    expire = subparsers.add_parser("expire-assets")
    expire.add_argument("--apply", action="store_true")
    expire.add_argument("--batch-size", type=int, default=500)
    orphans = subparsers.add_parser("scan-orphans")
    orphans.add_argument("--apply", action="store_true")
    orphans.add_argument("--grace-hours", type=int, default=24)
    args = parser.parse_args()
    if args.command == "expire-assets":
        if args.batch_size < 1 or args.batch_size > 5000:
            parser.error("--batch-size must be between 1 and 5000")
        expire_assets(apply=args.apply, batch_size=args.batch_size)
    else:
        if args.grace_hours < 1 or args.grace_hours > 8760:
            parser.error("--grace-hours must be between 1 and 8760")
        scan_orphans(apply=args.apply, grace_hours=args.grace_hours)


if __name__ == "__main__":
    main()
