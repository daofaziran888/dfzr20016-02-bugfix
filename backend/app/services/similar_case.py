"""相似案例领域服务：基于 TF-IDF 相似度查找历史案例，辅助客服判断分类参考。"""
from __future__ import annotations

from collections import Counter
from math import log, sqrt
import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


def _sim_tokenize(text: str) -> Counter:
    chunks = re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", text.lower())
    tokens: Counter = Counter()
    for chunk in chunks:
        if chunk.isascii() or len(chunk) == 1:
            tokens[chunk] += 1
        else:
            for i in range(len(chunk) - 1):
                tokens[chunk[i : i + 2]] += 1
    return tokens


def _sim_score(a: str, b: str) -> float:
    """计算两段文本的 TF-IDF 余弦相似度。"""
    ta = _sim_tokenize(a)
    tb = _sim_tokenize(b)
    # Document frequency: how many docs each term appears in
    df = Counter()
    for term in set(ta):
        df[term] += 1
    for term in set(tb):
        df[term] += 1
    n = 2
    idf = {t: log((n + 1) / max(c, 1)) for t, c in df.items()}
    va = {t: (1 + log(c)) * idf[t] for t, c in ta.items()}
    vb = {t: (1 + log(c)) * idf[t] for t, c in tb.items()}
    dot = sum(v * vb.get(t, 0) for t, v in va.items())
    na = sqrt(sum(v * v for v in va.values()))
    nb = sqrt(sum(v * v for v in vb.values()))
    return dot / (na * nb) if na and nb else 0.0


class SimilarCaseService(BaseModuleService):
    MODULE = "similar_case"
    ENTITY = "历史案例"
    OPERATION_TERM = "匹配案例"
    ACTION_HOLD = None
    LIST_FIELDS = ["参考咨询", "参考分类", "相似度分值", "匹配日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["参考咨询", "参考分类", "相似度分值"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"匹配案例": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def find_similar(self, inquiry_text: str, top_k: int = 5) -> list[dict[str, Any]]:
        """查找与咨询文本最相似的已确认历史案例。"""
        confirmed_inquiries = [
            row for row in store.rows("inquiry")
            if row.get("status") == "已确认"
        ]
        confirmed_cases = [
            row for row in store.rows(self.MODULE)
            if row.get("status") == "已确认"
        ]

        scored: list[tuple[float, dict[str, Any]]] = []
        for inq in confirmed_inquiries:
            content = inq.get("咨询内容", "")
            if content:
                sim = _sim_score(inquiry_text, content)
                if sim > 0.1:
                    scored.append((sim, {
                        "参考咨询": content,
                        "参考分类": inq.get("登记编号", ""),
                        "相似度分值": str(round(sim, 4)),
                        "source_type": "咨询记录",
                    }))
        for case in confirmed_cases:
            ref = case.get("参考咨询", "")
            if ref:
                sim = _sim_score(inquiry_text, ref)
                if sim > 0.1:
                    scored.append((sim, case))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            {**item, "相似度分值": str(round(score, 4))}
            for score, item in scored[:top_k]
        ]