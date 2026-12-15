"""規則の無い `strict` の早送りの `ndf ci merge`（#5133）: 設定の方式と違う `--require-method` の `--method` の断り。"""

from __future__ import annotations

from ndf import ci_cli
from ndf.contracts import causes

from .test_ci_cli_target import _merge_cmd, _method_hub, _section


def test_5133_strict_fast_forward_refuses_a_required_method_other_than_the_declared_commit(monkeypatch, capsys, last_result) -> None:
    """規則の無い `strict` の早送りは、`--require-method` の `--method` が設定の `merge.commit` と違えば、参照を動かさずに `refused` で止まる。"""
    hub = _method_hub(monkeypatch, _section(method="strict", commit="rebase"))
    assert ci_cli.main([*_merge_cmd(), "--require-method"]) == causes.exit_code("refused")
    detail = last_result(capsys.readouterr().out)["cause"]["detail"]
    assert "指定した方式 merge" in detail and "rebase" in detail
    assert hub.refs == [] and "merge" not in hub.calls


def test_5133_strict_fast_forward_uses_the_declared_commit_for_a_method_route_filled_in(monkeypatch) -> None:
    """`--require-method` の無い `--method`（`ndf route` が許された方式の先頭から補った値）では止まらず、設定の `merge.commit` で早送りする。"""
    hub = _method_hub(monkeypatch, _section(method="strict", commit="rebase"))
    assert ci_cli.main(_merge_cmd()) == 0
    assert hub.refs != [] and "merge" not in hub.calls
