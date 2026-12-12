"""設計承認ゲートの変更要求の指摘が、やり直しの文書を直す worker の起動指示に届く（#4431 の受け入れ条件 1・2・4・5）。

変更要求を記録したステートマシンを偽の作業で `next` し、やり直しの作業（プラン）の呼び出し（`StageRun`）を捕まえる。捕まえた呼び出しから、
本物の `invoke.plan_path`（プランと `values.json` と指摘ファイルを書く）と `entry.work_prompt`・`entry.work_argv`（worker の起動指示と引数）で
組み、worker が読む起動指示そのものを確かめる。
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import strategy_fixture
from result_json import last_result

from ndf.contracts import worker_kinds, worker_paths
from ndf.progress import command, invoke, issue_values, records, run
from ndf.progress.gate import entry

ISSUE = 4431
PROJECT = {"branch_strategy": strategy_fixture.section("web-develop"), "ci": {"required_checks": ["test"]}}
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

    def __init__(self, repo: Path) -> None:
        self.values = lanes.values(repo, "sprint/s1")
        self.runs: list[tuple[invoke.StageRun, Path]] = []

    def __call__(self, r, cwd, work_dir, answer):
        self.runs.append((r, work_dir))
        return lanes.ok_result(r, self.values)


@pytest.fixture
def env(repo, monkeypatch):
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


def _documentation_after_request_changes(repo, st, env, capsys, tmp_path) -> str:
    """`documentation` のモードで工程「設計」の承認ゲートへ進め、変更要求を記録して `next` を 1 回打つ。"""
    code = command.main(["new", "s1", "--mode", "documentation", "--issues", str(ISSUE)])
    tid = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    assert code == 0
    for _ in range(8):
        out = lanes.turn(st, tid, repo, env.env)
        if out["status"] == "gate":
            break
    assert out["status"] == "gate" and out["metrics"]["stage"] == "設計"
    notes = tmp_path / "notes.md"
    notes.write_text(NOTES, encoding="utf-8")
    lanes.answer(st, tid, "設計", "request_changes", "人が回答した", notes)
    env.fake.runs.clear()
    lanes.turn(st, tid, repo, env.env)
    return tid


@pytest.fixture(autouse=True)
def _project_and_remote(repo, monkeypatch):
    """プランの差し込み（ブランチ戦略の設定とリモートの名前）を、設定ファイルの無い試験のリポジトリでも決める。"""
    monkeypatch.setattr(invoke, "_project", lambda location: PROJECT)
    monkeypatch.setattr(issue_values, "issue_text", lambda location, n, repo=None: (f"#{n} の題", f"#{n} の本文"))
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "https://github.com/o/r.git"], check=True)


def _design_prompt(env, repo) -> tuple[str, list[str], Path]:
    """やり直しの設計の worker（テンプレート `design` のステップ `design`）の起動指示と `ndf worker run` の引数と保存先。"""
    (r, work_dir) = next((r, w) for r, w in env.fake.runs if r.step == "design")
    assert r.notes is not None
    invoke.plan_path(r, work_dir, repo)
    saved = worker_kinds.read_values(work_dir)
    assert saved is not None
    paths = worker_paths.report_paths(work_dir, "design", resolve=False)
    prompt = entry.work_prompt("design", saved, repo, paths)
    return prompt, entry.work_argv("design", work_dir, repo), work_dir


def test_the_design_worker_after_a_change_request_gets_the_notes_file_in_its_inputs(repo, st, env, capsys, tmp_path):
    # 受け入れ条件 1・5: documentation の工程「設計」の承認ゲートの変更要求の後、設計の worker の入力の欄に指摘ファイルのパスがある
    _documentation_after_request_changes(repo, st, env, capsys, tmp_path)
    prompt, argv, work_dir = _design_prompt(env, repo)
    found = re.search(r"^- change_request: (.+)$", prompt, re.M)
    assert found is not None, prompt
    path = Path(json.loads(found.group(1)))
    assert path.parent == work_dir and path.name == "change-request.md"
    assert path.read_text(encoding="utf-8") == NOTES
