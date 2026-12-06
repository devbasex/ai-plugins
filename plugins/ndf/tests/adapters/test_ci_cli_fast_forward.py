"""規則の無い `strict` の早送りの `ndf ci merge`（#5133）: 設定の方式と違う `--require-method` の `--method` の断りと、工程の外の PR の判定し直し。"""

from __future__ import annotations

from ndf import ci_cli
from ndf.contracts import causes

import merge_hub

from .test_ci_cli_target import _bound, _bound_hub, _merge_cmd, _section


def test_5133_strict_fast_forward_refuses_a_required_method_other_than_the_declared_commit(monkeypatch, capsys, last_result) -> None:
    """規則の無い `strict` の早送りは、`--require-method` の `--method` が設定の `merge.commit` と違えば、参照を動かさずに `refused` で止まる。"""
    section = _section(method="strict", commit="rebase")
    hub = _bound_hub(monkeypatch, section)
    args = _bound(hub, section)
    assert ci_cli.main([*_merge_cmd(*args), "--require-method"]) == causes.exit_code("refused")
    detail = last_result(capsys.readouterr().out)["cause"]["detail"]
    assert "指定した方式 merge" in detail and "rebase" in detail
    assert hub.refs == [] and "merge" not in hub.calls


def test_5133_strict_fast_forward_uses_the_declared_commit_for_a_method_route_filled_in(monkeypatch) -> None:
    """`--require-method` の無い `--method`（`ndf route` が許された方式の先頭から補った値）では止まらず、設定の `merge.commit` で早送りする。"""
    section = _section(method="strict", commit="rebase")
    hub = _bound_hub(monkeypatch, section)
    assert ci_cli.main(_merge_cmd(*_bound(hub, section))) == 0
    assert hub.refs != [] and "merge" not in hub.calls


def _outside_fast_forward_hub(monkeypatch):
    """工程の外の PR（head `fix/typo`）を、規則の無い `strict` の早送りで本番へ入れる偽物。マージ先の更新履歴は PR を開く前の 1 件だけ。"""
    section = _section(method="strict", commit="rebase")
    hub = _bound_hub(monkeypatch, section)
    hub.pulls_of[7] = hub.pulls_of[7]._replace(head_ref="fix/typo", created_at="2026-06-01T00:00:00Z")
    hub.config_tip = "t1"
    hub.activity = [{"id": 1, "before": "t0", "after": "t1", "timestamp": "2026-05-01T00:00:00Z"}]
    hub.texts_at = {"t1": hub.files["main"][0]}
    return hub


def test_5133_an_outside_fast_forward_rejudges_even_when_the_blob_is_unchanged(monkeypatch) -> None:
    """承認を省く早送りは、読み直した設定の blob が同じでも判定し直し、履歴の差分を確かめてから参照を進める。"""
    hub = _outside_fast_forward_hub(monkeypatch)
    assert ci_cli.main(_merge_cmd(method="rebase")) == 0
    assert hub.refs == [("main", hub.tip, merge_hub.HEAD)] and hub.calls.count("branch_activity") == 2


def test_5133_an_outside_fast_forward_stops_when_a_version_in_between_fits_the_process(monkeypatch, capsys, last_result) -> None:
    """待つ間に設定が変わって元へ戻り blob が同じでも、その間のバージョンで工程の PR に当たれば、参照を動かさずに止まる。"""
    hub = _outside_fast_forward_hub(monkeypatch)
    hub.pulls_of[7] = hub.pulls_of[7]._replace(head_ref="develop")
    real = hub.compare_tip

    def changed_while_checking(*a: object, **k: object):  # type: ignore[no-untyped-def]
        at = "2026-06-02T00:00:00Z"
        hub.activity[:0] = [
            {"id": 3, "before": "tb", "after": "t1", "timestamp": at},
            {"id": 2, "before": "t1", "after": "tb", "timestamp": at},
        ]
        base = {**_section(method="strict", commit="rebase"), "branches": {"base": "develop", "production": "main"}}
        hub.texts_at["tb"] = merge_hub.project_text(base)
        return real(*a, **k)  # type: ignore[arg-type]

    hub.compare_tip = changed_while_checking  # type: ignore[method-assign]
    assert ci_cli.main(_merge_cmd(method="rebase")) == causes.exit_code("refused")
    assert hub.refs == [] and "判定からやり直す" in last_result(capsys.readouterr().out)["cause"]["detail"]
