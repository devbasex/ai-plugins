"""理由 incomplete の工程の失敗が、形の検査を通る結果で wait・next から返る（#4857）。"""

from types import SimpleNamespace

from ndf.contracts import result
from ndf.progress import definition, run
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
