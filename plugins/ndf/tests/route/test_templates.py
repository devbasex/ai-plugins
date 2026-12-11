"""テンプレートの読み込み・選び方・差し込みの埋め方と、テンプレートの検査。"""

from __future__ import annotations

import json
import os
import shlex
import subprocess

import pytest

from ndf.adapters.git import Git
from ndf.contracts.exit_codes import OK
from ndf.core import route
from ndf.core.route import launch_scripts
from ndf.core.plan import assemble_decide, model
from ndf.progress import command, definition, units_invoke

from ._flow import fake_bin, git, plan_of, run_step, step_of, stopped, values, walk


def test_all_templates_render_into_valid_plans():
    found = route.templates()
    assert route.template_errors(found.values()) == []
    for t in found.values():
        model.parse(route.render(t, values(t.purpose)))


def test_choose_unknown_purpose_is_refused():
    with pytest.raises(route.RouteError, match="テンプレートが無い"):
        route.choose("no_such_purpose")


def test_missing_value_and_unknown_name_and_shape_are_refused():
    t = route.choose("immediate_fix")
    given = values("immediate_fix")
    del given["branch"]
    with pytest.raises(route.RouteError, match="値が無い: branch"):
        route.render(t, given)
    with pytest.raises(route.RouteError, match="無い差し込み: worker"):
        route.render(t, values("immediate_fix", worker=["w"]))
    with pytest.raises(route.RouteError, match="並びで渡す"):
        route.render(t, values("immediate_fix", required="test"))


def test_defaults_fill_omitted_values():
    t = route.choose("immediate_fix")
    given = values("immediate_fix")
    for name in ("ci_budget", "tests"):
        del given[name]
    plan = route.render(t, given)
    ci = next(s for s in plan["steps"] if s["id"] == "ci")
    assert ci["run"][ci["run"].index("--budget") + 1] == "3600"
    assert not any(a.startswith("--test=") for a in ci["run"])


def test_merge_method_has_no_fixed_default():
    """merge_method を省いて決められなければ、squash へ倒さずに無い差し込みとして止まる。"""
    t = route.choose("immediate_fix")
    given = values("immediate_fix")
    del given["merge_method"]
    with pytest.raises(route.RouteError, match="差し込みの値が無い: merge_method"):
        route.render(t, given)


def test_base_has_no_fixed_default():
    """base を省いて決められなければ、特定のブランチへ倒さずに無い差し込みとして止まる。"""
    t = route.choose("immediate_fix")
    given = values("immediate_fix")
    del given["base"]
    with pytest.raises(route.RouteError, match="差し込みの値が無い: base"):
        route.render(t, given)


def _repo(tmp_path, ndf_settings=None):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    if ndf_settings is not None:
        (tmp_path / ".ndf").mkdir()
        (tmp_path / ".ndf" / "worktree.json").write_text(json.dumps(ndf_settings), encoding="utf-8")
    return tmp_path


def test_omitted_remote_reads_the_ndf_settings_then_the_default(tmp_path):
    """remote を省けば設定の remote、無ければスキーマの既定（#3617 の受け入れ条件 8・9）。"""
    t = route.choose("immediate_fix")
    plain = _repo(tmp_path / "plain")
    given = {"repo": str(plain), "worktree": str(plain), "branch": "fix/x", "base": "main"}
    assert route.derived(t, given, plain)["remote"] == "origin"
    fork = _repo(tmp_path / "fork", {"version": 1, "remote": "upstream"})
    plan = route.render(t, {**values("immediate_fix"), **route.derived(t, {**given, "repo": str(fork)}, fork)})
    push = next(s for s in plan["steps"] if s["id"] == "push")
    assert push["run"][:4] == ["git", "push", "--", "upstream"]


def test_broken_remote_ndf_settings_is_refused(tmp_path):
    t = route.choose("immediate_fix")
    repo = _repo(tmp_path, {"version": 1, "remote": "-x"})
    with pytest.raises(route.RouteError, match="remote"):
        route.derived(t, {"repo": str(repo), "worktree": str(repo), "branch": "fix/x", "base": "main"}, repo)


def test_list_values_expand_per_element_and_vanish_when_empty():
    plan = plan_of("immediate_fix", required=["test", "lint"], tests=[])
    ci = next(s for s in plan["steps"] if s["id"] == "ci")
    assert "--required=test" in ci["run"] and "--required=lint" in ci["run"]
    assert not any(a.startswith("--test=") for a in ci["run"])
    # 実行のときの差し込みは埋めずに残す
    assert "{state_dir}/ci.json" in ci["run"]


def test_whole_element_list_is_spliced():
    plan = plan_of("implement", worker=["claude", "-p", "--agent", "worker"])
    work = next(s for s in plan["steps"] if s["id"] == "work")
    assert work["run"] == ["claude", "-p", "--agent", "worker", "impl"]


def test_null_override_removes_shared_key():
    plan = plan_of("immediate_fix")
    push = next(s for s in plan["steps"] if s["id"] == "push")
    assert "on_fail" not in push


def test_list_inside_plain_text_is_refused():
    t = route.Template("x", "x_purpose", "見本", ("required",), {"name": "{{required}}", "steps": [{"id": "a", "run": ["true"]}]})
    with pytest.raises(route.RouteError, match="引数の並びの中にだけ"):
        route.render(t, {"required": ["a"]})


def test_template_errors_find_duplicated_purpose_and_unused_or_undeclared_names():
    plan = {"name": "p-{{branch}}", "steps": [{"id": "a", "run": ["echo", "{{title}}"]}]}
    a = route.Template("a", "same", "見本", ("branch", "title"), plan)
    b = route.Template("b", "same", "見本", ("branch", "title", "base"), plan)
    c = route.Template("c", "other", "見本", ("branch",), plan)
    errs = route.template_errors([a, b, c])
    assert "リクエストの種類が重なる: same" in errs
    assert "テンプレート b が使わない差し込みを params に持つ: base" in errs
    assert "テンプレート c が params に無い差し込みを使う: title" in errs


def test_unknown_shared_step_is_refused():
    t = route.Template("x", "x_purpose", "見本", (), {"name": "x", "steps": [{"use": "no-such"}]})
    with pytest.raises(route.RouteError, match="共有のステップに no-such が無い"):
        route.expanded(t)


# 現状固定（I-008）: worker を起動するステップの展開結果（差し込みは埋めない）。
@pytest.mark.parametrize(
    ("template", "step", "expected"),
    [
        ("impl", "fix", {"id": "fix", "run": ["{{worker}}", "fix"], "next": "test"}),
        ("check", "fix", {"id": "fix", "run": ["{{worker}}", "fix"], "next": "test-all"}),
        ("design", "design", {"id": "design", "run": ["{{worker}}", "design"]}),
        ("close", "spec", {"id": "spec", "run": ["{{worker}}", "plan-to-spec"]}),
        ("impl", "work", {"id": "work", "run": ["{{worker}}", "impl"]}),
    ],
)
def test_worker_steps_expand_to_fixed_shape(template, step, expected):
    found = [s for s in route.expanded(route.templates()[template])["steps"] if s["id"] == step]
    assert found == [expected]


def test_omitted_remote_in_a_linked_worktree_reads_the_main_ndf_settings(tmp_path):
    """linked worktree から打っても、メインディレクトリの設定の remote を使う（作業場所の古い設定を読まない）。"""
    t = route.choose("immediate_fix")
    main = _repo(tmp_path / "main", {"version": 1, "remote": "origin"})
    commit = ["git", "-C", str(main), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "a"]
    subprocess.run(commit, check=True)
    linked = tmp_path / "linked"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "--detach", str(linked)], check=True)
    (linked / ".ndf").mkdir(exist_ok=True)
    (linked / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "remote": "origin"}), encoding="utf-8")
    (main / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "remote": "upstream"}), encoding="utf-8")
    given = {"worktree": str(linked), "branch": "fix/x", "base": "main"}
    assert route.derived(t, given, linked)["remote"] == "upstream"


def test_omitted_worktree_of_a_linked_worktree_is_under_the_main_directory(tmp_path):
    """linked worktree を `repo` にしても、開発の worktree はメインディレクトリの `.worktrees/<ブランチ>`。"""
    t = route.choose("immediate_fix")
    main = _repo(tmp_path / "main")
    commit = ["git", "-C", str(main), "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "a"]
    subprocess.run(commit, check=True)
    linked = tmp_path / "linked"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", "--detach", str(linked)], check=True)
    got = route.derived_locally(t, {"repo": str(linked), "branch": "fix/x", "base": "main"}, linked)
    assert got["worktree"] == str(main.resolve() / ".worktrees" / "fix/x")
    assert got["base"] == "main"


def test_omitted_worktree_outside_a_repository_is_refused(tmp_path):
    t = route.choose("immediate_fix")
    with pytest.raises(route.RouteError):
        route.derived_locally(t, {"repo": str(tmp_path), "remote": "origin", "branch": "fix/x", "base": "main"}, tmp_path)


# --- 実装のテンプレートの単位の PR のレビュー（#3879 構成要素 1） ---


def _impl_steps(**given) -> dict[str, dict]:
    return {s["id"]: s for s in plan_of("implement", **given)["steps"]}


def test_impl_reviews_the_unit_pr_between_pr_and_ci_and_checks_the_reviewed_head_after_ci():
    ids = [s["id"] for s in plan_of("implement")["steps"]]
    at = ids.index("pr")
    assert ids[at - 3 : at] == ["base-merge", "lint", "push"]
    assert ids[at : at + 11] == [
        "pr", "conflict-check", "ci-before-review", "base-fetch", "review", "lint-reviewed", "push-reviewed", "review-head", "ci",
        "head-reviewed", "resolved",
    ]  # fmt: skip
    steps = _impl_steps()
    assert steps["base-fetch"]["run"] == ["git", "fetch", "<remote>", "<base>"]
    assert steps["review"]["on_cause"] == {"incomplete": "mark-unresolved"}
    assert steps["review"]["run"][3:5] == ["{state_dir}/reviewed-head", "{state_dir}/unresolved"]
    assert steps["review-head"]["on_cause"] == {"unreviewed": "review"}
    assert steps["ci"]["next"] == "head-reviewed"
    assert steps["head-reviewed"]["on_cause"] == {"unreviewed": "review"}
    assert (steps["resolved"]["exit_cause"], steps["resolved"]["next"]) == ({"1": "incomplete"}, "end")
    assert steps["mark-unresolved"]["next"] == "lint-reviewed"
    # 差分のレビューのステップは持たず、掛け直し（延長ラウンド）は同じ review のステップで打つ（#4850 の決定 11）
    assert not {"review-delta", "mark-delta-unresolved"} & set(steps)


def test_impl_acceptance_defaults_to_the_issue():
    t = route.choose("implement")
    given = values("implement", issue="12")
    del given["acceptance"]
    plan = route.render(t, {**given, **route.launch_values(t, given)})
    step = next(s for s in plan["steps"] if s["id"] == "acceptance")
    assert step["run"] == ["ndf", "loop", "acceptance", "check", "--issue", "12", "--run", given["run"], "--mode", given["mode"]]


def test_refactor_launch_wraps_the_refactor_run_with_the_diff_start_and_the_pr_base():
    # #3908 の決定 7・#4716: 設定が無いときの {{refactor}}。触るファイルは打つ時点に読むので、包みの位置引数に起点（$0）
    # だけを渡し、$1 以降を ndf refactor run の argv にする。PR は ndf refactor run が --pr-base で選ぶ（台本の中で引かない）
    got = launch_scripts.refactor_launch(
        "sprint/s1", "refs/remotes/origin/develop", "origin/develop", "develop", ["--required", "test", "lint"]
    )
    assert got[:4] == ["bash", "-c", launch_scripts.REFACTOR_WITH_SCOPE, "refs/remotes/origin/develop"]
    assert got[4:] == [
        "ndf", "refactor", "run", "--branch", "sprint/s1", "--base", "origin/develop", "--pr-base", "develop", "--required", "test", "lint",
    ]  # fmt: skip
    assert "--pr" not in got
    assert "gh " not in launch_scripts.REFACTOR_WITH_SCOPE and "shift" not in launch_scripts.REFACTOR_WITH_SCOPE


def _run_refactor_wrap(tmp_path, *, changed: bool) -> list[str]:
    """偽のエントリポイントで `{{refactor}}` の包みを打ち、エントリポイントが受けた引数を返す。`changed` が偽なら差分を空にする。"""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    entry = bindir / "entry"
    entry.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGS_FILE"\n', encoding="utf-8")
    entry.chmod(0o755)
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, check=True, capture_output=True)

    git("init", "-q")
    git("commit", "-q", "--allow-empty", "-m", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    if changed:
        (repo / "a.py").write_text("x = 1\n", encoding="utf-8")
        git("add", "a.py")
        git("commit", "-q", "-m", "add")
        # 同じ名前のタグは別のコミット（HEAD）を指す。短い名前を git diff に渡すとタグが選ばれて差分が空になる（#4634）
        git("tag", "origin/main")
    start = command.base_ref(Git(repo), "main")
    argv = launch_scripts.refactor_launch("sprint/s1", start.ref, start.arg, "main", ["--required", "test"])
    argv[argv.index("ndf")] = str(entry)
    args = tmp_path / "args"
    env = {**os.environ, "ARGS_FILE": str(args)}
    subprocess.run(argv, cwd=repo, env=env, check=True, capture_output=True)
    return args.read_text(encoding="utf-8").splitlines()


def test_refactor_wrap_runs_the_refactor_with_the_files_of_the_diff(tmp_path):
    got = _run_refactor_wrap(tmp_path, changed=True)
    assert got[:3] == ["refactor", "run", "--branch"]
    assert got[got.index("--base") + 1] == "origin/main"
    assert got[got.index("--pr-base") + 1 :] == ["main", "--required", "test", "--scope", "./a.py"]


def test_refactor_wrap_stops_without_the_refactor_when_the_diff_is_empty(tmp_path):
    # ndf の実行ファイル（$1）を起点（$0）と取り違えずに、停止の結果を出す
    got = _run_refactor_wrap(tmp_path, changed=False)
    assert got[:6] == ["contracts", "emit", "--tool", "refactor", "--status", "stopped"]
    assert got[-1] == "差分が空"


def test_impl_acceptance_of_several_issues_repeats_the_issue_flag():
    # #3908 の決定 7: 課題をまとめた単位は、課題ごとの --issue で全部の課題の条件を検証する（代表の課題だけにしない）
    t = route.choose("implement")
    given = values("implement", issue="12")
    del given["acceptance"]
    got = route.launch_values(t, given, issues=["30", "12"])
    assert got["acceptance"] == ["--issue", "12", "--issue", "30", "--run", given["run"], "--mode", given["mode"]]
    route.check_acceptance(got)


def test_impl_acceptance_takes_the_list_as_given():
    acceptance = ["--issue", "1", "--criteria", "1:1", "--criteria", "1:2", "--criteria-digest", "1:3f9a0c1b7d2e", "--run", "5d1c9e0a44b7"]
    step = _impl_steps(acceptance=acceptance)["acceptance"]
    assert step["run"] == ["ndf", "loop", "acceptance", "check", *acceptance]


def test_document_reviews_use_the_plan_with_the_design_check():
    """#2912 決定 2: 設計レビューとドキュメントレビューは文書のレビューのプランを組み、コードレビューは検査の無いプランのまま。

    standard・legacy-refactor のドキュメントレビューは、設計 PR をレビューするプラン（#3702 の `design-pr-review`）を組む。"""
    found = route.templates()
    assert "document-review" in found
    model.parse(route.render(found["document-review"], values("document_review")))

    def plans(mode: str) -> dict[str, str]:
        return {
            st.subject: st.args.get("plan")
            for stage in definition.load_definition(mode).stages
            for st in stage.steps
            if st.kind == "review"
        }

    assert plans("documentation") == {"design": "document-review", "docs": "document-review", "code": "cross-review"}
    for mode in ("standard", "legacy-refactor"):
        assert plans(mode) == {"design": "document-review", "docs": "design-pr-review", "code": "cross-review"}
    assert not any("design-check" in str(s) for s in found["cross-review"].plan["steps"])
    docs = route.render(found["design-pr-review"], values("design_pr_review"))
    assert "design-check" in [s.id for s in model.parse(docs).steps]


def test_rendered_returns_the_same_plan_and_the_kinds_from_one_expansion():
    # #4513: 記録済みの値を使うプランかの判定に使う作業の名前は、組んだプランと同じ展開から取る
    for t in route.templates().values():
        for local_tests in (True, False):
            plan, kinds = route.rendered(t, values(t.purpose), local_tests=local_tests)
            assert plan == route.render(t, values(t.purpose), local_tests=local_tests)
            assert kinds == route.kinds_of(t, local_tests)


def test_rendered_refuses_the_same_way_as_render():
    t = route.choose("release")
    with pytest.raises(route.RouteError):
        route.rendered(t, {})


# --- PR の番号の保存とフォークの除外（#4369） ---

_PR_URL = "https://github.com/o/r/pull/12"
_PR_LIST = [{"number": 7, "body": "b", "isCrossRepository": True}, {"number": 12, "body": "b", "isCrossRepository": False}]


def _state(tmp_path, number: str | None = None):
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    if number is not None:
        (state / "pr-number").write_text(f"{number}\n", encoding="utf-8")
    return state


def _recording_gh(tmp_path, body: str):
    """受けた引数を `gh-args` に 1 行 1 引数で足してから `body` を実行する偽の gh。"""
    return fake_bin(tmp_path, "gh", f'printf "%s\\n" "$@" >> {shlex.quote(str(tmp_path / "gh-args"))}\n{body}')


def _listing_gh(tmp_path, prs):
    """`pr list` の `--jq` を本物の jq で `prs` に当てる偽の gh。"""
    return _recording_gh(
        tmp_path,
        f'p=; for a in "$@"; do [ "$p" = --jq ] && q=$a; p=$a; done; printf %s {shlex.quote(json.dumps(prs))} | jq -r "$q"',
    )


def _probe_of(step, tmp_path, bindir, state):
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}
    args = assemble_decide.fill(step.probe, {"state_dir": str(state)})
    return subprocess.run(args, cwd=tmp_path, env=env, capture_output=True, text=True, check=False, timeout=60)


def test_pr_step_saves_the_number_from_the_url_of_the_created_pr(tmp_path):
    # 共有の pr のステップを打つ（refs が空なら、要求仕様書から本文を作り直すコマンドを前に置かない。#4735）
    step = step_of(plan_of("implement", branch="u1", base="sprint/x", refs=[]), "pr")
    state = _state(tmp_path)
    gh = _recording_gh(tmp_path, f"echo {_PR_URL}")
    got = run_step(step, tmp_path, gh, {"state_dir": str(state)})
    assert (got["status"], got["prs"]) == ("ok", [12])
    assert (state / "pr-number").read_text(encoding="utf-8") == "12\n"
    # 作成の後にブランチ名で番号を引き直さない
    assert "view" not in (tmp_path / "gh-args").read_text(encoding="utf-8").split()


def test_pr_step_fails_without_a_number_at_the_end_of_the_url(tmp_path):
    step = step_of(plan_of("implement", refs=[]), "pr")
    state = _state(tmp_path)
    got = run_step(step, tmp_path, _recording_gh(tmp_path, "echo https://github.com/o/r/pull/new"), {"state_dir": str(state)})
    assert got["status"] == "stopped"
    assert not (state / "pr-number").exists()


def test_pr_probe_skips_fork_prs_and_saves_the_found_number(tmp_path):
    step = step_of(plan_of("implement", branch="u1", base="sprint/x"), "pr")
    state = _state(tmp_path)
    done = _probe_of(step, tmp_path, _listing_gh(tmp_path, _PR_LIST), state)
    assert done.returncode == 0 and json.loads(done.stdout)["items"] == [{"kind": "pr", "number": 12}]
    assert (state / "pr-number").read_text(encoding="utf-8") == "12\n"
    args = (tmp_path / "gh-args").read_text(encoding="utf-8").splitlines()
    assert args[args.index("--head") + 1] == "u1" and args[args.index("--base") + 1] == "sprint/x"


def test_pr_probe_does_not_take_a_pr_of_a_fork_alone(tmp_path):
    step = step_of(plan_of("implement"), "pr")
    state = _state(tmp_path)
    done = _probe_of(step, tmp_path, _listing_gh(tmp_path, _PR_LIST[:1]), state)
    assert (done.returncode, done.stdout) == (1, "")
    assert not (state / "pr-number").exists()


def test_pr_probe_does_not_read_a_failed_listing_as_no_pr(tmp_path):
    # 照会の失敗を「開いた PR が無い」（終了コード 1）にすると、プランの実行が PR を作りに進む
    step = step_of(plan_of("implement"), "pr")
    state = _state(tmp_path)
    done = _probe_of(step, tmp_path, _recording_gh(tmp_path, "exit 1"), state)
    assert (done.returncode, json.loads(done.stdout)["status"]) == (2, "stopped")
    assert not (state / "pr-number").exists()


def test_pull_request_template_probe_skips_fork_prs(tmp_path):
    step = step_of(plan_of("pull_request", refs=[]), "pr")
    done = _probe_of(step, tmp_path, _listing_gh(tmp_path, _PR_LIST), _state(tmp_path))
    assert done.returncode == 0 and json.loads(done.stdout)["outputs"] == {"pr": 12}
    alone = _probe_of(step, tmp_path, _listing_gh(tmp_path, _PR_LIST[:1]), _state(tmp_path))
    assert (alone.returncode, alone.stdout) == (1, "")


def test_impl_conflict_check_and_ci_use_the_saved_pr_number(tmp_path):
    plan = plan_of("implement", branch="u1", ci_budget="5", required=["test"], tests=[])
    state = _state(tmp_path, "12")
    fill = {"state_dir": str(state)}
    gh = _recording_gh(tmp_path, "echo CLEAN")
    assert run_step(step_of(plan, "conflict-check"), tmp_path, gh, fill)["status"] == "ok"
    assert (tmp_path / "gh-args").read_text(encoding="utf-8").splitlines()[:3] == ["pr", "view", "12"]
    dirty = fake_bin(tmp_path / "d", "gh", "echo DIRTY")
    assert run_step(step_of(plan, "conflict-check"), tmp_path, dirty, fill)["kind"] == "base_conflict"
    seen = tmp_path / "ndf-args"
    ndf = fake_bin(tmp_path / "n", "ndf", f'printf "%s\\n" "$@" > {shlex.quote(str(seen))}')
    assert run_step(step_of(plan, "ci"), tmp_path, ndf, fill)["status"] == "ok"
    assert seen.read_text(encoding="utf-8").splitlines()[:4] == ["ci", "watch", "--pr", "12"]


@pytest.mark.parametrize(("step_id", "code"), [("conflict-check", 2), ("ci", 1)])
@pytest.mark.parametrize("number", [None, ""])
def test_impl_conflict_check_and_ci_stop_without_a_pr_number(tmp_path, step_id, code, number):
    step = step_of(plan_of("implement"), step_id)
    state = _state(tmp_path, number)
    seen = tmp_path / "called"
    bindir = fake_bin(tmp_path, "gh", f"touch {shlex.quote(str(seen))}")
    fake_bin(tmp_path, "ndf", f"touch {shlex.quote(str(seen))}")
    got = run_step(step, tmp_path, bindir, {"state_dir": str(state)})
    assert (got["status"], got["code"]) == ("stopped", code)
    assert not seen.exists()


@pytest.mark.parametrize("name", ["cross-review", "check", "design", "document-review"])
def test_the_default_review_passes_the_branch_and_the_pr_base_without_a_script(name):
    # #4716: ブランチの PR を台本の gh で引かず、ndf cross-review run が --pr-base で開いた PR を選ぶ
    got = launch_scripts.review_launch(name, "sprint/s1", "origin/develop", "develop")
    assert got == [*launch_scripts.review_command(name, "origin/develop"), "--branch", "sprint/s1", "--pr-base", "develop"]


def test_impl_default_review_reads_the_saved_pr_number(tmp_path):
    got = launch_scripts.review_launch("impl", "u1", "origin/develop", "develop")
    assert "u1" not in got and "{state_dir}/pr-number" in got
    state = _state(tmp_path, "12")
    argv = assemble_decide.fill([*got[:4], "echo", "run"], {"state_dir": str(state)})
    assert subprocess.run(argv, capture_output=True, text=True, check=True).stdout == "run --pr 12\n"
    (state / "pr-number").unlink()
    assert subprocess.run(argv, capture_output=True, check=False).returncode == 1


def test_impl_plan_carries_the_unit_file_which_is_empty_by_default():
    given = values("implement")
    del given["unit_file"]
    t = route.choose("implement")
    assert route.render(t, given)["unit_file"] == ""
    assert route.render(t, {**given, "unit_file": "/s/unit.md"})["unit_file"] == "/s/unit.md"


def test_impl_plan_has_touches_only_when_values_are_given():
    given = values("implement")
    given.pop("touches", None)
    t = route.choose("implement")
    assert "touches" not in route.render(t, given)
    assert "touches" not in route.render(t, {**given, "touches": [""]})
    assert route.render(t, {**given, "touches": ["a.py::f", "", "b.py"]})["touches"] == ["a.py::f", "b.py"]


# --- 単位の経路のテンプレートとレビューの起動（#4369） ---

_CI_ONLY_REACHABLE = list(units_invoke.CI_STEPS)


def _targets(step: dict) -> set[str]:
    found = {step[k] for k in route.TARGET_KEYS if k in step}
    return found.union(*(set(step[k].values()) for k in route.TARGET_TABLE_KEYS if k in step))


def test_unit_template_drops_the_done_check_and_gives_the_repository_to_ci():
    t = route.unit_template(route.choose("implement"), "o/r", ["done-check"])
    plan = route.render(t, values("implement"))
    ids = [s["id"] for s in plan["steps"]]
    assert ids[:2] == ["guard", "work"] and "done-check" not in ids
    for step_id in ("ci-before-review", "ci"):
        assert next(s for s in plan["steps"] if s["id"] == step_id)["run"][-2:] == ["--repo", "o/r"]
    # 元のテンプレートは変えない
    assert [s["id"] for s in plan_of("implement")["steps"]][:2] == ["done-check", "guard"]
    assert "--repo" not in next(s for s in plan_of("implement")["steps"] if s["id"] == "ci")["run"]


@pytest.mark.parametrize("local_tests", [True, False])
def test_unit_template_without_ci_needs_no_ci_values_and_keeps_no_route_to_it(local_tests):
    t = route.unit_template(route.choose("implement"), "o/r", ["done-check", *_CI_ONLY_REACHABLE])
    given = {k: v for k, v in values("implement").items() if k not in ("required", "ci_budget", "tests")}
    plan = route.render(t, given, local_tests=local_tests)
    model.parse(plan)
    gone = {"done-check", *_CI_ONLY_REACHABLE}
    assert not gone & {s["id"] for s in plan["steps"]}
    assert not gone & set().union(*(_targets(s) for s in plan["steps"]))
    assert not {"required", "ci_budget", "tests"} & set(route.needed(t, local_tests=local_tests))
    assert "ci-fix" not in route.kinds_of(t, local_tests)
    visited, _ = walk(plan, {})
    assert visited[visited.index("review-head") + 1] == "head-reviewed"
    assert visited[visited.index("conflict-check") + 1] == "base-fetch"


def _fake_review(tmp_path):
    """受けた引数を `review-args` に書き、`--reviewed-out` を書き、`WROTE` があれば `--reviewed-pr-out` へ書き、`CODE` で終える。"""
    body = """
printf '%s\\n' "$@" > "$ARGS_FILE"
p=; for a in "$@"; do
  [ "$p" = --reviewed-out ] && [ -z "$NO_HEAD" ] && echo abc > "$a"
  [ "$p" = --reviewed-pr-out ] && [ -n "$WROTE" ] && printf '%s\\n' "$WROTE" > "$a"
  p=$a
done
exit "${CODE:-0}"
"""
    return fake_bin(tmp_path, "review", body) / "review"


def _run_unit_review(tmp_path, monkeypatch, *, wrote: str, code: int = 0, number: str | None = "12", extra=()):
    state = _state(tmp_path, number)
    for name, value in (("ARGS_FILE", str(tmp_path / "review-args")), ("WROTE", wrote), ("CODE", str(code))):
        monkeypatch.setenv(name, value)
    argv = [*launch_scripts.unit_review_launch("o/r", [str(_fake_review(tmp_path))]), *extra]
    argv += ["--reviewed-out", str(state / "reviewed-head")]
    return subprocess.run(assemble_decide.fill(argv, {"state_dir": str(state)}), capture_output=True, text=True, check=False), state


@pytest.mark.parametrize("code", [0, 6])
def test_unit_review_keeps_the_exit_code_when_the_reviewed_pr_matches(tmp_path, monkeypatch, code):
    done, state = _run_unit_review(tmp_path, monkeypatch, wrote="o/r#12", code=code, extra=["--base", "abc", "--state-dir", "d"])
    assert (done.returncode, done.stdout) == (code, "")
    assert (state / "reviewed-head").exists()
    args = (tmp_path / "review-args").read_text(encoding="utf-8").splitlines()
    assert args == [
        "--base", "abc", "--state-dir", "d", "--reviewed-out", str(state / "reviewed-head"),
        "--repo", "o/r", "--pr", "12", "--stop-on-hold", "--reviewed-pr-out", str(state / "reviewed-pr"),
    ]  # fmt: skip


@pytest.mark.parametrize("wrote", ["o/r#13", "o/other#12", ""])
@pytest.mark.parametrize("code", [0, 6])
def test_unit_review_stops_when_the_reviewed_pr_differs_or_is_not_written(tmp_path, monkeypatch, wrote, code):
    # 前の起動が残した reviewed-pr は、起動の前に消すので確かめに使わない
    (_state(tmp_path) / "reviewed-pr").write_text("o/r#12\n", encoding="utf-8")
    done, state = _run_unit_review(tmp_path, monkeypatch, wrote=wrote, code=code)
    assert done.returncode == 3
    found = json.loads(done.stdout.splitlines()[-1])
    assert (found["status"], found["cause"]["kind"]) == ("stopped", "precondition")
    assert not (state / "reviewed-head").exists()


def test_unit_review_keeps_incomplete_when_no_commit_was_read(tmp_path, monkeypatch):
    # #4850 の決定 4: 延長ラウンドが残らない掛け直しは何も書かない。PR の取り違え（precondition）にせず incomplete のまま返す
    monkeypatch.setenv("NO_HEAD", "1")
    done, _ = _run_unit_review(tmp_path, monkeypatch, wrote="", code=6)
    assert (done.returncode, done.stdout) == (6, "")


def test_unit_review_keeps_the_exit_code_of_a_failed_launch_and_removes_the_reviewed_head(tmp_path, monkeypatch):
    done, state = _run_unit_review(tmp_path, monkeypatch, wrote="o/r#12", code=4)
    assert (done.returncode, done.stdout) == (4, "")
    assert not (state / "reviewed-head").exists()


@pytest.mark.parametrize("number", [None, ""])
def test_unit_review_does_not_launch_without_a_pr_number(tmp_path, monkeypatch, number):
    done, _ = _run_unit_review(tmp_path, monkeypatch, wrote="o/r#12", number=number)
    assert done.returncode == 2
    assert not (tmp_path / "review-args").exists()


def test_impl_review_step_with_the_unit_launch_stops_on_another_pr(tmp_path, monkeypatch):
    """レビューのステップに単位の起動を入れても、後ろに足した引数が届き、違う PR を読めば止まる。"""
    review = launch_scripts.unit_review_launch("o/r", [str(_fake_review(tmp_path))])
    step = step_of(plan_of("implement", review=review), "review")
    state = _state(tmp_path, "12")
    (state / "reviewed-head").write_text("abc\n", encoding="utf-8")
    monkeypatch.setenv("ARGS_FILE", str(tmp_path / "review-args"))
    monkeypatch.setenv("WROTE", "o/r#13")
    got = run_step(step, tmp_path, fill={"state_dir": str(state)})
    assert (got["status"], got["kind"]) == ("stopped", "precondition")
    assert not (state / "reviewed-head").exists()
    monkeypatch.setenv("WROTE", "o/r#12")
    (state / "reviewed-head").write_text("abc\n", encoding="utf-8")
    assert run_step(step, tmp_path, fill={"state_dir": str(state)})["status"] == "ok"
    assert "--reviewed-out" in (tmp_path / "review-args").read_text(encoding="utf-8").splitlines()


def test_design_pr_review_checks_the_design_and_pushes_after_an_incomplete_review():
    plan = plan_of("design_pr_review", review=["review"])

    visited, _ = walk(plan, {"review": [stopped("incomplete")]})

    assert visited == ["review", "design-check", "push"]


def test_design_pr_review_fixes_a_failed_design_check_and_reviews_the_fixed_version_on_the_pr_base():
    """main の #2912 と #3702: 設計 PR のレビューも、落ちた設計の検査を worker が直し、直したバージョンを同じ起動でレビューし直す。"""
    plan = plan_of("design_pr_review", review=["review"], base="sprint/s1")
    by_id = {s["id"]: s for s in plan["steps"]}

    visited, state = walk(plan, {"design-check": [stopped("check_failed")]})

    assert visited == [
        "review", "design-check", "design-check-repeat", "design-check-fix", "review-fixed", "design-check", "push",
    ]  # fmt: skip
    assert state.status == OK
    assert by_id["review-fixed"]["run"] == by_id["review"]["run"]
    check = by_id["design-check"]["run"]
    assert check[check.index("--base") + 1] == "sprint/s1"


def test_design_pr_review_with_the_extension_rounds_used_up_reaches_the_design_check_and_stops_at_the_fixed_review():
    """#5120: 延長ラウンドが残らない停止（`incomplete`）は設計の検査へ進み、検査が落ちて直した後にレビューし直しても同じ区分でラウンドが残らないので、
    `review-fixed` が `incomplete` で終わるとプランはそこで止まる（ルートを持たないので、設計承認ゲートへは進まない）。"""
    plan = plan_of("design_pr_review", review=["review"])

    visited, state = walk(
        plan, {"review": [stopped("incomplete")], "design-check": [stopped("check_failed")], "review-fixed": [stopped("incomplete")]}
    )

    assert visited == ["review", "design-check", "design-check-repeat", "design-check-fix", "review-fixed"]
    assert state.status != OK


def test_a_single_design_pr_review_hands_no_findings_file():
    # 指摘ファイルを書くのは工程から組む経路だけなので、単発のプランは --findings を渡さない
    given = values("design_pr_review", review=["review"])
    del given["findings"]
    review = step_of(route.render(route.choose("design_pr_review"), given), "review")

    assert list(review.run) == ["review", "--follow-base"]


@pytest.mark.parametrize(("name", "purpose"), [("design", "design"), ("design-pr-review", "design"), ("impl", "code")])
def test_review_command_picks_the_purpose_of_the_template(name, purpose):
    argv = launch_scripts.review_command(name, "main")

    assert argv[argv.index("--purpose") + 1] == purpose
    # 状態の保存先はレビューがリポジトリと PR の番号から決める（#4850 の決定 1・11）
    assert "--state-dir" not in argv


# --- Redmine のチケットを指す参照（#5418 の受け入れ条件 21） ---


def _pr_repo(tmp_path, subject: str):
    """`origin/main` の上に件名 `subject` のコミットを 1 つ持つリポジトリ。"""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "u1")
    git(repo, "commit", "-q", "--allow-empty", "-m", "base")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "commit", "-q", "--allow-empty", "-m", subject)
    return repo


def _pr_step(ref_prefix: str):
    return step_of(plan_of("pull_request", branch="u1", base="main", remote="origin", refs=["123"], ref_prefix=ref_prefix), "pr")


def test_pr_of_redmine_writes_the_ticket_ref(tmp_path):
    repo = _pr_repo(tmp_path, "直す （redmine#123）")
    got = run_step(_pr_step("redmine"), repo, _recording_gh(tmp_path, f"echo {_PR_URL}"))
    assert got["status"] == "ok"
    args = (tmp_path / "gh-args").read_text(encoding="utf-8")
    assert "Refs redmine#123" in args and "Refs #123" not in args


def test_pr_of_github_keeps_the_bare_ref(tmp_path):
    repo = _pr_repo(tmp_path, "直す （#123）")
    assert run_step(_pr_step(""), repo, _recording_gh(tmp_path, f"echo {_PR_URL}"))["status"] == "ok"
    assert "Refs #123" in (tmp_path / "gh-args").read_text(encoding="utf-8")


@pytest.mark.parametrize("subject", ["直す （#123）", "直す #123 の件", "Fixes #123"])
def test_pr_of_redmine_does_not_create_a_pr_from_a_bare_ref(tmp_path, subject):
    repo = _pr_repo(tmp_path, subject)
    got = run_step(_pr_step("redmine"), repo, _recording_gh(tmp_path, f"echo {_PR_URL}"))
    assert (got["status"], got["kind"]) == ("stopped", "invalid")
    assert not (tmp_path / "gh-args").exists()


def test_pr_of_redmine_does_not_stop_on_another_number(tmp_path):
    repo = _pr_repo(tmp_path, "直す （redmine#123） #1234 も見た")
    assert run_step(_pr_step("redmine"), repo, _recording_gh(tmp_path, f"echo {_PR_URL}"))["status"] == "ok"


def test_pr_probe_of_redmine_reads_the_ticket_ref(tmp_path):
    step = _pr_step("redmine")
    listed = [{"number": 12, "body": "b\nRefs redmine#123\n", "isCrossRepository": False}]
    done = _probe_of(step, tmp_path, _listing_gh(tmp_path, listed), _state(tmp_path))
    assert done.returncode == 0 and json.loads(done.stdout)["outputs"] == {"pr": 12}
    bare = [{"number": 12, "body": "b\nRefs #123\n", "isCrossRepository": False}]
    done = _probe_of(step, tmp_path / "b", _listing_gh(tmp_path / "b", bare), _state(tmp_path))
    assert json.loads(done.stdout)["gaps"][0]["name"] == "Refs redmine#123"
