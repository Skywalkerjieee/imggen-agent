"""RAG 检索质量的离线评估工具。

评估只依赖 ``KnowledgeStore`` 协议，因此同一套查询集既可以验证内存词法
后端，也可以验证 Qdrant 向量后端。正例可以按来源文件或更精确的“来源#章节”
标注；负例单独统计拒答准确率和误召回率，避免把无答案查询混入 Recall/MRR。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.knowledge.chunking import read_knowledge_directory
from app.knowledge.models import KnowledgeStore
from app.knowledge.retrieval import KnowledgeRetriever
from app.knowledge.store import InMemoryKnowledgeStore


@dataclass(frozen=True, slots=True)
class RetrievalEvaluationCase:
    """一条查询及其预期相关文档或章节。"""

    name: str
    query: str
    relevant_sources: tuple[str, ...] = ()
    relevant_sections: tuple[str, ...] = ()
    limit: int = 4
    expect_retrieval: bool = True
    topic: str = "unspecified"
    language: str = "unspecified"
    paraphrase_group: str = ""

    @classmethod
    def from_mapping(cls, value: dict[str, Any]) -> RetrievalEvaluationCase:
        if not isinstance(value, dict):
            raise TypeError("each evaluation case must be a JSON object")
        query = str(value.get("query", "")).strip()
        if not query:
            raise ValueError("evaluation case requires a non-blank query")
        sources = tuple(
            dict.fromkeys(
                str(item).strip() for item in value.get("relevant_sources", []) if str(item).strip()
            )
        )
        sections = tuple(
            dict.fromkeys(
                str(item).strip()
                for item in value.get("relevant_sections", [])
                if str(item).strip()
            )
        )
        if any("#" not in section for section in sections):
            raise ValueError("relevant_sections entries must use 'source#section title'")
        section_sources = tuple(section.split("#", 1)[0] for section in sections)
        sources = tuple(dict.fromkeys([*sources, *section_sources]))
        expect_retrieval = bool(value.get("expect_retrieval", bool(sources or sections)))
        if expect_retrieval and not (sources or sections):
            raise ValueError("positive evaluation case requires a relevant source or section")
        if not expect_retrieval and (sources or sections):
            raise ValueError("negative evaluation case cannot declare relevant sources or sections")
        return cls(
            name=str(value.get("name", "")).strip() or query[:80],
            query=query,
            relevant_sources=sources,
            relevant_sections=sections,
            limit=max(1, min(20, int(value.get("limit", 4)))),
            expect_retrieval=expect_retrieval,
            topic=str(value.get("topic", "unspecified")).strip() or "unspecified",
            language=str(value.get("language", "unspecified")).strip() or "unspecified",
            paraphrase_group=str(value.get("paraphrase_group", "")).strip(),
        )


@dataclass(frozen=True, slots=True)
class RetrievalCaseResult:
    name: str
    query: str
    topic: str
    language: str
    paraphrase_group: str
    expect_retrieval: bool
    relevant_sources: tuple[str, ...]
    relevant_sections: tuple[str, ...]
    retrieved_sources: tuple[str, ...]
    retrieved_sections: tuple[str, ...]
    returned_count: int
    recall_at_k: float
    reciprocal_rank: float
    ndcg_at_k: float
    context_precision: float
    abstained: bool
    section_redundancy_rate: float


@dataclass(frozen=True, slots=True)
class RetrievalSliceMetrics:
    case_count: int
    positive_case_count: int
    negative_case_count: int
    hit_rate: float
    mean_recall_at_k: float
    mean_reciprocal_rank: float
    mean_ndcg_at_k: float
    mean_context_precision: float
    negative_abstention_accuracy: float
    false_positive_rate: float
    mean_negative_result_count: float
    mean_section_redundancy_rate: float


@dataclass(frozen=True, slots=True)
class RetrievalEvaluationReport:
    case_count: int
    positive_case_count: int
    negative_case_count: int
    hit_rate: float
    mean_recall_at_k: float
    mean_reciprocal_rank: float
    mean_ndcg_at_k: float
    mean_context_precision: float
    negative_abstention_accuracy: float
    false_positive_rate: float
    mean_negative_result_count: float
    mean_section_redundancy_rate: float
    topic_metrics: dict[str, RetrievalSliceMetrics]
    language_metrics: dict[str, RetrievalSliceMetrics]
    cases: tuple[RetrievalCaseResult, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_evaluation_cases(path: Path) -> list[RetrievalEvaluationCase]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise TypeError("evaluation case file must contain a JSON list")
    return [RetrievalEvaluationCase.from_mapping(item) for item in raw]


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _discounted_gain(relevance: list[int]) -> float:
    return sum(value / math.log2(rank + 1) for rank, value in enumerate(relevance, start=1))


def _section_label(source: str, metadata: dict[str, Any]) -> str:
    section_title = str(metadata.get("section_title", "")).strip()
    return f"{source}#{section_title}" if section_title else source


def _section_identity(result: Any) -> tuple[str, str]:
    chunk = result.chunk
    metadata = chunk.metadata or {}
    identity = str(metadata.get("section_id") or metadata.get("section_title") or chunk.id)
    return chunk.source, identity


def _comparison_terms(text: str) -> set[str]:
    terms: set[str] = set()
    for match in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", text.casefold()):
        if re.fullmatch(r"[\u4e00-\u9fff]+", match):
            terms.update(match[index : index + 2] for index in range(len(match) - 1))
            if len(match) == 1:
                terms.add(match)
        else:
            terms.add(match)
    return terms


def _near_duplicate_count(results: list[Any]) -> int:
    retained: list[Any] = []
    duplicates = 0
    for result in results:
        identity = _section_identity(result)
        terms = _comparison_terms(result.chunk.text)
        duplicate = False
        for existing in retained:
            if _section_identity(existing) != identity:
                continue
            existing_terms = _comparison_terms(existing.chunk.text)
            if not terms or not existing_terms:
                continue
            containment = len(terms & existing_terms) / min(len(terms), len(existing_terms))
            if containment >= 0.8:
                duplicate = True
                break
        if duplicate:
            duplicates += 1
        else:
            retained.append(result)
    return duplicates


def _slice_metrics(results: list[RetrievalCaseResult]) -> RetrievalSliceMetrics:
    positive = [result for result in results if result.expect_retrieval]
    negative = [result for result in results if not result.expect_retrieval]
    abstention = _mean([1.0 if result.abstained else 0.0 for result in negative])
    return RetrievalSliceMetrics(
        case_count=len(results),
        positive_case_count=len(positive),
        negative_case_count=len(negative),
        hit_rate=_mean([1.0 if result.reciprocal_rank > 0 else 0.0 for result in positive]),
        mean_recall_at_k=_mean([result.recall_at_k for result in positive]),
        mean_reciprocal_rank=_mean([result.reciprocal_rank for result in positive]),
        mean_ndcg_at_k=_mean([result.ndcg_at_k for result in positive]),
        mean_context_precision=_mean([result.context_precision for result in positive]),
        negative_abstention_accuracy=abstention,
        false_positive_rate=(1.0 - abstention) if negative else 0.0,
        mean_negative_result_count=_mean([float(result.returned_count) for result in negative]),
        mean_section_redundancy_rate=_mean([result.section_redundancy_rate for result in results]),
    )


def _group_metrics(
    results: list[RetrievalCaseResult],
    field: str,
) -> dict[str, RetrievalSliceMetrics]:
    grouped: dict[str, list[RetrievalCaseResult]] = {}
    for result in results:
        grouped.setdefault(str(getattr(result, field)), []).append(result)
    return {key: _slice_metrics(grouped[key]) for key in sorted(grouped)}


async def evaluate_retrieval(
    store: KnowledgeStore,
    cases: list[RetrievalEvaluationCase],
) -> RetrievalEvaluationReport:
    """执行固定查询集并计算正例排名、负例拒答和章节冗余指标。"""

    case_results: list[RetrievalCaseResult] = []
    retriever = KnowledgeRetriever(store)
    for case in cases:
        results = await retriever.search(case.query, limit=case.limit)
        retrieved_sources = tuple(result.chunk.source for result in results)
        retrieved_sections = tuple(
            _section_label(result.chunk.source, result.chunk.metadata or {}) for result in results
        )
        retrieved_targets = retrieved_sections if case.relevant_sections else retrieved_sources
        relevant = set(case.relevant_sections or case.relevant_sources)
        retrieved_relevant = relevant.intersection(retrieved_targets)
        recall = len(retrieved_relevant) / len(relevant) if relevant else 0.0

        first_relevant_rank = next(
            (rank for rank, target in enumerate(retrieved_targets, start=1) if target in relevant),
            None,
        )
        reciprocal_rank = 1 / first_relevant_rank if first_relevant_rank else 0.0

        # nDCG 只把同一相关来源的首次出现记为一次收益，防止重叠分块
        # 人为抬高排名质量。上下文精确率则仍反映注入结果中相关块的比例。
        seen_relevant: set[str] = set()
        relevance: list[int] = []
        for target in retrieved_targets:
            is_new_relevant = target in relevant and target not in seen_relevant
            relevance.append(1 if is_new_relevant else 0)
            if is_new_relevant:
                seen_relevant.add(target)
        ideal_relevance = [1] * min(len(relevant), case.limit)
        ideal_gain = _discounted_gain(ideal_relevance)
        ndcg = _discounted_gain(relevance) / ideal_gain if ideal_gain else 0.0
        precision = (
            sum(1 for target in retrieved_targets if target in relevant) / len(retrieved_targets)
            if retrieved_targets and case.expect_retrieval
            else 0.0
        )
        section_identities = [_section_identity(result) for result in results]
        section_redundancy = (
            _near_duplicate_count(results) / len(section_identities) if section_identities else 0.0
        )
        case_results.append(
            RetrievalCaseResult(
                name=case.name,
                query=case.query,
                topic=case.topic,
                language=case.language,
                paraphrase_group=case.paraphrase_group,
                expect_retrieval=case.expect_retrieval,
                relevant_sources=case.relevant_sources,
                relevant_sections=case.relevant_sections,
                retrieved_sources=retrieved_sources,
                retrieved_sections=retrieved_sections,
                returned_count=len(results),
                recall_at_k=recall,
                reciprocal_rank=reciprocal_rank,
                ndcg_at_k=ndcg,
                context_precision=precision,
                abstained=not results,
                section_redundancy_rate=section_redundancy,
            )
        )

    aggregate = _slice_metrics(case_results)
    return RetrievalEvaluationReport(
        case_count=aggregate.case_count,
        positive_case_count=aggregate.positive_case_count,
        negative_case_count=aggregate.negative_case_count,
        hit_rate=aggregate.hit_rate,
        mean_recall_at_k=aggregate.mean_recall_at_k,
        mean_reciprocal_rank=aggregate.mean_reciprocal_rank,
        mean_ndcg_at_k=aggregate.mean_ndcg_at_k,
        mean_context_precision=aggregate.mean_context_precision,
        negative_abstention_accuracy=aggregate.negative_abstention_accuracy,
        false_positive_rate=aggregate.false_positive_rate,
        mean_negative_result_count=aggregate.mean_negative_result_count,
        mean_section_redundancy_rate=aggregate.mean_section_redundancy_rate,
        topic_metrics=_group_metrics(case_results, "topic"),
        language_metrics=_group_metrics(case_results, "language"),
        cases=tuple(case_results),
    )


async def _run_cli(args: argparse.Namespace) -> None:
    chunks = read_knowledge_directory(
        args.knowledge_dir,
        chunk_size=args.chunk_size,
        chunk_overlap=args.chunk_overlap,
    )
    store = InMemoryKnowledgeStore(score_threshold=args.score_threshold)
    await store.replace_all(chunks)
    report = await evaluate_retrieval(store, load_evaluation_cases(args.cases))
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate knowledge retrieval quality")
    parser.add_argument("--knowledge-dir", type=Path, default=Path("knowledge_base"))
    parser.add_argument(
        "--cases",
        type=Path,
        default=Path("tests/fixtures/knowledge_eval.json"),
    )
    parser.add_argument("--chunk-size", type=int, default=900)
    parser.add_argument("--chunk-overlap", type=int, default=120)
    parser.add_argument("--score-threshold", type=float, default=0.2)
    asyncio.run(_run_cli(parser.parse_args()))


if __name__ == "__main__":
    main()
