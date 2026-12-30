"""子どものセッション（設定 `kids.stage`）のリリース: 見守る人が承認するまで進まない（#7510）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ndf.domains.run import release as run_release
from ndf.domains.run import release_held

from . import test_run_release

made = test_run_release.made
HEAD = "a" * 40


def test_見守る人が承認するまで_リリースは進まない(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """承認を求めない初期開発のリポジトリでも、子どものセッションでは止まる。"""
    monkeypatch.setenv("NDF_KIDS_STAGE", "g3")
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    route = waiting.value.approval["route"]
    assert (route["cause"]["kind"], route["changes"]) == ("person", []) and "見守る人" in route["cause"]["text"]
    with pytest.raises(run_release.ApprovalWaiting, match="見守る人"):  # 見守る人のものでない承認では進まない
        run_release.release("patch", made.work, approve=True)
    assert release_held.keep_guardian_approval(made.work, "b" * 40) is False  # 違う先頭への承認は残さない
    assert made.hub.merges == []
    assert release_held.keep_guardian_approval(made.work, HEAD[:7]) is True
    assert run_release.release("patch", made.work, approve=True)["version"] == "1.2.4"
