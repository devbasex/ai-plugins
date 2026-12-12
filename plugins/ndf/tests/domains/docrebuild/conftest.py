from __future__ import annotations

from typing import Any

import pytest

from ndf.adapters import git
from ndf.domains.docrebuild import gate_hold


@pytest.fixture(autouse=True)
def hold_only_with_a_real_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    """偽の git の確認で直しのある欠けは、直しの保存を外して欠けだけを返す。保存は git の実体が必要なので、実リポジトリのテストが確かめる。"""
    hold = gate_hold.hold_fixes

    checked = gate_hold.DocState.checked

    def only_real(run: Any, seen: Any, rec: Any, exc: Any, push: Any) -> Any:
        if rec.candidates and not isinstance(run.g, git.Git):
            return gate_hold.gap_result(exc)
        return hold(run, seen, rec, exc, push)

    def checked_only_real(self: Any, run: Any) -> Any:
        return checked(self, run) if isinstance(run.g, git.Git) else ({}, None)

    monkeypatch.setattr(gate_hold, "hold_fixes", only_real)
    monkeypatch.setattr(gate_hold.DocState, "checked", checked_only_real)
