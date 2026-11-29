"""`ndf ci merge` が、自分のアカウントの承認の証跡の後に書かれた利用者の却下を数える振る舞い（#4520）。

利用者は `ndf ci answer` を個人の token で打てるので、却下は `ndf ci merge` と別のアカウントで書かれることがある。承認の後に、
token の利用者か write 以上の権限を持つ書き手が利用者の却下を書いていれば、投稿済みの承認ではマージしない。
書き手の権限を今の token で読めなければ、権限の無い書き手として扱わずに `precondition` で止まる。
"""

from __future__ import annotations

import pytest

from ndf import ci_cli
from ndf.adapters import github
from ndf.contracts import causes
from ndf.core import merge_approval

import merge_hub

APPROVED = ["--approved-head", merge_hub.HEAD, "--approved-base", "main"]
TARGET = merge_approval.MergeTarget(merge_hub.REPO, 7, "main", merge_hub.HEAD)


def _hub(monkeypatch: pytest.MonkeyPatch, **kwargs) -> merge_hub.MergeHub:
    fake = merge_hub.MergeHub(**kwargs)
    monkeypatch.setattr(ci_cli, "_hub", lambda args: fake)
    return fake


def _row(hub: merge_hub.MergeHub, answer: str, *, author: str = "", association: str = "OWNER", author_id: int = 0) -> None:
    """PR 7 へ証跡のコメントを足す。書き手を省けば token の利用者が書いたものになる。"""
    body = merge_approval.render_merge_row(merge_approval.MergeRow(answer, "user", TARGET, True, f"r{answer}"))
    comment = github.Authored(author or hub.login, association, body, author_id=author_id or hub.account_id)
    hub.comments_of.setdefault(7, []).append(comment)


def _other_rejects(hub: merge_hub.MergeHub, association: str) -> None:
    _row(hub, "rejected", author="someone", association=association, author_id=hub.account_id + 1)


def _run(capsys, last_result) -> tuple[int, dict]:
    code = ci_cli.main(["merge", "--pr", "7", "--production-gate", "stale", *APPROVED])
    return code, last_result(capsys.readouterr().out)


def test_merge_does_not_use_an_approval_rejected_later_by_a_trusted_account(monkeypatch, capsys, last_result):
    """承認の後に write 以上の権限を持つ別のアカウントが利用者の却下を書けば、投稿済みの承認でマージせずに承認を取り直させる。"""
    hub = _hub(monkeypatch)
    _row(hub, "approved")
    _other_rejects(hub, "OWNER")

    code, found = _run(capsys, last_result)

    assert code == causes.exit_code("approval_stale") and hub.merged == []
    assert found["cause"]["kind"] == "approval_stale"
    # 証跡の欠けでなく利用者の却下による失効だと、結果から見分けられる（手順書は問い直しへ進む）
    assert found["metrics"]["user_rejected"] is True and "却下" in found["cause"]["detail"]


@pytest.mark.parametrize("association", ["OWNER", "NONE"])
def test_merge_uses_the_approval_when_the_only_later_rejection_does_not_count(monkeypatch, capsys, last_result, association):
    """承認より前の却下（承認し直す前の却下）と、照会せずに除外する第三者の却下では、承認のままマージする。"""
    hub = _hub(monkeypatch)
    if association == "OWNER":
        _other_rejects(hub, association)
        _row(hub, "approved")
    else:
        _row(hub, "approved")
        _other_rejects(hub, association)

    code, found = _run(capsys, last_result)

    assert code == 0 and hub.merged == [7]
    assert found["metrics"]["approved_by"] == "user"


def test_merge_stops_when_the_later_rejecting_account_permission_cannot_be_read(monkeypatch, capsys, last_result):
    """承認の後の却下の書き手の権限を読めなければ、マージせず、キューから外して precondition で止まる。"""
    hub = _hub(monkeypatch, pulls_of={7: merge_hub.pull(queued=True)}, permissions_unreadable=True)
    _row(hub, "approved")
    _other_rejects(hub, "MEMBER")

    code, found = _run(capsys, last_result)

    assert code == causes.exit_code("precondition") and hub.merged == [] and hub.dequeued == [7]
    assert "権限を確かめられない" in found["cause"]["detail"]
    assert hub.calls.count("permission") == 1


def test_merge_reports_a_rejection_by_the_same_account_as_user_rejected(monkeypatch, capsys, last_result):
    """同じアカウントが書いた利用者の却下で承認が無いときも、証跡の欠けと分けて `user_rejected` を返す。"""
    hub = _hub(monkeypatch)
    _row(hub, "approved")
    _row(hub, "rejected")

    code, found = _run(capsys, last_result)

    assert code == causes.exit_code("approval_stale") and found["metrics"]["user_rejected"] is True


def test_merge_does_not_report_a_missing_trail_as_user_rejected(monkeypatch, capsys, last_result):
    """証跡が無いだけのときは `user_rejected` を持たず、文は「承認の証跡が無い」と述べる。"""
    _hub(monkeypatch)

    code, found = _run(capsys, last_result)

    assert code == causes.exit_code("approval_stale") and "user_rejected" not in found["metrics"]
    assert "承認の証跡が無い" in found["cause"]["detail"]
