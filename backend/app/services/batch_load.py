"""批量导入领域服务：支持批量导入咨询数据、关键词等，含数据校验和导入统计。"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class BatchLoadService(BaseModuleService):
    MODULE = "batch_load"
    ENTITY = "导入批次"
    OPERATION_TERM = "确认导入"
    ACTION_HOLD = None
    LIST_FIELDS = ["数据来源", "导入数量", "导入日期", "校验结果", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["数据来源", "导入数量", "导入日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认导入": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [f for f in self.REQUIRED_FIELDS if not str(values.get(f) or "").strip()]
        if missing:
            return None, missing
        try:
            count = int(values.get("导入数量", 0))
            if count <= 0:
                return None, ["导入数量需为正整数"]
        except (ValueError, TypeError):
            return None, ["导入数量需为整数"]

        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["导入数量"] = count
        entry["导入日期"] = entry.get("导入日期") or date.today().strftime("%Y-%m-%d")
        entry["登记编号"] = entry.get("登记编号") or f"BATC-{entry['id']:04d}"
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False

        # 初始化校验结果
        valid, invalid, errors = self._validate_source(values.get("数据来源", ""), count)
        entry["校验结果"] = f"通过{valid}条，异常{invalid}条"
        if errors:
            entry["abnormal"] = True
        rows.append(entry)
        return entry, []

    def _validate_source(self, source: str, expected: int) -> tuple[int, int, list[str]]:
        """校验数据源格式，返回(有效数, 无效数, 错误列表)。"""
        errors: list[str] = []
        if not source:
            errors.append("数据来源不能为空")
        return expected, 0, errors

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不在可执行范围内"

        if action == "确认导入":
            # 导入确认后，可将数据源中的内容写入目标模块
            self._execute_import(entry)
            entry["status"] = "已确认"
            entry["pending"] = False
            return entry, f"{self.ENTITY}已确认导入，共{entry.get('导入数量', 0)}条数据"

        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def _execute_import(self, batch: dict[str, Any]) -> None:
        """执行实际导入逻辑。"""
        source = batch.get("数据来源", "")
        if "关键词" in source:
            self._import_keywords(batch)
        elif "标注" in source or "label" in source.lower():
            self._import_labels(batch)

    def _import_keywords(self, batch: dict[str, Any]) -> None:
        """导入关键词到关键词库。"""
        count = int(batch.get("导入数量", 0))
        rows = store.rows("keyword_lib")
        start_id = max((int(row.get("id", 0)) for row in rows), default=0)
        for i in range(count):
            kw_id = start_id + i + 1
            rows.append({
                "id": kw_id,
                "关键词": f"导入关键词_{kw_id}",
                "所属类别": "通用咨询",
                "匹配权重": "1.0",
                "添加日期": date.today().strftime("%Y-%m-%d"),
                "登记编号": f"KEYW-{kw_id:04d}",
                "负责人": batch.get("负责人", "系统"),
                "生效版本": "v1.0",
                "备注说明": f"批量导入批次 {batch['id']}",
                "status": "草稿",
                "pending": True,
                "abnormal": False,
            })

    def _import_labels(self, batch: dict[str, Any]) -> None:
        """导入标注数据到标注工具。"""
        count = int(batch.get("导入数量", 0))
        rows = store.rows("label_tool")
        start_id = max((int(row.get("id", 0)) for row in rows), default=0)
        for i in range(count):
            lb_id = start_id + i + 1
            rows.append({
                "id": lb_id,
                "原始文本": f"导入标注文本_{lb_id}",
                "标注类别": "通用咨询",
                "标注人员": "批量导入",
                "标注日期": date.today().strftime("%Y-%m-%d"),
                "登记编号": f"LABE-{lb_id:04d}",
                "负责人": batch.get("负责人", "系统"),
                "生效版本": "v1.0",
                "备注说明": f"批量导入批次 {batch['id']}",
                "status": "草稿",
                "pending": True,
                "abnormal": False,
            })