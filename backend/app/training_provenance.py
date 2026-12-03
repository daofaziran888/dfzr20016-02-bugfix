"""复核回流样本的来源标记与可训练资格判定。

修正原因（交班用语等内部说明）只能留在人工复核记录里供回查，
只有能关联到原咨询的改判，才能把那条咨询原文沉淀为可追溯修正样本。
标注工具里同时存在人工录入标注与复核回流标注，两类数据靠样本来源区分，
清理旧的说明类样本时不得波及同文但来历独立的人工标注。
"""
from __future__ import annotations

import re
from typing import Any

from app.store import store

# 标注样本来源
SOURCE_MANUAL = "人工标注"
SOURCE_REVIEW = "复核回流"

# 回流标注缺少可核对的原咨询时进入的状态
EVIDENCE_PENDING = "待补证"

# 可训练资格文案
QUAL_PENDING_REVIEW = "待确认标注"
QUAL_PENDING_EVIDENCE = "待补证"
QUAL_TRAINABLE_MANUAL = "可训练（人工标注）"
QUAL_TRAINABLE_REVIEW = "可训练（可追溯修正样本）"

_REVIEW_ID_RE = re.compile(r"HUMA-(\d+)")
_INQUIRY_REF_RE = re.compile(r"咨询(INQU-\d+)")


def review_marker(review_id: int) -> str:
    """复核回流标注在备注说明里保留的可追溯标记。"""
    return f"来源：复核修正 HUMA-{review_id:04d}"


def source_review_id(label_row: dict[str, Any]) -> int | None:
    """从结构化字段或旧备注标记中解析回流标注对应的复核记录 id。"""
    raw = label_row.get("来源复核编号")
    if raw:
        match = re.search(r"(\d+)", str(raw))
        if match:
            return int(match.group(1))
    match = _REVIEW_ID_RE.search(str(label_row.get("备注说明", "")))
    return int(match.group(1)) if match else None


def is_review_derived(label_row: dict[str, Any]) -> bool:
    """复核提交后自动追加的标注（含历史遗留行）。"""
    return (
        label_row.get("样本来源") == SOURCE_REVIEW
        or source_review_id(label_row) is not None
    )


def is_manual_label(label_row: dict[str, Any]) -> bool:
    """人工独立录入/确认的标注，同文也不随回流样本清理。"""
    return not is_review_derived(label_row)


def label_source(label_row: dict[str, Any]) -> str:
    """归一化样本来源：历史行没有结构化字段时按是否带复核标记判定。"""
    return SOURCE_REVIEW if is_review_derived(label_row) else SOURCE_MANUAL


def is_trainable_label(label_row: dict[str, Any]) -> bool:
    """只有已确认、持有真实原文且不在待补证状态的标注才能进预测。"""
    if label_row.get("status") != "已确认":
        return False
    if label_row.get("status") == EVIDENCE_PENDING:
        return False
    if label_row.get("训练资格") == QUAL_PENDING_EVIDENCE:
        return False
    return bool(str(label_row.get("原始文本", "")).strip())


def is_corrected_review(review: dict[str, Any]) -> bool:
    """人工判定与原预测不同的改判记录。"""
    return bool(review.get("人工判定")) and review.get("人工判定") != review.get("原预测分类")


def resolve_inquiry(review: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """按显式关联 → 备注引用 → 同文匹配的顺序找回原咨询。

    找不到时返回 (None, "")，调用方必须把回流样本列为待补证，
    不能拿修正原因/备注顶替咨询原文。
    """
    inquiries = store.rows("inquiry")

    ref = str(review.get("关联咨询登记编号") or "").strip()
    if ref:
        row = next((item for item in inquiries if item.get("登记编号") == ref), None)
        if row:
            return row, "显式关联"

    match = _INQUIRY_REF_RE.search(str(review.get("备注说明", "")))
    if match:
        row = next((item for item in inquiries if item.get("登记编号") == match.group(1)), None)
        if row:
            return row, "备注引用"

    linked_text = str(review.get("关联原咨询") or "").strip()
    if linked_text:
        row = next((item for item in inquiries if item.get("咨询内容") == linked_text), None)
        if row:
            return row, "同文匹配"

    return None, ""
