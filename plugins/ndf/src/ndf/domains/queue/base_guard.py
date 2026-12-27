"""デフォルトブランチの CI を読み、落ちている間のマージの止めと、直す Issue を計画へ写す（#5894）。

直す Issue は開き直すか起票し（#6094）、ジョブの準備だけで落ちていれば AI を起動せずに流し直す（#6660）。マージを止めない落ちたチェックは、
開いた Issue にするだけにする。CI の読み書きは `base_rerun`、Issue の本文は `base_fix_text` が持つ。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import base_fix_text
from ndf.domains.queue.shape import (
    BASE_LOOSE,
    BASE_RED,
    FIX_ENDED,
    LOOSE,
    RERUNS,
    drop_number,
    fix_of,
    put_fix_first,
)
from ndf.domains.run.ci_rerun import LIMIT as RERUN_LIMIT

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def _open_fix(world: World, main: str, entry: Mapping[str, Any], red: Mapping[str, Any]) -> Optional[int]:
    """開いた直す Issue の番号。無ければ起票し、閉じていれば開き直し、落ちたチェックが変わったら本文に今の失敗を書く（#6094）。
    起票か開き直しができなければ None（閉じた Issue を流さない。次の間隔でやり直す）。"""
    fix = fix_of(entry)
    try:
        if fix is None:
            fix = world.umbrella(main, f"デフォルトブランチ {red['branch']} の CI が落ちている", base_fix_text.base_fix_body(red))
        elif entry[BASE_RED].get("failed") != red["failed"]:
            world.append(main, fix, base_fix_text.base_fix_body(red))
        world.reopen(main, fix)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなくてもマージは止め、次の間隔で起票し直す
        print(f"{main} のデフォルトブランチを直す Issue を開けない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return None
    return fix


def _note_loose(world: World, main: str, entry: dict[str, Any], red: Optional[Mapping[str, Any]]) -> None:
    """マージを止めない落ちたチェック（必須でない・定期実行）を、開いた Issue にするだけにする。同じコミットの同じ失敗は起票し直さない（#6094）。

    失敗が一度消えても知らせた失敗を覚え、同じコミットで知らせた失敗がまた見えても開き直さない。判断が閉じた Issue を、
    定期実行の成否の行き来のたびに開き直さないためである（#6235）。
    同じ題の Issue を使い回すときは、落ちたチェックの章を今のコミットと失敗に置き換えてから開き直す。判断が古い本文を読んで
    「直っている」と閉じ、次の失敗でまた開くのを繰り返さないためである（#6504）。"""
    loose = [] if red is None else list(red[LOOSE])
    seen = entry.get(BASE_LOOSE)
    if not loose:
        return
    if seen is not None and seen["commit"] == red["commit"] and set(loose) <= set(seen["failed"]):
        return
    try:
        number = world.notice(
            main, f"デフォルトブランチ {red['branch']} の必須でないチェックが落ちている", base_fix_text.loose_body(red, loose)
        )
        world.rewrite(main, number, base_fix_text.FAILED_HEADING, base_fix_text.loose_section(red, loose))
        world.reopen(main, number)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなくても計画は止めず、次の間隔で起票し直す
        print(f"{main} の必須でないチェックの失敗を起票できない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return
    entry[BASE_LOOSE] = {"commit": red["commit"], "failed": loose, "issue": number}


def guard_repo(world: World, main: str, entry: dict[str, Any]) -> None:
    """1 つのリポジトリのデフォルトブランチの CI を読み、マージの止めと直す Issue を計画へ写す。読めなければ前のまま。
    マージを止めるのは、定期実行でない必須のチェックが落ちたときだけ（#6094）。"""
    try:
        red = world.base_ci(main)
    except Exception:  # noqa: BLE001, NDF401 外部コマンド: git・GitHub のどの失敗でも、前の止めを保って次の間隔で読み直す
        return
    _note_loose(world, main, entry, red)
    if red is None or not red["failed"]:
        if entry[BASE_RED] is not None and not _rerunning(world, main, entry):
            world.lift_merges(main)
            entry[BASE_RED] = None
        return
    if _rerun_setup(world, main, entry, red):  # ジョブの準備だけで落ちたなら、AI を起動せずに流し直す（#6660）
        return
    before = entry[BASE_RED]
    fix = _open_fix(world, main, entry, red)
    if before is not None and before["issue"] not in (None, fix):  # 開けなかった・置き換えた直す Issue をキューに残さない
        drop_number(entry, "queue", before["issue"])
    entry[BASE_RED] = {**{k: v for k, v in red.items() if k != LOOSE}, "issue": fix}
    if before is not None and before.get(FIX_ENDED) and (before["commit"], before["failed"]) == (red["commit"], red["failed"]):
        entry[BASE_RED][FIX_ENDED] = True
    world.hold_merges(main, fix, f"デフォルトブランチ {red['branch']} の CI が落ちている（{', '.join(red['failed'])}）")
    put_fix_first(entry)


def _rerun_setup(world: World, main: str, entry: dict[str, Any], red: Mapping[str, Any]) -> bool:
    """落ちた必須のチェックがジョブの準備だけで落ちていれば、同じコミットで上限の設定 `run.ci-rerun` の回数まで AI を使わずに流し直し、
    マージを止めて真を返す（直す Issue を流さない。#6660）。テストのステップの失敗・上限を超えた・読めないなら何もせず偽（直す Issue を流す）。"""
    before = entry[BASE_RED]
    done = before[RERUNS] if before is not None and before["commit"] == red["commit"] and RERUNS in before else 0
    if done >= int(limits.value(RERUN_LIMIT, "attempts")):
        return False
    try:
        sent = world.rerun_setup(main, red["commit"], red["failed"])
    except Exception as exc:  # noqa: BLE001 外部コマンド: 流し直せなければ、今までどおり直す Issue を流す
        print(f"{main} のデフォルトブランチの落ちたジョブを流し直せない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return False
    if sent is False:
        return False
    entry[BASE_RED] = {**{k: v for k, v in red.items() if k != LOOSE}, "issue": fix_of(entry), RERUNS: done + 1 if sent else done}
    names = ", ".join(red["failed"])
    world.hold_merges(main, fix_of(entry), f"デフォルトブランチ {red['branch']} の CI がジョブの準備で落ちたので流し直している（{names}）")
    return True


def _rerunning(world: World, main: str, entry: Mapping[str, Any]) -> bool:
    """流し直した CI がまだ終わっていないか（終わるまでマージの止めを外さない）。読めなければ偽（止めを外し、落ちていれば次の読み直しで止め直す）。"""
    if RERUNS not in entry[BASE_RED]:
        return False
    try:
        return not world.base_settled(main)
    except Exception:  # noqa: BLE001, NDF401 外部コマンド: 読めなければ止めを外し、落ちていれば次の間隔で止め直す
        return False
