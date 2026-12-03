"""人工复核领域服务：低置信度预测转人工判定，修正结果回流到分类反馈训练。

回流规则：
- 修正原因只保存在本模块，供复核回查，永远不作为训练原文；
- 只有能关联到原咨询的改判，才把那条咨询原文沉淀为可追溯修正样本；
- 关联不到原咨询的改判生成「待补证」回流标注，补齐原咨询后续办。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.store import store
from app.training_provenance import (
    EVIDENCE_PENDING,
    QUAL_PENDING_EVIDENCE,
    QUAL_TRAINABLE_REVIEW,
    SOURCE_REVIEW,
    is_corrected_review,
    resolve_inquiry,
    review_marker,
    source_review_id,
)


class HumanReviewService(BaseModuleService):
    MODULE = "human_review"
    ENTITY = "复核记录"
    OPERATION_TERM = "提交复核"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "原预测分类", "人工判定", "修正原因", "复核人",
        "关联原咨询", "关联咨询登记编号", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["原预测分类", "人工判定", "修正原因"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "提交复核": "已确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
        "补齐原咨询": None,
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """登记时补齐复核编号，保证回流标注始终可追溯到本记录。"""
        entry, missing = super()._create_entry(values)
        if entry is not None and not str(entry.get("登记编号") or "").strip():
            entry["登记编号"] = f"HUMA-{int(entry['id']):04d}"
        return entry, missing

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        """重写 run_action，将本模块修改与跨模块反馈分开。"""
        with store.edit(self.MODULE):
            entry, msg = self._run_action_core(entry_id, action, remark)
        if entry is None:
            return entry, msg
        if action == "提交复核" and is_corrected_review(entry):
            self._feedback_to_label_training(entry)
        elif action == "补齐原咨询":
            # 补证成功后同步此前挂起的待补证回流标注
            self._feedback_to_label_training(entry)
        return entry, msg

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        return self._run_action_core(entry_id, action, None)

    def _run_action_core(
        self, entry_id: int, action: str, remark: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不在可执行范围内"

        if action == "补齐原咨询":
            return self._attach_inquiry(entry, remark)

        target = self.ACTION_RULES[action]

        if action == "提交复核":
            entry["abnormal"] = is_corrected_review(entry)
            entry["复核人"] = entry.get("复核人") or entry.get("负责人", "系统")
            entry["status"] = "已确认"
            entry["pending"] = False
            if is_corrected_review(entry):
                inquiry, _match = resolve_inquiry(entry)
                if inquiry:
                    entry["关联原咨询"] = inquiry.get("咨询内容", "")
                    entry["关联咨询登记编号"] = inquiry.get("登记编号", "")
            return entry, f"{self.ENTITY}已{action}"

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def _attach_inquiry(
        self, review: dict[str, Any], remark: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        """为旧改判补录原咨询；补证失败不改数据，旧记录留在原列表可续办。"""
        if review.get("status") != "已确认" or not is_corrected_review(review):
            return None, "只有已确认且发生改判的复核记录需要补录原咨询"
        if str(review.get("关联原咨询") or "").strip():
            return None, "该改判已关联原咨询，无需重复补证"

        key = str(remark or "").strip()
        if not key:
            return None, "请提供原咨询的登记编号或原文，无法用修正原因/备注顶替咨询原文"

        inquiries = store.rows("inquiry")
        inquiry = next(
            (item for item in inquiries if item.get("登记编号") == key),
            None,
        )
        if inquiry is None:
            inquiry = next(
                (item for item in inquiries if item.get("咨询内容") == key),
                None,
            )
        if inquiry is None:
            # 补证请求失败：记录诉求但不写训练原文，列表里仍可继续补办
            review["pending"] = True
            return None, f"补证失败：未找到与「{key}」对应的咨询登记，该改判维持待补证"

        review["关联原咨询"] = inquiry.get("咨询内容", "")
        review["关联咨询登记编号"] = inquiry.get("登记编号", "")
        review["pending"] = False
        review["备注说明"] = (
            f"{str(review.get('备注说明') or '').rstrip(' |')} "
            f"| 补录原咨询 {inquiry.get('登记编号', '')}"
        ).strip()
        return review, "原咨询已补齐，回流标注可转为可追溯修正样本"

    def _feedback_to_label_training(self, review: dict[str, Any]) -> None:
        """复核改判回流到标注工具（在 edit 上下文外）。

        能关联到原咨询：写入咨询原文，作为可追溯修正样本（仍需在标注工具确认）。
        关联不到：写入「待补证」标注，原始文本留空，绝不使用修正原因。
        若该复核此前已生成过回流标注（如先补证后再提交），则更新原行而非重复新增。
        """
        inquiry, _match = resolve_inquiry(review)
        review_id = int(review["id"])
        review_no = review.get("登记编号", f"HUMA-{review_id:04d}")
        with store.edit("label_tool"):
            label_rows = store.rows("label_tool")
            # 同时兼容结构化字段与仅在备注里保留 HUMA 标记的历史行
            existing = next(
                (
                    row for row in label_rows
                    if row.get("样本来源") == SOURCE_REVIEW
                    and row.get("来源复核编号") == review_no
                ),
                None,
            )
            if existing is None:
                existing = next(
                    (row for row in label_rows if source_review_id(row) == review_id),
                    None,
                )
            now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
            if existing is not None:
                target = existing
            else:
                label_id = max((int(row.get("id", 0)) for row in label_rows), default=0) + 1
                target = {"id": label_id, "登记编号": f"LABE-{label_id:04d}"}
                label_rows.append(target)

            target.update({
                "标注类别": review.get("人工判定", ""),
                "标注人员": review.get("复核人", "系统反馈"),
                "标注日期": now,
                "负责人": review.get("负责人", ""),
                "生效版本": review.get("生效版本", "v1.0"),
                "备注说明": review_marker(review_id),
                "样本来源": SOURCE_REVIEW,
                "来源复核编号": review_no,
                "abnormal": False,
            })

            if inquiry is not None:
                target["原始文本"] = inquiry.get("咨询内容", "")
                target["关联咨询登记编号"] = inquiry.get("登记编号", "")
                target["训练资格"] = QUAL_TRAINABLE_REVIEW
                target["status"] = "草稿"
                target["pending"] = True
            else:
                target["原始文本"] = ""
                target["关联咨询登记编号"] = ""
                target["训练资格"] = QUAL_PENDING_EVIDENCE
                target["status"] = EVIDENCE_PENDING
                target["pending"] = True
