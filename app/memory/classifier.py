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
    marker_positions = [
        position
        for marker in _TASK_MARKERS
        for position in [cleaned.lower().find(marker.lower())]
        if position > 0
    ]
    if marker_positions:
        cleaned = cleaned[: min(marker_positions)].rstrip(" ：:，,；;")
    return cleaned.strip(" ：:，,；;")


def extract_preference_text(text: str) -> str | None:
    """Extract only the reusable preference portion of an explicit request."""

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
