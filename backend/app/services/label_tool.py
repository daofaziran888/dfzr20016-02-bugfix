"""标注工具领域服务：为意图分类模型提供训练数据标注。

标注数据有两类来历：
- 人工标注：人工录入并独立确认，同文标注在清理回流残留时仍保留、仍可用于预测；
- 复核回流：人工复核改判后自动追加，只有关联到原咨询（可追溯修正样本）才可训练，
  关联不到原咨询的回流标注进入「待补证」，原始文本留空，严禁用修正原因顶替。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store
from app.training_provenance import (
    EVIDENCE_PENDING,
    QUAL_PENDING_EVIDENCE,
    QUAL_PENDING_REVIEW,
    QUAL_TRAINABLE_MANUAL,
    QUAL_TRAINABLE_REVIEW,
    SOURCE_MANUAL,
    SOURCE_REVIEW,
    is_corrected_review,
    is_manual_label,
    is_review_derived,
    is_trainable_label,
    resolve_inquiry,
    review_marker,
    source_review_id,
)


class LabelToolService(BaseModuleService):
    MODULE = "label_tool"
    ENTITY = "标注数据"
    OPERATION_TERM = "提交标注"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "原始文本", "标注类别", "标注人员", "标注日期", "样本来源",
        "来源复核编号", "关联咨询登记编号", "训练资格",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["原始文本", "标注类别", "标注人员"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回", EVIDENCE_PENDING]
    ACTION_RULES = {"提交标注": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["标注日期"] = entry.get("标注日期") or date.today().strftime("%Y-%m-%d")
        entry["登记编号"] = entry.get("登记编号") or f"LABE-{entry['id']:04d}"
        # 工作台手工录入的标注具有独立来历
        entry["样本来源"] = SOURCE_MANUAL
        entry["来源复核编号"] = ""
        entry["关联咨询登记编号"] = entry.get("关联咨询登记编号") or ""
        entry["训练资格"] = entry.get("训练资格") or QUAL_PENDING_REVIEW
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """分离本模块修改和跨模块关键词同步。"""
        with store.edit(self.MODULE):
            entry, msg = self._run_action_core(entry_id, action)
        if entry and action == "提交标注" and entry.get("status") == "已确认":
            self._sync_to_keywords(entry)
        return entry, msg

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return self._run_action_core(entry_id, action)

    def _run_action_core(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不在可执行范围内"

        if action == "提交标注":
            if is_review_derived(entry) and (
                entry.get("status") == EVIDENCE_PENDING
                or entry.get("训练资格") == QUAL_PENDING_EVIDENCE
                or not str(entry.get("原始文本", "")).strip()
            ):
                entry["status"] = EVIDENCE_PENDING
                entry["pending"] = True
                entry["训练资格"] = QUAL_PENDING_EVIDENCE
                return entry, "回流标注缺少可核对的原咨询，已列为待补证，不能作为训练样本"
            entry["标注日期"] = date.today().strftime("%Y-%m-%d")
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["训练资格"] = (
                QUAL_TRAINABLE_REVIEW if is_review_derived(entry) else QUAL_TRAINABLE_MANUAL
            )
            return entry, f"{self.ENTITY}已提交标注"

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def _sync_to_keywords(self, label: dict[str, Any]) -> None:
        """已确认的标注数据自动同步生成关键词条目。"""
        category = label.get("标注类别", "")
        text = label.get("原始文本", "")
        if not category or not text:
            return
        with store.edit("keyword_lib"):
            kw_rows = store.rows("keyword_lib")
            kw_id = max((int(row.get("id", 0)) for row in kw_rows), default=0) + 1
            kw_rows.append({
                "id": kw_id,
                "关键词": text[:50],
                "所属类别": category,
                "匹配权重": "1.0",
                "添加日期": date.today().strftime("%Y-%m-%d"),
                "登记编号": f"KEYW-{kw_id:04d}",
                "负责人": label.get("标注人员", "系统"),
                "生效版本": "v1.0",
                "备注说明": f"从标注数据自动生成 LABE-{label['id']:04d}",
                "status": "草稿",
                "pending": True,
                "abnormal": False,
            })

    def get_training_dataset(self) -> list[dict[str, str]]:
        """仅返回具备可训练资格的标注；修正原因类内部说明一律不在此列。"""
        dataset: list[dict[str, str]] = []
        for row in store.rows(self.MODULE):
            if is_trainable_label(row):
                dataset.append({
                    "text": row.get("原始文本", ""),
                    "label": row.get("标注类别", ""),
                })
        return dataset

    def get_label_distribution(self) -> dict[str, int]:
        distribution: dict[str, int] = {}
        for row in store.rows(self.MODULE):
            cat = row.get("标注类别", "未分类")
            distribution[cat] = distribution.get(cat, 0) + 1
        return distribution

    def review_training_qualification(self, review_id: int) -> dict[str, Any]:
        """供主管在标注工具列表核对某条改判的回流标注取得了什么资格。"""
        review = store.find("human_review", review_id)
        if review is None:
            return {"review_id": review_id, "found": False, "qualification": "无此复核记录"}

        review_no = review.get("登记编号", f"HUMA-{review_id:04d}")
        label_row = next(
            (
                row for row in store.rows(self.MODULE)
                if is_review_derived(row)
                and (row.get("来源复核编号") == review_no or source_review_id(row) == review_id)
            ),
            None,
        )

        if not is_corrected_review(review):
            qualification = "无需回流（判定与原预测一致）"
        elif str(review.get("关联原咨询") or "").strip():
            qualification = (
                QUAL_TRAINABLE_REVIEW
                if label_row and is_trainable_label(label_row)
                else QUAL_PENDING_REVIEW
            )
        else:
            qualification = QUAL_PENDING_EVIDENCE

        return {
            "review_id": review_id,
            "found": True,
            "review_no": review_no,
            "corrected": is_corrected_review(review),
            "linked_inquiry": review.get("关联咨询登记编号", ""),
            "original_text": review.get("关联原咨询", ""),
            "qualification": qualification,
            "label_id": label_row.get("id") if label_row else None,
            "label_status": label_row.get("status") if label_row else None,
        }

    def clean_legacy_review_samples(self) -> dict[str, Any]:
        """清理历史错误回流样本：把修正原因误写成原文的回流标注就地纠正。

        - 同文的人工独立标注一律跳过，清理不影响其用于预测；
        - 能找回原咨询：改写为咨询原文、保留可追溯标记，原状态可保留（待确认标注）；
        - 找不回原咨询：列为待补证、清空原文，不能先把备注当成咨询原文；
        - 同一复核已存在正确回流标注时，删除重复的旧错误行，避免同文重复样本。
        """
        repaired: list[int] = []
        quarantined: list[int] = []
        removed: list[int] = []
        protected_manual: list[int] = []

        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            # 已具备可追溯修正样本的复核编号，旧错误行直接去重删除
            valid_review_nos = {
                row.get("来源复核编号")
                for row in rows
                if is_review_derived(row)
                and row.get("训练资格") != QUAL_PENDING_EVIDENCE
                and str(row.get("原始文本", "")).strip()
            }

            for row in list(rows):
                if is_manual_label(row):
                    protected_manual.append(int(row["id"]))
                    continue

                review_id = source_review_id(row)
                if review_id is None:
                    continue
                # 上一轮已隔离的待补证行保持原状，保证清理可重复执行
                if row.get("status") == EVIDENCE_PENDING:
                    continue
                review = store.find("human_review", review_id)
                if review is None or not is_corrected_review(review):
                    continue

                # 遗留错误样本的特征：原文为空、处于待补证，或原文与修正原因一致
                bad_text = not str(row.get("原始文本", "")).strip() or (
                    str(row.get("原始文本", "")).strip()
                    == str(review.get("修正原因", "")).strip()
                )
                if not bad_text:
                    continue

                inquiry, _match = resolve_inquiry(review)
                review_no = review.get("登记编号", f"HUMA-{review_id:04d}")

                if review_no in valid_review_nos:
                    removed.append(int(row["id"]))
                    rows.remove(row)
                    continue

                row["样本来源"] = SOURCE_REVIEW
                row["来源复核编号"] = review_no
                row["备注说明"] = review_marker(review_id)
                if inquiry is not None:
                    row["原始文本"] = inquiry.get("咨询内容", "")
                    row["关联咨询登记编号"] = inquiry.get("登记编号", "")
                    row["训练资格"] = QUAL_TRAINABLE_REVIEW
                    if row.get("status") in (None, EVIDENCE_PENDING):
                        row["status"] = "草稿"
                    row["pending"] = row.get("status") != "已确认"
                    repaired.append(int(row["id"]))
                else:
                    row["原始文本"] = ""
                    row["关联咨询登记编号"] = ""
                    row["训练资格"] = QUAL_PENDING_EVIDENCE
                    row["status"] = EVIDENCE_PENDING
                    row["pending"] = True
                    quarantined.append(int(row["id"]))

        return {
            "repaired": repaired,
            "quarantined": quarantined,
            "removed_duplicates": removed,
            "protected_manual_labels": protected_manual,
        }
