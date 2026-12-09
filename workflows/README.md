# ComfyUI Workflows

The agent includes separate API-format workflows for text-to-image generation
and reference-image editing:

- `text_to_image_z_image_turbo.json` generates from a prompt and takes no input
  images. It follows the local ComfyUI Z-Image Turbo generation graph.
- `image_edit_qwen_2509.json` edits one to three reference images and is the
  runnable local Qwen edit workflow.
- `image_edit_qwen_2511.json` is a newer edit graph whose model availability
  must be verified against the local ComfyUI installation.

When the request does not name a workflow, the agent chooses the Z-Image
workflow for `text_to_image` intent and the Qwen workflow for `image_edit`
intent, preferring a compatible workflow present in the configured allowlist.
Explicit workflow selections remain respected.

`image_edit_qwen_2511.json` is an API prompt graph expanded from
`ComfyUI/blueprints/Image Edit (Qwen 2511).json`. It has not yet been emitted
by ComfyUI's UI export because the ComfyUI server was unavailable during setup.
Once ComfyUI is running, export this workflow with **Save (API Format)** and
compare the exported graph before treating it as the authoritative version.

`image_edit_qwen_2509.json` is the runnable local fallback for the currently
installed model set. It uses `qwen_image_edit_2509_fp8_e4m3fn.safetensors` with
the 4-step Lightning LoRA and an AuraFlow shift of `3.1`. A live comparison
using the same prompt, reference image, and seed produced random-noise output
at shift `1.73` and a decoded image at shift `3.1`.
Use this workflow until the Qwen 2511 UNet is installed and its API-format
export is available.

The image-edit graphs expect these agent placeholders:

- `{{prompt}}` for the positive edit instruction.
- `{{negative_prompt}}` for optional unwanted visual qualities.
- `{{seed}}` for the sampler seed.
- `{{input_image_1}}` through `{{input_image_3}}` for uploaded ComfyUI input
  image names. The first image is required; the other two are optional.

The Z-Image graph expects `{{prompt}}`, `{{negative_prompt}}`, and `{{seed}}`;
it creates its own 1024x1024 latent image and does not use `LoadImage`.

For text-to-image requests, the agent submits `/prompt` without uploading any
references. For edits, it uploads local input files first and removes unused
optional image nodes when fewer than three images are provided. `SaveImage`
writes outputs under ComfyUI's configured output directory using each
workflow's `imggen-agent/...` prefix.

