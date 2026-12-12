from __future__ import annotations

from typing import Any

import pytest

from ndf.adapters import git
from ndf.domains.docrebuild import gate_hold


@pytest.fixture(autouse=True)
def hold_only_with_a_real_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    """偽の git の確認で直しのある欠けは、直しの保存を外して欠けだけを返す。公開前の検査は通し、コミットは偽の git のものにする。
    保存・検査・コミットは git の実体が必要なので、実リポジトリのテストが確かめる。"""
    hold, checked, commit = gate_hold.hold_fixes, gate_hold.DocState.checked, gate_hold.commit_fixes

    def only_real(run: Any, seen: Any, rec: Any, exc: Any, push: Any) -> Any:
        if rec.candidates and not isinstance(run.g, git.Git):
            return gate_hold.gap_result(exc)
        return hold(run, seen, rec, exc, push)

    def checked_only_real(self: Any, run: Any) -> Any:
        if isinstance(run.g, git.Git):
            return checked(self, run)
        return {path: self.raw_id(path) for path in self.changed() if path in self.fixable}, None

    def commit_only_real(run: Any, seen: Any, rec: Any, blobs: Any) -> str:
        if isinstance(run.g, git.Git):
            return commit(run, seen, rec, blobs)
        run.g.run("commit")
        return run.g.rev_parse("HEAD")

    monkeypatch.setattr(gate_hold, "hold_fixes", only_real)
    monkeypatch.setattr(gate_hold.DocState, "checked", checked_only_real)
    monkeypatch.setattr(gate_hold, "commit_fixes", commit_only_real)
