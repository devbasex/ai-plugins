"""`ndf ci merge` のマージの対象の決め方（`--pr`・`--branch`・`--base`）。マージ先・head・リポジトリの違う PR はマージしない。"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from ndf import ci_cli
from ndf.adapters import github
from ndf.contracts import causes, exit_codes, result
from ndf.core.branch_strategy import Strategy

import merge_hub
import strategy_fixture

BASE = "sprint/x"
# 承認待ちで止まったときの終了コード（`ndf ci merge` の gate）
GATE_EXIT = exit_codes.first_code(result.GATE)
HEAD_REF = "unit/a"


def _pull(number: int = 7, base: str = BASE, ref: str = HEAD_REF, **changed: object) -> github.Pull:
    return merge_hub.pull(number=number, base=base, ref=ref)._replace(**changed)


@pytest.fixture
def use(monkeypatch: pytest.MonkeyPatch) -> Callable[..., merge_hub.MergeHub]:
    """作業場所の HEAD が `merge_hub.HEAD` で、`pulls` の PR を持つ偽の GitHub に差し替える。"""

    class FakeGit:
        def rev_parse(self, _rev: str) -> str:
            return merge_hub.HEAD

        def remote_repo(self) -> str:
            return merge_hub.REPO

    def make(*pulls: github.Pull, **hub_args: object) -> merge_hub.MergeHub:
        hub = merge_hub.MergeHub(
            pulls_of={p.number: p for p in pulls},
            files={BASE: (merge_hub.project_text(merge_hub.strategy()), "c1")},
            **hub_args,
        )
        monkeypatch.setattr(ci_cli.git, "Git", FakeGit)
        monkeypatch.setattr(ci_cli, "GitHub", lambda *_: hub)
        monkeypatch.setattr(github, "client", lambda **_: None)
        return hub

    return make


UNIT = ["merge", "--pr", "7", "--branch", HEAD_REF, "--base", BASE, "--reviewed", merge_hub.HEAD]


def test_the_numbered_pull_is_merged_when_it_matches(use, capsys, last_result) -> None:
    # 同じ head から別のマージ先へ出した PR があっても、番号の PR をマージする
    hub = use(_pull(number=8, base="main"), _pull())
    assert ci_cli.main(UNIT) == 0
    assert hub.merged == [7] and last_result(capsys.readouterr().out)["metrics"]["merge"] == "merged"


@pytest.mark.parametrize(
    ("changed", "word"),
    [
        ({"head_ref": "unit/b"}, "unit/b"),
        ({"base_ref": "main"}, "main"),
        ({"cross_repository": True}, "フォーク"),
        ({"state": "closed"}, "閉じ"),
        # マージ先の確かめはマージ済みの確かめより先
        ({"state": "closed", "merged": True, "base_ref": "main"}, "main"),
    ],
)
def test_a_numbered_pull_that_does_not_match_is_refused_without_requests(use, capsys, last_result, changed, word) -> None:
    hub = use(_pull(**changed))
    assert ci_cli.main(UNIT) == causes.exit_code("refused")
    found = last_result(capsys.readouterr().out)
    assert found["cause"]["kind"] == "refused" and word in found["cause"]["detail"]
    assert hub.calls == ["pulls"] and hub.merged == [] and hub.dequeued == []


@pytest.mark.parametrize("option", [["--base", BASE], ["--branch", HEAD_REF]])
def test_either_option_alone_checks_the_numbered_pull(use, option) -> None:
    hub = use(_pull(cross_repository=True))
    assert ci_cli.main(["merge", "--pr", "7", *option]) == causes.exit_code("refused")
    assert hub.merged == []


def test_a_merged_numbered_pull_that_matches_is_ok_and_hands_over_the_merge_commit(use, capsys, last_result) -> None:
    hub = use(_pull(state="closed", merged=True, merge_sha="e" * 40))
    assert ci_cli.main(UNIT) == 0
    found = last_result(capsys.readouterr().out)
    assert found["metrics"]["merge"] == "already" and hub.merged == []
    # 単位を流す処理は、この値でスプリントの作業場所を進める（GitHub へ読み直さない。#4369）
    assert found["items"] == [{"kind": "pr", "number": 7, "merge_sha": "e" * 40}]


def test_the_number_alone_keeps_treating_a_closed_pull_as_a_precondition(use) -> None:
    use(_pull(state="closed"))
    assert ci_cli.main(["merge", "--pr", "7"]) == causes.exit_code("precondition")


def test_a_number_that_is_not_a_pull_is_a_precondition(use) -> None:
    use()
    assert ci_cli.main(UNIT) == causes.exit_code("precondition")


def test_a_base_changed_right_before_sending_is_refused(use, capsys, last_result) -> None:
    hub = use(_pull(), pull_at_merge=_pull(base="main"))
    assert ci_cli.main(UNIT) == causes.exit_code("refused")
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "refused" and hub.merged == []


def test_branch_with_base_picks_the_open_pull_to_that_base(use) -> None:
    hub = use(_pull(number=8, base="main"), _pull())
    assert ci_cli.main(["merge", "--branch", HEAD_REF, "--base", BASE]) == 0
    assert hub.merged == [7]


def test_branch_with_base_without_such_a_pull_is_a_precondition(use, capsys, last_result) -> None:
    hub = use(_pull(base="main"), _pull(number=8, cross_repository=True))
    assert ci_cli.main(["merge", "--branch", HEAD_REF, "--base", BASE]) == causes.exit_code("precondition")
    assert BASE in last_result(capsys.readouterr().out)["cause"]["detail"] and hub.merged == []


def test_neither_branch_nor_number_is_invalid(use, capsys, last_result) -> None:
    hub = use(_pull())
    assert ci_cli.main(["merge", "--base", BASE]) == causes.exit_code("invalid")
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "invalid" and hub.calls == []


# --- #4795 の再現（Task 1）: 起票の設定（tag: null・github_release: false・cd: null・自動の届け先 2 行） ---------------

# 起票者が記録した `branch_strategy.release`（要求仕様の「事象」）
ISSUE_4795_RELEASE = {
    "form": "package-plugin",
    "version_store": {"kind": "none"},
    "tag": None,
    "github_release": False,
    "cd": None,
    "deliveries": [
        {
            "target": "main ブランチ（install.sh が取得）",
            "kind": "auto",
            "trigger": "main へのマージ",
            "branch": "main",
            "channel": "production",
            "versioned": True,
        },
        {
            "target": "GitHub Pages のインストーラ",
            "kind": "auto",
            "trigger": "pages.yml",
            "branch": "main",
            "channel": "production",
            "versioned": False,
        },
    ],
}
# 起票者が打ったマージのコマンド（`--production-gate` は既定の stop。証跡が無ければ承認待ちの終了コード 10）
APPROVED = ["merge", "--pr", "7", "--approved-head", merge_hub.HEAD, "--approved-base", "main"]


def _issue_4795_hub(monkeypatch: pytest.MonkeyPatch) -> merge_hub.MergeHub:
    """起票の設定を `main` に持ち、`main` 宛ての PR #7 を持つ偽の GitHub を `ndf ci merge` に使わせる。"""
    section = {"branches": {"base": "main", "production": "main"}, "release": ISSUE_4795_RELEASE}
    hub = merge_hub.ReleaseHub(pulls_of={7: merge_hub.pull()}, files={"main": (merge_hub.project_text(section), "c1")})

    class FakeGit:
        def __init__(self, *_: object) -> None:
            pass

        def rev_parse(self, _rev: str) -> str:
            return merge_hub.HEAD

        def remote_repo(self) -> str:
            return merge_hub.REPO

    monkeypatch.setattr(ci_cli.git, "Git", FakeGit)
    monkeypatch.setattr(ci_cli, "GitHub", lambda *_: hub)
    monkeypatch.setattr(github, "client", lambda **_: None)
    return hub


def _issue_4795_strategy() -> Strategy:
    """会話のセッションが `ndf ci merge` でマージする設定（`cd: null`）に、起票のリリースの設定を入れたもの。"""
    got = strategy_fixture.section("web-trunk")
    got["release"] = {**got["release"], **ISSUE_4795_RELEASE}
    return Strategy(got)


def _material(note: str = "") -> str:
    from ndf.core import release_approval

    return "# 承認資料\n\n" + "\n".join(release_approval.material_lines(merge_hub.HEAD, "main", "c1")) + f"\n{note}"


def _answer(hub: merge_hub.MergeHub, value: str, material: str, copy: bool = True) -> object:
    """`release-steps present`（回答済みなら質問し直し）→ `answer --by user`。`copy` が偽なら、写しを書かずに SSOT だけを置く
    （写しの投稿が届かなかった状態）。"""
    from ndf.core import release_approval
    from ndf.domains.release import trail

    got = trail.present(hub, 7, material, _issue_4795_strategy(), reask=True)
    shown = trail.Shown(merge_hub.HEAD, trail.material_digest(material), got.presentation, got.after)
    if not copy:
        body = release_approval.render_trail(
            value, merge_hub.HEAD, "user", shown.material_sha256, release_approval.Answering(got.presentation, got.after)
        )
        return trail.Publisher(hub).comment(7, body)
    return trail.answer(hub, 7, value, "user", shown, _issue_4795_strategy())


def test_4795_a_user_answer_of_release_steps_lets_ndf_ci_merge_merge(monkeypatch) -> None:
    """要求仕様の再現手順 3・4（条件 5・8）: `release-steps present` → `answer --by user` の後に、`ndf ci merge` が承認待ち（10）で
    止まらずにマージする。"""
    hub = _issue_4795_hub(monkeypatch)
    assert _answer(hub, "approved", _material()).merge_approval == "written"
    assert ci_cli.main(APPROVED) == 0
    assert hub.merged == [7]


def test_4795_a_release_trail_alone_is_not_counted_by_ndf_ci_merge(monkeypatch) -> None:
    """条件 9・I5: リリースの承認の証跡（`ndf:release-approval`）だけの PR は、`ndf ci merge` が承認と数えない。"""
    hub = _issue_4795_hub(monkeypatch)
    _answer(hub, "approved", _material(), copy=False)
    assert ci_cli.main(APPROVED) == GATE_EXIT
    assert hub.merged == []


def test_4795_a_copy_of_an_answer_to_an_older_presentation_is_not_counted(monkeypatch) -> None:
    """I1: 提示し直すと、前の提示への回答から作った写しを数えない。"""
    hub = _issue_4795_hub(monkeypatch)
    _answer(hub, "approved", _material())
    from ndf.domains.release import trail

    assert trail.present(hub, 7, _material("足した判断の材料\n"), _issue_4795_strategy()).asked
    assert ci_cli.main(APPROVED) == GATE_EXIT
    assert hub.merged == []


def test_4795_a_presentation_by_another_trusted_account_voids_the_copy(monkeypatch) -> None:
    """I1: 書き込み権限を持つ別のアカウントが同じ HEAD へ新しい資料で提示し直しても、前の提示への承認の写しを数えない
    （最新の提示は `approval_decide.judge` と同じく、信用する書き手の提示から決める）。"""
    hub = _issue_4795_hub(monkeypatch)
    _answer(hub, "approved", _material())
    from ndf.domains.release import trail

    hub.account_id = 2
    assert trail.present(hub, 7, _material("足した判断の材料\n"), _issue_4795_strategy()).asked
    hub.account_id = 1
    assert ci_cli.main(APPROVED) == GATE_EXIT
    assert hub.merged == []


def test_4795_a_later_rejection_revokes_the_copied_approval(monkeypatch) -> None:
    """I1: 承認の後の却下は、写しにも SSOT にも書かれ、先の承認の写しを数えない。SSOT の却下だけでも取り消す。"""
    for copy in (True, False):
        hub = _issue_4795_hub(monkeypatch)
        _answer(hub, "approved", _material())
        _answer(hub, "rejected", _material(), copy=copy)
        assert ci_cli.main(APPROVED) == GATE_EXIT
        assert hub.merged == []


def test_4795_a_copy_written_by_another_account_is_not_counted(monkeypatch) -> None:
    """I1: 写しと元の回答を token と別のアカウントが書いていれば数えない。"""
    hub = _issue_4795_hub(monkeypatch)
    _answer(hub, "approved", _material())
    hub.account_id = 2
    assert ci_cli.main(APPROVED) == GATE_EXIT
    assert hub.merged == []


def test_4795_a_design_gate_answer_by_human_lets_ndf_ci_merge_merge(monkeypatch, tmp_path) -> None:
    """決定 4 の 1 つ目の場合: 工程の承認ゲート（設計 PR）の `--by human` の回答が書く証跡を、起票の設定でも `ndf ci merge` が数える。

    今のコードで通る。設計 PR が止まった原因は工程の承認ゲートの書き込みの規則ではなく、会話だけで回答して工程の承認ゲートを
    通らなかった場合（決定 4 の 2 つ目の場合）にある、という Task 13 の前提の確かめである。"""
    from ndf.core import merge_approval
    from ndf.progress import gate
    from ndf.progress.gate import answering

    hub = _issue_4795_hub(monkeypatch)
    seen = gate.Target(merge_hub.HEAD, None, merge_hub.REPO, 7, "main", True)
    q = gate.Question("q1", "m1", "design", "gate", "design", ("approved", "changes"), pr=7, target=seen)
    a = gate.Answer(q.id, "approved", "設計を承認", "human", "k-design", seen=seen)
    answering._post_trail(q, a, seen, merge_approval.USER_BY, gate.github_post(tmp_path, hub=lambda: hub))  # type: ignore[arg-type,return-value]
    assert ci_cli.main(APPROVED) == 0
    assert hub.merged == [7]
