"""`ndf records requirements show`・`stamp`（`ndf.domains.records.requirements_cmd`）のテスト（#4735 の詳細設計の「読むコマンド」）。"""

from __future__ import annotations

import errno
import os
import re
import stat
from pathlib import Path

import git_sandbox
import pytest

from ndf import cli
from ndf.adapters.git import Git
from ndf.contracts import result, worker_paths_swap
from ndf.core import requirements_decide as rd
from ndf.domains.records import requirements_cmd

REQ = "issues/issue-7-requirements.md"
PLAN = "issues/issue-7-plan.md"
_LOCK_PLACE = requirements_cmd.lock_place


@pytest.fixture(autouse=True)
def _locks(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """stamp のロックの保存先を、作業場所の外の一時ディレクトリへ向ける（本物のホームの下へ書かない）。"""
    place = tmp_path_factory.mktemp("locks")
    monkeypatch.setattr(requirements_cmd, "lock_place", lambda: place)
    return place


def _doc(number: int = 7, criteria: str = "- [ ] 甲が動く\n- [ ] 乙が動く\n") -> str:
    return f"# 要求\n\n元の Issue: https://github.com/o/r/issues/{number}\n\n## 受け入れ条件\n\n{criteria}"


def _plan(cell: str = "1・2") -> str:
    return "\n".join(
        [
            "# 7: 計画",
            "",
            "## タスク分解",
            "",
            "### Task 1: 作業",
            "",
            "## レビューの単位",
            "",
            "| 単位 | 含むタスク | 満たす受け入れ条件 |",
            "| --- | --- | --- |",
            f"| 本体 | Task 1 | {cell} |",
            "",
        ]
    )


def _commit(repo: Path, message: str) -> str:
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "--allow-empty", "-qm", message)
    return git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    git_sandbox.sh(root, "remote", "add", "origin", "https://github.com/o/r.git")
    git_sandbox.sh(root, "update-ref", "refs/remotes/origin/main", _commit(root, "root"))
    (root / "issues").mkdir()
    (root / REQ).write_text(_doc(), encoding="utf-8")
    return root


def _run(capsys: pytest.CaptureFixture[str], last_result, repo: Path, *argv: str) -> tuple[int, dict]:
    code = cli.main(["records", "--cwd", str(repo), "requirements", *argv])
    got = last_result(capsys.readouterr().out)
    assert result.errors(got, code) == []
    return code, got


def _show(capsys, last_result, repo: Path, *argv: str) -> tuple[int, dict]:
    return _run(capsys, last_result, repo, "show", "--base", "main", *argv)


def _stamp(capsys, last_result, repo: Path, plan: str = PLAN) -> tuple[int, dict]:
    return _run(capsys, last_result, repo, "stamp", "--base", "main", "--plan", plan)


def test_show_returns_one_item_for_the_repeated_number(repo: Path, capsys, last_result) -> None:
    code, got = _show(capsys, last_result, repo, "--issue", "7", "--issue", "7")
    assert code == 0
    (item,) = got["items"]
    digest = rd.criteria_list_digest(rd.criteria_of(_doc()))
    assert item == {"path": REQ, "source": "worktree", "commit": None, "issue": 7, "criteria_digest": digest, "body": _doc()}


def test_show_with_ref_reads_only_the_tree_of_the_commit(repo: Path, capsys, last_result) -> None:
    at = _commit(repo, "add")
    (repo / REQ).write_text(_doc(criteria="- [ ] 直した\n"), encoding="utf-8")
    _, got = _show(capsys, last_result, repo, "--issue", "7", "--ref", at)
    (item,) = got["items"]
    assert (item["source"], item["commit"], item["body"]) == ("tree", at, _doc())


def test_show_names_the_missing_numbers_as_gaps(repo: Path, capsys, last_result) -> None:
    code, got = _show(capsys, last_result, repo, "--issue", "7", "--issue", "9")
    assert (code != 0, got["cause"]["kind"]) == (True, "incomplete")
    assert [gap["name"] for gap in got["gaps"]] == ["#9"]


def test_show_passes_the_cause_of_the_reading(repo: Path, capsys, last_result) -> None:
    (repo / REQ).write_text(_doc(number=8), encoding="utf-8")
    code, got = _show(capsys, last_result, repo, "--issue", "7")
    assert (code != 0, got["cause"]["kind"]) == (True, "check_failed")


def test_show_without_a_base_and_a_strategy_stops(repo: Path, capsys, last_result) -> None:
    code, got = _run(capsys, last_result, repo, "show", "--issue", "7")
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")


def test_show_out_writes_the_body_owner_only_and_returns_the_path(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "issue-7-requirements.md").write_text("前", encoding="utf-8")
    (out / "issue-7-requirements.md").chmod(0o644)
    _, got = _show(capsys, last_result, repo, "--issue", "7", "--out", str(out))
    (item,) = got["items"]
    assert "body" not in item
    written = Path(item["body_path"])
    assert written == out / "issue-7-requirements.md"
    assert written.read_text(encoding="utf-8") == _doc()
    assert stat.S_IMODE(written.stat().st_mode) == 0o600


def test_show_out_refuses_the_issues_folder_of_the_worktree(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    (tmp_path / "alias").symlink_to(repo / "issues")
    at = _commit(repo, "add")
    (repo / REQ).write_text(_doc(criteria="- [ ] 未コミットの直し\n"), encoding="utf-8")
    for out in (repo / "issues", tmp_path / "alias"):
        code, got = _show(capsys, last_result, repo, "--issue", "7", "--ref", at, "--out", str(out))
        assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert "未コミットの直し" in (repo / REQ).read_text(encoding="utf-8")


def test_show_out_writes_nothing_when_a_name_is_a_link(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    (repo / "issues" / "issue-8-requirements.md").write_text(_doc(number=8), encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    target = tmp_path / "target"
    target.write_text("利用者の中身", encoding="utf-8")
    (out / "issue-8-requirements.md").symlink_to(target)
    code, got = _show(capsys, last_result, repo, "--issue", "7", "--issue", "8", "--out", str(out))
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert sorted(p.name for p in out.iterdir()) == ["issue-8-requirements.md"]
    assert target.read_text(encoding="utf-8") == "利用者の中身"


def test_stamp_writes_the_digest_line_and_returns_the_cited_sentences(repo: Path, capsys, last_result) -> None:
    (repo / PLAN).write_text(_plan(), encoding="utf-8")
    code, got = _stamp(capsys, last_result, repo)
    assert code == 0
    digest = rd.criteria_list_digest(rd.criteria_of(_doc()))
    assert [(i["issue"], i["number"], i["text"], i["criteria_digest"]) for i in got["items"]] == [
        (7, 1, "甲が動く", digest),
        (7, 2, "乙が動く", digest),
    ]
    text = (repo / PLAN).read_text(encoding="utf-8")
    assert f"受け入れ条件のハッシュ値: #7={digest}\n" in text
    assert text.replace(f"受け入れ条件のハッシュ値: #7={digest}\n\n", "") == _plan()


def test_stamp_replaces_the_old_digest_line(repo: Path, capsys, last_result) -> None:
    (repo / PLAN).write_text(_plan(), encoding="utf-8")
    _stamp(capsys, last_result, repo)
    (repo / REQ).write_text(_doc(criteria="- [ ] 乙が動く\n- [ ] 甲が動く\n"), encoding="utf-8")
    _, got = _stamp(capsys, last_result, repo)
    text = (repo / PLAN).read_text(encoding="utf-8")
    assert text.count("受け入れ条件のハッシュ値:") == 1
    assert f"#7={got['items'][0]['criteria_digest']}" in text


def test_stamp_writes_the_file_numbers_when_no_criterion_is_cited(repo: Path, capsys, last_result) -> None:
    (repo / PLAN).write_text(_plan("無し"), encoding="utf-8")
    code, got = _stamp(capsys, last_result, repo)
    assert (code, got["items"]) == (0, [])
    assert "受け入れ条件のハッシュ値: #7=" in (repo / PLAN).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("name", "content"),
    [
        (REQ, None),
        ("issues/issue-7-design.md", _plan()),
        ("issues/issue-8-plan.md", _plan("7:1")),
        ("docs/issue-7-plan.md", _plan()),
        (PLAN, "# 単位のセクションが無い\n"),
        (PLAN, _plan("3")),
    ],
)
def test_stamp_refuses_what_is_not_a_plan_of_the_issue(repo: Path, capsys, last_result, name: str, content: str | None) -> None:
    if content is not None:
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text(content, encoding="utf-8")
    before = (repo / name).read_bytes()
    code, got = _stamp(capsys, last_result, repo, name)
    assert (code != 0, got["cause"]["kind"]) == (True, "invalid")
    assert (repo / name).read_bytes() == before


def test_stamp_refuses_a_link_to_a_plan(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    real = tmp_path / "issue-7-plan.md"
    real.write_text(_plan(), encoding="utf-8")
    (repo / PLAN).symlink_to(real)
    code, got = _stamp(capsys, last_result, repo)
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert real.read_text(encoding="utf-8") == _plan()


def test_stamp_refuses_a_huge_span_by_the_number_of_criteria_without_expanding_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "issues").mkdir()
    (tmp_path / PLAN).write_text(_plan("1〜999999999999"), encoding="utf-8")
    doc = rd.parse_doc(REQ, _doc().encode("utf-8"), source="worktree", commit=None, repo="o/r")
    monkeypatch.setattr(requirements_cmd.requirements_docs, "find", lambda numbers, **kw: [doc])
    with pytest.raises(requirements_cmd._Stop) as e:
        requirements_cmd.stamp_plan(tmp_path, PLAN, git=Git(tmp_path), repo="o/r", base="main", remote="origin")
    assert e.value.kind == "invalid"
    assert (tmp_path / PLAN).read_text(encoding="utf-8") == _plan("1〜999999999999")


def test_stamp_writes_nothing_when_the_plan_changed_after_reading(repo: Path, capsys, last_result, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / PLAN).write_text(_plan(), encoding="utf-8")
    real = requirements_cmd.requirements_docs.find

    def find(numbers, **kw):
        (repo / PLAN).write_text(_plan("1"), encoding="utf-8")
        return real(numbers, **kw)

    monkeypatch.setattr(requirements_cmd.requirements_docs, "find", find)
    code, got = _stamp(capsys, last_result, repo)
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert (repo / PLAN).read_text(encoding="utf-8") == _plan("1")


@pytest.fixture
def plain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Git を起動しない作業場所。計画を置き、要求仕様書の読み出しを差し替える（Git との接続は CLI のテストが確かめる）。"""
    (tmp_path / "issues").mkdir()
    (tmp_path / PLAN).write_text(_plan(), encoding="utf-8")
    doc = rd.parse_doc(REQ, _doc().encode("utf-8"), source="worktree", commit=None, repo="o/r")
    monkeypatch.setattr(requirements_cmd.requirements_docs, "find", lambda numbers, **kw: [doc])
    return tmp_path


def _stamp_plain(root: Path) -> list[dict]:
    return requirements_cmd.stamp_plan(root, PLAN, git=Git(root), repo="o/r", base="main", remote="origin")


def _leave_an_interrupted_swap(root: Path, data: str, *, swapped: bool = True) -> Path:
    """前回の書き直しが止まり、復旧用のディレクトリに `data` を残した状態を作る。

    `swapped` なら入れ替えた直後（記録の inode は元のパスへ出た新しい内容のファイル）、偽なら入れ替えの前（記録の inode は `data`）。
    """
    left = root / "issues" / worker_paths_swap.recovery_dirname("issue-7-plan.md")
    left.mkdir(mode=0o700)
    (left / "data").write_text(data, encoding="utf-8")
    prepared = (root / PLAN).stat() if swapped else (left / "data").stat()
    (left / "record").write_bytes(b"ndf-replace-unchanged 1\nissue-7-plan.md\n" + f"{prepared.st_dev} {prepared.st_ino}\n".encode())
    return left


def test_stamp_stops_on_an_interrupted_swap_that_holds_a_save(plain: Path) -> None:
    # 入れ替える直前に保存が入り、入れ替えた直後に止まった残りを照らさずに続けない（PR 4831 r1-6）
    left = _leave_an_interrupted_swap(plain, _plan("1"))
    with pytest.raises(requirements_cmd._Stop) as e:
        _stamp_plain(plain)
    assert e.value.kind == "precondition" and str(left / "data") in e.value.detail
    assert (plain / PLAN).read_text(encoding="utf-8") == _plan()
    assert (left / "data").read_text(encoding="utf-8") == _plan("1")


def test_stamp_drops_an_interrupted_swap_that_lacks_no_edit_and_goes_on(plain: Path) -> None:
    # 残りがハッシュ値の行のほかは今の計画と同じなら、失うものが無いので消して続ける（PR 4831 r1-6）
    left = _leave_an_interrupted_swap(plain, _plan())
    _stamp_plain(plain)
    assert not left.exists()
    assert "受け入れ条件のハッシュ値: #7=" in (plain / PLAN).read_text(encoding="utf-8")


def test_stamp_stops_when_the_leftover_could_not_be_dropped(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 照らした後に残りが変わって片付けられなければ、済んだと扱わずに回収先を添えて止まる（PR 4831 r3-7）
    left = _leave_an_interrupted_swap(plain, _plan())
    monkeypatch.setattr(worker_paths_swap, "drop_interrupted", lambda wd, found, **kw: False)
    with pytest.raises(requirements_cmd._Stop) as e:
        _stamp_plain(plain)
    assert e.value.kind == "precondition" and str(left / "data") in e.value.detail
    assert (plain / PLAN).read_text(encoding="utf-8") == _plan()


def test_stamp_resumes_after_stopping_before_the_swap(plain: Path) -> None:
    # 入れ替えの前に止まった書きかけの出力は、元の計画が変わっていないので、打ち直すと消して書き直す（PR 4831 r2-5・r2-6）
    left = _leave_an_interrupted_swap(plain, "書きかけ", swapped=False)
    _stamp_plain(plain)
    assert not left.exists()
    assert "受け入れ条件のハッシュ値: #7=" in (plain / PLAN).read_text(encoding="utf-8")


def test_stamp_keeps_a_recovery_folder_it_did_not_make(plain: Path) -> None:
    # NDF が作った形と確かめられないディレクトリは、中を消さずに止まる（PR 4831 r2-4）
    left = _leave_an_interrupted_swap(plain, _plan())
    (left / "note").write_text("利用者のメモ", encoding="utf-8")
    with pytest.raises(requirements_cmd._Stop) as e:
        _stamp_plain(plain)
    assert e.value.kind == "precondition"
    assert sorted(p.name for p in left.iterdir()) == ["data", "note", "record"]
    assert (plain / PLAN).read_text(encoding="utf-8") == _plan()


def test_stamp_points_at_the_free_space_when_the_record_is_cut_short(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 記録の短い書き込みは権限でなく容量や上限で起きるので、権限を直す案内を出さない。計画は更新しない（PR 4831 r13-4）
    real_write = os.write
    # 記録の先頭行の書き込みだけを短くする（ロックのファイルの受け持ちの一覧は書き切る）
    monkeypatch.setattr(
        os, "write", lambda fd, text: real_write(fd, text[:3] if bytes(text).startswith(b"ndf-replace-unchanged") else text)
    )
    with pytest.raises(requirements_cmd._Stop) as e:
        _stamp_plain(plain)
    assert e.value.kind == "precondition" and "空き容量" in e.value.detail and "権限" not in e.value.detail
    assert (plain / PLAN).read_text(encoding="utf-8") == _plan()
    assert not (plain / "issues" / worker_paths_swap.recovery_dirname("issue-7-plan.md")).exists()


def test_stamp_keeps_both_failures_when_the_cleanup_after_a_short_write_fails(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 短い書き込みの後に片付けも落ちたら、容量の案内と書けなかった記録のパスに、残ったディレクトリの場所を添える。
    # 消せる状態に戻して打ち直すと、NDF が残りを片付けて計画を更新する（PR 4831 r14-1・r14-2・r14-3・r14-4）
    left = plain / "issues" / worker_paths_swap.recovery_dirname("issue-7-plan.md")
    real_write, real_unlink = os.write, os.unlink
    inode_line = re.compile(rb"[0-9]+ [0-9]+\n")
    # inode の行の書き込みだけを短くし、記録の削除だけを落とす
    monkeypatch.setattr(os, "write", lambda fd, text: real_write(fd, text[:4] if inode_line.fullmatch(bytes(text)) else text))

    def unlink(path, *, dir_fd=None):
        if path == "record":
            raise PermissionError(errno.EACCES, "Permission denied")
        return real_unlink(path, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(requirements_cmd._Stop) as e:
        _stamp_plain(plain)
    detail = e.value.detail
    assert e.value.kind == "precondition" and "空き容量" in detail
    assert str(left / "record") in detail and f"復旧用のディレクトリ {left} を片付けられなかった" in detail
    assert sorted(p.name for p in left.iterdir()) == ["record"]
    assert (plain / PLAN).read_text(encoding="utf-8") == _plan()
    monkeypatch.setattr(os, "write", real_write)
    monkeypatch.setattr(os, "unlink", real_unlink)
    _stamp_plain(plain)
    assert not left.exists()
    assert "受け入れ条件のハッシュ値: #7=" in (plain / PLAN).read_text(encoding="utf-8")


def test_stamp_names_the_file_it_could_not_write_for_lack_of_space(plain: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 容量の不足で書けなかったときは、書けなかったファイルのパスを添える（ホームと作業場所が別のファイルシステムでも直す先が分かる。PR 4831 r14-2）
    def full(fd, data, offset):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "pwrite", full)
    with pytest.raises(requirements_cmd._Stop) as e:
        _stamp_plain(plain)
    assert e.value.kind == "precondition" and "空き容量" in e.value.detail
    assert "swap-" in e.value.detail and ".lock" in e.value.detail
    assert (plain / PLAN).read_text(encoding="utf-8") == _plan()


def test_stamp_lock_place_does_not_follow_the_state_variables(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # 状態の保存先の環境変数が違う実行どうしも、同じ計画には同じロックを取る（PR 4831 r5-1）
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "a"))
    first = _LOCK_PLACE()
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "b"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "c"))
    monkeypatch.setenv("HOME", str(tmp_path / "d"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "e"))
    assert _LOCK_PLACE() == first


@pytest.mark.parametrize("account", ["missing", "read_only"])
def test_stamp_lock_place_falls_back_to_a_place_per_uid(account: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # アカウント情報に無い UID（任意の UID のコンテナ）も、書けないホームも、落ちずに UID ごとの共有の保存先を使う（PR 4831 r6-6・r6-10）
    home = tmp_path / "home"
    home.mkdir()

    def account_of(uid: int):
        if account == "missing":
            raise KeyError(uid)
        return type("Entry", (), {"pw_dir": str(home)})()

    monkeypatch.setattr(requirements_cmd.pwd, "getpwuid", account_of)
    monkeypatch.setattr(requirements_cmd, "_can_create_in", lambda place: False)
    got = _LOCK_PLACE()
    assert got == Path("/tmp") / f"{requirements_cmd.identity.load().name}-stamp-{requirements_cmd.os.geteuid()}"


def test_stamp_lock_place_uses_the_account_home_when_it_is_writable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(requirements_cmd.pwd, "getpwuid", lambda uid: type("Entry", (), {"pw_dir": str(home)})())
    assert _LOCK_PLACE() == home / ".local" / "state" / requirements_cmd.identity.load().name


def test_stamp_stops_when_the_lock_place_is_in_the_worktree(repo: Path, capsys, last_result, monkeypatch: pytest.MonkeyPatch) -> None:
    # ロックの保存先が作業場所の中にあれば、強制終了で残ったロックが git status に出るので、何も書かずに止まる（PR 4831 r5-7）
    (repo / PLAN).write_text(_plan(), encoding="utf-8")
    monkeypatch.setattr(requirements_cmd, "lock_place", lambda: repo / ".local" / "state" / "ndf")
    code, got = _stamp(capsys, last_result, repo)
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert not (repo / ".local").exists()
    assert (repo / PLAN).read_text(encoding="utf-8") == _plan()
