"""作った一時ファイルと固定のファイルの後始末と、起動の直前の確かめ（#5138）。値はすべて偽の値で、実のキー・ネットワークを使わない。"""

from __future__ import annotations

import errno
import os

import pytest

from ndf.domains.relay import account_choice, made_files
from relay_children import child_env, key_src, put_book, register


@pytest.fixture(autouse=True)
def cli_version(monkeypatch):
    """起動する Claude Code のバージョン。偽のバージョンで、実の CLI を打たない（CI には `claude` が無く、関所の確かめが `key_gate` になる）。"""
    monkeypatch.setattr(account_choice, "claude_version", lambda env, cwd, exe_of=None: "2.1.330")


def _linked_key(tmp_path):
    """settings を `linked` へのリンクにして起動の用意をした `Built` と、リンクのパス。"""
    store = register(tmp_path)
    put_book(store)
    s, _, env = child_env(tmp_path)
    target = tmp_path / "linked"
    target.mkdir(mode=0o700)
    d = account_choice.settings_path(s.state_dir)
    d.parent.mkdir(parents=True, exist_ok=True)
    d.symlink_to(target, target_is_directory=True)
    got = account_choice.key_target(env, store, s.state_dir, account_choice.LaunchArgs(tmp_path, key_src(tmp_path)), None)
    assert isinstance(got, account_choice.Built), got
    return got, d, target


def test_5138_key_target_hands_paths_that_do_not_go_through_the_settings_link(tmp_path):
    """r2-2: 子へ渡すパスと後始末のパスはリンク先の実パスで、起動の後に settings のリンクを切り替えても作ったファイルを消す。"""
    got, d, target = _linked_key(tmp_path)
    assert got.settings_file.parent == target and got.pin_file.parent == target
    assert got.argv[got.argv.index("--settings") + 1] == str(got.settings_file)
    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    d.unlink()
    d.symlink_to(other, target_is_directory=True)
    (other / got.pin_file.name).write_text("利用者のファイル", encoding="utf-8")
    assert made_files.in_place(got.settings_file, got.pin_file, got.owned)
    made_files.drop_made(got.owned)
    assert list(target.iterdir()) == [] and (other / got.pin_file.name).exists()


def test_5138_in_place_rejects_a_hard_link_in_another_directory(tmp_path):
    """r6-4: 作ったファイルへのハードリンクを別のディレクトリに置いて、そちらのパスを子へ渡しても、起動の直前の確認を通さない。"""
    got, _, _ = _linked_key(tmp_path)
    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    linked = [other / got.settings_file.name, other / got.pin_file.name]
    for src, dst in zip((got.settings_file, got.pin_file), linked):
        os.link(src, dst)
    assert made_files.in_place(got.settings_file, got.pin_file, got.owned)
    assert not made_files.in_place(*linked, got.owned)


def test_5138_cleanup_does_not_touch_a_mark(tmp_path):
    """r4-3・r6-7: 後始末は払い出しのマーク（.pin.ok）に触れない（別のプロセスが作り、作ったものと確かめられない。利用者が置いた同名のファイルも消さない）。"""
    got, _, target = _linked_key(tmp_path)
    mark = target / got.pin_file.name.replace(".json", ".ok")
    mark.write_text("利用者のファイル", encoding="utf-8")
    made_files.drop_made(got.owned)
    assert [p.name for p in target.iterdir()] == [mark.name]


@pytest.mark.parametrize("which", ["settings_file", "pin_file"])
def test_5138_cleanup_keeps_a_file_that_replaced_the_one_it_made(tmp_path, which):
    """r5-4: 作ったファイルを消して同じ名前に置き直したファイルは、同じ inode を使い回していても後始末で消さない。"""
    got, _, target = _linked_key(tmp_path)
    path = getattr(got, which)
    path.unlink()
    path.write_text("利用者のファイル", encoding="utf-8")
    made_files.drop_made(got.owned)
    assert path.read_text(encoding="utf-8") == "利用者のファイル"
    assert [p.name for p in target.iterdir()] == [path.name]


def test_5138_cleanup_does_not_move_what_it_has_not_confirmed(tmp_path):
    """r5-2・r5-5: 後始末は、作ったと確かめていないもの（同じ名前のディレクトリ）を元のパスから動かさず、退避の名前も残さない。"""
    got, _, target = _linked_key(tmp_path)
    got.pin_file.unlink()
    got.pin_file.mkdir()
    made_files.drop_made(got.owned)
    assert got.pin_file.is_dir() and [p.name for p in target.iterdir()] == [got.pin_file.name]


def test_5138_cleanup_does_not_touch_a_namesake_after_the_directory_moved(tmp_path):
    """r3-3・r4-4: 起動の用意の後に作ったディレクトリを移し、同じパスに同名のファイルを置くと、起動の直前の確かめは通らない。
    後始末は、移した先の作ったファイルを回収し、同じパスの同名のファイルには触れない。"""
    got, _, target = _linked_key(tmp_path)
    moved = tmp_path / "moved"
    target.rename(moved)
    target.mkdir()
    for p in (got.settings_file, got.pin_file):
        p.write_text("利用者のファイル", encoding="utf-8")
    assert not made_files.in_place(got.settings_file, got.pin_file, got.owned)
    assert account_choice.reverify(got, tmp_path) == "key_record"
    made_files.drop_made(got.owned)
    assert got.settings_file.exists() and got.pin_file.exists() and list(moved.iterdir()) == []
    made_files.drop_made(got.owned)  # 何度呼んでもよい


def test_5138_write_new_removes_what_it_made_when_writing_fails(tmp_path, monkeypatch):
    """r3-5: 作った後に書けなければ、作ったファイル（元の --settings の秘密を写しうるもの）を残さない。

    作ったファイルの記述子は閉じずに `Owned` へ渡すので、`write_new` の中でクローズが失敗する経路は無い（閉じるのは `drop_made`）。
    """
    dfd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)

    def failing(fd, data):
        raise OSError(errno.ENOSPC, "書き込みの失敗")

    try:
        monkeypatch.setattr(os, "write", failing)
        with pytest.raises(OSError):
            made_files.write_new(dfd, "made.json", "{}")
        monkeypatch.undo()
        assert not (tmp_path / "made.json").exists()
    finally:
        monkeypatch.undo()
        os.close(dfd)
