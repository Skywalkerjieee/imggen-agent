# Image Workflow Inputs

中文检索摘要：文生图工作流不上传参考图，只替换英文 `prompt`、英文 `negative_prompt` 和 `seed`。Anima Base v1 与 Z-Image Turbo 都属于文生图；Qwen 2509、Qwen 2511 和 Qwen 2511 Lightning 支持一至三张参考图，第一张必需，后两张可选。dry-run 不上传图片，也不能证明运行中的 ComfyUI 已加载对应模型。

Text-to-image workflows do not use reference images. For `text_to_image_z_image_turbo` and `text_to_image_anima_base_v1`, leave `input_images` empty and replace `{{prompt}}`, `{{negative_prompt}}`, and `{{seed}}`.

The Qwen edit workflows `image_edit_qwen_2509`, `image_edit_qwen_2511`, and `image_edit_qwen_2511_lightning` accept one to three reference images. The first image is required and the second and third are optional. The agent uploads local files to ComfyUI and substitutes the returned names into `{{input_image_1}}` through `{{input_image_3}}`.

The normal Qwen 2511 graph uses the INT8 ConvRot UNET and quality settings. The Lightning graph uses the matching 2511 four-step LoRA and is intended for faster previews. Do not mix 2509 and 2511 model or LoRA files.

Keep user-provided paths unchanged while planning. A dry run plans without uploading or submitting, so it does not validate local paths or the running ComfyUI model choices. Workflow preflight derives image requirements from placeholders: text-to-image accepts zero references, while edit workflows require at least one.
