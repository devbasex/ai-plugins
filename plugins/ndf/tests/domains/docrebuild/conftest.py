from __future__ import annotations

from typing import Any

import pytest

from ndf.adapters import git
from ndf.domains.docrebuild import gate_hold


@pytest.fixture(autouse=True)
def hold_only_with_a_real_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    """偽の git の確認で直しのある欠けは、直しの保存を外して欠けだけを返す。保存は git の実体が必要なので、実リポジトリのテストが確かめる。"""
    hold = gate_hold.hold_fixes

    def only_real(run: Any, docs: Any, rec: Any, exc: Any, push: Any) -> Any:
        if rec.candidates and not isinstance(run.g, git.Git):
            return gate_hold.gap_result(exc)
        return hold(run, docs, rec, exc, push)

    monkeypatch.setattr(gate_hold, "hold_fixes", only_real)
