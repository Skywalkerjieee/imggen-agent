# Image Workflow Inputs

中文检索摘要：文生图与图像编辑使用不同工作流。`text_to_image_z_image_turbo` 的 `input_images` 必须为空，并替换正向提示词、负向提示词和 seed；`image_edit_qwen_2509` 接受一至三张参考图，对应 `input_image_1` 到 `input_image_3` 占位符。dry-run 只验证规划流程，不上传图片，也不能证明本地路径、ComfyUI 节点或模型加载器可用。

The agent uses separate workflow families for generation and editing. When no workflow is explicitly selected, `text_to_image` intent selects `text_to_image_z_image_turbo`, while `image_edit` intent selects `image_edit_qwen_2509` (or a compatible workflow available in the configured allowlist). An explicit workflow selection is preserved.

Text-to-image uses no reference image: leave `input_images` empty. The Z-Image workflow creates its own latent image and only substitutes `{{prompt}}`, `{{negative_prompt}}`, and `{{seed}}`.

The `image_edit_qwen_2509` workflow accepts one to three reference images. The first is required; the second and third are optional. Supply local file paths in `input_images`. The agent uploads each file to ComfyUI and substitutes the returned names into `{{input_image_1}}` through `{{input_image_3}}`.

Keep user-provided paths unchanged while planning. For a real edit submission, the ComfyUI tool checks that paths exist before upload. Dry-run mode plans without uploading or submitting, so it does not validate local paths or ComfyUI loader compatibility. Workflow preflight derives image requirements from placeholders in each workflow: text-to-image accepts zero references, while image-edit workflows with image placeholders require at least one.
