"""复核回流修复测试：修正原因不得当咨询原文，改判样本需可追溯，待补证可续办。"""
import os
import sys
import tempfile

import pytest

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))


@pytest.fixture(autouse=True)
def isolated_store():
    with tempfile.NamedTemporaryFile(suffix=".sqlite3", delete=False) as tf:
        db_path = tf.name
    os.environ["WORKBENCH_DB"] = db_path
    for mod in [k for k in list(sys.modules) if k.startswith("app")]:
        del sys.modules[mod]
    yield
    for path in (db_path, os.path.join(os.path.dirname(db_path), "triage.sqlite3")):
        try:
            os.unlink(path)
        except OSError:
            pass


def _seed(module: str, **fields):
    from app.store import store
    with store.edit(module):
        rows = store.rows(module)
        nid = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        entry = {"id": nid, "pending": False, "abnormal": False}
        entry.update(fields)
        rows.append(entry)
    return nid


def _seed_category(name="播放体验", kws="播放,视频,卡顿,缓冲"):
    _seed("category", 类别名称=name, 关键词集=kws, 优先级="1", 启用状态="已启用",
          status="已确认", 登记编号=f"CATE-{name}", 负责人="t", 生效版本="v1", 备注说明="")
    _seed("keyword_lib", 关键词="视频播放卡顿", 所属类别=name, 匹配权重="1.0",
          status="已确认", 登记编号=f"KW-{name}", 添加日期="2026-11-29",
          负责人="t", 生效版本="v1", 备注说明="")
    _seed("threshold", 参数名称="min_confidence", 当前阈值="0.05", status="已确认",
          生效时间="2026-11-29", 调整原因="t", 登记编号="TH1",
          负责人="t", 生效版本="v1", 备注说明="")
    _seed("threshold", 参数名称="confidence_margin", 当前阈值="0.01", status="已确认",
          生效时间="2026-11-29", 调整原因="t", 登记编号="TH2",
          负责人="t", 生效版本="v1", 备注说明="")


def _review_row(review_id, original, corrected, reason, **extra):
    row = {
        "id": review_id, "原预测分类": original, "人工判定": corrected,
        "修正原因": reason, "复核人": "主管", "登记编号": f"HUMA-{review_id:04d}",
        "负责人": "主管", "生效版本": "v1", "备注说明": "",
        "status": "草稿", "pending": True, "abnormal": False,
    }
    row.update(extra)
    return row


def _seed_review(review_id, original, corrected, reason, **extra):
    from app.store import store
    row = _review_row(review_id, original, corrected, reason, **extra)
    with store.edit("human_review"):
        store.rows("human_review").append(row)
    return review_id


class TestCorrectionReasonNotTrainingText:

    def test_submit_review_uses_inquiry_text_not_reason(self):
        """改判回流的标注原文必须是咨询原文，修正原因（交班用语）不能进原文。"""
        from app.services.human_review import HumanReviewService
        from app.store import store

        inquiry_text = "视频播放一直卡顿花屏怎么办"
        handover_note = "交班：用户语气激动，已承诺今日回电，勿再让其重复描述"
        iid = _seed("inquiry", 用户编号="U1", 咨询内容=inquiry_text, 咨询渠道="在线客服",
                    登记时间="2026-11-29", 登记编号="INQU-0101", 负责人="客服甲",
                    生效版本="v1", 备注说明="", status="已确认")
        rid = _seed_review(501, "内容检索", "播放体验", handover_note,
                           备注说明="咨询INQU-0101低置信度转复核")

        entry, msg = HumanReviewService().run_action(rid, "提交复核")
        assert entry["status"] == "已确认"

        labels = [r for r in store.rows("label_tool")
                  if r.get("来源复核编号") == "HUMA-0501"]
        assert len(labels) == 1
        label = labels[0]
        assert label["原始文本"] == inquiry_text
        assert label["原始文本"] != handover_note
        assert handover_note not in str(label)
        assert label["样本来源"] == "复核回流"
        assert label["关联咨询登记编号"] == "INQU-0101"
        # 修正原因仍留在复核记录里供回查
        assert store.find("human_review", rid)["修正原因"] == handover_note
        assert iid

    def test_reason_never_enters_prediction_examples(self):
        """已确认改判的修正原因不会被意图预测当成参考样本。"""
        from app.services.human_review import HumanReviewService
        from app.services.intent_predict import IntentPredictService

        _seed_category()
        inquiry_text = "视频播放卡顿且没有声音"
        handover_note = "交班用语：升级二线处理并赠送会员七天"
        _seed("inquiry", 用户编号="U2", 咨询内容=inquiry_text, 咨询渠道="在线客服",
              登记时间="2026-11-29", 登记编号="INQU-0202", 负责人="客服甲",
              生效版本="v1", 备注说明="", status="已确认")
        rid = _seed_review(502, "内容检索", "播放体验", handover_note,
                           备注说明="咨询INQU-0202转复核")
        HumanReviewService().run_action(rid, "提交复核")

        result = IntentPredictService().predict_intent("播放视频的时候卡顿")
        assert handover_note not in str(result["参考样本"])
        assert result["待补证样本"] == []


class TestUnlinkedCorrectionBecomesPendingEvidence:

    def test_unresolved_review_creates_pending_evidence_label(self):
        """原咨询和旧改判对不上：列为待补证，不能先把备注当成咨询原文。"""
        from app.services.human_review import HumanReviewService
        from app.store import store

        reason = "交班：该单无对应咨询记录，先按支付退款口径答复"
        rid = _seed_review(601, "播放体验", "支付退款", reason,
                           备注说明="历史改判，来源不明")
        entry, msg = HumanReviewService().run_action(rid, "提交复核")
        assert entry["status"] == "已确认"

        labels = [r for r in store.rows("label_tool")
                  if r.get("来源复核编号") == "HUMA-0601"]
        assert len(labels) == 1
        label = labels[0]
        assert label["status"] == "待补证"
        assert label["训练资格"] == "待补证"
        assert label["原始文本"] == ""
        assert reason not in str(label)
        # 待补证记录仍留在原列表可续办
        assert store.find("human_review", rid) is not None

    def test_pending_evidence_label_is_not_trainable(self):
        """待补证标注即使被误操作也不能确认成训练样本。"""
        from app.services.human_review import HumanReviewService
        from app.services.label_tool import LabelToolService
        from app.services.intent_predict import IntentPredictService

        _seed_category()
        reason = "交班：无原文，先挂支付退款"
        rid = _seed_review(602, "播放体验", "支付退款", reason)
        HumanReviewService().run_action(rid, "提交复核")
        from app.store import store
        label = next(r for r in store.rows("label_tool")
                     if r.get("来源复核编号") == "HUMA-0602")

        updated, _ = LabelToolService().run_action(label["id"], "提交标注")
        assert updated["status"] == "待补证"

        result = IntentPredictService().predict_intent("支付退款相关咨询")
        assert reason not in str(result)
        assert any(item["来源复核编号"] == "HUMA-0602" for item in result["待补证样本"])


class TestAttachInquiryAction:

    def test_attach_inquiry_success_converts_to_traceable_sample(self):
        """补齐原咨询成功后，回流标注改写为咨询原文并可再确认训练。"""
        from app.services.human_review import HumanReviewService
        from app.services.label_tool import LabelToolService
        from app.store import store

        inquiry_text = "申请退款后一直处理中没有到账"
        _seed("inquiry", 用户编号="U3", 咨询内容=inquiry_text, 咨询渠道="在线客服",
              登记时间="2026-11-29", 登记编号="INQU-0303", 负责人="客服乙",
              生效版本="v1", 备注说明="", status="已确认")
        rid = _seed_review(701, "播放体验", "支付退款", "交班：无原文先挂支付退款")
        HumanReviewService().run_action(rid, "提交复核")

        entry, msg = HumanReviewService().run_action(rid, "补齐原咨询", remark="INQU-0303")
        assert entry is not None, msg
        assert entry["关联咨询登记编号"] == "INQU-0303"
        assert entry["关联原咨询"] == inquiry_text

        label = next(r for r in store.rows("label_tool")
                     if r.get("来源复核编号") == "HUMA-0701")
        assert label["原始文本"] == inquiry_text
        assert label["status"] != "待补证"

        confirmed, _ = LabelToolService().run_action(label["id"], "提交标注")
        assert confirmed["status"] == "已确认"
        assert confirmed["训练资格"] == "可训练（可追溯修正样本）"

    def test_attach_inquiry_accepts_raw_text(self):
        _seed("inquiry", 用户编号="U4", 咨询内容="登录收不到验证码", 咨询渠道="APP",
              登记时间="2026-11-29", 登记编号="INQU-0404", 负责人="客服乙",
              生效版本="v1", 备注说明="", status="已确认")
        rid = _seed_review(702, "播放体验", "账户登录", "交班：待补原文")
        from app.services.human_review import HumanReviewService
        HumanReviewService().run_action(rid, "提交复核")
        entry, msg = HumanReviewService().run_action(rid, "补齐原咨询", remark="登录收不到验证码")
        assert entry is not None, msg
        assert entry["关联咨询登记编号"] == "INQU-0404"

    def test_attach_inquiry_failure_keeps_record_renewable(self):
        """补证请求失败的旧记录仍在原列表可续办，预测不能把它当成独立确认标注。"""
        from app.services.human_review import HumanReviewService
        from app.services.intent_predict import IntentPredictService
        from app.store import store

        reason = "交班：来源不明的支付退款改判"
        rid = _seed_review(703, "播放体验", "支付退款", reason)
        HumanReviewService().run_action(rid, "提交复核")

        entry, msg = HumanReviewService().run_action(rid, "补齐原咨询", remark="INQU-9999")
        assert entry is None
        assert "补证失败" in msg
        # 旧记录仍在原列表
        assert store.find("human_review", rid) is not None
        label = next(r for r in store.rows("label_tool")
                     if r.get("来源复核编号") == "HUMA-0703")
        assert label["status"] == "待补证"
        assert label["原始文本"] == ""

        _seed_category()
        result = IntentPredictService().predict_intent("退款一直不到账")
        assert reason not in str(result)
        assert any(item["来源复核编号"] == "HUMA-0703" for item in result["待补证样本"])

    def test_attach_inquiry_requires_remark(self):
        from app.services.human_review import HumanReviewService
        rid = _seed_review(704, "播放体验", "支付退款", "交班")
        HumanReviewService().run_action(rid, "提交复核")
        entry, msg = HumanReviewService().run_action(rid, "补齐原咨询", remark="   ")
        assert entry is None
        assert "原咨询" in msg


class TestLegacyCleanupProtectsManualLabels:

    def test_cleanup_repairs_legacy_reason_label_and_protects_same_text_manual(self):
        """清理旧说明类样本：回流行就地纠正；同文人工独立标注保留并仍可训练。"""
        from app.services.label_tool import LabelToolService
        from app.store import store

        inquiry_text = "视频播放卡顿且字幕不同步"
        handover_note = "交班用语：建议重装客户端"
        _seed("inquiry", 用户编号="U5", 咨询内容=inquiry_text, 咨询渠道="在线客服",
              登记时间="2026-11-29", 登记编号="INQU-0505", 负责人="客服丙",
              生效版本="v1", 备注说明="", status="已确认")
        rid = _seed_review(801, "内容检索", "播放体验", handover_note,
                           备注说明="咨询INQU-0505转复核", status="已确认", pending=False)

        # 历史错误回流样本：原文被写成修正原因，且没有来源结构化字段
        with store.edit("label_tool"):
            rows = store.rows("label_tool")
            bad_id = max(int(r["id"]) for r in rows) + 1
            rows.append({
                "id": bad_id, "原始文本": handover_note, "标注类别": "播放体验",
                "标注人员": "系统反馈", "标注日期": "2026-10-01",
                "登记编号": f"LABE-{bad_id:04d}", "负责人": "系统", "生效版本": "v1",
                "备注说明": "来源：复核修正 HUMA-0801", "status": "已确认",
                "pending": False, "abnormal": False,
            })
            # 同文但人工独立确认的标注（注意原文恰好也是交班用语文本，来历独立）
            manual_id = bad_id + 1
            rows.append({
                "id": manual_id, "原始文本": handover_note, "标注类别": "播放体验",
                "标注人员": "标注员A", "标注日期": "2026-10-02",
                "登记编号": f"LABE-{manual_id:04d}", "负责人": "标注员A",
                "生效版本": "v1", "备注说明": "人工抽样标注", "status": "已确认",
                "pending": False, "abnormal": False,
            })

        report = LabelToolService().clean_legacy_review_samples()
        assert bad_id in report["repaired"]
        assert manual_id in report["protected_manual_labels"]

        repaired = store.find("label_tool", bad_id)
        assert repaired["原始文本"] == inquiry_text
        assert repaired["样本来源"] == "复核回流"
        assert repaired["来源复核编号"] == "HUMA-0801"

        manual = store.find("label_tool", manual_id)
        assert manual["原始文本"] == handover_note
        assert manual["status"] == "已确认"
        # 人工独立标注仍可用于预测
        from app.training_provenance import is_trainable_label
        assert is_trainable_label(manual)

    def test_cleanup_quarantines_legacy_label_without_inquiry(self):
        from app.services.label_tool import LabelToolService
        from app.store import store

        handover_note = "交班：查无此咨询的历史改判"
        rid = _seed_review(802, "播放体验", "支付退款", handover_note,
                           status="已确认", pending=False)
        with store.edit("label_tool"):
            rows = store.rows("label_tool")
            bad_id = max(int(r["id"]) for r in rows) + 1
            rows.append({
                "id": bad_id, "原始文本": handover_note, "标注类别": "支付退款",
                "标注人员": "系统反馈", "标注日期": "2026-10-01",
                "登记编号": f"LABE-{bad_id:04d}", "负责人": "系统", "生效版本": "v1",
                "备注说明": "来源：复核修正 HUMA-0802", "status": "已确认",
                "pending": False, "abnormal": False,
            })

        report = LabelToolService().clean_legacy_review_samples()
        assert bad_id in report["quarantined"]
        row = store.find("label_tool", bad_id)
        assert row["status"] == "待补证"
        assert row["原始文本"] == ""
        assert rid

    def test_cleanup_removes_duplicate_when_traceable_sample_exists(self):
        """同一复核已有正确回流样本时，旧错误行去重删除，避免同文重复样本。"""
        from app.services.human_review import HumanReviewService
        from app.services.label_tool import LabelToolService
        from app.store import store

        inquiry_text = "退款金额与实际支付不一致"
        _seed("inquiry", 用户编号="U6", 咨询内容=inquiry_text, 咨询渠道="在线客服",
              登记时间="2026-11-29", 登记编号="INQU-0606", 负责人="客服丁",
              生效版本="v1", 备注说明="", status="已确认")
        reason = "交班：已补录原文"
        rid = _seed_review(803, "播放体验", "支付退款", reason,
                           备注说明="咨询INQU-0606转复核")
        HumanReviewService().run_action(rid, "提交复核")
        good = next(r for r in store.rows("label_tool")
                    if r.get("来源复核编号") == "HUMA-0803")
        with store.edit("label_tool"):
            rows = store.rows("label_tool")
            bad_id = max(int(r["id"]) for r in rows) + 1
            rows.append({
                "id": bad_id, "原始文本": reason, "标注类别": "支付退款",
                "标注人员": "系统反馈", "标注日期": "2026-10-01",
                "登记编号": f"LABE-{bad_id:04d}", "负责人": "系统", "生效版本": "v1",
                "备注说明": "来源：复核修正 HUMA-0803", "status": "已确认",
                "pending": False, "abnormal": False,
            })

        report = LabelToolService().clean_legacy_review_samples()
        assert bad_id in report["removed_duplicates"]
        assert store.find("label_tool", bad_id) is None
        assert store.find("label_tool", good["id"]) is not None

    def test_cleanup_is_idempotent(self):
        from app.services.label_tool import LabelToolService
        inquiry_text = "播放器一直缓冲无法拖动进度条"
        _seed("inquiry", 用户编号="U7", 咨询内容=inquiry_text, 咨询渠道="在线客服",
              登记时间="2026-11-29", 登记编号="INQU-0707", 负责人="客服戊",
              生效版本="v1", 备注说明="", status="已确认")
        reason = "交班：重复清理测试"
        _seed_review(804, "内容检索", "播放体验", reason,
                     备注说明="咨询INQU-0707转复核", status="已确认", pending=False)
        from app.store import store
        with store.edit("label_tool"):
            rows = store.rows("label_tool")
            bad_id = max(int(r["id"]) for r in rows) + 1
            rows.append({
                "id": bad_id, "原始文本": reason, "标注类别": "播放体验",
                "标注人员": "系统反馈", "标注日期": "2026-10-01",
                "登记编号": f"LABE-{bad_id:04d}", "负责人": "系统", "生效版本": "v1",
                "备注说明": "来源：复核修正 HUMA-0804", "status": "已确认",
                "pending": False, "abnormal": False,
            })
        first = LabelToolService().clean_legacy_review_samples()
        second = LabelToolService().clean_legacy_review_samples()
        assert bad_id in first["repaired"]
        assert second["repaired"] == [] and second["quarantined"] == []

    def test_quarantine_is_idempotent(self):
        """隔离为待补证的旧行在重复清理时保持原状、可继续等补证。"""
        from app.services.label_tool import LabelToolService
        from app.store import store

        handover_note = "交班：查无咨询的重复隔离测试"
        _seed_review(805, "播放体验", "支付退款", handover_note,
                     status="已确认", pending=False)
        with store.edit("label_tool"):
            rows = store.rows("label_tool")
            bad_id = max(int(r["id"]) for r in rows) + 1
            rows.append({
                "id": bad_id, "原始文本": handover_note, "标注类别": "支付退款",
                "标注人员": "系统反馈", "标注日期": "2026-10-01",
                "登记编号": f"LABE-{bad_id:04d}", "负责人": "系统", "生效版本": "v1",
                "备注说明": "来源：复核修正 HUMA-0805", "status": "已确认",
                "pending": False, "abnormal": False,
            })
        first = LabelToolService().clean_legacy_review_samples()
        second = LabelToolService().clean_legacy_review_samples()
        assert bad_id in first["quarantined"]
        assert second["quarantined"] == []
        assert store.find("label_tool", bad_id)["status"] == "待补证"


class TestPredictionProvenanceAndQualification:

    def test_prediction_reports_which_sample_source_used(self):
        """重新预测可核对采用了可追溯修正样本、独立标注还是关键词。"""
        from app.services.human_review import HumanReviewService
        from app.services.intent_predict import IntentPredictService
        from app.services.label_tool import LabelToolService

        _seed_category()
        inquiry_text = "视频播放时画面卡顿没有声音"
        _seed("inquiry", 用户编号="U8", 咨询内容=inquiry_text, 咨询渠道="在线客服",
              登记时间="2026-11-29", 登记编号="INQU-0808", 负责人="客服己",
              生效版本="v1", 备注说明="", status="已确认")
        rid = _seed_review(901, "内容检索", "播放体验", "交班：改判播放体验",
                           备注说明="咨询INQU-0808转复核")
        HumanReviewService().run_action(rid, "提交复核")
        from app.store import store
        label = next(r for r in store.rows("label_tool")
                     if r.get("来源复核编号") == "HUMA-0901")
        LabelToolService().run_action(label["id"], "提交标注")

        result = IntentPredictService().predict_intent("画面卡顿而且没有声音")
        assert result["参考样本"] == inquiry_text
        assert result["参考样本来源"] == "复核回流"
        assert result["参考样本编号"] == "HUMA-0901"

    def test_manual_label_remains_usable_after_review_submission(self):
        """同文人工独立确认标注在复核回流后仍可用于预测。"""
        from app.services.label_tool import LabelToolService
        from app.services.intent_predict import IntentPredictService
        from app.store import store

        _seed_category()
        text = "字幕和声音不同步怎么调整"
        lid = _seed("label_tool", 原始文本=text, 标注类别="播放体验", 标注人员="标注员B",
                    标注日期="2026-11-29", 登记编号="LABE-9001", 负责人="标注员B",
                    生效版本="v1", 备注说明="人工标注", 样本来源="人工标注",
                    来源复核编号="", 关联咨询登记编号="", 训练资格="待确认标注",
                    status="草稿", pending=True)
        LabelToolService().run_action(lid, "提交标注")
        manual = store.find("label_tool", lid)
        assert manual["样本来源"] == "人工标注"

        result = IntentPredictService().predict_intent("字幕声音不同步")
        assert result["参考样本"] == text
        assert result["参考样本来源"] == "人工标注"

    def test_qualification_endpoint_covers_three_states(self):
        """主管核对：可追溯修正样本 / 待确认标注 / 待补证 三态都能查清。"""
        from app.services.human_review import HumanReviewService
        from app.services.label_tool import LabelToolService

        # 1) 待补证
        rid_pending = _seed_review(910, "播放体验", "支付退款", "交班：无原文")
        HumanReviewService().run_action(rid_pending, "提交复核")
        svc = LabelToolService()
        info = svc.review_training_qualification(rid_pending)
        assert info["qualification"] == "待补证"
        assert info["label_status"] == "待补证"

        # 2) 已关联但标注尚未确认 -> 待确认标注
        _seed("inquiry", 用户编号="U9", 咨询内容="信用卡扣款但交易失败", 咨询渠道="在线客服",
              登记时间="2026-11-29", 登记编号="INQU-0909", 负责人="客服庚",
              生效版本="v1", 备注说明="", status="已确认")
        rid_draft = _seed_review(911, "播放体验", "支付退款", "交班：有原文未确认",
                                 备注说明="咨询INQU-0909转复核")
        HumanReviewService().run_action(rid_draft, "提交复核")
        info = svc.review_training_qualification(rid_draft)
        assert info["qualification"] == "待确认标注"

        # 3) 标注确认后 -> 可训练（可追溯修正样本）
        from app.store import store
        label = next(r for r in store.rows("label_tool")
                     if r.get("来源复核编号") == "HUMA-0911")
        LabelToolService().run_action(label["id"], "提交标注")
        info = svc.review_training_qualification(rid_draft)
        assert info["qualification"] == "可训练（可追溯修正样本）"
        assert info["linked_inquiry"] == "INQU-0909"

    def test_qualification_for_unknown_review(self):
        from app.services.label_tool import LabelToolService
        info = LabelToolService().review_training_qualification(999999)
        assert info["found"] is False


class TestWorkflowScenario:
    """主管在人工复核详情补齐 Q17，再到标注工具查资格，最后登记原咨询与交班用语各一笔。"""

    def test_supervisor_end_to_end(self):
        from app.services.human_review import HumanReviewService
        from app.services.label_tool import LabelToolService
        from app.services.intent_predict import IntentPredictService
        from app.store import store

        _seed_category(name="支付退款", kws="退款,支付,扣款,订单")

        # Q17：一条查无原咨询的旧改判，先处于待补证
        rid = _seed_review(920, "播放体验", "支付退款",
                           "交班用语：安抚客户并承诺48小时内退款到账")
        HumanReviewService().run_action(rid, "提交复核")
        info = LabelToolService().review_training_qualification(rid)
        assert info["qualification"] == "待补证"

        # 主管补登记原咨询（咨询登记模块）
        inquiry_text = "支付完成但订单一直显示未付款"
        iid = _seed("inquiry", 用户编号="U10", 咨询内容=inquiry_text, 咨询渠道="电话",
                    登记时间="2026-11-30", 登记编号="INQU-1010", 负责人="主管",
                    生效版本="v1", 备注说明="Q17补证", status="已确认")
        # 交班用语单独登记为一笔人工独立标注（不与回流样本混淆）
        handover = "交班用语：安抚客户并承诺48小时内退款到账"
        hid = _seed("label_tool", 原始文本=handover, 标注类别="支付退款",
                    标注人员="主管", 标注日期="2026-11-30", 登记编号="LABE-9100",
                    负责人="主管", 生效版本="v1", 备注说明="Q17交班用语登记",
                    样本来源="人工标注", 来源复核编号="", 关联咨询登记编号="",
                    训练资格="待确认标注", status="草稿", pending=True)

        # 补齐原咨询
        entry, msg = HumanReviewService().run_action(rid, "补齐原咨询", remark="INQU-1010")
        assert entry is not None, msg

        # 到标注工具列表核对资格：回流行待确认，人工交班标注独立存在
        info = LabelToolService().review_training_qualification(rid)
        assert info["qualification"] == "待确认标注"
        review_label = next(r for r in store.rows("label_tool")
                            if r.get("来源复核编号") == "HUMA-0920")
        assert review_label["原始文本"] == inquiry_text

        # 两笔标注分别确认
        LabelToolService().run_action(review_label["id"], "提交标注")
        LabelToolService().run_action(hid, "提交标注")
        info = LabelToolService().review_training_qualification(rid)
        assert info["qualification"] == "可训练（可追溯修正样本）"

        manual = store.find("label_tool", hid)
        assert manual["样本来源"] == "人工标注"
        assert manual["原始文本"] == handover

        # 重新预测：相似咨询命中可追溯修正样本（咨询原文），交班用语不会冒充原文
        result = IntentPredictService().predict_intent("付款成功了订单还是未付款")
        assert result["参考样本"] == inquiry_text
        assert result["参考样本来源"] == "复核回流"
        assert handover not in result["参考样本"]
        assert iid
