"""本地 LLM 的共享输出策略。

语言偏好属于产品级行为，应由每次生成系统提示词明确声明，而不是依赖
知识库检索结果。这样即使没有命中知识库，所有用户可见输出仍保持一致。
"""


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


OUTPUT_MARKDOWN_POLICY = (
    "格式策略：所有面向用户的 response 使用 GitHub Flavored Markdown。普通短句可直接作为段落；"
    "当内容包含多个并列项目或有序步骤时，必须使用 Markdown 列表，并让每一项独占一行。"
    "有序列表必须写成类似 `1. 第一项\\n2. 第二项` 的形式，禁止把 `1. ... 2. ...` 等多个编号项"
    "挤在同一行。不要用代码块包裹整段回复。"
)

