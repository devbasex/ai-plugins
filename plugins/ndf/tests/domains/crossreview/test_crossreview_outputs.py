"""`ndf.domains.crossreview.outputs`: 出力の片付けと書き込み（PR 4638 の C4、利用者が選んだ判断 A）。"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import outputs, report_decide


def _settle(path: Path) -> None:
    outputs.check(path)
    outputs.clear_previous(path)


def test_output_written_by_the_previous_run_is_emptied_in_place(tmp_path: Path) -> None:
    """前の起動が書いた出力は、同じファイル（inode と権限）のまま空に戻し、記録を消す（r1-3）。"""
    out = tmp_path / "h"
    out.touch(mode=0o600)
    out.chmod(0o600)
    outputs.write_recorded(out, "a" * 40 + "\n")
    before = out.stat()
    _settle(out)
    after = out.stat()
    assert out.read_text(encoding="utf-8") == ""
    assert (after.st_ino, stat.S_IMODE(after.st_mode)) == (before.st_ino, 0o600)
    assert not outputs.owner_record(out).exists()


def test_record_is_readable_only_by_the_owner(tmp_path: Path) -> None:
    """記録は umask によらず所有者だけが読める（出力の値を他の利用者に見せない。r1-3）。"""
    out = tmp_path / "h"
    old = os.umask(0o022)
    try:
        outputs.write_recorded(out, "x\n")
    finally:
        os.umask(old)
    assert stat.S_IMODE(outputs.owner_record(out).stat().st_mode) == 0o600


@pytest.mark.parametrize("recorded", [None, "b" * 40 + "\n"], ids=["no-record", "other-text"])
def test_file_not_matching_the_record_is_kept(tmp_path: Path, recorded: str | None) -> None:
    """記録が無いか記録と一致しない中身のあるファイルは、変えずに `Unowned`（記録も残す）。"""
    out = tmp_path / "h"
    if recorded is not None:
        outputs.write_recorded(out, recorded)
    out.write_text("利用者のデータ\n", encoding="utf-8")
    with pytest.raises(outputs.Unowned):
        outputs.check(out)
    assert out.read_text(encoding="utf-8") == "利用者のデータ\n"
    assert outputs.owner_record(out).exists() == (recorded is not None)


def test_same_text_in_another_file_is_kept(tmp_path: Path) -> None:
    """記録と同じ中身でも、記録と別のファイル（利用者が作り直した）は変えずに `Unowned`（r1-2）。

    置き換え先は元のファイルが残っている間に作るので、inode は必ず元と違う（r2-5）。"""
    out = tmp_path / "h"
    outputs.write_recorded(out, "x\n")
    other = tmp_path / "other"
    other.write_text("x\n", encoding="utf-8")
    assert other.stat().st_ino != out.stat().st_ino
    os.replace(other, out)
    with pytest.raises(outputs.Unowned):
        outputs.check(out)
    assert out.read_text(encoding="utf-8") == "x\n"


@pytest.mark.parametrize(("written", "held"), [("abcdef\n", b"abc"), ("あ\n", b"\xe3\x81")], ids=["shortened", "cut-in-a-character"])
def test_output_differing_from_the_record_in_the_same_file_is_kept(tmp_path: Path, written: str, held: bytes) -> None:
    """記録と同じファイルでも、中身全体が記録と一致しなければ（利用者が短く編集した・UTF-8 の文字の途中まで）変えずに
    `Unowned`（r2-5・r2-8）。"""
    out = tmp_path / "h"
    outputs.write_recorded(out, written)
    with out.open("r+b") as f:
        f.truncate(0)
        f.write(held)
    with pytest.raises(outputs.Unowned):
        outputs.check(out)
    assert out.read_bytes() == held


def test_write_leaves_only_the_output_and_the_record(tmp_path: Path) -> None:
    """記録は一時のファイルから置き換えるので、書いた後に一時のファイルは残らない（r2-6）。"""
    out = tmp_path / "h"
    outputs.write_recorded(out, "x\n")
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted([out.name, outputs.owner_record(out).name])


def test_record_not_written_by_ndf_is_kept(tmp_path: Path) -> None:
    """隣の記録が NDF の記録と読めなければ、出力も記録も変えずに `Unowned`。"""
    out = tmp_path / "h"
    outputs.owner_record(out).write_text("利用者のメモ", encoding="utf-8")
    with pytest.raises(outputs.Unowned):
        outputs.check(out)
    assert outputs.owner_record(out).read_text(encoding="utf-8") == "利用者のメモ"


def test_symlink_output_is_kept(tmp_path: Path) -> None:
    """出力先がシンボリックリンクなら、リンクもリンク先も変えずに `Unowned`。"""
    target = tmp_path / "target"
    target.write_text("", encoding="utf-8")
    out = tmp_path / "h"
    out.symlink_to(target)
    with pytest.raises(outputs.Unowned):
        outputs.check(out)
    assert out.is_symlink() and target.exists()


def test_empty_output_is_kept_and_written(tmp_path: Path) -> None:
    """空のファイルは残し、同じファイルへ書ける。"""
    out = tmp_path / "h"
    out.write_text("", encoding="utf-8")
    ino = out.stat().st_ino
    _settle(out)
    outputs.write_recorded(out, "x\n")
    assert out.read_text(encoding="utf-8") == "x\n" and out.stat().st_ino == ino


def test_missing_parent_is_an_os_error(tmp_path: Path) -> None:
    """親のディレクトリが無ければ `OSError`（相手役を起動する前に止める）。"""
    with pytest.raises(OSError):
        outputs.check(tmp_path / "no-such-dir" / "h")


@pytest.mark.skipif(os.geteuid() == 0, reason="root はディレクトリの権限に関わらず作れる")
def test_record_that_cannot_be_created_is_an_os_error(tmp_path: Path) -> None:
    """空の出力に書けても、隣に記録を作れなければ相手役を起動する前に `OSError`（r1-6）。"""
    out = tmp_path / "h"
    out.write_text("", encoding="utf-8")
    tmp_path.chmod(0o500)
    try:
        with pytest.raises(OSError):
            outputs.check(out)
    finally:
        tmp_path.chmod(0o700)


def test_failed_write_leaves_an_empty_output_and_no_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """出力を書き切れなかった起動は、その場で出力を空に戻し記録を消すので、同じ引数で打ち直せる（r3-3・r3-4）。"""
    out = tmp_path / "h"
    out.touch()
    out.chmod(0o600)
    calls: list[Path] = []
    real = outputs._write_once

    def short(fd: int, data: bytes, path: Path) -> None:
        calls.append(path)
        if path == out:
            os.write(fd, data[:3])
            raise OSError("書き切れない")
        real(fd, data, path)

    monkeypatch.setattr(outputs, "_write_once", short)
    with pytest.raises(OSError):
        outputs.write_recorded(out, "a" * 40 + "\n")
    assert calls == [outputs.owner_record(out), out]
    assert out.read_bytes() == b"" and stat.S_IMODE(out.stat().st_mode) == 0o600
    assert not outputs.owner_record(out).exists()
    monkeypatch.setattr(outputs, "_write_once", real)
    _settle(out)


def test_empty_record_counts_as_no_record(tmp_path: Path) -> None:
    """記録を作った直後に終了して残った空の記録は、記録が無いのと同じに扱い、片付けで消す（r2-6）。"""
    out = tmp_path / "h"
    out.touch()
    outputs.owner_record(out).touch()
    _settle(out)
    assert out.exists() and not outputs.owner_record(out).exists()


# --- 責了とテストの記録（#4850 の受け入れ条件 6） -----------------------------------------------------------

SELF_REVIEW = "直した差分を読み直し、境界の値を確かめた"
SHA = "c" * 40
TESTS = {
    "head": SHA,
    "settings": "d",
    "status": fin.TEST_PASSED,
    "runs": [
        {"suite": "py", "command": "pytest tests/a.py", "files": ["tests/a.py"], "head": SHA, "passed": True, "reused": False},
        {"suite": "py", "command": "pytest tests/b.py", "files": ["tests/b.py"], "head": "b" * 40, "passed": True, "reused": True},
    ],
    "unrunnable": ["tests/c.sh"],
}
SIGNED = {"commit": SHA, "self_review": SELF_REVIEW, fin.MVV_CHECKED: True}


def _signed_state() -> dict:
    rounds = [
        {"round": 1, "kind": "normal", "last": False, "head": "a" * 40, "verdict": "changes_required"},
        {
            "round": 2,
            "kind": "extension",
            "extended": "rerun",
            "last": True,
            "head": "b" * 40,
            "verdict": fin.SIGNED_OFF,
            "fix": {"commit": SHA, "pushed": SHA, "fixed": ["r2-1"], "self_review": SELF_REVIEW},
            "tests": TESTS,
            "signed_off": SIGNED,
        },
    ]
    return {"rounds": rounds, "findings": []}


def test_issue_4850_6_result_outputs_carry_the_signed_off_commit_and_its_tests_but_not_the_self_review() -> None:
    got = report_decide.result_outputs(SIGNED, TESTS)
    assert got["signed_off"]["commit"] == SHA
    assert [(t["command"], t["passed"]) for t in got["signed_off"]["tests"]] == [("pytest tests/a.py", True), ("pytest tests/b.py", True)]
    assert got["tests"]["status"] == fin.TEST_PASSED and got["tests"]["head"] == SHA
    assert SELF_REVIEW not in repr(got)


def test_issue_4850_6_result_outputs_without_a_sign_off_carry_only_the_tests() -> None:
    assert "signed_off" not in report_decide.result_outputs(None, TESTS)
    assert report_decide.result_outputs(None, None) == {}


def test_issue_4850_6_the_record_comment_says_signed_off_with_the_commit_and_the_tests() -> None:
    body = report_decide.comment(7, _signed_state(), report_decide.final_of(_signed_state()))
    assert report_decide.final_of(_signed_state()) == fin.SIGNED_OFF
    assert report_decide.FINAL_LABEL[fin.SIGNED_OFF] in body
    assert f"`{SHA[:9]}`" in body and "pytest tests/a.py" in body and "tests/c.sh" in body
    assert SELF_REVIEW not in body


def test_issue_4850_the_round_table_shows_the_kind_and_the_test_status() -> None:
    rows = report_decide._round_rows(_signed_state()["rounds"])
    assert "種類" in rows[0] and "テスト" in rows[0]
    assert "延長（rerun）" in rows[3] and fin.TEST_PASSED in rows[3]
    assert len({r.count(" | ") for r in rows}) == 1


def test_issue_4850_unrunnable_files_are_listed_only_when_there_are_some() -> None:
    data = _signed_state()
    data["rounds"][-1]["tests"] = {**TESTS, "unrunnable": []}
    assert "手元で実行しなかった" not in report_decide.comment(7, data, fin.SIGNED_OFF)
