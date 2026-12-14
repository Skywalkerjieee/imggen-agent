import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

from app.api.product_routes import _task_payload
from app.db.models import Task
from app.task_activity import activity_message, append_activity, make_activity
from app.worker import _history_owner_uuid, _invoke


def test_history_owner_uuid_skips_local_principals_and_accepts_uuid_users() -> None:
    user_id = uuid4()

    assert _history_owner_uuid("local-user") is None
    assert _history_owner_uuid(str(user_id)) == user_id


def test_activity_summarizes_intent_plan_and_review_results() -> None:
    assert activity_message(
        "classify_intent",
        "completed",
        output={"intent": "image_edit", "intent_classifier": "llm"},
    ) == "意图识别：图像编辑（模型识别）。"
    assert activity_message(
        "plan_task",
        "completed",
        output={"plan": {"planner": "llm", "workflow": "image_edit_qwen_2509"}},
    ) == "计划已生成：模型规划，工作流 image_edit_qwen_2509。"
    review_message = activity_message(
        "review_task",
        "completed",
        output={"plan_review": {"status": "repaired", "repairs": ["workflow"]}},
    )
    assert review_message == "执行参数校验：已自动修正，修正 1 项。"
    review_activity = make_activity("review_task", "completed")
    assert (review_activity["stage"], review_activity["phase"]) == ("review_task", "completed")


def test_activity_includes_bounded_plan_artifacts_and_tool_statuses() -> None:
    plan_activity = make_activity(
        "plan_task",
        "completed",
        output={
            "plan": {
                "prompt": "A ceramic cup in a sunlit spring garden",
                "workflow": "image_edit_qwen_2509",
                "tool_calls": [{"name": "comfyui.check_workflow"}, {"name": "comfyui.submit"}],
            }
        },
    )
    review_activity = make_activity(
        "review_task",
        "completed",
        output={
            "plan": {
                "prompt": "Reviewed prompt",
                "workflow": "image_edit_qwen_2509",
                "tool_calls": [{"name": "comfyui.check_workflow"}],
            },
            "plan_review": {"status": "repaired", "repairs": ["workflow_aligned"]},
        },
    )
    tool_activity = make_activity(
        "call_comfyui",
        "completed",
        output={
            "tool_call_results": [
                {"tool": "comfyui.check_workflow", "status": "success", "data": {"private": "omit"}},
                {"tool": "comfyui.submit", "status": "skipped"},
            ]
        },
    )

    assert plan_activity["details"] == [
        "本轮提示词：A ceramic cup in a sunlit spring garden",
        "工作流：image_edit_qwen_2509",
        "执行工具：comfyui.check_workflow、comfyui.submit",
    ]
    assert review_activity["details"] == [
        "工作流：image_edit_qwen_2509",
        "执行工具校验：comfyui.check_workflow",
        "参数校验调整：workflow_aligned",
    ]
    assert tool_activity["details"] == [
        "工具结果：comfyui.check_workflow（成功）",
        "工具结果：comfyui.submit（跳过）",
    ]
    assert "private" not in str(tool_activity)


def test_activity_deduplicates_nested_callbacks_but_keeps_later_retries() -> None:
    result: dict = {}
    started = make_activity("call_comfyui", "started", intent="text_to_image")
    append_activity(result, started)
    append_activity(result, {**started, "occurred_at": datetime.now(UTC).isoformat()})
    append_activity(result, make_activity("call_comfyui", "completed", intent="text_to_image"))
    append_activity(result, make_activity("call_comfyui", "started", intent="text_to_image"))

    assert [item["phase"] for item in result["activity"]] == [
        "started",
        "completed",
        "started",
    ]


def test_task_payload_exposes_persisted_activity_and_generation_state() -> None:
    task = Task(
        id=uuid4(),
        user_id=uuid4(),
        session_id=uuid4(),
        status="running",
        request_data={"message": "生成一张图片"},
        result_data={
            "intent": "text_to_image",
            "stage": "call_comfyui",
            "activity": [
                make_activity(
                    "plan_task",
                    "completed",
                    output={
                        "plan": {
                            "prompt": "Rewritten image prompt",
                            "workflow": "text_to_image_z_image_turbo",
                            "tool_calls": [{"name": "comfyui.submit"}],
                        }
                    },
                ),
                make_activity("comfyui_submitted", "completed"),
            ],
            "image_generation": {"status": "running", "prompt_id": "prompt-1"},
        },
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )

    payload = _task_payload(task)

    assert payload["intent"] == "text_to_image"
    assert payload["activity"][0]["details"] == [
        "本轮提示词：Rewritten image prompt",
        "工作流：text_to_image_z_image_turbo",
        "执行工具：comfyui.submit",
    ]
    assert payload["activity"][1]["message"] == "图像生成已开始。"
    assert payload["image_generation"] == {"status": "running", "prompt_id": "prompt-1"}


def test_worker_records_started_and_completed_graph_stages(monkeypatch) -> None:
    recorded = []

    class Graph:
        async def astream_events(self, _graph_input, *, config, version):
            assert config == {"configurable": {"thread_id": "session-1"}}
            assert version == "v2"
            yield {
                "event": "on_chain_start",
                "name": "classify_intent",
                "metadata": {"langgraph_node": "classify_intent"},
            }
            yield {
                "event": "on_chain_end",
                "name": "classify_intent",
                "metadata": {"langgraph_node": "classify_intent"},
                "data": {"output": {"intent": "general_chat", "intent_classifier": "llm"}},
            }
            yield {
                "event": "on_chain_start",
                "name": "nested_runnable",
                "metadata": {"langgraph_node": "plan_task"},
            }
            yield {
                "event": "on_chain_end",
                "name": "plan_task",
                "metadata": {"langgraph_node": "plan_task"},
                "data": {"output": {"plan": {"planner": "llm"}}},
            }

        async def aget_state(self, _config):
            return SimpleNamespace(values={"status": "completed"})

    def record(_factory, _task_id, stage, **kwargs):
        recorded.append((stage, kwargs["phase"], kwargs.get("intent")))

    monkeypatch.setattr("app.worker._progress", record)
    app = SimpleNamespace(
        state=SimpleNamespace(agent_graph=Graph(), db_session_factory=object())
    )

    state = asyncio.run(
        _invoke(
            app,
            app.state.agent_graph,
            uuid4(),
            uuid4(),
            {},
            {"configurable": {"thread_id": "session-1"}},
        )
    )

    assert state == {"status": "completed"}
    assert recorded == [
        ("classify_intent", "started", None),
        ("classify_intent", "completed", "general_chat"),
        ("plan_task", "completed", "general_chat"),
    ]
