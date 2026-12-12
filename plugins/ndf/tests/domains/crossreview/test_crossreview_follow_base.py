"""`ndf cross-review run --follow-base`: `--base` でなく PR の今のマージ先を比較元にし、結果の `outputs.reviewed` に返す（#3702）。

相手役と修正担当は `test_crossreview_run` の偽物を使い、PR のマージ先は偽の Hub（`conftest.FakePort.base_ref`）が返す。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.adapters import git, git_merge
from ndf.domains.crossreview import changes, leftover_decide, reviewed_pr, threads

from ._repos import BRANCH, Repos, commit, sh
from .test_crossreview_run import PR, Fake, Recording, _push_to_pr, _run, _state

SPRINT = "sprint/y"
# 止まった run の結果の outputs。前の回の値を残さないための null（#3702・#4850）
STOPPED_REASON = "レビューした対象を決める前に cross-review が止まった（停止の理由は同じ結果の cause にある）"
STOPPED_OUTPUTS = {"signed_off": None, "tests": None, "reviewed": None, "reviewed_reason": STOPPED_REASON}
# 秘密の形の値と、認証情報の付いた URL（テストの偽の値）
TOKEN = "ghp_" + "a" * 20
SECRET_TEXT = f"fatal: {TOKEN} https://user:{TOKEN}@github.com/o/r.git を読めない"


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
    assert (got["outputs"]["reviewed"], got["outputs"]["reviewed_reason"]) == (_reviewed(hub, wt, SPRINT), None)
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
    assert not {"reviewed", "reviewed_reason"} & set(got["outputs"])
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


READ, PR_HEAD, SYNCED = "a" * 40, "b" * 40, "c" * 40


@pytest.mark.parametrize(
    ("read", "held", "pr", "base", "reason"),
    [
        (None, True, None, None, "今回の起動で、相手役の全員が読んだラウンドが無い"),
        (READ, False, None, None, "PR の head が、レビューするブランチの取得した先頭 ccccccccc と違うか、PR を読めなかった"),
        (READ, True, None, None, "レビューした head aaaaaaaaa が、PR #9 の head bbbbbbbbb でも、この起動が送ったコミットでもない"),
        (READ, True, "o/r#9", None, "PR #9 の比較元のブランチを決められなかった"),
        (READ, True, "o/r#9", "main", None),
    ],
    ids=["no-round", "no-pr", "other-head", "no-base", "decided"],
)
def test_issue_4987_3_why_unreviewed_names_the_missing_part(read, held, pr, base, reason) -> None:
    """#4987 の条件 3: 決まらなかった値ごとに固定の文を返し、PR の番号と SHA だけを差し込む（リポジトリ名もブランチ名も載せない）。"""
    run = SimpleNamespace(read_pr=threads.ReadPr("o/r#9", BRANCH, PR_HEAD, "o/r") if held else None, synced_head=SYNCED)
    assert reviewed_pr.why_unreviewed(run, read, pr, base) == reason


def test_issue_4987_3_undecided_target_returns_the_reason_with_the_result(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """#4987 の条件 3: 終えた起動がレビューした対象を決められなければ、`outputs.reviewed` の null と並べて理由を載せる。"""
    monkeypatch.setattr(reviewed_pr, "confirmed", lambda run, head: None)
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (code, got["outputs"]["reviewed"]) == (0, None)
    head = sh(wt, "rev-parse", "HEAD").strip()[:9]
    assert got["outputs"]["reviewed_reason"].startswith(f"レビューした head {head} が、PR #{PR} の head ")


@pytest.mark.parametrize(
    ("said", "shown"),
    [(None, "レビューした対象を決められなかった"), (SECRET_TEXT, "を読めない")],
    ids=["no-reason", "secret"],
)
def test_issue_4987_3_the_reason_is_never_empty_nor_raw(wt: Path, tmp_path: Path, capsys, monkeypatch, said, shown) -> None:
    """#4987 の条件 3・決定 2: 理由が決まらない null にも予備の文を載せ、理由の文は秘匿を通してから載せる。"""
    monkeypatch.setattr(reviewed_pr, "confirmed", lambda run, head: None)
    monkeypatch.setattr(reviewed_pr, "why_unreviewed", lambda run, read, pr, base: said)
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    _, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert got["outputs"]["reviewed"] is None and shown in got["outputs"]["reviewed_reason"]
    assert TOKEN not in json.dumps(got, ensure_ascii=False)


def test_issue_4987_3_the_text_of_a_failure_stays_out_of_the_reason(wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """#4987 の決定 2: PR を読めない例外の文に秘密があっても、理由は固定の文だけで、例外の文を写さない。"""

    def broken():
        raise RuntimeError(SECRET_TEXT)

    monkeypatch.setattr(hub.port, "open_threads", broken)
    monkeypatch.setattr(hub.port, "read_pr", lambda: None)
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    _, got = _run(capsys, monkeypatch, fake, wt, "--follow-base")
    assert (got["cause"]["kind"], got["outputs"]) == ("precondition", STOPPED_OUTPUTS)
    assert TOKEN not in json.dumps(got, ensure_ascii=False)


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


def _lines(changed: dict[int, str] | None = None) -> str:
    return "".join(f"{(changed or {}).get(i, f'line {i}')}\n" for i in range(1, 41))


def _merge_main_into_pr(repos: Repos, resolve: str | None = None) -> None:
    """別の書き手が PR のブランチへ `origin/main` をマージして送る。`resolve` は衝突した `shared.txt` の解いた中身。"""
    sh(repos.other, "fetch", "-q", "origin")
    if resolve is None:
        sh(repos.other, "merge", "-q", "--no-edit", "origin/main")
    else:
        assert subprocess.run(["git", "merge", "-q", "--no-edit", "origin/main"], cwd=repos.other, capture_output=True).returncode
        commit(repos.other, "shared.txt", resolve, "衝突を解く")
    _send(repos)


def _send(repos: Repos) -> None:
    """別の書き手のブランチをそのまま送る（`_push_to_pr` は rebase するので、マージのコミットが消える）。"""
    sh(repos.other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    sh(repos.main, "fetch", "-q", "origin")


def _push_main(repos: Repos, files: dict[str, str]) -> None:
    sh(repos.main, "checkout", "-q", "--detach", "origin/main")
    for name, text in files.items():
        commit(repos.main, name, text, f"main の {name}")
    sh(repos.main, "push", "-q", "origin", "HEAD:refs/heads/main")
    sh(repos.main, "fetch", "-q", "origin")


def _push_pr(repos: Repos, files: dict[str, str]) -> None:
    sh(repos.other, "fetch", "-q", "origin")
    sh(repos.other, "merge", "-q", "--ff-only", f"origin/{BRANCH}")
    for name, text in files.items():
        commit(repos.other, name, text, f"PR の {name}")
    _send(repos)


def _reviewed_once(repos: Repos, tmp_path: Path, capsys, monkeypatch, wt: Path, **mine: str) -> Path:
    """`shared.txt` を main と PR の両方に置き、PR を 1 回レビューして収束させる。状態の保存先を返す。"""
    _push_main(repos, {"shared.txt": _lines()})
    sh(repos.other, "fetch", "-q", "origin")
    sh(repos.other, "merge", "-q", "--no-edit", "origin/main")
    commit(repos.other, "mine.txt", "PR のファイル\n", "PR")
    for name, text in mine.items():
        commit(repos.other, f"{name}.txt", text, f"PR の {name}")
    _send(repos)
    state_dir = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(state_dir, {"codex": [[]], "kiro": [[]]}), wt)
    return state_dir


def _found(path: str, line: int, text: str, **more: str) -> dict:
    return {"text": text, "severity": "critical", "impact": "処理が止まる", "path": path, "line": line, **more}


def test_issue_4850_17_18_lines_brought_by_the_merged_target_are_not_reviewed_nor_fixed(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """#4850 の条件 17・18: マージ先をマージした後の差分に、マージ先の側のファイルと行（同じファイルの別の行を含む）は入らず、
    そこへの指摘は修正担当へ渡らずに直さずに残る。"""
    state_dir = _reviewed_once(repos, tmp_path, capsys, monkeypatch, wt)
    _push_main(repos, {"shared.txt": _lines({3: "main が変えた"}), "outside.txt": "main だけ\n"})
    _push_pr(repos, {"shared.txt": _lines({30: "PR が変えた"})})
    _merge_main_into_pr(repos)
    said = [_found("shared.txt", 3, "main の行が壊れる"), _found("outside.txt", 1, "main のファイルが壊れる")]
    fake = Recording(state_dir, {"codex": [said], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt)
    diff = fake.inputs["round2.diff"]
    assert "+PR が変えた" in diff and "+main が変えた" not in diff and "outside.txt" not in diff
    assert "claude" not in fake.calls and (code, got["status"]) == (0, "ok")
    rows = [r for r in _state(state_dir)["findings"] if r["round"] == 2]
    assert [(r["parked"], r[leftover_decide.PARKED_MERGED]) for r in rows] == [(True, leftover_decide.PARKED_BASE)] * 2


def test_issue_4850_17_a_commit_base_also_leaves_out_the_merged_target(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, hub
) -> None:
    """#4850 の条件 17: `--base` にコミットを渡した起動でも、PR のマージ先をマージして入ったファイルは差分に入らない。"""
    hub.port.base_ref = "main"
    sh(repos.other, "fetch", "-q", "origin")
    start = commit(repos.other, "mine.txt", "PR\n", "PR")
    _push_main(repos, {"outside.txt": "main だけ\n"})
    _merge_main_into_pr(repos)
    _push_pr(repos, {"later.txt": "後の直し\n"})
    sh(repos.main, "fetch", "-q", "origin")
    fake = Recording(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--base", start)
    assert (code, got["status"]) == (0, "ok")
    diff = fake.inputs["round1.diff"]
    assert "+後の直し" in diff and "outside.txt" not in diff


def test_issue_4850_17_conflicted_files_are_marked_and_their_findings_are_left_for_people(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """#4850 の条件 17・18: 起点とマージ先が衝突する履歴では、衝突しないファイルは差し引き、衝突したファイルの塊は「帰属を
    判定できない」と書いて警告に載せ、そこへの指摘は直さずに残す。"""
    state_dir = _reviewed_once(repos, tmp_path, capsys, monkeypatch, wt, shared=_lines({3: "PR が変えた"}))
    _push_main(repos, {"shared.txt": _lines({3: "main が変えた"}), "outside.txt": "main だけ\n"})
    _merge_main_into_pr(repos, resolve=_lines({3: "両方を合わせた"}))
    fake = Recording(state_dir, {"codex": [[_found("shared.txt", 3, "合わせた行が壊れる")]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt)
    diff = fake.inputs["round2.diff"]
    assert changes.UNKNOWN_MARK in diff and "+両方を合わせた" in diff and "outside.txt" not in diff
    assert any("帰属を判定できない" in w for w in got["warnings"]) and "claude" not in fake.calls
    rows = [r for r in _state(state_dir)["findings"] if r["round"] == 2]
    assert [(r["parked"], r[leftover_decide.PARKED_MERGED]) for r in rows] == [(True, leftover_decide.PARKED_UNKNOWN)]


def test_issue_4850_18_merged_attribution(wt: Path, repos: Repos) -> None:
    """帰属は、PR の行が `pr`、マージ先だけの行が `base`、行の無い指摘が `pr`。マージが無ければ `<起点>..<HEAD>` と同じ。"""
    g = git.Git.offline(repos.other)
    _push_main(repos, {"shared.txt": _lines()})
    sh(repos.other, "fetch", "-q", "origin")
    sh(repos.other, "merge", "-q", "--no-edit", "origin/main")
    start = commit(repos.other, "mine.txt", "PR\n", "PR")
    plain_head = commit(repos.other, "shared.txt", _lines({30: "PR が変えた"}), "直し")
    plain = changes.merged_since(g, start, plain_head, "origin/main")
    assert plain.tree is None and plain.text == changes.review_diff(g, start, plain_head)
    assert changes.attribution(plain, "shared.txt", 3) == "pr"
    _push_main(repos, {"shared.txt": _lines({3: "main が変えた"})})
    sh(repos.other, "fetch", "-q", "origin")
    sh(repos.other, "merge", "-q", "--no-edit", "origin/main")
    merged = changes.merged_since(g, start, sh(repos.other, "rev-parse", "HEAD").strip(), "origin/main")
    assert merged.tree is not None and not merged.unknown
    asked = [("shared.txt", 30), ("shared.txt", 3), ("shared.txt", None), ("shared.txt", 20)]
    assert [changes.attribution(merged, p, n) for p, n in asked] == ["pr", "base", "pr", "pr"]


def test_issue_4850_17_a_git_without_merge_tree_stops(repos: Repos) -> None:
    """`git merge-tree` がツリーを返さなければ（引数の誤り・git 2.38 より前）`GitError` で止める。"""
    g = git.Git.offline(repos.other)
    with pytest.raises(git.GitError, match="2.38"):
        git_merge.merged_tree(g, "HEAD", "nosuch")
