"""Deterministic classification and extraction for durable image memories.

Classification answers *what kind of memory this is*. Preference extraction
answers *which part of a mixed request is reusable*. Keeping those operations
separate prevents a request such as "I like blue hour; generate a mountain
poster" from storing the mountain subject as a permanent preference.
"""

import re

from app.memory.models import MemoryType

# Keep the matching rules readable and independent from terminal/source
# encoding. The Chinese phrases are assembled from Unicode code points.
_PREFERENCE_PATTERNS = (
    re.compile(r"\bI\s+(?:always\s+)?(?:prefer|like|usually use)\b", re.IGNORECASE),
    re.compile(r"\bremember\s+(?:that\s+)?I\b", re.IGNORECASE),
    re.compile(r"\bfrom now on\b", re.IGNORECASE),
    re.compile(
        chr(0x6211)
        + r".{0,8}(?:"
        + chr(0x559c)
        + chr(0x6b22)
        + "|"
        + chr(0x504f)
        + chr(0x597d)
        + "|"
        + chr(0x503e)
        + chr(0x5411)
        + "|"
        + chr(0x4e60)
        + chr(0x60ef)
        + ")",
        re.IGNORECASE,
    ),
    re.compile(
        "(?:"
        + chr(0x4ee5)
        + chr(0x540e)
        + "|"
        + chr(0x4eca)
        + chr(0x540e)
        + ").{0,16}(?:"
        + chr(0x90fd)
        + "|"
        + chr(0x6240)
        + chr(0x6709)
        + "|"
        + chr(0x6bcf)
        + chr(0x6b21)
        + "|"
        + chr(0x4e00)
        + chr(0x5f8b)
        + "|"
        + chr(0x9ed8)
        + chr(0x8ba4)
        + ")",
        re.IGNORECASE,
    ),
    re.compile(
        "(?:"
        + chr(0x8bf7)
        + ")?"
        + chr(0x8bb0)
        + chr(0x4f4f)
        + r".{0,24}(?:"
        + chr(0x6211)
        + "|"
        + chr(0x559c)
        + chr(0x6b22)
        + "|"
        + chr(0x504f)
        + chr(0x597d)
        + "|"
        + chr(0x4ee5)
        + chr(0x540e)
        + "|"
        + chr(0x4eca)
        + chr(0x540e)
        + ")",
        re.IGNORECASE,
    ),
    re.compile(
        "(?:"
        + chr(0x9ed8)
        + chr(0x8ba4)
        + chr(0x4f7f)
        + chr(0x7528)
        + "|"
        + chr(0x59cb)
        + chr(0x7ec8)
        + chr(0x4f7f)
        + chr(0x7528)
        + "|"
        + chr(0x6bcf)
        + chr(0x6b21)
        + chr(0x90fd)
        + chr(0x4f7f)
        + chr(0x7528)
        + ")",
        re.IGNORECASE,
    ),
)

_CHINESE_PREFERENCE_VALUE = re.compile(
    chr(0x6211)
    + r"\s*(?:"
    + chr(0x559c)
    + chr(0x6b22)
    + "|"
    + chr(0x504f)
    + chr(0x597d)
    + "|"
    + chr(0x503e)
    + chr(0x5411)
    + "|"
    + chr(0x4e60)
    + chr(0x60ef)
    + r")\s*(?P<value>[^。！？\n]+)",
    re.IGNORECASE,
)

_CHINESE_DEFAULT_VALUE = re.compile(
    r"(?:"
    + chr(0x4ee5)
    + chr(0x540e)
    + "|"
    + chr(0x4eca)
    + chr(0x540e)
    + r").{0,16}(?:"
    + chr(0x6240)
    + chr(0x6709)
    + "|"
    + chr(0x6bcf)
    + chr(0x9ed8)
    + r").{0,12}(?:"
    + chr(0x4f7f)
    + chr(0x7528)
    + "|"
    + chr(0x91c7)
    + chr(0x7528)
    + r")\s*(?P<value>[^。！？\n]+)",
    re.IGNORECASE,
)

_ENGLISH_PREFERENCE_VALUE = re.compile(
    r"\bI\s+(?:prefer|like|usually use)\s+(?P<value>[^.!?\n]+)",
    re.IGNORECASE,
)

_ENGLISH_REMEMBERED_PREFERENCE_VALUE = re.compile(
    r"\bremember\s+(?:that\s+)?I\s+(?:prefer|like|usually use)\s+"
    r"(?P<value>[^.!?\n]+)",
    re.IGNORECASE,
)

_ENGLISH_DEFAULT_VALUE = re.compile(
    r"\bfrom now on\s*,?\s*(?:use|apply)\s+(?P<value>[^.!?\n]+)",
    re.IGNORECASE,
)

_CHINESE_REMEMBERED_PREFERENCE_VALUE = re.compile(
    "(?:"
    + chr(0x8bf7)
    + ")?"
    + chr(0x8bb0)
    + chr(0x4f4f)
    + r"\s*"
    + chr(0x6211)
    + r"[^。！？!?\n]{0,24}"
    + chr(0x504f)
    + chr(0x597d)
    + r"\s*[:：]?\s*(?P<value>[^。！？!?\n]+)",
    re.IGNORECASE,
)

_CHINESE_PREFERENCE_VALUE_CLEAN = re.compile(
    chr(0x6211)
    + r"\s*(?:"
    + chr(0x559c)
    + chr(0x6b22)
    + "|"
    + chr(0x504f)
    + chr(0x597d)
    + "|"
    + chr(0x503e)
    + chr(0x5411)
    + "|"
    + chr(0x4e60)
    + chr(0x60ef)
    + r")\s*(?P<value>[^。！？!?\n]+)",
    re.IGNORECASE,
)

_CHINESE_DEFAULT_VALUE_CLEAN = re.compile(
    "(?:"
    + chr(0x4ee5)
    + chr(0x540e)
    + "|"
    + chr(0x4eca)
    + chr(0x540e)
    + r").{0,16}(?:"
    + chr(0x6240)
    + chr(0x6709)
    + "|"
    + chr(0x6bcf)
    + chr(0x9ed8)
    + r").{0,12}(?:"
    + chr(0x4f7f)
    + chr(0x7528)
    + "|"
    + chr(0x91c7)
    + chr(0x7528)
    + r")\s*(?P<value>[^。！？!?\n]+)",
    re.IGNORECASE,
)

_CHINESE_MEMORY_TARGET_OPERATION = (
    "(?:(?:"
    + chr(0x52a0) + chr(0x5165)
    + "|"
    + chr(0x6dfb) + chr(0x52a0)
    + r")(?:到|进)?(?:长期)?记忆|(?:"
    + chr(0x4fdd) + chr(0x5b58)
    + "|"
    + chr(0x5199) + chr(0x5165)
    + r")(?:到|进)?(?:我的)?(?:长期)?记忆)"
)
_CHINESE_MEMORY_OPERATION = re.compile(
    _CHINESE_MEMORY_TARGET_OPERATION,
    re.IGNORECASE,
)
_CHINESE_MEMORY_DIRECTIVE = (
    "(?:" + chr(0x5c06) + "|" + chr(0x628a) + "|" + chr(0x8bf7) + ")?"
    + r"[^。！？\n]{0,32}?"
    + _CHINESE_MEMORY_TARGET_OPERATION
)
_CHINESE_MEMORY_DESCRIPTION_VALUE = re.compile(
    _CHINESE_MEMORY_DIRECTIVE
    + r"[^。！？\n]{0,32}?"
    + "(?:"
    + chr(0x8be6) + chr(0x7ec6) + r"\s*(?:" + chr(0x7684) + r"\s*)?" + chr(0x63cf) + chr(0x8ff0)
    + "|"
    + chr(0x5177) + chr(0x4f53) + r"\s*(?:" + chr(0x7684) + r"\s*)?" + chr(0x63cf) + chr(0x8ff0)
    + "|"
    + chr(0x63cf) + chr(0x8ff0)
    + r")\s*[:：]?\s*(?P<value>[^。！？!?\n]+)",
    re.IGNORECASE,
)
_CHINESE_MEMORY_COLON_VALUE = re.compile(
    _CHINESE_MEMORY_DIRECTIVE + r"\s*[:：]\s*(?P<value>[^。！？!?\n]+)",
    re.IGNORECASE,
)
_CHINESE_MEMORY_VALUE_BEFORE_DIRECTIVE = re.compile(
    "(?:" + chr(0x5c06) + "|" + chr(0x628a) + "|" + chr(0x8bf7) + ")?"
    + r"\s*(?P<value>[^。！？!?，,；;:：]{2,48}?)\s*"
    + _CHINESE_MEMORY_TARGET_OPERATION,
    re.IGNORECASE,
)
_CHINESE_MEMORY_REFERENCE_CUES = (
    chr(0x6211) + chr(0x559c) + chr(0x6b22) + chr(0x7684),  # 我喜欢的
    chr(0x6211) + chr(0x504f) + chr(0x597d) + chr(0x7684),  # 我偏好的
    chr(0x521a) + chr(0x624d),  # 刚才
    chr(0x521a) + chr(0x521a),  # 刚刚
    chr(0x4e4b) + chr(0x524d),  # 之前
    chr(0x6b64) + chr(0x524d),  # 此前
    chr(0x4e0a) + chr(0x9762),  # 上面
    chr(0x4e0a) + chr(0x6587),  # 上文
    chr(0x4e0a) + chr(0x4e00) + chr(0x8f6e),  # 上一轮
    chr(0x8fd9) + chr(0x4e2a) + chr(0x98ce) + chr(0x683c),  # 这个风格
    chr(0x8fd9) + chr(0x4e2a) + chr(0x753b) + chr(0x98ce),  # 这个画风
    chr(0x8fd9) + chr(0x79cd) + chr(0x98ce) + chr(0x683c),  # 这种风格
    chr(0x5b83),  # 它
    "earlier",
    "previously",
    "above",
)
_CHINESE_INLINE_DESCRIPTION_CUES = (
    chr(0x5177) + chr(0x4f53) + chr(0x63cf) + chr(0x8ff0),  # 具体描述
    chr(0x63cf) + chr(0x8ff0) + chr(0x5982) + chr(0x4e0b),  # 描述如下
    chr(0x7279) + chr(0x70b9) + chr(0x5982) + chr(0x4e0b),  # 特点如下
    chr(0x98ce) + chr(0x683c) + chr(0x7279) + chr(0x70b9),  # 风格特点
)

_TASK_MARKERS = (
    chr(0x5e76) + chr(0x751f) + chr(0x6210),  # 并生成
    chr(0x751f) + chr(0x6210),  # 生成
    chr(0x5236) + chr(0x4f5c),  # 制作
    chr(0x521b) + chr(0x5efa),  # 创建
    chr(0x7ed8) + chr(0x5236),  # 绘制
    chr(0x7f16) + chr(0x8f91),  # 编辑
    chr(0x5904) + chr(0x7406),  # 处理
    chr(0x6539) + chr(0x6210),  # 改成
    chr(0x6539) + chr(0x4e3a),  # 改为
    chr(0x4fee) + chr(0x6539),  # 修改
    chr(0x66ff) + chr(0x6362),  # 替换
    "generate",
    "create",
    "make",
    "edit",
    "render",
    "draw",
)


def _trim_preference_value(value: str) -> str:
    """Remove task clauses from a preference captured from a mixed request."""

    cleaned = value.strip(" ：:，,；;的")
    memory_instruction = _CHINESE_MEMORY_OPERATION.search(cleaned)
    if memory_instruction and memory_instruction.start() > 0:
        cleaned = cleaned[: memory_instruction.start()].rstrip(" ：:，,；;")
    marker_positions = [
        position
        for marker in _TASK_MARKERS
        for position in [cleaned.lower().find(marker.lower())]
        if position > 0
    ]
    if marker_positions:
        cleaned = cleaned[: min(marker_positions)].rstrip(" ：:，,；;")
    return cleaned.strip(" ：:，,；;")


def requires_contextual_preference(text: str) -> bool:
    """Identify memory commands whose requested preference must come from prior context."""

    directive = _CHINESE_MEMORY_OPERATION.search(text)
    if not directive:
        return False
    if _CHINESE_MEMORY_DESCRIPTION_VALUE.search(text) or _CHINESE_MEMORY_COLON_VALUE.search(text):
        return False
    # Inline description text can ground a write; a reference-only command must use prior context.
    for cue in _CHINESE_INLINE_DESCRIPTION_CUES:
        position = text.find(cue)
        if position >= 0 and position < directive.start():
            described = text[position + len(cue) : directive.start()].strip(" ：:，,；;")
            described = re.sub(r"^(?:如下)?[:：\s，,；;]*", "", described)
            if described:
                return False
    if chr(0x8be6) + chr(0x7ec6) + chr(0x63cf) + chr(0x8ff0) in text:
        return True
    return any(cue in text for cue in _CHINESE_MEMORY_REFERENCE_CUES)


def extract_preference_text(text: str) -> str | None:
    """Extract only the reusable preference portion of an explicit request."""

    for pattern in (_CHINESE_MEMORY_DESCRIPTION_VALUE, _CHINESE_MEMORY_COLON_VALUE):
        match = pattern.search(text)
        if match:
            value = _trim_preference_value(match.group("value"))
            if value:
                return value
    if requires_contextual_preference(text):
        return None
    for pattern in (
        _CHINESE_REMEMBERED_PREFERENCE_VALUE,
        _CHINESE_PREFERENCE_VALUE_CLEAN,
        _CHINESE_DEFAULT_VALUE_CLEAN,
        _CHINESE_PREFERENCE_VALUE,
        _CHINESE_DEFAULT_VALUE,
        _ENGLISH_REMEMBERED_PREFERENCE_VALUE,
        _ENGLISH_PREFERENCE_VALUE,
        _ENGLISH_DEFAULT_VALUE,
    ):
        match = pattern.search(text)
        if match:
            value = _trim_preference_value(match.group("value"))
            if value:
                return value
    match = _CHINESE_MEMORY_VALUE_BEFORE_DIRECTIVE.search(text)
    if match:
        value = _trim_preference_value(match.group("value"))
        if value:
            return value
    if any(pattern.search(text) for pattern in _PREFERENCE_PATTERNS):
        return text.strip()
    return None


def is_task_request(text: str) -> bool:
    """Return whether text contains an explicit image-task verb."""

    lowered = text.lower()
    for marker in _TASK_MARKERS:
        marker_lower = marker.lower()
        if marker.isascii():
            if re.search(rf"\b{re.escape(marker_lower)}\b", lowered):
                return True
        elif marker_lower in lowered:
            return True
    return False


def classify_memory_type(text: str) -> MemoryType:
    """Classify an incoming request as durable preference or task episode."""

    if extract_preference_text(text) is not None and not is_task_request(text):
        return "semantic"
    return "episodic"


def default_importance(memory_type: MemoryType) -> float:
    """Give reusable user preferences more weight than one-off task records."""

    return 0.9 if memory_type == "semantic" else 0.5
