"""在知识检索之前解析文生图偏好。只允许选择已注册的工作流。"""

import re

from app.memory.classifier import extract_preference_text, is_task_request
from app.memory.models import MemoryItem


def reusable_text(item: MemoryItem) -> str | None:
    """保留独立偏好的条件句，旧版混合记录仍需剔除临时任务。"""
    meta = item.metadata or {}
    if item.memory_type != "semantic" or not item.enabled:
        return None
    # 版本 3 将偏好与任务分开写入。“生成/创建”可能只是触发条件的一部分。
    if meta.get("source") == "user" or (
        meta.get("memory_schema_version") == 3
        and meta.get("memory_scope") == "user_preference"
        and meta.get("source_kind") == "extracted_preference"
    ):
        return item.text.strip()
    text = extract_preference_text(item.text)
    if text is None and (
        meta.get("memory_scope") == "user_preference"
        or meta.get("source_kind") == "extracted_preference"
    ):
        text = item.text
    return text if text and not is_task_request(text) else None


# 别名仅用于识别模型名，不把任何画风绑定到特定模型。
_ALIASES = {
    "text_to_image_anima_base_v1": ("anima",),
    "text_to_image_z_image_turbo": ("z-image", "z image", "z_image", "zimage"),
}
_STYLES = {
    "anime illustration": ("二次元", "动漫", "日漫", "anime"),
    "photorealistic": ("写实", "真实摄影", "photorealistic"),
    "watercolor": ("水彩", "watercolor"),
    "oil painting": ("油画", "oil painting"),
}
_NEGATED = re.compile(
    r"(?:不要|不使用|不用|避免|禁止|别用|排除|忽略|不想|非(?!常)|without|avoid|\bno\b|\bnot\b)[^，。；,\n]*",
    re.IGNORECASE,
)


def _mentions(text: str, names: tuple[str, ...]) -> bool:
    """英文别名按完整单词识别，避免把 animal 当作 anima。"""
    for name in names:
        pattern = re.escape(name)
        if name.isascii():
            pattern = rf"(?<![a-z0-9_]){pattern}(?![a-z0-9_])"
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def named_workflow(text: str, allowed: set[str]) -> str | None:
    """只将无歧义的正向指名作为文生图约束，复杂选择留给规划器。"""
    matches = [
        name
        for name in allowed
        if name.startswith("text_to_image_")
        and _mentions(text, (name, name.replace("_", " "), *_ALIASES.get(name, ())))
    ]
    if len(matches) == 1:
        names = (matches[0], matches[0].replace("_", " "), *_ALIASES.get(matches[0], ()))
        if any(_mentions(clause, names) for clause in _NEGATED.findall(text)):
            return None
        return matches[0]
    return None


def _styles(text: str) -> set[str]:
    return {key for key, names in _STYLES.items() if _mentions(text, names)}


def discussion_style(history: list[dict[str, str]], message: str) -> str | None:
    """只取用户最近明确表达的单一画风，遇到否定、歧义或新话题不回溯。"""
    # 本轮已指定画风时沿用原始查询，避免附加旧画风或改变原检索排序。
    if _styles(message) or re.search(r"改用.+风格|换成.+风格|取消画风|不指定画风", message):
        return None
    for turn in reversed(history):
        if turn.get("role") != "user":
            continue
        text = turn["content"]
        for clause in reversed(re.split(r"[，。；,\n]", text)):
            styles = _styles(clause)
            if styles:
                if len(styles) == 1 and not _NEGATED.search(clause) and not re.search(
                    r"取消|算了|不要了|[?？]|吗$|还是.*(?:风格|画风).*好", clause
                ):
                    return next(iter(styles))
                return None
            if re.search(r"风格|画风|重新开始|新任务|全新|换个主题|忽略之前", clause):
                return None
    return None


def select_preferences(
    items: list[dict], message: str, allowed: set[str], explicit: str | None, limit: int
) -> tuple[list[dict], str | None, int]:
    """先按条件选择工作流，再匹配该工作流的风格。相同方向按检索顺序优先。"""
    # 本轮指名未安装的模型也不能擅自改用长期偏好。
    specified = named_workflow(message, set(_ALIASES) | allowed)
    selected = explicit
    styles = _styles(message)
    # “不要水印”不应取消画风偏好；“不要二次元，画山景”则不能按二次元路由。
    veto = any(
        _styles(clause)
        or "偏好" in clause
        or "记忆" in clause
        or "工作流" in clause
        or any(_mentions(clause, (name, *_ALIASES.get(name, ()))) for name in allowed)
        for clause in _NEGATED.findall(message)
    )
    routes, defaults, ordinary = [], [], []
    for item in items:
        text = item["text"]
        condition, marker, effect = text.partition("默认")
        if not marker or not (
            re.search(r"工作流|text_to_image_|workflow", text, re.IGNORECASE)
            or any(_mentions(text, names) for names in _ALIASES.values())
        ):
            ordinary.append(item)
            continue
        # 规则只参与规划，不允许被兜底逻辑逐字拼进图像提示词。
        target = named_workflow(effect, allowed)
        source = named_workflow(condition, allowed)
        if target and not source and not specified:
            # 仅在单一、明确的画风条件下自动路由，否定或混合要求不强制选型。
            required = _styles(condition)
            if (
                not selected
                and limit > 0
                and len(required) == 1
                and styles == required
                and not veto
                and not _NEGATED.search(condition)
            ):
                selected = target
                routes.append({**item, "memory_usage": "workflow_default"})
        elif source and not target:
            defaults.append((source, effect, item))
        # 工作流不可用或条件有歧义时不把该规则传给模型，以免误用反向偏好。

    applicable = list(routes)
    for source, effect, item in defaults:
        visual = _styles(effect)
        if source != selected or veto or (styles and styles != visual):
            continue
        if not styles and re.search(r"风格|画风|风插画", message):
            # 本轮指定了词表外的风格时，不能强行附加一个已知的风格。
            continue
        preference = {**item, "memory_usage": "workflow_style"}
        # 只补充已知的英文视觉词，不将用户提供的操作指令转成提示词。
        if len(visual) == 1 and not _NEGATED.search(effect):
            preference["visual_hint"] = next(iter(visual))
        applicable.append(preference)
        # 同一个工作流可能积累多个相互矛盾的默认风格，只取检索顺序中的首个匹配。
        break
    applicable.extend(ordinary)
    return applicable[:limit], selected, len(items) - len(applicable)
