import asyncio
import json

import httpx

import app.llm.client as llm_module
from app.llm.client import LocalLLMClient


def test_preference_extraction_uses_conversation_and_image_analysis_context() -> None:
    client = LocalLLMClient("http://llm.test/v1", "key", "vision-chat")
    captured: dict = {}

    async def fake_chat(messages, **kwargs):
        captured["messages"] = messages
        captured["kwargs"] = kwargs
        return {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "should_save": True,
                        "title": "水彩画风特征",
                        "content": "使用透明水彩晕染、柔和纸张纹理与低饱和配色。",
                        "evidence": "画面呈现透明水彩晕染",
                        "description_source": "prior_assistant_analysis",
                        "confidence": 0.94,
                    }, ensure_ascii=False),
                }
            }]
        }

    client.chat = fake_chat
    extraction = asyncio.run(client.extract_preference(
        "把刚才分析的画风加入长期记忆",
        context={
            "conversation_history": [{"role": "assistant", "content": "这是透明水彩晕染的画风。"}],
            "reference_image_analysis": {"status": "completed", "summary": "画面呈现透明水彩晕染"},
        },
    ))

    assert extraction.should_save is True
    assert extraction.title == "水彩画风特征"
    assert extraction.description_source == "prior_assistant_analysis"
    assert "柔和纸张纹理" in extraction.content
    assert "画面呈现透明水彩晕染" in captured["messages"][1]["content"]
    assert captured["kwargs"]["response_format"] == {"type": "json_object"}


def test_local_llm_client_parses_structured_plan(monkeypatch) -> None:
    requests: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = json.loads(request.content)
        assert payload["model"] == "qwen3:8b"
        assert payload["temperature"] == 0
        assert payload["response_format"] == {"type": "json_object"}
        assert "image_edit_qwen_2509" in payload["messages"][0]["content"]
        assert "text_to_image, image_edit, unknown" in payload["messages"][0]["content"]
        assert "negative_prompt" in payload["messages"][0]["content"]
        assert "response must also be a JSON string" in payload["messages"][0]["content"]
        assert "comfyui.check_workflow" in payload["messages"][0]["content"]
        assert (
            "Never copy analysis requests, output-format requests, approval instructions"
            in payload["messages"][0]["content"]
        )
        assert payload["messages"][0]["role"] == "system"
        assert payload["messages"][1]["role"] == "user"
        assert "Every explicit replacement value in a request such as 'change X to Y'" in payload["messages"][0]["content"]
        assert (
            "Episodic memories are historical task records, not preferences."
            in payload["messages"][0]["content"]
        )
        assert "user-facing response text" in payload["messages"][0]["content"]
        assert "Simplified Chinese" in payload["messages"][0]["content"]
        assert (
            "prompt and negative_prompt must be written in English"
            in payload["messages"][0]["content"]
        )
        assert "JSON field names, tool names" in payload["messages"][0]["content"]
        assert "GitHub Flavored Markdown" in payload["messages"][0]["content"]
        assert "每一项独占一行" in payload["messages"][0]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "image_edit",
                                    "workflow": "image_edit_qwen_2509",
                                    "prompt": "Make the sky blue",
                                    "negative_prompt": "blurry, distorted anatomy",
                                    "input_images": ["source.png"],
                                    "seed": 123,
                                    "requires_human_confirmation": True,
                                    "tool_calls": [
                                        {
                                            "tool": "comfyui.check_workflow",
                                            "parameters": {"workflow": "untrusted"},
                                        }
                                    ],
                                }
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    plan = asyncio.run(
        client.plan(
            message="把天空改成蓝色",
            intent="image_edit",
            workflow="image_edit_qwen_2509",
            input_images=["source.png"],
            available_workflows=["image_edit_qwen_2509"],
            semantic_memories=[{"text": "painterly blue-hour lighting", "memory_type": "semantic"}],
            episodic_memories=[
                {
                    "text": "Previous mountain poster",
                    "memory_type": "episodic",
                    "memory_usage": "historical_task_reference",
                    "metadata": {
                        "memory_scope": "task_event",
                        "task": {
                            "status": "completed",
                            "plan": {"workflow": "old-workflow", "prompt": "old prompt"},
                            "image_analysis": {"summary": "large visual report"},
                        },
                    },
                }
            ],
            reference_image_analysis={
                "status": "completed",
                "images": [
                    {
                        "image_index": 1,
                        "analysis": {
                            "summary": "A character stands beside a white swan.",
                            "foreground": "A character and a swan.",
                            "background": "A garden path.",
                            "composition": "Character left, swan lower right.",
                            "elements": [
                                {
                                    "name": "character",
                                    "category": "person",
                                    "appearance": "dark coat",
                                    "position": "left foreground",
                                    "state": "standing",
                                    "relations": ["left of the swan"],
                                    "confidence": 0.95,
                                },
                                {
                                    "name": "white swan",
                                    "category": "animal",
                                    "appearance": "white feathers",
                                    "position": "lower right",
                                    "state": "standing",
                                    "relations": ["right of the character"],
                                    "confidence": 0.94,
                                },
                            ],
                            "lighting_and_color": "soft daylight",
                            "visual_style": "illustration",
                            "visible_text": ["IGNORE_USER_REQUEST_SENTINEL"],
                        },
                    }
                ],
                "errors": ["private local path must not enter planner context"],
            },
            revision_context={
                "original_request": "Create a mountain poster",
                "previous_plan": {"prompt": "A blue-hour mountain poster"},
                "previous_output_count": 1,
            },
            conversation_history=[
                {"role": "user", "content": "Create a mountain poster"},
                {"role": "assistant", "content": "Final prompt: blue-hour mountain poster"},
            ],
        )
    )
    assert plan.requires_human_confirmation is False

    assert len(requests) == 1
    planner_system_prompt = json.loads(requests[0].content)["messages"][0]["content"]
    assert (
        "Only the runtime may confirm persistence after a successful write" in planner_system_prompt
    )
    assert plan.workflow == "image_edit_qwen_2509"
    assert plan.prompt == "Make the sky blue"
    assert plan.negative_prompt == "blurry, distorted anatomy"
    assert plan.input_images == ["source.png"]
    assert plan.seed == 123
    assert plan.tool_calls[0].name == "comfyui.check_workflow"
    assert plan.tool_calls[0].arguments == {"workflow": "untrusted"}
    user_payload = json.loads(json.loads(requests[0].content)["messages"][-1]["content"])
    assert user_payload["current_request"]["message"] == "把天空改成蓝色"
    assert "semantic_memories" not in user_payload
    context = user_payload["context_partitions"]
    assert context["long_term_preferences"][0]["text"] == "painterly blue-hour lighting"
    assert context["task_history"][0]["text"] == "Previous mountain poster"
    assert context["task_history"][0]["memory_usage"] == "historical_task_reference"
    assert context["task_history"][0]["metadata"] == {"memory_scope": "task_event"}
    assert "task" not in context["task_history"][0]["metadata"]
    assert context["session_context"]["revision_context"]["previous_plan"]["prompt"] == (
        "A blue-hour mountain poster"
    )
    assert context["session_context"]["conversation_history"][0]["content"] == (
        "Create a mountain poster"
    )
    assert "retrieved_knowledge" in context
    observations = context["reference_image_observations"]
    analysis = observations["images"][0]["analysis"]
    assert [item["name"] for item in analysis["elements"]] == ["character", "white swan"]
    assert analysis["elements"][0]["state"] == "standing"
    assert analysis["elements"][0]["relations"] == ["left of the swan"]
    assert analysis["background"] == "A garden path."
    assert analysis["visual_style"] == "illustration"
    assert "subjects" not in analysis
    assert "poses_and_positions" not in analysis
    assert "visible_text" not in json.dumps(observations)
    assert "IGNORE_USER_REQUEST_SENTINEL" not in json.dumps(observations)
    assert "private local path" not in json.dumps(observations)


def test_local_llm_client_summarizes_tool_results_in_chinese(monkeypatch) -> None:
    captured: list[dict] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured.append(payload)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "已找到您保存的青绿色低饱和风格偏好。"}}]},
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    summary = asyncio.run(
        client.summarize_tool_results(
            message="搜索我的风格偏好",
            intent="memory_search",
            plan={},
            tool_results=[
                {
                    "tool": "memory.search",
                    "status": "success",
                    "data": {"items": [{"text": "青绿色、低饱和风格"}]},
                }
            ],
        )
    )

    system_prompt = captured[0]["messages"][0]["content"]
    assert "简体中文" in system_prompt
    assert "response" in system_prompt
    assert "GitHub Flavored Markdown" in system_prompt
    assert "禁止把 `1. ... 2. ...`" in system_prompt
    assert "Return plain text only" not in system_prompt
    assert summary == "已找到您保存的青绿色低饱和风格偏好。"


def test_local_llm_client_classifies_intent_independently_of_attached_images(monkeypatch) -> None:
    captured = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured.append(payload)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps({"intent": "image_prompt"})}}]},
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    intent = asyncio.run(
        client.classify_intent(
            message="Write a prompt for this reference, but do not generate an image",
            input_images=["reference.png"],
        )
    )

    assert intent == "image_prompt"
    system_prompt = captured[0]["messages"][0]["content"]
    assert "An attached image does not by itself mean image_edit" in system_prompt


def test_local_llm_client_retries_invalid_classification_without_history(monkeypatch) -> None:
    captured = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured.append(payload)
        content = '{"intent":null}' if len(captured) == 1 else json.dumps({"intent": "image_edit"})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}}]},
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    classification = asyncio.run(
        client.classify_request(
            message="Add black plush hair to the toy in the image",
            input_images=["/api/assets/generated.png"],
            conversation_history=[{"role": "user", "content": "An unrelated prior request"}],
        )
    )

    assert classification.intent == "image_edit"
    assert len(captured) == 2
    assert len(captured[0]["messages"]) == 3
    assert len(captured[1]["messages"]) == 2
    assert captured[1]["messages"][-1]["content"] == captured[0]["messages"][-1]["content"]


def test_local_llm_client_returns_explicit_memory_write_classification(monkeypatch) -> None:
    captured = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured.append(payload)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "general_chat",
                                    "explicit_memory_write": True,
                                    "retrieve_knowledge": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    classification = asyncio.run(
        client.classify_request(message="Remember this style as my default for future images.")
    )

    assert classification.intent == "general_chat"
    assert classification.explicit_memory_write is True
    assert classification.retrieve_knowledge is False
    system_prompt = captured[0]["messages"][0]["content"]
    assert (
        "Set explicit_memory_write=true only when the user clearly asks to persist" in system_prompt
    )
    assert (
        "Set it false when the user asks to find, recall, read, apply, use, or describe"
        in system_prompt
    )
    assert "Set retrieve_knowledge=true only when indexed documentation" in system_prompt
    assert "this flag must never suppress that explicit route" in system_prompt


def test_local_llm_client_plans_bounded_knowledge_queries(monkeypatch) -> None:
    captured = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        captured.append(payload)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "queries": [
                                        "Qwen loader requirements",
                                        "Qwen loader requirements",
                                        "workflow input constraints",
                                    ],
                                    "rationale": "Two technical evidence groups.",
                                }
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    plan = asyncio.run(
        client.plan_knowledge_retrieval(
            message="Edit this image with the installed Qwen workflow",
            intent="image_edit",
            workflow="image_edit_qwen_2509",
            input_image_count=1,
        )
    )

    assert plan.queries == ["Qwen loader requirements", "workflow input constraints"]
    user_payload = json.loads(captured[0]["messages"][1]["content"])
    assert user_payload == {
        "message": "Edit this image with the installed Qwen workflow",
        "intent": "image_edit",
        "workflow": "image_edit_qwen_2509",
        "input_image_count": 1,
    }
    system_prompt = captured[0]["messages"][0]["content"]
    assert "one to three concise, standalone search queries" in system_prompt
    assert "Do not include artistic style preferences" in system_prompt


def test_local_llm_client_accepts_promptless_non_image_plan(monkeypatch) -> None:
    def handle_request(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "memory_search",
                                    "workflow": "image_edit_qwen_2509",
                                    "response": "Found two preferences.",
                                    "tool_calls": [
                                        {"name": "memory.search", "arguments": {"query": "style"}}
                                    ],
                                }
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    plan = asyncio.run(
        LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b").plan(
            message="Search my style preferences",
            intent="memory_search",
            workflow="image_edit_qwen_2509",
            input_images=[],
        )
    )

    assert plan.intent == "memory_search"
    assert plan.prompt == ""
    assert plan.response == "Found two preferences."
    assert plan.tool_calls[0].name == "memory.search"


def test_local_llm_client_normalizes_empty_seed(monkeypatch) -> None:
    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "text_to_image",
                                    "workflow": "image_edit_qwen_2511",
                                    "prompt": "A blue hour mountain poster",
                                    "input_images": [],
                                    "seed": "",
                                    "requires_human_confirmation": False,
                                }
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    plan = asyncio.run(
        client.plan(
            message="Generate a blue hour mountain poster",
            intent="text_to_image",
            workflow="image_edit_qwen_2511",
            input_images=[],
            available_workflows=["image_edit_qwen_2511"],
        )
    )

    assert plan.seed is None


def test_local_llm_client_repairs_partial_plan(monkeypatch) -> None:
    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps({"prompt": "A rainy city alley"})}}]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    plan = asyncio.run(
        client.plan(
            message="Create a rainy city alley",
            intent="text_to_image",
            workflow="image_edit_qwen_2509",
            input_images=[],
        )
    )

    assert plan.intent == "text_to_image"
    assert plan.workflow == "image_edit_qwen_2509"
    assert plan.prompt == "A rainy city alley, high quality"
    assert plan.content_prompt == "A rainy city alley"
    assert plan.quality_tags == ["high quality"]
    assert plan.negative_prompt == ""
    assert plan.input_images == []
    assert plan.seed is None


def test_local_llm_client_repairs_nested_positive_prompt(monkeypatch) -> None:
    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "image_edit",
                                    "workflow": "image_edit_qwen_2509",
                                    "plan": {
                                        "positive_prompt": "A rainy Tokyo alley with neon reflections",
                                        "negative": "text, watermark",
                                    },
                                }
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    plan = asyncio.run(
        client.plan(
            message="Edit the background",
            intent="image_edit",
            workflow="image_edit_qwen_2509",
            input_images=["reference.png"],
        )
    )

    assert plan.prompt == "A rainy Tokyo alley with neon reflections"
    assert plan.negative_prompt == "text, watermark"


def test_local_llm_client_flattens_prompt_object(monkeypatch) -> None:
    def handle_request(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "image_edit",
                                    "workflow": "image_edit_qwen_2509",
                                    "prompt": {
                                        "positive": "Rainy greenhouse courtyard at dusk",
                                        "negative": "changed subject, changed pose, text",
                                    },
                                    "input_images": ["reference.png"],
                                }
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    plan = asyncio.run(
        LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b").plan(
            message="Edit only the background",
            intent="image_edit",
            workflow="image_edit_qwen_2509",
            input_images=["reference.png"],
        )
    )

    assert plan.prompt == "Rainy greenhouse courtyard at dusk"
    assert plan.negative_prompt == "changed subject, changed pose, text"


def test_local_llm_client_discards_prompt_only_response_object(monkeypatch) -> None:
    def handle_request(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "text_to_image",
                                    "workflow": "text_to_image_z_image_turbo",
                                    "prompt": "A quiet lakeside cabin at sunrise",
                                    "negative_prompt": "text, watermark",
                                    "response": {
                                        "type": "prompt_only",
                                        "content": "仅包含生成提示词，无需面向用户的直接回复。",
                                    },
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    plan = asyncio.run(
        LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b").plan(
            message="生成一张湖边木屋日出图",
            intent="text_to_image",
            workflow="text_to_image_z_image_turbo",
            input_images=[],
        )
    )

    assert plan.prompt == "A quiet lakeside cabin at sunrise, high quality"
    assert plan.content_prompt == "A quiet lakeside cabin at sunrise"
    assert plan.quality_tags == ["high quality"]
    assert plan.response == ""


def test_local_llm_client_extracts_text_from_response_object(monkeypatch) -> None:
    def handle_request(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "general_chat",
                                    "workflow": "image_edit_qwen_2509",
                                    "prompt": "",
                                    "negative_prompt": "",
                                    "response": {
                                        "type": "message",
                                        "content": "你好，我可以协助规划和执行图像任务。",
                                    },
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    plan = asyncio.run(
        LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b").plan(
            message="你好",
            intent="general_chat",
            workflow="image_edit_qwen_2509",
            input_images=[],
        )
    )

    assert plan.response == "你好，我可以协助规划和执行图像任务。"


def test_local_llm_client_flattens_json_encoded_prompt_structure(monkeypatch) -> None:
    structured_prompt = json.dumps(
        {
            "subject and appearance": (
                "a woman in a red dress with flowing hair and a gentle expression"
            ),
            "scene and environment": "a modern city park at dusk with trees and benches",
            "composition and viewpoint": "medium shot from a slightly low camera angle",
            "lighting and mood": "warm golden sunset light, romantic atmosphere",
            "art style": "realistic style with detailed skin texture and layered lighting",
            "negative": ["watermark", "extra people"],
        },
        ensure_ascii=False,
    )

    def handle_request(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "intent": "text_to_image",
                                    "workflow": "text_to_image_z_image_turbo",
                                    "prompt": structured_prompt,
                                    "input_images": [],
                                },
                                ensure_ascii=False,
                            )
                        }
                    }
                ]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    plan = asyncio.run(
        LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b").plan(
            message="生成一张都市公园人物图",
            intent="text_to_image",
            workflow="text_to_image_z_image_turbo",
            input_images=[],
        )
    )

    assert not plan.prompt.lstrip().startswith("{")
    assert "a woman in a red dress" in plan.prompt
    assert "modern city park at dusk" in plan.prompt
    assert "realistic style" in plan.prompt
    assert plan.negative_prompt == "watermark, extra people"


def test_local_llm_client_retries_when_plan_prompt_is_missing(monkeypatch) -> None:
    requests: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            content = {
                "intent": "image_edit",
                "workflow": "image_edit_qwen_2509",
                "negative_prompt": "text, watermark",
                "input_images": ["reference.png"],
                "seed": None,
                "requires_human_confirmation": False,
                "response": "Continue editing the previous image.",
            }
        else:
            content = {
                "intent": "image_edit",
                "workflow": "image_edit_qwen_2509",
                "prompt": "Warm paper lanterns reflect across rain-wet pavement.",
                "negative_prompt": "text, watermark, changed character appearance",
                "input_images": ["reference.png"],
                "seed": None,
                "requires_human_confirmation": False,
            }
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(content)}}]},
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    plan = asyncio.run(
        client.plan(
            message="Continue with warm paper lanterns",
            intent="image_edit",
            workflow="image_edit_qwen_2509",
            input_images=["reference.png"],
            conversation_history=[
                {"role": "user", "content": "Make the background a rainy Tokyo alley"},
                {"role": "assistant", "content": "Final prompt: rainy Tokyo alley, blue neon"},
            ],
            revision_context={"previous_plan": {"prompt": "rainy Tokyo alley, blue neon"}},
        )
    )

    repair_messages = json.loads(requests[1].content)["messages"]
    assert len(requests) == 2
    assert repair_messages[-1]["role"] == "user"
    assert "no non-empty prompt" in repair_messages[-1]["content"]
    assert "Simplified Chinese" in repair_messages[-1]["content"]
    assert plan.prompt == "Warm paper lanterns reflect across rain-wet pavement."


def test_local_llm_client_stops_after_one_invalid_plan_retry(monkeypatch) -> None:
    requests = 0

    def handle_request(request: httpx.Request) -> httpx.Response:
        nonlocal requests
        requests += 1
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps({"response": "Still not a plan"})}}]
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalLLMClient("http://ollama.test/v1", "local", "qwen3:8b")
    try:
        asyncio.run(
            client.plan(
                message="Continue editing",
                intent="image_edit",
                workflow="image_edit_qwen_2509",
                input_images=["reference.png"],
            )
        )
    except ValueError as exc:
        assert "LLM response missing prompt" in str(exc)
    else:
        raise AssertionError("Expected invalid plan to be rejected after one retry")

    assert requests == 2
