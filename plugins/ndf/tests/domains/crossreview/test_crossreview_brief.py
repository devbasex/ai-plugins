"""`run` の修正の入力の引数と、サブコマンド `brief`（#5304 の決定 2・3・11、不変条件 I1）。

`run` のエントリポイントから、相手役と修正担当の指示に入る文を確かめる。`brief` は同じ入力の修正担当への指示と同じ行を書く。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import pytest

from ndf.domains.crossreview import cli, cli_brief, criteria_decide, drive, fix_brief, reviewed_pr, reviewing, settings, store

from ._repos import BRANCH, Repos, commit, run_cli, sh
from .test_crossreview_run import PR, Fake, _run

REQ, DESIGN, ADDED = "issues/7/requirements.md", "issues/7/design.md", "issues/7/design-detail.md"
SPEC = "docs/specifications/done.md"
SCOPE = "この PR は終了コードの扱いだけを直す\n2 行目の範囲"
THREAT = "外部の攻撃者は範囲の外"


class Work(NamedTuple):
    wt: Path
    scope: Path
    added: str  # 設計文書を足した PR のコミット


@pytest.fixture
def work(repos: Repos, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Work:
    """マージ先に設計文書と確定仕様があり、PR が詳細設計書とセクションを足した worktree。脅威の範囲はメインディレクトリに書く。"""
    monkeypatch.delenv("NDF_UNIT_FILE", raising=False)  # 打った側のユニットの指示を指示の文へ混ぜない
    for path in (REQ, DESIGN, SPEC):
        commit(repos.main, path, f"# {path}\n", path)
    sh(repos.main, "push", "-q", "origin", "HEAD:refs/heads/main", f"+HEAD:refs/heads/{BRANCH}")
    sh(repos.other, "pull", "-q", "--rebase", "origin", BRANCH)
    added = commit(repos.other, ADDED, "# 足した詳細設計\n", "詳細設計を足す")
    commit(repos.other, "doc.md", "# 設計\n\n## セクション A\n\n本文\n\n## セクション B\n\n足した\n", "セクション B")
    sh(repos.other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    sh(repos.main, "fetch", "-q", "origin")
    wt = repos.add_worktree(tmp_path / "wt")
    (repos.main / ".ndf").mkdir(exist_ok=True)
    (repos.main / ".ndf/review.json").write_text(json.dumps({"version": 1, "focus": ["正しさ"], "threat_scope": THREAT}), encoding="utf-8")
    scope = tmp_path / "scope.md"
    scope.write_text(SCOPE, encoding="utf-8")
    return Work(wt, scope, added)


def _inputs(work: Work) -> list[str]:
    return ["--issue", "7", "--design-doc", SPEC, "--scope-file", str(work.scope)]


def _finding_once(tmp_path: Path) -> Fake:
    return Fake(tmp_path / "st", {"codex": [["直す"], []], "kiro": [[], []]})


def _reviewer_prompt(fake: Fake) -> str:
    return next(s.argv[-1] for s in fake.launches if s.agent == "codex")


def _brief(capsys, work: Work, out: Path, *extra: str, base: str | None = "origin/main") -> tuple[int, dict]:
    argv = ["brief", "--pr", str(PR), "--worktree", str(work.wt), "--out", str(out)]
    return run_cli(capsys, *argv, *(["--base", base] if base else []), *extra)


def _body(out: Path) -> str:
    """マーカーと見出しの 2 行の後ろ。"""
    return out.read_text(encoding="utf-8").split("\n", 2)[2].rstrip("\n")


@pytest.mark.parametrize("purpose", ["cross-review", "design"])
def test_run_hands_the_inputs_to_both_prompts_and_brief_writes_the_same_lines(
    work: Work, tmp_path: Path, capsys, monkeypatch, purpose: str
) -> None:
    """#5304 の受け入れ条件 1・3・4 と I1。"""
    if purpose == "design":
        monkeypatch.setattr(cli, "_every_section", lambda p: p == "design")
    fake = _finding_once(tmp_path)
    # 担当が動いている間に run が中断しても `--from-run` が読めるよう、渡した文書は起動の時点で状態にある
    state, decide = store.state_pr(fake.state_dir, PR), fake.decide
    fake.decide = lambda fid: decide(fid) if store.BRIEF_DOCS in store.read_state(state) else None
    code, got = _run(capsys, monkeypatch, fake, work.wt, *_inputs(work), "--purpose", purpose)
    assert (code, got["status"]) == (0, "ok"), got
    fixer, reviewer = fake.fix_argv[-1], _reviewer_prompt(fake)
    for prompt in (fixer, reviewer):
        assert SCOPE in prompt and THREAT in prompt
    changed = any(w.startswith(f"{fix_brief.DOC_CHANGED_BY_PR}: {ADDED}") for w in got["warnings"])
    if purpose == "design":
        assert all(p in fixer for p in (REQ, DESIGN, ADDED, SPEC)) and not changed
    else:
        assert all(p in fixer and p in reviewer for p in (REQ, DESIGN, SPEC))
        assert ADDED not in fixer and changed
    out = tmp_path / "brief.md"
    code, wrote = _brief(capsys, work, out, *_inputs(work), "--purpose", purpose)
    assert (code, wrote["outputs"]["brief"]) == (0, str(out)), wrote
    text = out.read_text(encoding="utf-8")
    assert text.startswith(f"<!-- ndf-cross-review-brief -->\n# PR #{PR} の修正の入力\n")
    assert _body(out) in fixer
    # 担当を起動せずに前回の結果を返した run は、渡していない文書を記録しない
    launches = len(fake.launches)
    _run(capsys, monkeypatch, fake, work.wt, "--issue", "99", "--purpose", purpose)
    assert len(fake.launches) == launches
    # run の後に HEAD と作業場所が変わっても、run が選んだ文書を使えば同じ入力になる
    commit(work.wt, DESIGN, "# run の後に変えた\n", "run の後の変更")
    again = ("--from-run", "--state-dir", str(fake.state_dir), "--purpose", purpose)
    later = tmp_path / "later.md"
    code, wrote = _brief(capsys, work, later, *_inputs(work), *again, "--repo", "o/r")
    assert code == 0 and later.read_text(encoding="utf-8") == text, wrote
    # 選ぶのに使った引数か対象のリポジトリが run と違えば、その記録を使わない
    for extra in (["--issue", "8", "--repo", "o/r"], [*_inputs(work), "--repo", "o/other"]):
        code, refused = _brief(capsys, work, tmp_path / "refused.md", *extra, *again)
        assert (code, refused["cause"]["kind"]) == (2, "invalid"), refused
    # ほかの利用者が書ける保存先の状態は使わない
    fake.state_dir.chmod(0o777)
    code, refused = _brief(capsys, work, tmp_path / "refused.md", *_inputs(work), *again, "--repo", "o/r")
    assert (code, refused["cause"]["kind"]) == (2, "invalid"), refused


def test_the_documents_are_noted_only_when_a_reviewer_is_launched(tmp_path: Path, monkeypatch) -> None:
    """保存した相手役の結果を使う再開と、起動の前に止まったレビューは、最後に渡した設計文書の記録を変えない。"""
    cfg = SimpleNamespace(brief_args=fix_brief.BriefArgs(issues=(99,)), every_section=False)
    data = {store.BRIEF_DOCS: "前の記録"}
    run = SimpleNamespace(cfg=cfg, data=data, ref=store.state_pr(tmp_path, PR), brief=fix_brief.BriefInput(), unread_reviews=None)
    prep, launched = SimpleNamespace(head="h"), []
    read = reviewing.Reviewed([], {}, False)
    monkeypatch.setattr(drive, "_basis_of", lambda run: lambda head: None)
    monkeypatch.setattr(reviewing, "remarks", lambda *a: None)
    monkeypatch.setattr(reviewing, "remarks_file", lambda *a: None)

    def refused(*args):
        raise ValueError("起動の設定の不備")

    def launching(run, round_no, prep, remarks, launch, held):
        launch("起動")
        return read

    monkeypatch.setattr(reviewing, "kept", lambda *a: read)
    monkeypatch.setattr(reviewing, "review_round", launching)
    assert drive._round_results(run, 1, prep, launched.append) is read
    monkeypatch.setattr(reviewing, "kept", lambda *a: None)
    monkeypatch.setattr(reviewing, "review_round", refused)
    with pytest.raises(ValueError):
        drive._round_results(run, 1, prep, launched.append)
    assert (launched, data[store.BRIEF_DOCS]) == ([], "前の記録")
    monkeypatch.setattr(reviewing, "review_round", launching)
    drive._round_results(run, 1, prep, launched.append)
    assert launched == ["起動"] and data[store.BRIEF_DOCS]["asked"][0] == [99]


def test_run_without_a_matching_document_keeps_the_rest_and_goes_on(work: Work, tmp_path: Path, capsys, monkeypatch) -> None:
    """#5304 の受け入れ条件 2: 設計文書のパスの部分だけが入らない。"""
    fake = _finding_once(tmp_path)
    code, got = _run(capsys, monkeypatch, fake, work.wt, "--issue", "99", "--scope-file", str(work.scope))
    assert (code, got["status"]) == (0, "ok"), got
    fixer = fake.fix_argv[-1]
    assert SCOPE in fixer and THREAT in fixer and criteria_decide.fixer_scope(False, False) in fixer
    assert "## 承認済みの設計" not in fixer and REQ not in fixer and DESIGN not in fixer


def test_a_commit_base_does_not_approve_documents_the_pr_added(work: Work, tmp_path: Path, capsys, monkeypatch) -> None:
    """`--base` が PR の途中のコミットでも、承認済みかは PR のマージ先と比べる。"""
    fake = _finding_once(tmp_path)
    code, got = _run(capsys, monkeypatch, fake, work.wt, "--issue", "7", "--base", work.added)
    assert (code, got["status"]) == (0, "ok"), got
    assert DESIGN in fake.fix_argv[-1] and ADDED not in fake.fix_argv[-1]
    out = tmp_path / "brief.md"
    assert _brief(capsys, work, out, "--issue", "7", base=work.added)[0] == 0
    assert DESIGN in _body(out) and ADDED not in _body(out)


@pytest.mark.parametrize(
    ("extra", "kind"),
    [
        (["--design-doc", "issues/7/missing.md"], "invalid"),
        (["--scope-file", "no-such-scope.md"], "invalid"),
        (["--lint-log-dir", "{wt}/lint"], "precondition"),
    ],
)
def test_run_refuses_an_unusable_input_before_any_launch(
    work: Work, tmp_path: Path, capsys, monkeypatch, extra: list[str], kind: str
) -> None:
    fake = _finding_once(tmp_path)
    code, got = _run(capsys, monkeypatch, fake, work.wt, *[x.format(wt=work.wt) for x in extra])
    assert (got["status"], got["cause"]["kind"]) == ("stopped", kind), got
    assert fake.launches == []


def test_the_lint_log_dir_is_replaced_by_the_checked_real_path(tmp_path: Path) -> None:
    for name in ("wt", "real"):
        (tmp_path / name).mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    cfg = settings.RunConfig(tmp_path / "wt", BRANCH, "main", PR, tmp_path / "st", False, ("codex",), lint_log_dir=str(tmp_path / "link"))
    assert settings.outside_checkout(cfg).lint_log_dir == str((tmp_path / "real").resolve())


def test_a_linked_review_setting_is_not_read_and_is_warned(repos: Repos, work: Work, tmp_path: Path, capsys, monkeypatch) -> None:
    decl = repos.main / ".ndf/review.json"
    decl.rename(tmp_path / "review.json")
    decl.symlink_to(tmp_path / "review.json")
    fake = _finding_once(tmp_path)
    _, got = _run(capsys, monkeypatch, fake, work.wt)
    assert settings.THREAT_IGNORED in got["warnings"] and THREAT not in fake.fix_argv[-1]
    out = tmp_path / "brief.md"
    _, wrote = _brief(capsys, work, out)
    assert settings.THREAT_IGNORED in wrote["warnings"] and THREAT not in _body(out)


def test_brief_without_base_takes_the_merge_target_of_the_pr(repos: Repos, work: Work, tmp_path: Path, capsys, hub) -> None:
    """既定のブランチでなく PR のマージ先（ここではスプリントのブランチ）を基点にする。"""
    sh(repos.other, "push", "-q", "origin", f"{work.added}:refs/heads/sprint")
    sh(repos.main, "fetch", "-q", "origin")
    hub.port.base_ref = "sprint"
    out = tmp_path / "brief.md"
    code, got = _brief(capsys, work, out, "--issue", "7", base=None)
    assert code == 0, got
    assert ADDED in _body(out)
    hub.port.base_ref = None
    code, got = _brief(capsys, work, tmp_path / "other.md", "--issue", "7", base=None)
    assert (code, got["cause"]["kind"]) == (2, "invalid") and not (tmp_path / "other.md").exists()


def test_brief_does_not_overwrite_an_existing_name(work: Work, tmp_path: Path, capsys) -> None:
    mine = tmp_path / "mine.md"
    mine.write_text("利用者のファイル\n", encoding="utf-8")
    (tmp_path / "link.md").symlink_to(tmp_path / "target.md")
    for out in (mine, work.scope, tmp_path / "link.md", work.wt / DESIGN, work.wt / SPEC, tmp_path):
        before = out.read_bytes() if out.is_file() else None
        code, got = _brief(capsys, work, out, *_inputs(work))
        assert (code, got["cause"]["kind"]) == (2, "invalid"), (out, got)
        assert before is None or out.read_bytes() == before
    assert not (tmp_path / "target.md").exists()
    code, got = _brief(capsys, work, mine / "brief.md")
    assert (code, got["cause"]["kind"]) == (2, "invalid"), got


def test_brief_with_a_broken_review_setting_is_invalid(repos: Repos, work: Work, tmp_path: Path, capsys) -> None:
    (repos.main / ".ndf/review.json").write_text("{", encoding="utf-8")
    code, got = _brief(capsys, work, tmp_path / "brief.md")
    assert (code, got["cause"]["kind"]) == (2, "invalid")


def test_brief_judges_by_the_current_merge_target_and_only_from_the_base_repository(
    repos: Repos, work: Work, tmp_path: Path, capsys, hub, monkeypatch
) -> None:
    """手元の追跡参照が古くても今のマージ先で判定し、取得元が PR のベースリポジトリでなければ書かない。"""
    sh(repos.other, "push", "-q", "origin", f"{work.added}:refs/heads/main")
    out = tmp_path / "brief.md"
    assert _brief(capsys, work, out, "--issue", "7")[0] == 0 and ADDED in _body(out)
    hub.port.base_ref = "sprint"
    sh(repos.other, "push", "-q", "origin", f"{work.added}~1:refs/heads/sprint")
    out = tmp_path / "followed.md"
    assert _brief(capsys, work, out, "--issue", "7", "--follow-base")[0] == 0 and ADDED not in _body(out)
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: "fork/repo")
    code, got = _brief(capsys, work, tmp_path / "other.md", "--issue", "7")
    assert (code, got["cause"]["kind"]) == (2, "invalid") and not (tmp_path / "other.md").exists()


def test_the_scope_file_is_not_read_through_the_checkout(tmp_path: Path) -> None:
    wt, secret = tmp_path / "wt", tmp_path / "secret.md"
    wt.mkdir()
    secret.write_text("非公開", encoding="utf-8")
    (wt / "scope.md").write_text("PR の範囲", encoding="utf-8")
    (wt / "link.md").symlink_to(secret)
    (tmp_path / "in.md").symlink_to(wt / "scope.md")
    (tmp_path / "through.md").symlink_to(wt / "link.md")
    (tmp_path / "ok.md").symlink_to(secret)
    for bad in (wt / "scope.md", wt / "link.md", tmp_path / "in.md", tmp_path / "through.md"):
        with pytest.raises(ValueError):
            cli_brief._read_scope_file(str(bad), wt)
    assert cli_brief._read_scope_file(str(tmp_path / "ok.md"), wt) == "非公開"
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "scope.md").symlink_to(secret)
    shared.chmod(0o777)  # リンクをほかの利用者が差し替えられる
    with pytest.raises(ValueError):
        cli_brief._read_scope_file(str(shared / "scope.md"), wt)
    secret.chmod(0o666)
    with pytest.raises(ValueError):
        cli_brief._read_scope_file(str(secret), wt)


def test_the_brief_is_not_published_where_others_can_replace_it(tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    with pytest.raises(ValueError):
        cli_brief._publish(shared / "brief.md", "本文")
    assert list(shared.iterdir()) == []
    shared.chmod(0o1777)  # /tmp と同じく、ほかの利用者は自分のものでないファイルを消せない
    cli_brief._publish(shared / "brief.md", "本文")
    assert (shared / "brief.md").stat().st_mode & 0o777 == 0o600


def test_publishing_again_reuses_the_same_content_and_never_replaces_another(tmp_path: Path) -> None:
    out = tmp_path / "brief.md"
    cli_brief._publish(out, "見出し\n1")
    before = (out.read_bytes(), out.stat().st_ino)
    cli_brief._publish(out, "見出し\n1")  # 結果を受け取れずに実行し直しても、同じ結果になる
    with pytest.raises(ValueError):
        cli_brief._publish(out, "見出し\n2")
    assert (out.read_bytes(), out.stat().st_ino) == before
    assert [p.name for p in tmp_path.iterdir()] == ["brief.md"]
    out.chmod(0o666)  # 中身が同じでも、ほかの利用者が書き換えられるファイルは使わない
    with pytest.raises(ValueError):
        cli_brief._publish(out, "見出し\n1")


def test_a_missing_state_is_trusted_only_under_a_directory_others_cannot_write(tmp_path: Path) -> None:
    """状態ファイルを置くディレクトリがまだ無いときも、ほかの利用者が作れる場所なら読まずに止まる。"""
    tree, held = tmp_path / "wt", tmp_path / "held"
    for path in (tree, held):
        path.mkdir()
    assert cli_brief._trusted_bytes(held / "a/b/state.json", tree) is None
    held.chmod(0o1777)
    with pytest.raises(ValueError):
        cli_brief._trusted_bytes(held / "a/b/state.json", tree)
    with pytest.raises(ValueError):
        cli_brief._trusted_bytes(tree / "a/state.json", tree)


def test_the_state_of_a_renumbered_pr_is_read_through_its_alias(tmp_path: Path) -> None:
    layout, tree = store.Layout(tmp_path / "base", False), tmp_path / "wt"
    tree.mkdir()
    with pytest.raises(ValueError):
        cli_brief._state_by_descriptor(layout, 9, tree)
    store.write_object(layout.state_path(7), {store.ORIGIN_KEY: 7, store.CURRENT_KEY: 9})
    store.write_object(layout.alias_path(9), {store.ORIGIN_KEY: 7})
    assert cli_brief._state_by_descriptor(layout, 9, tree) == {store.ORIGIN_KEY: 7, store.CURRENT_KEY: 9}


def test_brief_without_a_matching_document_does_not_ask_for_the_merge_target(work: Work, tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setattr(cli_brief, "_approval_base", lambda *a: pytest.fail("マージ先を取得した"))
    assert _brief(capsys, work, tmp_path / "brief.md", "--issue", "99", base=None)[0] == 0
