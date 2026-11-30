"""会話で受けた設計 PR の回答（以下「会話の回答」。#4795 の決定 4）。

利用者が会話で設計 PR を承認したのに、工程の `ndf ci merge` が `approval_stale` で止まったとき、会話のセッションは回答を受け取った
時点でこのファイルへ書く。`ndf progress retry --carry` が工程の状態（事象の payload）へ読み込み、流し直した承認ゲートが 6 つの値を
照らして回答を記録する。ファイルの場所はスクリプトが決め、会話のセッションに選ばせない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ndf.core import actors, approval_words
from ndf.progress import command, folding, model, store


def required_strings() -> tuple[str, ...]:
    """会話の回答が持つ文字列の値（回答の値・照らす 6 つの値のうち PR 番号のほか・回答を受けた事情）。1 つでも欠ければ引き継がない。"""
    return ("answer", "repo", "base", "head", "question", model.MATERIAL_SHA256, "actor", "route", "text", "received_at")


def path(root: Path, machine_id: str) -> Path:
    """工程の実行の ID ごとの会話の回答の場所（保存先の `root` の下の `carry/`）。"""
    key = hashlib.sha256(machine_id.encode()).hexdigest()[: model.REPO_KEY_LENGTH]
    return root / "carry" / f"{key}.json"


def one_line(value: str) -> bool:
    """改行を含まないか（末尾の改行も含むと数える）。PR の証跡や回答の記録の 1 行へ載せる値に使う。"""
    return len((value + ".").splitlines()) == 1


def _datetime_errors(value: str) -> list[str]:
    """ISO 8601 の日時でない誤り。`fromisoformat` は区切りに任意の 1 字を受けるので、`T` を求める。"""
    if "T" not in value:
        return ["received_at が ISO 8601 の日時でない（T が無い）"]
    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        return [f"received_at が ISO 8601 の日時でない: {exc}"]
    return []


def errors(data: Any) -> list[str]:
    """会話の回答の形の誤り。回答者（actor）などが空か、経路が人の回答でないものも誤りとして返す（引き継がずに質問し直す）。"""
    if not isinstance(data, dict):
        return ["会話の回答が JSON のオブジェクトでない"]
    out = [f"{k} が無いか空の文字列でない" for k in required_strings() if not (isinstance(data.get(k), str) and data[k])]
    pr = data.get("pr")
    if not isinstance(pr, int) or isinstance(pr, bool):
        out.append("pr が整数でない")
    if isinstance(data.get("answer"), str) and data["answer"] not in approval_words.ANSWERS:
        out.append(f"answer が {'・'.join(approval_words.ANSWERS)} のどれでもない")
    # 次の値は証跡や回答の記録の 1 行へ載る。改行を通すと、偽の行を足せる（回答の原文 `text` は PR へ書かないので問わない）
    for k in ("actor", "public_actor", "route", "received_at"):
        held = data.get(k)
        if isinstance(held, str) and not one_line(held):
            out.append(f"{k} が 1 行でない")
    route, received = data.get("route"), data.get("received_at")
    if isinstance(route, str) and route and route != actors.HUMAN:
        out.append(f"route が {actors.HUMAN} でない")
    if isinstance(received, str) and received:
        out.extend(_datetime_errors(received))
    return out


def read(file: Path) -> tuple[Optional[dict[str, Any]], Optional[str], Optional[str]]:
    """会話の回答を読む。（内容, ファイルの内容の SHA-256, 読み込めない理由）を返す。ファイルが無ければ 3 つとも None。"""
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, None, None
    except OSError as exc:
        return None, None, f"会話の回答を読めない: {exc}"
    try:
        data = json.loads(text)
    except ValueError as exc:
        return None, None, f"会話の回答が JSON でない: {exc}"
    bad = errors(data)
    if bad:
        return None, None, "会話の回答の値の誤り: " + "・".join(bad)
    return data, hashlib.sha256(text.encode("utf-8")).hexdigest(), None


def retry_stage(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    """`ndf progress retry`。`--carry` が無ければ `command` の retry のまま流し直す。

    `--carry` があれば、会話の回答のファイル（`path`）を、流し直しの記録と同じトランザクションで工程の状態へ残す。確定した後に
    ファイルを消す。消せなくても失敗にしない（次に `approval_stale` の結果を返すときに消す）。DB の書き込みが失敗すればファイルは
    残り、同じ `retry --carry` を打ち直せる。ファイルが無い・壊れているときは読み込まずに流し直す（失敗にしない。ゲートが質問と
    資料を出し直す）。"""
    if not a.carry:
        return command.COMMANDS["retry"](a, cwd, st)
    with store.run_lock(st, a.machine_id):
        file = path(st.root, a.machine_id)
        data, sha, why = read(file)
        payload: Optional[dict[str, Any]] = {"carry": {"sha256": sha, "data": data}} if data is not None else None
        if why is not None:
            payload = {folding.CARRY_UNREAD: why}
        out = command.write_stage_event(a, st, "retry", payload)
        if data is None:
            warned = [f"{why}。読み込まずに流し直した（承認ゲートが質問と資料を出し直す）"] if why is not None else []
            return command.with_warnings(out, after=warned)
        try:
            file.unlink()
        except OSError:  # noqa: S110 ファイル: 消せなくても流し直しは確定している。残ったファイルは次の approval_stale の結果で消す
            pass
        out["summary"] = f"{out['summary']}（会話の回答を読み込んだ。SHA-256 {sha}）"
        return out
