"""`ndf cross-review run --follow-base`: `--base` でなく PR の今のマージ先を比較元にし、結果の `outputs.reviewed` に返す（#3702）。

相手役と修正担当は `test_crossreview_run` の偽物を使い、PR のマージ先は偽の Hub（`conftest.FakePort.base_ref`）が返す。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.domains.crossreview import reviewed_pr, threads

from ._repos import BRANCH, Repos, commit, sh
from .test_crossreview_run import PR, Fake, Recording, _push_to_pr, _run, _state

SPRINT = "sprint/y"
# 止まった run の結果の outputs。前の回の値を残さないための null（#3702・#4850）
STOPPED_OUTPUTS = {"signed_off": None, "tests": None, "reviewed": None}


@pytest.fixture(autouse=True)
def _fetches_from_the_pr_repo(monkeypatch: pytest.MonkeyPatch, hub, repos: Repos) -> None:
    """テストのリモートはローカルのパスなので、取得元を PR のベースリポジトリと同じと読ませる。`--follow-base` の起動は
    PR の確認を求める（PR 4638 の r1-7）ので、読んだ PR の head は PR のブランチの origin の先頭にする。"""
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: hub.port.repo_name)
    port = hub.port
    monkeypatch.setattr(
        port,
        "read_pr",
        lambda: threads.ReadPr(f"{port.repo_name}#{PR}", BRANCH, sh(repos.origin, "rev-parse", BRANCH).strip(), port.repo_name),
    )


def _reviewed(hub, wt: Path, base: str) -> dict:
    return {"repo": hub.port.repo_name, "pr": PR, "head": sh(wt, "rev-parse", "HEAD").strip(), "base": base}


def _sprint_branch(repos: Repos) -> None:
    """main に 1 コミットを足したブランチを origin に作る（PR のブランチとの merge-base は main と同じ）。"""
    sh(repos.main, "checkout", "-q", "-b", SPRINT, "origin/main")
    commit(repos.main, "sprint.txt", "集めた\n", "スプリント")
    sh(repos.main, "push", "-q", "origin", f"HEAD:refs/heads/{SPRINT}")
    sh(repos.main, "checkout", "-q", "--detach")
    sh(repos.main, "fetch", "-q", "origin")


def test_issue_3702_follow_base_compares_with_the_pr_target_not_the_given_base(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, hub
) -> None:
    """`--follow-base` を渡すと、`--base` でなく PR の今のマージ先を取得して比較元にし、結果に載せる。"""
    _sprint_branch(repos)
    hub.port.base_ref = SPRINT
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (code, got["status"]) == (0, "ok")
    assert got["outputs"]["reviewed"] == _reviewed(hub, wt, SPRINT)
    last = _state(fake.state_dir)["rounds"][-1]
    assert last["mvv"]["mvv_branch"] == SPRINT
    assert last["base"] == sh(wt, "merge-base", f"origin/{SPRINT}", "HEAD").strip()


def test_issue_3702_changed_target_reviews_the_full_diff_against_the_new_target(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, hub
) -> None:
    """起動の間にマージ先が変われば、前回の収束を返さず、前の head からの差分でなく新しいマージ先との全差分を読ませる。"""
    _sprint_branch(repos)
    state_dir = tmp_path / "st"
    _, got = _run(capsys, monkeypatch, Fake(state_dir, {"codex": [[]], "kiro": [[]]}), wt, "--follow-base")
    assert got["outputs"]["reviewed"]["base"] == "main"
    commit(repos.other, "more.md", "# 足した\n", "足す")
    _push_to_pr(repos)
    hub.port.base_ref = SPRINT
    fake = Recording(state_dir, {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (code, got["status"]) == (0, "ok") and fake.prompts
    assert all("範囲: full" in p for _, _, p in fake.prompts)
    assert got["outputs"]["reviewed"]["base"] == SPRINT
    assert _state(state_dir)["rounds"][-1]["mvv"]["mvv_branch"] == SPRINT


def test_issue_3702_same_target_reuses_the_converged_round(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """マージ先が同じなら、前回の収束をそのまま返し、その結果にも同じ `outputs.reviewed` を載せる。"""
    state_dir = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(state_dir, {"codex": [[]], "kiro": [[]]}), wt, "--follow-base")
    again = Recording(state_dir, {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, again, wt, "--follow-base")
    assert (code, got["status"], again.prompts) == (0, "ok", [])
    assert got["outputs"]["reviewed"] == _reviewed(hub, wt, "main")


def test_issue_3702_changed_base_with_the_same_merge_base_reviews_again(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """PR 4638 の r1-1: HEAD・merge-base・MVV が同じでも、`--base` を別のブランチへ替えれば前回の収束を返さず、新しい比較元で
    全差分を読ませる（`follow_base` でない起動も同じ）。"""
    _sprint_branch(repos)
    state_dir = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(state_dir, {"codex": [[]], "kiro": [[]]}), wt)
    fake = Recording(state_dir, {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--base", f"origin/{SPRINT}")
    assert (code, got["status"]) == (0, "ok") and fake.prompts
    assert all("範囲: full" in p for _, _, p in fake.prompts)
    rounds = _state(state_dir)["rounds"]
    assert rounds[-1]["base"] == rounds[0]["base"] and rounds[-1]["mvv"]["mvv_branch"] == SPRINT


def test_issue_3702_without_follow_base_the_given_base_is_kept(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """引数が無ければ今のまま `--base` のブランチを比較元にし、PR のマージ先を読まず、`outputs.reviewed` を載せない。"""
    _sprint_branch(repos)
    hub.port.base_ref = SPRINT
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt)
    assert (code, got["status"], hub.port.base_reads) == (0, "ok", 0)
    assert "reviewed" not in got["outputs"]
    assert _state(fake.state_dir)["rounds"][-1]["mvv"]["mvv_branch"] == "main"


def test_issue_3702_unreadable_target_stops_before_any_launch(wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """PR のマージ先を読めなければ、担当を起動する前に precondition で止まる。止まる結果にも null の `outputs.reviewed` を載せる。"""
    hub.port.base_ref = None
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (got["cause"]["kind"], fake.calls, got["outputs"]) == ("precondition", [], STOPPED_OUTPUTS)


@pytest.mark.parametrize("fetched", ["fork/repo", None], ids=["other-repo", "unknown"])
def test_issue_3702_target_fetched_from_another_repo_stops_before_any_launch(
    wt: Path, tmp_path: Path, capsys, monkeypatch, fetched
) -> None:
    """取得するリモートが PR のベースリポジトリと違うか確かめられなければ、担当を起動する前に precondition で止まる。"""
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: fetched)
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (got["cause"]["kind"], fake.calls, got["outputs"]) == ("precondition", [], STOPPED_OUTPUTS)


def test_issue_3702_stop_before_the_run_starts_also_returns_null_reviewed(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """引数の誤りで始めに止まる結果にも、null の `outputs.reviewed` を載せる。"""
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    shared = tmp_path / "out"
    code, got = _run(capsys, monkeypatch, fake, wt, "--follow-base", "--reviewed-out", str(shared), "--reviewed-pr-out", str(shared))
    assert (got["cause"]["kind"], fake.calls, got["outputs"]) == ("invalid", [], STOPPED_OUTPUTS)


def test_issue_3702_shared_output_is_invalid_and_kept(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """PR 4638 の r1-3: 出力先を重ねると、消す前に invalid で止まる（後に書く値で先の値が失われる）。"""
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    shared = tmp_path / "out"
    shared.write_text("前の値\n", encoding="utf-8")
    extra = ("--reviewed-out", str(shared), "--reviewed-pr-out", str(tmp_path / "." / "out"))
    code, got = _run(capsys, monkeypatch, fake, wt, *extra)
    assert (got["cause"]["kind"], fake.calls, shared.read_text(encoding="utf-8")) == ("invalid", [], "前の値\n")


def test_issue_3702_target_resolved_from_the_remote_is_not_read_again(wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """対象のリポジトリを作業場所のリモートの URL から決めていれば、その値を取得元として使い、取得元を読み直さない。"""
    hub.port.fetched_from = hub.port.repo_name
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: pytest.fail("取得元を読み直した"))
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (code, got["status"]) == (0, "ok")


def test_existing_output_not_written_by_ndf_is_kept_and_stops(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """PR 4638 の C4: 前の起動が書いたと記録に無い既存のファイルは消さず、相手役を起動する前に precondition で止まる。"""
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    mine = tmp_path / "mine.txt"
    mine.write_text("利用者のデータ\n", encoding="utf-8")
    code, got = _run(capsys, monkeypatch, fake, wt, "--reviewed-out", str(tmp_path / "h"), "--reviewed-pr-out", str(mine))
    assert (got["cause"]["kind"], fake.calls, mine.read_text(encoding="utf-8")) == ("precondition", [], "利用者のデータ\n")


def test_findings_input_given_as_an_output_is_invalid_and_kept(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """PR 4638 の C4: 入力の --findings を出力先にも渡すと、読む前に消さず invalid で止まる。"""
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    given = tmp_path / "findings.json"
    given.write_text('{"items": []}', encoding="utf-8")
    code, got = _run(capsys, monkeypatch, fake, wt, "--findings", str(given), "--reviewed-out", str(given))
    assert (got["cause"]["kind"], fake.calls, given.is_file()) == ("invalid", [], True)


def test_pr_4638_r1_11_empty_output_made_in_advance_is_kept_and_written(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """PR 4638 の r1-11: 呼び手が先に作った空の出力先は消さずに使い、レビューした HEAD を書く。"""
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    out = tmp_path / "h"
    out.touch()
    code, got = _run(capsys, monkeypatch, fake, wt, "--reviewed-out", str(out))
    assert (code, got["status"]) == (0, "ok") and len(out.read_text(encoding="utf-8").strip()) == 40


def test_pr_4638_r1_7_follow_base_checks_the_pr_head(wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """PR 4638 の r1-7: `--reviewed-pr-out` が無くても、`--follow-base` の起動は PR の head がレビューするブランチの先頭と
    違えば、相手役を起動する前に precondition で止まる。"""
    port = hub.port
    monkeypatch.setattr(port, "read_pr", lambda: threads.ReadPr(f"{port.repo_name}#{PR}", "other/branch", "0" * 40, port.repo_name))
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (got["cause"]["kind"], fake.calls, got["outputs"]) == ("precondition", [], STOPPED_OUTPUTS)


def test_issue_4850_7_a_signed_off_commit_is_reported_as_the_reviewed_head(wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """受け入れ条件 7: 責了で終わったら、`outputs.reviewed.head` と `--reviewed-out` と `--reviewed-pr-out` は、修正の前に相手役が
    読んだ head でなく責了としたコミットとその PR になる（次のステップと承認資料がレビュー済みとして読む）。打ち直しも同じ値を返す。"""
    monkeypatch.setattr(reviewed_pr, "_pushes_to", lambda run, head_repo: True)  # テストのリモートの URL は PR のリポジトリでない
    out, pr_out = tmp_path / "reviewed", tmp_path / "reviewed-pr"
    extra = ("--follow-base", "--max-rounds", "1", "--reviewed-out", str(out), "--reviewed-pr-out", str(pr_out))
    fake = Fake(tmp_path / "st", {"codex": [["一つ目"]], "kiro": [[]]})
    for run in (fake, Fake(tmp_path / "st", {})):
        code, got = _run(capsys, monkeypatch, run, wt, *extra)
        assert (code, got["outputs"]["reviewed"]) == (0, _reviewed(hub, wt, "main"))
        head = got["outputs"]["signed_off"]["commit"]
        assert head == got["outputs"]["reviewed"]["head"] != _state(fake.state_dir)["rounds"][-1]["head"]
        assert (out.read_text().strip(), pr_out.read_text().strip()) == (head, f"{hub.port.repo_name}#{PR}")
