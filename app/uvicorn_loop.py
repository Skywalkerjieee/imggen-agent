"""Event-loop factories for Uvicorn configurations with async psycopg."""

import asyncio


def selector_event_loop() -> asyncio.AbstractEventLoop:
    """Create a selector loop compatible with psycopg async connections on Windows."""

    return asyncio.SelectorEventLoop()
