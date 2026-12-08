"""`ndf ci merge` のマージの対象の決め方（`--pr`・`--branch`・`--base`）。マージ先・head・リポジトリの違う PR はマージしない。"""

from __future__ import annotations

import json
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


@pytest.mark.parametrize("required", [[], ["pytest"]], ids=["no_required", "required"])
def test_4795_the_next_of_answer_merges_as_it_is_printed(monkeypatch, capsys, last_result, tmp_path, required) -> None:
    """条件 5: `release-steps present` → `answer --by user` が返した `next` を、引数を足さずに打つと `main` へ入る。承認の後に
    マージ先の設定が変わっていれば、同じコマンドは `approval_stale` で止まる。"""
    from ndf.domains.release import cli as release_cli

    section = strategy_fixture.section("web-trunk")
    section["release"] = {**section["release"], **ISSUE_4795_RELEASE}
    section["merge"] = {**section["merge"], "method": "strict", "commit": "squash"}
    text = json.dumps({"version": 1, "branch_strategy": section, "ci": {"required_checks": required}})
    hub = _issue_4795_hub(monkeypatch)
    hub.files = {"main": (text, "c1")}
    monkeypatch.setattr(release_cli, "_hub", lambda *_a, **_k: hub)
    monkeypatch.setattr(release_cli, "_strategy", lambda _args: Strategy(section))
    path = tmp_path / "material.md"
    path.write_text(_material(), encoding="utf-8")

    def steps(*argv: str) -> dict:
        release_cli.main(list(argv))
        return last_result(capsys.readouterr().out)

    shown = steps("present", "--pr", "7", "--material", str(path))
    argv = steps(*shown["routes"]["approved"]["argv"][2:], "--by", "user")["next"]["argv"][2:]
    hub.files = {"main": (text, "c2")}
    assert ci_cli.main(list(argv)) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "approval_stale" and hub.refs == []
    hub.files = {"main": (text, "c1")}
    assert ci_cli.main(list(argv)) == 0, capsys.readouterr().out
    assert [r[0] for r in hub.refs] == ["main"]
    assert hub.checked == ([merge_hub.HEAD, merge_hub.HEAD] if required else [])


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


# --- #4795 の Task 7: 提示に結び付いたマージの照らし合わせと、マージの進め方（条件 5・7） ---------------------------------

# キューの検査の定義を固定した SHA と、照らせる構成の規則の一覧（グループの方式 ALLGREEN・発行元を固定した必須のチェック・
# `workflows` の規則）。キューの検査の定義は配るバージョンのテンプレートと同じ本文
FLOW_SHA = "9" * 40
QUEUE_RULES = [
    {"type": "merge_queue", "parameters": {"merge_method": "MERGE", "grouping_strategy": "ALLGREEN"}},
    {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": [{"context": "ndf-release-config", "integration_id": 15368}]},
    },
    {
        "type": "workflows",
        "parameters": {"workflows": [{"path": ".github/workflows/ndf-release-queue-check.yml", "repository_id": 99, "sha": FLOW_SHA}]},
    },
]


def _queue_time(monkeypatch: pytest.MonkeyPatch, hub: merge_hub.MergeHub) -> None:
    """`ci_queue` の時計を偽の壁時計にし、眠るたびに時計を進めて `hub.on_sleep` を打つ（本物の時間を待たない）。"""
    from ndf import ci_queue

    def sleep(seconds: float) -> None:
        hub.now += seconds
        if hub.on_sleep is not None:
            hub.on_sleep(hub)

    monkeypatch.setattr(ci_queue, "clock", lambda: hub.now)
    monkeypatch.setattr(ci_queue, "sleep", sleep)
    monkeypatch.setattr(ci_queue, "actions_status", lambda _url: hub.actions_status())


def _section(deliveries: str = "auto", method: str = "merge-queue", commit: str = "merge") -> dict:
    """会話のセッションが `ndf ci merge` でマージする本番の設定（`main`）。`deliveries` は `auto` か `manual`（届け先が手動だけ）。"""
    # trunk の設定は direct を受けない（スキーマの R2）ので、direct は本番が main の web-develop で組む
    got = strategy_fixture.section("web-develop" if method == "direct" else "web-trunk")
    rows = (
        [dict(r, kind="manual") for r in ISSUE_4795_RELEASE["deliveries"]] if deliveries == "manual" else ISSUE_4795_RELEASE["deliveries"]
    )
    got["release"] = {**got["release"], **ISSUE_4795_RELEASE, "deliveries": rows}
    got["merge"] = {**got["merge"], "method": method, "commit": commit}
    return got


def _bound_hub(monkeypatch: pytest.MonkeyPatch, section: dict, queued: bool = False, **hub_args: object) -> merge_hub.ReleaseHub:
    hub = _issue_4795_hub(monkeypatch)
    hub.pulls_of = {7: merge_hub.pull(queued=queued)}
    hub.files = {"main": (merge_hub.project_text(section), "c1")}
    hub.rules_of = {"main": QUEUE_RULES} if section["merge"]["method"] == "merge-queue" else {}
    hub.workflow_files = {FLOW_SHA: _template()}
    # キューは最初の待ちの間に PR をマージする（ほかの振る舞いはテストが `on_sleep` を替えて作る）
    hub.on_sleep = lambda h: h.land_queue(7) if h.pulls_of[7].queued else None
    if queued:
        hub.entries[7] = merge_hub.iso(hub.now)
    _queue_time(monkeypatch, hub)
    for key, value in hub_args.items():
        setattr(hub, key, value)
    return hub


def _template() -> str:
    from ndf import identity
    from ndf.core import merge_method

    return (identity.ROOT / merge_method.QUEUE_TEMPLATE).read_text(encoding="utf-8")


def _bound(hub: merge_hub.MergeHub, section: dict, value: str = "approved", reask: bool = False) -> list[str]:
    """`release-steps present` → `answer --by user` を打ち、`present`・`answer` が返すマージのコマンドの照らし合わせの引数を返す。"""
    from ndf.domains.release import trail

    material = _material()
    got = trail.present(hub, 7, material, Strategy(section), reask=reask)
    shown = trail.Shown(merge_hub.HEAD, trail.material_digest(material), got.presentation, got.after)
    done = trail.answer(hub, 7, value, "user", shown, Strategy(section))
    return ["--approved-config", "c1", "--presentation", str(got.presentation), "--approval", str(done.origin)]


def _merge_cmd(*bound: str, method: str = "merge") -> list[str]:
    return [*APPROVED, "--method", method, *bound]


def _cause(capsys, last_result) -> str:
    found = last_result(capsys.readouterr().out)
    return found["cause"]["kind"] if found["status"] == "stopped" else found["status"]


def test_4795_a_bound_command_merges_with_the_declared_method(monkeypatch, capsys, last_result) -> None:
    """条件 5（マージの方式）: 返されたコマンドは `--method` の方式（`merge.commit`）でマージする。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    assert ci_cli.main(_merge_cmd(*_bound(hub, section))) == 0
    assert hub.merged == [7] and hub.methods == ["merge"]


def test_4795_a_queue_with_another_method_is_refused_before_enqueueing(monkeypatch, capsys, last_result) -> None:
    """条件 5（マージの方式）: `merge-queue` でキューの方式が `merge.commit` と違えば、投入の前に止まる。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    hub.rules_of = {"main": [{"type": "merge_queue", "parameters": {"merge_method": "SQUASH"}}]}
    assert ci_cli.main(_merge_cmd(*_bound(hub, section))) == causes.exit_code("refused")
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
    """条件 5（マージの進め方と GitHub の食い違い）: キューが無い merge-queue・キューがある direct・本番の HEAD を含まない strict は、
    工程の `ndf ci merge`（提示に結び付かない）でもマージの要求を送らずに `refused` で止まる。"""
    section = _section(method=method)
    hub = _bound_hub(monkeypatch, section, contains=contains)
    _bound(hub, section)
    hub.rules_of = {"main": rules}
    assert ci_cli.main(_merge_cmd()) == causes.exit_code("refused")
    assert word in last_result(capsys.readouterr().out)["cause"]["detail"]
    assert hub.merged == [] and "merge" not in hub.calls and hub.refs == []


def test_4795_a_method_refusal_comes_before_the_merge_request(monkeypatch, capsys, last_result) -> None:
    """承認がそろった後でも、進め方が GitHub と食い違えば送らずに止まり、理由に食い違いを書く。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    hub.rules_of = {"main": []}
    assert ci_cli.main(_merge_cmd(*bound)) == causes.exit_code("refused")
    found = last_result(capsys.readouterr().out)
    assert "merge queue が無い" in found["cause"]["detail"] and "merge" not in hub.calls


def test_4795_the_required_checks_are_awaited_before_merging(monkeypatch, capsys, last_result) -> None:
    """条件 5（必須のチェック）: `--required` を渡すと、承認した HEAD のチェックが通るまでマージしない。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, conclusions={merge_hub.HEAD: "failure"})
    bound = _bound(hub, section)
    assert ci_cli.main([*_merge_cmd(*bound), "--required", "pytest", "--budget", "60"]) != 0
    assert hub.merged == [] and hub.checked == [merge_hub.HEAD]
    hub.conclusions = {}
    assert ci_cli.main([*_merge_cmd(*bound), "--required", "pytest", "--budget", "60"]) == 0
    assert hub.merged == [7]


@pytest.mark.parametrize("queued", [False, True])
def test_4795_an_old_command_after_a_rejection_does_not_merge(monkeypatch, capsys, last_result, queued) -> None:
    """承認を却下へ変えた後の古いコマンド: 届け先が手動だけの設定（承認が要らない判定）でも、承認の後に却下を記録すると、
    承認の時点のコマンドは `approval_stale` で止まり、PR がキューにあれば外す。"""
    section = _section(deliveries="manual")
    hub = _bound_hub(monkeypatch, section, queued=queued)
    old = _bound(hub, section)
    if queued:
        _bind_entry(hub, old)  # NDF がこの承認で入れた項目（結び付けの無い項目は外さない）
    _bound(hub, section, "rejected", reask=True)
    assert ci_cli.main(_merge_cmd(*old)) == causes.exit_code("approval_stale")
    assert hub.merged == [] and "merge" not in hub.calls and hub.dequeued == ([7] if queued else [])
    assert "今の有効な回答ではない" in last_result(capsys.readouterr().out)["cause"]["detail"]


def test_4795_an_old_command_without_a_rejection_merges(monkeypatch) -> None:
    """却下を挟まなければ、同じコマンドでマージへ進む（届け先が手動だけでも `--approval` を照らしてから）。"""
    section = _section(deliveries="manual")
    hub = _bound_hub(monkeypatch, section)
    assert ci_cli.main(_merge_cmd(*_bound(hub, section))) == 0
    assert hub.merged == [7]


@pytest.mark.parametrize("queued", [False, True])
def test_4795_a_change_to_no_approval_after_presenting_is_stale_at_first(monkeypatch, capsys, last_result, queued) -> None:
    """承認が要らない判定への変化: 提示の後にマージ先の届け先を自動から手動だけへ変えると、同じ HEAD・マージ先のまま返された
    コマンドが初めの判定で `approval_stale` で止まり、PR がキューにあれば止まる前に外す。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=queued)
    bound = _bound(hub, section)
    if queued:
        _bind_entry(hub, bound)
    hub.files = {"main": (merge_hub.project_text(_section(deliveries="manual")), "c2")}
    assert ci_cli.main(_merge_cmd(*bound)) == causes.exit_code("approval_stale")
    assert hub.merged == [] and "merge" not in hub.calls and hub.dequeued == ([7] if queued else [])
    assert "資料と質問を作り直して" in last_result(capsys.readouterr().out)["cause"]["detail"]


def test_4795_a_change_to_no_approval_right_before_sending_is_stale(monkeypatch, capsys, last_result) -> None:
    """承認が要らない判定への変化: 設定の変更をマージの直前の確かめ（`_Rejudge`）の時点に入れても止まる。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    hub.files_at_merge = {"main": (merge_hub.project_text(_section(deliveries="manual")), "c2")}
    assert ci_cli.main(_merge_cmd(*bound)) == causes.exit_code("approval_stale")
    assert hub.merged == []


def test_4795_a_rejection_recorded_while_waiting_for_ci_stops_right_before_sending(monkeypatch, capsys, last_result) -> None:
    """設定と HEAD を変えずに、CI の待機中（直前の確かめの前）に却下を記録すると、マージを送らずに `approval_stale` で止まる。"""
    section = _section(deliveries="manual")
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    hub.before_verify = lambda h: _bound(h, section, "rejected", reask=True)
    assert ci_cli.main(_merge_cmd(*bound)) == causes.exit_code("approval_stale")
    assert hub.merged == []


def test_4795_a_bound_command_needs_all_three_values(monkeypatch, capsys, last_result) -> None:
    hub = _bound_hub(monkeypatch, _section())
    assert ci_cli.main([*_merge_cmd(), "--presentation", "1"]) == causes.exit_code("invalid")
    assert ci_cli.main([*_merge_cmd(), "--presentation", "1", "--approval", "2"]) == causes.exit_code("invalid")
    assert hub.merged == []


@pytest.mark.parametrize("method", ["direct", "strict"])
def test_4795_a_bound_command_refuses_a_method_that_cannot_hold_the_approved_base(monkeypatch, capsys, last_result, method) -> None:
    """`--approved-config` を受けたら、確定の時点で承認した条件を守れない `direct` と規則がある `strict` を送らずに止める。"""
    section = _section(method=method)
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    hub.rules_of = {"main": [{"type": "required_status_checks", "parameters": {"strict_required_status_checks_policy": True}}]}
    assert ci_cli.main(_merge_cmd(*bound)) == causes.exit_code("refused")
    assert "approval.via: review" in last_result(capsys.readouterr().out)["cause"]["detail"]
    assert hub.merged == [] and "merge" not in hub.calls


@pytest.mark.xfail(strict=True, reason="#4990: 承認に結び付いた direct は今は refused で止まる（Task 7 で外す）")
def test_4990_a_bound_direct_with_classic_protection_merges_with_the_declared_method(monkeypatch) -> None:
    """#4990 の再現: 従来のブランチ保護がある `direct` の本番宛ての PR は、会話で承認した後の `ndf ci merge`
    （承認の値つき）で、設定の `merge.commit` の方式でマージされ、終了コード 0 になる。"""
    section = _section(method="direct", commit="squash")
    hub = _bound_hub(monkeypatch, section, classic={"requiresStatusChecks": True, "requiresStrictStatusChecks": False})
    bound = _bound(hub, section)
    assert ci_cli.main(_merge_cmd(*bound, method="squash")) == 0
    assert hub.merged == [7] and hub.methods == ["squash"]


def test_4795_direct_without_a_bound_command_keeps_merging(monkeypatch) -> None:
    """`--approved-config` を受けない `ndf ci merge` の `direct` は、これまでどおりマージする。"""
    section = _section(method="direct")
    hub = _bound_hub(monkeypatch, section)
    _bound(hub, section)
    assert ci_cli.main(_merge_cmd()) == 0
    assert hub.merged == [7]


def test_4795_strict_up_to_date_by_classic_protection_merges(monkeypatch) -> None:
    """`strict` の最新化の合成: 最新化を従来の保護だけで求め、ほかの規則を ruleset に置いた設定は、工程の `ndf ci merge` で
    マージへ進む。規則があり、どちらも求めない設定では `refused` で止まる。"""
    section = _section(method="strict")
    hub = _bound_hub(monkeypatch, section, classic={"requiresStrictStatusChecks": True})
    _bound(hub, section)
    hub.rules_of = {"main": [{"type": "pull_request", "parameters": {}}]}
    assert ci_cli.main(_merge_cmd()) == 0
    assert hub.merged == [7]
    hub = _bound_hub(monkeypatch, section)
    _bound(hub, section)
    hub.rules_of = {"main": [{"type": "pull_request", "parameters": {}}]}
    assert ci_cli.main(_merge_cmd()) == causes.exit_code("refused")
    assert hub.merged == []


@pytest.mark.parametrize("bound", [False, True])
def test_4795_strict_without_rules_fast_forwards_only_a_head_that_contains_the_tip(monkeypatch, bound) -> None:
    """規則が 1 つも無い `strict` は、head が本番の HEAD を含むときだけ、確かめた HEAD からの早送りで入れる（通常のマージを送らない）。"""
    section = _section(method="strict", commit="rebase")
    hub = _bound_hub(monkeypatch, section, contains=False)
    args = _bound(hub, section)
    assert ci_cli.main(_merge_cmd(*(args if bound else []), method="rebase")) == causes.exit_code("refused")
    assert hub.refs == [] and "merge" not in hub.calls
    hub.contains = True
    assert ci_cli.main(_merge_cmd(*(args if bound else []), method="rebase")) == 0
    assert hub.refs == [("main", hub.tip, merge_hub.HEAD)] and "merge" not in hub.calls


def test_4795_a_fast_forward_is_refused_when_the_tip_moved(monkeypatch, capsys, last_result) -> None:
    """確かめた後、早送りの前に本番のブランチが進むと、参照の更新が拒まれてマージされない。"""
    section = _section(method="strict", commit="rebase")
    hub = _bound_hub(monkeypatch, section, ref_moved=True)
    args = _bound(hub, section)
    assert ci_cli.main(_merge_cmd(*args, method="rebase")) == causes.exit_code("refused")
    assert hub.refs == [] and "進んだ" in last_result(capsys.readouterr().out)["cause"]["detail"]


def test_4795_a_fast_forward_rechecks_the_answer_right_before_moving_the_ref(monkeypatch) -> None:
    """早送りでも、直前に設定を読み直して回答を照らす。直前の却下では参照を動かさない。"""
    section = _section(method="strict", commit="rebase", deliveries="manual")
    hub = _bound_hub(monkeypatch, section)
    args = _bound(hub, section)
    calls = {"n": 0}
    real = hub.branch_file_with

    def reread(*a: object, **k: object):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 2:
            _bound(hub, section, "rejected", reask=True)
        return real(*a, **k)  # type: ignore[arg-type]

    hub.branch_file_with = reread  # type: ignore[method-assign]
    assert ci_cli.main(_merge_cmd(*args, method="rebase")) == causes.exit_code("approval_stale")
    assert hub.refs == []


def test_4795_a_fast_forward_refuses_an_undecided_premerge_risk(monkeypatch, capsys, last_result) -> None:
    """早送りも `GitHub.merge` と同じ先の確認を通る: 本文に決めていない「マージの前に決める」行が残れば、参照を動かさない。"""
    section = _section(method="strict", commit="rebase")
    hub = _bound_hub(monkeypatch, section)
    args = _bound(hub, section)
    hub.pulls_of[7] = hub.pulls_of[7]._replace(body="- [ ] 残リスク: 検証が止まっている。マージの前に決める\n")
    assert ci_cli.main(_merge_cmd(*args, method="rebase")) == causes.exit_code("refused")
    assert hub.refs == [] and "マージの前に決める" in last_result(capsys.readouterr().out)["cause"]["detail"]


def test_4795_a_fast_forward_refuses_a_pull_head_other_than_the_worktree_head(monkeypatch, capsys, last_result) -> None:
    """`--branch` の早送りは、作業場所の HEAD と PR の HEAD が違えば参照を動かさない。"""
    section = _section(method="strict", commit="rebase", deliveries="manual")
    hub = _bound_hub(monkeypatch, section)
    hub.pulls_of[7] = hub.pulls_of[7]._replace(head_sha="e" * 40)
    assert ci_cli.main(["merge", "--branch", "sprint/x", "--method", "rebase"]) == causes.exit_code("refused")
    assert hub.refs == [] and "e" * 12 in last_result(capsys.readouterr().out)["cause"]["detail"]


def test_5133_a_mistyped_method_stops_before_the_fast_forward(monkeypatch, capsys, last_result) -> None:
    """`--require-method` の無い規則の無い `strict` の早送りでも、対応しない方式名は参照を動かさずに `invalid` で止める（r4-4）。"""
    section = _section(method="strict", commit="rebase", deliveries="manual")
    hub = _bound_hub(monkeypatch, section)
    assert ci_cli.main(["merge", "--branch", "sprint/x", "--method", "rebaes"]) == causes.exit_code("invalid")
    assert hub.refs == [] and "rebaes" in last_result(capsys.readouterr().out)["cause"]["detail"]


@pytest.mark.parametrize(
    ("moved_at", "approved", "kind"), [(1, True, "approval_stale"), (2, True, "approval_stale"), (1, False, "refused")]
)
def test_4795_a_pull_that_moves_while_reading_the_pair_stops_like_a_moved_target(
    monkeypatch, capsys, last_result, moved_at, approved, kind
) -> None:
    """設定と PR を読む間（初めの読み取り・早送りの直前の読み直し）に PR の HEAD が動けば、`unknown` でなく、直前の確かめで
    動いたときと同じく、承認の対象を持つ呼び出しは `approval_stale`、ほかは `refused` で止まる。"""
    section = _section(method="strict", commit="rebase", deliveries="manual")
    hub = _bound_hub(monkeypatch, section)
    args = _bound(hub, section)
    calls = {"n": 0}
    real = hub.branch_file_with

    def reread(*a: object, **k: object):  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == moved_at:
            hub.pulls_of[7] = hub.pulls_of[7]._replace(head_sha="e" * 40)
        return real(*a, **k)  # type: ignore[arg-type]

    hub.branch_file_with = reread  # type: ignore[method-assign]
    cmd = _merge_cmd(*args, method="rebase") if approved else ["merge", "--pr", "7", "--method", "merge"]
    assert ci_cli.main(cmd) == causes.exit_code(kind)
    assert hub.refs == [] and _cause(capsys, last_result) == kind


# --- merge queue のテストのヘルパー（テストは test_ci_cli_target_queue_wait.py と test_ci_cli_queue_*.py） ---


def _run(argv: list[str], capsys, last_result) -> dict:  # type: ignore[no-untyped-def]
    """`ndf ci` を打ち、結果 JSON に `kind`（止まったら停止理由の種類、ほかは状態）を足して返す（終了コードは種類を見分けない）。"""
    code = ci_cli.main(argv)
    found = last_result(capsys.readouterr().out)
    found["kind"] = found["cause"]["kind"] if found["status"] == "stopped" else found["status"]
    assert code == (0 if found["status"] == "ok" else causes.exit_code(found["kind"]))
    return found


def _marks(hub: merge_hub.MergeHub, mark: str) -> list[str]:
    return [c.body for c in hub.comments_of.get(7, []) if mark in c.body]


def trail_publisher(hub: merge_hub.MergeHub):  # type: ignore[no-untyped-def]
    from ndf.adapters.publish import Publisher

    return Publisher(hub)  # type: ignore[arg-type]


def _queued_and_bound(monkeypatch: pytest.MonkeyPatch) -> tuple[merge_hub.MergeHub, list[str]]:
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    bound = _bound(hub, section)
    _bind_entry(hub, bound)
    return hub, bound


def _bind_entry(hub: merge_hub.MergeHub, bound: list[str]) -> None:
    """今のキューの項目を、`_bound` が返した承認に結び付ける（NDF がその承認で入れた項目にする）。"""
    from ndf.core import merge_approval

    trail_publisher(hub).comment(7, merge_approval.render_entry(int(bound[-1]), int(bound[3]), "c1", hub.entries[7]))
