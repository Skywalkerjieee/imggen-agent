import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.api.assets_routes import MemoryCreate, MemoryUpdate
from app.api.routes import _prepare_turn, delete_memory, organize_memory, search_memory
from app.memory.store import InMemoryMemoryStore, MemoryItem
from app.schemas import AgentRequest, MemoryDeleteRequest, MemoryOrganizeRequest
from app.security.principal import RequestPrincipal

LOCAL_PRINCIPAL = RequestPrincipal("local-user")


def test_structured_memory_request_models_keep_legacy_text_compatibility() -> None:
    structured = MemoryCreate(title="画风", content="透明水彩与低饱和配色")
    legacy = MemoryCreate(text="透明水彩与低饱和配色")
    update = MemoryUpdate(title="新标题", content="更新后的详细描述")

    assert (structured.title, structured.content) == ("画风", "透明水彩与低饱和配色")
    assert legacy.title == legacy.content[:60]
    assert legacy.content == "透明水彩与低饱和配色"
    assert update.model_fields_set == {"title", "content"}


def test_prepare_turn_builds_revision_context_without_output_images() -> None:
    class SnapshotGraph:
        async def aget_state(self, _config):
            return type("Snapshot", (), {
                "values": {
                    "status": "completed",
                    "request": AgentRequest(
                        message="Write a desert night train prompt",
                        session_id="session-1",
                    ).model_dump(),
                    "plan": {
                        "intent": "image_prompt",
                        "workflow": "image_edit_qwen_2509",
                        "prompt": "A night train crossing a desert under purple moonlight",
                        "negative_prompt": "",
                        "input_images": [],
                        "seed": None,
                    },
                    "output_images": [],
                    "user_id": "local-user",
                }
            })()

    request, revision = asyncio.run(
        _prepare_turn(
            SnapshotGraph(),
            AgentRequest(
                message="Continue with the previous prompt and change only the weather",
                session_id="session-1",
            ),
        )
    )

    assert request.session_id == "session-1"
    assert revision["previous_plan"]["prompt"].startswith("A night train")
    assert revision["previous_output_count"] == 0


def test_prepare_turn_ignores_generic_reference_to_previous_chat_plan() -> None:
    class SnapshotGraph:
        async def aget_state(self, _config):
            return type("Snapshot", (), {
                "values": {
                    "status": "completed",
                    "request": AgentRequest(
                        message="本次会话的临时校验词是 CTX-BOB。",
                        session_id="session-chat",
                    ).model_dump(),
                    "plan": {
                        "intent": "general_chat",
                        "workflow": "image_edit_qwen_2509",
                        "prompt": "",
                        "negative_prompt": "",
                        "input_images": [],
                        "seed": None,
                    },
                    "output_images": [],
                    "user_id": "local-user",
                }
            })()

    request, revision = asyncio.run(
        _prepare_turn(
            SnapshotGraph(),
            AgentRequest(
                message="刚才的临时校验词是什么？",
                session_id="session-chat",
            ),
        )
    )

    assert revision is None
    assert request.input_images == []
    assert request.workflow is None


def test_memory_api_search_filters_and_delete() -> None:
    async def run():
        store = InMemoryMemoryStore()
        await store.add(
            MemoryItem(
                text="rainy Tokyo alley task",
                memory_type="episodic",
                session_id="session-a",
                id="memory-a",
                user_id="local-user",
            )
        )
        await store.add(
            MemoryItem(
                text="rainy Tokyo alley task",
                memory_type="episodic",
                session_id="session-b",
                id="memory-b",
                user_id="local-user",
            )
        )
        await store.add(
            MemoryItem(
                text="rainy Tokyo alley task",
                memory_type="episodic",
                session_id="session-a",
                id="memory-alice",
                user_id="alice",
            )
        )
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(memory_store=store)))
        searched = await search_memory(
            request,
            LOCAL_PRINCIPAL,
            query="rainy Tokyo",
            limit=10,
            memory_type="episodic",
            session_id="session-a",
            kind=None,
        )
        deleted = await delete_memory(
            MemoryDeleteRequest(session_id="session-a", memory_type="episodic"),
            request,
            LOCAL_PRINCIPAL,
        )
        other_user_record = await store.search(
            "rainy Tokyo", memory_types=["episodic"], user_id="alice"
        )
        return searched, deleted, other_user_record

    searched, deleted, other_user_record = asyncio.run(run())
    assert len(searched["items"]) == 1
    assert searched["items"][0]["id"] == "memory-a"
    assert searched["items"][0]["relevance_score"] is not None
    assert deleted == {"deleted": 1}
    assert [item.id for item in other_user_record] == ["memory-alice"]


def test_memory_delete_requires_a_filter() -> None:
    with pytest.raises(ValidationError, match="deletion filter"):
        MemoryDeleteRequest()

    with pytest.raises(ValidationError, match="user_id"):
        MemoryDeleteRequest(memory_id="memory-a", user_id="alice")


def test_memory_organize_requires_confirmation_and_only_merges_semantic_records() -> None:
    async def run():
        store = InMemoryMemoryStore()
        store._items.extend(
            [
                MemoryItem(text="blue, cinematic anime style", memory_type="semantic", id="pref-a", user_id="local-user"),
                MemoryItem(text="Blue cinematic anime style", memory_type="semantic", id="pref-b", user_id="local-user"),
                MemoryItem(text="same task", memory_type="episodic", id="task-a", user_id="local-user"),
                MemoryItem(text="same task", memory_type="episodic", id="task-b", user_id="local-user"),
                MemoryItem(text="blue cinematic anime style", memory_type="semantic", id="pref-other", user_id="alice"),
            ]
        )
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(memory_store=store)))
        preview = await organize_memory(MemoryOrganizeRequest(), request, LOCAL_PRINCIPAL)
        before = len(store._items)
        applied = await organize_memory(
            MemoryOrganizeRequest(confirmed=True), request, LOCAL_PRINCIPAL
        )
        remaining_semantic = await store.search("blue", memory_types=["semantic"], user_id="local-user")
        remaining_episodic = await store.search("same task", memory_types=["episodic"], user_id="local-user")
        other_semantic = await store.search("blue", memory_types=["semantic"], user_id="alice")
        return preview, before, applied, remaining_semantic, remaining_episodic, other_semantic

    preview, before, applied, semantic, episodic, other_semantic = asyncio.run(run())
    assert preview["mode"] == "preview"
    assert len(preview["groups"]) == 1
    assert preview["scanned"] == 2
    assert before == 5
    assert applied["removed_records"] == 1
    assert len(semantic) == 1
    assert len(episodic) == 2
    assert len(other_semantic) == 1
