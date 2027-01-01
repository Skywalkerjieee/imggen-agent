# ComfyUI Model Compatibility

中文检索摘要：ComfyUI loader 模型兼容要求是模型标识与已安装文件名和目录完全一致。查询 Qwen 编辑工作流的 loader 模型时，应核对 UNET、LoRA、VAE 和 CLIP 文件名。`image_edit_qwen_2511` can run only when the exact UNET file `qwen_image_edit_2511_int8_convrot.safetensors` is installed. Anima Turbo v1.2 使用 `anima-turbo-v1.2.safetensors`、`qwen_3_06b_base.safetensors` 和 `qwen_image_vae.safetensors`；Qwen 2511 普通模式使用 INT8 ConvRot 主模型，Lightning 模式必须配套 2511 四步 LoRA。提交前以运行中 ComfyUI 的 `/object_info` 和模型选择列表为准。

ComfyUI validates each workflow loader against models installed in the matching model directory. Each loader value must exactly match a choice reported by ComfyUI. A similar filename or a model in the wrong directory is not sufficient.

The local `image_edit_qwen_2509.json` workflow uses UNET `qwen_image_edit_2509_fp8_e4m3fn.safetensors`, LoRA `Qwen-Image-Edit-2509-Lightning-4steps-V1.0-bf16.safetensors`, VAE `qwen_image_vae.safetensors`, and CLIP `qwen_2.5_vl_7b_fp8_scaled.safetensors`.

The local `image_edit_qwen_2511.json` workflow uses UNET `qwen_image_edit_2511_int8_convrot.safetensors`, CLIP `qwen_2.5_vl_7b_fp8_scaled.safetensors`, and VAE `qwen_image_vae.safetensors`. The optional `image_edit_qwen_2511_lightning.json` workflow additionally uses `Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors` from `models/loras`. Keep the 2511 model and LoRA paired by version. The BF16 model name from the graphical template is not part of the local API workflow.

The `text_to_image_anima_base_v1.json` workflow retains its original ID for saved preferences and uses UNET `anima-turbo-v1.2.safetensors`, CLIP `qwen_3_06b_base.safetensors` with type `stable_diffusion`, and VAE `qwen_image_vae.safetensors`. This full Turbo v1.2 model runs at 8 steps and CFG 2 without an additional Turbo LoRA.

The `text_to_image_z_image_turbo.json` workflow uses UNET `z_image_turbo_bf16.safetensors`, CLIP `qwen_3_4b.safetensors` with type `lumina2`, and VAE `ae.safetensors`. Its sampler graph uses AuraFlow shift 3, 10 steps, CFG 1.5, `res_multistep`, and the `simple` scheduler. The running server's `/object_info` response remains authoritative for installed model choices and node availability.
