"""升级报送领域服务：处理周期超时或复杂问题，自动升级到更高级别处理。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class EscalationService(BaseModuleService):
    MODULE = "escalation"
    ENTITY = "升级记录"
    OPERATION_TERM = "提交升级"
    ACTION_HOLD = None
    LIST_FIELDS = ["咨询编号", "升级原因", "当前处理", "拟处理人", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["咨询编号", "升级原因", "当前处理"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交升级": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    VALID_REASONS = ["SLA超时", "技术疑难", "客户投诉", "安全风险", "其他"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        reason = str(values.get("升级原因", ""))
        if reason not in self.VALID_REASONS:
            return None, [f"升级原因需为: {', '.join(self.VALID_REASONS)}"]
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["登记编号"] = entry.get("登记编号") or f"ESCA-{entry['id']:04d}"
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = reason != "其他"
        rows.append(entry)
        return entry, []

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不在可执行范围内"

        if action == "提交升级":
            # 升级后自动标记关联的SLA记录为超时
            self._mark_sla_overdue(entry)
            # 通知拟处理人（更新负责人字段）
            entry["当前处理"] = entry.get("拟处理人", entry.get("当前处理", ""))
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["备注说明"] = (entry.get("备注说明", "") + f" | 已升级于{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}").strip(" | ")
            return entry, f"{self.ENTITY}已提交升级至{entry.get('拟处理人')}"

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def _mark_sla_overdue(self, escalation: dict[str, Any]) -> None:
        """升级时标记对应的SLA记录为超时。"""
        inquiry_id = escalation.get("咨询编号", "")
        for row in store.rows("sla"):
            if row.get("咨询编号") == inquiry_id:
                row["是否超时"] = "是"
                row["abnormal"] = True

    def check_sla_and_escalate(self) -> list[dict[str, Any]]:
        """检查SLA超时情况并自动生成升级建议。"""
        from datetime import timedelta
        escalations: list[dict[str, Any]] = []
        for row in store.rows("sla"):
            if row.get("status") == "已确认" and row.get("是否超时") == "是":
                # 检查是否已存在升级记录
                inquiry_id = row.get("咨询编号", "")
                existing = any(
                    e.get("咨询编号") == inquiry_id
                    for e in store.rows("escalation")
                )
                if not existing:
                    escalations.append({
                        "咨询编号": inquiry_id,
                        "升级原因": "SLA超时",
                        "当前处理": row.get("负责人", ""),
                        "拟处理人": "高级经理",
                        "sla_info": row,
                    })
        return escalations