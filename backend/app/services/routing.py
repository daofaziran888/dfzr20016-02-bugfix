"""转接路由领域服务：根据意图类别匹配坐席，管理路由规则与优先级调度。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class RoutingService(BaseModuleService):
    MODULE = "routing"
    ENTITY = "路由规则"
    OPERATION_TERM = "启用规则"
    ACTION_HOLD = None
    LIST_FIELDS = ["意图类别", "目标坐席", "转接条件", "优先级", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["意图类别", "目标坐席", "转接条件"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"启用规则": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        try:
            int(values.get("优先级", "0"))
        except (ValueError, TypeError):
            return None, ["优先级需为整数"]
        entry["登记编号"] = entry.get("登记编号") or f"ROUT-{entry['id']:04d}"
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def route_to_agent(self, intent_category: str) -> dict[str, Any] | None:
        """根据意图类别查找优先级最高的已启用路由规则。"""
        enabled_rules = sorted(
            [
                row for row in store.rows(self.MODULE)
                if row.get("status") == "已确认"
                and row.get("意图类别") == intent_category
            ],
            key=lambda r: int(r.get("优先级", 0)),
            reverse=True,
        )
        if not enabled_rules:
            return None
        return enabled_rules[0]

    def get_routing_table(self) -> dict[str, str]:
        """获取意图类别到坐席的路由映射表。"""
        mapping: dict[str, str] = {}
        for row in store.rows(self.MODULE):
            if row.get("status") == "已确认":
                cat = row.get("意图类别", "")
                agent = row.get("目标坐席", "")
                if cat and agent:
                    mapping[cat] = agent
        return mapping