"""应答模板领域服务：为每个意图类别预设客服话术模板，支持模板审核启用管理。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class TemplateReplyService(BaseModuleService):
    MODULE = "template_reply"
    ENTITY = "话术模板"
    OPERATION_TERM = "启用模板"
    ACTION_HOLD = None
    LIST_FIELDS = ["模板名称", "适用类别", "话术内容", "审核状态", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["模板名称", "适用类别", "话术内容"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"启用模板": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["审核状态"] = entry.get("审核状态", "待审核")
        entry["登记编号"] = entry.get("登记编号") or f"TEMP-{entry['id']:04d}"
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不在可执行范围内"

        if action == "启用模板":
            entry["审核状态"] = "已启用"
            entry["status"] = "已确认"
            entry["pending"] = False
            return entry, f"{self.ENTITY}「{entry.get('模板名称')}」已启用"

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def get_template_by_category(self, category_name: str) -> dict[str, Any] | None:
        """根据意图类别获取已启用的话术模板。"""
        for row in store.rows(self.MODULE):
            if (row.get("status") == "已确认" and row.get("审核状态") == "已启用"
                    and row.get("适用类别") == category_name):
                return row
        return None