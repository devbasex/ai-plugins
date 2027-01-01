"""`ndf run` の人が読む文の Issue の番号（#7150）: 管理先が Redmine ならチケットを `#R番号`、GitHub の PR を `#番号` と書き、
管理先が GitHub ならどちらも `#番号` のまま書く。番号の引数はどの書き方も同じチケットと読み、機械が読む `name` の形は変えない。"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from ndf import identity
from ndf.adapters import claude
from ndf.domains.run import account, advance, ai, children, flow, gate, issues, quickfix, record, scratch, start_conditions
from ndf.domains.run import cli as run_cli
from ndf.domains.run.outside import ANSWER_SCHEMA

from .test_run import Fake, Hub, _with_phase
from .test_run_redmine import RedmineFake
from .test_run_redmine import redmine_repo as redmine_repo  # `held` が名前で引く fixture

Held = Callable[[bool], Fake]
Told = Callable[[], tuple[dict[str, Any], str]]
TRACKERS = pytest.mark.parametrize(("tracked", "name"), [(True, "#R7"), (False, "#7")], ids=["redmine", "github"])


@pytest.fixture
def held(repo: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Held:
    """マージの前に承認を待つ Issue 7 を持つリポジトリにする。`tracked` なら管理先を Redmine にする。外との境はすべて偽物。"""

    def make(tracked: bool) -> Fake:
        _with_phase(repo, "initial")
        if tracked:
            request.getfixturevalue("redmine_repo")
        outside = (RedmineFake if tracked else Fake)(repo)
        monkeypatch.setattr(outside, "approval_required", lambda number: f"ラベル `{issues.APPROVAL_LABEL}` による指定")
        _stub_edges(repo, monkeypatch, outside)
        return outside

    return make


def _stub_edges(repo: Path, monkeypatch: pytest.MonkeyPatch, outside: Fake) -> None:
    monkeypatch.chdir(repo)
    monkeypatch.delenv(identity.env_name("ask-screen"), raising=False)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({}))


@pytest.fixture
def told(capsys: pytest.CaptureFixture[str]) -> Told:
    """直前の `ndf run` の結果 JSON と標準エラー。"""

    def read() -> tuple[dict[str, Any], str]:
        got = capsys.readouterr()
        return json.loads(got.out.strip().splitlines()[-1]), got.err

    return read


@TRACKERS
def test_進行と承認の文は_チケットを管理先の形で_PR_を番号だけで書く(repo: Path, held: Held, told: Told, tracked: bool, name: str) -> None:
    outside = held(tracked)
    assert run_cli.main(["7"]) != 0
    out, err = told()
    item = out["items"][0]
    assert (item["name"], item["result"], item["pr"]) == ("#7", "waiting", 70)  # 機械が読む値は管理先によらない
    question = json.dumps(item["ask"], ensure_ascii=False)
    assert f"{name} の" in question and "PR #70" in question
    assert f"\n{name} PR #70 を出した" in f"\n{err}"
    assert outside.prompts and f"# Issue {name}: " in outside.prompts[0]


@TRACKERS
def test_回答を待っていない_Issue_を断る文は_チケットを管理先の形で書く(
    repo: Path, held: Held, capsys: pytest.CaptureFixture[str], tracked: bool, name: str
) -> None:
    held(tracked)
    with pytest.raises(SystemExit):
        run_cli.main(["7", "--approve"])
    assert f"Issue がある: {name}\n" in capsys.readouterr().err


@pytest.mark.parametrize("ref", ["7", "#7", "#R7", "redmine#7", "R#7"])
def test_番号の引数は_どの書き方でも同じチケットとして流れる(repo: Path, held: Held, told: Told, ref: str) -> None:
    held(True)
    run_cli.main(["7"])
    told()
    assert run_cli.main([ref, "--approve"]) == 0
    out, _err = told()
    assert [(i["name"], i["result"], i["pr"]) for i in out["items"]] == [("#7", "done", 70)]


@TRACKERS
def test_前の回の子が別のホストに残る止まりの理由は_チケットを管理先の形で書く(repo: Path, held: Held, tracked: bool, name: str) -> None:
    held(tracked)
    folder = repo / ".ndf/run"
    left = children.issue_folder(folder, 7) / f"1{children.SUFFIX}"
    left.parent.mkdir(parents=True)
    left.write_text(json.dumps({"pid": 1, "host": "other", "machine": "other", "start": None}))
    with pytest.raises(children.Refused, match=rf"^{name} の"):
        children.stop_recorded(folder, 7)


def test_即時修正の_PR_は_Redmine_のリポジトリでも番号だけで書く(repo: Path, held: Held, capsys: pytest.CaptureFixture[str]) -> None:
    outside = held(True)
    job = flow.Job.open(70, repo / ".ndf/run", repo, outside)
    job.data[record.QUICK_FIX] = {}
    assert quickfix.is_fix(job.data)
    job.say("を流す")
    assert capsys.readouterr().err == "#70 を流す\n"


def test_クラウド検証環境の確認の材料は_渡された形で_Issue_の番号を書く() -> None:
    body = "## 着手の条件\n\n- [x] check: qa: 一覧を見る\n- check: qa: 保存を見る\n\n## 確かめの結果\n\n- 通った\n"
    material = {"risks": [gate.NO_RISK], "recommend": {"choice": "approve"}}
    got = gate.with_staging(material, [{"number": 7, "body": body}], lambda n: f"#R{n}")
    assert got["staging_checks"] == {
        "done": ["#R7: check: qa: 一覧を見る"],
        "left": ["#R7: check: qa: 保存を見る"],
        "evidence": ["#R7: - 通った"],
    }
    assert got["risks"] == ["クラウド検証環境で確かめていない: #R7: check: qa: 保存を見る"]


def test_呼び名を分ける前の_Issue_の本文の行も_今までどおり読める() -> None:
    body = "## 着手の条件\n\n- [x] check: qa: 検証環境で一覧を見る\n- check: qa: 検証環境で保存を見る\n- human: 検証環境の画面の色を見る\n"
    body += "\n## 確かめの結果\n\n- 検証環境で通った\n"
    assert gate.staging_rows([{"number": 7, "body": body}], lambda n: f"#{n}") == (
        ["#7: check: qa: 検証環境で一覧を見る"],
        ["#7: check: qa: 検証環境で保存を見る", "#7: human: 検証環境の画面の色を見る"],
        ["#7: - 検証環境で通った"],
    )
    assert start_conditions.unchecked_texts(body, (start_conditions.HUMAN,)) == ["human: 検証環境の画面の色を見る"]


@pytest.mark.parametrize("tracked", [True, False], ids=["redmine", "github"])
def test_AI_へ渡す文に番号の書き方の決まりが入るのは_管理先が_Redmine_のときだけ(
    repo: Path, monkeypatch: pytest.MonkeyPatch, held: Held, tracked: bool
) -> None:
    held(tracked)
    sent: list[str] = []
    answer = {"summary": "s", "pr_title": "t", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}

    def call(argv: Any, *args: Any, **kwargs: Any) -> claude.ClaudeReply:
        sent.append(repr((argv, args, kwargs)))
        return claude.ClaudeReply(True, answer, "{}", 0.0)

    monkeypatch.setattr(account, "pick_account", lambda *a, **k: None)
    monkeypatch.setattr(claude, "call_claude", call)
    ai.call_ai("指示の本文", repo, 60, ANSWER_SCHEMA, ai.Launch(None, "Read"))
    assert "指示の本文" in sent[0] and ("`#R番号`" in sent[0]) is tracked


@TRACKERS
def test_一時領域を消せない知らせは_チケットを管理先の形で書く(
    repo: Path, monkeypatch: pytest.MonkeyPatch, held: Held, capsys: pytest.CaptureFixture[str], tracked: bool, name: str
) -> None:
    held(tracked)
    made = scratch.create_scratch(repo / ".ndf/run", 7)
    with monkeypatch.context() as patched:
        patched.setattr(scratch, "remove_scratch", lambda *_: False)
        scratch.close_scratch(made)
    scratch.remove_scratch(made)
    assert capsys.readouterr().err.startswith(f"{name} の一時領域")
