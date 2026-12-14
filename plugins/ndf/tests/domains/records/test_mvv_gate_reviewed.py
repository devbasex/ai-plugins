"""設計の判定がレビューした PR を判定する（`ndf records mvv gate` の入力 `reviewed`。#3702）。部品は `test_mvv_gate` のものを使う。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf.domains.records import cli, mvv_gate

from . import test_mvv_gate as base
from .test_mvv_gate import DOCS, FOLLOW, HEAD, Ask, Hub, _hub, _inputs, _no_hub, _stopped
from .test_mvv_gate_inputs import _cli_gate, _judge_inputs

# 同じ作業場所と判定の記録の偽物を使う（fixture は module の属性として登録される）
repo, notes = base.repo, base.notes


# --- #3702: レビューした PR を判定する ---------------------------------------------------------------


def _reviewed(**change: Any) -> dict[str, Any]:
    return {"repo": "o/r", "pr": 5, "head": HEAD, "base": "main", **change}


@pytest.fixture
def review_remote(repo: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """既定のリモート origin は別のリポジトリを指し、レビューしたリポジトリ o/r は 2 つ目のリモート review が指す。"""
    url = git_sandbox.sh(repo, "remote", "get-url", "origin", strip=True)
    git_sandbox.sh(repo, "remote", "add", "review", f"file://{url}")
    monkeypatch.setattr(mvv_gate, "repo_of_url", lambda got: "O/R" if got.startswith("file://") else "o/other")
    return "review"


def _named_hub(seen: list[tuple[str, str]], case: dict[str, Any]):
    return lambda root, remote, repo: seen.append((remote, repo)) or Hub(5, case)


def test_the_reviewed_pr_is_judged_through_the_remote_of_its_repository(repo: Path, review_remote: str, notes) -> None:
    # 作業場所のブランチの PR は探さない（開いた PR が 1 つも無くても、レビューした PR を判定する）
    remotes: list[tuple[str, str]] = []
    inputs = _inputs(reviewed=_reviewed())

    out = mvv_gate.gate(repo, "design", inputs, _named_hub(remotes, {**DOCS, "pulls": []}), Ask(FOLLOW))

    # 接続先のリポジトリ名は、リモートを解いたときに読んだ URL の値を渡す（URL を読み直さない）
    assert remotes == [(review_remote, "O/R")]
    assert (out["skip"], out["head"], [n for n, _ in notes]) == (True, HEAD, [5])
    # 承認の対象のリポジトリは、記録と照らせるようにレビューの結果の表記にする
    assert {k: out["target"][k] for k in ("repo", "pr", "head", "base")} == _reviewed()


@pytest.mark.parametrize("change", [{"head": "i" * 40}, {"base": "sprint/y"}])
def test_a_pr_that_differs_from_the_review_is_neither_judged_nor_noted(repo: Path, review_remote: str, notes, change) -> None:
    ask = Ask(FOLLOW)

    with pytest.raises(mvv_gate.StaleReview):
        mvv_gate.gate(repo, "design", _inputs(reviewed=_reviewed(**change)), _hub(5, DOCS), ask)

    assert ask.calls == [] and notes == []


def test_without_a_remote_of_the_reviewed_repository_the_gate_asks_a_human(repo: Path, review_remote: str, notes) -> None:
    out = mvv_gate.gate(repo, "design", _inputs(reviewed=_reviewed(repo="o/elsewhere")), _no_hub, Ask(FOLLOW))

    assert out["skip"] is False and _stopped(out) == "no_pr" and notes == []


def test_the_cli_stops_as_approval_stale_when_the_pr_moved_since_the_review(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def stale(root, gate_name, inputs, hub, warnings):
        raise mvv_gate.StaleReview("head が違う")

    monkeypatch.setattr(cli.mvv_gate, "gate", stale)
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(_judge_inputs(repo)))

    out = _cli_gate(repo, capsys, "design")

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "approval_stale")
