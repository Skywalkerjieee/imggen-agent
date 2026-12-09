# ComfyUI Model Compatibility

中文检索摘要：ComfyUI loader 中的模型标识必须与已安装文件名和目录完全一致，近似名称不能通过校验。Qwen 2509、Qwen 2511 和 Z-Image Turbo 各自使用不同的 UNET、CLIP、VAE 或 LoRA；提交前应以运行中 ComfyUI 的 `/object_info` 和模型选择列表为准。

ComfyUI validates each workflow loader against models installed in the matching model directory. Each loader value must exactly match a choice reported by ComfyUI; a similar filename or a model in the wrong directory is not sufficient.

The local `image_edit_qwen_2509.json` workflow uses UNET `qwen_image_edit_2509_fp8_e4m3fn.safetensors`, LoRA `Qwen-Image-Edit-2509-Lightning-4steps-V1.0-bf16.safetensors`, VAE `qwen_image_vae.safetensors`, and CLIP `qwen_2.5_vl_7b_fp8_scaled.safetensors`. Verify these choices against the running ComfyUI installation before submitting.

The `image_edit_qwen_2511.json` graph refers to UNET `qwen_image_edit_2511_bf16.safetensors`. It is usable only when that file appears in ComfyUI's UNET choices. Its API-format export is not yet verified.

The `text_to_image_z_image_turbo.json` workflow uses UNET `z_image_turbo_bf16.safetensors`, CLIP `qwen_3_4b.safetensors` with type `lumina2`, and VAE `ae.safetensors`. Its sampler graph uses AuraFlow shift `3`, 10 steps, CFG `1.5`, `res_multistep`, and the `simple` scheduler. These selections follow the local ComfyUI Z-Image Turbo generation graph; the running server's `/object_info` response remains authoritative for installed model choices and node availability.
