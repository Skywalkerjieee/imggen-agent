import asyncio
import inspect
import logging
import secrets
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app.assets import AssetStore
from app.product_assets import parse_product_asset_reference
from app.tools.workflow_loader import WorkflowLoader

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
logger = logging.getLogger(__name__)


class PromptSubmissionPersistenceError(RuntimeError):
    def __init__(self, prompt_id: str) -> None:
        self.prompt_id = prompt_id
        super().__init__("ComfyUI accepted the prompt but its ID could not be persisted")


class WorkflowPreflightError(RuntimeError):
    def __init__(self, report: dict[str, Any]) -> None:
        self.report = report
        issue_count = len(report.get("issues", []))
        super().__init__(
            f"Workflow preflight {report.get('status', 'failed')} for "
            f"'{report.get('workflow', 'unknown')}' ({issue_count} issue(s))"
        )


def _choice_values(input_spec: Any) -> list[str] | None:
    if not isinstance(input_spec, list) or not input_spec:
        return None
    choices = input_spec[0]
    if isinstance(choices, list) and all(isinstance(item, str) for item in choices):
        return choices
    return None


def _is_link(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and isinstance(value[0], str)
        and isinstance(value[1], int)
    )


def _is_template_value(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("{{") and value.endswith("}}")


def _walk_template_values(value: Any):
    if isinstance(value, dict):
        for item in value.values():
            yield from _walk_template_values(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_template_values(item)
    elif _is_template_value(value):
        yield value[2:-2].strip()


class ComfyUITool:
    max_analysis_image_bytes = 20 * 1024 * 1024
    object_info_cache_seconds = 30

    def __init__(
        self,
        base_url: str,
        workflow_loader: WorkflowLoader,
        timeout: float = 300,
        asset_store: AssetStore | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.workflow_loader = workflow_loader
        self.timeout = timeout
        self.asset_store = asset_store
        self._object_info_cache: dict[str, Any] | None = None
        self._object_info_cache_expires = 0.0
        self.prompt_submitted_callback = None

    async def check_workflow(
        self,
        workflow_name: str,
        input_image_count: int = 1,
    ) -> dict[str, Any]:
        """Check that ComfyUI has the workflow nodes and selected models/options."""
        if not 0 <= input_image_count <= 3:
            return {
                "status": "blocked",
                "workflow": workflow_name,
                "nodes_checked": 0,
                "models_checked": 0,
                "issues": [
                    {
                        "code": "invalid_input_image_count",
                        "message": "input_image_count must be between 0 and 3",
                    }
                ],
            }

        try:
            workflow = self.workflow_loader.load(workflow_name)
            if not isinstance(workflow, dict) or not workflow:
                raise ValueError("Workflow must be a non-empty object")
            image_slots = self._input_image_slots(workflow)
            if image_slots and input_image_count < 1:
                return {
                    "status": "blocked",
                    "workflow": workflow_name,
                    "nodes_checked": 0,
                    "models_checked": 0,
                    "issues": [
                        {
                            "code": "missing_input_image",
                            "message": "This workflow requires at least one input image",
                        }
                    ],
                }
            if image_slots and input_image_count > max(image_slots):
                return {
                    "status": "blocked",
                    "workflow": workflow_name,
                    "nodes_checked": 0,
                    "models_checked": 0,
                    "issues": [
                        {
                            "code": "too_many_input_images",
                            "message": f"This workflow accepts at most {max(image_slots)} input images",
                        }
                    ],
                }
            if image_slots:
                self._remove_unused_optional_images(workflow, input_image_count)
        except (OSError, TypeError, ValueError) as exc:
            return {
                "status": "blocked",
                "workflow": workflow_name,
                "nodes_checked": 0,
                "models_checked": 0,
                "issues": [{"code": "invalid_workflow", "message": str(exc)}],
            }

        try:
            object_info = await self._get_object_info()
        except (httpx.HTTPError, OSError, TypeError, ValueError) as exc:
            return {
                "status": "unavailable",
                "workflow": workflow_name,
                "nodes_checked": 0,
                "models_checked": 0,
                "issues": [
                    {
                        "code": "comfyui_unavailable",
                        "message": f"Could not read ComfyUI node information: {exc}",
                    }
                ],
            }

        issues: list[dict[str, Any]] = []
        models_checked = 0
        for node_id, node in workflow.items():
            class_type = node.get("class_type") if isinstance(node, dict) else None
            node_inputs = node.get("inputs", {}) if isinstance(node, dict) else {}
            if not isinstance(class_type, str) or not isinstance(node_inputs, dict):
                issues.append(
                    {
                        "code": "invalid_workflow_node",
                        "node_id": str(node_id),
                        "message": "Workflow node must have class_type and inputs fields",
                    }
                )
                continue

            definition = object_info.get(class_type)
            if not isinstance(definition, dict):
                issues.append(
                    {
                        "code": "missing_node_class",
                        "node_id": str(node_id),
                        "class_type": class_type,
                        "message": f"ComfyUI does not have node class '{class_type}' loaded",
                    }
                )
                continue

            input_definitions = definition.get("input")
            required_inputs = (
                input_definitions.get("required", {})
                if isinstance(input_definitions, dict)
                else None
            )
            if not isinstance(required_inputs, dict):
                issues.append(
                    {
                        "code": "invalid_node_definition",
                        "node_id": str(node_id),
                        "class_type": class_type,
                        "message": f"ComfyUI returned an invalid definition for '{class_type}'",
                    }
                )
                continue
            for input_name, input_spec in required_inputs.items():
                if input_name not in node_inputs:
                    issues.append(
                        {
                            "code": "missing_required_input",
                            "node_id": str(node_id),
                            "class_type": class_type,
                            "input": input_name,
                            "message": (
                                f"Workflow node {node_id} ({class_type}) is missing required "
                                f"input '{input_name}'"
                            ),
                        }
                    )
                    continue

                selected = node_inputs[input_name]
                choices = _choice_values(input_spec)
                if choices is None or _is_link(selected) or _is_template_value(selected):
                    continue
                if input_name.casefold() in MODEL_INPUT_NAMES:
                    models_checked += 1
                if isinstance(selected, str) and selected not in choices:
                    model_input = input_name.casefold() in MODEL_INPUT_NAMES
                    issues.append(
                        {
                            "code": "missing_model" if model_input else "invalid_choice",
                            "node_id": str(node_id),
                            "class_type": class_type,
                            "input": input_name,
                            "selected": selected,
                            "available": choices[:100],
                            "message": (
                                f"Selected {'model' if model_input else 'value'} '{selected}' "
                                f"is not available for {class_type}.{input_name}"
                            ),
                        }
                    )

        return {
            "status": "blocked" if issues else "passed",
            "workflow": workflow_name,
            "nodes_checked": len(workflow),
            "models_checked": models_checked,
            "issues": issues,
        }

    async def _get_object_info(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._object_info_cache is not None and now < self._object_info_cache_expires:
            return self._object_info_cache

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(f"{self.base_url}/object_info")
            response.raise_for_status()
            data = response.json()
        if not isinstance(data, dict):
            raise TypeError("ComfyUI /object_info returned an invalid response")
        self._object_info_cache = data
        self._object_info_cache_expires = now + self.object_info_cache_seconds
        return data

    async def submit(
        self,
        workflow_name: str,
        prompt: str,
        input_images: list[str],
        seed: int | None = None,
        dry_run: bool = True,
        negative_prompt: str = "",
        user_id: str | None = None,
        allow_local_paths: bool = True,
    ) -> dict[str, Any]:
        prompt_id = str(uuid.uuid4())
        if dry_run:
            return {
                "prompt_id": prompt_id,
                "status": "planned",
                "workflow": workflow_name,
                "workflow_check": {"status": "skipped", "reason": "dry_run"},
            }

        if len(input_images) > 3:
            raise ValueError("A maximum of 3 input images is supported")

        workflow_template = self.workflow_loader.load(workflow_name)
        image_slots = self._input_image_slots(workflow_template)
        if image_slots and not input_images:
            raise ValueError("This workflow requires at least one input image")
        if image_slots and len(input_images) > max(image_slots):
            raise ValueError(f"This workflow accepts at most {max(image_slots)} input images")

        workflow_check = await self.check_workflow(workflow_name, len(input_images))
        if workflow_check["status"] != "passed":
            raise WorkflowPreflightError(workflow_check)

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            uploaded_images = [
                await self._upload_image(
                    client,
                    image,
                    user_id=user_id,
                    allow_local_paths=allow_local_paths,
                )
                for image in input_images
            ]
            workflow = self.workflow_loader.load(
                workflow_name,
                {
                    "prompt": prompt,
                    "negative_prompt": negative_prompt,
                    "seed": seed if seed is not None else secrets.randbelow(2**53),
                    **{
                        f"input_image_{index}": image
                        for index, image in enumerate(uploaded_images, 1)
                    },
                },
            )
            if image_slots:
                for index in range(len(uploaded_images) + 1, max(image_slots) + 1):
                    node_id = str(16 + index)
                    if node_id in workflow:
                        workflow[node_id]["inputs"]["image"] = ""
                self._remove_unused_optional_images(workflow, len(uploaded_images))
            payload = {"prompt": workflow, "client_id": "imggen-agent"}
            response = await client.post(f"{self.base_url}/prompt", json=payload)
            response.raise_for_status()
            data = response.json()
        accepted_prompt_id = str(data.get("prompt_id", prompt_id))
        if callable(self.prompt_submitted_callback):
            try:
                callback_result = self.prompt_submitted_callback(accepted_prompt_id)
                if inspect.isawaitable(callback_result):
                    await callback_result
            except Exception as exc:
                logger.exception("Unable to persist accepted ComfyUI prompt id")
                raise PromptSubmissionPersistenceError(accepted_prompt_id) from exc
        return {
            "prompt_id": accepted_prompt_id,
            "status": "queued",
            "workflow": workflow_name,
            "workflow_check": workflow_check,
        }

    async def _upload_image(
        self,
        client: httpx.AsyncClient,
        image_path: str,
        *,
        user_id: str | None = None,
        allow_local_paths: bool = True,
    ) -> str:
        product_asset_id = parse_product_asset_reference(image_path)
        product_assets = getattr(self, "product_asset_service", None)
        if product_asset_id is not None and product_assets is not None:
            if user_id is None:
                raise ValueError("A user identity is required to load image assets")
            asset, image_bytes = product_assets.read_owned(user_id, product_asset_id)
            if asset.kind not in {"input", "output"}:
                raise ValueError("Only image assets can be sent to ComfyUI")
            response = await client.post(
                f"{self.base_url}/upload/image",
                data={"type": "input", "overwrite": "false"},
                files={"image": (asset.filename or str(asset.id), image_bytes, asset.content_type)},
            )
            response.raise_for_status()
            uploaded = response.json()
            name = uploaded["name"]
            subfolder = uploaded.get("subfolder", "")
            return f"{subfolder}/{name}" if subfolder else name
        if self.asset_store is not None and self.asset_store.is_reference(image_path):
            if user_id is None:
                raise ValueError("A user identity is required to load image assets")
            image_bytes, content_type = self.asset_store.read(user_id, image_path)
            asset = self.asset_store.resolve(user_id, image_path)
            response = await client.post(
                f"{self.base_url}/upload/image",
                data={"type": "input", "overwrite": "false"},
                files={"image": (asset.path.name, image_bytes, content_type)},
            )
            response.raise_for_status()
            uploaded = response.json()
            name = uploaded["name"]
            subfolder = uploaded.get("subfolder", "")
            return f"{subfolder}/{name}" if subfolder else name

        parsed = urlsplit(image_path)
        if not allow_local_paths:
            raise ValueError("Authenticated requests must use owned image asset references")
        if parsed.scheme in {"http", "https"}:
            filename = self._validate_output_image_url(image_path)
            image_bytes = await self.download_output_image(image_path)
            response = await client.post(
                f"{self.base_url}/upload/image",
                data={"type": "input", "overwrite": "false"},
                files={"image": (filename, image_bytes, "application/octet-stream")},
            )
            response.raise_for_status()
            uploaded = response.json()
            name = uploaded["name"]
            subfolder = uploaded.get("subfolder", "")
            return f"{subfolder}/{name}" if subfolder else name

        path = Path(image_path).expanduser()
        if not path.is_file():
            raise ValueError(f"Input image does not exist or is not a file: {image_path}")

        with path.open("rb") as image_file:
            response = await client.post(
                f"{self.base_url}/upload/image",
                data={"type": "input", "overwrite": "false"},
                files={"image": (path.name, image_file, "application/octet-stream")},
            )
        response.raise_for_status()
        uploaded = response.json()
        name = uploaded["name"]
        subfolder = uploaded.get("subfolder", "")
        return f"{subfolder}/{name}" if subfolder else name

    def _remove_unused_optional_images(self, workflow: dict[str, Any], image_count: int) -> None:
        for index in range(image_count + 1, 4):
            node_id = str(16 + index)
            workflow.pop(node_id, None)
            for encoder_id in ("9", "13"):
                encoder = workflow.get(encoder_id)
                inputs = encoder.get("inputs") if isinstance(encoder, dict) else None
                if isinstance(inputs, dict):
                    inputs.pop(f"image{index}", None)

    @staticmethod
    def _input_image_slots(workflow: dict[str, Any]) -> list[int]:
        slots = []
        for placeholder in _walk_template_values(workflow):
            if placeholder.startswith("input_image_"):
                suffix = placeholder.removeprefix("input_image_")
                if suffix.isdigit():
                    slots.append(int(suffix))
        return sorted(set(slots))

    async def wait_for_result(
        self,
        prompt_id: str,
        poll_seconds: float = 1.0,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        deadline = asyncio.get_running_loop().time() + (
            timeout_seconds if timeout_seconds is not None else self.timeout
        )
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            while True:
                response = await client.get(f"{self.base_url}/history/{prompt_id}")
                response.raise_for_status()
                history = response.json()
                if prompt_id in history:
                    return history[prompt_id]

                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for ComfyUI prompt {prompt_id}")
                await asyncio.sleep(min(poll_seconds, remaining))

    async def get_history(self, prompt_id: str) -> dict[str, Any] | None:
        """Read one ComfyUI history item without waiting or submitting work."""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.get(f"{self.base_url}/history/{prompt_id}")
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, dict):
            raise TypeError("ComfyUI /history returned an invalid response")
        history = payload.get(prompt_id)
        if history is None:
            return None
        if not isinstance(history, dict):
            raise TypeError("ComfyUI history item is invalid")
        return history

    def output_images(self, history: dict[str, Any]) -> list[str]:
        status = history.get("status", {})
        if status.get("status_str") != "success" or not status.get("completed", False):
            messages = status.get("messages", [])
            raise RuntimeError(f"ComfyUI task failed: {messages}")

        image_urls: list[str] = []
        for node_output in history.get("outputs", {}).values():
            for image in node_output.get("images", []):
                query = urlencode(
                    {
                        "filename": image["filename"],
                        "subfolder": image.get("subfolder", ""),
                        "type": image.get("type", "output"),
                    }
                )
                image_urls.append(f"{self.base_url}/view?{query}")

        if not image_urls:
            raise RuntimeError("ComfyUI task completed without output images")
        return image_urls

    async def persist_output_images(
        self,
        image_urls: list[str],
        user_id: str,
        task_id: str | None = None,
    ) -> list[str]:
        product_assets = getattr(self, "product_asset_service", None)
        if product_assets is not None:
            from uuid import UUID

            stored = []
            parsed_task_id = UUID(task_id) if task_id else None
            for image_url in image_urls:
                image_bytes = await self.download_output_image(image_url)
                asset = product_assets.save(
                    user_id,
                    image_bytes,
                    kind="output",
                    filename=None,
                    task_id=parsed_task_id,
                )
                stored.append(f"/api/assets/{asset.id}")
            return stored
        if self.asset_store is None:
            return image_urls
        stored: list[str] = []
        for image_url in image_urls:
            image_bytes = await self.download_output_image(image_url)
            asset = self.asset_store.save(user_id, image_bytes, bucket="outputs")
            stored.append(asset.reference)
        return stored

    async def download_output_image(
        self,
        image_url: str,
        *,
        user_id: str | None = None,
        allow_comfyui_url: bool = True,
    ) -> bytes:
        """Fetch only a ComfyUI /view URL produced by this client."""
        product_asset_id = parse_product_asset_reference(image_url)
        product_assets = getattr(self, "product_asset_service", None)
        if product_asset_id is not None and product_assets is not None:
            if user_id is None:
                raise ValueError("A user identity is required to load image assets")
            asset, image_bytes = product_assets.read_owned(user_id, product_asset_id)
            if asset.kind not in {"input", "output"}:
                raise ValueError("Only image assets can be used as image references")
            if len(image_bytes) > self.max_analysis_image_bytes:
                raise ValueError("Image is too large for local visual analysis")
            return image_bytes
        if self.asset_store is not None and self.asset_store.is_reference(image_url):
            if user_id is None:
                raise ValueError("A user identity is required to load image assets")
            image_bytes, _ = self.asset_store.read(user_id, image_url)
            if len(image_bytes) > self.max_analysis_image_bytes:
                raise ValueError("Image is too large for local visual analysis")
            return image_bytes
        if not allow_comfyui_url:
            raise ValueError("Authenticated requests must use owned image asset references")
        self._validate_output_image_url(image_url)
        async with (
            httpx.AsyncClient(timeout=self.timeout) as client,
            client.stream("GET", image_url) as response,
        ):
            response.raise_for_status()
            size_header = response.headers.get("content-length")
            if size_header and int(size_header) > self.max_analysis_image_bytes:
                raise ValueError("Image is too large for local visual analysis")
            chunks = bytearray()
            async for chunk in response.aiter_bytes():
                chunks.extend(chunk)
                if len(chunks) > self.max_analysis_image_bytes:
                    raise ValueError("Image is too large for local visual analysis")
            return bytes(chunks)

    def _validate_output_image_url(self, image_url: str) -> str:
        base = urlsplit(self.base_url)
        image = urlsplit(image_url)
        expected_path = f"{base.path.rstrip('/')}/view"
        if (image.scheme, image.netloc) != (
            base.scheme,
            base.netloc,
        ) or image.path != expected_path:
            raise ValueError("Only image outputs from the configured ComfyUI server are accepted")

        query = parse_qs(image.query, keep_blank_values=True)
        filenames = query.get("filename", [])
        if len(filenames) != 1 or not filenames[0] or query.get("type") != ["output"]:
            raise ValueError("Only ComfyUI output image URLs are accepted")
        filename = filenames[0]
        if filename in {".", ".."} or "/" in filename or "\\" in filename:
            raise ValueError("Invalid ComfyUI output filename")

        subfolders = query.get("subfolder", [""])
        if len(subfolders) != 1:
            raise ValueError("Invalid ComfyUI output subfolder")
        subfolder = subfolders[0]
        if (
            subfolder.startswith(("/", "\\"))
            or "\\" in subfolder
            or any(part in {".", ".."} for part in subfolder.split("/"))
        ):
            raise ValueError("Invalid ComfyUI output subfolder")
        return filename

    def read_input_image(
        self,
        image_path: str,
        *,
        user_id: str | None = None,
        allow_local_paths: bool = True,
    ) -> bytes:
        product_asset_id = parse_product_asset_reference(image_path)
        product_assets = getattr(self, "product_asset_service", None)
        if product_asset_id is not None and product_assets is not None:
            if user_id is None:
                raise ValueError("A user identity is required to load image assets")
            asset, image_bytes = product_assets.read_owned(user_id, product_asset_id)
            if asset.kind not in {"input", "output"}:
                raise ValueError("Only image assets can be used as image references")
            if len(image_bytes) > self.max_analysis_image_bytes:
                raise ValueError("Input image is too large")
            return image_bytes
        if self.asset_store is not None and self.asset_store.is_reference(image_path):
            if user_id is None:
                raise ValueError("A user identity is required to load image assets")
            image_bytes, _ = self.asset_store.read(user_id, image_path)
            if len(image_bytes) > self.max_analysis_image_bytes:
                raise ValueError("Image is too large for local visual analysis")
            return image_bytes
        if not allow_local_paths:
            raise ValueError("Authenticated requests must use owned image asset references")
        path = Path(image_path).expanduser()
        if not path.is_file():
            raise ValueError(f"Input image does not exist or is not a file: {image_path}")
        if path.stat().st_size > self.max_analysis_image_bytes:
            raise ValueError(f"Input image is too large for local visual analysis: {image_path}")
        return path.read_bytes()
