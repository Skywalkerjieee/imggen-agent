import asyncio
import json
from pathlib import Path

import httpx

import app.tools.comfyui as comfyui_module
from app.tools.comfyui import ComfyUITool, WorkflowPreflightError
from app.tools.workflow_loader import WorkflowLoader

WORKFLOW_DIR = Path(__file__).parents[1] / "workflows"
MODEL_INPUT_NAMES = {
    "ckpt_name",
    "checkpoint_name",
    "clip_name",
    "control_net_name",
    "controlnet_name",
    "embedding_name",
    "lora_name",
    "model_name",
    "unet_name",
    "vae_name",
    "upscale_model",
}


def _object_info_for_workflow(workflow_name: str) -> dict:
    workflow = WorkflowLoader(WORKFLOW_DIR).load(workflow_name)
    object_info = {}
    for node in workflow.values():
        required = {}
        for input_name, value in node["inputs"].items():
            if input_name in {"image2", "image3"}:
                continue
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                spec = ["ANY"]
            elif input_name.casefold() in MODEL_INPUT_NAMES or input_name in {
                "device",
                "reference_latents_method",
                "sampler_name",
                "scheduler",
                "type",
                "upload",
                "weight_dtype",
            }:
                spec = [[value], {}]
            elif isinstance(value, bool):
                spec = ["BOOLEAN"]
            elif isinstance(value, int):
                spec = ["INT"]
            elif isinstance(value, float):
                spec = ["FLOAT"]
            else:
                spec = ["STRING"]
            required[input_name] = spec
        class_required = object_info.setdefault(
            node["class_type"], {"input": {"required": {}}}
        )["input"]["required"]
        for input_name, spec in required.items():
            previous = class_required.get(input_name)
            if (
                previous is not None
                and isinstance(previous, list)
                and len(previous) == 2
                and isinstance(previous[0], list)
                and isinstance(spec, list)
                and len(spec) == 2
                and isinstance(spec[0], list)
            ):
                previous[0] = list(dict.fromkeys([*previous[0], *spec[0]]))
            else:
                class_required[input_name] = spec
    return object_info


def test_qwen_api_workflow_graph_is_well_formed() -> None:
    workflow = WorkflowLoader(WORKFLOW_DIR).load("image_edit_qwen_2511")

    assert "nodes" not in workflow
    assert workflow["1"]["class_type"] == "LoadImage"
    assert workflow["13"]["class_type"] == "TextEncodeQwenImageEditPlus"
    assert workflow["17"]["class_type"] == "SaveImage"
    for node in workflow.values():
        assert set(node) == {"class_type", "inputs"}
        for value in node["inputs"].values():
            if isinstance(value, list):
                assert value[0] in workflow


def test_z_image_turbo_api_workflow_graph_is_well_formed() -> None:
    workflow = WorkflowLoader(WORKFLOW_DIR).load("text_to_image_z_image_turbo")

    assert "nodes" not in workflow
    assert workflow["1"]["class_type"] == "UNETLoader"
    assert workflow["2"]["class_type"] == "CLIPLoader"
    assert workflow["5"]["inputs"]["text"] == "{{prompt}}"
    assert workflow["6"]["inputs"]["text"] == "{{negative_prompt}}"
    assert workflow["7"]["class_type"] == "EmptyLatentImage"
    assert workflow["8"]["inputs"]["seed"] == "{{seed}}"
    assert workflow["10"]["class_type"] == "SaveImage"
    assert ComfyUITool._input_image_slots(workflow) == []
    for node in workflow.values():
        assert set(node) == {"class_type", "inputs"}
        for value in node["inputs"].values():
            if isinstance(value, list):
                assert value[0] in workflow


def test_submit_queues_z_image_workflow_without_uploading_references(monkeypatch) -> None:
    requests: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/object_info":
            return httpx.Response(
                200, json=_object_info_for_workflow("text_to_image_z_image_turbo")
            )

        assert request.url.path == "/prompt"
        workflow = json.loads(request.content)["prompt"]
        assert workflow["5"]["inputs"]["text"] == "A glass greenhouse above the ocean"
        assert workflow["6"]["inputs"]["text"] == "text, watermark, blur"
        assert workflow["8"]["inputs"]["seed"] == 456
        assert "{{" not in json.dumps(workflow)
        assert "input_image" not in json.dumps(workflow)
        return httpx.Response(200, json={"prompt_id": "comfy-prompt-t2i"})

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    result = asyncio.run(
        tool.submit(
            "text_to_image_z_image_turbo",
            "A glass greenhouse above the ocean",
            [],
            seed=456,
            dry_run=False,
            negative_prompt="text, watermark, blur",
        )
    )

    assert result["prompt_id"] == "comfy-prompt-t2i"
    assert result["status"] == "queued"
    assert [request.url.path for request in requests] == ["/object_info", "/prompt"]


def test_workflow_preflight_allows_zero_images_only_for_t2i(monkeypatch) -> None:
    requests: list[str] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        assert request.url.path == "/object_info"
        return httpx.Response(
            200, json=_object_info_for_workflow("text_to_image_z_image_turbo")
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    text_to_image = asyncio.run(
        tool.check_workflow("text_to_image_z_image_turbo", input_image_count=0)
    )
    image_edit = asyncio.run(
        tool.check_workflow("image_edit_qwen_2509", input_image_count=0)
    )

    assert text_to_image["status"] == "passed"
    assert image_edit["status"] == "blocked"
    assert any(issue["code"] == "missing_input_image" for issue in image_edit["issues"])
    assert requests == ["/object_info"]


def test_submit_uploads_image_and_queues_filled_workflow(
    tmp_path: Path, monkeypatch
) -> None:
    image_path = tmp_path / "source.png"
    image_path.write_bytes(b"test-image")
    requests: list[httpx.Request] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/object_info":
            return httpx.Response(200, json=_object_info_for_workflow("image_edit_qwen_2511"))
        if request.url.path == "/upload/image":
            return httpx.Response(200, json={"name": "source.png", "subfolder": "refs"})

        assert request.url.path == "/prompt"
        payload = json.loads(request.content)
        workflow = payload["prompt"]
        assert workflow["1"]["inputs"]["image"] == "refs/source.png"
        assert workflow["13"]["inputs"]["prompt"] == "make the sky blue"
        assert workflow["9"]["inputs"]["prompt"] == "blurry, distorted anatomy"
        assert workflow["15"]["inputs"]["seed"] == 123
        assert "18" not in workflow
        assert "19" not in workflow
        assert "image2" not in workflow["13"]["inputs"]
        assert "image3" not in workflow["13"]["inputs"]
        return httpx.Response(200, json={"prompt_id": "comfy-prompt-1"})

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    result = asyncio.run(
        tool.submit(
            "image_edit_qwen_2511",
            "make the sky blue",
            [str(image_path)],
            seed=123,
            dry_run=False,
            negative_prompt="blurry, distorted anatomy",
        )
    )

    assert result["prompt_id"] == "comfy-prompt-1"
    assert result["status"] == "queued"
    assert [request.url.path for request in requests] == [
        "/object_info",
        "/upload/image",
        "/prompt",
    ]


def test_submit_reuses_a_comfyui_output_as_the_next_reference(monkeypatch) -> None:
    requests: list[httpx.Request] = []
    output_url = (
        "http://comfyui.test/view?filename=previous.png&subfolder=imggen-agent&type=output"
    )

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/object_info":
            return httpx.Response(200, json=_object_info_for_workflow("image_edit_qwen_2509"))
        if request.url.path == "/view":
            return httpx.Response(200, content=b"previous-image")
        if request.url.path == "/upload/image":
            assert b"previous.png" in request.content
            assert b"previous-image" in request.content
            return httpx.Response(200, json={"name": "previous.png", "subfolder": "refs"})
        assert request.url.path == "/prompt"
        workflow = json.loads(request.content)["prompt"]
        assert workflow["1"]["inputs"]["image"] == "refs/previous.png"
        return httpx.Response(200, json={"prompt_id": "comfy-prompt-follow-up"})

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    result = asyncio.run(
        tool.submit(
            "image_edit_qwen_2509",
            "add warm paper lanterns",
            [output_url],
            dry_run=False,
        )
    )

    assert result["prompt_id"] == "comfy-prompt-follow-up"
    assert [request.url.path for request in requests] == [
        "/object_info",
        "/view",
        "/upload/image",
        "/prompt",
    ]


def test_download_output_image_rejects_non_output_urls() -> None:
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))
    for image_url in (
        "http://comfyui.test/view?filename=private.png&type=input",
        "http://comfyui.test/view?filename=../private.png&type=output",
        "http://example.test/view?filename=output.png&type=output",
    ):
        try:
            tool._validate_output_image_url(image_url)
        except ValueError:
            continue
        raise AssertionError(f"Expected output URL to be rejected: {image_url}")


def test_workflow_preflight_checks_model_choices_and_loaded_nodes(monkeypatch) -> None:
    object_info = _object_info_for_workflow("image_edit_qwen_2509")
    object_info.update(_object_info_for_workflow("image_edit_qwen_2511"))
    object_info["UNETLoader"]["input"]["required"]["unet_name"][0] = [
        "different_model.safetensors"
    ]
    object_info.pop("FluxKontextMultiReferenceLatentMethod")

    def handle_request(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/object_info"
        return httpx.Response(200, json=object_info)

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    reports = asyncio.run(_check_both_workflows(tool))

    assert reports[0]["status"] == "blocked"
    assert any(issue["code"] == "missing_model" for issue in reports[0]["issues"])
    assert reports[1]["status"] == "blocked"
    assert any(issue["code"] == "missing_node_class" for issue in reports[1]["issues"])


def test_workflow_preflight_rejects_empty_model_choices(monkeypatch) -> None:
    object_info = _object_info_for_workflow("image_edit_qwen_2509")
    object_info["UNETLoader"]["input"]["required"]["unet_name"][0] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/object_info"
        return httpx.Response(200, json=object_info)

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    report = asyncio.run(tool.check_workflow("image_edit_qwen_2509"))

    assert report["status"] == "blocked"
    assert any(issue["code"] == "missing_model" for issue in report["issues"])


def test_workflow_preflight_reports_malformed_template() -> None:
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))
    tool.workflow_loader.load = lambda *_args, **_kwargs: []

    report = asyncio.run(tool.check_workflow("broken"))

    assert report["status"] == "blocked"
    assert report["issues"][0]["code"] == "invalid_workflow"


def test_submit_stops_before_upload_when_preflight_is_blocked(tmp_path, monkeypatch) -> None:
    image_path = tmp_path / "reference.png"
    image_path.write_bytes(b"reference")
    object_info = _object_info_for_workflow("image_edit_qwen_2509")
    object_info["UNETLoader"]["input"]["required"]["unet_name"][0] = ["other.safetensors"]
    requests: list[str] = []

    def handle_request(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        assert request.url.path == "/object_info"
        return httpx.Response(200, json=object_info)

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    try:
        asyncio.run(
            tool.submit(
                "image_edit_qwen_2509",
                "edit the background",
                [str(image_path)],
                dry_run=False,
            )
        )
    except WorkflowPreflightError as exc:
        assert exc.report["status"] == "blocked"
        assert any(issue["code"] == "missing_model" for issue in exc.report["issues"])
    else:
        raise AssertionError("Expected workflow preflight to block submission")

    assert requests == ["/object_info"]


async def _check_both_workflows(tool: ComfyUITool) -> tuple[dict, dict]:
    first = await tool.check_workflow("image_edit_qwen_2509")
    second = await tool.check_workflow("image_edit_qwen_2511")
    return first, second


def test_2509_workflow_uses_local_models_and_removes_optional_placeholders(
    tmp_path: Path, monkeypatch
) -> None:
    image_path = tmp_path / "source.png"
    image_path.write_bytes(b"test-image")

    def handle_request(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/object_info":
            return httpx.Response(200, json=_object_info_for_workflow("image_edit_qwen_2509"))
        if request.url.path == "/upload/image":
            assert b"source.png" in request.content
            assert b"test-image" in request.content
            return httpx.Response(200, json={"name": "source.png", "subfolder": "refs"})

        payload = json.loads(request.content)
        workflow = payload["prompt"]
        assert workflow["4"]["inputs"]["unet_name"] == "qwen_image_edit_2509_fp8_e4m3fn.safetensors"
        assert workflow["2"]["inputs"]["shift"] == 3.1
        assert workflow["20"]["inputs"]["lora_name"] == (
            "Qwen-Image-Edit-2509-Lightning-4steps-V1.0-bf16.safetensors"
        )
        assert workflow["1"]["inputs"]["image"] == "refs/source.png"
        assert workflow["9"]["inputs"]["image1"] == ["1", 0]
        assert workflow["13"]["inputs"]["image1"] == ["1", 0]
        assert workflow["14"]["inputs"]["pixels"] == ["1", 0]
        assert workflow["9"]["inputs"]["prompt"] == "avoid blur"
        assert "{{input_image_2}}" not in json.dumps(workflow)
        assert "{{input_image_3}}" not in json.dumps(workflow)
        assert "18" not in workflow
        assert "19" not in workflow
        return httpx.Response(200, json={"prompt_id": "comfy-prompt-2509"})

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    result = asyncio.run(
        tool.submit(
            "image_edit_qwen_2509",
            "make the sky blue",
            [str(image_path)],
            seed=123,
            dry_run=False,
            negative_prompt="avoid blur",
        )
    )

    assert result["prompt_id"] == "comfy-prompt-2509"


def test_wait_for_result_polls_history_and_extracts_output_urls(monkeypatch) -> None:
    calls = 0

    def handle_request(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        assert request.url.path == "/history/prompt-1"
        calls += 1
        if calls == 1:
            return httpx.Response(200, json={})
        return httpx.Response(
            200,
            json={
                "prompt-1": {
                    "status": {"status_str": "success", "completed": True},
                    "outputs": {
                        "17": {
                            "images": [
                                {
                                    "filename": "qwen-2509_00001_.png",
                                    "subfolder": "imggen-agent",
                                    "type": "output",
                                }
                            ]
                        }
                    },
                }
            },
        )

    original_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle_request)
    monkeypatch.setattr(
        comfyui_module.httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(transport=transport, **kwargs),
    )
    tool = ComfyUITool("http://comfyui.test", WorkflowLoader(WORKFLOW_DIR))

    history = asyncio.run(tool.wait_for_result("prompt-1", poll_seconds=0))

    assert calls == 2
    assert tool.output_images(history) == [
        "http://comfyui.test/view?filename=qwen-2509_00001_.png&subfolder=imggen-agent&type=output"
    ]
