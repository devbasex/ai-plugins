"""旧い形のパス（`issues/issue-<番号>-requirements.md`）で記録した要求仕様書の移送（#5300 の決定 3、PR 5371 の r1-3）。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from ndf.core import issue_docs
from ndf.progress import command, requirements_stage, store
from ndf.progress.requirements_stage import MoveStep
from requirements_move import BODY, ISSUE, MOVED
from requirements_move import machine as _machine
from requirements_move import move as _move
from requirements_move import stash as _stash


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


def _move_legacy(repo: Path, tid: str, wt: Path, legacy: str) -> dict:
    entry = {"path": legacy, "sha256": hashlib.sha256(BODY).hexdigest()}
    root = command.store_root_of(Path.cwd())
    with store.open_store(store.default_url(root), root) as st:
        return requirements_stage.move_one(st, tid, requirements_stage.move_target(repo, wt, [legacy, MOVED]), entry)


def test_a_move_stashed_by_the_old_version_continues_from_the_old_stash_after_checking_its_sha256(repo, tmp_path, capsys, last_result):
    """移行の前のバージョンが `issues/` の直下の退避先へ退避を終えて止まった移送を、バージョンを上げた後に続ける（PR 5371 の r1-3）。"""
    tid, wt = _machine(repo, tmp_path, capsys, last_result)
    legacy = issue_docs.legacy_doc_path([ISSUE], "requirements.md")
    old = repo / Path(legacy).parent / f"{requirements_stage.STASH_PREFIX}{requirements_stage.run_mark(tid)}-{Path(legacy).name}"
    old.mkdir(mode=0o700)
    kept = old / Path(legacy).name
    kept.write_bytes(BODY + "直した\n".encode())
    (repo / MOVED).unlink()
    # 記録した SHA-256 と違う退避ファイルは移さずに止まり、場所を知らせる
    with pytest.raises(requirements_stage.MoveStopped) as stopped:
        _move_legacy(repo, tid, wt, legacy)
    assert stopped.value.kept == kept and kept.read_bytes() == BODY + "直した\n".encode() and not (wt / MOVED).exists()
    # 記録した内容なら、新しい形の退避先へ移して移送を続ける
    kept.write_bytes(BODY)
    item = _move_legacy(repo, tid, wt, legacy)
    assert item["moved"] is True and (wt / MOVED).read_bytes() == BODY
    assert not old.exists() and not _stash(repo, tid).exists() and not (repo / MOVED).exists()
