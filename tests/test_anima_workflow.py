"""验证旧偏好引用的工作流实际连接到 Turbo 权重和采样参数。"""

from pathlib import Path

from app.tools.workflow_loader import WorkflowLoader


def test_saved_anima_workflow_uses_turbo_checkpoint():
    loader = WorkflowLoader(Path(__file__).resolve().parents[1] / "workflows")
    graph = loader.load(
        "text_to_image_anima_base_v1",
        {"prompt": "snow", "negative_prompt": "blur", "seed": 42},
    )
    sampler = next(node["inputs"] for node in graph.values() if node["class_type"] == "KSampler")
    model = graph[sampler["model"][0]]
    assert model["class_type"] == "UNETLoader"
    assert model["inputs"]["unet_name"] == "anima-turbo-v1.2.safetensors"
    assert (sampler["steps"], sampler["cfg"], sampler["seed"]) == (8, 2, 42)
    assert graph[sampler["positive"][0]]["inputs"]["text"] == "snow"
    assert graph[sampler["negative"][0]]["inputs"]["text"] == "blur"
