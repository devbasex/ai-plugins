"""計画の窓口: 人への報告と人の質問を受け持つ会話（オーガナイザー）の記録（#6162）。

`ndf supervisor` のコマンドが、打った会話のセッション ID（`CLAUDE_CODE_SESSION_ID`）を計画ごとに 1 つだけ `window.json` に書く。
別の会話が `ndf supervisor` を打てば窓口はその会話へ移り、中継のラッパーが会話を起動したとき、その会話が窓口の会話を
同じ中継で引き継ぐ（同じラッパーの次の会話・実行し直した中継で開き直した会話）なら、ラッパーが窓口を移す（`take_over`。#6203）。`--leave` は打った会話が窓口なら外し、スーパーバイザーが居なくなったと
`--wait` が知らせたら外す。hook や AI は窓口を推して決めない。

中継の下の会話の Stop の起床の hook（`hooks.queue_watch`）は、このファイルだけを読んで、自分の会話が窓口かを見分ける。
窓口なら `ndf supervisor --wait` を張り、知らせで会話を起床させる。記録は計画の周の始めに計画（DBOS）の `window` へも写す。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf import identity, place_paths
from ndf.domains.relay import signals

WINDOW = "window.json"
# 計画（DBOS の記録）に写す窓口の項目
KEY = "window"
# 窓口の会話に計画の見張りが付くか（起床の hook の登録があるか。#6506）
WATCHED = "watched"
# 前に窓口だった会話の ID（古い順）。その会話が出した質問の回答は、計画が今の窓口へ知らせる（#7633）
FORMER = "former"
# 最後に会話へ渡した待ちの結果が伝えたもの（流している Issue `running`・回答を待つ質問 `asks`）と、渡した時刻 `at`。次の待ちが、
# まとめる間隔の始まりと、前と同じで出さないものを決める（#8003）
TOLD = "told"
# 中継が窓口の会話を最初の入力なしで開き直すとき、最初の入力として送る 1 文。送らなければ会話は 1 回も応答せず、Stop の起床の hook が
# 計画の見張りを張らない（止める前の見張りは止めたときに終わっている。#6528）
RESUME_PROMPT = (
    "中継がこの会話（計画の窓口）を開き直した。前の計画の見張り（ndf supervisor --wait）は終わっている。"
    "ndf supervisor --status で今の状態を読み、処理していない変化を利用者へ短く報告して止まる。"
    "次の見張りは会話が止まったときに hook が張るので、自分では張らない（--status が見張りは付かないと言うときだけ、"
    "ndf supervisor --wait を自分で背景で打つ）"
)


def folder_of(state_dir: Path) -> Path:
    """計画の保存先（表 `locations` の行 `ndf-queue`。起点は状態の保存先でマシンに 1 つ）。DBOS を読み込まずに求める。"""
    return state_dir.absolute() / place_paths.rel("ndf-queue")


def session_of(environ: Mapping[str, str]) -> Optional[str]:
    """コマンドを打った会話のセッション ID。会話の外（端末・tmux の中の計画）なら None。"""
    return environ.get(identity.env_name("claude-session")) or None  # noqa: NDF501 利用者の入力: 空の値は会話の外として扱う


def read_window(folder: Path) -> Optional[dict[str, Any]]:
    """今の窓口（`session`・`cwd`・`after`・`at`。分かれば `watched`）。無い・読めない・形が違うなら None。"""
    got = last_window(folder)
    shaped = got is not None and isinstance(got.get("session"), str) and isinstance(got.get("cwd"), str)
    return got if shaped else None


def last_window(folder: Path) -> Optional[dict[str, Any]]:
    """今の窓口か、窓口を外した後に残す記録（`session` が None。会話へ渡した最後の番号 `after` と `former`。#7633）。無い・読めないなら None。"""
    try:
        got = json.loads((folder / WINDOW).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 無い・書きかけの記録は、窓口が無いとみなす
        return None
    return got if isinstance(got, dict) and "session" in got and isinstance(got.get("after"), int) else None


def _former_of(found: Optional[Mapping[str, Any]], session: Optional[str]) -> dict[str, Any]:
    """記録 `found` の窓口が `session` へ移る（None なら外れる）ときの、前に窓口だった会話の項目。無ければ空。"""
    if found is None:
        return {}
    earlier = [*(found[FORMER] if FORMER in found else []), found["session"]]
    former = [s for s in dict.fromkeys(earlier) if s is not None and s != session]
    return {FORMER: former} if former else {}


def claim(folder: Path, session: str, cwd: Path, after: int, watched: Optional[bool] = None) -> None:
    """`session` の会話を計画の窓口にする。`after` は見張りが最初に待つ事象の番号（打った時点の最後の番号）。

    同じ会話がもう一度実行したときは、前の見張りの続きの番号を残す。`watched` はその会話に起床の hook の登録があり、
    計画の見張りが付くか（`ndf supervisor --status` が出す。None は書かない。#6506）。"""
    found = read_window(folder)
    told = {}
    if found is not None and found["session"] == session:
        after = found["after"]
        told = {TOLD: found[TOLD]} if TOLD in found else {}
    row = {"session": session, "cwd": str(cwd), "after": after, "at": time.time(), **told, **_former_of(last_window(folder), session)}
    signals.replace_json(folder / WINDOW, row if watched is None else {**row, WATCHED: watched})


def leave_window(folder: Path, session: Optional[str]) -> bool:
    """`session` の会話が窓口なら外す。外したら真。"""
    found = read_window(folder)
    if found is None or session is None or found["session"] != session:
        return False
    _keep_last(folder, found, found["after"])
    return True


def close_window(folder: Path, after: int, last: int) -> None:
    """窓口を外す（スーパーバイザーが居ない）。居ないと知らせた結果は番号 `after` より後から `last` までの事象を持つ。"""
    if (found := read_window(folder)) is not None:
        _keep_last(folder, found, max(last, found["after"]) if after <= found["after"] else found["after"])


def _keep_last(folder: Path, found: Mapping[str, Any], after: int) -> None:
    """外した窓口へ渡した最後の番号を残す。次の窓口が、渡していない人の回答から待つ（#7633）。"""
    signals.replace_json(folder / WINDOW, {"session": None, "after": after, "at": time.time(), **_former_of(found, None)})


def told_at(folder: Path, after: int) -> Optional[dict[str, Any]]:
    """番号 `after` までを窓口の会話へ渡したときの `TOLD`。渡した記録が無いか、番号が合わなければ None。"""
    found = read_window(folder)
    return found[TOLD] if found is not None and found["after"] == after and TOLD in found else None


def move_after(folder: Path, session: str, after: int, told: Optional[Mapping[str, Any]] = None) -> None:
    """窓口が `session` のままなら、見張りが次に待つ番号を `after` へ進める（会話へ渡した待ちの結果の最後の番号）。
    `told` はその結果が伝えたもの（待ちの結果の `metrics.told`）で、渡した時刻と一緒に残す。無ければ前のものを消す。

    今より小さい番号へは戻さない（渡し済みの事象を後の見張りが読み直さない。#6535）。"""
    found = read_window(folder)
    if found is not None and found["session"] == session and after > found["after"]:
        kept = {k: v for k, v in found.items() if k != TOLD}
        signals.replace_json(folder / WINDOW, {**kept, "after": after, **({} if told is None else {TOLD: {**told, "at": time.time()}})})


def resume_prompt(folder: Path, session: str) -> Optional[str]:
    """`session` の会話が窓口なら、開き直した会話へ最初の入力として送る 1 文。窓口でなければ None（余分な入力を足さない）。"""
    found = read_window(folder)
    return RESUME_PROMPT if found is not None and found["session"] == session else None


def set_watched(folder: Path, session: str, watched: bool) -> None:
    """窓口が `session` のままなら、開き直した会話に見張りが付くか（起床の hook の登録を渡したか）を書き直す（#6528）。"""
    found = read_window(folder)
    if found is not None and found["session"] == session:
        signals.replace_json(folder / WINDOW, {**found, WATCHED: watched})


def take_over(folder: Path, session: str, earlier: Callable[[], Collection[str]], watched: Optional[bool] = None) -> bool:
    """窓口の会話が `session` より前の会話（`earlier` が返す、同じ中継で `session` に引き継がれた会話）なら、窓口を `session` へ移す。

    打った所と見張りが次に待つ番号は残す（前の会話へ渡していない事象を新しい会話へ渡す）。移したら真。窓口が無い・既に `session`・
    関係の無い会話なら変えない（`earlier` は窓口が別の会話のときだけ呼ぶ）。`watched` は引き継いだ会話に見張りが付くか（#6506）。"""
    found = read_window(folder)
    if found is None or found["session"] == session or found["session"] not in earlier():
        return False
    moved = {k: v for k, v in found.items() if k != WATCHED}
    row = {**moved, "session": session, "at": time.time(), **_former_of(found, session)}
    signals.replace_json(folder / WINDOW, row if watched is None else {**row, WATCHED: watched})
    return True
