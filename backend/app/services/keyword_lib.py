"""关键词库领域服务：为每个意图类别建立关键词词典，驱动 TF-IDF 类别匹配的词汇权重。"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class KeywordLibService(BaseModuleService):
    MODULE = "keyword_lib"
    ENTITY = "关键词"
    OPERATION_TERM = "添加关键词"
    ACTION_HOLD = None
    LIST_FIELDS = ["关键词", "所属类别", "匹配权重", "添加日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["关键词", "所属类别", "匹配权重"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"添加关键词": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        # 验证匹配权重为数值
        try:
            weight = float(values.get("匹配权重", 0))
        except (ValueError, TypeError):
            return None, ["匹配权重需为数值"]
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["匹配权重"] = str(weight)
        entry["添加日期"] = entry.get("添加日期") or date.today().strftime("%Y-%m-%d")
        entry["登记编号"] = entry.get("登记编号") or f"KEYW-{entry['id']:04d}"
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def get_category_keywords(self, category_name: str) -> list[str]:
        """获取指定类别的所有已确认关键词。"""
        return [
            row.get("关键词", "")
            for row in store.rows(self.MODULE)
            if row.get("status") == "已确认"
            and row.get("所属类别") == category_name
            and row.get("关键词")
        ]

    def get_all_keywords_map(self) -> dict[str, list[str]]:
        """获取所有类别→关键词列表的映射。"""
        mapping: dict[str, list[str]] = {}
        for row in store.rows(self.MODULE):
            if row.get("status") == "已确认":
                cat = row.get("所属类别", "")
                kw = row.get("关键词", "")
                if cat and kw:
                    mapping.setdefault(cat, []).append(kw)
        return mapping