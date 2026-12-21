"""引継ぎ文書を書かせる頼みと、済んだかの判定（`ndf relay handoff`。#6609・#6850）。

nd-factory がセッションのコンテナを止める前に、動いている会話へ引継ぎ文書を今の状態に直させ、終わりを待つための口である。
会話は切り替えず、止めもしない。`--switch --hold` の頼みだけは、書いた後にラッパーが会話を新しいものに切り替え、
新しい会話は人の入力まで待つ（#6850）。ファイルはラッパーの保存先に置く。

| ファイル | 書き手 | 中身 |
| --- | --- | --- |
| `handoff.json` | `ndf relay handoff` | 頼みの試行の ID（`attempt`）・頼んだ時刻（`requested_at`）・期限（`until`。どちらも UNIX 秒）・切り替えて待たせるか（`hold`）。待ちを終えるときに消す |
| `handoff-asked.json` | 中継のラッパー | 子へ頼む 1 行を入力した試行の ID と時刻（`asked`。UNIX 秒） |

頼みを受けるラッパーは、状態（`wrapper.json`）に対応の項目（`handoff_features` に `ask`。`--switch --hold` を受けるなら `hold` も）を出す。対応の項目の無い古いラッパーには頼みを書かない（#6674）。
ラッパーは、子が応答を終えて入力を待つ区切り（`wrapper_handoff`）で、期限の前の頼みだけを同じ会話へ入力する。応答の途中には入力しない。
済んだかは会話の返事の文でなく、頼んだ後の会話の記録に Write・Edit で書いた先がメインディレクトリの引継ぎ文書で、
そのファイルの更新の時刻が頼んだ時刻より後であることで決める（`written_doc`）。
`--switch --hold` の頼みは、新しい会話が人の入力を待っていること（`signals.HOLD_FILE`）で済んだとする。
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from ndf.adapters import transcript
from ndf.domains.hooks.guards import context_limit
from ndf.domains.hooks.transcript_tail import WRITE_TOOLS, written_since_prompt
from ndf.domains.relay import signals, switch_decide

REQUEST_FILE = "handoff.json"
ASKED_FILE = "handoff-asked.json"
# ラッパーが引継ぎの頼みについて対応する項目（`wrapper.json` の `handoff_features`。無い状態のファイルは頼みを受けられない古いラッパー。#6674）
FEATURES_KEY = "handoff_features"
ASK, HOLD = "ask", "hold"
FEATURES = (ASK, HOLD)
# 進みの状態: 区切りを待つ・頼んだ（文書の更新を待つ）・文書を直した（会話の切り替えを待つ）・済んだ・済まなかった
WAITING, ASKED, WRITTEN, DONE, NOT_DONE = "waiting", "asked", "written", "done", "not_done"
# 会話へ入力する 1 行。会話を切り替えないよう、次のセグメントのブロックを出させない
PROMPT = (
    "セッションを止める前の支度として、会話は続けたまま、"
    + switch_decide.HANDOVER_PLACE
    + "まだ無ければ新しく作る。書くのは Write か Edit で行う。"
    + switch_decide.HANDOVER_BODY
    + "書いたら ndf records --cwd <メインディレクトリの絶対パス> handoff check <文書の絶対パス> で確かめる。"
    "次のセグメントのブロック（ndf-next）は応答に出さない（会話を切り替えない）。書き終えたら、今までの作業に戻らずに応答を終える"
)
# 済まなかった理由
NOT_RUNNING = "ラッパーが動いていない"
OLD_WRAPPER = "ラッパーのバージョンが古く、頼みを受けられない（{version}）"
NO_BREAK = "上限 {wait:g} 秒までに応答の区切りが来ず、頼めなかった"
NOT_WRITTEN = "頼んだが、上限 {wait:g} 秒までに引継ぎ文書が更新されなかった"
NOT_SWITCHED = (
    "引継ぎ文書は直したが、上限 {wait:g} 秒までに新しい会話へ切り替わらなかった（切り替えの途中なら、この後に新しい会話が待ち始める）"
)


def accepts(wrapper_state: Optional[Mapping[str, Any]], feature: str = ASK) -> bool:
    """ラッパーの状態 `wrapper_state` が引継ぎの頼み（`feature` は `ASK` か `HOLD`）を受けると出しているか。状態が無い・形が違えば受けないとして読む。"""
    got = wrapper_state.get(FEATURES_KEY) if wrapper_state is not None else None
    return isinstance(got, list) and feature in got


def old_wrapper(wrapper_state: Optional[Mapping[str, Any]]) -> str:
    """頼みを受けられない古いラッパーの、済まなかった理由（バージョンが分からなければ「バージョンは不明」）。"""
    version = wrapper_state.get("version") if wrapper_state is not None else None
    return OLD_WRAPPER.format(version=version if isinstance(version, str) and version else "バージョンは不明")


def ask_conversation(directory: Path, attempt: str, requested_at: float, deadline: float, hold: bool = False) -> None:
    """頼みを書く（同じラッパーの前の頼みは置き換える）。時刻はどれも UNIX 秒。`hold` なら会話を切り替えて人の入力まで待たせる。"""
    row = {"attempt": attempt, "requested_at": requested_at, "until": deadline, "hold": hold}
    signals.replace_json(directory / REQUEST_FILE, row)


def read_request(directory: Path) -> Optional[dict[str, Any]]:
    """`handoff.json`。無い・読めない・形が違えば None。"""
    got = signals.read_or_empty(directory / REQUEST_FILE)
    ok = isinstance(got.get("attempt"), str) and all(isinstance(got.get(k), float) for k in ("requested_at", "until"))
    return got if ok else None


def open_request(directory: Path, now: float) -> Optional[dict[str, Any]]:
    """期限（UNIX 秒）が `now` より後の頼み。頼みが無いか、待つ側が諦めた後なら None。"""
    got = read_request(directory)
    return got if got is not None and now < got["until"] else None


def drop_request(directory: Path, attempt: str) -> None:
    """同じ試行の頼みだけを消す（後から来た別の試行の頼みは残す）。頼みを消した後は、ラッパーは入力しない。"""
    got = read_request(directory)
    if got is not None and got["attempt"] == attempt:
        signals.drop(directory, REQUEST_FILE)


def write_asked(directory: Path, attempt: str, asked_at: float) -> None:
    signals.replace_json(directory / ASKED_FILE, {"attempt": attempt, "asked": asked_at})


def asked_at(directory: Path, attempt: str) -> Optional[float]:
    """試行 `attempt` の 1 行を入力した時刻。入力していない・別の試行なら None。"""
    got = signals.read_or_empty(directory / ASKED_FILE)
    at = got.get("asked")
    return at if got.get("attempt") == attempt and isinstance(at, float) else None


def written_doc(transcript_path: str, cwd: str, since: float, size: int) -> Optional[tuple[str, float]]:
    """頼んだ後に会話が書いたメインディレクトリの引継ぎ文書のうち、更新の時刻が `since` 以後の最後のもの（実パス, 更新の時刻）。

    会話の記録の最後の利用者の入力（頼んだ 1 行）の後に Write・Edit で書いた先から選ぶ。書いた先が無いか、ファイルが更新されていなければ None。
    """
    handoff_dir = context_limit.params()["handoff_dir"]
    tail = transcript.read_tail(transcript_path, size)
    for path in reversed(written_since_prompt(tail, WRITE_TOOLS)):
        if not context_limit.in_handoff(path, cwd, handoff_dir):
            continue
        real = os.path.realpath(os.path.join(cwd, path))
        mtime = _mtime(real)
        if mtime is not None and mtime >= since:
            return real, mtime
    return None


def _mtime(path: str) -> Optional[float]:
    """ファイルの更新の時刻。消えた・読めなければ None（更新されていないとみなす）。"""
    try:
        return os.stat(path).st_mtime
    except OSError:  # noqa: NDF401 ファイル: 消えた文書は更新されていないとみなす
        return None


def item(
    name: str, role: Optional[str], state: str, reason: Optional[str] = None, doc: Optional[tuple[str, float]] = None
) -> dict[str, Any]:
    """結果と進みの項目 1 件（名前・役・進みの状態・済んだか・引継ぎ文書の場所・更新した時刻・済まなかった理由）。"""
    return {
        "name": name,
        "role": role,
        "state": state,
        "done": state == DONE,
        "handoff": doc[0] if doc else None,
        "updated_at": datetime.fromtimestamp(doc[1], timezone.utc).isoformat() if doc else None,
        "reason": reason,
    }


def progress(
    name: str, role: Optional[str], directory: Path, request: Mapping[str, Any], wrapper_state: Optional[Mapping[str, Any]], size: int
) -> dict[str, Any]:
    """頼み `request` の今の進み（区切りを待つ・頼んだ・文書を直した・済んだ）。期限は見ない（済まなかったと決めるのは待つ側）。"""
    hold = request.get("hold") is True
    held = signals.held_doc(directory) if hold else None
    if held is not None:  # 新しい会話が人の入力を待っている（前の頼みで待っている会話へもう一度頼んでも同じ結果）
        mtime = _mtime(held)
        return item(name, role, DONE, doc=None if mtime is None else (held, mtime))
    at = asked_at(directory, request["attempt"])
    if at is None:
        return item(name, role, WAITING)
    if wrapper_state is None:  # 状態を書く前のラッパーは会話の記録の場所を持たない
        return item(name, role, ASKED)
    path, cwd = wrapper_state.get("transcript"), wrapper_state.get("cwd")
    doc = written_doc(path, cwd, at, size) if isinstance(path, str) and isinstance(cwd, str) else None
    return item(name, role, WRITTEN if hold else DONE, doc=doc) if doc else item(name, role, ASKED)


def past_deadline(row: Mapping[str, Any], wait: float) -> dict[str, Any]:
    """期限を過ぎた進み `row` を、済まなかった項目に直す。済んだ項目はそのまま。"""
    if row["done"]:
        return dict(row)
    why = {WAITING: NO_BREAK, ASKED: NOT_WRITTEN, WRITTEN: NOT_SWITCHED}[row["state"]]
    # 直した文書があれば、その場所と更新の時刻は残す（引継ぎ文書を直せないまま終えたのと見分ける）
    return {**row, "state": NOT_DONE, "reason": why.format(wait=wait)}
