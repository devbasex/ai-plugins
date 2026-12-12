"""設計承認ゲートの変更要求の指摘が、やり直しの文書を直す worker の起動指示に届く（#4431 の受け入れ条件 1・2・4・5）。

変更要求を記録したステートマシンを偽の作業で `next` し、やり直しの作業（プラン）の呼び出し（`StageRun`）を捕まえる。捕まえた呼び出しから、
本物の `invoke.plan_path`（プランと `values.json` と指摘ファイルを書く）と `entry.work_prompt`・`entry.work_argv`（worker の起動指示と引数）で
組み、worker が読む起動指示そのものを確かめる。
"""

from __future__ import annotations

import importlib.util
import json
import re
import shlex
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import sprint_fixture
import strategy_fixture
from result_json import last_result

from ndf import contracts
from ndf.contracts import worker_kinds, worker_paths
from ndf.core import worker
from ndf.progress import command, gate, invoke, issue_values, plan_runs, records, run, stages
from ndf.progress.gate import entry

ISSUE = 4431
PROJECT = {"branch_strategy": strategy_fixture.section("web-develop"), "ci": {"required_checks": ["test"]}}
UNITS = {
    "head": "a" * 40,
    "branch": "sprint/s1",
    "issues": [ISSUE],
    "handling": {},
    "omitted": [],
    "limits": {},
    "criteria": {},
    "units": [],
}
NOTES = "セクション 2 の根拠が足りない。\n決定 3 を見送りにする。\n"


def _load_lanes():
    spec = importlib.util.spec_from_file_location("lanes", Path(__file__).with_name("lanes.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lanes = _load_lanes()


class Capture:
    """作業の偽物。呼び出し（`StageRun`）を残し、結果は定義した出力を持つ ok を返す。"""

    REVIEWED = {"repo": "o/r", "pr": 7, "head": "a" * 40, "base": "b" * 40}

    def __init__(self, repo: Path) -> None:
        # 設計 PR のレビューのステップの出力 `reviewed` と `design_units` は、ほかのステップの値と同じく定義した出力として返す
        self.values = {**lanes.values(repo, "sprint/s1"), "reviewed": self.REVIEWED, "design_units": UNITS}
        self.runs: list[tuple[invoke.StageRun, Path]] = []

    def __call__(self, r, cwd, work_dir, answer):
        self.runs.append((r, work_dir))
        return lanes.ok_result(r, self.values)


@pytest.fixture
def env(repo, monkeypatch, _project_and_remote):
    monkeypatch.setattr(records, "pr_tables", lambda v, cwd: [])
    fake = Capture(repo)
    e = run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=fake,
        prepare=lambda r, work_dir, cwd: None,
        records=lambda cwd: SimpleNamespace(read=lambda n: "本文\n", write=lambda n, b: None),
        sleep=lambda s: None,
    )
    return SimpleNamespace(env=e, fake=fake)


@pytest.fixture
def _project_and_remote(repo, monkeypatch):
    """プランの差し込み（ブランチ戦略の設定・リモートの名前・Issue の本文）を、設定ファイルとネットワークの無い試験のリポジトリでも決める。"""
    monkeypatch.setattr(invoke, "_project", lambda location: PROJECT)
    sprint_fixture.with_design_pr_base(monkeypatch)
    monkeypatch.setattr(issue_values, "issue_text", lambda location, n, repo=None: (f"#{n} の題", f"#{n} の本文"))
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/o/r.git"], check=True)


def _request_changes(st, tid: str, stage: str, notes: Path) -> None:
    """待っている承認ゲートへ、指摘ファイル付きの変更要求を回答する。設計 PR の今の対象は、レビューした対象と同じものを返す。"""
    q = gate.waiting(run.read(st, tid))
    reviewed = Capture.REVIEWED

    def observe(q, *, material=True, config=False):
        return gate.Target(reviewed["head"], None, reviewed["repo"], reviewed["pr"], reviewed["base"], False)

    gate.answer(
        st,
        tid,
        gate.Answer(q.id, "request_changes", "人が回答した", "human:test", "k-change", Path(notes), gate.Target(reviewed["head"])),
        observe,
    )


def _after_request_changes(repo, st, env, capsys, tmp_path, mode: str, stage: str) -> None:
    """`mode` で承認ゲート（工程 `stage`）まで進め、変更要求を記録して `next` を 1 回打つ。やり直しの呼び出しは `env.fake.runs` に残る。"""
    code = command.main(["new", "s1", "--mode", mode, "--issues", str(ISSUE)])
    tid = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    assert code == 0
    for _ in range(12):
        out = lanes.turn(st, tid, repo, env.env)
        if out["status"] == "gate":
            break
    assert out["status"] == "gate" and out["metrics"]["stage"] == stage, out
    notes = tmp_path / "notes.md"
    notes.write_text(NOTES, encoding="utf-8")
    _request_changes(st, tid, stage, notes)
    env.fake.runs.clear()
    lanes.turn(st, tid, repo, env.env)


def _plan_of(env, repo, step: str, *, notes: bool = True) -> tuple[invoke.StageRun, Path]:
    """ステップ `step` の呼び出しから、本物の `invoke.plan_path` でプランと `values.json`・指摘ファイルを保存先へ書く。"""
    (r, work_dir) = next((r, w) for r, w in env.fake.runs if r.step == step)
    assert (r.notes is not None) == notes
    invoke.plan_path(r, work_dir, repo)
    return r, work_dir


def _prompt_and_argv(kind: str, work_dir: Path, repo) -> tuple[str, list[str]]:
    """`ndf answer work` が `values.json` から組んで `ndf worker run` へ渡す、worker の起動指示と引数（置き換えの直前に読む）。"""
    seen: dict = {}

    def exec_(exe, argv):
        seen["argv"] = argv
        seen["prompt"] = Path(argv[argv.index("--prompt-file") + 1]).read_text(encoding="utf-8")

    assert entry._cmd_work(["--state-dir", str(work_dir), "--cwd", str(repo), kind], exec_) == 0
    run_at = seen["argv"].index("run")
    return seen["prompt"], seen["argv"][run_at:]


def _lines(prompt: str) -> list[str]:
    return prompt.splitlines()


def _notes_path(prompt: str) -> Path:
    found = re.search(r"^- change_request: (.+)$", prompt, re.M)
    assert found is not None, prompt
    return Path(json.loads(found.group(1)))


def test_the_design_worker_after_a_change_request_gets_the_notes_file_in_its_inputs(repo, st, env, capsys, tmp_path):
    # 受け入れ条件 1・5: documentation の工程「設計」の承認ゲートの変更要求の後、設計の worker の入力の欄に指摘ファイルのパスがある
    _after_request_changes(repo, st, env, capsys, tmp_path, "documentation", "設計")
    _, work_dir = _plan_of(env, repo, "design")
    prompt, _ = _prompt_and_argv("design", work_dir, repo)
    path = _notes_path(prompt)
    # 指摘ファイルは values.json と同じ保存先にあり、中身は指摘の本文と同じ（所有者だけが読める）
    assert path.parent == work_dir and path.name == "change-request.md"
    assert path.read_text(encoding="utf-8") == NOTES
    assert path.stat().st_mode & 0o077 == 0
    assert (work_dir / worker_kinds.VALUES_FILE).is_file()


def test_the_prompt_tells_to_read_the_notes_right_after_the_input_and_records_the_outcome(repo, st, env, capsys, tmp_path):
    # 受け入れ条件 1: 入力の行の直後に読む指示があり、結果のコントラクト（outputs の行と --require-output）に change_request がある
    _after_request_changes(repo, st, env, capsys, tmp_path, "documentation", "設計")
    _, work_dir = _plan_of(env, repo, "design")
    prompt, argv = _prompt_and_argv("design", work_dir, repo)
    lines = _lines(prompt)
    at = next(i for i, line in enumerate(lines) if line.startswith("- change_request: "))
    note = worker_kinds.work_kinds()["design"]["when_input"]["change_request"]["note"]
    assert lines[at + 1] == note
    assert "outputs.change_request" in note and "precondition" in note
    assert "結果ファイルに必ず入れる outputs: change_request" in prompt
    # 結果の見本は、指摘ごとの項目と、見送りの理由を持つ実際の形を示す
    at = next(i for i, line in enumerate(lines) if line.startswith("見本: "))
    # 指摘の引用はシェルのコマンドに書かず、所有者だけが読める用意済みの空のファイルから標準入力で渡す
    sample = shlex.split(lines[at])
    given = Path(sample[-1])
    assert sample[sample.index("--outputs") + 1] == "-" and sample[-2] == "<" and "finding" not in lines[at]
    assert given.parent == work_dir and given.read_text(encoding="utf-8") == "" and given.stat().st_mode & 0o077 == 0
    assert str(given) in lines[at + 2] and "<<" not in prompt
    # Tool の入力は会話の記録に残るので、秘密の値を書き写さないよう指示する
    assert "書き写さず" in lines[at + 2]
    items = json.loads(lines[at + 1].removeprefix("outputs の値の形: "))["change_request"]["items"]
    assert [set(i) for i in items] == [{"finding", "outcome"}, {"finding", "outcome", "reason"}]
    assert [i["outcome"] for i in items] == ["fixed", "deferred"]
    assert argv[argv.index("--require-output") + 1] == "change_request"
    assert worker._parser().parse_args(argv).require_output == ["change_request"]


def test_the_design_check_fix_after_a_change_request_gets_the_notes_file(repo, st, env, capsys, tmp_path):
    # 受け入れ条件 2: standard の工程「ドキュメントレビュー」の変更要求の後、設計の検査の直しの起動指示に指摘が入る
    _after_request_changes(repo, st, env, capsys, tmp_path, "standard", "ドキュメントレビュー")
    _, work_dir = _plan_of(env, repo, "design-pr-review")
    # 同じ工程の cross-review へは、指摘の項目を持つ findings.json で渡る
    items = json.loads((work_dir / plan_runs.FINDINGS_FILE).read_text(encoding="utf-8"))["items"]
    assert len(items) == 1 and items[0]["text"].startswith(NOTES.rstrip())
    prompt, argv = _prompt_and_argv("design-check-fix", work_dir, repo)
    assert _notes_path(prompt).read_text(encoding="utf-8") == NOTES
    assert "outputs.change_request" in prompt
    assert argv[argv.index("--require-output") + 1] == "change_request"


@pytest.mark.parametrize(("mode", "stage", "step", "kind"), [
    ("documentation", "設計", "design", "design"),
    ("standard", "ドキュメントレビュー", "design-pr-review", "design-check-fix"),
])  # fmt: skip
def test_a_start_without_notes_gets_the_same_prompt_and_argv_as_before(repo, st, env, capsys, tmp_path, mode, stage, step, kind):
    # 受け入れ条件 4: 指摘の無い起動（初回と、変更要求の無い世代での retry）の起動指示と引数は、指摘の欄もコントラクトの足しも持たない
    code = command.main(["new", "s1", "--mode", mode, "--issues", str(ISSUE)])
    tid = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    assert code == 0
    for _ in range(12):
        if lanes.turn(st, tid, repo, env.env)["status"] == "gate":
            break
    first, work_dir = _plan_of(env, repo, step, notes=False)
    prompt, argv = _prompt_and_argv(kind, work_dir, repo)
    assert not (work_dir / "change-request.md").exists()
    assert "change_request" not in prompt and "outputs.change_request" not in prompt
    assert "結果ファイルに必ず入れる outputs: 無し" in prompt
    assert "--require-output" not in argv
    # 変更要求の無い世代の retry（同じ保存先の再実行）も同じ。前の試行が指摘ファイルを残していても、指摘ファイルと入力は残らない
    (work_dir / "change-request.md").write_text("前の試行の指摘", encoding="utf-8")
    left = worker_paths.outputs_file(work_dir / f"{kind}{worker_paths.RESULT_SUFFIX}")
    left.write_text("前の試行の記録", encoding="utf-8")
    invoke.plan_path(replace(first, retries=1), work_dir, repo)
    again, argv_again = _prompt_and_argv(kind, work_dir, repo)
    assert again == prompt and argv_again == argv
    assert not (work_dir / "change-request.md").exists() and not left.exists()


def test_input_notes_returns_the_item_only_when_the_input_has_a_value():
    # 値のある入力の項目だけを返す。値が無いか空なら空の並び
    got = worker_kinds.input_notes("design", {}, {"change_request": "/w/change-request.md"})
    assert [(n.name, list(n.outputs)) for n in got] == [("change_request", ["change_request"])]
    assert worker_kinds.input_notes("design", {}, {}) == [] and worker_kinds.input_notes("design", {}, {"change_request": ""}) == []
    assert worker_kinds.input_notes("fix", {}, {"change_request": "/w/change-request.md"}) == []


@pytest.mark.parametrize(
    "item",
    [{"note": 1, "outputs": {"x": 1}}, {"note": "文", "outputs": "x"}, {"note": "文", "outputs": ["x"]}, {"outputs": {"x": 1}}, "文"],
)
def test_input_notes_refuses_a_wrongly_shaped_definition(monkeypatch, item):
    kinds = {**worker_kinds.work_kinds()}
    kinds["design"] = {**kinds["design"], "when_input": {"change_request": item}}
    monkeypatch.setattr(worker_kinds, "work_kinds", lambda: kinds)
    with pytest.raises(contracts.ContractError):
        worker_kinds.input_notes("design", {}, {"change_request": "/w/c.md"})


def test_input_notes_refuses_a_name_that_is_not_an_optional_input(monkeypatch):
    kinds = {**worker_kinds.work_kinds()}
    kinds["design"] = {**kinds["design"], "when_input": {"issues": {"note": "文", "outputs": {}}}}
    monkeypatch.setattr(worker_kinds, "work_kinds", lambda: kinds)
    with pytest.raises(contracts.ContractError):
        worker_kinds.input_notes("design", {}, {"issues": [1]})


def test_the_notes_file_is_not_written_through_a_link(tmp_path):
    # 保存先の指摘ファイルがリンクなら、リンクの先を書き換えずに上げる
    elsewhere = tmp_path / "elsewhere.md"
    elsewhere.write_text("別のファイル", encoding="utf-8")
    work_dir = tmp_path / "w"
    work_dir.mkdir()
    (work_dir / "change-request.md").symlink_to(elsewhere)
    r = invoke.StageRun(invoke.PLAN, "design", {}, (), "none", "design", notes=NOTES)
    with worker_paths.open_or_create(work_dir) as wd, pytest.raises((OSError, worker_paths.EntryError)):
        plan_runs.write_change_request(r, wd)
    assert elsewhere.read_text(encoding="utf-8") == "別のファイル"


def test_the_files_holding_the_notes_drop_the_permissions_of_the_existing_files(tmp_path):
    # 読み取り権限が広がったファイル（0644）を上書きしても、指摘の本文は所有者だけが読める
    step = stages.CARRIED_STEPS[stages.REVIEWED_KEY]
    r = invoke.StageRun(invoke.PLAN, step, {}, (), "none", step, notes=NOTES)
    files = [tmp_path / plan_runs.CHANGE_REQUEST_FILE, tmp_path / plan_runs.FINDINGS_FILE]
    for path in files:
        path.write_text("前の試行", encoding="utf-8")
        path.chmod(0o644)
    with worker_paths.open_or_create(tmp_path) as wd:
        plan_runs.write_change_request(r, wd)
        plan_runs.write_findings(step, r, wd)
    assert [path.stat().st_mode & 0o777 for path in files] == [0o600, 0o600]
    assert all("前の試行" not in path.read_text(encoding="utf-8") for path in files)
