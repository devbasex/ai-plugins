"""次の会話への切り替えで止まった打ち直し（`NDF_RELAY_AGAIN=new:<ID>`）の引継ぎ文の預かり（#5250）。

なぜ預けるか: 切り替えの途中で大きな版上げに止まると、利用者は端末や会話の記録から `ndf-next` のブロックを探して貼るまで続けられない
（MVV の Value 1）。止まるラッパーはブロックを預け、預かりの ID を打ち直しの値に入れる。打ち直した `ndf relay run` は
ID で預かりを受け取り、預けたときと同じ作業ディレクトリで打ち直され、止まる前と同じ送り先（登録の名前と世代が同じ）で起動できたときだけ、
ブロックを最初の入力として送る。

ID は先頭 48 ビットに預けた時刻（ミリ秒）を持つ UUID（バージョン 7 の形）である。時刻を持たせるのは、記録を片付けた後に同じ値で打ち直されても、
期限を過ぎた値として断るためである（記録が無いことを「預けられなかった」と取り違えて会話を開き直さない。Value 3）。

保存先は `<状態の保存先>/relay/again/<ID>/` で、ID から直接引く（ほかの預かりを読まない）。中身は寿命の違う 2 つのファイルに分ける。

- `block.json`（0600）: 本文・止まる前の送り先（`target`: 登録の名前と世代。既定のログインなど確かめられない送り先は null）・
  預けたときの作業ディレクトリ（`cwd`）。子へ渡せたら消す。渡さなかった本文は利用者が貼るために残し、利用者が貼り終えて消す
- `claim.json`（0600）: 受け取りの記録（`taken_by`・`pid`・`state`・`launch`）。`state` は受け取った（`taken`）・子を起動している
  途中（`launching`）・子を起動した（`started`）の 3 つ。同じ値を打ち直しても会話を 2 つ開かない（Value 3）。`launching` のまま
  受け取った起動が居なくなった記録は、子が会話を始めたかを確かめられないので取り直さない

期限を過ぎた ID は、本文も有効な受け取りも無ければ、ディレクトリが残っていても期限切れとして断る（片付けがディレクトリを残す場合も、
同じ値で会話を開き直さない。Value 3）。期限を過ぎた ID には、本文が残っているときだけ受け取りを書く。

片付けは、ID の時刻から `relay.again-keep` を過ぎ、本文が無く、受け取りが無いか、起動済みか、受け取った起動が居ない預かりだけを、
預けるたびに限られた件数だけ行う。受け取りと同じ錠を待たずに取り、取れた預かりだけを片付ける。リンクはたどらず、自分が持つディレクトリ
だけを対象にする。消すのはこのモジュールが書いた 3 つのファイルだけで、ほかのファイルがあるディレクトリは残す（Value 6）。

形はメジャーバージョンをまたいで読む（環境変数 `NDF_RELAY_AGAIN` と同じ約束。コントラクト `ndf-files.json` の列 `across_major`）。
"""

from __future__ import annotations

import contextlib
import json
import os
import random
import re
import stat
import time
import uuid
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional, Union

import psutil

from ndf.contracts import limits
from ndf.core import places
from ndf.domains.relay import signals

BLOCK_FILE = "block.json"
CLAIM_FILE = "claim.json"
_LOCK = "claim.lock"
_OWNED = (CLAIM_FILE, _LOCK, BLOCK_FILE)  # 片付けで消してよい、このモジュールが書くファイル
_MODE = 0o600
TAKEN, LAUNCHING, STARTED = "taken", "launching", "started"
_STATES = (TAKEN, LAUNCHING, STARTED)
PRUNE_BATCH = 8  # 1 回の預かりで片付けを確かめる件数の上限（預かりの数で停止の時間が延びない）
_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


class Deposit(NamedTuple):
    """受け取った預かり。`target` は止まる前の送り先（登録の名前と世代。確かめられない送り先は None）。"""

    ticket: str
    directory: Path
    block: str
    target: Optional[tuple[str, str]]

    @property
    def path(self) -> Path:
        return self.directory / BLOCK_FILE


class Taken(NamedTuple):
    """受け取り済みか受け取り中の預かり。`by` は受け取った起動のラッパーの名前。"""

    by: str


class Unsure(NamedTuple):
    """受け取った起動が子を起動している途中で居なくなり、子が会話を始めたかを確かめられない。`by` は受け取った起動のラッパーの名前。"""

    by: str


class Elsewhere(NamedTuple):
    """預けたときと違う作業ディレクトリで打ち直した。`cwd` は預けたときの作業ディレクトリ（記録に無ければ None）。"""

    cwd: Optional[str]


class Unreadable(NamedTuple):
    """受け取りの記録か本文を読めない（壊れている・権限が無い）。`why` は理由。"""

    why: str


class _Broken(Exception):
    """ファイルはあるが読めない。"""


MISSING, BUSY, EXPIRED = "missing", "busy", "expired"  # `claim` の返り: 本文が無い・錠を取れない・期限を過ぎた値


def new_ticket(now: float) -> str:
    """預かりの ID を作る。先頭 48 ビットに `now` のミリ秒を入れた UUID（バージョン 7 の形）。"""
    rand = int.from_bytes(os.urandom(10), "big")
    value = (int(now * 1000) & (2**48 - 1)) << 80 | 7 << 76 | (rand >> 62 & 0xFFF) << 64 | 2 << 62 | rand & (2**62 - 1)
    return str(uuid.UUID(int=value))


def issued_at(ticket: str) -> Optional[float]:
    """ID の預けた時刻（秒）。バージョン 7 の形でなければ None。"""
    return int(ticket[:8] + ticket[9:13], 16) / 1000 if _ID.fullmatch(ticket) else None


def _past_keep(ticket: str, now: float) -> bool:
    at = issued_at(ticket)
    return at is None or now - at > limits.seconds("relay.again-keep")


def root(state_dir: Path) -> Path:
    return state_dir / places.relpath("relay-again")


def _dir(state_dir: Path, ticket: str) -> Path:
    return root(state_dir) / ticket


def _write(path: Path, data: dict[str, Any]) -> None:
    os.makedirs(path.parent, mode=0o700, exist_ok=True)
    signals.replace_text(path, json.dumps(data, ensure_ascii=False), _MODE)


def _read(path: Path) -> Optional[dict[str, Any]]:
    """記録を読む。無ければ None、あるのに読めない・形が違えば `_Broken`（無いとして上書きしない）。"""
    return _load(path.name, lambda: path.read_text(encoding="utf-8"))


def _read_at(dir_fd: int, name: str) -> Optional[dict[str, Any]]:
    """開いたディレクトリ `dir_fd` の記録 `name` を、リンクをたどらずに読む。返りと例外は `_read` と同じ。"""

    def text() -> str:
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd), encoding="utf-8") as f:
            return f.read()

    return _load(name, text)


def _load(name: str, text: Callable[[], str]) -> Optional[dict[str, Any]]:
    try:
        raw = text()
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い記録は None（読めない記録と分ける）
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise _Broken(f"{name} を読めない（{exc}）") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise _Broken(f"{name} が JSON でない") from exc
    if not isinstance(data, dict):
        raise _Broken(f"{name} の形が違う")
    return data


def deposit(state_dir: Path, ticket: str, block: str, target: Optional[tuple[str, str]], cwd: str) -> Path:
    """ID `ticket` で本文を預け、本文のファイルを返す。書けなければ `OSError`。

    先に役目を終えた預かりを片付けるが、片付けの失敗では今回の本文の保存を止めない。
    """
    with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: ほかの預かりの片付けに失敗しても、今回の本文は預ける
        prune(state_dir, time.time())
    path = _dir(state_dir, ticket) / BLOCK_FILE
    _write(path, {"ticket": ticket, "block": block, "target": list(target) if target else None, "cwd": cwd})
    return path


def _alive(pid: Any) -> bool:
    """受け取った起動のプロセスが居るか（psutil で確かめる）。"""
    return isinstance(pid, int) and pid > 0 and psutil.pid_exists(pid)


def _target(data: dict[str, Any]) -> Optional[tuple[str, str]]:
    got = data.get("target")
    ok = isinstance(got, list) and len(got) == 2 and all(isinstance(v, str) and v for v in got)
    return (got[0], got[1]) if ok else None


def _claim_row(ticket: str, name: str, state: str, launch: Optional[str] = None) -> dict[str, Any]:
    return {"ticket": ticket, "taken_by": name, "pid": os.getpid(), "state": state, "launch": launch}


Claimed = Union[Deposit, Taken, Unsure, Elsewhere, Unreadable, str]


def claim(state_dir: Path, ticket: str, name: str, cwd: str, now: float) -> Claimed:
    """ID の預かりを起動のラッパーの名前 `name` で受け取る。

    返りは、受け取った `Deposit`、受け取り済みか受け取り中の `Taken`、子を起動している途中で受け取った起動が居なくなった `Unsure`、
    預けたときと作業ディレクトリが違う `Elsewhere`（受け取りを書かない）、記録を読めない `Unreadable`、本文が無い `MISSING`、
    錠を取れない `BUSY`、ID の時刻が `relay.again-keep` を過ぎていて本文も有効な受け取りも無い `EXPIRED`（ディレクトリが残っていても
    断る）。`MISSING` でも受け取りを書くので、同じ値の打ち直しは `Taken` になる（会話を 2 つ開かない）。

    期限を過ぎた ID ではディレクトリを作らず、本文が残っているときだけ受け取りを書く。片付けと同じ錠の中で読むので、片付けの途中で
    消えた記録を受け取りとして書き戻さない。
    """
    d, past = _dir(state_dir, ticket), _past_keep(ticket, now)
    if past and not _own_dir(d):
        return EXPIRED  # 片付けた後の値を、預けられなかった値と取り違えない
    if not past:
        os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        with signals.held(d / _LOCK, limits.seconds("relay.signal-lock")) as got:
            if not got:
                return BUSY
            try:
                held, data = _read(d / CLAIM_FILE), _read(d / BLOCK_FILE)
            except _Broken as exc:
                return Unreadable(str(exc))
            refused = _held_by(held)
            if refused is None and past and data is None:
                return EXPIRED  # 片付けが利用者のファイルのためにディレクトリを残しても、同じ値で会話を開き直さない
            refused = refused or _other_place(data, cwd)
            if refused is not None:
                return refused
            _write(d / CLAIM_FILE, _claim_row(ticket, name, TAKEN))
    except FileNotFoundError:  # noqa: NDF401 ファイル: 確かめた後に片付けがディレクトリを消した期限切れの値は断る
        if past:
            return EXPIRED
        raise
    if data is None:
        return MISSING
    return Deposit(ticket, d, data["block"], _target(data))


def _own_dir(d: Path) -> bool:
    """`d` がリンクでなく、この利用者が持つディレクトリか。"""
    try:
        st = os.lstat(d)
    except OSError:  # noqa: NDF401 ファイル: 無い・読めないディレクトリは持っていないとして扱う
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()


def _held_by(held: Optional[dict[str, Any]]) -> Union[Taken, Unsure, Unreadable, None]:
    """受け取りの記録から、取り直せない理由を返す（取り直せれば None）。

    子を起動している途中（`launching`）で受け取った起動が居なくなった記録は、取り直さずに `Unsure` を返す。子の SessionStart の
    記録は書けなくても会話を止めず、子の起動から記録までにも間があるので、記録が無いことを「子が会話を始めていない」証拠にしない。
    """
    if held is None:
        return None
    by, state = held.get("taken_by"), held.get("state")
    if not isinstance(by, str) or not by or state not in _STATES:
        return Unreadable(f"{CLAIM_FILE} の形が違う")
    if state == STARTED or _alive(held.get("pid")):
        return Taken(by)
    if state == LAUNCHING:
        return Unsure(by)
    return None


def _other_place(data: Optional[dict[str, Any]], cwd: str) -> Union[Elsewhere, Unreadable, None]:
    """本文の形が違うか、預けたときと作業ディレクトリが違えば、その理由を返す。"""
    if data is None:
        return None
    if not isinstance(data.get("block"), str):
        return Unreadable(f"{BLOCK_FILE} の形が違う")
    got = data.get("cwd")
    return None if got == cwd else Elsewhere(got if isinstance(got, str) else None)


def mark_launching(state_dir: Path, ticket: str, name: str, launch: str) -> None:
    """子を起動する直前に、受け取りを起動の途中にする（起動の ID `launch` で、後から子が会話を始めたかを照らせる）。"""
    _write(_dir(state_dir, ticket) / CLAIM_FILE, _claim_row(ticket, name, LAUNCHING, launch))


def mark_started(state_dir: Path, ticket: str, name: str, launch: str) -> None:
    """子を起動した。受け取りを起動済みにする（本文は子へ渡せたと分かるまで残す）。"""
    _write(_dir(state_dir, ticket) / CLAIM_FILE, _claim_row(ticket, name, STARTED, launch))


def mark_delivered(state_dir: Path, ticket: str) -> None:
    """本文を子へ渡せた。本文を消す。"""
    (_dir(state_dir, ticket) / BLOCK_FILE).unlink(missing_ok=True)


def release(state_dir: Path, ticket: str) -> None:
    """子を起動できずに終わった起動の受け取りを外す（同じ値で打ち直せるように）。起動済みなら外さない。書けなければ `OSError`。"""
    d = _dir(state_dir, ticket)
    with signals.held(d / _LOCK, limits.seconds("relay.signal-lock")) as got:
        if not got:
            return
        try:
            held = _read(d / CLAIM_FILE)
        except _Broken:  # noqa: NDF401 ファイル: 読めない記録は自分のものと確かめられないので触れない
            return
        if held is not None and held.get("state") in (TAKEN, LAUNCHING) and held.get("pid") == os.getpid():
            (d / CLAIM_FILE).unlink(missing_ok=True)


def _spent_at(dir_fd: int) -> bool:
    """本文が無く、受け取りが無いか、起動済みか、受け取った起動が居ない預かりか。読めない・形の違う預かりは偽（片付けない）。"""
    try:
        os.stat(BLOCK_FILE, dir_fd=dir_fd, follow_symlinks=False)
        return False  # 本文（利用者が貼るもの）が残る
    except FileNotFoundError:  # noqa: NDF401 ファイル: 本文が無ければ受け取りで決める
        pass
    except OSError:  # noqa: NDF401 ファイル: 確かめられない預かりは片付けない
        return False
    try:
        held = _read_at(dir_fd, CLAIM_FILE)
    except _Broken:  # noqa: NDF401 ファイル: 読めない預かりは片付けない
        return False
    if held is None:
        return True
    state = held.get("state")
    return state in _STATES and (state == STARTED or not _alive(held.get("pid")))


def _prune_one(base: Path, name: str) -> None:
    """預かり `name` を、リンクをたどらずに開き、この利用者のディレクトリで、受け取りと同じ錠を待たずに取れて、役目を終えていれば片付ける。

    錠を持ったまま、このモジュールが書くファイルだけを消す（錠のファイルも消すが、期限を過ぎた ID の受け取りは本文が無ければ何も
    書かないので、同じ名前に作られた別の錠で受け取っても記録は増えない）。錠を解いてから、空になったディレクトリを消す。
    """
    try:
        dir_fd = os.open(base / name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:  # noqa: NDF401 ファイル: リンク・先に片付けられた預かりは読み飛ばす
        return
    try:
        if os.fstat(dir_fd).st_uid != os.getuid():
            return
        lock_fd = os.open(_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, _MODE, dir_fd=dir_fd)
        try:
            if not signals.lock(lock_fd, 0) or not _spent_at(dir_fd):
                return  # 受け取りかほかの片付けが使っている・役目を終えていない
            for owned in _OWNED:
                with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 書かれていないファイルは消すものが無い
                    os.unlink(owned, dir_fd=dir_fd)
        finally:
            os.close(lock_fd)  # 閉じると錠も解ける
        os.rmdir(base / name)
    except OSError:  # noqa: NDF401 ファイル: 利用者のファイルが残る・片付けに失敗した預かりは残す
        return
    finally:
        os.close(dir_fd)


def prune(state_dir: Path, now: float) -> None:
    """ID の時刻から `relay.again-keep` を過ぎた預かりのうち、役目を終えたものを `PRUNE_BATCH` 件まで片付ける。

    名前だけを並べ、記録を読むのは選んだ件数だけにする。残っている本文（利用者が貼るもの）は消さない。消すのはこのモジュールが書く
    ファイルだけで、ほかのファイルが残るディレクトリは消さない。別の起動が先に片付けた預かり・リンク・ほかの利用者のディレクトリ・
    錠を取れない預かりは読み飛ばす（`_prune_one`）。
    """
    base = root(state_dir)
    try:
        names = [n for n in os.listdir(base) if _ID.fullmatch(n) and _past_keep(n, now)]
    except FileNotFoundError:  # noqa: NDF401 ファイル: 保存先が無ければ片付けるものも無い
        return
    for name in random.sample(names, min(len(names), PRUNE_BATCH)):  # 本文が残る古い預かりで、ほかの片付けを止めない
        _prune_one(base, name)
