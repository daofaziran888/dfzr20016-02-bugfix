"""知识条目领域服务：管理客服知识库文章，按分类关联意图类别。"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class KnowledgeService(BaseModuleService):
    MODULE = "knowledge"
    ENTITY = "知识库"
    OPERATION_TERM = "发布条目"
    ACTION_HOLD = None
    LIST_FIELDS = ["条目标题", "所属分类", "内容摘要", "更新日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["条目标题", "所属分类", "内容摘要"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"发布条目": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["更新日期"] = entry.get("更新日期") or date.today().strftime("%Y-%m-%d")
        entry["登记编号"] = entry.get("登记编号") or f"KNOW-{entry['id']:04d}"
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

        if action == "发布条目":
            entry["更新日期"] = date.today().strftime("%Y-%m-%d")
            entry["status"] = "已确认"
            entry["pending"] = False
            return entry, f"{self.ENTITY}「{entry.get('条目标题')}」已发布"

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def search_by_category(self, category_name: str) -> list[dict[str, Any]]:
        """按意图类别搜索已发布的知识条目。"""
        return [
            row for row in store.rows(self.MODULE)
            if row.get("status") == "已确认"
            and (row.get("所属分类") == category_name
                 or category_name in str(row.get("所属分类", "")))
        ]

    def fulltext_search(self, keyword: str) -> list[dict[str, Any]]:
        """全文搜索知识库条目。"""
        results = []
        for row in store.rows(self.MODULE):
            if row.get("status") != "已确认":
                continue
            title = str(row.get("条目标题", ""))
            summary = str(row.get("内容摘要", ""))
            if keyword.lower() in title.lower() or keyword.lower() in summary.lower():
                results.append(row)
        return results

    def get_knowledge_stats(self) -> dict[str, int]:
        """获取知识库统计信息。"""
        by_category: dict[str, int] = {}
        for row in store.rows(self.MODULE):
            if row.get("status") == "已确认":
                cat = row.get("所属分类", "未分类")
                by_category[cat] = by_category.get(cat, 0) + 1
        return by_category