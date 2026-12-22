"""本地 LLM 的共享输出策略。

语言偏好属于产品级行为，应由每次生成系统提示词明确声明，而不是依赖
知识库检索结果。这样即使没有命中知识库，所有用户可见输出仍保持一致。
"""

import re

OUTPUT_LANGUAGE_POLICY = (
    "Language policy: all user-facing response text must use Simplified Chinese (简体中文). "
    "For image_prompt, text_to_image, and image_edit tasks, prompt and "
    "negative_prompt must be written in English and must not contain CJK characters. "
    "Translate the user's visual request, explicit exclusions, and any applicable "
    "saved preferences or visual guidance into precise English instead of copying "
    "non-English text. Use an established English or romanized form for names in "
    "image prompts. Do not copy English sentences "
    "into a Chinese user-facing response. Keep model names, workflow names, file "
    "paths, JSON field names, tool names, and internal enum values in their required "
    "original form."
)


def compile_positive_prompt(
    content_prompt: str,
    quality_tags: list[str],
    *,
    workflow: str = "",
    retrieved_prompt_tags: list[dict] | None = None,
) -> tuple[str, list[str]]:
    """Render text-to-image content and quality tags into the existing prompt field."""

    content = content_prompt.strip()
    tags: list[str] = []

    def add_tag(raw: object) -> None:
        tag = " ".join(str(raw).split()).strip(" ,")
        if tag and tag.casefold() not in {item.casefold() for item in tags}:
            tags.append(tag)

    if workflow == "text_to_image_anima_base_v1":
        # Anima 的基础质量 tags 来自用户实测约束，在知识检索失败时也需保留。
        add_tag("masterpiece")
        add_tag("best quality")
    retrieved_quality_entries: list[tuple[str, dict]] = []
    for item in retrieved_prompt_tags or []:
        metadata = item.get("metadata", {})
        if not isinstance(metadata, dict) or metadata.get("prompt_role") != "quality":
            continue
        retrieved_quality_entries.append((str(metadata.get("model_family", "generic")), metadata))

    # Generic baseline tags apply only when retrieval found no model-specific rule.
    # Otherwise a generic requirement such as `high quality` can conflict with the
    # model's own minimum set and leak into every compiled prompt.
    model_specific_entries = [
        metadata for family, metadata in retrieved_quality_entries if family != "generic"
    ]
    selected_entries = model_specific_entries or [
        metadata for _family, metadata in retrieved_quality_entries
    ]
    for metadata in selected_entries:
        required_tags = metadata.get("required_tags", [])
        if isinstance(required_tags, str):
            required_tags = [required_tags]
        if isinstance(required_tags, list):
            for tag in required_tags:
                add_tag(tag)
    for tag in quality_tags:
        add_tag(tag)
    if not tags:
        add_tag("high quality")
    rendered_tags = [
        tag
        for tag in tags
        if re.search(rf"(?<!\w){re.escape(tag)}(?!\w)", content, flags=re.IGNORECASE) is None
    ]
    prompt = content
    if rendered_tags:
        rendered_content = content.rstrip().rstrip(".,;:!?")
        prompt = (
            f"{rendered_content}, {', '.join(rendered_tags)}"
            if rendered_content
            else ", ".join(rendered_tags)
        )
    return prompt, tags


OUTPUT_MARKDOWN_POLICY = (
    "格式策略：所有面向用户的 response 使用 GitHub Flavored Markdown。普通短句可直接作为段落；"
    "当内容包含多个并列项目或有序步骤时，必须使用 Markdown 列表，并让每一项独占一行。"
    "有序列表必须写成类似 `1. 第一项\\n2. 第二项` 的形式，禁止把 `1. ... 2. ...` 等多个编号项"
    "挤在同一行。不要用代码块包裹整段回复。"
)

