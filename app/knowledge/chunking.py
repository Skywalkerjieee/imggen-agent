"""知识文档的结构感知分块。

旧实现会先把整篇文档压成单行，再按固定字符窗口切分。这种方式容易把
Markdown 标题、列表和代码块从语义上下文中切开。这里仍保留 ``chunk_size``
和 ``chunk_overlap`` 的兼容接口，但优先按章节与自然块组织内容，并把章节路径
写入 metadata，供检索、重排和评估阶段使用。
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.knowledge.models import KnowledgeChunk

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_TOML_FRONTMATTER_RE = re.compile(r"\A\+\+\+\r?\n(.*?)\r?\n\+\+\+(?:\r?\n|\Z)", re.DOTALL)
_LIST_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]|[^\s]")


@dataclass(frozen=True, slots=True)
class _DocumentSection:
    """Markdown 中一个标题作用域内的正文。"""

    headings: tuple[tuple[int, str], ...]
    body: str

    @property
    def heading_path(self) -> tuple[str, ...]:
        return tuple(title for _level, title in self.headings)

    @property
    def prefix(self) -> str:
        return "\n".join(f"{'#' * level} {title}" for level, title in self.headings)


def _stable_digest(*parts: str) -> str:
    """使用带分隔符的内容生成确定性 ID，避免字符串拼接歧义。"""

    payload = "\0".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _extract_document_metadata(text: str) -> tuple[dict[str, Any], str]:
    """解析可选 TOML front matter，并返回不含元数据区块的 Markdown 正文。"""

    match = _TOML_FRONTMATTER_RE.match(text)
    if match is None:
        return {}, text
    metadata = tomllib.loads(match.group(1))
    if not isinstance(metadata, dict):
        raise TypeError("Knowledge document front matter must be a TOML table")
    return metadata, text[match.end() :]


def _estimate_tokens(text: str) -> int:
    """无额外 tokenizer 依赖的保守 token 估算。

    英文单词、数字串和单个汉字分别计为一个单元。该值用于可观测性与评估，
    不是模型上下文窗口的精确计费结果。
    """

    return len(_TOKEN_RE.findall(text))


def _split_markdown_sections(text: str) -> list[_DocumentSection]:
    """按 Markdown 标题切分章节，同时忽略代码围栏内的伪标题。"""

    sections: list[_DocumentSection] = []
    headings: list[tuple[int, str]] = []
    body_lines: list[str] = []
    active_fence: str | None = None

    def flush() -> None:
        body = "\n".join(body_lines).strip()
        if body:
            sections.append(_DocumentSection(tuple(headings), body))
        body_lines.clear()

    for raw_line in text.splitlines():
        fence = _FENCE_RE.match(raw_line)
        if fence:
            marker = fence.group(1)
            if active_fence is None:
                active_fence = marker
            elif active_fence == marker:
                active_fence = None
            body_lines.append(raw_line.rstrip())
            continue

        heading = _HEADING_RE.match(raw_line) if active_fence is None else None
        if heading:
            flush()
            level = len(heading.group(1))
            title = heading.group(2).strip()
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, title))
            continue
        body_lines.append(raw_line.rstrip())

    flush()
    return sections


def _split_natural_blocks(text: str) -> list[str]:
    """按空行分块，并确保 fenced code block 始终作为一个整体。"""

    blocks: list[str] = []
    current: list[str] = []
    active_fence: str | None = None

    def flush() -> None:
        content = "\n".join(current).strip()
        if content:
            blocks.append(content)
        current.clear()

    for line in text.splitlines():
        fence = _FENCE_RE.match(line)
        if fence:
            marker = fence.group(1)
            if active_fence is None:
                active_fence = marker
            elif active_fence == marker:
                active_fence = None
            current.append(line.rstrip())
            continue
        if not line.strip() and active_fence is None:
            flush()
            continue
        current.append(line.rstrip())
    flush()
    return blocks


def _sliding_windows(text: str, size: int, overlap: int) -> list[str]:
    """只在单个自然块过长时使用兼容的字符滑窗。"""

    windows: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundary = max(text.rfind(" ", start, end), text.rfind("\n", start, end))
            if boundary > start + size // 2:
                end = boundary
        content = text[start:end].strip()
        if content:
            windows.append(content)
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return windows


def _is_code_block(block: str) -> bool:
    stripped = block.lstrip()
    return stripped.startswith(("```", "~~~"))


def _tail_overlap_blocks(blocks: list[str], overlap: int) -> list[str]:
    """从上一块末尾携带完整自然块，绝不从段落中间截取。"""

    if overlap <= 0:
        return []
    selected: list[str] = []
    used = 0
    for block in reversed(blocks):
        cost = len(block) + (2 if selected else 0)
        if used + cost > overlap:
            break
        selected.append(block)
        used += cost
    return list(reversed(selected))


def _content_type(content: str) -> str:
    blocks = _split_natural_blocks(content)
    if blocks and all(_is_code_block(block) for block in blocks):
        return "code"
    lines = [line for line in content.splitlines() if line.strip()]
    if lines and all(_LIST_RE.match(line) for line in lines):
        return "list"
    if any(_is_code_block(block) for block in blocks):
        return "mixed"
    return "text"


def _section_chunks(
    section: _DocumentSection,
    source: str,
    chunk_size: int,
    chunk_overlap: int,
    first_chunk_index: int,
    document_metadata: dict[str, Any],
) -> list[KnowledgeChunk]:
    prefix = section.prefix
    content_budget = max(1, chunk_size - len(prefix) - (2 if prefix else 0))
    prepared_blocks: list[str] = []
    for block in _split_natural_blocks(section.body):
        # 代码块的语法和上下文往往不可拆；即使略超预算，也优先保持完整。
        if len(block) <= content_budget or _is_code_block(block):
            prepared_blocks.append(block)
        else:
            prepared_blocks.extend(
                _sliding_windows(block, content_budget, min(chunk_overlap, content_budget - 1))
            )

    packed: list[list[str]] = []
    current: list[str] = []
    for block in prepared_blocks:
        candidate = "\n\n".join([*current, block])
        if current and len(candidate) > content_budget:
            packed.append(current)
            current = _tail_overlap_blocks(current, chunk_overlap)
            candidate = "\n\n".join([*current, block])
            if current and len(candidate) > content_budget:
                current = []
        current.append(block)
    if current:
        packed.append(current)

    heading_path = list(section.heading_path)
    section_key = " > ".join(heading_path) or "__document__"
    section_id = _stable_digest(source, section_key)
    chunks: list[KnowledgeChunk] = []
    for section_chunk_index, blocks in enumerate(packed):
        body = "\n\n".join(blocks).strip()
        content = f"{prefix}\n\n{body}".strip() if prefix else body
        chunk_index = first_chunk_index + len(chunks)
        chunks.append(
            KnowledgeChunk(
                id=_stable_digest(source, section_id, str(section_chunk_index), content),
                text=content,
                source=source,
                chunk_index=chunk_index,
                metadata={
                    **document_metadata,
                    "chunking_strategy": "markdown_sections_v1",
                    "section_id": section_id,
                    "section_chunk_index": section_chunk_index,
                    "heading_path": heading_path,
                    "section_title": heading_path[-1] if heading_path else "",
                    "content_type": _content_type(body),
                    "char_count": len(content),
                    "estimated_tokens": _estimate_tokens(content),
                },
            )
        )
    return chunks


def chunk_text(
    text: str,
    source: str,
    chunk_size: int = 900,
    chunk_overlap: int = 120,
) -> list[KnowledgeChunk]:
    """将单篇文档切成可检索块，并保留稳定的章节元数据。"""

    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be non-negative and smaller than chunk_size")
    if not text.strip():
        return []

    document_metadata, body = _extract_document_metadata(text)
    sections = _split_markdown_sections(body)
    chunks: list[KnowledgeChunk] = []
    for section in sections:
        chunks.extend(
            _section_chunks(
                section,
                source,
                chunk_size,
                chunk_overlap,
                first_chunk_index=len(chunks),
                document_metadata=document_metadata,
            )
        )
    return chunks


def read_knowledge_directory(
    directory: Path,
    chunk_size: int = 900,
    chunk_overlap: int = 120,
) -> list[KnowledgeChunk]:
    if not directory.exists():
        return []
    if not directory.is_dir():
        raise NotADirectoryError(directory)

    chunks: list[KnowledgeChunk] = []
    for path in sorted(directory.rglob("*")):
        if path.suffix.lower() not in {".md", ".txt"} or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig")
        source = path.relative_to(directory).as_posix()
        chunks.extend(chunk_text(text, source, chunk_size, chunk_overlap))
    return chunks
