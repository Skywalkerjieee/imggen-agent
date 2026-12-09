# Image Generation Workflow Notes

中文检索摘要：Agent 会先识别意图并规划任务，再把 API format 工作流提交到 ComfyUI。默认文生图选择 `text_to_image_z_image_turbo`，参考图编辑选择 `image_edit_qwen_2509`；用户显式指定工作流时优先使用指定值。文生图不需要参考图，Qwen 2509 编辑需要一至三张参考图。提交前会检查节点类型和模型标识是否存在。

The image agent classifies the request, plans a task, then submits the selected API-format workflow from `agent/workflows` to ComfyUI. By default, text-to-image requests use `text_to_image_z_image_turbo`; edits that use a reference image use `image_edit_qwen_2509`. An explicitly selected workflow takes precedence. The workflow file defines its nodes and placeholders.

Before submitting a workflow, verify that every model identifier in its loader nodes exactly matches a model installed in ComfyUI. A model that is absent from a loader's available choices causes prompt validation to fail before generation starts.

Keep user-provided image paths unchanged during planning. Text-to-image requires no input images; the Z-Image graph creates an empty latent image. The Qwen 2509 edit workflow requires one to three references. Before submission, preflight checks that workflow node classes and selected model names are available in ComfyUI.

Task memory stores preferences and prior requests. This separate knowledge base stores workflow, model, and troubleshooting notes. Markdown and text files here are indexed into `imggen_agent_knowledge` at Agent startup.
