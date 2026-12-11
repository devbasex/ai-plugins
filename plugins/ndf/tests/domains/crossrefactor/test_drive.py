"""cross-refactoring の drive（提案 → 計画 → 項目 → 最終ゲート）を、担当と GitHub・CI の代わりで通す。

- #622: 課題が触らない関数への提案を項目にしない
- #750: 読み取りの工程の担当は読み取り用ディレクトリで動き、コードを書く工程の結果ファイルは作業ディレクトリの中に置く
- #2057: 完了した回を返すとき、持たない引数（`--reopen`）を案内しない
- #3313: テストを足す担当が結果を出さずに終わっても止まらず、起点まで取り消して項目を見送る
- #620: 足したテストが全体の実行に収集されなければ項目を戻す。直す前のコードで通らなければ項目を戻す（起点で元から落ちていたファイルは除く）
- #2680: 衝突している PR は CI を待たずに止まる
- #3038: 最終ゲートの直しが対象範囲の外を変えたらマージせずに止まる
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from ndf.adapters import git, training
from ndf.core.converge import participants, worktree
from ndf.domains.crossrefactor import allocation, cli, drive, final_gate, store, target

from ._drive_world import (
    BRANCH,
    TESTS,
    FakeAgents,
    FakeHub,
    Watched,
    World,
    base_acts,
    commit_at,
    commit_in,
    fake_ci,
    make_world,
    ports,
    sh,
)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return make_world(tmp_path, monkeypatch)


def _acts(**over):
    acts = base_acts()
    acts.update(over)
    return acts


def _state(world: World) -> dict:
    return store.load(store.path_of(world.root()))


def test_items_follow_the_touched_function_and_results_stay_inside_each_workdir(world, monkeypatch, capsys) -> None:
    fake = FakeAgents(_acts())
    ci = fake_ci(Watched(None))
    got = drive.drive(world.config(), ports(fake, FakeHub("clean"), ci=ci))
    assert got.kind == "ok", got.detail
    state = _state(world)
    assert [(i["symbol"], i["status"]) for i in state["items"]] == [("area", "adopted")]
    assert [s["symbol"] for s in state["skipped"]] == ["untouched"]
    root = world.root()
    for agent, phase, cwd, submit in fake.seen:
        if phase in ("propose", "plan"):
            assert cwd == root / "read" / agent
        else:
            assert cwd == root / "work"
    # 読み取りの担当は標準出力で返し、コードを書く担当は作業ディレクトリの中へ書く。どちらも起動の側が logs へ回収する
    assert (root / "logs" / "codex-propose-pr7-result.json").is_file()
    assert (root / "logs" / "claude-add-tests-I-001-result.json").is_file()
    pushed = sh(world.origin, "rev-parse", f"refs/heads/{BRANCH}")
    assert ci.waited == [pushed] and "product = w * h" in sh(world.origin, "show", f"{pushed}:src/geo.py")
    assert not (root / "work").exists()
    # 同じ引数で打ち直すと、担当を起動せずに前回の結果を返す。持たない引数を案内しない
    again = drive.drive(world.config(), ports(FakeAgents(_acts(propose=None)), FakeHub("clean"), ci=ci))
    assert again.as_json() == got.as_json()
    assert "--reopen" not in capsys.readouterr().err


def test_add_tests_without_a_result_skips_the_item_instead_of_stopping(world, monkeypatch) -> None:
    def silent(spec, submit):
        commit_at({"tests/test_half.py": "x = 1\n"}, "途中")(spec, submit)
        return None

    ci = fake_ci(Watched(None))
    got = drive.drive(world.config(), ports(FakeAgents(_acts(**{"add-tests": silent})), FakeHub("clean"), ci=ci))
    assert got.kind == "ok", got.detail
    item = _state(world)["items"][0]
    assert item["status"] == "deferred" and item["reason"].startswith("add-tests")
    assert "tests/test_half.py" not in sh(world.origin, "ls-tree", "-r", "--name-only", f"refs/heads/{BRANCH}")
    assert _state(world)["phases"]["add-tests"]["base_sha"] == item["start"]


def test_added_test_not_collected_by_the_whole_run_reverts_the_item(world, monkeypatch) -> None:
    decl = {
        "test": {
            "suites": [
                {"name": "pytest", "command": "pytest", "collect_command": "printf 'tests/test_geo.py::test_area\\n'", "paths": ["."]}
            ]
        }
    }
    adds = commit_at({**TESTS, "tests/geo_helpers.py": "def test_x():\n    pass\n"}, "テストを足す", {"tests": ["tests/geo_helpers.py"]})

    def with_decl(spec, submit):
        (spec.cwd / ".ndf").mkdir(exist_ok=True)
        (spec.cwd / ".ndf" / "project.json").write_text(json.dumps(decl), encoding="utf-8")
        return adds(spec, submit)

    ci = fake_ci(Watched(None))
    got = drive.drive(world.config(), ports(FakeAgents(_acts(**{"add-tests": with_decl})), FakeHub("clean"), ci=ci))
    assert got.kind == "ok", got.detail
    item = _state(world)["items"][0]
    assert item["status"] == "reverted" and "tests/geo_helpers.py" in item["reason"]


def test_added_test_that_fails_on_the_code_before_the_change_reverts_the_item(world, monkeypatch) -> None:
    # 足したテストが直す前のコードで通らなければ、今の振る舞いを固定していないので実装へ進まない
    decl = {
        "test": {
            "suites": [
                {
                    "name": "pytest",
                    "command": "pytest",
                    "scope_command": "false {paths}",
                    "collect_command": "printf 'tests/test_geo.py::test_area\\n'",
                    "paths": ["."],
                }
            ]
        }
    }
    adds = commit_at(TESTS, "テストを足す", {"tests": ["tests/test_geo.py"]})

    def with_decl(spec, submit):
        (spec.cwd / ".ndf").mkdir(exist_ok=True)
        (spec.cwd / ".ndf" / "project.json").write_text(json.dumps(decl), encoding="utf-8")
        return adds(spec, submit)

    fake = FakeAgents(_acts(**{"add-tests": with_decl}))
    got = drive.drive(world.config(), ports(fake, FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert got.kind == "ok", got.detail
    item = _state(world)["items"][0]
    assert item["status"] == "reverted" and "直す前のコードで通らない" in item["reason"]
    assert "implement" not in [phase for _, phase, _, _ in fake.seen]


def test_test_file_already_failing_at_the_item_start_does_not_revert_the_added_tests(world, monkeypatch) -> None:
    # キーはファイル単位なので、元から落ちるテストのファイルへ足しても、起点で落ちていたキーは項目の失敗に数えない
    decl = {
        "test": {
            "suites": [
                {
                    "name": "pytest",
                    "command": "true",
                    "scope_command": "false {paths}",
                    "collect_command": "printf 'tests/test_geo.py::test_area\\n'",
                    "paths": ["."],
                }
            ]
        }
    }
    commit_in(
        world.main,
        {".ndf/project.json": json.dumps(decl), "tests/test_geo.py": "def test_broken():\n    assert False\n"},
        "元から落ちるテスト",
    )
    sh(world.main, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    sh(world.main, "fetch", "-q", "origin")
    fake = FakeAgents(_acts())
    got = drive.drive(world.config(), ports(fake, FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert got.kind == "ok", got.detail
    item = _state(world)["items"][0]
    assert "直す前のコードで通らない" not in item["reason"]
    assert "implement" in [phase for _, phase, _, _ in fake.seen]


def test_conflicting_pull_request_stops_without_waiting_for_ci(world, monkeypatch) -> None:
    ci = fake_ci(Watched(None))
    got = drive.drive(world.config(), ports(FakeAgents(_acts()), FakeHub("unknown", "dirty"), ci=ci))
    assert got.kind == "base_conflict"
    assert ci.waited == []


@pytest.mark.parametrize(("port_field", "module_function"), [("wait", "wait_ci"), ("failed_tests", "_failed_tests")])
def test_default_ci_port_is_the_final_gate_functions(port_field, module_function) -> None:
    # 接続を渡さないとき、最終ゲートは今までどおり final_gate の待ちと落ちたテストの取得を使う
    assert getattr(final_gate.CiPort(), port_field) is getattr(final_gate, module_function)


def test_final_fix_outside_the_plan_scope_is_not_taken(world, monkeypatch) -> None:
    ci = fake_ci(Watched("test_failed", ("pytest",)), Watched(None))
    outside = commit_at({"docs/a.md": "# 直した\n"}, "範囲の外を直す")
    got = drive.drive(world.config(), ports(FakeAgents(_acts(**{"final-fix": outside})), FakeHub("clean"), ci=ci))
    assert got.kind == "refused"
    final = _state(world)["final"]
    assert final["outside_failures"]["outside_files"] == ["docs/a.md"]
    assert final["outside_failures"]["failed_tests"] == ["tests/test_geo.py::test_area"]
    work = world.root() / "work"
    assert sh(work, "show", "HEAD:docs/a.md") == "# a"


def test_final_fix_without_a_result_is_undone_and_not_pushed_on_resume(world, monkeypatch) -> None:
    # 結果を出さずに終わった最後の修正のコミットを残すと、再開の送信が検査せずに PR へ送る
    ci = fake_ci(Watched("test_failed", ("pytest",)))

    def outside_without_result(spec, submit):
        commit_at({"docs/a.md": "# 直した\n"}, "範囲の外を直す")(spec, submit)
        return None

    got = drive.drive(world.config(), ports(FakeAgents(_acts(**{"final-fix": outside_without_result})), FakeHub("clean"), ci=ci))
    assert got.kind == "work_stopped"
    work = world.root() / "work"
    assert sh(work, "rev-parse", "HEAD") == _state(world)["final"]["head"]
    assert sh(work, "show", "HEAD:docs/a.md") == "# a"


def test_args_without_candidates_keep_the_order_recorded_by_earlier_runs(world) -> None:
    # 完了の記録と未完了の状態はこの並びで比べる。並びが変わると、前のバージョンで終えた実行を再利用できない
    cfg = world.config(symbols=("src/geo.py:area",), participants=("codex",), budget_minutes=30)
    assert cfg.args() == [
        "origin/main", "src", "--required", "pytest", "--ci-test", "pytest", "--symbols", "src/geo.py:area",
        "--participants", "codex", "--max-fix", "2", "--budget-minutes", "30",
    ]  # fmt: skip


FIRST = "- #12: `invoke.py` の補いの並び\n"
SECOND = "- #12: `command.py` の作成の関数\n"


def _run_args(world: World, candidates: Path) -> drive.RunConfig:
    argv = ["run", "--pr", "7", "--branch", "feat/x", "--base", "origin/main", "--scope", "src", "--required", "pytest"]
    return cli.run_config(cli._parser().parse_args([*argv, "--candidates", str(candidates), "--work", str(world.main)]))


def test_candidate_files_with_the_same_content_in_different_places_give_the_same_args(world, tmp_path) -> None:
    # 候補のファイルはプランごとの状態ディレクトリに書かれるので、パスでなく中身で比べる
    one, two = tmp_path / "a" / "refactor-candidates.md", tmp_path / "b" / "refactor-candidates.md"
    for each in (one, two):
        each.parent.mkdir()
        each.write_text(FIRST, encoding="utf-8")
    first, second = _run_args(world, one), _run_args(world, two)
    assert first.candidates == FIRST
    assert first.args() == second.args()
    digest = hashlib.sha256(FIRST.encode("utf-8")).hexdigest()
    assert first.args() == [*world.config(tests=()).args(), "--candidates-sha256", digest]


def _propose_prompts(fake: FakeAgents) -> list[str]:
    return [prompt for phase, prompt in fake.prompts if phase == "propose"]


def test_changed_candidates_on_a_finished_run_propose_again_with_the_new_candidates(world) -> None:
    ci = fake_ci(Watched(None))
    got = drive.drive(world.config(candidates=FIRST), ports(FakeAgents(_acts()), FakeHub("clean"), ci=ci))
    assert got.kind == "ok", got.detail
    # 打ち直しの先は問わない。提案が打ち直され、新しい候補が載ることだけを見る
    again = FakeAgents(_acts(propose=lambda spec, submit: {"proposals": []}))
    drive.drive(world.config(candidates=SECOND), ports(again, FakeHub("clean"), ci=ci))
    prompts = _propose_prompts(again)
    assert prompts and all(SECOND in p and FIRST not in p for p in prompts)


def _stopped_after_items(world: World) -> None:
    """候補 FIRST で項目まで進め、最終ゲートの CI で止める。"""
    stopped = drive.drive(world.config(candidates=FIRST), ports(FakeAgents(_acts()), FakeHub("clean"), ci=fake_ci(Watched("ci_failed"))))
    assert stopped.kind == "ci_failed" and _state(world)["items"]


def test_changed_candidates_on_a_stopped_run_with_items_stop_as_invalid(world) -> None:
    _stopped_after_items(world)
    again = FakeAgents(_acts())
    got = drive.drive(world.config(candidates=SECOND), ports(again, FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert got.kind == "invalid"
    assert again.seen == []


def test_same_candidates_on_a_stopped_run_continue_from_the_recorded_items(world) -> None:
    _stopped_after_items(world)
    again = FakeAgents(_acts())
    got = drive.drive(world.config(candidates=FIRST), ports(again, FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert got.kind == "ok", got.detail
    assert "propose" not in [phase for _, phase, _, _ in again.seen]


# --- 最終ゲートで止まった実行の再開（#5335） ---


def _rejected_push(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """PR のブランチへの push だけを拒まれた結果に差し替える。返した差し替えを `undo` すると原因が直る。"""
    patch = pytest.MonkeyPatch()
    held = git.Git.attempt

    def rejected(self: git.Git, *args: str) -> git.Completed:
        if args and args[0] == "push":
            return git.Completed(1, "", "rejected")
        return held(self, *args)

    patch.setattr(git.Git, "attempt", rejected)
    return patch


def _stop_at_final_gate(world: World, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    """項目を採った後、最終ゲートが `kind` で止まった実行を作る。止まる原因は戻るときに直っている。"""
    hub = FakeHub("dirty") if kind == "base_conflict" else FakeHub("clean")
    patch = _rejected_push(monkeypatch) if kind == "push_rejected" else None
    ci = fake_ci(Watched("ci_failed" if kind == "ci_failed" else None))
    try:
        got = drive.drive(world.config(), ports(FakeAgents(_acts()), hub, ci=ci))
    finally:
        if patch is not None:
            patch.undo()
    assert got.kind == kind, got.detail
    assert [i["status"] for i in _state(world)["items"]] == ["adopted"]


def _runs_only_the_final_gate(world: World) -> None:
    """実行し直すと、提案と実装の担当を起動せずに最終ゲートを回し直して完了する。"""
    again, ci = FakeAgents(_acts()), fake_ci(Watched(None))
    got = drive.drive(world.config(), ports(again, FakeHub("clean"), ci=ci))
    assert got.kind == "ok", got.detail
    assert again.seen == []
    assert len(ci.waited) == 1
    assert _state(world)["final"]["status"] == "passed"


@pytest.mark.parametrize("kind", ["base_conflict", "push_rejected", "ci_failed"])
def test_a_stopped_final_gate_records_the_reason_and_runs_again_on_resume(world, monkeypatch, kind) -> None:
    _stop_at_final_gate(world, monkeypatch, kind)
    assert _state(world)["final"]["status"] == kind
    _runs_only_the_final_gate(world)


def _rewrite_state(world: World, **over) -> None:
    path = store.path_of(world.root())
    store.save(path, {**store.load(path), **over})


def test_an_empty_final_record_left_by_an_earlier_version_runs_the_final_gate_again(world, monkeypatch) -> None:
    _stop_at_final_gate(world, monkeypatch, "ci_failed")
    _rewrite_state(world, final={})
    _runs_only_the_final_gate(world)


def _refuse_launch(monkeypatch: pytest.MonkeyPatch, *runtimes: str) -> None:
    monkeypatch.setattr(training, "ensure", lambda runtime, env=None, now=None, read=None: "起動できない" if runtime in runtimes else None)


def test_a_resume_at_the_final_gate_does_not_need_the_proposers(world, monkeypatch) -> None:
    _stop_at_final_gate(world, monkeypatch, "base_conflict")
    _refuse_launch(monkeypatch, "codex", "kiro", "agy")
    _runs_only_the_final_gate(world)


def test_a_passed_final_record_is_not_run_again_even_without_the_fixer(world, monkeypatch) -> None:
    # 最終ゲートを通った記録を保存した後、完了の記録の前に止まる
    def interrupted(*args) -> None:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(allocation, "record_run", interrupted)
        with pytest.raises(KeyboardInterrupt):
            drive.drive(world.config(), ports(FakeAgents(_acts()), FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert _state(world)["final"]["status"] == "passed" and "done" not in _state(world)
    _refuse_launch(monkeypatch, participants.FIXER)
    again, ci = FakeAgents(_acts()), fake_ci(Watched(None))
    got = drive.drive(world.config(), ports(again, FakeHub("clean"), ci=ci))
    assert got.kind == "ok", got.detail
    assert again.seen == [] and ci.waited == []


def test_a_resume_that_needs_a_fix_without_the_fixer_stops_before_touching_the_work_tree(world, monkeypatch) -> None:
    _stop_at_final_gate(world, monkeypatch, "ci_failed")
    _refuse_launch(monkeypatch, participants.FIXER)
    edited = world.root() / "work" / "docs" / "a.md"
    ci = fake_ci(Watched("test_failed", ("pytest",)))
    wait = ci.wait

    def edits_while_waiting(hub, sha, cfg):
        edited.write_text("# 手で直している\n", encoding="utf-8")
        return wait(hub, sha, cfg)

    ci.wait = edits_while_waiting  # type: ignore[method-assign]
    ci.failed_tests = lambda *a: pytest.fail("落ちたテストを取得した")  # type: ignore[method-assign]
    again = FakeAgents(_acts())
    got = drive.drive(world.config(), ports(again, FakeHub("clean"), ci=ci))
    assert got.kind == "precondition" and "起動できない" in got.detail
    final = _state(world)["final"]
    assert (final["status"], final["rounds"], final["head"]) == ("precondition", 0, ci.waited[0])
    assert again.seen == []
    assert edited.read_text(encoding="utf-8") == "# 手で直している\n"


# --- 再開の判定は `--base` を同じベースブランチかで比べる（#4634） ---


def _stop_with(world: World, **over) -> None:
    """`over` の引数で項目まで進め、最終ゲートの CI で止める。"""
    got = drive.drive(world.config(**over), ports(FakeAgents(_acts()), FakeHub("clean"), ci=fake_ci(Watched("ci_failed"))))
    assert got.kind == "ci_failed", got.detail
    assert _state(world)["items"]


def _remote_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """打った `git fetch`・`git ls-remote` を順に積む。"""
    seen: list[str] = []
    held = git.Git.attempt

    def counted(self: git.Git, *args: str) -> git.Completed:
        if args and args[0] in ("fetch", "ls-remote"):
            seen.append(args[0])
        return held(self, *args)

    monkeypatch.setattr(git.Git, "attempt", counted)
    return seen


def test_a_run_stopped_before_the_version_bump_with_a_local_base_name_continues(world, monkeypatch) -> None:
    # この変更の前の既定の起動は `--base main` を記録した。今回の `--base origin/main` は同じブランチを取得する
    _stop_with(world, base="main")
    # 確かめの取得の結果を実行に使い、取得し直さない
    monkeypatch.setattr(target, "fetch_both", lambda *a: pytest.fail("取得し直した"))
    again, hub = FakeAgents(_acts()), FakeHub("clean")
    got = drive.drive(world.config(base="origin/main"), ports(again, hub, ci=fake_ci(Watched(None))))
    assert got.kind == "ok", got.detail
    assert again.seen == [] and hub.reads > 0


def test_a_run_stopped_before_the_version_bump_with_a_wider_scope_stops_as_invalid(world) -> None:
    _stop_with(world, base="main", scope=("src", "docs"))
    got = drive.drive(world.config(base="origin/main"), ports(FakeAgents(_acts()), FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert got.kind == "invalid"
    assert str(store.path_of(world.root())) in got.detail


def test_a_file_added_to_the_sprint_after_the_stop_still_stops_as_invalid(world) -> None:
    # 受け入れ条件 6: 範囲のファイルの並びが変われば、これまでと同じく続けない
    _stop_with(world)
    again = FakeAgents(_acts())
    got = drive.drive(world.config(scope=("src", "docs")), ports(again, FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert got.kind == "invalid"
    assert str(store.path_of(world.root())) in got.detail
    assert again.seen == []


def test_a_resume_with_a_different_scope_stops_before_fetching(world, monkeypatch) -> None:
    _stop_with(world, base="main", scope=("src", "docs"))
    calls = _remote_calls(monkeypatch)
    hub = FakeHub("clean")
    got = drive.drive(world.config(base="origin/main"), ports(FakeAgents(_acts()), hub, ci=fake_ci(Watched(None))))
    assert got.kind == "invalid"
    assert calls == [] and hub.reads == 0


def test_reusing_a_finished_run_with_a_full_sha_base_fetches_only_the_pull_request_head(world, monkeypatch) -> None:
    ci = fake_ci(Watched(None))
    first = drive.drive(world.config(base=world.base), ports(FakeAgents(_acts()), FakeHub("clean"), ci=ci))
    assert first.kind == "ok", first.detail
    calls = _remote_calls(monkeypatch)
    hub = FakeHub("clean")
    again = drive.drive(world.config(base=world.base), ports(FakeAgents(_acts(propose=None)), hub, ci=ci))
    assert again.as_json() == first.as_json()
    assert calls == ["fetch"] and hub.reads == 0


def _tag(world: World, name: str, message: str) -> None:
    """ベースのコミットの子を作業場所を変えずに作り、タグ `name` を付ける（メッセージが違えば別のコミット）。"""
    commit = sh(world.main, "commit-tree", f"{world.base}^{{tree}}", "-p", world.base, "-m", message)
    sh(world.main, "tag", name, commit)


def test_switching_between_spellings_of_a_name_that_is_not_a_branch_stops_as_invalid(world, monkeypatch) -> None:
    # `v1` と `origin/v1` はどちらもタグで別のコミットを指す。表記の規則だけで同じとみなすと、違う起点で続いてしまう
    _tag(world, "v1", "1")
    _tag(world, "origin/v1", "2")
    _stop_with(world, base="v1")
    calls = _remote_calls(monkeypatch)
    hub = FakeHub("clean")
    got = drive.drive(world.config(base="origin/v1"), ports(FakeAgents(_acts()), hub, ci=fake_ci(Watched(None))))
    assert got.kind == "invalid"
    assert calls == ["fetch", "ls-remote"] and hub.reads == 0


def test_a_branch_left_only_as_a_tracking_ref_is_not_taken_as_the_same_base(world, monkeypatch) -> None:
    sh(world.origin, "branch", "v1", "main")
    sh(world.main, "fetch", "-q", "origin")
    _stop_with(world, base="origin/v1")
    # リモートのブランチを消しても、手元の追跡参照は残る。タグ v1 は別のコミットを指す
    sh(world.origin, "branch", "-D", "v1")
    _tag(world, "v1", "1")
    assert sh(world.main, "rev-parse", "refs/remotes/origin/v1")
    calls = _remote_calls(monkeypatch)
    hub = FakeHub("clean")
    got = drive.drive(world.config(base="v1"), ports(FakeAgents(_acts()), hub, ci=fake_ci(Watched(None))))
    assert got.kind == "invalid"
    assert calls == ["fetch", "ls-remote"] and hub.reads == 0


def test_a_branch_check_that_cannot_reach_the_remote_stops_without_changing_the_state(world, monkeypatch) -> None:
    _stop_with(world, base="main")
    before = store.path_of(world.root()).read_text(encoding="utf-8")
    held = git.Git.attempt

    def offline(self: git.Git, *args: str) -> git.Completed:
        if args and args[0] in ("fetch", "ls-remote"):
            return git.Completed(128, "", "could not resolve host")
        return held(self, *args)

    monkeypatch.setattr(git.Git, "attempt", offline)
    with pytest.raises(git.GitError):
        drive.drive(world.config(base="origin/main"), ports(FakeAgents(_acts()), FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert store.path_of(world.root()).read_text(encoding="utf-8") == before


@pytest.mark.parametrize(
    ("recorded", "current", "expected"),
    [
        ("origin/main", "origin/main", drive.ArgsMatch.SAME),
        ("main", "origin/main", drive.ArgsMatch.BASE_SPELLING),
        ("origin/main", "main", drive.ArgsMatch.BASE_SPELLING),
        ("origin/main", "origin/origin/main", drive.ArgsMatch.DIFFERENT),
        ("origin/origin/main", "origin/main", drive.ArgsMatch.DIFFERENT),
        ("origin/main", "upstream/main", drive.ArgsMatch.DIFFERENT),
        ("a" * 40, "origin/" + "a" * 40, drive.ArgsMatch.DIFFERENT),
        ("origin/", "", drive.ArgsMatch.DIFFERENT),
    ],
)
def test_compare_args_takes_only_the_two_spellings_of_one_branch_as_the_same_base(recorded, current, expected) -> None:
    assert drive._compare_args([recorded, "src"], [current, "src"], "origin") is expected


def test_compare_args_with_a_different_scope_is_different_even_for_the_same_branch() -> None:
    assert drive._compare_args(["main", "src"], ["origin/main", "src", "docs"], "origin") is drive.ArgsMatch.DIFFERENT
    assert drive._compare_args(["main", "src"], ["origin/main", "docs"], "origin") is drive.ArgsMatch.DIFFERENT


def test_base_branch_removes_the_remote_name_only_once() -> None:
    assert [worktree.base_branch(b, "origin") for b in ("origin/main", "main", "origin/origin/main")] == ["main", "main", "origin/main"]


def test_a_run_without_conflict_or_failure_finishes_ok_and_keeps_its_items_on_the_required_checks_route(world) -> None:
    got = drive.drive(world.config(), ports(FakeAgents(_acts()), FakeHub("clean"), ci=fake_ci(Watched(None))))
    assert got.kind == "ok", got.detail
    assert [i["status"] for i in got.items if i["kind"] == "item"] == ["adopted"]
    assert [i["status"] for i in got.items if i["kind"] == "final"] == ["passed"]


def test_a_run_without_conflict_or_failure_finishes_ok_and_keeps_its_items_on_the_local_route(world, tmp_path) -> None:
    from .test_drive_local import PROJECT, SuiteRuns, _local, _ports

    commit_in(world.main, {".ndf/project.json": json.dumps(PROJECT), "check.sh": "true\n"}, "テストの設定")
    sh(world.main, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    got = drive.drive(_local(world, tmp_path), _ports(FakeAgents(_acts()), SuiteRuns()))
    assert got.kind == "ok", got.detail
    assert [i["status"] for i in got.items if i["kind"] == "item"] == ["adopted"]
    assert [i["status"] for i in got.items if i["kind"] == "final"] == ["passed"]
