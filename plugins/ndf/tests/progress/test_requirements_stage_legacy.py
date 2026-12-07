"""旧い形のパス（`issues/issue-<番号>-requirements.md`）で記録した要求仕様書の移送（#5300 の決定 3、PR 5371 の r1-3）。"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from ndf.core import issue_docs
from ndf.progress import command, requirements_stage, store
from ndf.progress.requirements_stage import MoveStep
from requirements_move import BODY, ISSUE, MOVED
from requirements_move import machine as _machine
from requirements_move import move as _move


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
    requirements_stage._adopt_legacy_stash(main, LEGACY, SHA, requirements_stage._stash_name(TID, LEGACY), new_stash)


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


@pytest.mark.parametrize("other", ["bytes", "original", "unlinking"])
def test_an_old_stash_with_another_file_is_kept_and_the_place_is_reported(tmp_path, other):
    """SHA-256 が違う退避ファイル、別のファイルが残る元の名前か `.unlinking` は、移さず消さずに場所を知らせて止まる。"""
    kept = _old_stash(tmp_path, BODY + "直した\n".encode() if other == "bytes" else BODY)
    place = {"bytes": kept, "original": tmp_path / LEGACY, "unlinking": kept.with_name(kept.name + requirements_stage.UNLINKING)}[other]
    if other != "bytes":
        place.write_bytes("別のファイル\n".encode())
    with pytest.raises(requirements_stage.MoveStopped) as stopped:
        _adopt(tmp_path)
    assert stopped.value.kept == place and place.exists() and kept.exists()
    assert not _adopted(tmp_path).exists()
