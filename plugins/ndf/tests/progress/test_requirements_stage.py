"""文脈の `run`（1 回の作業を指す 12 桁の値）と要求の工程の出力（#4735 の決定 2・3・4、受け入れ条件 2・7、不変条件 I3）。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import pytest
from filelock import FileLock
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from ndf import contracts
from ndf.adapters import git_layout
from ndf.checks import spec_model
from ndf.contracts import internal
from ndf.core import issue_docs
from ndf.progress import command, definition, model, requirements_stage, stages, store
from ndf.progress.gate import finishing
from ndf.progress.gate import entry
from ndf.progress.requirements_stage import MoveStep
from requirements_move import BODY, ISSUE, MOVED, OLD
from requirements_move import direct_stash as _direct_stash
from requirements_move import direct_target as _direct_target
from requirements_move import git as _git
from requirements_move import machine as _machine
from requirements_move import move as _move
from requirements_move import move_directly as _move_directly
from requirements_move import no_atomic_rename as _no_atomic_rename
from requirements_move import recorded_steps as _recorded_steps
from requirements_move import stash as _stash
from requirements_move import steps as _steps
from requirements_move import write as _write

STAGE = requirements_stage.STAGE


def _run(capsys, last_result, *argv: str) -> tuple[int, dict]:
    # finish と check は `finishing.main` が受ける（ほかのサブコマンドは `command` へ渡す）
    code = finishing.main(list(argv))
    return code, last_result(capsys.readouterr().out)


def _new(capsys, last_result, name: str = "s1", *extra: str) -> tuple[int, dict]:
    return _run(capsys, last_result, "new", name, "--mode", "standard", "--issues", str(ISSUE), *extra)


def _doc(repo: Path, number: int = ISSUE, body: bytes = BODY) -> str:
    path = issue_docs.requirements_path(number)
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_bytes(body)
    return path


def _output(tmp_path: Path, paths: list[str] | None, name: str = "req.json") -> Path:
    out = {"steps": [], "summary": "要求を書いた"}
    if paths is not None:
        out["outputs"] = {"requirements_docs": paths}
    f = tmp_path / name
    f.write_text(json.dumps(out))
    return f


def _stored(tid: str) -> tuple[dict, list[model.Event]]:
    root = command.store_root_of(Path.cwd())
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        current = command.read_current(conn, tid)
    return command.machine_context(current), current.events


def _recorded(path: str, body: bytes = BODY) -> dict:
    return {"path": path, "sha256": hashlib.sha256(body).hexdigest()}


# --- 文脈の run ---------------------------------------------------------------------------------------


def test_run_mark_is_the_first_12_digits_of_the_sha256_of_the_machine_id():
    tid = "sprint:abc:s1"
    assert requirements_stage.run_mark(tid) == hashlib.sha256(tid.encode()).hexdigest()[:12]
    assert requirements_stage.run_mark(tid) != requirements_stage.run_mark("sprint:abc:s2")


def test_context_run_reads_the_context_and_derives_it_for_an_old_machine():
    assert requirements_stage.context_run({"run": "0123456789ab"}, "sprint:abc:s1") == "0123456789ab"
    assert requirements_stage.context_run({"issues": [1]}, "sprint:abc:s1") == requirements_stage.run_mark("sprint:abc:s1")


def test_each_new_machine_has_its_own_run(repo, capsys, last_result):
    _, first = _new(capsys, last_result, "s1")
    _, second = _new(capsys, last_result, "s2")
    runs = []
    for made in (first, second):
        tid = made["metrics"]["machine_id"]
        context, _ = _stored(tid)
        assert context["run"] == requirements_stage.run_mark(tid)
        runs.append(context["run"])
    assert runs[0] != runs[1]


def _cancel(capsys, last_result, tid: str) -> None:
    assert _run(capsys, last_result, "cancel", tid, "--reason", "作り直す")[0] == 0


def test_carry_copies_the_run_of_the_source(repo, capsys, last_result):
    _, first = _new(capsys, last_result, "s1")
    source = first["metrics"]["machine_id"]
    _cancel(capsys, last_result, source)
    _, again = _new(capsys, last_result, "s2", "--carry", source)
    context, _ = _stored(again["metrics"]["machine_id"])
    assert context["run"] == requirements_stage.run_mark(source)


def test_an_old_machine_without_a_run_is_carried_with_the_run_derived_from_its_id(repo, capsys, last_result, monkeypatch):
    new_doc = command._new_doc
    with monkeypatch.context() as m:
        m.setattr(command, "_new_doc", lambda snap, ctx, en: new_doc(snap, {k: v for k, v in ctx.items() if k != "run"}, en))
        _, first = _new(capsys, last_result, "s1")
    source = first["metrics"]["machine_id"]
    old, _ = _stored(source)
    assert "run" not in old and requirements_stage.context_run(old, source) == requirements_stage.run_mark(source)
    _cancel(capsys, last_result, source)
    _, again = _new(capsys, last_result, "s2", "--carry", source)
    context, _ = _stored(again["metrics"]["machine_id"])
    assert context["run"] == requirements_stage.run_mark(source)


# --- 要求の工程の出力（`--requirements`） --------------------------------------------------------------


def test_requirements_at_creation_records_each_path_with_its_sha256(repo, capsys, tmp_path, last_result):
    path = _doc(repo)
    code, made = _new(capsys, last_result, "s1", "--requirements", str(_output(tmp_path, [path])))
    assert code == 0 and made["items"][0]["label"] == "終了"
    context, _ = _stored(made["metrics"]["machine_id"])
    assert context["requirements_docs"] == [_recorded(path)]


@pytest.mark.parametrize(
    ("paths", "words"),
    [
        (None, "requirements_docs が無い"),
        ([], "要求仕様書のパスが無い"),
        (["issues/1/requirements.md"], "対象の Issue の要求仕様書でない"),
    ],
)
def test_requirements_at_creation_refuses_an_output_without_the_path_of_each_issue(repo, capsys, tmp_path, last_result, paths, words):
    _doc(repo)
    code, out = _new(capsys, last_result, "s1", "--requirements", str(_output(tmp_path, paths)))
    assert code == 2 and out["cause"]["kind"] == "invalid"
    assert any(words in i["error"] for i in out["items"]), out
    assert _new(capsys, last_result, "s1")[0] == 0  # 何も残さない


def test_requirements_at_creation_refuses_a_path_that_is_not_there(repo, capsys, tmp_path, last_result):
    path = issue_docs.requirements_path(ISSUE)
    code, out = _new(capsys, last_result, "s1", "--requirements", str(_output(tmp_path, [path])))
    assert code == 2 and out["cause"]["kind"] == "invalid" and "読めない" in out["items"][0]["error"]


# --- 要求の工程への finish ---------------------------------------------------------------------------


def _finish(capsys, last_result, tid: str, output: Path) -> tuple[int, dict]:
    return _run(capsys, last_result, "finish", tid, STAGE, "--output", str(output), "--reason", "工程の外で書いた")


def _state(capsys, last_result, tid: str) -> str:
    _, shown = _run(capsys, last_result, "show", tid)
    return next(r["state"] for r in shown["items"] if r["stage"] == STAGE)


def test_finish_on_a_pending_requirements_stage_finishes_it_and_records_the_docs(repo, capsys, tmp_path, last_result):
    path = _doc(repo)
    _, made = _new(capsys, last_result, "s1")
    tid = made["metrics"]["machine_id"]
    code, out = _finish(capsys, last_result, tid, _output(tmp_path, [path]))
    assert code == 0, out
    assert _state(capsys, last_result, tid) == "finished"
    context, _ = _stored(tid)
    assert context["requirements_docs"] == [_recorded(path)]


def test_finish_on_a_finished_requirements_stage_records_only_the_outputs(repo, capsys, tmp_path, last_result):
    path = _doc(repo)
    _, made = _new(capsys, last_result, "s1", "--requirements", str(_output(tmp_path, [path])))
    tid = made["metrics"]["machine_id"]
    _doc(repo, body=BODY + "\n直した\n".encode())
    _, before = _stored(tid)
    code, out = _finish(capsys, last_result, tid, _output(tmp_path, [path], "again.json"))
    assert code == 0, out
    context, after = _stored(tid)
    added = after[len(before) :]
    assert [e.draft.kind for e in added] == [stages.OUTPUTS_EVENT]
    assert _state(capsys, last_result, tid) == "finished"
    assert context["requirements_docs"] == [_recorded(path, BODY + "\n直した\n".encode())]


def test_finish_refuses_requirements_without_the_path_and_writes_nothing(repo, capsys, tmp_path, last_result):
    _doc(repo)
    _, made = _new(capsys, last_result, "s1")
    tid = made["metrics"]["machine_id"]
    _, before = _stored(tid)
    code, out = _finish(capsys, last_result, tid, _output(tmp_path, []))
    assert code != 0 and out["status"] == "stopped"
    _, after = _stored(tid)
    assert len(after) == len(before) and _state(capsys, last_result, tid) == "pending"


# --- 更新より前の定義を保存した実行（`_snapshot_v2`） --------------------------------------------------


_SNAPSHOT_DICT = stages.snapshot_dict


def _without_docs(snap: stages.Snapshot) -> dict:
    """要求の工程が出力のキーを持たず、作業場所の用意が任意の入力に持たない、更新より前の定義（形のバージョン 1）。"""
    raw = _SNAPSHOT_DICT(snap)
    rows = []
    for s in raw["stages"]:
        s = {**s, "outputs": [k for k in s["outputs"] if k != "requirements_docs"]}
        rows.append({**s, "optional_inputs": [k for k in s["optional_inputs"] if k != "requirements_docs"]})
    return {**raw, "version": 1, "stages": rows}


def test_the_saved_definition_of_an_old_machine_gets_the_requirements_docs_key():
    old = _without_docs(definition.load_definition("standard"))
    got = stages.snapshot_from(internal.read_record("stage-snapshot", {**old, "context": {"issues": [1]}, "enablement": {}}))
    assert got.stage(STAGE).outputs == ("requirements_docs",)
    assert "requirements_docs" in got.stage("作業場所の用意").optional_inputs
    assert internal.read_record("stage-snapshot", {**old, "stages": [], "context": {"issues": [1]}, "enablement": {}})["stages"] == []


def test_a_saved_definition_gets_the_optional_inputs_the_current_definition_added():
    """今の形で保存した定義に、今の定義が後から足した任意の入力（工程「実装」の `run`）が無くても、読むと補う（#4972）。"""
    raw = _SNAPSHOT_DICT(definition.load_definition("standard"))
    rows = [{**s, "optional_inputs": [k for k in s["optional_inputs"] if k != "run"]} for s in raw["stages"]]
    saved = stages.snapshot_from(
        internal.read_record("stage-snapshot", {**raw, "stages": rows, "context": {"issues": [1]}, "enablement": {}})
    )
    assert "run" not in saved.stage("実装").optional_inputs
    got = definition.with_current_optional_inputs(saved)
    assert got.stage("実装").optional_inputs[-1] == "run"
    assert set(got.stage("実装").optional_inputs) == set(definition.load_definition("standard").stage("実装").optional_inputs)


def test_finish_on_a_finished_stage_of_a_machine_saved_before_the_update_keeps_the_docs(repo, capsys, tmp_path, last_result, monkeypatch):
    """要求の工程が完了し、作業場所が無い旧い実行。要求の工程はやり直さず、finish で出力を記録する。"""
    path = _doc(repo)
    new_doc = command._new_doc
    old_keys = ("run", "requirements_docs")
    with monkeypatch.context() as m:
        m.setattr(stages, "snapshot_dict", _without_docs)
        m.setattr(command, "_new_doc", lambda snap, ctx, en: new_doc(snap, {k: v for k, v in ctx.items() if k not in old_keys}, en))
        _, made = _new(capsys, last_result, "s1", "--requirements", str(_output(tmp_path, [path])))
    tid = made["metrics"]["machine_id"]
    old, _ = _stored(tid)
    assert "requirements_docs" not in old
    code, out = _finish(capsys, last_result, tid, _output(tmp_path, [path], "again.json"))
    assert code == 0, out
    context, _ = _stored(tid)
    assert context["requirements_docs"] == [_recorded(path)]
    assert _state(capsys, last_result, tid) == "finished"


# --- 同じ検査を通すところ（工程を流すプラン・finish・check。PR 4842 のレビュー r1-3・r1-5・r1-7・r1-11） ----------------


def test_finish_again_with_the_same_docs_writes_nothing(repo, capsys, tmp_path, last_result):
    path = _doc(repo)
    _, made = _new(capsys, last_result, "s1", "--requirements", str(_output(tmp_path, [path])))
    tid = made["metrics"]["machine_id"]
    _, before = _stored(tid)
    for name in ("again.json", "third.json"):
        code, out = _finish(capsys, last_result, tid, _output(tmp_path, [path], name))
        assert code == 0 and out["metrics"]["seqs"] == [], out
    _, after = _stored(tid)
    assert len(after) == len(before)


def test_check_on_the_requirements_stage_refuses_a_missing_path_and_writes_nothing(repo, capsys, tmp_path, last_result):
    first, second = _doc(repo), _doc(repo, ISSUE + 1)
    _, made = _run(capsys, last_result, "new", "s1", "--mode", "standard", "--issues", str(ISSUE), str(ISSUE + 1))
    tid = made["metrics"]["machine_id"]
    _, before = _stored(tid)
    code, out = _run(capsys, last_result, "check", tid, STAGE, "--output", str(_output(tmp_path, [first])))
    assert code != 0 and out["status"] == "stopped" and second in out["cause"]["detail"], out
    code, out = _run(capsys, last_result, "check", tid, STAGE, "--output", str(_output(tmp_path, [first, second], "both.json")))
    assert code == 0 and out["status"] == "ok", out
    _, after = _stored(tid)
    assert len(after) == len(before)


def test_show_returns_the_run_of_the_machine(repo, capsys, last_result):
    _, made = _new(capsys, last_result, "s1")
    tid = made["metrics"]["machine_id"]
    _, shown = _run(capsys, last_result, "show", tid)
    assert shown["metrics"]["run"] == requirements_stage.run_mark(tid)


def test_checked_output_turns_the_paths_into_pairs_and_reports_a_file_that_is_not_there(repo):
    stage = definition.load_definition("standard").stage(STAGE)
    path = _doc(repo)
    out, errs, missing = requirements_stage.checked_output(
        stage, {"steps": [], "summary": "s", "outputs": {"requirements_docs": [path]}}, repo, [ISSUE]
    )
    assert errs == [] and missing == [] and out["outputs"]["requirements_docs"] == [_recorded(path)]
    (repo / path).unlink()
    _, errs, _ = requirements_stage.checked_output(
        stage, {"steps": [], "summary": "s", "outputs": {"requirements_docs": [path]}}, repo, [ISSUE]
    )
    assert any("読めない" in e for e in errs) and not any("object" in e for e in errs), errs


def test_an_output_without_the_summary_is_refused_before_reading_any_file(tmp_path, monkeypatch):
    """共通の項目の誤りは、メインディレクトリを求めて要求仕様書を読む前に 1 回だけ返す（読まないので git もファイルも用意しない）。"""
    stage = definition.load_definition("standard").stage(STAGE)
    path = issue_docs.requirements_path(ISSUE)
    monkeypatch.setattr(
        requirements_stage, "requirements_root", lambda _cwd: pytest.fail("summary の欠けた出力でメインディレクトリを求めた")
    )
    monkeypatch.setattr(requirements_stage.requirements_docs, "worktree_candidates", lambda *_a: pytest.fail("要求仕様書を読んだ"))
    _, errs, _ = requirements_stage.checked_output(stage, {"steps": [], "outputs": {"requirements_docs": [path]}}, tmp_path, [ISSUE])
    assert len([e for e in errs if "summary" in e]) == 1, errs


def test_the_context_takes_only_pairs_of_a_path_and_its_sha256():
    path = issue_docs.requirements_path(ISSUE)
    assert contracts.schema_errors({"issues": [ISSUE], "requirements_docs": [path]}, definition.CONTEXT)
    assert contracts.schema_errors({"issues": [ISSUE], "requirements_docs": [_recorded(path)]}, definition.CONTEXT) == []


# --- メインディレクトリの求め方（git を起動せず、`.git` の配置だけを作る） --------------------------------------


def _linked(top: Path, gitdir: Path, common: Path) -> None:
    """`top` を、`gitdir`（共通管理ディレクトリ `common` を指す）の linked worktree にする。"""
    top.mkdir(parents=True)
    gitdir.mkdir(parents=True)
    (top / ".git").write_text(f"gitdir: {gitdir}\n")
    (gitdir / "commondir").write_text(f"{common}\n")


def _root(monkeypatch, top: Path) -> Path:
    monkeypatch.setattr(requirements_stage, "settings_root", lambda _cwd: top)
    return requirements_stage.requirements_root.__wrapped__(top)


def test_the_main_worktree_with_a_separate_git_dir_is_its_own_toplevel(tmp_path, monkeypatch):
    top, gitdir = tmp_path / "main", tmp_path / "gd"
    top.mkdir()
    gitdir.mkdir()
    (top / ".git").write_text(f"gitdir: {gitdir}\n")
    assert _root(monkeypatch, top) == top


def test_a_linked_worktree_uses_the_parent_of_the_common_dot_git(tmp_path, monkeypatch):
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    lane = tmp_path / "lane"
    _linked(lane, main / ".git" / "worktrees" / "lane", main / ".git")
    assert _root(monkeypatch, lane) == main.resolve()


def _done(returncode: int, stdout: str):
    return type("Done", (), {"returncode": returncode, "stdout": stdout})()


def _submodule_lane(tmp_path: Path) -> tuple[Path, Path, Path]:
    """サブモジュール `super/sub`（管理領域は `super/.git/modules/sub`）と、その linked worktree `lane`。"""
    common = tmp_path / "super" / ".git" / "modules" / "sub"
    sub = tmp_path / "super" / "sub"
    sub.mkdir(parents=True)
    common.mkdir(parents=True)
    (sub / ".git").write_text(f"gitdir: {common}\n")
    lane = tmp_path / "lane"
    _linked(lane, common / "worktrees" / "lane", common)
    return common, sub, lane


@pytest.mark.parametrize(
    "shown",
    [
        "local\t../../../sub\n",  # core.worktree が共通管理ディレクトリの config にある
        "worktree\t../../../sub\n",  # extensions.worktreeConfig で config.worktree へ移った
        "local\t../../../gone\nworktree\t../../../sub\n",  # 両方にあれば、Git と同じく後に読む config.worktree が勝つ
        "global\t../../../gone\nlocal\t../../../sub\n",  # 利用者の設定の値は、Git がリポジトリの位置に使わないので数えない
    ],
)
def test_a_linked_worktree_of_a_submodule_uses_the_core_worktree_owned_by_the_same_git_dir(tmp_path, monkeypatch, shown):
    common, sub, lane = _submodule_lane(tmp_path)
    called = []

    def attempt(_self, *args):
        called.append(args)
        return _done(0, shown)

    monkeypatch.setattr(git_layout.Git, "attempt", attempt)
    assert _root(monkeypatch, lane) == sub.resolve()
    # include で読み込む値は Git がworktreeの位置に使わないので、展開せずに読む
    assert called == [(f"--git-dir={common.resolve()}", "config", "--no-includes", "--show-scope", "--get-all", "core.worktree")]


def test_a_linked_worktree_without_a_main_worktree_of_the_same_git_dir_is_refused(tmp_path, monkeypatch):
    common = tmp_path / "gd"
    common.mkdir()
    lane = tmp_path / "lane"
    _linked(lane, common / "worktrees" / "lane", common)
    monkeypatch.setattr(git_layout.Git, "attempt", lambda _self, *a: _done(1, ""))
    with pytest.raises(requirements_stage.GitError):
        _root(monkeypatch, lane)


def test_the_main_directory_of_a_normal_checkout_is_found_without_reading_the_git_dir(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    monkeypatch.setattr(git_layout, "layout_of", lambda _root: pytest.fail("通常のチェックアウトで管理領域を読んだ"))
    assert git_layout.main_of(tmp_path) == tmp_path


@pytest.mark.parametrize("run", ["0123456789ab\n", "0123456789a", "0123456789abc"])
def test_the_context_and_the_result_of_show_refuse_a_run_that_is_not_12_hex_digits(run):
    assert contracts.schema_errors({"issues": [ISSUE], "run": run}, definition.CONTEXT)
    assert any(
        list(e.absolute_path) == ["metrics", "run"] for e in spec_model.result_validator("progress").iter_errors({"metrics": {"run": run}})
    )


def test_the_run_of_the_result_of_show_resolves_from_the_location_of_the_schema_file():
    """同梱のスキーマをファイルの URL で開く検証器（JSON Schema 2020-12 の参照解決）でも、`metrics.run` の `$ref` を解ける。"""
    shipped = contracts.contracts_dir() / "schemas" / "io" / "progress.result.schema.json"
    schema = {**json.loads(shipped.read_text(encoding="utf-8")), "$id": shipped.resolve().as_uri(), "allOf": []}
    registry = Registry(
        retrieve=lambda uri: Resource.from_contents(json.loads(Path(uri.removeprefix("file://")).read_text(encoding="utf-8")))
    )
    validator = Draft202012Validator(schema, registry=registry)
    assert [e.message for e in validator.iter_errors({"metrics": {"run": "0123456789ab"}})] == []
    assert any(list(e.absolute_path) == ["metrics", "run"] for e in validator.iter_errors({"metrics": {"run": "0123456789a"}}))


# --- 要求仕様書の移送（`ndf progress move-requirements`。受け入れ条件 2） ---------------------------------------

# --- 再開する順 ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("last", "stashed", "step"),
    [
        (None, False, 1),
        (None, True, 2),
        (MoveStep.STASHED, True, 2),
        (MoveStep.STASHED, False, 1),
        (MoveStep.WRITTEN, True, 5),
        (MoveStep.WRITTEN, False, 6),
        (MoveStep.DONE, True, 0),
        (MoveStep.DONE, False, 0),
    ],
)
def test_resume_step_follows_the_table_of_the_design(last, stashed, step):
    assert requirements_stage.resume_step(last, stashed) == step


# --- 移す ---------------------------------------------------------------------------------------------


def test_an_untracked_document_is_moved_with_the_recorded_bytes(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY
    assert not (repo / MOVED).exists() and not _stash(repo, tid).exists()
    assert _steps(tid) == ["stashed", "written", "done"]
    assert out["items"] == [{"path": MOVED, "sha256": hashlib.sha256(BODY).hexdigest(), "moved": True}]


def test_a_tracked_document_is_moved_and_the_main_directory_gets_the_committed_content_back(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result, tracked=True)
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY  # コミット済みの旧版は置き換える
    assert (repo / MOVED).read_bytes() == OLD


def test_a_second_run_after_the_move_changes_nothing(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    _move(capsys, last_result, tid, wt)
    _write(repo, "後から書いた別の内容\n".encode())
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0 and out["items"][0]["moved"] is False
    assert (repo / MOVED).read_bytes() == "後から書いた別の内容\n".encode()
    assert _steps(tid) == ["stashed", "written", "done"]


def test_a_machine_without_recorded_documents_moves_nothing(repo, tmp_path, capsys, last_result):
    _git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    command.main(["new", "s1", "--mode", "standard", "--issues", str(ISSUE)])
    tid = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    code, out = _move(capsys, last_result, tid, tmp_path)
    assert code == 0 and out["items"] == []


# --- 移さずに止まる -----------------------------------------------------------------------------------


def test_a_document_rewritten_after_the_record_is_put_back_and_not_moved(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    _write(repo, BODY + "直した\n".encode())
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition"
    assert (repo / MOVED).read_bytes() == BODY + "直した\n".encode()
    assert not (wt / MOVED).exists() and not (_stash(repo, tid) / Path(MOVED).name).exists()


def test_uncommitted_other_content_in_the_worktree_is_not_overwritten(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    _write(wt, "手で書いた\n".encode())
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition"
    assert (wt / MOVED).read_bytes() == "手で書いた\n".encode()
    assert (repo / MOVED).read_bytes() == BODY


def test_a_missing_original_stops_with_precondition(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    (repo / MOVED).unlink()
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition"


def test_a_second_launch_waits_for_nobody_and_stops_with_store_in_use(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    lock = requirements_stage.lock_path(repo, tid, MOVED)
    with FileLock(str(lock)):
        code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "store_in_use"
    assert (repo / MOVED).read_bytes() == BODY


# --- 中断からの再開 -----------------------------------------------------------------------------------


def test_a_run_interrupted_right_after_the_link_finishes_the_move(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result, tracked=True)
    stash = _stash(repo, tid)
    stash.mkdir(mode=0o700)
    os.link(repo / MOVED, stash / Path(MOVED).name)
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY and (repo / MOVED).read_bytes() == OLD


def test_another_file_left_as_unlinking_goes_back_to_the_original_name(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    stash = _stash(repo, tid)
    stash.mkdir(mode=0o700)
    (repo / MOVED).rename(stash / (Path(MOVED).name + requirements_stage.UNLINKING))
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition"
    assert (repo / MOVED).read_bytes() == BODY and not (wt / MOVED).exists()


def test_a_file_system_without_an_atomic_rename_stops_before_stashing(tmp_path, monkeypatch):
    """関数があっても実際の名前の変更が未対応なら、元のファイルを退避する前に止まり、何も変えない（PR 5371 の r9-1）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    _no_atomic_rename(monkeypatch)
    with pytest.raises(requirements_stage.MoveStopped, match="上書きしない名前の変更を使えない") as stopped:
        _move_directly(target)
    assert stopped.value.kept is None and steps == []
    assert (target.main_dir / MOVED).read_bytes() == BODY and not _direct_stash(target).exists()
    assert not (target.worktree / MOVED).exists()


def test_the_original_is_stashed_without_a_second_name_for_the_same_file(tmp_path, monkeypatch):
    """順 1 は元の名前を 1 回の名前の変更で退避し、同じファイルを 2 つの名前が指す状態で「退避した」を記録しない（PR 5371 の r9-5）。"""
    target, seen = _direct_target(tmp_path), []

    def look(place, step):
        if step is MoveStep.STASHED:
            seen.append(((target.main_dir / MOVED).exists(), os.stat(_direct_stash(target) / Path(MOVED).name).st_nlink))

    monkeypatch.setattr(requirements_stage, "_record_move", look)
    _move_directly(target)
    assert seen == [(False, 1)] and (target.worktree / MOVED).read_bytes() == BODY


def test_a_file_of_the_user_in_the_stash_is_not_removed_by_the_rename_check(tmp_path, monkeypatch):
    """名前の変更の検査は今回作った空のディレクトリだけを片付け、退避先にある利用者のファイルを名前によらず消さない（PR 5371 の r10-1）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    kept = [stash / (Path(MOVED).name + ".ndf-probe"), stash / (Path(MOVED).name + ".ndf-probe.renamed"), stash / ".ndf-probe-x"]
    for path in kept:
        path.write_bytes(OLD)
    _move_directly(target)
    assert steps == [MoveStep.STASHED, MoveStep.WRITTEN, MoveStep.DONE]
    assert sorted(p.name for p in stash.iterdir()) == sorted(p.name for p in kept) and all(p.read_bytes() == OLD for p in kept)


def test_only_restoring_the_tracked_original_is_left_without_an_atomic_rename(tmp_path, monkeypatch):
    """退避ファイルを消し終えて順 6 だけが残っていれば、名前の変更を使わずに元の追跡ファイルを戻して完了する（PR 5371 の r10-2）。"""
    target = _direct_target(tmp_path, original=None, committed=OLD)
    (target.worktree / MOVED).parent.mkdir(parents=True)
    (target.worktree / MOVED).write_bytes(BODY)
    steps = _recorded_steps(monkeypatch)
    _no_atomic_rename(monkeypatch)
    _move_directly(target, MoveStep.WRITTEN, target.worktree_id)
    assert steps == [MoveStep.DONE] and (target.main_dir / MOVED).read_bytes() == OLD
    assert (target.worktree / MOVED).read_bytes() == BODY


@pytest.mark.parametrize("left", ["", requirements_stage.UNLINKING], ids=["stash", "unlinking"])
def test_a_resume_without_an_atomic_rename_reports_the_stashed_file(tmp_path, monkeypatch, left):
    """退避した後に名前の変更を使えない環境で再開すると、本文を移さずに残っている退避ファイルの場所を知らせる（PR 5371 の r10-3）。"""
    target, steps = _direct_target(tmp_path, original=None), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    (stash / (Path(MOVED).name + left)).write_bytes(BODY)
    _no_atomic_rename(monkeypatch)
    with pytest.raises(requirements_stage.MoveStopped) as stopped:
        _move_directly(target, MoveStep.STASHED, target.worktree_id)
    assert stopped.value.kept == stash / (Path(MOVED).name + left) and stopped.value.kept.read_bytes() == BODY
    assert steps == [] and not (target.worktree / MOVED).exists() and not (target.main_dir / MOVED).exists()


@pytest.mark.parametrize("user", [False, True], ids=["probes-only", "with-user-entries"])
def test_empty_probe_directories_a_killed_check_left_are_cleared_next_time(tmp_path, monkeypatch, user):
    """名前の変更の検査の途中で強制終了して残った空のディレクトリ（検査の名前の形）を次の回に片付け、退避先も残さない。
    名前の形が同じでも、ファイルと中身のあるディレクトリは利用者のものとして残す（PR 5371 の r11-2）。"""
    target, steps = _direct_target(tmp_path), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    probe = requirements_stage.PROBE
    (stash / f"{probe}{'a' * 32}").mkdir()
    (stash / f"{probe}{'b' * 32}.renamed").mkdir()
    kept = [stash / f"{probe}{'c' * 32}", stash / f"{probe}{'d' * 32}"]
    if user:
        kept[0].write_bytes(OLD)
        kept[1].mkdir()
        (kept[1] / "note").write_bytes(OLD)
    _move_directly(target)
    assert steps == [MoveStep.STASHED, MoveStep.WRITTEN, MoveStep.DONE]
    if user:
        assert sorted(p.name for p in stash.iterdir()) == sorted(p.name for p in kept)
        assert kept[0].read_bytes() == OLD and (kept[1] / "note").read_bytes() == OLD
    else:
        assert not stash.exists()


@pytest.mark.parametrize("failing", ["mkdir", "rmdir"])
def test_a_failed_rename_check_still_reports_the_stashed_file(tmp_path, monkeypatch, failing):
    """名前の変更の検査で、試験用のディレクトリを作れないか外せなくても、退避ファイルの場所を知らせて止まる（PR 5371 の r11-4）。"""
    target, steps = _direct_target(tmp_path, original=None), _recorded_steps(monkeypatch)
    stash = _direct_stash(target)
    stash.mkdir(mode=0o700)
    (stash / Path(MOVED).name).write_bytes(BODY)
    _no_atomic_rename(monkeypatch)
    real = getattr(os, failing)

    def full(name, *args, **kwargs):
        if str(name).startswith(requirements_stage.PROBE):
            raise OSError(28, "No space left on device")
        return real(name, *args, **kwargs)

    monkeypatch.setattr(requirements_stage.os, failing, full)
    with pytest.raises(requirements_stage.MoveStopped, match="上書きしない名前の変更") as stopped:
        _move_directly(target, MoveStep.STASHED, target.worktree_id)
    assert stopped.value.kept == stash / Path(MOVED).name and stopped.value.kept.read_bytes() == BODY
    assert steps == [] and not (target.worktree / MOVED).exists()


class _Interrupted(Exception):
    pass


def _interrupt_once(monkeypatch, name: str) -> None:
    """`requirements_stage.<name>` を、最初の 1 回だけ打たずに中断させる。"""
    original = getattr(requirements_stage, name)
    calls = []

    def once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise _Interrupted
        return original(*args, **kwargs)

    monkeypatch.setattr(requirements_stage, name, once)


def test_a_run_interrupted_after_writing_resumes_from_dropping_the_stash(repo, tmp_path, capsys, last_result, monkeypatch):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    _interrupt_once(monkeypatch, "_drop_stash")
    with pytest.raises(_Interrupted):
        entry.progress_main(["move-requirements", tid, "--to", str(wt)])
    capsys.readouterr()
    assert _steps(tid) == ["stashed", "written"]
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY and not (repo / MOVED).exists()
    assert _steps(tid) == ["stashed", "written", "done"]


def test_a_run_interrupted_after_restoring_the_main_directory_ends_as_done(repo, tmp_path, capsys, last_result, monkeypatch):
    tid, wt = _machine(repo, tmp_path, capsys, last_result, tracked=True)
    original = requirements_stage._record_move

    def no_done(place, step):
        if step is MoveStep.DONE:
            raise _Interrupted
        original(place, step)

    monkeypatch.setattr(requirements_stage, "_record_move", no_done)
    with pytest.raises(_Interrupted):
        entry.progress_main(["move-requirements", tid, "--to", str(wt)])
    capsys.readouterr()
    monkeypatch.setattr(requirements_stage, "_record_move", original)
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (repo / MOVED).read_bytes() == OLD and _steps(tid) == ["stashed", "written", "done"]


def test_content_written_to_the_original_name_before_the_restore_is_not_overwritten(repo, tmp_path, capsys, last_result, monkeypatch):
    tid, wt = _machine(repo, tmp_path, capsys, last_result, tracked=True)
    original = requirements_stage._restore_main

    def written_first(place):
        _write(repo, "並行する試行が書いた\n".encode())
        original(place)

    monkeypatch.setattr(requirements_stage, "_restore_main", written_first)
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition"
    assert (repo / MOVED).read_bytes() == "並行する試行が書いた\n".encode()
    assert (wt / MOVED).read_bytes() == BODY
    assert Path(out["items"][-1]["kept"]).resolve() == (wt / MOVED).resolve()


# --- 移送先の確かめ・移送先に結び付けた進捗・失敗の後の戻し（PR 4853 のレビュー r1） ------------------------------


def test_a_directory_that_is_not_a_registered_worktree_root_is_refused_before_any_change(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    stray = tmp_path / "stray"
    stray.mkdir()
    for to in (stray, wt / "issues"):
        code, out = _move(capsys, last_result, tid, to)
        assert code != 0 and out["cause"]["kind"] == "invalid", out
    assert (repo / MOVED).read_bytes() == BODY and not (stray / MOVED).exists() and not _stash(repo, tid).exists()


def test_a_finished_move_is_not_reported_for_a_worktree_made_again_at_the_same_path(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    _move(capsys, last_result, tid, wt)
    _git(repo, "worktree", "remove", "--force", str(wt))
    _git(repo, "worktree", "add", "-q", str(wt), "sprint/x")
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition", out


def test_a_move_interrupted_after_writing_rewrites_from_the_stash_when_the_worktree_was_made_again(
    repo, tmp_path, capsys, last_result, monkeypatch
):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    _interrupt_once(monkeypatch, "_drop_stash")
    with pytest.raises(_Interrupted):
        entry.progress_main(["move-requirements", tid, "--to", str(wt)])
    capsys.readouterr()
    _git(repo, "worktree", "remove", "--force", str(wt))
    _git(repo, "worktree", "add", "-q", str(wt), "sprint/x")
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY and not _stash(repo, tid).exists()


def test_a_cancelled_machine_refuses_the_move_before_touching_the_document(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    command.main(["cancel", tid, "--reason", "やめた"])
    capsys.readouterr()
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "refused", out
    assert (repo / MOVED).read_bytes() == BODY and not _stash(repo, tid).exists()


def test_a_failed_write_puts_the_document_back_and_removes_the_empty_stash(repo, tmp_path, capsys, last_result, monkeypatch):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)

    def refused(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(requirements_stage.worker_paths, "write_file", refused)
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition", out
    assert (repo / MOVED).read_bytes() == BODY and not _stash(repo, tid).exists()


def test_a_link_in_the_worktree_is_not_followed(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    shared = tmp_path / "shared"
    shared.mkdir()
    (wt / "issues").symlink_to(shared)
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition", out
    assert (repo / MOVED).read_bytes() == BODY and not (shared / Path(MOVED).name).exists()


def test_the_new_body_in_the_worktree_is_readable_only_by_the_owner(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result, tracked=True)
    (wt / MOVED).chmod(0o644)
    (repo / MOVED).chmod(0o600)
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).stat().st_mode & 0o077 == 0


def test_an_unchanged_old_version_checked_out_with_crlf_is_replaced(repo, tmp_path, capsys, last_result):
    (repo / ".gitattributes").write_text("*.md text eol=crlf\n")
    _git(repo, "add", ".gitattributes")
    tid, wt = _machine(repo, tmp_path, capsys, last_result, tracked=True)
    assert b"\r\n" in (wt / MOVED).read_bytes()
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY


# --- 登録ごとの識別子・相対の登録・「書いた」からの再開・戻せない失敗（PR 4853 のレビュー r2） -------------------------


def test_the_worktree_id_changes_when_the_worktree_is_made_again_at_the_same_path(repo, tmp_path, capsys, last_result):
    _, wt = _machine(repo, tmp_path, capsys, last_result)
    first = requirements_stage.move_target(repo, wt, [MOVED]).worktree_id
    assert requirements_stage.move_target(repo, wt, [MOVED]).worktree_id == first
    _git(repo, "worktree", "remove", "--force", str(wt))
    _git(repo, "worktree", "add", "-q", str(wt), "sprint/x")
    assert requirements_stage.move_target(repo, wt, [MOVED]).worktree_id != first


def test_a_worktree_registered_with_a_relative_path_is_accepted(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    admin = Path((wt / ".git").read_text(encoding="utf-8").removeprefix("gitdir:").strip())
    (admin / "gitdir").write_text(os.path.relpath(wt / ".git", admin) + "\n", encoding="utf-8")
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY


def test_a_rerun_after_the_written_document_was_removed_stops_without_a_stash(repo, tmp_path, capsys, last_result, monkeypatch):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    _interrupt_once(monkeypatch, "_restore_main")
    with pytest.raises(_Interrupted):
        entry.progress_main(["move-requirements", tid, "--to", str(wt)])
    capsys.readouterr()
    (wt / MOVED).unlink()
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition", out
    assert _steps(tid) == ["stashed", "written"]


def test_a_document_put_back_after_writing_is_moved_again(repo, tmp_path, capsys, last_result, monkeypatch):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    _interrupt_once(monkeypatch, "_drop_stash")
    with pytest.raises(_Interrupted):
        entry.progress_main(["move-requirements", tid, "--to", str(wt)])
    capsys.readouterr()
    (_stash(repo, tid) / Path(MOVED).name).rename(repo / MOVED)
    (wt / MOVED).unlink()
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY and not (repo / MOVED).exists()
    assert _steps(tid)[-1] == "done"


def test_a_busy_store_before_writing_puts_the_document_back(repo, tmp_path, capsys, last_result, monkeypatch):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)

    def busy(place, step):
        raise store.StoreBusy("database is locked")

    monkeypatch.setattr(requirements_stage, "_record_move", busy)
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition", out
    assert (repo / MOVED).read_bytes() == BODY and not _stash(repo, tid).exists()


def test_a_failed_put_back_reports_where_the_document_is_kept(repo, tmp_path, capsys, last_result, monkeypatch):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)

    def refused(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(requirements_stage.worker_paths, "write_file", refused)
    monkeypatch.setattr(requirements_stage, "_unstash", refused)
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition", out
    kept = _stash(repo, tid) / Path(MOVED).name
    assert Path(out["items"][-1]["kept"]).resolve() == kept.resolve() and kept.read_bytes() == BODY


# --- 戻した本文からの再開・本文の場所の確かめ・識別子のファイルの失敗（PR 4853 のレビュー r3） -----------------------


def _refused(*args, **kwargs):
    raise PermissionError(13, "Permission denied")


@pytest.mark.parametrize("tracked", [False, True])
def test_a_document_put_back_by_a_failed_rewrite_elsewhere_is_moved_again_to_the_first_worktree(
    repo, tmp_path, capsys, last_result, monkeypatch, tracked
):
    tid, wt = _machine(repo, tmp_path, capsys, last_result, tracked=tracked)
    other = tmp_path / "wt2"
    _git(repo, "worktree", "add", "-q", "-b", "sprint/y", str(other))
    _interrupt_once(monkeypatch, "_drop_stash")
    with pytest.raises(_Interrupted):
        entry.progress_main(["move-requirements", tid, "--to", str(wt)])
    capsys.readouterr()
    with monkeypatch.context() as m:
        m.setattr(requirements_stage.worker_paths, "write_file", _refused)
        code, out = _move(capsys, last_result, tid, other)
    assert code != 0 and (repo / MOVED).read_bytes() == BODY and not _stash(repo, tid).exists(), out
    code, out = _move(capsys, last_result, tid, wt)
    assert code == 0, out
    assert (wt / MOVED).read_bytes() == BODY and _steps(tid)[-1] == "done"
    assert (repo / MOVED).read_bytes() == OLD if tracked else not (repo / MOVED).exists()


def test_a_busy_store_after_restoring_the_old_version_reports_the_worktree_as_the_place_of_the_document(
    repo, tmp_path, capsys, last_result, monkeypatch
):
    tid, wt = _machine(repo, tmp_path, capsys, last_result, tracked=True)
    original = requirements_stage._record_move

    def busy_done(place, step):
        if step is MoveStep.DONE:
            raise store.StoreBusy("database is locked")
        original(place, step)

    monkeypatch.setattr(requirements_stage, "_record_move", busy_done)
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition", out
    assert (repo / MOVED).read_bytes() == OLD
    assert Path(out["items"][-1]["kept"]).resolve() == (wt / MOVED).resolve()


def _registered_without_git(repo: Path, tmp_path: Path, capsys, last_result, monkeypatch) -> tuple[str, str, Path]:
    """要求仕様書を記録したステートマシンと、`git worktree add` を打たずに linked worktree の管理領域を返すようにしたディレクトリ。"""
    path = _doc(repo)
    _, made = _new(capsys, last_result, "s1", "--requirements", str(_output(tmp_path, [path])))
    wt = tmp_path / "wt"
    wt.mkdir()
    main, layout_of = git_layout.layout_of(repo), git_layout.layout_of
    linked = git_layout.GitLayout(main.common / "worktrees" / "wt", main.common)
    monkeypatch.setattr(git_layout, "layout_of", lambda root: linked if Path(root).resolve() == wt.resolve() else layout_of(root))
    return path, made["metrics"]["machine_id"], wt


def test_an_unusable_registration_file_stops_with_a_reason_before_any_change(repo, tmp_path, capsys, last_result, monkeypatch):
    path, tid, wt = _registered_without_git(repo, tmp_path, capsys, last_result, monkeypatch)
    monkeypatch.setattr(requirements_stage, "_links_back", lambda gitdir, worktree: True)
    monkeypatch.setattr(requirements_stage, "_registration_id", _refused)
    code, out = _move(capsys, last_result, tid, wt)
    assert code != 0 and out["cause"]["kind"] == "precondition", out
    assert (repo / path).read_bytes() == BODY and not _stash(repo, tid).exists()


def test_a_failed_write_of_the_registration_draft_leaves_no_draft(tmp_path, monkeypatch):
    original = Path.write_text

    def half_written(self, *args, **kwargs):
        if self.name.startswith(f"{requirements_stage.REGISTRATION}."):
            self.touch()
            raise OSError(28, "No space left on device")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", half_written)
    with pytest.raises(OSError):
        requirements_stage._registration_id(tmp_path)
    assert not list(tmp_path.glob(f"{requirements_stage.REGISTRATION}*"))


# --- 登録の読み取りの失敗・書いた後の本文の場所の確かめ（PR 4853 のレビュー r1-2・r1-5） ---------------------------


def test_links_back_tells_an_unregistered_worktree_from_an_unreadable_registration(tmp_path):
    gitdir, worktree = tmp_path / "admin", tmp_path / "wt"
    gitdir.mkdir()
    worktree.mkdir()
    assert requirements_stage._links_back(gitdir, worktree) is False
    (gitdir / "gitdir").mkdir()
    with pytest.raises(OSError):
        requirements_stage._links_back(gitdir, worktree)


def test_an_unreadable_registration_stops_as_a_precondition_and_keeps_the_original(tmp_path, monkeypatch):
    # 子プロセスを起動しない: .git の構造を一時ディレクトリに作り、記録した要求仕様書を move_requirements へ直接渡す
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    wt, admin = tmp_path / "wt", main / ".git" / "worktrees" / "wt"
    _linked(wt, admin, main / ".git")
    (admin / "gitdir").mkdir()
    (main / MOVED).parent.mkdir(parents=True)
    (main / MOVED).write_bytes(BODY)
    docs = [{"path": MOVED, "sha256": hashlib.sha256(BODY).hexdigest()}]
    monkeypatch.setattr(requirements_stage, "_machine_context", lambda st, machine_id: {requirements_stage.DOCS: docs})
    monkeypatch.setattr(requirements_stage, "requirements_root", lambda cwd: main.resolve())
    out = requirements_stage.move_requirements(argparse.Namespace(machine_id="m", to=wt), tmp_path, None)
    assert out["cause"]["kind"] == "precondition", out
    assert (main / MOVED).read_bytes() == BODY and not list((main / MOVED).parent.glob(f"{requirements_stage.STASH_PREFIX}*"))


def test_a_shared_parent_in_the_worktree_is_refused_before_reading_or_writing(tmp_path):
    main_dir, stash_dir, wt = tmp_path / "main", tmp_path / "stash", tmp_path / "wt"
    for d in (main_dir, stash_dir, wt / Path(MOVED).parent):
        d.mkdir(parents=True)
    (wt / Path(MOVED).parent).chmod(0o777)  # ほかの利用者が名前を作り・差し替えられる親
    target = requirements_stage.MoveTarget(main_dir, tmp_path, wt, f"{wt}#x", (MOVED,))
    with requirements_stage.worker_paths.open_workdir(main_dir) as main, requirements_stage.worker_paths.open_workdir(stash_dir) as stash:
        place = requirements_stage._Place(None, "m", MOVED, hashlib.sha256(BODY).hexdigest(), target, main, stash)
        with pytest.raises(requirements_stage.worker_paths.EntryUnsafe):
            requirements_stage._write_worktree(place, BODY)
    assert not (wt / MOVED).exists()


@pytest.mark.parametrize(("body", "found"), [(BODY, True), (b"# edited\n", False)])
def test_the_place_after_writing_is_reported_only_where_the_recorded_content_is(tmp_path, body, found):
    main_dir, stash_dir, wt = tmp_path / "main", tmp_path / "stash", tmp_path / "wt"
    for d in (main_dir, stash_dir, wt / Path(MOVED).parent):
        d.mkdir(parents=True)
    (wt / MOVED).write_bytes(body)
    target = requirements_stage.MoveTarget(main_dir, tmp_path, wt, f"{wt}#x", (MOVED,))
    with requirements_stage.worker_paths.open_workdir(main_dir) as main, requirements_stage.worker_paths.open_workdir(stash_dir) as stash:
        place = requirements_stage._Place(None, "m", MOVED, hashlib.sha256(BODY).hexdigest(), target, main, stash)
        assert requirements_stage._held_at(place) is None
        assert requirements_stage._written_at(place) == ((wt / MOVED) if found else None)


@pytest.mark.parametrize(("held", "expected"), [({}, "derived"), ({"run": "0123456789ab"}, "0123456789ab")])
def test_the_input_context_gives_the_run_also_to_an_old_machine(held: dict, expected: str) -> None:
    # 工程の任意の入力 `run` は、値を持たない旧いステートマシンでも ID から導いた同じ値になる（#4735 の決定 10）
    from ndf.progress.run_view import View

    view = View("m-1", 1, None, {"context": {"issues": [7], **held}}, [])  # type: ignore[arg-type]
    want = requirements_stage.run_mark("m-1") if expected == "derived" else expected
    assert view.input_context()["run"] == want and view.input_context()["issues"] == [7]
