# Image Generation Workflow Notes

中文检索摘要：Agent 默认文生图使用 `text_to_image_z_image_turbo`，也可显式选择 Anima Turbo v1.2（8 步，CFG 2）；参考图编辑支持 Qwen 2509、Qwen 2511 和 Qwen 2511 Lightning。Anima 适合动漫风格文生图，图像任务提示词统一翻译并重写为英文，Qwen 2511 普通模式侧重编辑质量，Lightning 模式使用匹配的四步 LoRA 进行快速预览。提交前会检查工作流节点和模型标识是否存在。

The image agent classifies the request, plans a task, then submits the selected API-format workflow from `agent/workflows` to ComfyUI. By default, text-to-image requests use `text_to_image_z_image_turbo`, while edits with a reference image use `image_edit_qwen_2509`. Explicit workflow selections remain respected. The available explicit workflows also include `text_to_image_anima_base_v1`, `image_edit_qwen_2511`, and `image_edit_qwen_2511_lightning`. Z-Image accepts zero reference images and creates its own latent.

Anima Turbo v1.2 (workflow ID `text_to_image_anima_base_v1`) is the anime-focused text-to-image option. Its prompt and negative prompt should be written in English because the text encoder follows English prompt semantics. Qwen-Image-Edit-2511 is the newer instruction-following edit option. Its normal graph uses the local INT8 ConvRot UNET. Its Lightning graph trades sampling steps for faster previews and must use the matching 2511 LoRA.

Before submitting a workflow, verify that every model identifier in its loader nodes exactly matches a model installed in ComfyUI. A model that is absent from a loader's available choices causes prompt validation to fail before generation starts.

Keep user-provided image paths unchanged during planning. Text-to-image requires no input images. Qwen edit workflows require one to three references. Before submission, preflight checks workflow node classes and selected model names against the running ComfyUI instance.

Task memory stores preferences and prior requests. This separate knowledge base stores workflow, model, and troubleshooting notes. Markdown and text files here are indexed into `imggen_agent_knowledge` at Agent startup.
