"""User-visible task activity summaries.

These records describe observable execution stages. They intentionally do not
store or expose model chain-of-thought.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

TRACEABLE_GRAPH_NODES = frozenset(
    {
        "classify_intent",
        "retrieve_context",
        "analyze_reference_images",
        "plan_task",
        "review_task",
        "approval_gate",
        "call_comfyui",
        "analyze_output",
        "reflect_output",
        "save_memory",
        "respond",
    }
)

IMAGE_INTENTS = frozenset({"text_to_image", "image_edit", "image_prompt"})

_INTENT_LABELS = {
    "general_chat": "一般对话",
    "text_to_image": "文生图",
    "image_edit": "图像编辑",
    "image_prompt": "参考图提示词",
    "knowledge_search": "知识检索",
    "memory_search": "记忆检索",
}

_START_MESSAGES = {
    "classify_intent": "正在识别用户意图……",
    "retrieve_context": "正在检索相关上下文……",
    "analyze_reference_images": "正在分析参考图像……",
    "plan_task": "正在生成执行计划……",
    "review_task": "正在校验工作流与工具参数……",
    "approval_gate": "计划已就绪，等待用户确认。",
    "analyze_output": "正在检查生成图像……",
    "reflect_output": "正在根据图像检查结果修订方案……",
    "save_memory": "正在整理会话记录……",
    "respond": "正在生成最终回复……",
}


def _intent_label(intent: str | None) -> str:
    return _INTENT_LABELS.get(str(intent or ""), str(intent or "未确定"))


def activity_message(
    stage: str,
    phase: str,
    *,
    output: dict[str, Any] | None = None,
    intent: str | None = None,
) -> str:
    """Build a concise, auditable stage summary for the product UI."""

    output = output if isinstance(output, dict) else {}
    resolved_intent = str(output.get("intent") or intent or "") or None
    if phase == "started":
        if stage == "call_comfyui":
            if resolved_intent in IMAGE_INTENTS:
                return "正在检查图像工作流并准备生成……"
            if resolved_intent in {"knowledge_search", "memory_search"}:
                return "正在调用检索工具……"
            return "正在组织回复……"
        return _START_MESSAGES.get(stage, f"正在执行 {stage}……")

    if stage == "request_received":
        return "请求已接收。"
    if stage == "confirmation_received":
        return "用户已确认计划，准备开始执行。" if output.get("approved") else "用户已拒绝计划。"
    if stage == "classify_intent":
        classifier = str(output.get("intent_classifier") or "")
        if classifier == "llm":
            source = "模型识别"
        elif classifier == "follow_up":
            source = "沿用上一轮计划"
        elif output.get("intent_classifier_error"):
            source = "模型分类失败，规则回退"
        else:
            source = "规则回退" if classifier else "已识别"
        return f"意图识别：{_intent_label(resolved_intent)}（{source}）。"
    if stage == "retrieve_context":
        memory_count = sum(
            len(output.get(key) or [])
            for key in ("semantic_memories", "episodic_memories", "perceptual_memories")
        )
        knowledge_count = len(output.get("retrieved_knowledge") or [])
        return f"上下文检索完成：{memory_count} 条记忆，{knowledge_count} 条知识。"
    if stage == "analyze_reference_images":
        report = output.get("reference_image_analysis") or {}
        count = report.get("analyzed_images_count", len(report.get("images") or []))
        status = report.get("status")
        if status == "skipped":
            return "本轮没有需要分析的参考图像。"
        if status == "disabled":
            return "参考图分析未启用。"
        if status == "failed":
            return "参考图分析失败。"
        return f"参考图分析完成：已分析 {count} 张图像。"
    if stage == "plan_task":
        # A failed chat request never produced a usable plan.
        if output.get("status") == "failed":
            return "规划未完成，请查看本轮错误提示。"
        plan = output.get("plan") or {}
        workflow = str(plan.get("workflow") or "").strip()
        planner = str(plan.get("planner") or "")
        planner_label = "模型规划" if planner == "llm" else "规则回退" if planner else "计划"
        suffix = f"，工作流 {workflow}" if workflow else ""
        return f"计划已生成：{planner_label}{suffix}。"
    if stage == "review_task":
        review = output.get("plan_review") or {}
        status = str(review.get("status") or "passed")
        status_label = {
            "passed": "检查通过",
            "repaired": "已自动修正",
            "blocked": "已阻止执行",
            "skipped": "已跳过",
        }.get(status, status)
        repairs = len(review.get("repairs") or [])
        suffix = f"，修正 {repairs} 项" if repairs else ""
        return f"执行参数校验：{status_label}{suffix}。"
    if stage == "approval_gate":
        return "用户确认已生效。" if output.get("status") != "cancelled" else "用户取消了本次任务。"
    if stage == "comfyui_submitted":
        return "图像生成已开始。"
    if stage == "call_comfyui":
        if resolved_intent in IMAGE_INTENTS:
            if output.get("status") == "failed" or output.get("error"):
                return "图像生成失败。"
            if output.get("status") == "planned":
                return "图像生成方案已完成预演。"
            return "图像生成完成。"
        if output.get("status") == "failed" or output.get("error"):
            return "工具调用失败。"
        return "回复所需的数据已准备完成。"
    if stage == "analyze_output":
        report = output.get("image_analysis") or {}
        status = str(report.get("status") or "completed")
        return {
            "completed": "生成图像检查完成。",
            "partial": "生成图像检查完成，存在需要关注的项目。",
            "disabled": "生成图像检查未启用。",
            "skipped": "本轮已跳过生成图像检查。",
            "failed": "生成图像检查失败。",
        }.get(status, "生成图像检查完成。")
    if stage == "reflect_output":
        history = output.get("reflection_history") or []
        if history and history[-1].get("status") == "retry_pending":
            return "图像检查发现可改进项，已生成一次修订方案。"
        return "图像复盘完成，无需再次生成。"
    if stage == "save_memory":
        # 显式记忆写入要区分提取与存储失败，便于定位未保存的原因。
        diagnostics = output.get("diagnostics")
        memory_write = diagnostics.get("memory_write") if isinstance(diagnostics, dict) else None
        if isinstance(memory_write, dict) and memory_write.get("requested"):
            persistence_status = memory_write.get("persistence_status")
            if persistence_status == "saved":
                return "长期偏好已保存。"
            if persistence_status == "failed":
                return "长期偏好存储失败，未写入长期记忆。"
            if (
                memory_write.get("extraction_status") == "failed"
                or memory_write.get("failure_reason") == "preference_extraction_empty"
            ):
                return "未能从当前对话提取可保存的长期偏好。"
        return "会话记录已更新。"
    if stage == "respond":
        return "本轮未完成。" if output.get("status") == "failed" else "最终回复已生成。"
    return f"{stage} 已完成。"


def activity_details(
    stage: str,
    phase: str,
    *,
    output: dict[str, Any] | None = None,
) -> list[str]:
    """Expose bounded execution artifacts, never the model's hidden reasoning."""
    if phase != "completed":
        return []
    output = output if isinstance(output, dict) else {}
    plan = output.get("plan") if isinstance(output.get("plan"), dict) else {}
    details: list[str] = []

    def add_text(label: str, value: Any, limit: int = 1200) -> None:
        if isinstance(value, str) and value.strip():
            details.append(f"{label}：{value.strip()[:limit]}")

    def add_workflow() -> None:
        add_text("工作流", plan.get("workflow"), 160)

    def add_tools(label: str, calls: Any) -> None:
        if not isinstance(calls, list):
            return
        names = list(dict.fromkeys(
            str(item.get("name") or item.get("tool") or "").strip()
            for item in calls
            if isinstance(item, dict)
            and str(item.get("name") or item.get("tool") or "").strip()
        ))
        if names:
            details.append(f"{label}：{'、'.join(names[:8])}")

    if stage == "retrieve_context" and (report := output.get("preference_report")):
        # 区分检索、条件匹配与进入规划的数量，不暴露记忆正文或跨用户标识。
        status = report["status"]
        if status == "skipped":
            details.append("本轮已跳过长期偏好")
        elif status == "failed":
            details.append("长期偏好检索失败，本轮继续规划")
        else:
            if status == "degraded":
                details.append("偏好索引不可用，已降级为文本检索")
            elif "projected" in report:
                suffix = "，已转文本检索" if report.get("text_fallback") else ""
                details.append(f"偏好索引返回 {report['projected']} 条{suffix}")
            details.append(
                f"长期偏好候选 {report['candidates']} 条，进入规划 {report['retained']} 条"
            )
            for key, label in (("filtered", "无效或混合记录"), ("duplicates", "重复"),
                               ("unmatched", "条件不匹配或已覆盖"), ("limited", "超出上限")):
                if report[key]:
                    details.append(f"{label}：{report[key]} 条")
        if report.get("style"):
            add_text("会话画风", report["style"])
        if report.get("workflow_style"):
            details.append("已匹配工作流的默认画风偏好")
        if report.get("workflow"):
            label = "本轮指定" if report["source"] == "explicit" else "长期偏好"
            add_text(f"工作流来源（{label}）", report["workflow"], 160)
    elif stage == "plan_task":
        # 只展示规划窗口的条数，避免展开任务时泄露历史消息正文。
        stats = (output.get("diagnostics") or {}).get("planner") or {}
        if stats.get("mode") == "llm" and stats.get("history_available"):
            details.append(
                f"会话历史：规划使用 {stats['history_injected']} 条，共 {stats['history_available']} 条"
            )
        add_text("本轮提示词", plan.get("prompt"))
        add_workflow()
        add_tools("执行工具", plan.get("tool_calls"))
    elif stage == "review_task":
        add_workflow()
        add_tools("执行工具校验", plan.get("tool_calls"))
        review = output.get("plan_review")
        if isinstance(review, dict):
            repairs = review.get("repairs")
            if isinstance(repairs, list) and repairs:
                details.append(f"参数校验调整：{'、'.join(str(item)[:120] for item in repairs[:8])}")
    elif stage == "call_comfyui":
        calls = output.get("tool_call_results")
        if not isinstance(calls, list):
            result = output.get("tool_result")
            calls = result.get("tool_calls") if isinstance(result, dict) else []
        if isinstance(calls, list):
            status_labels = {
                "success": "成功",
                "error": "失败",
                "skipped": "跳过",
            }
            for item in calls[:8]:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("tool") or item.get("name") or "").strip()
                status = str(item.get("status") or "").strip()
                if name:
                    label = status_labels.get(status, status or "已完成")
                    details.append(f"工具结果：{name}（{label}）")
    elif stage == "save_memory":
        diagnostics = output.get("diagnostics")
        memory_write = diagnostics.get("memory_write") if isinstance(diagnostics, dict) else None
        if isinstance(memory_write, dict) and memory_write.get("requested"):
            extraction_labels = {
                "llm_extracted": "模型提取通过",
                "deterministic_fallback": "规则回退提取",
                "failed": "提取失败",
                "unavailable": "提取器不可用",
            }
            persistence_labels = {
                "saved": "已保存",
                "failed": "存储失败",
                "not_attempted": "未尝试写入",
                "pending": "等待写入",
            }
            extraction_status = str(memory_write.get("extraction_status") or "")
            persistence_status = str(memory_write.get("persistence_status") or "")
            if extraction_status:
                details.append(
                    "长期记忆提取："
                    f"{extraction_labels.get(extraction_status, extraction_status)}"
                )
            if persistence_status:
                details.append(
                    "长期记忆写入："
                    f"{persistence_labels.get(persistence_status, persistence_status)}"
                )
            reason_labels = {
                "model_rejected": "模型未确认该内容适合保存",
                "model_output_invalid": "提取结果未通过内容或证据校验",
                "extractor_error": "模型提取调用失败",
                "preference_extraction_empty": "没有提取到可保存内容",
                "memory_write_failed": "记忆存储操作失败",
            }
            for key in ("extraction_reason", "failure_reason"):
                reason = str(memory_write.get(key) or "")
                label = reason_labels.get(reason)
                if label:
                    details.append(f"长期记忆原因：{label}")
    return details[:12]


def make_activity(
    stage: str,
    phase: str,
    *,
    output: dict[str, Any] | None = None,
    intent: str | None = None,
    occurred_at: str | None = None,
) -> dict[str, Any]:
    activity: dict[str, Any] = {
        "stage": stage,
        "phase": phase,
        "message": activity_message(stage, phase, output=output, intent=intent),
        "occurred_at": occurred_at or datetime.now(UTC).isoformat(),
    }
    details = activity_details(stage, phase, output=output)
    if details:
        activity["details"] = details
    return activity


def append_activity(result_data: dict[str, Any], activity: dict[str, Any]) -> dict[str, Any]:
    """Append one activity while suppressing duplicate nested LangGraph callbacks."""

    activities = [item for item in result_data.get("activity", []) if isinstance(item, dict)]
    if activities:
        previous = activities[-1]
        if all(previous.get(key) == activity.get(key) for key in ("stage", "phase", "message")):
            return result_data
    result_data["activity"] = [*activities[-79:], activity]
    return result_data
