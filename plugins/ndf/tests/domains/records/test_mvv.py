"""MVV の記録: worktree のキー（#2603）・設定の状態・記録の保存先。"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf import identity
from ndf.domains.records import mvv
from ndf.domains.records import mvv_decide as md


def _decl(version: int) -> dict:
    return {"body": "mvv.md", "versions": [{"version": version, "sha256": "s"}]}


def test_status_compares_the_body_with_the_approved_record() -> None:
    assert md.status(None, None) == md.State.ABSENT
    assert md.status({"versions": []}, "s") == md.State.UNAPPROVED
    assert md.status(_decl(1), "s") == md.State.APPROVED
    assert md.status(_decl(1), "t") == md.State.MISMATCH
    assert md.status(_decl(1), None) == md.State.UNREADABLE


# 現状固定（I-011 の前）: スナップショットの保存先は NDF_MVV_STATE_DIR → 状態の保存先の順。状態の保存先を解けなければ IdentityError のまま
def test_state_dir_prefers_the_env_dir_and_raises_without_it_and_the_state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(tmp_path / "m"))
    monkeypatch.setattr(identity, "load", _unloadable)
    assert mvv.state_dir() == tmp_path / "m"
    # 環境変数も状態の保存先も無ければ IdentityError
    monkeypatch.delenv("NDF_MVV_STATE_DIR")
    with pytest.raises(identity.IdentityError):
        mvv.state_dir()


@pytest.mark.parametrize("env", [None, ""])
def test_state_dir_falls_back_to_the_state_dir_when_the_env_is_unset_or_empty(env: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    if env is None:
        monkeypatch.delenv("NDF_MVV_STATE_DIR", raising=False)
    else:
        monkeypatch.setenv("NDF_MVV_STATE_DIR", env)
    state = identity.load().state_dir
    assert mvv.state_dir() == state


def _unloadable() -> identity.PluginIdentity:
    raise identity.IdentityError("plugin.json を読めない")
