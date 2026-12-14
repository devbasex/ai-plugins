"""MVV 判定のエントリポイント（`ndf records mvv gate`。#3959）。判定の入力の形・`--expect-pr`。

判定そのもの（進め方と区分で省くか・材料・記録）は `test_mvv_gate` が確かめる。ここは判定に渡る入力を誰がどの形で組むかを確かめる。
"""

from __future__ import annotations

import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.core import merge_approval, places
from ndf.domains.records import cli, mvv_gate
from ndf.domains.records import mvv_material_decide as mm

from . import test_mvv_gate as base
from ._mvv_gate_records import failures as _failures
from .test_mvv_gate import DOCS, FOLLOW, HEAD, SHA, Ask, Hub, _hub, _stopped

# 設計のブランチの作業場所と、PR のコメントへ書く判定の記録（`test_mvv_gate` の fixture）
repo = base.repo
notes = base.notes


# --- 判定の入力（環境変数 NDF_STAGE_INPUT） ---


def _judge_inputs(repo: Path, **context: Any) -> dict[str, Any]:
    """環境変数 NDF_STAGE_INPUT に入れる判定の入力（平らな object）。"""
    return {"issues": [3959], "worktree": str(repo), "mode": "standard", "pace": "fast", "mvv_ref": SHA, "design_pr": 9, **context}


def test_the_flat_plan_input_keeps_todays_outcome(repo: Path, notes: list[tuple[int, str]]) -> None:
    # 平らな入力で、今の形の mvv_gate を返す（fast で検査を通り「従う」で、保留が無ければ省く）
    out = mvv_gate.gate(repo, "design", _judge_inputs(repo), _hub(5, DOCS), Ask(FOLLOW))
    assert (out["gate"], out["skip"], out["why"], out["verdict"]["verdict"], out["head"]) == ("design", True, [], "follow", HEAD)
    assert [n for n, _ in notes] == [5]


def test_no_skip_keeps_the_gate_and_writes_no_approval_trail(repo: Path, notes: list[tuple[int, str]]) -> None:
    # #4520: 承認でない回答が残る工程の判定は、省ける判定でも省かず、承認の証跡の行を書かない
    out = mvv_gate.gate(repo, "design", {**_judge_inputs(repo), mvv_gate.NO_SKIP: True}, _hub(5, DOCS), Ask(FOLLOW))
    assert (out["skip"], out["why"]) == (False, [mvv_gate.OBJECTION_KEPT]) and "target" not in out
    ((_, text),) = notes
    assert merge_approval.MERGE_MARK not in text


def _cli_gate(repo: Path, capsys: pytest.CaptureFixture[str], gate_name: str, *extra: str) -> dict[str, Any]:
    cli.main(["--cwd", str(repo), "mvv", "gate", "--gate", gate_name, *extra])
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_the_cli_refuses_a_nested_context_in_the_environment_without_judging(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 受け入れ条件 9 の例（11.0.22 で status: ok・判定なしを返した入力）
    monkeypatch.setattr(cli.mvv_gate, "gate", lambda *a, **k: pytest.fail("形の違う入力で判定を打った"))
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps({"context": {"pace": "normal", "mode": "standard", "issues": [3959]}}))
    out = _cli_gate(repo, capsys, "design")
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid")
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps({k: v for k, v in _judge_inputs(repo).items() if k != "mode"}))
    out = _cli_gate(repo, capsys, "design")
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid")


def test_the_design_pr_is_the_open_pr_of_the_worktree_branch_in_this_repository(repo: Path, tmp_path: Path) -> None:
    # 作業場所が別のリポジトリなら、そのブランチ名で PR を探さない
    other = tmp_path / "other"
    git_sandbox.sh(tmp_path, "init", "-q", "-b", "design/x", str(other))
    git_sandbox.sh(other, "commit", "-q", "--allow-empty", "-m", "x")
    ask = Ask(FOLLOW)
    out = mvv_gate.gate(repo, "design", _judge_inputs(repo, worktree=str(other)), _hub(5, {"body": "変更", "files": []}), ask)
    assert out["verdict"] is None and _stopped(out) == "no_pr" and ask.calls == []
    assert "worktree でない" in _failures()[0]["cause"] and "worktree でない" not in out["why"][0]
    # フォークの同名ブランチは数えず、同じリポジトリの開いた PR が 2 件なら決めない
    fork = SimpleNamespace(number=7, state="open", cross_repository=True)
    mine = SimpleNamespace(number=5, state="open", cross_repository=False)
    case = {"body": "変更", "files": [], "pulls": [fork, mine]}
    assert mvv_gate.pr_number(repo, "design", _judge_inputs(repo), Hub(5, case)) == 5
    twice = {**case, "pulls": [mine, SimpleNamespace(number=6, state="open", cross_repository=False)]}
    with pytest.raises(mvv_gate.GateError, match="複数"):
        mvv_gate.pr_number(repo, "design", _judge_inputs(repo), Hub(5, twice))


class _BranchOnlyGit:
    """ブランチ名だけを返す Git の偽物（子プロセスを起動しない）。ほかの問い合わせはテストを落とす。"""

    def __init__(self, where: Path) -> None:
        self.where = where

    def run(self, *args: str) -> str:
        assert args == ("rev-parse", "--abbrev-ref", "HEAD"), f"想定しない Git の呼び出し: {args}"
        return "design/x\n"


def test_a_worktree_at_the_same_path_is_not_checked_with_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 作業場所とリポジトリの根（root）が同じパスなら、共通ディレクトリを Git に問わない
    def no_git(where: Path) -> Path:
        raise AssertionError("同じパスで共通ディレクトリを問うた")

    monkeypatch.setattr(places, "common_dir", no_git)
    monkeypatch.setattr(mvv_gate, "Git", _BranchOnlyGit)
    assert mvv_gate.pr_number(tmp_path, "design", _judge_inputs(tmp_path, worktree=str(tmp_path)), Hub(5, {})) == 5


# --- #3959 決定 5: --expect-pr（承認する PR と、判定に使う入力の PR を判定の前に比べる） ---


class _UnreadHub(Hub):
    def pull(self, number: int) -> SimpleNamespace:
        raise AssertionError("判定しないのに PR を読んだ")


def _no_judging(monkeypatch: pytest.MonkeyPatch) -> None:
    # 承認する PR と比べるだけなら GitHub へつながない（認証の無い環境でも not_applicable を返す）
    monkeypatch.setattr(cli, "_hub", lambda root: pytest.fail("PR を比べる前に GitHub へつないだ"))
    monkeypatch.setattr(cli.mvv_gate, "gate", lambda *a, **k: pytest.fail("判定する PR が承認する PR と違うのに判定した"))
    monkeypatch.setattr(mvv_gate.llm, "ask", lambda *a, **k: pytest.fail("LLM を呼んだ"))


def test_expect_pr_judges_when_the_input_pr_is_the_pr_to_approve(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(_judge_inputs(repo, pr=12)))
    monkeypatch.setattr(cli, "_hub", lambda root: _UnreadHub(12, {}))
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        cli.mvv_gate, "gate", lambda root, g, inputs, hub, warnings: seen.append(dict(inputs)) or mm.gate_outcome(g, None, False, ["x"])
    )
    out = _cli_gate(repo, capsys, "release", "--expect-pr", "12")
    assert out["status"] == "ok" and [s["pr"] for s in seen] == [12]


def test_expect_pr_of_another_pr_stops_without_reading_judging_or_commenting(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], notes: list[tuple[int, str]]
) -> None:
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(_judge_inputs(repo, pr=12)))
    _no_judging(monkeypatch)
    out = _cli_gate(repo, capsys, "release", "--expect-pr", "34")
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "not_applicable") and notes == []
    shown = json.dumps([out["summary"], out.get("warnings", []), out["cause"]], ensure_ascii=False)
    assert "12" not in shown and "34" not in shown


def test_expect_pr_of_the_design_gate_judges_only_the_branch_pr(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], notes: list[tuple[int, str]]
) -> None:
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(_judge_inputs(repo)))
    monkeypatch.setattr(cli, "_hub", lambda root, remote=None, repo=None: _UnreadHub(5, DOCS))
    monkeypatch.setattr(mvv_gate.llm, "ask", lambda *a, **k: pytest.fail("LLM を呼んだ"))
    out = _cli_gate(repo, capsys, "design", "--expect-pr", "6")
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "not_applicable") and notes == []
    assert "5" not in out["summary"] and "6" not in out["summary"]
    # 承認でない回答が残る手の finish は --no-skip も渡す。併せて渡しても番号を照らす（#4520）
    out = _cli_gate(repo, capsys, "design", "--no-skip", "--expect-pr", "6")
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "not_applicable") and notes == []
    monkeypatch.setattr(cli, "_hub", _hub(5, DOCS))
    monkeypatch.setattr(mvv_gate, "gate", partial(mvv_gate.gate, ask=Ask(FOLLOW)))
    out = _cli_gate(repo, capsys, "design", "--expect-pr", "5")
    assert out["status"] == "ok" and out["outputs"]["mvv_gate"]["pr"] == 5 and [n for n, _ in notes] == [5]


def test_cli_writes_the_outcome_as_the_step_output(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(cli, "_hub", _hub(5, DOCS))
    monkeypatch.setattr(mvv_gate, "gate", partial(mvv_gate.gate, ask=Ask(FOLLOW)))
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(_judge_inputs(repo, pace="normal")))
    assert cli.main(["--cwd", str(repo), "mvv", "gate", "--gate", "design"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["status"] == "ok" and out["outputs"]["mvv_gate"]["skip"] is False
    assert out["outputs"]["mvv_gate"]["verdict"]["verdict"] == "follow"
    monkeypatch.delenv("NDF_STAGE_INPUT")
    assert cli.main(["--cwd", str(repo), "mvv", "gate", "--gate", "design"]) != 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["cause"]["kind"] == "invalid"


@pytest.mark.parametrize("gate_name", ["design", "release"])
def test_the_cli_stops_with_invalid_for_an_environment_input_that_is_not_json(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], gate_name: str
) -> None:
    monkeypatch.setattr(cli.mvv_gate, "gate", lambda *a, **k: pytest.fail("読めない入力で判定を打った"))
    monkeypatch.setenv("NDF_STAGE_INPUT", "{")
    out = _cli_gate(repo, capsys, gate_name)
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid")
    assert out["summary"] == "判定の入力（環境変数 NDF_STAGE_INPUT）を JSON として読めない"


def test_mvv_inputs_names_the_source_when_it_is_not_given(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NDF_STAGE_INPUT", raising=False)
    with pytest.raises(ValueError) as caught:
        cli._mvv_inputs()
    assert str(caught.value) == "判定の入力（環境変数 NDF_STAGE_INPUT の JSON object）が無い"


def test_mvv_inputs_returns_the_parsed_environment_input(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    given = _judge_inputs(repo)
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(given))
    assert cli._mvv_inputs() == given
