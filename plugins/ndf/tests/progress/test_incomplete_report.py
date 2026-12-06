"""理由 incomplete の工程の失敗が、形の検査を通る結果で wait・next から返る（#4857）。"""

from types import SimpleNamespace

from ndf.contracts import result
from ndf.domains.crossreview import finish_decide as fin
from ndf.progress import definition, run, run_failed
from ndf.progress.invoke import StageResult

GAP = {"kind": "finding", "name": "r6-1", "reason": "直しも見送りも決めていない"}


def _stage():
    s = definition.load_definition("standard").stage("デプロイ")
    return s, next(st for st in s.steps if st.id == "release")


def _draft(report):
    s, step = _stage()
    (draft,) = run._step_draft(SimpleNamespace(rev=3), s, step, SimpleNamespace(generation=0), StageResult(report, {}))
    return draft


def _failed_report(payload):
    s, _ = _stage()
    ev = SimpleNamespace(draft=SimpleNamespace(payload=payload))
    v = SimpleNamespace(machine_id="m1", rev=3, whole="failed")
    m = SimpleNamespace(stage=s, event=ev, action="failed", step=None)
    out = run._failed_report(v, m)
    assert result.errors(out) == []  # 形の検査を通る（#4857 の 1）
    return out


def test_incomplete_without_gaps_gets_one_gap_for_the_stopped_step():
    draft = _draft(result.stopped("plan", "incomplete", "欠けが残った"))
    out = _failed_report(draft.payload)
    assert out["cause"]["kind"] == "incomplete"
    (gap,) = out["gaps"]
    assert gap["name"] == "release" and gap["reason"] == "欠けが残った" and gap["kind"] == "step"
    assert set(out["routes"]) >= {"retry", "cancel"}


def test_incomplete_with_gaps_carries_them():
    draft = _draft(result.stopped("plan", "incomplete", "欠けが残った", gaps=[GAP]))
    assert draft.payload["gaps"] == [GAP]
    assert _failed_report(draft.payload)["gaps"] == [GAP]


def test_an_old_event_without_gaps_is_filled_the_same_way():
    payload = {"cause": {"kind": "incomplete", "detail": "古い失敗"}, "step": "release"}
    out = _failed_report(payload)
    assert out["gaps"] and out["gaps"][0]["reason"] == "古い失敗"


def test_malformed_gaps_are_dropped_and_filled():
    out = _failed_report({"cause": {"kind": "incomplete", "detail": "d"}, "step": "s", "gaps": [{"kind": "x"}, "a", []]})
    assert out["gaps"] == [{"kind": "step", "name": "s", "reason": "d"}]


def test_other_kinds_do_not_get_gaps():
    draft = _draft(result.stopped("plan", "test_failed", "落ちた"))
    assert "gaps" not in draft.payload
    assert "gaps" not in _failed_report(draft.payload)


# 延長枠切れの結果（#5120 の受け入れ条件 10）: 続けるのに要る値を名前に持つ欠けと、最後の修正が読まれていない欠けが、形の検査を通る
EXTENSION_GAPS = [
    {"kind": "no_extension_round", "name": "extension_rounds>=3", "reason": "延長ラウンドを使い切った"},
    {"kind": "unreviewed_fix", "name": "last_round", "reason": "最後のラウンドで直した修正を、レビューする AI がまだ読んでいない"},
]


def test_extension_rounds_used_up_returns_a_valid_result_with_the_required_value_in_the_gaps():
    """上限を使い切って止まった工程は、`ndf progress next` が終了コード 2（形の誤り）にならず、停止理由・欠けの一覧・次の手を返す。"""
    draft = _draft(result.stopped("plan", "incomplete", "延長ラウンドを使い切った", gaps=EXTENSION_GAPS))
    out = _failed_report(draft.payload)
    assert out["cause"]["kind"] == "incomplete"
    assert out["gaps"] == EXTENSION_GAPS
    assert set(out["routes"]) >= {"retry", "cancel"}


def test_max_rounds_stop_returns_a_valid_result_with_its_unresolved_finding():
    """通常ラウンドの上限で終わった結果（欠けは未解決の指摘）も、形の検査を通る。"""
    gap = {"kind": "unresolved_finding", "name": "r4-1", "reason": "四つ目が消える"}
    out = _failed_report(_draft(result.stopped("plan", "incomplete", "4 ラウンドで max_rounds", gaps=[gap])).payload)
    assert (out["cause"]["kind"], out["gaps"]) == ("incomplete", [gap])


def test_unresolved_finding_gaps_keep_their_severity_through_the_failed_event():
    """未解決の指摘の欠けは重要度を `severity` で持ち、失敗の事象へ写しても残る。尺度に無い重要度は欄ごと省く（#5120）。"""
    found = [
        fin.Finding("r5-1", "読みにくい", fin.UNRESOLVED, None, severity="critical"),
        fin.Finding("r5-2", "重要度が無い", fin.UNRESOLVED, None),
        fin.Finding("r5-3", "尺度に無い", fin.UNRESOLVED, None, severity="huge"),
    ]
    gaps = fin._finding_gaps(found)
    assert [g.get("severity") for g in gaps] == ["critical", None, None] and "severity" not in gaps[1]
    draft = _draft(result.stopped("plan", "incomplete", "延長ラウンドを使い切った", gaps=gaps))
    assert draft.payload["gaps"] == gaps and _failed_report(draft.payload)["gaps"] == gaps


def test_an_empty_severity_is_not_copied():
    gap = {**GAP, "severity": ""}
    assert run_failed.failed_gaps({"kind": "incomplete", "detail": "d"}, "s", [gap]) == [GAP]
