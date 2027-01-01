import asyncio

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.knowledge.models import KnowledgeChunk
from app.knowledge.store import InMemoryKnowledgeStore
from app.memory.store import InMemoryMemoryStore, MemoryItem
from app.schemas import AgentPlan, AgentRequest, PreferenceExtraction, RequestClassification
from app.services.agent_graph import (
    _fallback_negative_prompt,
    build_graph,
    review_agent_plan,
    run_agent,
)
from app.tools.builtin import build_tool_registry
from app.tools.comfyui import ComfyUITool
from app.tools.workflow_loader import WorkflowLoader


def test_dry_run_graph() -> None:
    graph = build_graph(
        ComfyUITool("http://127.0.0.1:8188", WorkflowLoader("workflows")),
        InMemoryMemoryStore(),
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Generate a mountain poster",
                workflow="image_edit_qwen_2511",
                dry_run=True,
            ),
        )
    )
    assert state["intent"] == "text_to_image"
    assert state["status"] == "planned"
    assert state["tool_result"]["status"] == "planned"
    assert state["plan"]["workflow"] == "text_to_image_z_image_turbo"


def test_workflow_check_does_not_select_image_edit_default_without_target() -> None:
    class WorkflowCatalogTool:
        class Loader:
            def names(self):
                return ["image_edit_qwen_2509", "text_to_image_anima_base_v1"]

            def describe(self):
                return {
                    "workflows": self.names(),
                    "defaults": {
                        "text_to_image": "text_to_image_anima_base_v1",
                        "image_edit": "image_edit_qwen_2509",
                    },
                }

        workflow_loader = Loader()

        async def check_workflow(self, workflow, *, input_image_count=1):
            raise AssertionError("an unspecified workflow check should list templates")

    class WorkflowCheckLLM:
        def __init__(self, workflow=""):
            self.workflow = workflow

        async def classify_intent(self, **kwargs):
            return "workflow_check"

        async def plan(self, **kwargs):
            return {
                "intent": "workflow_check",
                "workflow": self.workflow or kwargs["workflow"],
                "prompt": "",
                "response": "Checking the requested workflow.",
                "tool_calls": [],
            }

    async def run():
        comfyui = WorkflowCatalogTool()
        registry = build_tool_registry(comfyui, InMemoryMemoryStore())
        graph = build_graph(
            comfyui,
            InMemoryMemoryStore(),
            llm=WorkflowCheckLLM(),
            tool_registry=registry,
            allowed_workflows=comfyui.workflow_loader.names(),
        )
        return await run_agent(graph, AgentRequest(message="check workflow"))

    state = asyncio.run(run())

    assert state["intent"] == "workflow_check"
    assert state["plan"]["workflow"] == ""
    assert [call["tool"] for call in state["tool_call_results"]] == [
        "comfyui.list_workflows"
    ]
    assert state["tool_call_results"][0]["data"]["defaults"]["text_to_image"] == (
        "text_to_image_anima_base_v1"
    )


def test_named_workflow_check_uses_representative_image_slot() -> None:
    class WorkflowCheckTool:
        class Loader:
            def names(self):
                return ["image_edit_qwen_2511"]

        workflow_loader = Loader()

        def __init__(self):
            self.calls = []

        async def check_workflow(self, workflow, *, input_image_count=1):
            self.calls.append((workflow, input_image_count))
            return {"status": "passed", "workflow": workflow}

    async def run():
        comfyui = WorkflowCheckTool()
        memory = InMemoryMemoryStore()
        registry = build_tool_registry(comfyui, memory)

        class WorkflowCheckLLM:
            async def classify_intent(self, **kwargs):
                return "workflow_check"

            async def plan(self, **kwargs):
                return {
                    "intent": "workflow_check",
                    "workflow": kwargs["workflow"],
                    "prompt": "",
                    "tool_calls": [],
                }

        graph = build_graph(
            comfyui,
            memory,
            llm=WorkflowCheckLLM(),
            tool_registry=registry,
            allowed_workflows=["image_edit_qwen_2511"],
        )
        state = await run_agent(
            graph,
            AgentRequest(message="check image_edit_qwen_2511"),
        )
        return state, comfyui

    state, comfyui = asyncio.run(run())

    assert state["intent"] == "workflow_check"
    assert state["plan"]["workflow"] == "image_edit_qwen_2511"
    assert comfyui.calls == [("image_edit_qwen_2511", 1)]


def test_llm_selects_memory_search_without_submitting_to_comfyui() -> None:
    class AutonomousMemoryLLM:
        async def classify_intent(self, **kwargs):
            assert "blue style" in kwargs["message"]
            return "memory_search"

        async def plan(self, **kwargs):
            assert kwargs["intent"] == "memory_search"
            return {
                "intent": "memory_search",
                "workflow": kwargs["workflow"],
                "prompt": "",
                "response": "I found your saved style preference.",
                "tool_calls": [
                    {"name": "memory.search", "arguments": {"query": "blue style", "limit": 5}}
                ],
            }

        async def summarize_tool_results(self, **kwargs):
            assert kwargs["tool_results"][0]["tool"] == "memory.search"
            assert (
                "blue, low-saturation anime"
                in kwargs["tool_results"][0]["data"]["items"][0]["text"]
            )
            return "您保存的偏好是蓝色、低饱和度的动漫风格。"

    async def run():
        memory = InMemoryMemoryStore()
        await memory.add(
            MemoryItem(
                text="blue, low-saturation anime",
                memory_type="semantic",
                id="style-1",
                user_id="local-user",
            )
        )
        comfyui = ComfyUITool("http://127.0.0.1:8188", WorkflowLoader("workflows"))
        registry = build_tool_registry(comfyui, memory)
        graph = build_graph(
            comfyui,
            memory,
            llm=AutonomousMemoryLLM(),
            default_dry_run=False,
            allowed_workflows=["image_edit_qwen_2509"],
            tool_registry=registry,
        )
        return await run_agent(
            graph, AgentRequest(message="Search my blue style memory", dry_run=False)
        )

    state = asyncio.run(run())

    assert state["intent"] == "memory_search"
    assert state["intent_classifier"] == "llm"
    assert state["plan"]["intent_classifier"] == "llm"
    assert state["status"] == "completed"
    assert [item["tool"] for item in state["tool_call_results"]] == ["memory.search"]
    assert state["tool_call_results"][0]["data"]["items"][0]["id"] == "style-1"
    assert state["response_message"] == "您保存的偏好是蓝色、低饱和度的动漫风格。"


def test_prompt_only_intent_never_submits_to_comfyui() -> None:
    class PromptOnlyLLM:
        async def classify_intent(self, **kwargs):
            return "image_prompt"

        async def plan(self, **kwargs):
            return {
                "intent": "image_prompt",
                "workflow": kwargs["workflow"],
                "prompt": "A detailed illustration prompt with a clear subject and soft lighting",
                "negative_prompt": "text, watermark, blur",
                "input_images": kwargs["input_images"],
                "tool_calls": [],
            }

    class NoSubmitComfyUI:
        async def submit(self, **kwargs):
            raise AssertionError("prompt-only requests must not submit to ComfyUI")

    state = asyncio.run(
        run_agent(
            build_graph(NoSubmitComfyUI(), InMemoryMemoryStore(), llm=PromptOnlyLLM()),
            AgentRequest(message="Write an image prompt only", dry_run=False),
        )
    )

    assert state["intent"] == "image_prompt"
    assert state["status"] == "completed"
    assert state["tool_call_results"] == []
    assert state["plan"]["prompt"] in state["response_message"]


def test_input_reference_repairs_llm_text_to_image_classification() -> None:
    class MisclassifyingLLM:
        async def classify_intent(self, **kwargs):
            return "text_to_image"

        async def plan(self, **kwargs):
            return {
                "intent": "text_to_image",
                "workflow": kwargs["workflow"],
                "prompt": "A character walking naturally while preserving the reference",
                "negative_prompt": "extra limbs, malformed anatomy",
                "input_images": kwargs["input_images"],
                "tool_calls": [],
            }

    state = asyncio.run(
        run_agent(
            build_graph(
                ComfyUITool("http://127.0.0.1:8188", WorkflowLoader("workflows")),
                InMemoryMemoryStore(),
                llm=MisclassifyingLLM(),
                default_dry_run=True,
                allowed_workflows=["image_edit_qwen_2509"],
            ),
            AgentRequest(
                message="Edit the reference pose to a natural walking stance",
                input_images=["reference.jpg"],
                dry_run=True,
            ),
        )
    )

    assert state["intent"] == "image_edit"
    assert state["status"] == "planned"
    assert state["plan_review"]["status"] != "blocked"
    assert "text_to_image_cannot_have_input_images" not in state["plan_review"]["issues"]


def test_unrecognized_question_defaults_to_chat_not_image_generation() -> None:
    class NoSubmitComfyUI:
        async def submit(self, **kwargs):
            raise AssertionError("general questions must not submit to ComfyUI")

    state = asyncio.run(
        run_agent(
            build_graph(NoSubmitComfyUI(), InMemoryMemoryStore(), default_dry_run=False),
            AgentRequest(message="What is LangGraph?", dry_run=False),
        )
    )

    assert state["intent"] == "general_chat"
    assert state["status"] == "completed"
    assert state["tool_call_results"] == []


def test_generic_recent_reference_does_not_inherit_previous_image_intent() -> None:
    state = asyncio.run(
        run_agent(
            build_graph(CompletedComfyUITool(), InMemoryMemoryStore(), default_dry_run=True),
            AgentRequest(
                message="刚才的临时校验词是什么？只回答校验词。",
                dry_run=True,
            ),
            revision_context={
                "previous_plan": {
                    "intent": "image_edit",
                    "workflow": "image_edit_qwen_2509",
                    "prompt": "雨后温室庭院",
                }
            },
        )
    )

    assert state["intent"] == "general_chat"
    assert state["status"] == "completed"
    assert state["tool_call_results"] == []


def test_image_specific_follow_up_can_inherit_previous_prompt_intent() -> None:
    state = asyncio.run(
        run_agent(
            build_graph(CompletedComfyUITool(), InMemoryMemoryStore(), default_dry_run=True),
            AgentRequest(
                message="Continue processing the previous prompt and keep only violet moonlight.",
                dry_run=True,
            ),
            revision_context={
                "previous_plan": {
                    "intent": "image_prompt",
                    "workflow": "image_edit_qwen_2509",
                    "prompt": "a train crossing the desert at night under violet moonlight",
                }
            },
        )
    )

    assert state["intent"] == "image_prompt"
    assert state["status"] == "completed"


def test_llm_tool_order_is_preserved_for_read_only_tools() -> None:
    class OrderedToolsLLM:
        async def classify_intent(self, **kwargs):
            return "general_chat"

        async def plan(self, **kwargs):
            return {
                "intent": "general_chat",
                "workflow": kwargs["workflow"],
                "prompt": "",
                "response": "I checked the knowledge base, then your saved preferences.",
                "tool_calls": [
                    {"name": "knowledge.search", "arguments": {"query": "blue style"}},
                    {"name": "memory.search", "arguments": {"query": "blue style"}},
                ],
            }

    async def run():
        memory = InMemoryMemoryStore()
        await memory.add(
            MemoryItem(
                text="blue style preference",
                memory_type="semantic",
                id="m1",
                user_id="local-user",
            )
        )
        knowledge = InMemoryKnowledgeStore()
        await knowledge.upsert([KnowledgeChunk("k1", "blue style reference", "guide.md", 0)])
        comfyui = ComfyUITool("http://127.0.0.1:8188", WorkflowLoader("workflows"))
        registry = build_tool_registry(comfyui, memory, knowledge)
        graph = build_graph(
            comfyui,
            memory,
            llm=OrderedToolsLLM(),
            tool_registry=registry,
        )
        return await run_agent(graph, AgentRequest(message="Compare blue style sources"))

    state = asyncio.run(run())

    assert state["intent"] == "general_chat"
    assert [call["tool"] for call in state["tool_call_results"]] == [
        "knowledge.search",
        "memory.search",
    ]
    assert state["tool_call_results"][0]["data"]["items"][0]["source"] == "guide.md"
    assert state["tool_call_results"][1]["data"]["items"][0]["id"] == "m1"


def test_tool_results_are_replaced_between_checkpointed_turns(tmp_path) -> None:
    class TurnLLM:
        async def classify_intent(self, **kwargs):
            return "memory_search" if "memory" in kwargs["message"] else "workflow_list"

        async def plan(self, **kwargs):
            if kwargs["intent"] == "memory_search":
                calls = [{"name": "memory.search", "arguments": {"query": "style"}}]
            else:
                calls = [{"name": "comfyui.list_workflows", "arguments": {}}]
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": "",
                "response": "done",
                "tool_calls": calls,
            }

    async def run():
        async with AsyncSqliteSaver.from_conn_string(str(tmp_path / "turns.sqlite")) as saver:
            await saver.setup()
            memory = InMemoryMemoryStore()
            await memory.add(
                MemoryItem(
                    text="blue style",
                    memory_type="semantic",
                    id="style",
                    user_id="local-user",
                )
            )
            comfyui = ComfyUITool("http://127.0.0.1:8188", WorkflowLoader("workflows"))
            registry = build_tool_registry(comfyui, memory)
            graph = build_graph(
                comfyui,
                memory,
                llm=TurnLLM(),
                checkpointer=saver,
                tool_registry=registry,
                allowed_workflows=["image_edit_qwen_2509"],
            )
            await run_agent(
                graph,
                AgentRequest(message="search memory", session_id="turns"),
            )
            return await run_agent(
                graph,
                AgentRequest(message="list workflows", session_id="turns"),
            )

    second = asyncio.run(run())
    assert [item["tool"] for item in second["tool_call_results"]] == ["comfyui.list_workflows"]


class CompletedComfyUITool:
    async def submit(self, **kwargs):
        return {"prompt_id": "prompt-1", "status": "queued", "workflow": kwargs["workflow_name"]}

    async def wait_for_result(self, prompt_id: str):
        assert prompt_id == "prompt-1"
        return {"status": {"status_str": "success", "completed": True}}

    def output_images(self, history):
        assert history["status"]["completed"] is True
        return ["http://comfyui.test/view?filename=result.png&type=output"]


def test_graph_waits_for_completed_image_result() -> None:
    graph = build_graph(CompletedComfyUITool(), InMemoryMemoryStore(), default_dry_run=False)

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Make the sky blue",
                workflow="image_edit_qwen_2509",
                input_images=["source.png"],
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "completed"
    assert state["tool_result"]["status"] == "completed"
    assert state["output_images"] == ["http://comfyui.test/view?filename=result.png&type=output"]


class PlanningLLM:
    async def plan(self, **kwargs):
        assert kwargs["message"] == "Make the sky blue"
        assert kwargs["intent"] == "image_edit"
        assert kwargs["available_workflows"] == [
            "image_edit_qwen_2509",
            "image_edit_qwen_2511",
        ]
        return {
            "intent": "text_to_image",
            "workflow": "image_edit_qwen_2509",
            "prompt": "A carefully edited image with a blue sky",
            "negative_prompt": "blurry, distorted anatomy",
            "input_images": [],
            "seed": 999,
            "requires_human_confirmation": False,
        }


class JsonSuffixPlanningLLM(PlanningLLM):
    async def plan(self, **kwargs):
        plan = await super().plan(**kwargs)
        plan["workflow"] = "image_edit_qwen_2509.json"
        return plan


class UnavailableWorkflowPlanningLLM(PlanningLLM):
    async def plan(self, **kwargs):
        plan = await super().plan(**kwargs)
        plan["workflow"] = "not_installed.json"
        return plan


class UnsafeToolProposalLLM(PlanningLLM):
    async def plan(self, **kwargs):
        plan = await super().plan(**kwargs)
        plan["tool_calls"] = [
            {
                "name": "memory.delete",
                "arguments": {"memory_id": "all", "confirmed": True},
            },
            {
                "name": "comfyui.submit",
                "arguments": {
                    "workflow": "untrusted",
                    "prompt": "untrusted prompt",
                    "input_images": ["untrusted.png"],
                    "dry_run": False,
                },
            },
        ]
        return plan


class CapturingComfyUITool(CompletedComfyUITool):
    def __init__(self):
        self.submit_kwargs = {}

    async def submit(self, **kwargs):
        self.submit_kwargs = kwargs
        return await super().submit(**kwargs)


def test_text_to_image_intent_selects_z_image_workflow_automatically() -> None:
    class TextToImagePlanningLLM:
        async def classify_request(self, **kwargs):
            assert kwargs["message"] == "生成一张奶龙图片"
            return RequestClassification(
                intent="text_to_image",
                retrieve_knowledge=False,
            )

        async def plan(self, **kwargs):
            assert kwargs["intent"] == "text_to_image"
            assert kwargs["workflow"] == "text_to_image_z_image_turbo"
            return {
                "intent": "text_to_image",
                "workflow": kwargs["workflow"],
                "prompt": "A cartoon dragon illustration",
                "negative_prompt": "text, watermark",
                "input_images": [],
                "seed": None,
                "requires_human_confirmation": False,
            }

    comfyui = CapturingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=TextToImagePlanningLLM(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509", "text_to_image_z_image_turbo"],
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(message="生成一张奶龙图片", dry_run=False),
        )
    )

    assert state["intent"] == "text_to_image"
    assert state["plan"]["workflow"] == "text_to_image_z_image_turbo"
    assert state["status"] == "completed"
    assert comfyui.submit_kwargs["workflow_name"] == "text_to_image_z_image_turbo"
    assert comfyui.submit_kwargs["input_images"] == []


def test_llm_plan_drives_comfyui_and_preserves_user_inputs() -> None:
    comfyui = CapturingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=PlanningLLM(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2511", "image_edit_qwen_2509"],
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Make the sky blue",
                workflow="image_edit_qwen_2509",
                input_images=["source.png"],
                seed=123,
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "completed"
    assert state["plan"]["intent"] == "image_edit"
    assert state["plan"]["planner"] == "llm"
    assert state["plan"]["prompt"] == "A carefully edited image with a blue sky"
    assert state["plan"]["negative_prompt"] == "blurry, distorted anatomy"
    assert state["plan"]["seed"] == 123
    assert state["plan_review"]["status"] == "passed"
    assert comfyui.submit_kwargs == {
        "workflow_name": "image_edit_qwen_2509",
        "prompt": "A carefully edited image with a blue sky",
        "negative_prompt": "blurry, distorted anatomy",
        "input_images": ["source.png"],
        "seed": 123,
        "dry_run": False,
        "user_id": "local-user",
        "allow_local_paths": True,
    }


def test_llm_workflow_json_suffix_is_normalized() -> None:
    comfyui = CapturingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=JsonSuffixPlanningLLM(),
        default_dry_run=True,
        allowed_workflows=["image_edit_qwen_2511", "image_edit_qwen_2509"],
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Make the sky blue",
                workflow="image_edit_qwen_2509",
                input_images=["source.png"],
                dry_run=True,
            ),
        )
    )

    assert state["plan"]["workflow"] == "image_edit_qwen_2509"
    assert state["plan"]["planner"] == "llm"
    assert state["plan_review"]["status"] == "repaired"
    assert "workflow_name_normalized" in state["plan_review"]["repairs"]


def test_unavailable_llm_workflow_repairs_to_available_requested_workflow() -> None:
    graph = build_graph(
        CapturingComfyUITool(),
        InMemoryMemoryStore(),
        llm=UnavailableWorkflowPlanningLLM(),
        default_dry_run=True,
        allowed_workflows=["image_edit_qwen_2509", "image_edit_qwen_2511"],
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Make the sky blue",
                workflow="image_edit_qwen_2509",
                input_images=["source.png"],
                dry_run=True,
            ),
        )
    )

    assert state["plan"]["planner"] == "llm"
    assert state["plan"]["workflow"] == "image_edit_qwen_2509"
    assert state["plan_review"]["status"] == "repaired"
    assert "workflow_aligned_to_request" in state["plan_review"]["repairs"]


def test_image_edit_plan_cannot_use_text_to_image_workflow() -> None:
    request = AgentRequest(
        message="Edit the sky to a pale blue dawn",
        workflow="image_edit_qwen_2509",
        input_images=["reference.png"],
    )
    plan = AgentPlan(
        intent="image_edit",
        workflow="text_to_image_z_image_turbo",
        prompt="A pale blue dawn sky",
        negative_prompt="text, watermark",
        input_images=["reference.png"],
    )

    reviewed, report = review_agent_plan(
        plan,
        request,
        "image_edit",
        {"image_edit_qwen_2509", "text_to_image_z_image_turbo"},
    )

    assert reviewed.workflow == "image_edit_qwen_2509"
    assert report["status"] == "repaired"
    assert "workflow_aligned_to_request" in report["repairs"]


def test_llm_selected_text_to_image_workflow_is_corrected_before_submission() -> None:
    class WrongWorkflowPlanningLLM:
        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": "text_to_image_z_image_turbo",
                "prompt": "Edit the reference image with a pale blue dawn sky",
                "negative_prompt": "text, watermark",
                "input_images": kwargs["input_images"],
                "seed": None,
                "requires_human_confirmation": False,
            }

    comfyui = CapturingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=WrongWorkflowPlanningLLM(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509", "text_to_image_z_image_turbo"],
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Edit the sky to a pale blue dawn",
                workflow="image_edit_qwen_2509",
                input_images=["reference.png"],
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "completed"
    assert state["plan"]["workflow"] == "image_edit_qwen_2509"
    assert state["plan_review"]["status"] == "repaired"
    assert comfyui.submit_kwargs["workflow_name"] == "image_edit_qwen_2509"
    assert comfyui.submit_kwargs["input_images"] == ["reference.png"]


def test_image_edit_plan_is_blocked_when_no_compatible_workflow_exists() -> None:
    request = AgentRequest(
        message="Edit the sky to a pale blue dawn",
        workflow="text_to_image_z_image_turbo",
        input_images=["reference.png"],
    )
    plan = AgentPlan(
        intent="image_edit",
        workflow="text_to_image_z_image_turbo",
        prompt="A pale blue dawn sky",
        input_images=["reference.png"],
    )

    _, report = review_agent_plan(
        plan,
        request,
        "image_edit",
        {"text_to_image_z_image_turbo"},
    )

    assert report["status"] == "blocked"
    assert "no_compatible_workflow:image_edit" in report["issues"]


def test_planner_tool_proposals_cannot_delete_memory_or_override_submit_arguments() -> None:
    comfyui = CapturingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=UnsafeToolProposalLLM(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509", "image_edit_qwen_2511"],
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Make the sky blue",
                workflow="image_edit_qwen_2509",
                input_images=["source.png"],
                seed=123,
                dry_run=False,
            ),
        )
    )

    policy = state["plan_review"]["tool_policy"]
    assert state["plan_review"]["status"] == "repaired"
    assert "planner_tool_policy_repaired" in state["plan_review"]["repairs"]
    assert policy["status"] == "repaired"
    assert policy["rejected"] == [
        {"tool": "memory.delete", "status": "rejected", "reason": "tool_not_allowed"}
    ]
    calls = state["plan"]["tool_calls"]
    assert [call["name"] for call in calls] == ["comfyui.check_workflow", "comfyui.submit"]
    assert calls[-1]["arguments"] == {
        "workflow": "image_edit_qwen_2509",
        "prompt": "A carefully edited image with a blue sky",
        "negative_prompt": "blurry, distorted anatomy",
        "input_images": ["source.png"],
        "seed": 123,
        "dry_run": False,
    }
    assert comfyui.submit_kwargs["input_images"] == ["source.png"]
    assert comfyui.submit_kwargs["seed"] == 123


def test_plan_review_repairs_prompt_fields_and_reports_repairs() -> None:
    request = AgentRequest(
        message="Make the sky blue",
        workflow="image_edit_qwen_2509",
        input_images=["source.png"],
        seed=123,
    )
    plan = AgentPlan(
        intent="text_to_image",
        workflow="image_edit_qwen_2509",
        prompt="  A carefully edited image with a blue sky  ",
        negative_prompt="  blurry, distorted anatomy  ",
        input_images=["other.png"],
        seed=999,
    )

    reviewed, report = review_agent_plan(
        plan,
        request,
        "image_edit",
        {"image_edit_qwen_2509"},
    )

    assert report["status"] == "repaired"
    assert reviewed.intent == "image_edit"
    assert reviewed.input_images == ["source.png"]
    assert reviewed.seed == 123
    assert reviewed.prompt == "A carefully edited image with a blue sky"
    assert reviewed.negative_prompt == "blurry, distorted anatomy"
    assert "intent_aligned_to_request" in report["repairs"]
    assert "negative_prompt_trimmed" in report["repairs"]


def test_plan_review_keeps_translated_negative_constraint_english() -> None:
    request = AgentRequest(
        message=(
            "生成一张纯色画风的初音未来，只用纯色块组成，不要描边，"
            "侧身站立，双手交叉叠在胸前"
        ),
        workflow="text_to_image_z_image_turbo",
    )
    plan = AgentPlan(
        intent="text_to_image",
        workflow="text_to_image_z_image_turbo",
        prompt=(
            "flat-color illustration of Hatsune Miku standing in profile with her hands crossed "
            "over her chest"
        ),
        negative_prompt="outlines",
    )

    reviewed, report = review_agent_plan(
        plan,
        request,
        "text_to_image",
        {"text_to_image_z_image_turbo"},
    )

    assert report["status"] == "passed"
    assert reviewed.negative_prompt == "outlines"
    assert "explicit_negative_constraints_restored" not in report["repairs"]


def test_plan_review_preserves_llm_reference_edit_prompt() -> None:
    request = AgentRequest(
        message="将小猫的品种改为橘猫，其他内容不做修改",
        workflow="image_edit_qwen_2509",
        input_images=["reference.png"],
    )
    plan = AgentPlan(
        intent="image_edit",
        workflow="image_edit_qwen_2509",
        prompt=(
            "close-up portrait of an orange cat with green eyes looking at the viewer, "
            "blurred floral background"
        ),
        negative_prompt="text, watermark, blur",
        input_images=["reference.png"],
    )

    reviewed, report = review_agent_plan(plan, request, "image_edit", {"image_edit_qwen_2509"})

    assert report["status"] == "passed"
    assert report["repairs"] == []
    assert reviewed.prompt == plan.prompt
    assert reviewed.negative_prompt == plan.negative_prompt


def test_plan_review_does_not_inject_scene_anchors_into_llm_prompt() -> None:
    request = AgentRequest(
        message=(
            "把参考图改成雨后京都小巷的傍晚场景，湿润石板路映出暖黄色纸灯笼的倒影，"
            "少量樱花花瓣飘落。保留人物特征和构图，只改变背景。"
        ),
        workflow="image_edit_qwen_2509",
        input_images=["reference.png"],
    )
    plan = AgentPlan(
        intent="image_edit",
        workflow="image_edit_qwen_2509",
        prompt=(
            "blue-toned, low-saturation, film-like anime style, rainy Tokyo alleyway "
            "with Japanese signage, preserve character identity, clothing, pose, and composition"
        ),
        negative_prompt="text, watermark, blur",
        input_images=["reference.png"],
    )

    reviewed, report = review_agent_plan(plan, request, "image_edit", {"image_edit_qwen_2509"})

    assert report == {
        "reviewer": "deterministic",
        "status": "passed",
        "repairs": [],
        "issues": [],
    }
    assert reviewed.prompt == plan.prompt
    assert reviewed.negative_prompt == plan.negative_prompt


def test_scene_prompt_is_not_rewritten_before_comfyui_submission() -> None:
    class StaleTokyoPlanningLLM:
        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": "blue-toned anime style, rainy Tokyo alleyway with Japanese signage",
                "negative_prompt": "text, watermark, blur, extra limbs",
                "input_images": kwargs["input_images"],
                "seed": None,
                "requires_human_confirmation": False,
            }

    comfyui = CapturingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=StaleTokyoPlanningLLM(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509"],
    )
    request_message = (
        "把参考图改成雨后京都小巷的傍晚场景，湿润石板路映出暖黄色纸灯笼的倒影，"
        "少量樱花花瓣飘落。保留人物特征和构图，只改变背景。"
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message=request_message,
                workflow="image_edit_qwen_2509",
                input_images=["reference.png"],
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "completed"
    assert state["plan_review"]["status"] == "passed"
    assert state["plan_review"]["repairs"] == []
    assert comfyui.submit_kwargs["prompt"] == (
        "blue-toned anime style, rainy Tokyo alleyway with Japanese signage"
    )
    assert state["plan"]["prompt"] == comfyui.submit_kwargs["prompt"]
    assert request_message not in comfyui.submit_kwargs["prompt"]


def test_plan_review_normalizes_json_workflow_name() -> None:
    request = AgentRequest(
        message="Generate a mountain poster", workflow="text_to_image_z_image_turbo"
    )
    plan = AgentPlan(
        intent="text_to_image",
        workflow="text_to_image_z_image_turbo.json",
        prompt="A mountain poster",
    )

    reviewed, report = review_agent_plan(
        plan,
        request,
        "text_to_image",
        {"text_to_image_z_image_turbo"},
    )

    assert reviewed.workflow == "text_to_image_z_image_turbo"
    assert report["status"] == "repaired"
    assert "workflow_name_normalized" in report["repairs"]


class WhitespacePromptLLM:
    async def plan(self, **kwargs):
        return {
            "intent": kwargs["intent"],
            "workflow": kwargs["workflow"],
            "prompt": "   ",
            "negative_prompt": "",
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
        }


def test_plan_review_blocks_empty_prompt_before_comfyui() -> None:
    comfyui = CapturingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=WhitespacePromptLLM(),
        default_dry_run=False,
        allowed_workflows=["image_edit_qwen_2509"],
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Edit this image",
                workflow="image_edit_qwen_2509",
                input_images=["source.png"],
                dry_run=False,
            ),
        )
    )

    assert state["status"] == "failed"
    assert state["plan_review"]["status"] == "blocked"
    assert "positive_prompt_is_empty" in state["plan_review"]["issues"]
    assert comfyui.submit_kwargs == {}


class MemoryAwarePlanningLLM:
    def __init__(self):
        self.memories = []

    async def plan(self, **kwargs):
        self.memories = kwargs["memories"]
        return {
            "intent": kwargs["intent"],
            "workflow": kwargs["workflow"],
            "prompt": kwargs["message"],
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
        }


def test_retrieved_semantic_memories_reach_planner_and_response() -> None:
    memory = InMemoryMemoryStore()
    llm = MemoryAwarePlanningLLM()

    async def run():
        await memory.add(
            MemoryItem(
                text="Preferred look: painterly blue hour lighting",
                kind="preference",
                metadata={
                    "source": "user",
                    "memory_scope": "user_preference",
                    "source_kind": "extracted_preference",
                },
                user_id="local-user",
            )
        )
        graph = build_graph(
            CompletedComfyUITool(),
            memory,
            llm=llm,
            default_dry_run=False,
        )
        state = await run_agent(
            graph,
            AgentRequest(message="Create a blue hour mountain poster", dry_run=False),
        )
        return state

    state = asyncio.run(run())

    assert state["status"] == "completed"
    assert state["retrieved_memories"][0]["kind"] == "preference"
    assert state["retrieved_memories"][0]["memory_type"] == "semantic"
    assert state["retrieved_memories"][0]["importance"] == 0.5
    assert "blue hour" in state["retrieved_memories"][0]["text"]
    assert "Preferred look: painterly blue hour lighting" in state["plan"]["prompt"]
    assert llm.memories == state["retrieved_memories"]


def test_image_prompt_rejects_redundant_unfiltered_memory_search() -> None:
    memory = InMemoryMemoryStore()
    asyncio.run(
        memory.add(
            MemoryItem(
                text="AmberTide-X: teal tones, low saturation, soft copper edge lighting",
                memory_type="semantic",
                id="amber-tide-x",
                metadata={"memory_scope": "user_preference"},
                user_id="local-user",
            )
        )
    )

    class SearchProposingLLM:
        async def classify_request(self, **kwargs):
            return RequestClassification(
                intent="image_prompt",
                apply_saved_preferences=True,
            )

        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": "A greenhouse city above an ocean",
                "tool_calls": [{"name": "memory.search", "arguments": {"query": "AmberTide-X"}}],
            }

    state = asyncio.run(
        run_agent(
            build_graph(CompletedComfyUITool(), memory, llm=SearchProposingLLM()),
            AgentRequest(message="Write an image prompt using my saved AmberTide-X style."),
        )
    )

    assert state["semantic_memories"]
    assert "AmberTide-X" in state["plan"]["prompt"]
    assert not any(call["name"] == "memory.search" for call in state["plan"]["tool_calls"])
    assert not any(
        item["tool"] == "memory.search" and item["status"] == "success"
        for item in state["tool_call_results"]
    )
    assert any(
        item["reason"] == "memory_context_already_retrieved"
        for item in state["plan_review"]["tool_policy"]["rejected"]
    )


class PartitionedMemoryStore:
    def __init__(self):
        self.calls = []
        self.semantic = MemoryItem(
            text="Preferred blue-hour lighting",
            memory_type="semantic",
            importance=0.9,
            kind="preference",
            metadata={"memory_scope": "user_preference"},
        )
        self.stale_semantic = MemoryItem(
            text="blue-toned, low-saturation, film-like anime style, rainy Tokyo alleyway",
            memory_type="semantic",
            importance=0.95,
            kind="preference",
        )
        self.episodic = MemoryItem(
            text="Previous mountain poster task",
            memory_type="episodic",
            importance=0.5,
            session_id="same-session",
        )
        self.perceptual = MemoryItem(
            text="Previous result had a soft background",
            memory_type="perceptual",
            importance=0.5,
            session_id="same-session",
        )

    async def add(self, item):
        return None

    async def search(self, query, limit=5, memory_types=None, session_id=None, **kwargs):
        self.calls.append((query, limit, memory_types, session_id))
        if memory_types == ["semantic"]:
            return [self.semantic, self.stale_semantic]
        if memory_types == ["episodic"] and session_id == self.episodic.session_id:
            return [self.episodic]
        if memory_types == ["perceptual"] and session_id == self.perceptual.session_id:
            return [self.perceptual]
        return []


def test_retrieval_partitions_semantic_and_episodic_memory() -> None:
    memory = PartitionedMemoryStore()
    graph = build_graph(CompletedComfyUITool(), memory)

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(message="Create a mountain poster", dry_run=True),
        )
    )

    assert [item["memory_type"] for item in state["retrieved_memories"]] == ["semantic"]
    assert state["retrieved_memories"][0]["text"] == "Preferred blue-hour lighting"
    assert memory.calls == [
        ("Create a mountain poster", 12, ["semantic"], None),
    ]


def test_explicit_follow_up_uses_only_same_session_task_memories() -> None:
    memory = PartitionedMemoryStore()
    graph = build_graph(CompletedComfyUITool(), memory)

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="继续处理刚才那张图",
                dry_run=True,
                session_id="same-session",
            ),
            revision_context={
                "previous_plan": {
                    "intent": "image_edit",
                    "prompt": "Previous mountain poster task",
                }
            },
        )
    )

    assert [item["memory_type"] for item in state["retrieved_memories"]] == [
        "semantic",
        "episodic",
        "perceptual",
    ]
    assert memory.calls == [
        ("继续处理刚才那张图", 12, ["semantic"], None),
        ("继续处理刚才那张图", 5, ["episodic"], "same-session"),
        ("继续处理刚才那张图", 3, ["perceptual"], "same-session"),
    ]


def test_explicit_mixed_request_saves_separate_preference_and_episode() -> None:
    memory = InMemoryMemoryStore()
    message = (
        "Remember my long-term style preference: blue-hour, low-saturation, "
        "cinematic lighting. Generate a dusk mountain poster."
    )

    class ExplicitMemoryWriteLLM:
        async def classify_request(self, **kwargs):
            return RequestClassification(
                intent="text_to_image",
                explicit_memory_write=True,
            )

        async def extract_preference(self, _message, *, context):
            return PreferenceExtraction(
                should_save=True,
                title="Blue-hour palette",
                content="blue-hour, low-saturation, cinematic lighting",
                preference_text="blue-hour, low-saturation, cinematic lighting",
                evidence="blue-hour, low-saturation, cinematic lighting",
                confidence=0.96,
            )

        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": "A dusk mountain poster with a cinematic blue-hour palette",
            }

    graph = build_graph(CompletedComfyUITool(), memory, llm=ExplicitMemoryWriteLLM())
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(message=message, dry_run=True, session_id="split-memory-test"),
        )
    )
    semantic = asyncio.run(
        memory.search("blue-hour", memory_types=["semantic"], user_id="local-user")
    )
    episodic = asyncio.run(
        memory.search("dusk mountain", memory_types=["episodic"], user_id="local-user")
    )

    assert state["explicit_memory_write"] is True
    assert len(semantic) == 1
    assert semantic[0].text == "blue-hour, low-saturation, cinematic lighting"
    assert semantic[0].metadata["memory_scope"] == "user_preference"
    assert len(episodic) == 1
    assert episodic[0].text == message
    assert episodic[0].metadata["memory_scope"] == "task_event"


def test_old_mixed_semantic_memory_is_sanitized_before_planning() -> None:
    memory = PartitionedMemoryStore()
    memory.semantic = MemoryItem(
        text="我喜欢蓝调、低饱和、电影感风格，生成一张黄昏山景海报。",
        memory_type="semantic",
        importance=0.9,
    )
    memory.episodic = MemoryItem(
        text="Previous mountain poster task",
        memory_type="episodic",
        importance=0.5,
    )
    llm = MemoryAwarePlanningLLM()
    graph = build_graph(CompletedComfyUITool(), memory, llm=llm)

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(message="把这张二次元人物图改成电影感场景。", dry_run=True),
        )
    )

    assert state["semantic_memories"][0]["text"] == "蓝调、低饱和、电影感风格"
    assert "黄昏山景" not in state["semantic_memories"][0]["text"]
    assert state["retrieved_memories"][0] == state["semantic_memories"][0]


def _legacy_agent_saves_explicit_preference_as_semantic_memory() -> None:
    memory = InMemoryMemoryStore()
    graph = build_graph(CompletedComfyUITool(), memory)

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="记住：我喜欢蓝调、低饱和、电影感的画面风格。",
                dry_run=True,
                session_id="preference-test",
            ),
        )
    )

    saved = asyncio.run(memory.search("蓝调", memory_types=["semantic"], user_id="local-user"))
    assert state["status"] == "planned"
    assert len(saved) == 1
    assert saved[0].importance == 0.9
    assert saved[0].session_id == "preference-test"
    assert saved[0].request_id == state["request_id"]


def _legacy_agent_saves_one_off_request_as_episodic_memory() -> None:
    memory = InMemoryMemoryStore()
    graph = build_graph(CompletedComfyUITool(), memory)

    asyncio.run(
        run_agent(
            graph,
            AgentRequest(message="生成一张蓝调黄昏山景海报", dry_run=True),
        )
    )

    saved = asyncio.run(memory.search("蓝调", memory_types=["episodic"], user_id="local-user"))
    assert len(saved) == 1
    assert saved[0].importance == 0.5


def test_explicit_english_preference_is_saved_as_semantic_memory() -> None:
    memory = InMemoryMemoryStore()

    class ExplicitMemoryWriteLLM:
        async def classify_request(self, **kwargs):
            return RequestClassification(
                intent="general_chat",
                explicit_memory_write=True,
            )

        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "response": "Preference recorded.",
            }

    graph = build_graph(CompletedComfyUITool(), memory, llm=ExplicitMemoryWriteLLM())

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Please remember that I prefer painterly blue-hour lighting.",
                dry_run=True,
                session_id="preference-test",
            ),
        )
    )

    saved = asyncio.run(memory.search("blue-hour", memory_types=["semantic"], user_id="local-user"))
    assert state["status"] == "completed"
    assert len(saved) == 1
    assert saved[0].importance == 0.9
    assert saved[0].session_id == "preference-test"
    assert saved[0].request_id == state["request_id"]


def test_applying_saved_preference_does_not_write_semantic_memory() -> None:
    memory = InMemoryMemoryStore()
    original = MemoryItem(
        text="AmberTide style: teal tones, low saturation, soft copper edge lighting",
        memory_type="semantic",
        id="amber-tide-preference",
        user_id="local-user",
    )
    asyncio.run(memory.add(original))

    class PreferenceUseLLM:
        async def classify_request(self, **kwargs):
            return RequestClassification(
                intent="image_prompt",
                explicit_memory_write=False,
            )

        async def extract_preference(self, _message, *, context):
            raise AssertionError("extraction must not run without explicit write intent")

        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": "A greenhouse image prompt using AmberTide colors",
            }

    graph = build_graph(CompletedComfyUITool(), memory, llm=PreferenceUseLLM())
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Write a greenhouse prompt and apply my saved AmberTide preference.",
                dry_run=True,
            ),
        )
    )

    assert state["intent"] == "image_prompt"
    assert state["explicit_memory_write"] is False
    assert memory._items == [original]


class InvalidWorkflowLLM:
    async def plan(self, **kwargs):
        return {
            "intent": "image_edit",
            "workflow": "not-registered",
            "prompt": "Unsafe workflow",
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
        }


def test_invalid_llm_workflow_is_repaired_to_request() -> None:
    comfyui = CapturingComfyUITool()
    graph = build_graph(
        comfyui,
        InMemoryMemoryStore(),
        llm=InvalidWorkflowLLM(),
        default_dry_run=True,
        allowed_workflows=["image_edit_qwen_2509"],
    )

    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Make the sky blue",
                workflow="image_edit_qwen_2509",
                input_images=["source.png"],
                dry_run=True,
            ),
        )
    )

    assert state["plan"]["workflow"] == "image_edit_qwen_2509"
    assert state["plan"]["planner"] == "llm"
    assert state["plan_review"]["status"] == "repaired"
    assert "workflow_aligned_to_request" in state["plan_review"]["repairs"]


def test_fallback_plan_supplies_negative_prompt_for_image_edit() -> None:
    class FailingLLM:
        async def plan(self, **kwargs):
            raise ValueError("planner unavailable")

    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=FailingLLM(),
        default_dry_run=True,
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="Edit the background and rewrite the positive and negative prompts",
                input_images=["reference.png"],
                dry_run=True,
            ),
        )
    )

    assert state["plan"]["planner"] == "fallback"
    assert state["planner_error"] == "ValueError: planner unavailable"
    assert "changed preserved appearance" in state["plan"]["negative_prompt"]
    assert "changed preserved spatial relationship" in state["plan"]["negative_prompt"]
    assert "extra limbs" not in state["plan"]["negative_prompt"]
    assert state["plan"]["prompt"] != "Edit the background"
    assert "Complete the requested edit using the reference image" in state["plan"]["prompt"]
    assert "preserve reference features that do not conflict" in state["plan"]["prompt"]
    assert "rewrite the positive and negative prompts" not in state["plan"]["prompt"]


def test_chinese_echoed_prompt_is_blocked_without_translation() -> None:
    class EchoPlanningLLM:
        async def plan(self, **kwargs):
            return {
                "intent": kwargs["intent"],
                "workflow": kwargs["workflow"],
                "prompt": kwargs["message"],
                "negative_prompt": "",
                "input_images": kwargs["input_images"],
                "seed": None,
                "requires_human_confirmation": False,
            }

    graph = build_graph(
        CompletedComfyUITool(),
        InMemoryMemoryStore(),
        llm=EchoPlanningLLM(),
        default_dry_run=True,
    )
    state = asyncio.run(
        run_agent(
            graph,
            AgentRequest(
                message="把背景改成雨后的东京巷道，保留人物主体，并重新设计正向和负向 Prompt",
                input_images=["reference.png"],
                dry_run=True,
            ),
        )
    )

    assert state["plan"]["planner"] == "llm"
    assert state["status"] == "failed"
    assert state["plan_review"]["status"] == "blocked"
    assert "image_prompt_must_be_english" in state["plan_review"]["issues"]
    assert "changed preserved state" in state["plan"]["negative_prompt"]


def test_fallback_negative_prompt_adds_anatomy_only_for_articulated_elements() -> None:
    product_analysis = {
        "images": [
            {
                "analysis": {
                    "elements": [
                        {"name": "camera", "category": "object"},
                        {"name": "table", "category": "furniture"},
                    ]
                }
            }
        ]
    }
    person_analysis = {
        "images": [
            {
                "analysis": {
                    "elements": [
                        {"name": "woman", "category": "person"},
                    ]
                }
            }
        ]
    }

    product_prompt = _fallback_negative_prompt("image_edit", ["product.png"], product_analysis)
    person_prompt = _fallback_negative_prompt("image_edit", ["person.png"], person_analysis)

    assert "changed preserved spatial relationship" in product_prompt
    assert "extra limbs" not in product_prompt
    assert "extra limbs" in person_prompt


class ConversationPlanningLLM:
    def __init__(self):
        self.histories = []

    async def plan(self, **kwargs):
        self.histories.append(kwargs["conversation_history"])
        return {
            "intent": kwargs["intent"],
            "workflow": kwargs["workflow"],
            "prompt": kwargs["message"],
            "input_images": kwargs["input_images"],
            "seed": None,
            "requires_human_confirmation": False,
        }


class BoundedHistoryLLM:
    def __init__(self):
        self.classifier_histories = []
        self.planner_histories = []

    async def classify_request(self, **kwargs):
        self.classifier_histories.append(kwargs["conversation_history"])
        return RequestClassification(
            intent="general_chat",
            apply_saved_preferences=False,
            retrieve_knowledge=False,
        )

    async def plan(self, **kwargs):
        self.planner_histories.append(kwargs["conversation_history"])
        return {
            "intent": "general_chat",
            "workflow": kwargs["workflow"],
            "prompt": "",
            "negative_prompt": "",
            "response": f"收到 {kwargs['message']}",
            "input_images": [],
            "tool_calls": [],
        }


def test_checkpoint_history_is_bounded_before_classifier_and_planner(tmp_path) -> None:
    llm = BoundedHistoryLLM()
    checkpoint_path = tmp_path / "bounded-history.sqlite"

    async def run_turns():
        async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
            await saver.setup()
            graph = build_graph(
                CompletedComfyUITool(),
                InMemoryMemoryStore(),
                llm=llm,
                default_dry_run=True,
                checkpointer=saver,
                # Keep testing the previous deployment's smaller, configurable window.
                classifier_history_limit=6,
                planner_history_limit=8,
            )
            state = None
            for index in range(8):
                state = await run_agent(
                    graph,
                    AgentRequest(
                        message=f"第 {index} 轮临时信息",
                        dry_run=True,
                        session_id="bounded-history",
                    ),
                )
            return state

    state = asyncio.run(run_turns())

    assert len(llm.classifier_histories[-1]) == 6
    assert llm.classifier_histories[-1][0]["content"] == "第 4 轮临时信息"
    assert len(llm.planner_histories[-1]) == 8
    assert llm.planner_histories[-1][0]["content"] == "第 3 轮临时信息"
    assert state["diagnostics"]["classifier"]["history_available"] == 14
    assert state["diagnostics"]["classifier"]["history_injected"] == 6
    assert state["diagnostics"]["planner"]["history_available"] == 14
    assert state["diagnostics"]["planner"]["history_injected"] == 8


def test_sqlite_checkpoint_restores_session_and_supplies_history(tmp_path) -> None:
    llm = ConversationPlanningLLM()
    checkpoint_path = tmp_path / "checkpoints.sqlite"

    async def run_turns():
        async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
            await saver.setup()
            graph = build_graph(
                CompletedComfyUITool(),
                InMemoryMemoryStore(),
                llm=llm,
                default_dry_run=True,
                checkpointer=saver,
            )
            first = await run_agent(
                graph,
                AgentRequest(
                    message="Create a mountain poster",
                    dry_run=True,
                    session_id="learning-session",
                ),
            )
            assert len(first["conversation_history"]) == 2

        # Reopen the database to simulate an Agent process restart.
        async with AsyncSqliteSaver.from_conn_string(str(checkpoint_path)) as saver:
            await saver.setup()
            graph = build_graph(
                CompletedComfyUITool(),
                InMemoryMemoryStore(),
                llm=llm,
                default_dry_run=True,
                checkpointer=saver,
            )
            second = await run_agent(
                graph,
                AgentRequest(
                    message="Continue the previous image as a night scene",
                    dry_run=True,
                    session_id="learning-session",
                ),
                revision_context={"previous_plan": first["plan"]},
            )
            third = await run_agent(
                graph,
                AgentRequest(
                    message="Create a Kyoto alley scene",
                    dry_run=True,
                    session_id="learning-session",
                ),
            )
        return second, first["response_message"], third

    state, first_response, third = asyncio.run(run_turns())

    assert [turn["role"] for turn in state["conversation_history"]] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert state["conversation_history"][0]["content"] == "Create a mountain poster"
    assert llm.histories[1][0] == {
        "role": "user",
        "content": "Create a mountain poster",
    }
    assert llm.histories[1][1]["role"] == "assistant"
    assert llm.histories[1][1]["content"].startswith(first_response)
    assert "Create a mountain poster" in llm.histories[1][1]["content"]
    assert llm.histories[2] == []
    assert third["diagnostics"]["planner"]["history_available"] == 4
    assert third["diagnostics"]["planner"]["history_injected"] == 0
    assert len(third["conversation_history"]) == 6
