"""`ndf cross-review run --reviewed-out`（#3879）: レビュー担当が読んだ HEAD を書く。責了は責了としたコミットを書く（#4850）。"""

from __future__ import annotations

from pathlib import Path

from ndf.domains.crossreview import finish_decide as fin

from ._repos import Repos, previous_output, sh
from .test_crossreview_run import FAIL, Fake, _run, _state


def test_reviewed_out_is_the_head_the_last_round_read_not_the_fix(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """PR 3888 の指摘: 最後のラウンドで修正のコミットを作って incomplete で終えても、--reviewed-out にはレビュー担当が
    読んだ（修正の前の）HEAD を書く。始めに前の起動の値を消す。"""
    before = sh(wt, "rev-parse", "HEAD").strip()
    out = tmp_path / "reviewed-head"
    (tmp_path / "st").mkdir()
    previous_output(out, "0" * 40 + "\n")
    fake = Fake(tmp_path / "st", {"codex": [["一つ目"]], "kiro": [[]]})
    fake.self_review = None  # 責了にならない（自己レビューの無い修正は errored。#4850 の不変条件 I4）
    _run(capsys, monkeypatch, fake, wt, "--max-rounds", "1", "--reviewed-out", str(out))
    after = sh(wt, "rev-parse", "HEAD").strip()
    assert after != before
    assert out.read_text().strip() == before == _state(fake.state_dir)["rounds"][-1]["head"]


def test_reviewed_out_is_not_written_when_no_reviewer_answers_this_run(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """PR 3888 の r2-1: 前の起動のラウンドが状態ファイルに残っていても、今回の起動で全員が無回答なら --reviewed-out を
    書かない（前の起動の head を復活させない）。"""
    out = tmp_path / "reviewed-head"
    state_dir = tmp_path / "st"
    first = Fake(state_dir, {"codex": [["一つ目"]], "kiro": [[]]})
    first.self_review = None  # 責了で終わると、打ち直しは前回の結果を返す（#4850 の決定 3）
    _run(capsys, monkeypatch, first, wt, "--max-rounds", "1", "--reviewed-out", str(out))
    assert out.read_text().strip() == _state(state_dir)["rounds"][-1]["head"]
    code, got = _run(capsys, monkeypatch, Fake(state_dir, {"codex": [FAIL, FAIL], "kiro": [FAIL, FAIL]}), wt, "--reviewed-out", str(out))
    # 全員が読めなければ precondition で止まる（#3893）
    assert got["cause"]["kind"] == "precondition"
    assert out.read_text() == ""  # 前の起動の出力は同じファイルのまま空に戻す（PR 4638 の r1-3）


def test_reviewed_out_skips_a_round_some_reviewers_could_not_read(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """PR 3944 の r2-3: 一部の相手役が読めなかったラウンドの HEAD は --reviewed-out へ書かず、今回の起動で全員が読めた最後の
    ラウンドの HEAD を書く。そのようなラウンドが無ければ書かない。"""
    out = tmp_path / "reviewed"
    fake = Fake(tmp_path / "st", {"codex": [["直す"], FAIL, FAIL], "kiro": [[], []], "claude": [FAIL]})
    _run(capsys, monkeypatch, fake, wt, "--reviewed-out", str(out))
    rounds = _state(fake.state_dir)["rounds"]
    assert rounds[-1]["verdict"] == fin.INCOMPLETE_REVIEWERS
    assert out.read_text().strip() == rounds[0]["head"] != rounds[1]["head"]
    # 状態の保存先が違う起動（差分のレビュー）も、前の起動が書いた出力を片付ける（PR 4638 の r1-1）
    again = Fake(tmp_path / "st2", {"codex": [FAIL, FAIL], "kiro": [[]], "claude": [FAIL]})
    _run(capsys, monkeypatch, again, wt, "--reviewed-out", str(out))
    assert out.read_text() == ""  # 前の起動の出力は同じファイルのまま空に戻す（PR 4638 の r1-3）


def test_an_invalid_round_pool_stops_with_precondition_before_the_output_is_touched(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """区分名の誤りは、出力先を片付ける前に終了コード 3 の precondition で返す（前回の証跡を失わない）。"""
    out = tmp_path / "reviewed-head"
    (tmp_path / "st").mkdir()
    previous_output(out, "0" * 40 + "\n")
    code, got = _run(
        capsys,
        monkeypatch,
        Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]}),
        wt,
        "--round-pool",
        "bad name",
        "--reviewed-out",
        str(out),
    )
    assert code == 3 and got["cause"]["kind"] == "precondition"
    assert out.read_text().strip() == "0" * 40
