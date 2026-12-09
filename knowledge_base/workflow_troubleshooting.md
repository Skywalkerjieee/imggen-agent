# ComfyUI Workflow Validation Troubleshooting

中文检索摘要：遇到 `prompt_outputs_failed_validation` 或 loader 的 `Value not in list` 时，应把工作流中的精确模型文件名与 ComfyUI 模型选择器或 `/object_info` 返回值逐项核对。缺少输入图时，检查一至三张本地图片及 `input_image_1` 至 `input_image_3` 占位符。Agent dry-run 成功不代表 ComfyUI 一定接受该工作流。

If ComfyUI reports `prompt_outputs_failed_validation` or `Value not in list` for a loader input, compare the workflow's exact model filename with the choices in the running ComfyUI model selector or `/object_info` response. Install the model in the directory expected by that loader, or select a model that is already installed and update the workflow. Restart ComfyUI after changing model files if its available choices do not refresh.

If ComfyUI reports a missing input image, check that the request supplies one to three existing image files and that the workflow's `LoadImage` nodes still contain the expected `{{input_image_1}}` through `{{input_image_3}}` placeholders. A successful Agent dry-run only confirms planning and retrieval; it does not prove that ComfyUI will accept the workflow.
