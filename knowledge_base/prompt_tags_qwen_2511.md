+++
knowledge_type = "prompt_tags"
prompt_role = "editing"
applies_to = ["image_edit"]
model_family = "qwen_image_edit_2511"
workflow_names = ["image_edit_qwen_2511", "image_edit_qwen_2511_lightning"]
tags = ["change only the requested area", "preserve unedited reference content"]
+++

# Qwen Image Edit 2511 prompt guidance

Write the requested edit first, followed by the target area's concrete appearance. State the authorized edit boundary and preserve only reference elements the user asked to keep or that must remain unchanged. Use observations from the reference image to identify those elements and their placement. Do not turn the full reference image into a new-scene caption. Quality tags used for text-to-image are not required for image editing.
