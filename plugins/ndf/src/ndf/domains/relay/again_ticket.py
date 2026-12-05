"""次の会話への切り替えで止まった打ち直し（`NDF_RELAY_AGAIN=new:<ID>`）の引継ぎ文の預かり（#5250）。

なぜ預けるか: 切り替えの途中で大きな版上げに止まると、`next.json` の `ndf-next` のブロックは読み終えて消えている。利用者に端末や
会話の記録からブロックを探して貼らせないよう、止まるラッパーはブロックを自分の状態ディレクトリの `again.json`（0600）へ預け、
預かりの ID（UUID）を打ち直しの値に入れる。打ち直した `ndf relay run` は ID で預かりを探して受け取り、送り先を確かめた子へ
最初の入力として渡す。

なぜ受け取りを記録するか: 同じ値を打ち直しても会話を 2 つ開かないため（MVV の Value 3）。受け取った起動の名前を `taken_by` に書き、
受け取り済みの ID でもう一度打たれたら起動せずにその名前を返す。子を起動できずに終わった起動は受け取りを戻し、打ち直せるようにする。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple, Optional, Union

from ndf.contracts import limits
from ndf.domains.relay import registry, signals

FILE = "again.json"


class Deposit(NamedTuple):
    """受け取った預かり。`block` は渡す引継ぎ文、`account` は止まったセグメントのアカウント（既定のログインは None）。"""

    path: Path
    block: str
    account: Optional[str]


class Taken(NamedTuple):
    """受け取り済みの預かり。`by` は受け取った起動のラッパーの名前。"""

    by: str


def deposit(directory: Path, ticket: str, block: str, account: Optional[str]) -> None:
    """止まるラッパーの状態ディレクトリ `directory` へ預ける（前の預かりは置き換える）。"""
    signals.replace_json(directory / FILE, {"ticket": ticket, "block": block, "account": account, "taken_by": None})


def _read(path: Path) -> Optional[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):  # noqa: NDF401 ファイル: 読めない預かりは無いとして探し続ける
        return None
    return data if isinstance(data, dict) else None


def _find(state_dir: Path, ticket: str) -> Optional[Path]:
    root = registry.wrappers_dir(state_dir)
    if not root.is_dir():
        return None
    for path in sorted(root.glob(f"*/{FILE}")):
        data = _read(path)
        if data is not None and data.get("ticket") == ticket:
            return path
    return None


def take(state_dir: Path, ticket: str, name: str) -> Union[Deposit, Taken, None]:
    """ID `ticket` の預かりを、起動のラッパーの名前 `name` で受け取る。無い・錠を取れなければ None、受け取り済みなら `Taken`。"""
    path = _find(state_dir, ticket)
    if path is None:
        return None
    with signals.held(Path(f"{path}.lock"), limits.seconds("relay.signal-lock")) as got:
        data = _read(path) if got else None
        if data is None or data.get("ticket") != ticket or not isinstance(data.get("block"), str):
            return None
        if data.get("taken_by"):
            return Taken(str(data["taken_by"]))
        signals.replace_json(path, {**data, "taken_by": name})
    account = data.get("account")
    return Deposit(path, data["block"], account if isinstance(account, str) else None)


def release(got: Deposit) -> None:
    """子を起動できずに終わった起動の受け取りを戻す（同じ値で打ち直せるように）。"""
    with signals.held(Path(f"{got.path}.lock"), limits.seconds("relay.signal-lock")) as held:
        data = _read(got.path) if held else None
        if data is not None:
            signals.replace_json(got.path, {**data, "taken_by": None})
