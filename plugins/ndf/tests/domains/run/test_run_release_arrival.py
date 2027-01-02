"""リリースの承認の材料に載せる、含む PR の変更が環境に届いたか（#8110）。git は本物、GitHub と環境の URL は偽物を使う。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.domains.run import release as run_release

from .test_run_release import _develop_to_main, _write, made  # noqa: F401 fixture も持ち込む

URL_ENV, URL = "NDF_TEST_STAGING_URL", "https://staging.example.test/health"


def _staged(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    running: str,
    file: str | None = None,
    **arrival: Any,
) -> dict[str, Any]:
    """環境が応答のヘッダーでコミット `running`（空なら読めない値）を返すリポジトリで、デプロイの記録の無い #6（`file` も変えた）を含む
    リリースの承認の材料。"""
    _develop_to_main(made, "production")
    if file:
        _write(made.work, file, {})
        git_sandbox.sh(made.work, "add", "--", file)
        git_sandbox.sh(made.work, "commit", "-q", "--amend", "--no-edit")
        git_sandbox.sh(made.work, "push", "-qf", "origin", "HEAD:refs/heads/develop")
    setting = {"by": "commit_header", "url_env": URL_ENV, "header": "service-version", **arrival}
    _write(made.work, ".ndf/settings.json", {"version": 1, "verify": {"arrival": setting}})
    merged, nodes = git_sandbox.sh(made.work, "rev-parse", "HEAD", strip=True), made.hub.nodes
    monkeypatch.setattr(
        made.hub, "nodes", lambda *a, **k: {n: {**row, "mergeCommit": {"oid": merged}} for n, row in nodes(*a, **k).items()}
    )
    shown = git_sandbox.sh(made.work, "rev-parse", running, strip=True) if running else "不明"
    monkeypatch.setenv(URL_ENV, URL)
    monkeypatch.setattr(run_release.arrived.http, "read_header", lambda *_: shown)
    return _recorded_approval(made, monkeypatch)


def _recorded_approval(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:  # noqa: F811
    monkeypatch.setattr(run_release.report, "issue_records", lambda *_: [{"issue": 3, "pr": 6}])
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work)
    return waiting.value.approval


def test_環境に届いた_PR_はデプロイの記録が無くても危険に出さず_確かめたとも書かない(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approval = _staged(made, monkeypatch, "HEAD")
    (line,) = approval["arrivals"]["pulls"]
    assert line.startswith("#6: 届いた（")
    assert approval["arrivals"]["note"] == run_release.gate.ARRIVALS_NOTE
    assert approval["risks"] == [run_release.gate.NO_LATE]
    assert approval["deploys_checked"] == [run_release.gate.NO_DEPLOY_RECORD]
    assert approval["recommend"] == {"choice": "approve", "reason": "直すコードも、環境に届いていない変更も無い"}


def test_環境に届いていない_PR_は危険に出す(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    approval = _staged(made, monkeypatch, "HEAD^")
    (line,), (risk,) = approval["arrivals"]["pulls"], approval["risks"]
    assert line.startswith("#6: まだ届いていない（")
    assert risk.startswith("#6: 変更が環境にまだ届いていない（")


def test_環境を読めなければ_届いていないとせず理由を書く(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    approval = _staged(made, monkeypatch, "")
    (line,), (risk,) = approval["arrivals"]["pulls"], approval["risks"]
    for text in (line, risk):
        assert "届いたかを読めなかった" in text and "ヘッダー service-version の値" in text
        assert "届いていない" not in text and URL not in text


def test_届き方の設定の形が違っても_承認の材料は理由を添えて出す(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    (risk,) = _staged(made, monkeypatch, "HEAD", url_env=URL)["risks"]
    assert "届いたかを読めなかった" in risk and "verify.arrival は形が違う" in risk and URL not in risk


@pytest.mark.parametrize(("file", "needed"), [("docs/a.json", False), ("apps/a.json", True)])
def test_環境への反映が不要な変更は_動いているコミットに無くても危険に数えない(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    file: str,
    needed: bool,
) -> None:
    approval = _staged(made, monkeypatch, "HEAD^", file, deploy_paths=["apps/**"])
    assert approval["arrivals"]["pulls"][0].startswith("#6: まだ届いていない（" if needed else "#6: 環境への反映は不要")
    assert (approval["risks"] == [run_release.gate.NO_LATE]) is not needed


@pytest.mark.parametrize("verify", [{}, {"arrival": {"by": "session_ndf"}}])
def test_応答のヘッダーで調べないリポジトリの材料には_届き方を書かない(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    verify: dict[str, Any],
) -> None:
    _develop_to_main(made, "production")
    _write(made.work, ".ndf/settings.json", {"version": 1, "verify": verify})
    approval = _recorded_approval(made, monkeypatch)
    assert "arrivals" not in approval
    assert approval["risks"] == ["#6: クラウド検証環境のデプロイの記録が無い"]
    assert approval["deploys_checked"] == [run_release.gate.NO_DEPLOY]
