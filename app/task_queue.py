"""Polling publisher for the PostgreSQL transactional outbox."""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select

from app.db.models import OutboxEvent

logger = logging.getLogger(__name__)


def dispatch_outbox_batch(
    factory,
    broker,
    limit: int = 50,
    *,
    event_ids: set[UUID] | None = None,
) -> int:
    now = datetime.now(UTC)
    published = 0
    with factory() as db:
        query = select(OutboxEvent).where(
            OutboxEvent.status == "pending",
            OutboxEvent.available_at <= now,
            or_(
                (
                    (OutboxEvent.aggregate_type == "task")
                    & OutboxEvent.event_type.in_(("agent.task.plan", "agent.task.resume"))
                ),
                (
                    (OutboxEvent.aggregate_type == "asset")
                    & (OutboxEvent.event_type == "asset.cleanup")
                ),
            ),
        )
        if event_ids is not None:
            query = query.where(OutboxEvent.id.in_(event_ids))
        events = list(
            db.scalars(
                query.order_by(OutboxEvent.available_at, OutboxEvent.created_at, OutboxEvent.id)
                .with_for_update(skip_locked=True)
                .limit(limit)
            )
        )
        for event in events:
            try:
                if event.aggregate_type == "asset":
                    broker.send_task(
                        "app.worker.cleanup_asset",
                        args=[str(event.id), str(event.aggregate_id)],
                        task_id=str(event.id),
                    )
                    event.status = "published"
                    event.attempts += 1
                    event.published_at = now
                    event.last_error = None
                    published += 1
                    continue
                broker.send_task(
                    "app.worker.execute_task",
                    args=[str(event.id), str(event.aggregate_id), dict(event.payload)],
                    task_id=str(event.id),
                )
            except _broker_connection_errors() as exc:
                event.attempts += 1
                event.available_at = now + timedelta(seconds=min(300, 2 ** min(event.attempts, 8)))
                event.last_error = type(exc).__name__[:200]
                logger.warning(
                    "Outbox publish deferred id=%s error=%s", event.id, type(exc).__name__
                )
            else:
                event.status = "published"
                event.attempts += 1
                event.published_at = now
                event.last_error = None
                published += 1
        db.commit()
    return published


def _broker_connection_errors() -> tuple[type[BaseException], ...]:
    try:
        from kombu.exceptions import OperationalError
    except ImportError:  # pragma: no cover - Celery installation provides Kombu
        return (ConnectionError, TimeoutError)
    return (OperationalError, ConnectionError, TimeoutError)


def run_dispatcher(poll_seconds: float = 1.0) -> None:
    from app.config import get_settings
    from app.db.session import create_database_engine, create_session_factory
    from app.worker import celery_app

    settings = get_settings()
    if not settings.p0_database_url or not settings.p0_redis_url:
        raise RuntimeError("P0_DATABASE_URL and P0_REDIS_URL are required for the dispatcher")
    engine = create_database_engine(settings.p0_database_url)
    try:
        factory = create_session_factory(engine)
        while True:
            dispatch_outbox_batch(factory, celery_app)
            time.sleep(poll_seconds)
    finally:
        engine.dispose()


if __name__ == "__main__":
    run_dispatcher()
