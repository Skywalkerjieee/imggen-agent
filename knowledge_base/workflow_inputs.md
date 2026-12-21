# Image Workflow Inputs

中文检索摘要：Agent 按任务类型选择默认工作流，用户明确指定的工作流优先。文生图不需要参考图；图像编辑工作流按输入占位符要求参考图。dry-run 不上传图片，也不能证明运行中的 ComfyUI 已加载对应模型。

Text-to-image workflows do not use reference images. For `text_to_image_z_image_turbo` and `text_to_image_anima_base_v1`, leave `input_images` empty and replace `{{prompt}}`, `{{negative_prompt}}`, and `{{seed}}`. The Z-Image workflow creates its own latent and accepts zero reference images.

The Qwen edit workflows `image_edit_qwen_2509`, `image_edit_qwen_2511`, and `image_edit_qwen_2511_lightning` accept one to three reference images. The first image is required and the second and third are optional. The agent uploads local files to ComfyUI and substitutes the returned names into `{{input_image_1}}` through `{{input_image_3}}`.

Keep user-provided paths unchanged while planning. A dry run plans without uploading or submitting, so it does not validate local paths or the running ComfyUI model choices. Workflow preflight derives image requirements from placeholders: text-to-image accepts zero references, while edit workflows require at least one.
