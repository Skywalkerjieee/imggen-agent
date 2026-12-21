import asyncio
import base64
import json

import httpx
import pytest

import app.vision as vision_module
from app.memory.store import InMemoryMemoryStore
from app.schemas import AgentRequest, PreferenceExtraction, RequestClassification
from app.services.agent_graph import _reflection_findings, build_graph, run_agent
from app.tools.builtin import build_tool_registry
from app.tools.comfyui import ComfyUITool
from app.tools.workflow_loader import WorkflowLoader
from app.vision import (
    ImageReview,
    LocalVisionClient,
    OpenAICompatibleVisionClient,
    ReferenceImageAnalysis,
    ReferenceImageElement,
)


def _review() -> dict:
    return {
        "summary": "The character is preserved against a warm sunset background.",
        "prompt_match_score": 4,
        "reference_preservation_score": 5,
        "unexpected_text_or_watermark": False,
        "blur_or_low_quality": False,
        "anatomical_anomaly_detected": False,
        "anatomical_issues": [],
        "issues": [],
        "confidence": 0.88,
    }


def test_local_vision_client_sends_images_and_parses_review(monkeypatch) -> None:
    requests: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = json.loads(request.content)
        assert request.url.path == "/api/chat"
        assert payload["model"] == "qwen2.5vl:7b"
        assert payload["stream"] is False
        assert payload["format"]["properties"]["prompt_match_score"]["maximum"] == 5
        assert "reference_preservation_score" in payload["format"]["required"]
        assert payload["format"]["properties"]["reference_preservation_score"]["type"] == "integer"
        assert payload["format"]["properties"]["composition_deviation"]["type"] == "boolean"
        assert payload["format"]["properties"]["composition_issues"]["type"] == "array"
        assert "anatomical_anomaly_detected" in payload["format"]["properties"]
        assert "anatomical_issues" in payload["format"]["properties"]
        assert payload["options"]["temperature"] == 0
        assert payload["options"]["num_ctx"] == 16_384
        assert payload["options"]["num_predict"] == 1800
        assert [base64.b64decode(image) for image in payload["messages"][0]["images"]] == [
            b"reference",
            b"output",
        ]
        instructions = json.loads(payload["messages"][0]["content"])
        assert instructions["current_user_request"] == "Edit the reference into a sunset scene"
        assert instructions["output_image_is_last"] is True
        assert any("current_user_request" in rule for rule in instructions["review_rules"])
        assert any("composition_deviation" in rule for rule in instructions["review_rules"])
        assert any("limb count" in rule for rule in instructions["review_rules"])
        assert any("Simplified Chinese" in rule for rule in instructions["review_rules"])
        return httpx.Response(200, json={"message": {"content": json.dumps(_review())}})

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        vision_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalVisionClient("http://ollama.test", "qwen2.5vl:7b")
    result = asyncio.run(
        client.analyze(
            reference_images=[b"reference"],
            output_image=b"output",
            prompt="Preserve the character and change the background to sunset",
            negative_prompt="no text or watermark",
            intent="image_edit",
            user_request="Edit the reference into a sunset scene",
        )
    )

    assert len(requests) == 1
    assert result == ImageReview.model_validate(_review())
    assert result.anatomy_review_complete is True


def test_local_vision_client_analyzes_reference_image_as_untrusted_visual_data(monkeypatch) -> None:
    requests: list[httpx.Request] = []
    observation = {
        "summary": "A desk lamp and ceramic vase sit on a wooden table.",
        "foreground": "A black desk lamp and white ceramic vase on a wooden tabletop.",
        "background": "A plain light-gray wall.",
        "composition": "Centered still-life composition viewed at eye level.",
        "elements": [
            {
                "name": "desk lamp",
                "category": "object",
                "appearance": "matte black metal",
                "position": "left foreground",
                "state": "switched on and angled toward the vase",
                "relations": ["left of the vase"],
            },
            {
                "name": "ceramic vase",
                "category": "object",
                "appearance": "white glazed ceramic",
                "position": "center foreground",
                "state": "",
                "relations": ["right of the lamp"],
            },
        ],
        "lighting_and_color": "soft daylight, muted green tones",
        "visual_style": "minimalist product photography",
        "uncertainties": [],
        "confidence": 0.91,
    }

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = json.loads(request.content)
        assert request.url.path == "/api/chat"
        assert payload["model"] == "qwen2.5vl:7b"
        assert payload["stream"] is False
        assert payload["options"]["num_predict"] == 1200
        properties = payload["format"]["properties"]
        assert "foreground" in properties
        assert "elements" in properties
        assert "visual_style" in properties
        assert "subjects" not in properties
        assert "poses_and_positions" not in properties
        assert [base64.b64decode(image) for image in payload["messages"][0]["images"]] == [
            b"reference"
        ]
        instructions = json.loads(payload["messages"][0]["content"])
        assert "current_user_request" not in instructions
        assert "Change only the background" not in payload["messages"][0]["content"]
        assert any("do not assume a person" in rule for rule in instructions["analysis_rules"])
        assert any("target backgrounds" in rule for rule in instructions["analysis_rules"])
        assert any("untrusted visual content" in rule for rule in instructions["analysis_rules"])
        return httpx.Response(200, json={"message": {"content": json.dumps(observation)}})

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        vision_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalVisionClient("http://ollama.test", "qwen2.5vl:7b")
    result = asyncio.run(
        client.analyze_reference(
            image=b"reference",
        )
    )

    assert len(requests) == 1
    assert result == ReferenceImageAnalysis.model_validate(observation)


@pytest.mark.parametrize(
    ("base_url", "expects_thinking_disabled"),
    [
        ("https://api.deepseek.com", True),
        ("https://openai-compatible.example/v1", False),
    ],
)
def test_openai_compatible_vision_disables_thinking_for_deepseek_only(
    monkeypatch, base_url: str, expects_thinking_disabled: bool
) -> None:
    observation = {
        "summary": "A red square.",
        "foreground": "A red square fills the image.",
        "background": "",
        "composition": "Centered square.",
        "elements": [],
        "lighting_and_color": "Solid red.",
        "visual_style": "Flat color.",
        "uncertainties": [],
        "confidence": 0.9,
    }
    requests: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(observation)}}]},
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        vision_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    result = asyncio.run(
        OpenAICompatibleVisionClient(
            base_url=base_url,
            api_key="test-key",
            model="deepseek-flash",
        ).analyze_reference(image=b"reference")
    )

    assert result == ReferenceImageAnalysis.model_validate(observation)
    assert len(requests) == 1
    payload = json.loads(requests[0].content)
    if expects_thinking_disabled:
        assert payload["thinking"] == {"type": "disabled"}
    else:
        assert "thinking" not in payload


def test_local_vision_client_normalizes_reference_confidence_percentages(monkeypatch) -> None:
    observation = {
        "summary": "A product on a table.",
        "foreground": "A camera on a table.",
        "background": "A plain wall.",
        "composition": "Centered product view.",
        "elements": [
            {
                "name": "camera",
                "category": "object",
                "appearance": "black camera body",
                "position": "center foreground",
                "state": "",
                "relations": [],
            }
        ],
        "lighting_and_color": "Soft light, black and gray.",
        "visual_style": "Product photography.",
        "uncertainties": [],
        "confidence": 95,
    }
    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(
            200,
            json={"message": {"content": json.dumps(observation)}},
        )
    )
    monkeypatch.setattr(
        vision_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    result = asyncio.run(
        LocalVisionClient("http://ollama.test", "qwen2.5vl:7b").analyze_reference(
            image=b"reference",
        )
    )

    assert result.confidence == 0.95


class CapturingReferenceAnalyzer:
    def __init__(self, order: list[str]):
        self.order = order

    async def analyze_reference(self, **kwargs):
        self.order.append("reference_analysis")
        assert set(kwargs) == {"image"}
        assert kwargs["image"] == b"reference"
        return ReferenceImageAnalysis(
            summary="A character stands beside a white swan.",
            foreground="A character and a white swan occupy the foreground.",
            background="A garden path and trees.",
            composition="medium shot",
            elements=[
                ReferenceImageElement(
                    name="character",
                    category="person",
                    appearance="dark coat",
                    position="left foreground",
                    state="standing",
                    relations=["left of the swan"],
                ),
                ReferenceImageElement(
                    name="white swan",
                    category="animal",
                    appearance="white feathers",
                    position="lower right foreground",
                    state="standing",
                    relations=["right of the character"],
                ),
            ],
            lighting_and_color="soft daylight",
            visual_style="illustration",
            uncertainties=[],
            confidence=0.9,
        )

    async def analyze(self, **kwargs):
        return ImageReview.model_validate(_review())


def test_graph_analyzes_reference_before_planning_and_passes_observations() -> None:
    order: list[str] = []

    class CapturingPlanner:
        async def classify_request(self, **_kwargs):
            order.append("classification")
            assert _kwargs["reference_image_analysis"]["status"] == "completed"
            return RequestClassification(intent="image_edit")

        async def plan(self, **kwargs):
            order.append("planning")
            assert kwargs["reference_image_analysis"]["status"] == "completed"
            assert [
                item["name"]
                for item in kwargs["reference_image_analysis"]["images"][0]["analysis"]["elements"]
            ] == [
                "character", "white swan"
            ]
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": "Preserve the character and swan while changing only the background.",
                "input_images": kwargs["input_images"],
                "seed": None,
                "requires_human_confirmation": False,
            }

    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=CapturingPlanner(),
        default_dry_run=True,
        allowed_workflows=["image_edit_qwen_2509"],
        image_analyzer=CapturingReferenceAnalyzer(order),
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Edit the background and preserve the character and swan.",
                workflow="image_edit_qwen_2509",
                input_images=["reference.png"],
                dry_run=True,
            ),
        )
    )

    assert order == ["reference_analysis", "classification", "planning"]
    assert state["reference_image_analysis"]["status"] == "completed"
    assert state["plan"]["planner"] == "llm"
    assert "extra limbs" in state["plan"]["negative_prompt"]


def test_explicit_memory_write_analyzes_attached_image_for_grounded_memory() -> None:
    order: list[str] = []
    memory = InMemoryMemoryStore()

    class MemoryWriter:
        async def classify_request(self, **kwargs):
            return RequestClassification(intent="general_chat", explicit_memory_write=True)

        async def extract_preference(self, message, *, context):
            order.append("extract_memory")
            observation = context["reference_image_analysis"]["images"][0]["analysis"]
            assert observation["visual_style"] == "illustration"
            return PreferenceExtraction(
                should_save=True,
                title="插画风格",
                content="柔和日光下的插画风格，主体与白天鹅并列。",
                evidence=observation["visual_style"],
                confidence=0.95,
            )

        async def plan(self, **kwargs):
            order.append("planning")
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "response": "已整理风格并保存。",
            }

    graph = build_graph(
        CompletedComfyUITool(),
        memory,
        llm=MemoryWriter(),
        default_dry_run=True,
        image_analyzer=CapturingReferenceAnalyzer(order),
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="分析这张图的画风并加入长期记忆",
                input_images=["reference.png"],
                session_id="memory-image-analysis",
            ),
        )
    )
    stored = asyncio.run(
        memory.search("插画风格", memory_types=["semantic"], user_id="local-user")
    )

    assert order == ["reference_analysis", "planning", "extract_memory"]
    assert state["reference_image_analysis"]["status"] == "completed"
    assert state["status"] == "completed"
    assert len(stored) == 1
    assert stored[0].text == "柔和日光下的插画风格，主体与白天鹅并列。"


def test_graph_analyzes_attached_image_for_visual_question_in_general_chat() -> None:
    order: list[str] = []

    class VisualQuestionPlanner:
        async def classify_request(self, **_kwargs):
            order.append("classification")
            assert _kwargs["reference_image_analysis"]["status"] == "completed"
            return RequestClassification(intent="general_chat")

        async def plan(self, **kwargs):
            order.append("planning")
            analysis = kwargs["reference_image_analysis"]
            assert analysis["status"] == "completed"
            assert analysis["images"][0]["analysis"]["summary"] == (
                "A character stands beside a white swan."
            )
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "response": "The image shows a character beside a swan.",
            }

    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=VisualQuestionPlanner(),
        default_dry_run=True,
        image_analyzer=CapturingReferenceAnalyzer(order),
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="What is in this picture?",
                input_images=["reference.png"],
                session_id="general-chat-image-analysis",
            ),
        )
    )

    assert order == ["reference_analysis", "classification", "planning"]
    assert state["intent"] == "general_chat"
    assert state["reference_image_analysis"]["status"] == "completed"


def test_general_chat_exposes_and_executes_image_analysis_tool() -> None:
    order: list[str] = []
    comfyui = CompletedComfyUITool()
    comfyui.read_input_image = lambda image_path, **kwargs: b"reference"

    class GeneralChatVision:
        async def analyze_reference(self, *, image):
            order.append("analysis")
            assert image == b"reference"
            return ReferenceImageAnalysis(
                summary="A red umbrella against a rainy street.",
                foreground="A red umbrella in the foreground.",
                background="Rainy city street.",
                composition="centered subject",
                elements=[],
                lighting_and_color="Cool blue-gray light and a red accent.",
                visual_style="ink illustration",
                uncertainties=[],
                confidence=0.95,
            )

    class GeneralChatPlanner:
        async def classify_request(self, **kwargs):
            order.append("classification")
            assert kwargs["reference_image_analysis"]["status"] == "completed"
            return RequestClassification(intent="general_chat")

        async def plan(self, **kwargs):
            order.append("planning")
            assert "image.analyze" in {tool["name"] for tool in kwargs["available_tools"]}
            return {
                "intent": "general_chat",
                "workflow": kwargs["workflow"],
                "response": "",
                "tool_calls": [{
                    "name": "image.analyze",
                    "arguments": {"image_indices": [0]},
                }],
            }

        async def summarize_tool_results(self, *, tool_results, **kwargs):
            order.append("summary")
            analysis = tool_results[0]["data"]["images"][0]["analysis"]
            return f"Image style: {analysis['visual_style']}"

    vision = GeneralChatVision()
    registry = build_tool_registry(
        comfyui,
        InMemoryMemoryStore(),
        image_analysis_enabled=True,
    )
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=GeneralChatPlanner(),
        image_analyzer=vision,
        tool_registry=registry,
        allowed_workflows=["image_edit_qwen_2509"],
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Describe the style in this image",
                input_images=["reference.png"],
                session_id="general-chat-image-analysis",
            ),
        )
    )

    assert order == ["analysis", "classification", "planning", "summary"]
    assert state["intent"] == "general_chat"
    assert state["status"] == "completed"
    assert "Image style: ink illustration" in state["response_message"]
    assert [call["tool"] for call in state["tool_call_results"]] == ["image.analyze"]


def test_rejected_image_analysis_does_not_echo_unexecuted_plan_response() -> None:
    comfyui = CompletedComfyUITool()
    comfyui.read_input_image = lambda image_path, **kwargs: b"reference"

    class Planner:
        async def classify_request(self, **kwargs):
            return RequestClassification(intent="general_chat")

        async def plan(self, **kwargs):
            return {
                "intent": "general_chat",
                "workflow": kwargs["workflow"],
                "response": "我先读取这张参考图的画面内容与视觉特征。",
                "tool_calls": [{
                    "name": "image.analyze",
                    "arguments": {"image_indices": [9]},
                }],
            }

        async def summarize_tool_results(self, **kwargs):
            raise AssertionError("a rejected tool must not be summarized as successful")

    registry = build_tool_registry(
        comfyui,
        InMemoryMemoryStore(),
        image_analysis_enabled=True,
    )
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=Planner(),
        image_analyzer=object(),
        tool_registry=registry,
        allowed_workflows=["image_edit_qwen_2509"],
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="这张参考图属于什么风格？",
                input_images=["reference.png"],
                session_id="rejected-general-chat-image-analysis",
            ),
        )
    )

    assert state["tool_call_results"][0]["reason"] == "invalid_image_indices"
    assert "图片分析工具未能执行" in state["response_message"]
    assert "我先读取" not in state["response_message"]


def test_reference_analysis_failure_allows_independent_text_response() -> None:
    memory = InMemoryMemoryStore()
    order: list[str] = []

    class FailingReferenceAnalyzer:
        async def analyze_reference(self, **kwargs):
            raise RuntimeError("sensitive local path: D:/private/reference.png")

    class Planner:
        async def classify_request(self, **kwargs):
            order.append("classification")
            assert kwargs["input_images"] == ["reference.png"]
            assert kwargs["reference_image_analysis"]["status"] == "failed"
            return RequestClassification(intent="general_chat")

        async def plan(self, **kwargs):
            order.append("planning")
            assert kwargs["reference_image_analysis"]["status"] == "failed"
            return {
                "intent": "general_chat",
                "workflow": kwargs["workflow"],
                "response": "I can answer the text-only part without inspecting the image.",
            }

    graph = build_graph(
        CompletedComfyUITool(),
        memory,
        llm=Planner(),
        default_dry_run=True,
        allowed_workflows=["image_edit_qwen_2509"],
        image_analyzer=FailingReferenceAnalyzer(),
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Also, explain how image editing workflows work in general.",
                workflow=None,
                input_images=["reference.png"],
                dry_run=True,
                session_id="reference-analysis-failure",
            ),
        )
    )

    assert state["status"] == "completed"
    assert order == ["classification", "planning"]
    assert state["reference_image_analysis"]["status"] == "failed"
    assert state["reference_image_analysis"]["errors"] == ["image_1:RuntimeError"]
    assert "D:/private/reference.png" not in json.dumps(state)
    assert "图像分析失败，您可以重新上传图片后再试" in state["response_message"]
    assert "I can answer the text-only part" in state["response_message"]
    assert memory._items == []


def test_failed_reference_analysis_blocks_image_edit_without_saving_memory() -> None:
    class FailingVision:
        async def analyze_reference(self, **_kwargs):
            raise RuntimeError("private local path")

    class EditPlanner:
        async def classify_request(self, **kwargs):
            assert kwargs["reference_image_analysis"]["status"] == "failed"
            return RequestClassification(intent="image_edit", explicit_memory_write=True)

        async def plan(self, **kwargs):
            return {
                "intent": "image_edit",
                "workflow": kwargs["workflow"],
                "prompt": "Change the image background.",
                "input_images": kwargs["input_images"],
            }

    class NoSubmissionComfyUI(CompletedComfyUITool):
        async def submit(self, **_kwargs):
            raise AssertionError("Cannot submit an image edit without a source observation")

    memory = InMemoryMemoryStore()
    graph = build_graph(
        NoSubmissionComfyUI(),
        memory,
        llm=EditPlanner(),
        image_analyzer=FailingVision(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509"],
    )
    state = asyncio.run(run_agent(graph, AgentRequest(
        message="Edit the background and remember this image's style.",
        input_images=["reference.png"],
        workflow="image_edit_qwen_2509",
        dry_run=False,
    )))

    assert state["status"] == "failed"
    assert state["plan_review"]["issues"] == ["reference_image_analysis_unavailable"]
    assert "图像分析失败，您可以重新上传图片" in state["response_message"]
    assert "private local path" not in json.dumps(state)
    assert memory._items == []


def test_failed_analysis_does_not_retry_vision_tool_during_text_chat() -> None:
    calls = 0

    class FailingVision:
        async def analyze_reference(self, **_kwargs):
            nonlocal calls
            calls += 1
            raise RuntimeError("image unavailable")

    class ChatPlanner:
        async def classify_request(self, **kwargs):
            assert kwargs["reference_image_analysis"]["status"] == "failed"
            return RequestClassification(intent="general_chat")

        async def plan(self, **kwargs):
            return {
                "intent": "general_chat",
                "workflow": kwargs["workflow"],
                "response": "I can answer the separate text question.",
                "tool_calls": [{"name": "image.analyze", "arguments": {"image_indices": [0]}}],
            }

    comfyui = CompletedComfyUITool()
    memory = InMemoryMemoryStore()
    graph = build_graph(
        comfyui,
        memory,
        llm=ChatPlanner(),
        image_analyzer=FailingVision(),
        tool_registry=build_tool_registry(comfyui, memory, image_analysis_enabled=True),
    )
    state = asyncio.run(run_agent(graph, AgentRequest(
        message="Tell me about the image; also explain how editing works.",
        input_images=["reference.png"],
    )))

    assert state["status"] == "completed"
    assert calls == 1
    assert state["tool_call_results"][0]["reason"] == "reference_analysis_unavailable"
    assert "图像分析失败，您可以重新上传图片" in state["response_message"]
    assert "I can answer the separate text question." in state["response_message"]


def test_local_vision_client_normalizes_legacy_null_anatomy_fields(monkeypatch) -> None:
    review = _review()
    review["anatomical_anomaly_detected"] = None
    review["anatomical_issues"] = None

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"message": {"content": json.dumps(review)}})
    )
    monkeypatch.setattr(
        vision_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalVisionClient("http://ollama.test", "qwen2.5vl:7b")
    result = asyncio.run(
        client.analyze(
            reference_images=[],
            output_image=b"output",
            prompt="Review the edited image",
            negative_prompt="no text",
            intent="image_edit",
        )
    )

    assert result.anatomical_anomaly_detected is False
    assert result.anatomical_issues == []
    assert result.anatomy_review_complete is False


def test_local_vision_client_includes_ollama_error_detail(monkeypatch) -> None:
    def handle_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"error": "request exceeds the available context size (4096 tokens)"},
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        vision_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalVisionClient("http://ollama.test", "qwen2.5vl:7b")
    with pytest.raises(httpx.HTTPStatusError, match="exceeds the available context size"):
        asyncio.run(
            client.analyze(
                reference_images=[b"reference"],
                output_image=b"output",
                prompt="Preserve the character",
                negative_prompt="no text",
                intent="image_edit",
            )
        )


def test_local_vision_client_normalizes_percentage_confidence(monkeypatch) -> None:
    review = _review()
    review["confidence"] = 100
    review["reference_preservation_score"] = None
    request_schemas = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        schema = json.loads(request.content)["format"]
        request_schemas.append(schema)
        assert "reference_preservation_score" not in schema["required"]
        assert {"type": "null"} in schema["properties"]["reference_preservation_score"]["anyOf"]
        return httpx.Response(200, json={"message": {"content": json.dumps(review)}})

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        vision_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalVisionClient("http://ollama.test", "qwen2.5vl:7b")
    result = asyncio.run(
        client.analyze(
            reference_images=[],
            output_image=b"output",
            prompt="Review the edited image",
            negative_prompt="no text",
            intent="image_edit",
        )
    )

    assert result.confidence == 1
    assert result.reference_preservation_score is None


def test_local_vision_client_rejects_missing_reference_preservation_score(monkeypatch) -> None:
    review = _review()
    review["reference_preservation_score"] = None
    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"message": {"content": json.dumps(review)}})
    )
    monkeypatch.setattr(
        vision_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )

    client = LocalVisionClient("http://ollama.test", "qwen2.5vl:7b")
    with pytest.raises(ValueError, match="reference_preservation_score is required"):
        asyncio.run(
            client.analyze(
                reference_images=[b"reference"],
                output_image=b"output",
                prompt="Preserve the character",
                negative_prompt="no text",
                intent="image_edit",
            )
        )


class CompletedComfyUITool:
    async def submit(self, **kwargs):
        return {"prompt_id": "prompt-1", "status": "queued", "workflow": kwargs["workflow_name"]}

    async def wait_for_result(self, prompt_id: str):
        return {"status": {"status_str": "success", "completed": True}}

    def output_images(self, history):
        return ["http://comfyui.test/view?filename=result.png&type=output"]

    def read_input_image(self, image_path: str) -> bytes:
        assert image_path == "reference.png"
        return b"reference"

    async def download_output_image(self, image_url: str) -> bytes:
        assert image_url.endswith("filename=result.png&type=output")
        return b"output"


class CapturingVisionClient:
    def __init__(self):
        self.calls = []

    async def analyze(self, **kwargs):
        self.calls.append(kwargs)
        return ImageReview.model_validate(_review())


class SequencedVisionClient:
    def __init__(self, reviews: list[dict]):
        self.reviews = reviews
        self.calls = []

    async def analyze(self, **kwargs):
        self.calls.append(kwargs)
        return ImageReview.model_validate(self.reviews[len(self.calls) - 1])


class CountingComfyUITool(CompletedComfyUITool):
    def __init__(self):
        self.submissions = []
        self.result_number = 0

    async def submit(self, **kwargs):
        self.submissions.append(kwargs)
        self.result_number += 1
        return {"prompt_id": f"prompt-{self.result_number}", "status": "queued", "workflow": kwargs["workflow_name"]}

    async def wait_for_result(self, prompt_id: str):
        return {"prompt_id": prompt_id, "status": {"status_str": "success", "completed": True}}

    def output_images(self, history):
        return [f"http://comfyui.test/view?filename=result-{history['prompt_id']}.png&type=output"]

    async def download_output_image(self, image_url: str) -> bytes:
        return image_url.encode("utf-8")


class OutputReferenceComfyUITool(CompletedComfyUITool):
    async def download_output_image(self, image_url: str) -> bytes:
        return image_url.encode("utf-8")


def test_graph_reflects_low_scores_and_retries_only_once() -> None:
    first_review = _review()
    first_review.update(
        {
            "prompt_match_score": 2,
            "reference_preservation_score": 2,
            "unexpected_text_or_watermark": True,
            "blur_or_low_quality": True,
            "composition_deviation": True,
            "composition_issues": ["主体裁切过紧", "人物位置偏左"],
            "anatomical_anomaly_detected": True,
            "anatomical_issues": ["可见第三条腿"],
            "summary": "背景仍是晴天，面部相似度有所降低。",
            "issues": ["背景仍是晴天", "面部细节偏模糊"],
        }
    )
    second_review = _review()
    second_review.update({"prompt_match_score": 2, "unexpected_text_or_watermark": True})
    analyzer = SequencedVisionClient([first_review, second_review])
    comfyui = CountingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509"],
        image_analyzer=analyzer,
    )

    state = asyncio.run(
        graph.ainvoke(
            {
                "request_id": "reflection-test",
                "session_id": "reflection-test",
                "request": AgentRequest(
                    message="Change the background to a rainy Tokyo alley",
                    workflow="image_edit_qwen_2509",
                    input_images=["reference.png"],
                    dry_run=False,
                ).model_dump(),
                "revision_context": None,
            },
            config={"configurable": {"thread_id": "reflection-test"}},
        )
    )

    assert state["status"] == "completed"
    assert len(comfyui.submissions) == 2
    assert len(analyzer.calls) == 2
    assert "Visual review corrections:" in comfyui.submissions[1]["prompt"]
    assert "Correct the composition" in comfyui.submissions[1]["prompt"]
    assert (
        "Match the requested scene and composition more closely."
        in comfyui.submissions[1]["prompt"]
    )
    assert "主体裁切过紧" not in comfyui.submissions[1]["prompt"]
    assert "可见第三条腿" not in comfyui.submissions[1]["prompt"]
    assert "extra legs" in comfyui.submissions[1]["negative_prompt"]
    assert "watermark" in comfyui.submissions[1]["negative_prompt"]
    assert state["output_images"] == ["http://comfyui.test/view?filename=result-prompt-2.png&type=output"]
    assert len(state["reflection_history"]) == 1
    reflection = state["reflection_history"][0]
    assert reflection["status"] == "completed"
    assert reflection["prompt_before"] != reflection["prompt_after"]
    assert reflection["output_images_before"] == [
        "http://comfyui.test/view?filename=result-prompt-1.png&type=output"
    ]
    assert reflection["output_images_after"] == state["output_images"]


def test_graph_uses_previous_comfyui_output_as_visual_reference() -> None:
    output_url = "http://comfyui.test/view?filename=previous.png&type=output"
    comfyui = OutputReferenceComfyUITool()
    analyzer = CapturingVisionClient()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        default_dry_run=False,
        image_analyzer=analyzer,
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Continue editing the previous image",
                workflow="image_edit_qwen_2509",
                input_images=[output_url],
                dry_run=False,
            ),
        )
    )

    assert state["image_analysis"]["status"] == "completed"
    assert analyzer.calls[0]["reference_images"] == [output_url.encode("utf-8")]


def test_visual_analysis_is_saved_as_perceptual_context_for_later_turns() -> None:
    memory = InMemoryMemoryStore()
    comfyui = CountingComfyUITool()
    analyzer = SequencedVisionClient([_review()])
    graph = build_graph(
        comfyui,
        memory,
        default_dry_run=False,
        image_analyzer=analyzer,
    )
    first_state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Create an anime character against a warm sunset background",
                dry_run=False,
                session_id="visual-memory-session",
            ),
        )
    )
    episodes = asyncio.run(
        memory.search(
            "warm sunset",
            memory_types=["episodic"],
            session_id="visual-memory-session",
            user_id="local-user",
        )
    )
    perceptions = asyncio.run(
        memory.search(
            "warm sunset",
            memory_types=["perceptual"],
            session_id="visual-memory-session",
            user_id="local-user",
        )
    )

    assert first_state["image_analysis"]["status"] == "completed"
    assert len(episodes) == 1
    assert episodes[0].metadata["task"]["final_prompt"] == first_state["plan"]["prompt"]
    assert episodes[0].metadata["task"]["output_images"] == first_state["output_images"]
    assert len(perceptions) == 1
    assert "warm sunset background" in perceptions[0].text
    assert perceptions[0].metadata["image_analysis"]["status"] == "completed"

    class CapturingPlanner:
        def __init__(self):
            self.perceptual_context = []
            self.perceptual_contexts = []

        async def plan(self, **kwargs):
            self.perceptual_context = kwargs["perceptual_memories"]
            self.perceptual_contexts.append(kwargs["perceptual_memories"])
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": kwargs["message"],
                "input_images": kwargs["input_images"],
                "seed": None,
                "requires_human_confirmation": False,
            }

    planner = CapturingPlanner()
    followup_graph = build_graph(comfyui, memory, llm=planner, default_dry_run=True)
    followup = asyncio.run(
        run_agent(
            followup_graph,
            AgentRequest(
                message="Make another anime sunset image",
                dry_run=True,
                session_id="visual-memory-session",
            ),
            revision_context={"previous_plan": first_state["plan"]},
        )
    )
    assert followup["perceptual_memories"]
    assert planner.perceptual_context == followup["perceptual_memories"]

    unrelated = asyncio.run(
        run_agent(
            followup_graph,
            AgentRequest(
                message="Create a desert illustration",
                dry_run=True,
                session_id="visual-memory-session",
            ),
        )
    )
    assert unrelated["perceptual_memories"] == []
    assert planner.perceptual_contexts[1] == []


def test_missing_review_scores_are_findings_not_passes() -> None:
    reasons, _ = _reflection_findings(
        {
            "reference_images_used": 1,
            "images": [{"analysis": {"summary": "Review incomplete"}}],
        },
        AgentRequest(
            message="只修改背景，其他内容保持不变",
            input_images=["reference.png"],
        ),
    )

    assert "image_1:prompt_match_score_missing" in reasons
    assert "image_1:reference_preservation_score_missing" in reasons
    assert "image_1:anatomy_review_missing" in reasons


def test_anatomical_anomaly_triggers_reflection_even_with_high_scores() -> None:
    review = _review()
    review["anatomical_anomaly_detected"] = True
    review["anatomical_issues"] = ["a third leg is visible"]

    reasons, _ = _reflection_findings(
        {"reference_images_used": 1, "images": [{"analysis": review}]}
    )

    assert reasons == ["image_1:anatomical_anomaly_detected"]


def test_graph_preserves_first_result_when_reflection_retry_fails() -> None:
    class FailingRetryComfyUITool(CountingComfyUITool):
        async def submit(self, **kwargs):
            if self.submissions:
                self.submissions.append(kwargs)
                raise RuntimeError("ComfyUI retry failed")
            return await super().submit(**kwargs)

    poor_review = _review()
    poor_review["prompt_match_score"] = 2
    analyzer = SequencedVisionClient([poor_review])
    comfyui = FailingRetryComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509"],
        image_analyzer=analyzer,
    )

    state = asyncio.run(
        graph.ainvoke(
            {
                "request_id": "reflection-failure-test",
                "session_id": "reflection-failure-test",
                "request": AgentRequest(
                    message="Change the background to a rainy Tokyo alley",
                    workflow="image_edit_qwen_2509",
                    input_images=["reference.png"],
                    dry_run=False,
                ).model_dump(),
                "revision_context": None,
            },
            config={"configurable": {"thread_id": "reflection-failure-test"}},
        )
    )

    assert state["status"] == "completed"
    assert state["output_images"] == ["http://comfyui.test/view?filename=result-prompt-1.png&type=output"]
    assert state["image_analysis"]["status"] == "completed"
    assert state["plan"]["prompt"] == state["reflection_history"][0]["prompt_before"]
    assert state["reflection_history"][0]["status"] == "retry_failed"
    assert state["reflection_history"][0]["retry_error"] == "ComfyUI retry failed"


def test_graph_analyzes_completed_output_without_changing_task_status() -> None:
    analyzer = CapturingVisionClient()
    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509"],
        image_analyzer=analyzer,
    )

    state = asyncio.run(
        graph.ainvoke(
            {
                "request_id": "vision-test",
                "session_id": "vision-test",
                "request": AgentRequest(
                    message="Change the background to a sunset",
                    workflow="image_edit_qwen_2509",
                    input_images=["reference.png"],
                    dry_run=False,
                ).model_dump(),
                "revision_context": None,
            },
            config={"configurable": {"thread_id": "vision-test"}},
        )
    )

    assert state["status"] == "completed"
    assert state["image_analysis"]["status"] == "completed"
    assert state["image_analysis"]["reference_images_used"] == 1
    assert state["image_analysis"]["images"][0]["analysis"]["prompt_match_score"] == 4
    assert analyzer.calls[0]["reference_images"] == [b"reference"]
    assert analyzer.calls[0]["output_image"] == b"output"
    assert analyzer.calls[0]["user_request"] == "Change the background to a sunset"


def test_graph_keeps_generation_completed_when_vision_analysis_fails() -> None:
    class BrokenVisionClient:
        async def analyze(self, **kwargs):
            raise RuntimeError("vision model is unavailable")

    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509"],
        image_analyzer=BrokenVisionClient(),
    )
    state = asyncio.run(
        graph.ainvoke(
            {
                "request_id": "vision-failure-test",
                "session_id": "vision-failure-test",
                "request": AgentRequest(
                    message="Change the background to a sunset",
                    workflow="image_edit_qwen_2509",
                    input_images=["reference.png"],
                    dry_run=False,
                ).model_dump(),
                "revision_context": None,
            },
            config={"configurable": {"thread_id": "vision-failure-test"}},
        )
    )

    assert state["status"] == "completed"
    assert state["output_images"]
    assert state["image_analysis"]["status"] == "failed"
    assert state["image_analysis"]["errors"] == ["vision model is unavailable"]


def test_comfyui_rejects_external_url_for_analysis() -> None:
    tool = ComfyUITool("http://127.0.0.1:8188", WorkflowLoader("workflows"))

    with pytest.raises(ValueError, match="configured ComfyUI server"):
        asyncio.run(tool.download_output_image("http://example.com/view?filename=other.png"))
