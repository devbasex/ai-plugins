"""旧い形のパス（`issues/issue-<番号>-requirements.md`）で記録した要求仕様書の移送（#5300 の決定 3、PR 5371 の r1-3）。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from ndf.core import issue_docs
from ndf.progress import command, requirements_stage, requirements_stage_legacy, requirements_stash, store
from ndf.progress.requirements_stage import MoveStep
from requirements_move import BODY, ISSUE, MOVED
from requirements_move import machine as _machine
from requirements_move import move as _move
from requirements_move import no_atomic_rename as _no_atomic_rename


# --- 旧い形のパスで記録した後に移行する（#5300 の決定 3「履歴を読む経路」） ------------------------------------------


def test_a_move_recorded_with_the_legacy_path_is_found_by_the_migrated_path(repo, tmp_path, capsys, last_result):
    # 旧い形のパスで記録した後に `migrate` を打つと問い合わせのパスは新しい形になるが、どちらも対応付けて照らすので見つかる
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    assert _move(capsys, last_result, tid, wt)[0] == 0
    asked = issue_docs.current_path(issue_docs.legacy_doc_path([ISSUE], "requirements.md"))
    root = command.store_root_of(Path.cwd())
    with store.open_store(store.default_url(root), root) as st:
        last, moved_to = requirements_stage._last_step(st, tid, asked, hashlib.sha256(BODY).hexdigest())
        assert last is MoveStep.DONE and moved_to is not None
        assert requirements_stage._last_step(st, tid, asked, "0" * 64) == (None, None)  # ほかの内容は別の移送
    code, again = _move(capsys, last_result, tid, wt)  # 再実行は移送済みとして終わり、結果は 1 回目と変わらない
    assert code == 0 and again["items"][0]["moved"] is False


def test_the_first_move_of_a_legacy_recorded_path_uses_the_migrated_path(repo, tmp_path, capsys, last_result):
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    legacy = issue_docs.legacy_doc_path([ISSUE], "requirements.md")
    entry = {"path": legacy, "sha256": hashlib.sha256(BODY).hexdigest()}
    root = command.store_root_of(Path.cwd())
    with store.open_store(store.default_url(root), root) as st:
        item = requirements_stage.move_one(st, tid, requirements_stage.move_target(repo, wt, [legacy, MOVED]), entry)
    assert item == {**entry, "moved": True} and (wt / MOVED).read_bytes() == BODY
    assert not (repo / MOVED).exists() and not (wt / legacy).exists()


LEGACY = issue_docs.legacy_doc_path([ISSUE], "requirements.md")
SHA = hashlib.sha256(BODY).hexdigest()
TID = "m-legacy"


def _old_stash(main: Path, body: bytes = BODY) -> Path:
    """移行の前のバージョンが `issues/` の直下の退避先へ退避を終えた状態。退避ファイルのパスを返す。"""
    old = main / Path(LEGACY).parent / requirements_stage._stash_name(TID, LEGACY)
    old.mkdir(parents=True, mode=0o700)
    (old / Path(LEGACY).name).write_bytes(body)
    return old / Path(LEGACY).name


def _adopt(main: Path) -> None:
    new_stash = requirements_stage._stash_name(TID, MOVED)
    requirements_stage_legacy.adopt_legacy_stash(main, LEGACY, SHA, requirements_stage._stash_name(TID, LEGACY), new_stash)


def _adopted(main: Path) -> Path:
    return main / Path(MOVED).parent / requirements_stage._stash_name(TID, MOVED) / Path(MOVED).name


@pytest.mark.parametrize("left", ["none", "original", "unlinking"])
def test_an_old_stash_is_moved_to_the_new_stash_after_settling_the_same_file(tmp_path, left):
    """旧い退避ファイルを新しい形の退避先へ移す。元の名前か `.unlinking` が同じ inode なら外して続ける（PR 5371 の r1-3・r2-2・r2-3）。"""
    kept = _old_stash(tmp_path)
    if left == "original":
        os.link(kept, tmp_path / LEGACY)
    elif left == "unlinking":
        os.link(kept, kept.with_name(kept.name + requirements_stage.UNLINKING))
    _adopt(tmp_path)
    assert _adopted(tmp_path).read_bytes() == BODY
    assert not kept.parent.exists() and not (tmp_path / LEGACY).exists()


EDITED = BODY + "直した\n".encode()
OTHER = "別のファイル\n".encode()


def test_another_file_on_the_original_name_is_kept_and_its_place_is_reported(tmp_path):
    """元の名前に退避ファイルと別のファイルがあれば、どちらも動かさずに元の名前の場所を知らせて止まる。"""
    kept = _old_stash(tmp_path)
    (tmp_path / LEGACY).write_bytes(OTHER)
    with pytest.raises(requirements_stage.MoveStopped) as stopped:
        _adopt(tmp_path)
    assert stopped.value.kept == tmp_path / LEGACY
    assert ((tmp_path / LEGACY).read_bytes(), kept.read_bytes()) == (OTHER, BODY) and not _adopted(tmp_path).exists()


@pytest.mark.parametrize("linked", [False, True], ids=["stash-only", "same-as-original"])
def test_an_old_stash_with_other_bytes_keeps_the_original_name_and_stops(tmp_path, linked):
    """記録の後に書き足した要求仕様書は、SHA-256 が合わないので空いた元の名前へ戻し、元の名前で開ける状態で止まる（PR 5371 の r3-2）。"""
    kept = _old_stash(tmp_path, EDITED)
    if linked:
        os.link(kept, tmp_path / LEGACY)
    with pytest.raises(requirements_stage.MoveStopped):
        _adopt(tmp_path)
    assert (tmp_path / LEGACY).read_bytes() == EDITED
    assert not kept.exists() and not _adopted(tmp_path).exists()


def test_another_file_left_as_unlinking_goes_back_to_the_free_original_name(tmp_path):
    """`.unlinking` に退避ファイルと別のファイルが残っていれば、空いた元の名前へ戻して止まる（今の形の移送と同じ処理）。"""
    kept = _old_stash(tmp_path)
    kept.with_name(kept.name + requirements_stage.UNLINKING).write_bytes(OTHER)
    with pytest.raises(requirements_stage.MoveStopped):
        _adopt(tmp_path)
    assert (tmp_path / LEGACY).read_bytes() == OTHER and kept.read_bytes() == BODY and not _adopted(tmp_path).exists()


def test_an_original_replaced_while_it_is_unlinked_goes_back_to_the_original_name(tmp_path, monkeypatch):
    """元の名前を `.unlinking` へ移す直前に別のファイルへ保存し直されても、移した後に照らして元の名前へ戻す（PR 5371 の r3-1）。"""
    kept = _old_stash(tmp_path)
    os.link(kept, tmp_path / LEGACY)
    rename = os.rename

    def save_then_rename(src, dst, **kwargs):
        (tmp_path / LEGACY).unlink()
        (tmp_path / LEGACY).write_bytes(OTHER)  # エディターの保存が新しいファイルを作る
        rename(src, dst, **kwargs)

    monkeypatch.setattr(requirements_stash.os, "rename", save_then_rename)
    with pytest.raises(requirements_stage.MoveStopped):
        _adopt(tmp_path)
    assert (tmp_path / LEGACY).read_bytes() == OTHER and kept.read_bytes() == BODY and not _adopted(tmp_path).exists()


def test_a_name_saved_right_before_the_restore_keeps_the_stashed_file(tmp_path, monkeypatch):
    """元の名前の点検の後、戻す直前に元の名前へ保存されても、戻す内容を退避先に残して止まる（PR 5371 の r4-1・r5-1）。"""
    kept = _old_stash(tmp_path, EDITED)
    rename = requirements_stash.rename_without_overwrite

    def save_then_rename(src, name, dst, new_name):
        if new_name == Path(LEGACY).name:
            (tmp_path / LEGACY).write_bytes(OTHER)  # エディターの保存が新しいファイルを作る
        rename(src, name, dst, new_name)

    monkeypatch.setattr(requirements_stash, "rename_without_overwrite", save_then_rename)
    with pytest.raises(requirements_stage.MoveStopped) as stopped:
        _adopt(tmp_path)
    assert stopped.value.kept == kept and kept.read_bytes() == EDITED and (tmp_path / LEGACY).read_bytes() == OTHER


def test_an_old_stash_moves_without_leaving_two_names_for_one_file(tmp_path):
    """旧い退避ファイルは新しい退避先へ 1 回の名前の変更で移り、同じファイルを 2 つの名前が指す途中の状態を残さない（r5-2・r5-3）。"""
    kept = _old_stash(tmp_path)
    _adopt(tmp_path)
    assert _adopted(tmp_path).read_bytes() == BODY and os.stat(_adopted(tmp_path)).st_nlink == 1 and not kept.parent.exists()


def test_another_file_in_the_new_stash_is_not_overwritten(tmp_path):
    kept = _old_stash(tmp_path)
    _adopted(tmp_path).parent.mkdir(parents=True, mode=0o700)
    _adopted(tmp_path).write_bytes(OTHER)
    with pytest.raises(requirements_stage.MoveStopped) as stopped:
        _adopt(tmp_path)
    assert stopped.value.kept == kept and kept.read_bytes() == BODY and _adopted(tmp_path).read_bytes() == OTHER


def test_a_file_system_without_an_atomic_rename_stops_before_touching_the_original(tmp_path, monkeypatch):
    """関数があっても実際の名前の変更が未対応なら、元の名前を外す前に止まり、何も変えない（PR 5371 の r9-1）。"""
    _no_atomic_rename(monkeypatch)
    kept = _old_stash(tmp_path, EDITED)
    os.link(kept, tmp_path / LEGACY)
    with pytest.raises(requirements_stage.MoveStopped, match="上書きしない名前の変更を使えない") as stopped:
        _adopt(tmp_path)
    assert stopped.value.kept == kept  # 旧い退避先に残った退避ファイルの場所を知らせる（r10-3）
    assert (tmp_path / LEGACY).read_bytes() == EDITED and os.path.samefile(kept, tmp_path / LEGACY)
    assert sorted(p.name for p in kept.parent.iterdir()) == [kept.name] and not _adopted(tmp_path).exists()


def test_a_new_stash_that_cannot_be_opened_keeps_the_old_stash_and_reports_it(tmp_path, monkeypatch):
    """新しい形の退避先を権限などで開けなくても、旧い退避ファイルを動かさずにその場所を知らせる（PR 5371 の r9-6）。"""
    kept = _old_stash(tmp_path)

    def refused(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(requirements_stage_legacy, "_new_stash", refused)
    with pytest.raises(requirements_stage.MoveStopped) as stopped:
        _adopt(tmp_path)
    assert stopped.value.kept == kept and kept.read_bytes() == BODY


def test_a_new_issue_directory_others_can_replace_keeps_the_old_stash_and_reports_it(tmp_path):
    """新しい形の Issue のディレクトリをほかの利用者が書き換えられれば、旧い退避ファイルを移さずにその場所を知らせる（r8-3）。"""
    kept = _old_stash(tmp_path)
    issue_dir = _adopted(tmp_path).parent.parent
    issue_dir.mkdir(parents=True)
    issue_dir.chmod(0o777)
    try:
        with pytest.raises(requirements_stage.MoveStopped) as stopped:
            _adopt(tmp_path)
    finally:
        issue_dir.chmod(0o755)
    assert stopped.value.kept == kept and kept.read_bytes() == BODY and not _adopted(tmp_path).exists()


@pytest.mark.parametrize("body", [BODY, EDITED], ids=["recorded", "edited"])
def test_a_move_stopped_right_after_linking_to_the_new_stash_continues_from_the_old_name(tmp_path, body):
    """前の実装がリンクと削除で移す途中、新しい退避先へリンクした直後に止まった状態から再開する（PR 5371 の r6-2・r10-4）。
    新しい名前を外して旧い名前で照らし直すので、記録の後に書き足した本文は旧い元の名前へ戻る（r5-3）。"""
    kept = _old_stash(tmp_path, body)
    _adopted(tmp_path).parent.mkdir(parents=True, mode=0o700)
    os.link(kept, _adopted(tmp_path))
    if body == BODY:
        _adopt(tmp_path)
        assert _adopted(tmp_path).read_bytes() == BODY and os.stat(_adopted(tmp_path)).st_nlink == 1 and not kept.parent.exists()
        return
    with pytest.raises(requirements_stage.MoveStopped):
        _adopt(tmp_path)
    assert (tmp_path / LEGACY).read_bytes() == EDITED and not _adopted(tmp_path).exists()


@pytest.mark.parametrize("body", [BODY, EDITED], ids=["recorded", "edited"])
def test_a_relinked_old_stash_is_finished_without_an_atomic_rename(tmp_path, monkeypatch, body):
    """名前の変更を使えない環境で、前の実装が新しい退避先へリンクした直後に止まっていれば、残りの手順（旧い名前の削除）だけで
    引き継ぎを終える。記録の後に書き直した本文は、元の名前へ戻すのに名前の変更が必要なので、新しい退避先の場所を知らせて止まる（PR 5371 の r11-1）。"""
    _no_atomic_rename(monkeypatch)
    kept = _old_stash(tmp_path, body)
    _adopted(tmp_path).parent.mkdir(parents=True, mode=0o700)
    os.link(kept, _adopted(tmp_path))
    if body == BODY:
        _adopt(tmp_path)
        assert _adopted(tmp_path).read_bytes() == BODY and os.stat(_adopted(tmp_path)).st_nlink == 1 and not kept.parent.exists()
        return
    with pytest.raises(requirements_stage.MoveStopped, match="上書きしない名前の変更を使えない") as stopped:
        _adopt(tmp_path)
    assert stopped.value.kept == _adopted(tmp_path) and _adopted(tmp_path).read_bytes() == EDITED
    assert os.stat(_adopted(tmp_path)).st_nlink == 1 and not kept.exists() and not (tmp_path / LEGACY).exists()


def test_an_edited_old_stash_goes_back_even_if_the_new_issue_directory_is_unusable(tmp_path):
    """リンク数が 1 の旧い退避ファイルは新しい退避先を開く前に照らすので、新しい形の Issue のディレクトリを使えなくても、
    書き直した本文を空いた旧い元の名前へ戻す（PR 5371 の r11-3）。"""
    kept = _old_stash(tmp_path, EDITED)
    issue_dir = _adopted(tmp_path).parent.parent
    issue_dir.mkdir(parents=True)
    issue_dir.chmod(0o777)
    try:
        with pytest.raises(requirements_stage.MoveStopped, match="元の名前へ戻した"):
            _adopt(tmp_path)
    finally:
        issue_dir.chmod(0o755)
    assert (tmp_path / LEGACY).read_bytes() == EDITED and not kept.exists() and not _adopted(tmp_path).exists()
