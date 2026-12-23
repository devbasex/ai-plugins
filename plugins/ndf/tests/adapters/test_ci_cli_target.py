"""`ndf ci merge` のマージの対象の決め方（`--pr`・`--branch`・`--base`）。マージ先・head・リポジトリの違う PR はマージしない。"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from ndf import ci_cli
from ndf.adapters import github
from ndf.contracts import causes

import merge_hub
import strategy_fixture

BASE = "sprint/x"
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


# --- 本番のブランチ宛ての PR のマージの進め方（`merge.method`）を GitHub の規則と照らす（#4795。承認の記録は求めない。#5775） ---

# 本番の設定のリリースの値（tag: null・github_release: false・cd: null・自動の届け先 2 行）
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

QUEUE_RULES = [{"type": "merge_queue", "parameters": {"merge_method": "MERGE", "grouping_strategy": "ALLGREEN"}}]


def _section(deliveries: str = "auto", method: str = "merge-queue", commit: str = "merge") -> dict:
    """`ndf ci merge` でマージする本番の設定（`main`）。`deliveries` は `auto` か `manual`（届け先が手動だけ）。"""
    got = strategy_fixture.section("web-trunk")
    rows = (
        [dict(r, kind="manual") for r in ISSUE_4795_RELEASE["deliveries"]] if deliveries == "manual" else ISSUE_4795_RELEASE["deliveries"]
    )
    got["release"] = {**got["release"], **ISSUE_4795_RELEASE, "deliveries": rows}
    got["merge"] = {**got["merge"], "method": method, "commit": commit}
    return got


def _method_hub(monkeypatch: pytest.MonkeyPatch, section: dict, **hub_args: object) -> merge_hub.ReleaseHub:
    """`section` を `main` に持ち、`main` 宛ての PR #7 を持つ偽の GitHub を `ndf ci merge` に使わせる。"""
    hub = merge_hub.ReleaseHub(pulls_of={7: merge_hub.pull()}, files={"main": (merge_hub.project_text(section), "c1")})
    hub.rules_of = {"main": QUEUE_RULES} if section["merge"]["method"] == "merge-queue" else {}
    for key, value in hub_args.items():
        setattr(hub, key, value)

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


def _merge_cmd(method: str = "merge") -> list[str]:
    return ["merge", "--pr", "7", "--method", method]


def _cause(capsys, last_result) -> str:
    found = last_result(capsys.readouterr().out)
    return found["cause"]["kind"] if found["status"] == "stopped" else found["status"]


def test_4795_direct_merges_with_the_declared_method(monkeypatch) -> None:
    hub = _method_hub(monkeypatch, _section(method="direct"))
    assert ci_cli.main(_merge_cmd()) == 0
    assert hub.merged == [7] and hub.methods == ["merge"]


def test_7021_trunk_direct_merges_a_stale_head_when_the_ruleset_does_not_ask_for_the_latest(monkeypatch) -> None:
    """必須のチェックだけを求める（最新の `main` を含むことは求めない）ruleset の `main` へ、`main` の HEAD を含まない PR を入れる。"""
    section = _section(method="direct")
    hub = _method_hub(monkeypatch, section, contains=False)
    hub.rules_of = {"main": [{"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": False}}]}
    assert section["release_strategy"] == "trunk"
    assert ci_cli.main(_merge_cmd()) == 0
    assert hub.merged == [7] and hub.refs == []


def test_4795_a_queue_with_another_method_is_refused_before_enqueueing(monkeypatch) -> None:
    """`merge-queue` でキューの方式が `merge.commit` と違えば、投入の前に止まる。"""
    hub = _method_hub(monkeypatch, _section())
    hub.rules_of = {"main": [{"type": "merge_queue", "parameters": {"merge_method": "SQUASH"}}]}
    assert ci_cli.main(_merge_cmd()) == causes.exit_code("refused")
    assert hub.merged == [] and "merge" not in hub.calls


@pytest.mark.parametrize(
    ("method", "rules", "contains", "word"),
    [
        ("merge-queue", [], True, "merge queue が無い"),
        ("direct", QUEUE_RULES, True, "merge queue がある"),
        ("strict", [{"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": True}}], False, "含まない"),
    ],
)
def test_4795_a_method_github_does_not_enforce_is_refused_without_sending(
    monkeypatch, capsys, last_result, method, rules, contains, word
) -> None:
    """キューが無い merge-queue・キューがある direct・本番の HEAD を含まない strict は、マージの要求を送らずに `refused` で止まる。"""
    hub = _method_hub(monkeypatch, _section(method=method), contains=contains)
    hub.rules_of = {"main": rules}
    assert ci_cli.main(_merge_cmd()) == causes.exit_code("refused")
    assert word in last_result(capsys.readouterr().out)["cause"]["detail"]
    assert hub.merged == [] and "merge" not in hub.calls and hub.refs == []


@pytest.mark.parametrize(("classic", "code"), [({"requiresStrictStatusChecks": True}, 0), (None, causes.exit_code("refused"))])
def test_4795_strict_up_to_date_by_classic_protection_merges(monkeypatch, classic, code) -> None:
    """`strict` の最新化を従来の保護だけで求め、ほかの規則を ruleset に置いた設定はマージへ進む。どちらも求めなければ止まる。"""
    hub = _method_hub(monkeypatch, _section(method="strict"), classic=classic)
    hub.rules_of = {"main": [{"type": "pull_request", "parameters": {}}]}
    assert ci_cli.main(_merge_cmd()) == code
    assert (hub.merged == [7]) is (code == 0)


def test_4795_strict_without_rules_fast_forwards_only_a_head_that_contains_the_tip(monkeypatch) -> None:
    """規則が 1 つも無い `strict` は、head が本番の HEAD を含むときだけ、確かめた HEAD からの早送りで入れる（通常のマージを送らない）。"""
    hub = _method_hub(monkeypatch, _section(method="strict", commit="rebase"), contains=False)
    assert ci_cli.main(_merge_cmd("rebase")) == causes.exit_code("refused")
    assert hub.refs == [] and "merge" not in hub.calls
    hub.contains = True
    assert ci_cli.main(_merge_cmd("rebase")) == 0
    assert hub.refs == [("main", hub.tip, merge_hub.HEAD)] and "merge" not in hub.calls


def test_4795_a_fast_forward_is_refused_when_the_tip_moved(monkeypatch, capsys, last_result) -> None:
    """確かめた後、早送りの前に本番のブランチが進むと、参照の更新が拒まれてマージされない。"""
    hub = _method_hub(monkeypatch, _section(method="strict", commit="rebase"), ref_moved=True)
    assert ci_cli.main(_merge_cmd("rebase")) == causes.exit_code("refused")
    assert hub.refs == [] and "進んだ" in last_result(capsys.readouterr().out)["cause"]["detail"]


def test_4795_a_fast_forward_refuses_an_undecided_premerge_risk(monkeypatch, capsys, last_result) -> None:
    """早送りも `GitHub.merge` と同じ先の確認を通る: 本文に決めていない「マージの前に決める」行が残れば、参照を動かさない。"""
    hub = _method_hub(monkeypatch, _section(method="strict", commit="rebase"))
    hub.pulls_of[7] = hub.pulls_of[7]._replace(body="- [ ] 残リスク: 検証が止まっている。マージの前に決める\n")
    assert ci_cli.main(_merge_cmd("rebase")) == causes.exit_code("refused")
    assert hub.refs == [] and "マージの前に決める" in last_result(capsys.readouterr().out)["cause"]["detail"]


def test_4795_a_fast_forward_refuses_a_pull_head_other_than_the_worktree_head(monkeypatch, capsys, last_result) -> None:
    """`--branch` の早送りは、作業場所の HEAD と PR の HEAD が違えば参照を動かさない。"""
    hub = _method_hub(monkeypatch, _section(method="strict", commit="rebase", deliveries="manual"))
    hub.pulls_of[7] = hub.pulls_of[7]._replace(head_sha="e" * 40)
    assert ci_cli.main(["merge", "--branch", "sprint/x", "--method", "rebase"]) == causes.exit_code("refused")
    assert hub.refs == [] and "e" * 12 in last_result(capsys.readouterr().out)["cause"]["detail"]


def test_5133_a_mistyped_method_stops_before_the_fast_forward(monkeypatch, capsys, last_result) -> None:
    """規則の無い `strict` の早送りでも、対応しない方式名は参照を動かさずに `invalid` で止める（r4-4）。"""
    hub = _method_hub(monkeypatch, _section(method="strict", commit="rebase", deliveries="manual"))
    assert ci_cli.main(["merge", "--branch", "sprint/x", "--method", "rebaes"]) == causes.exit_code("invalid")
    assert hub.refs == [] and "rebaes" in last_result(capsys.readouterr().out)["cause"]["detail"]


@pytest.mark.parametrize("moved_at", [1, 2])
def test_4795_a_pull_that_moves_while_reading_the_pair_stops_like_a_moved_target(monkeypatch, capsys, last_result, moved_at) -> None:
    """設定と PR を読む間（初めの読み取り・早送りの直前の読み直し）に PR の HEAD が動けば、`unknown` でなく `refused` で止まる。"""
    hub = _method_hub(monkeypatch, _section(method="strict", commit="rebase", deliveries="manual"))
    calls = {"n": 0}
    real = hub.branch_file_with

    def reread(*a: object, **k: object):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == moved_at:
            hub.pulls_of[7] = hub.pulls_of[7]._replace(head_sha="e" * 40)
        return real(*a, **k)  # type: ignore[arg-type]

    hub.branch_file_with = reread  # type: ignore[method-assign]
    assert ci_cli.main(_merge_cmd("rebase")) == causes.exit_code("refused")
    assert hub.refs == [] and _cause(capsys, last_result) == "refused"
