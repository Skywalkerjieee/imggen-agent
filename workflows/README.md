# ComfyUI Workflows

The agent includes separate API-format workflows for text-to-image generation
and reference-image editing.

- `text_to_image_z_image_turbo.json` generates from a prompt and takes no input images.
- `text_to_image_anima_base_v1.json` generates 1024x1024 anime-style images with Anima Base v1 and takes no input images.
- `image_edit_qwen_2509.json` edits one to three reference images with Qwen 2509 and its matching four-step Lightning LoRA.
- `image_edit_qwen_2511.json` edits one to three reference images with the locally installed Qwen-Image-Edit-2511 INT8 ConvRot model.
- `image_edit_qwen_2511_lightning.json` is the optional four-step Qwen 2511 edit graph and requires the matching 2511 Lightning LoRA.

When the request does not name a workflow, the agent chooses the Z-Image workflow for `text_to_image` intent and the Qwen 2509 workflow for `image_edit` intent, preferring a compatible workflow present in the configured allowlist. `workflow_check` does not guess a generation workflow. It checks a named template or lists available templates when no name is provided. Explicit workflow selections remain respected.

`text_to_image_anima_base_v1.json` follows `ComfyUI/blueprints/Text to Image (Anima Base 1.0).json`. It uses the Anima diffusion model, Qwen 3 0.6B text encoder, and Qwen Image VAE. Its baseline is 30 steps at CFG 4 with the `er_sde` sampler and `simple` scheduler.

`image_edit_qwen_2511.json` uses `qwen_image_edit_2511_int8_convrot.safetensors`. Its quality path uses 40 steps and CFG 4. The Lightning variant applies `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors`, uses four steps and CFG 1, and is intended for faster previews.

The 2509 and 2511 workflows remain separate because their UNET and Lightning LoRA files are version-specific. Do not substitute a 2509 file in a 2511 workflow or rename it to make the loader accept it.

The image-edit graphs expect these agent placeholders:

- `{{prompt}}` for the positive edit instruction.
- `{{negative_prompt}}` for optional unwanted visual qualities.
- `{{seed}}` for the sampler seed.
- `{{input_image_1}}` through `{{input_image_3}}` for uploaded ComfyUI input image names. The first image is required; the other two are optional.

The text-to-image graphs expect `{{prompt}}`, `{{negative_prompt}}`, and `{{seed}}`. They create their own latent image and do not use `LoadImage`.

For text-to-image requests, the agent submits `/prompt` without uploading references. For edits, it uploads local input files first and removes unused optional image nodes when fewer than three images are provided. `SaveImage` writes outputs under ComfyUI's configured output directory using each workflow's `imggen-agent/...` prefix.
