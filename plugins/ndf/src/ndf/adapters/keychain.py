"""macOS の Keychain の項目を `security` コマンドで読み書きする（#5138 の決定 4・8）。

項目の名前は claude と同じ規則で組む（サービス名は設定ディレクトリの文字列のハッシュ、アカウント名は子へ渡す環境の
`USER` から `account_name` で求める）。NDF は claude と同じ項目を指す。読む・書く・消すは主キー（アカウント名と
サービス名の組）の項目だけを指す。消すをサービス名だけで実行し直すと、ハッシュが偶然一致した別の設定ディレクトリの
項目まで消しうるので実行し直さない（決定 4・9）。
資格情報の値は起動引数に出さず、`security -i` の標準入力にだけ 16 進（`-X`）で渡す（I5）。1 行の上限を超える行は
起動引数へ切り替えず、`security` を起動せずに `too_long` を返す。終了コードと打ち切りは決定 8 の表の種類へ分ける。
`security` の標準エラーは結果に入れない。待ちの上限は呼び手が `relay.keychain`・`relay.keychain-prompt` から渡す。
"""

from __future__ import annotations

import hashlib
import os
import pwd
import re
import subprocess
import threading
import time
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

SECURITY = "/usr/bin/security"
SERVICE = "Claude Code-credentials"
FALLBACK_ACCOUNT = "claude-code-user"
# 対話モードの 1 行を読む領域は 4096 バイトで、改行と終端の文字を除いた大きさ（決定 4）
LINE_LIMIT = 4094
_ACCOUNT_OK = re.compile(r"[A-Za-z0-9._-]+")
_KINDS = {36: "locked", 128: "denied", 51: "denied", 44: "not_found", 45: "duplicate"}
_HEX = re.compile(r"(?:[0-9a-fA-F]{2})+")
_MARK_OK = re.compile(r"[0-9a-f]{1,64}")

# 既定の Keychain のパス。引けた値か、引けなかった時刻のどちらかを持つ
_default_path: Optional[Path] = None
_default_failed_at: Optional[float] = None
# 起動の前の確かめは候補ごとにスレッドで並ぶので、初回の引きで `security` を重ねて打たないよう 1 本ずつにする
_default_lock = threading.Lock()
# 裏で引いている途中か（`claim_default_lookup` が記録し、`default_keychain_path` の終わりに消す）。途中の間は引き直しを投入しない
_lookup_pending = False
_pending_lock = threading.Lock()


@dataclass(frozen=True)
class Result:
    """`security` の結果。`kind` は ok・locked・denied・not_found・duplicate・unavailable・timeout・failed・too_long。"""

    kind: str
    value: str = field(default="", repr=False)
    code: Optional[int] = None
    seconds: float = 0.0


def _without_value(got: Result, kind: Optional[str] = None) -> Result:
    """`got` の終了コードと経過秒を引き継ぎ、値を含めない結果。`kind` を渡せばその種類にする（無ければ `got` の種類）。"""
    return Result(got.kind if kind is None else kind, code=got.code, seconds=got.seconds)


def service_name(config_dir: Optional[str]) -> str:
    """claude が使う項目のサービス名。設定ディレクトリがあれば、NFC 正規化した文字列の SHA-256 の先頭 8 桁を足す。"""
    if config_dir is None:
        return SERVICE
    digest = hashlib.sha256(unicodedata.normalize("NFC", config_dir).encode("utf-8")).hexdigest()
    return f"{SERVICE}-{digest[:8]}"


def account_name(environ: Mapping[str, str]) -> str:
    """claude が使う項目のアカウント名。claude と同じく `USER` を使い、無いか空ならプロセスの利用者名を使う。
    利用者名を引けないか、名前が英数字と `._-` 以外を含めば `claude-code-user`。"""
    user = environ.get("USER") or _login_name()
    return user if user is not None and user.isascii() and _ACCOUNT_OK.fullmatch(user) else FALLBACK_ACCOUNT


def _login_name() -> Optional[str]:
    """プロセスの実効 UID の利用者名（claude が使う Node の `os.userInfo().username` と同じ）。引けなければ None。"""
    try:
        return pwd.getpwuid(os.geteuid()).pw_name
    except (KeyError, OSError):  # noqa: NDF401 ファイル: 利用者のデータベースに無ければ claude と同じ予備の名前にする
        return None


def _kind(code: int) -> str:
    """終了コードの種類（決定 8 の表）。表に無い 0 以外は `failed`。"""
    return _KINDS[code] if code in _KINDS else "failed"


def _run(args: list[str], stdin: Optional[str], seconds: float) -> Result:
    """`/usr/bin/security` を打つ。上限を越えたらプロセスを止めて `timeout`（`subprocess.run` が止める）。
    上限が残っていなければ起動せずに `timeout`（子を起動してから打ち切りを判定させない）。"""
    if seconds <= 0:
        return Result("timeout")
    began = time.monotonic()
    try:
        done = subprocess.run([SECURITY, *args], input=stdin, capture_output=True, text=True, timeout=seconds, check=False)
    except subprocess.TimeoutExpired:
        return Result("timeout", seconds=seconds)
    except OSError:
        return Result("unavailable", seconds=time.monotonic() - began)
    elapsed = time.monotonic() - began
    if done.returncode != 0:
        return Result(_kind(done.returncode), code=done.returncode, seconds=elapsed)
    return Result("ok", value=done.stdout, code=0, seconds=elapsed)


def valid_mark(mark: str) -> bool:
    """項目の識別子に使える値か（16 進の小文字。`security -i` の 1 行へ引用せずに置ける）。"""
    return _MARK_OK.fullmatch(mark) is not None


def _mark_args(mark: Optional[str]) -> list[str]:
    """項目の識別子（generic attribute。`-G`）の引数。識別子は 16 進の小文字だけを受ける（`security -i` の 1 行へ引用せずに置ける）。"""
    if mark is None:
        return []
    if not valid_mark(mark):
        raise ValueError("項目の識別子は 16 進の小文字")
    return ["-G", mark]


def _add_line(config_dir: str, environ: Mapping[str, str], payload: str, create: bool = False, mark: Optional[str] = None) -> str:
    """`security -i` へ渡す書き込みの 1 行（改行を除く）。値は 16 進でだけ入る。`create` なら `-U` を付けない（既にあれば失敗する）。

    `mark` を渡すと、項目へその識別子を付ける（書いた確定が自分の項目だけを確かめ・消すため）。"""
    hexed = payload.encode("utf-8").hex()
    update = "" if create else "-U "
    marked = "".join(f"{a} " for a in _mark_args(mark))
    return f'add-generic-password {update}{marked}-a "{account_name(environ)}" -s "{service_name(config_dir)}" -X "{hexed}"'


def line_fits(config_dir: str, environ: Mapping[str, str], payload: str, create: bool = False, mark: Optional[str] = None) -> bool:
    """`write` が同じ `create`・`mark` で渡す 1 行が上限に収まれば真。`security` を起動しない。"""
    return len(_add_line(config_dir, environ, payload, create, mark).encode("utf-8")) <= LINE_LIMIT


def _password(out: str) -> Optional[str]:
    """`find-generic-password -w` の標準出力を元の値へ戻す。`security` は印字できないバイト（改行・非 ASCII）を
    含む値を全体の 16 進で出すので、16 進で、戻したバイトに印字できないものがあるときだけ 16 進として読む。
    戻せなければ None。"""
    text = out[:-1] if out.endswith("\n") else out
    if _HEX.fullmatch(text):
        raw = bytes.fromhex(text)
        if any(not 0x20 <= b <= 0x7E for b in raw):
            return _utf8(raw)
    if any(not " " <= c <= "~" for c in text):
        return None
    return text


def _utf8(raw: bytes) -> Optional[str]:
    """UTF-8 として読めるバイトなら文字列、読めなければ None（置き換えて読み、元のバイトへ戻るかで見る）。"""
    text = raw.decode("utf-8", "replace")
    return text if text.encode("utf-8") == raw else None


def _primary_args(config_dir: str, environ: Mapping[str, str]) -> list[str]:
    """主キー（アカウント名とサービス名の組）で項目を指す引数（`-a` と `-s`）。"""
    return ["-a", account_name(environ), "-s", service_name(config_dir)]


def read(config_dir: str, environ: Mapping[str, str], seconds: float) -> Result:
    """主キーの項目の値を読む。16 進で出た値は元に戻し、戻せない出力は `failed`。"""
    args = ["find-generic-password", *_primary_args(config_dir, environ), "-w"]
    got = _run(args, None, seconds)
    if got.kind != "ok":
        return got
    value = _password(got.value)
    if value is None:
        return _without_value(got, "failed")
    return Result("ok", value=value, code=got.code, seconds=got.seconds)


def write(
    config_dir: str, environ: Mapping[str, str], payload: str, seconds: float, create: bool = False, mark: Optional[str] = None
) -> Result:
    """主キーの項目へ `payload`（JSON の文字列）を書く。1 行に収まらなければ `security` を起動せずに `too_long`。

    `create` なら、項目が無いときだけ作る。既にあれば書かずに `duplicate`（確かめと作成の間に別の登録が作った項目を上書きしない）。
    `mark` を渡すと項目へ識別子を付ける（`delete`・`exists` の `mark` で、その識別子の項目だけを指す）。"""
    if not line_fits(config_dir, environ, payload, create, mark):
        return Result("too_long")
    got = _run(["-i"], _add_line(config_dir, environ, payload, create, mark) + "\n", seconds)
    return _without_value(got)


def _marked_args(config_dir: str, mark: str) -> list[str]:
    """識別子で項目を選ぶ検索の引数（サービス名と識別子。アカウント名は渡さない）。

    `security` は `-a` と `-s` がそろうと主キーとみなし、`-G` を検索の条件から外す（Apple の `keychain_find.c` の
    `find_first_generic_password`）。アカウント名を渡さなければ、サービス名と識別子の両方で検索し、見つけた項目そのものを
    扱う。識別子は確定ごとの乱数（`account_files.new_mark`）なので、同じサービス名の別のアカウントの項目と一致しない。

    採らなかった案: 主キーの項目の属性を読んで識別子を比べてから主キーで消す（起動が 2 回になり、読んでから消すまでの間に
    利用者が同じ主キーの項目を作り直すと、その項目を消す）。"""
    return ["-s", service_name(config_dir), *_mark_args(mark)]


def delete(config_dir: str, environ: Mapping[str, str], seconds: float, mark: Optional[str] = None) -> Result:
    """主キーの項目だけを 1 回の起動で消す。見つからなければ消えているとして `ok`（実行し直しても結果が変わらない）。

    `mark` を渡すと、サービス名とその識別子で検索して見つけた項目だけを消す（`_marked_args`。起動は 1 回）。識別子の違う
    項目は見つからないものとして残す。消したときは `code` が 0、見つからなかったときは `code` が 44（`deleted` で見分ける）。"""
    if mark is not None:
        args = ["delete-generic-password", *_marked_args(config_dir, mark)]
    else:
        args = ["delete-generic-password", *_primary_args(config_dir, environ)]
    got = _run(args, None, seconds)
    return _without_value(got, "ok" if got.kind == "not_found" else got.kind)


def deleted(got: Result) -> bool:
    """`delete` の結果が、項目を見つけて消したか（見つからずに `ok` になったのではない）。"""
    return got.kind == "ok" and got.code == 0


def present(config_dir: str, environ: Mapping[str, str], seconds: float) -> Result:
    """主キー（アカウント名とサービス名）の項目があるかを引く（値は読まない）。あれば `ok`、無ければ `not_found`。"""
    got = _run(["find-generic-password", *_primary_args(config_dir, environ)], None, seconds)
    return _without_value(got)


def exists(config_dir: str, environ: Mapping[str, str], seconds: float, mark: Optional[str] = None) -> Result:
    """項目を引く（値は読まない）。見つかれば `ok`、無ければ `not_found`。

    `mark` が無ければサービス名だけで引く。あればサービス名とその識別子で引く（`_marked_args`）。どちらも `environ` は使わない。"""
    args = ["find-generic-password", *(_marked_args(config_dir, mark) if mark is not None else ["-s", service_name(config_dir)])]
    got = _run(args, None, seconds)
    return _without_value(got)


def keychain_info(path: Path, seconds: float) -> Result:
    """`security show-keychain-info <path>` を打ち、終了コードを種類にした結果（値は持たない）。ロックされていれば `locked`。

    パスを省いて打つと既定の Keychain を見たとは読めない（`Keychain "<NULL>"` で 0 を返す）ので、パスは必ず渡す（#5331 の決定 3）。"""
    return _without_value(_run(["show-keychain-info", str(path)], None, seconds))


def default_keychain_path(seconds: float, retry_after: float) -> Optional[Path]:
    """既定の Keychain のファイルのパス。引けた値はプロセスの間持つ。引けなければ None を返し、失敗から
    `retry_after` 秒を過ぎるまでは `security` を打たずに None を返す。"""
    try:
        return _look_up_default(seconds, retry_after)
    finally:
        _end_lookup()


def _look_up_default(seconds: float, retry_after: float) -> Optional[Path]:
    global _default_path, _default_failed_at
    with _default_lock:
        if _default_path is not None:
            return _default_path
        if _default_failed_at is not None and time.monotonic() - _default_failed_at < retry_after:
            return None
        got = _run(["default-keychain", "-d", "user"], None, seconds)
        text = got.value.strip().strip('"').strip() if got.kind == "ok" else ""
        if not text:
            _default_failed_at = time.monotonic()
            return None
        _default_path, _default_failed_at = Path(text), None
        return _default_path


def known_default_keychain_path() -> Optional[Path]:
    """引けている既定の Keychain のファイルのパス（`security` を打たない）。まだ引けていなければ None。"""
    return _default_path


def claim_default_lookup(retry_after: float) -> bool:
    """既定の Keychain のパスを引く時期なら、引いている途中として記録して真を返す。

    引く時期は、まだ引けておらず、前の失敗から `retry_after` 秒を過ぎていて、ほかに引いている途中でないとき。
    真を受けた呼び手は `default_keychain_path` を必ず 1 回打つ（その終わりで記録を消す）。"""
    global _lookup_pending
    with _pending_lock:
        if _lookup_pending or _default_path is not None or _default_lookup_waits(_default_failed_at, retry_after):
            return False
        _lookup_pending = True
        return True


def _default_lookup_waits(failed_at: Optional[float], retry_after: float) -> bool:
    """前の失敗（`failed_at`）から `retry_after` 秒の内なら真。失敗が無ければ偽。"""
    return failed_at is not None and time.monotonic() - failed_at < retry_after


def _end_lookup() -> None:
    global _lookup_pending
    with _pending_lock:
        _lookup_pending = False


def reset_default_keychain_path() -> None:
    """持った既定の Keychain のパスと失敗の時刻を消す（テストが状態を戻すため）。"""
    global _default_path, _default_failed_at, _lookup_pending
    _default_path, _default_failed_at, _lookup_pending = None, None, False
