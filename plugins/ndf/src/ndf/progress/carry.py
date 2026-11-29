"""会話で受けた設計 PR の回答の控え（#4795 の決定 4）。

利用者が会話で設計 PR を承認したのに、工程の `ndf ci merge` が `approval_stale` で止まったとき、会話のセッションは回答を受け取った
時点でこのファイルへ書く。`ndf progress retry --carry` が工程の状態（事象の payload）へ取り込み、流し直した承認ゲートが 6 つの値を
照らして回答を記録する。ファイルの場所はスクリプトが決め、会話のセッションに選ばせない。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ndf.core import actors
from ndf.progress import model

# 控えが持つ値（回答の値・照らす 6 つの値・回答を受けた事情）。1 つでも欠ければ引き継がない
REQUIRED_STRINGS = ("answer", "repo", "base", "head", "question", "material_sha256", "actor", "route", "text", "received_at")
ANSWERS = ("approved", "rejected")


def path(root: Path, machine_id: str) -> Path:
    """工程の実行の ID ごとの控えの場所（保存先の `root` の下の `carry/`）。"""
    key = hashlib.sha256(machine_id.encode()).hexdigest()[: model.REPO_KEY_LENGTH]
    return root / "carry" / f"{key}.json"


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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
    """控えの形の誤り。回答者（actor）などが空か、経路が人の回答でないものも誤りとして返す（引き継がずに質問し直す）。"""
    if not isinstance(data, dict):
        return ["控えが JSON のオブジェクトでない"]
    out = [f"{k} が無いか空の文字列でない" for k in REQUIRED_STRINGS if not (isinstance(data.get(k), str) and data[k])]
    pr = data.get("pr")
    if not isinstance(pr, int) or isinstance(pr, bool):
        out.append("pr が整数でない")
    if isinstance(data.get("answer"), str) and data["answer"] not in ANSWERS:
        out.append(f"answer が {'・'.join(ANSWERS)} のどれでもない")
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
    """控えを読む。（内容, ファイルの内容の SHA-256, 取り込めない理由）を返す。ファイルが無ければ 3 つとも None。"""
    try:
        text = file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None, None, None
    except OSError as exc:
        return None, None, f"控えを読めない: {exc}"
    try:
        data = json.loads(text)
    except ValueError as exc:
        return None, None, f"控えが JSON でない: {exc}"
    bad = errors(data)
    if bad:
        return None, None, "控えの値の誤り: " + "・".join(bad)
    return data, sha256(text), None
