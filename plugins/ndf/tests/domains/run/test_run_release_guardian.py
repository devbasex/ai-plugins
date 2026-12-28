"""子どものセッション（設定 `kids.stage`）のリリース: 見守る人が承認するまで進まない（#7510）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ndf.domains.run import release as run_release

from . import test_run_release

made = test_run_release.made
HEAD = "a" * 40


def test_見守る人が承認するまで_リリースは進まない(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """承認を求めない初期開発のリポジトリでも、子どものセッションでは止まる。"""
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", made.work)
    with pytest.raises(run_release.ApprovalWaiting, match="見守る人"):  # 見守る人のものでない承認では進まない
        run_release.release("patch", made.work, approve=True)
    assert run_release.keep_guardian_approval(made.work, "b" * 40) is False  # 違う先頭への承認は残さない
    assert made.hub.merges == []
    assert run_release.keep_guardian_approval(made.work, HEAD[:7]) is True
    assert run_release.release("patch", made.work, approve=True)["version"] == "1.2.4"
