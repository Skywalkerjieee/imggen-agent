from uuid import NAMESPACE_URL, uuid5


def postgres_checkpoint_connection_string(database_url: str) -> str:
    """Convert the SQLAlchemy psycopg URL to a libpq URL accepted by LangGraph."""

    prefix = "postgresql+psycopg://"
    if not database_url.startswith(prefix):
        raise ValueError("PostgreSQL checkpoint URL must use postgresql+psycopg://")
    return "postgresql://" + database_url[len(prefix) :]


def checkpoint_thread_id(user_id: str, session_id: str) -> str:
    """Map public session IDs to stable, collision-resistant per-user threads."""

    user_namespace = uuid5(NAMESPACE_URL, f"imggen-agent:user:{user_id}")
    return str(uuid5(user_namespace, session_id))


def checkpoint_config(user_id: str, session_id: str) -> dict[str, dict[str, str]]:
    return {"configurable": {"thread_id": checkpoint_thread_id(user_id, session_id)}}
