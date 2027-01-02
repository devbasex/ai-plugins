"""版上げ（`ndf run --release`）の承認を取り直す理由（承認の材料の `reask`。#7774）。

前に求めた承認は、承認を待つ記録（`release_held.APPROVAL_FILE`）から読む。取り下げた版上げの記録は消さずに `WITHDRAWN` の下へ移し、
続きから進める記録とは読まれないまま、次に承認を求めるときの理由にだけ使う。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git_merge, github
from ndf.adapters.git import GitError
from ndf.domains.run.answered import ANSWERED_BY
from ndf.domains.run.release_base import Run

# 承認を待つ記録の項目: 取り下げた版上げの記録・人の承認が届いたか（版上げが承認を記録する前に止まっても、承認されていたと分かるようにする）
WITHDRAWN, ANSWERED = "withdrawn_release", "approval_received"
# 承認を待つ記録の項目: 記録の版上げの PR を、マージ先と衝突したので版上げが閉じた（#7754）
CONFLICTED = "closed_by_conflict"


class _Before(NamedTuple):
    """前に求めた承認の記録と、変更要求が付いて取り下げたものか。"""

    held: Mapping[str, Any]
    is_withdrawn: bool

    @property
    def version(self) -> Optional[str]:
        found = self.held["approval"].get("version")
        return None if found is None else str(found)

    @property
    def answer(self) -> str:
        is_approved = self.held.get("approved") or self.held.get(ANSWERED)
        return "前に求めた承認は、承認済みだった" if is_approved else "前に求めた承認は、まだ承認されていなかった"


def keep_withdrawn(path: Path, held: Mapping[str, Any]) -> None:
    """取り下げた版上げの記録 `held` を、次の承認の理由にだけ使う形で `path` に残す。2 度呼んでも同じ結果になる。"""
    if "approval" in held:
        path.write_text(json.dumps({WITHDRAWN: held}, ensure_ascii=False) + "\n", encoding="utf-8")
    elif WITHDRAWN not in held:
        path.unlink(missing_ok=True)


def note_answered(path: Path, held: Mapping[str, Any]) -> None:
    """承認を待つ記録 `held` に、人の承認が届いたことを残す。"""
    if "approval" in held:
        _mark(path, held, ANSWERED)


def note_answerer(path: Path, held: Mapping[str, Any], by: Optional[str]) -> None:
    """承認を待つ記録 `held` に、承認した人の名前 `by` を残す。PR と GitHub Release には書かない（#8248）。"""
    if "approval" in held:
        _write_keeping_time(path, {**held, ANSWERED_BY: by})


def note_conflicted(path: Path, held: Mapping[str, Any], number: int) -> None:
    """承認を待つ記録 `held` が版上げの PR `number` のものなら、マージ先と衝突したので閉じたことを残す。"""
    if held.get("pr") == number:
        _mark(path, held, CONFLICTED)


def _mark(path: Path, held: Mapping[str, Any], key: str) -> None:
    """記録 `held` に `key` のフラグを足す。"""
    if not held.get(key):
        _write_keeping_time(path, {**held, key: True})


def _write_keeping_time(path: Path, held: Mapping[str, Any]) -> None:
    """記録を `held` に書き換える。書いた時刻は変えない（`ndf supervisor` は時刻で、手で打った版上げの記録かを見分ける）。"""
    at = path.stat()
    path.write_text(json.dumps(held, ensure_ascii=False) + "\n", encoding="utf-8")
    os.utime(path, ns=(at.st_atime_ns, at.st_mtime_ns))


def pull_reason(run: Run, record: Mapping[str, Any], version: str, pull: github.Pull, refused: Optional[str]) -> dict[str, str]:
    """版上げの PR `pull` で `version` の承認を取り直す理由の、材料に足す項目。初めてのリクエストなら空。
    記録 `record` は出した後も残るので、別のバージョンの記録は前のリクエストと数えない。`refused` は渡された承認を受けなかった理由。"""
    before = _before(record)
    if before is None or "pr" not in before.held or before.version != version:
        return {}
    old, shown = before.held["pr"], str(before.held["head"])
    if before.is_withdrawn:
        why = f"承認の回答で変更要求が付いたので、バージョン {version} の版上げの PR を #{old} から #{pull.number} に作り直した"
    elif old != pull.number:
        why = f"バージョン {version} の版上げの PR を #{old} から #{pull.number} に作り直した。{_closed_why(run, old, shown, bool(before.held.get(CONFLICTED)))}"
    elif shown != pull.head_sha:
        why = (
            f"承認を求めた後に版上げの PR #{old} の中身が更新され、先頭が {pull.head_sha[:12]} に変わった（前に見せた先頭は {shown[:12]}）"
        )
    else:
        return _same_content(before, f"版上げの PR #{old}", refused)
    return {"reask": f"{why}。{before.answer}"}


def commit_reason(
    record: Mapping[str, Any], version: str, commit: str, refused: Optional[str], base: Optional[str] = None
) -> dict[str, str]:
    """版上げの PR を作らない形で、`commit` を `version` として出す承認を取り直す理由の、材料に足す項目。初めてのリクエストなら空。
    `base` は前の stable のタグ。記録の後に別の stable が出ていれば、前のリクエストと数えない。"""
    before = _before(record)
    if before is None or before.held.get("base") != base:
        return {}
    shown = str(before.held["commit"])
    moved = f"出すコミットを {shown[:12]} から {commit[:12]} に変えた"
    if before.is_withdrawn:
        why = f"承認の回答で変更要求が付いたので前の版上げを取り下げ、{'同じコミットで出し直す' if shown == commit else moved}"
    elif shown != commit:
        why = f"承認を求めた後に、{moved}"
    elif before.version != version:
        why = f"承認を求めた後に、出すバージョンを {before.version} から {version} に変えた"
    else:
        return _same_content(before, f"出すコミット {commit[:12]}", refused)
    return {"reask": f"{why}。{before.answer}"}


def _before(record: Mapping[str, Any]) -> Optional[_Before]:
    """記録 `record` が持つ、前に求めた承認。承認を求めた記録（材料を持つもの）でなければ None。"""
    held = record[WITHDRAWN] if WITHDRAWN in record else record
    return _Before(held, WITHDRAWN in record) if "approval" in held else None


def _same_content(before: _Before, target: str, refused: Optional[str]) -> dict[str, str]:
    """`target` が変わらないまま取り直す理由。前のリクエストが取り直しで、回答がまだ無ければ、その理由を引き継ぐ。"""
    same = f"{target} の中身は、前に承認を求めたときから変わっていない"
    if refused is not None:
        return {"reask": f"{same}。渡された承認を受け取れなかった: {refused}"}
    if before.held.get(ANSWERED):
        return {"reask": f"{same}。{before.answer}が、出し終える前に版上げが止まったので、もう一度承認を求める"}
    if "reask" in before.held["approval"]:
        return {"reask": str(before.held["approval"]["reask"])}
    return {"reask": f"{same}。{before.answer}ので、もう一度承認を求める"}


def _closed_why(run: Run, number: int, head: str, is_conflicted: bool) -> str:
    """前の版上げの PR `number`（先頭 `head`）を閉じて作り直した理由。版上げが衝突で閉じた（`is_conflicted`）のでなければ、今のマージ先と衝突するかを手元で確かめる。"""
    if is_conflicted:
        return f"#{number} は {run.target} と衝突したので、版上げが閉じた"
    try:
        files = git_merge.merged_tree(run.git, head, f"{run.remote}/{run.target}")[1]
    except GitError:  # 手元に無いコミットか、古い git。衝突を確かめられなくても、承認は求める
        return f"#{number} はマージされずに閉じられた（{run.target} と衝突していたかは確かめられない）"
    if files:
        return f"#{number} は {run.target} と衝突していて（{'・'.join(files)}）、マージされずに閉じられた"
    return f"#{number} は {run.target} と衝突していないが、マージされずに閉じられた（閉じた理由の記録は無い）"
