"""长期偏好进入真实图执行路径的回归测试，不访问外部服务。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.memory.models import MemoryItem
from app.memory.postgres import PostgresMemoryStore
from app.memory.preferences import reusable_text, select_preferences
from app.schemas import AgentRequest, RequestClassification
from app.services.agent_graph import build_graph, run_agent
from app.task_activity import activity_details

ANIMA = "text_to_image_anima_base_v1"
TURBO = "text_to_image_z_image_turbo"
ROUTE = f"当用户要求二次元（anime）画风生成图像时，默认使用 {ANIMA} 工作流进行生成。"
STYLE = "在使用 anima 工作流创建图像时，默认采用二次元插画风格。"
META = {
    "memory_schema_version": 3,
    "memory_scope": "user_preference",
    "source_kind": "extracted_preference",
}


def execute(message, *, workflow=None, enabled=True, failure=False):
    memory = SimpleNamespace(search=AsyncMock(), add=AsyncMock())
    memory.search.return_value = [
        MemoryItem(text=text, memory_type="semantic", metadata=meta)
        for text, meta in [
            (STYLE, {"source": "user"}),
            (ROUTE, META),
            (ROUTE, META),
            ("生成一张老照片", {}),
        ]
    ]
    if failure:
        memory.search.side_effect = RuntimeError("offline")
    llm = SimpleNamespace(classify_request=AsyncMock(), plan=AsyncMock())
    llm.classify_request.return_value = RequestClassification(
        intent="text_to_image",
        apply_saved_preferences=enabled,
    )
    # 故意返回另一个合法模型，验证 Planner 无法覆盖已确定的用户选择。
    llm.plan.return_value = {
        "intent": "text_to_image",
        "workflow": TURBO,
        "prompt": "a mountain hiker",
        "negative_prompt": "blur",
        "input_images": [],
        "requires_human_confirmation": False,
    }
    comfy = SimpleNamespace(submit=AsyncMock(return_value={"status": "planned"}))
    graph = build_graph(comfy, memory, llm=llm, allowed_workflows={ANIMA, TURBO})
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message=message,
                workflow=workflow,
                dry_run=True,
            ),
        )
    )
    assert not state["planner_error"]
    assert state["status"] == "planned"
    assert comfy.submit.await_args.kwargs["workflow_name"] == state["plan"]["workflow"]
    return state, llm.plan.await_args.kwargs, memory


@pytest.mark.parametrize(
    "message,source,count",
    [
        ("生成一张二次元风格插画，一位少女背着登山包登山", "preference", 2),
        ("生成动漫风格插画", "preference", 2),
        ("生成二次元风格插画，不要水印", "preference", 2),
        ("采用anima工作流创建图像，登山少女", "explicit", 1),
    ],
)
def test_directional_preferences_reach_planner_and_compiler(message, source, count):
    state, args, _ = execute(message)
    report = state["diagnostics"]["retrieval"]["preferences"]
    assert report["source"] == source
    assert report["workflow_style"]
    assert state["plan"]["content_prompt"] == "a mountain hiker, anime illustration"
    assert report["retained"] == len(args["semantic_memories"]) == count
    assert report["filtered"] == report["duplicates"] == 1
    assert args["available_workflows"] == [ANIMA]
    assert args["workflow"] == state["plan"]["workflow"] == ANIMA
    assert "anime illustration" in state["plan"]["prompt"]
    assert "masterpiece" in state["plan"]["quality_tags"]
    details = activity_details("retrieve_context", "completed", output=state)
    assert any(ANIMA in detail for detail in details)
    assert all(ROUTE not in detail and STYLE not in detail for detail in details)


@pytest.mark.parametrize(
    "message,workflow",
    [
        ("二次元插画", TURBO),
        ("请使用 Z-Image 生成二次元插画", None),
        ("写实摄影", None),
        ("不要二次元风格", None),
        ("不要二次元，画登山少女", None),
        ("使用 Z-Image 生成二次元风格，不要水印", None),
        ("不要使用anima，生成二次元风格", None),
        ("animal photo", None),
    ],
)
def test_unmatched_or_overridden_rules_are_not_sent_to_planner(message, workflow):
    state, args, _ = execute(message, workflow=workflow)
    assert state["plan"]["workflow"] == TURBO
    assert not args["semantic_memories"]
    assert state["preference_report"]["unmatched"] == 2


def test_explicit_workflow_does_not_force_conflicting_style():
    state, args, _ = execute("使用anima工作流生成写实照片")
    assert state["plan"]["workflow"] == ANIMA
    assert not args["semantic_memories"]
    assert "anime illustration" not in state["plan"]["prompt"]


def test_skip_and_outage_are_not_reported_as_empty_search():
    state, _, memory = execute("二次元插画", enabled=False)
    memory.search.assert_not_awaited()
    assert state["preference_report"]["status"] == "skipped"
    failed, _, _ = execute("二次元插画", failure=True)
    assert failed["preference_report"]["status"] == "failed"
    assert failed["plan"]["workflow"] == TURBO


def test_route_depends_on_installed_template_and_saved_target():
    item = {"text": ROUTE.replace(ANIMA, TURBO)}
    assert select_preferences([item], "二次元", {ANIMA}, None, 1)[1] is None
    assert select_preferences([item], "二次元", {ANIMA, TURBO}, None, 1)[1] == TURBO
    assert reusable_text(MemoryItem(text=STYLE, memory_type="semantic", metadata=META)) == STYLE
    assert (
        reusable_text(MemoryItem(text=STYLE, memory_type="semantic", metadata=META, enabled=False))
        is None
    )


@pytest.mark.parametrize("offline", [True, False])
def test_projection_outage_is_distinct_from_zero_candidates(monkeypatch, offline):
    projection = SimpleNamespace(search=AsyncMock(return_value=[]))
    if offline:
        projection.search.side_effect = RuntimeError("offline")
    db = MagicMock()
    monkeypatch.setattr("app.memory.postgres.ensure_database_user", lambda *_: "owner")
    monkeypatch.setattr("app.memory.postgres.MemoryRepository.search_owned", lambda *_a, **_k: [])
    store = PostgresMemoryStore(projection, lambda: lambda: db)
    report = {"status": "searched"}
    assert (
        asyncio.run(
            store.search_with_report(
                "anime",
                limit=1,
                memory_types=["semantic"],
                user_id="owner",
                report=report,
            )
        )
        == []
    )
    assert report["text_fallback"]
    if offline:
        assert report["status"] == "degraded"
        assert "projected" not in report
    else:
        assert report["status"] == "searched"
        assert report["projected"] == 0
