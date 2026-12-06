"""macOS の Keychain の項目を `security` コマンドで読み書きする（#5138 の決定 4・8）。

項目の名前は claude と同じ規則で組む（サービス名は設定ディレクトリの文字列のハッシュ、アカウント名は `USER`）。
項目は主キー（アカウント名とサービス名の組）でだけ指す。サービス名は設定パスのハッシュの先頭 32 ビットでオーナーを
特定できないので、サービス名だけで消す・書く分岐を持たない（C4・Value 6）。
資格情報の値は起動引数に出さず、`security -i` の標準入力にだけ 16 進（`-X`）で渡す（I5）。1 行の上限を超える行は
起動引数へ切り替えず、`security` を起動せずに `too_long` を返す。終了コードと打ち切りは決定 8 の表の種類へ分ける。
`security` の標準エラーは結果に入れない。待ちの上限は呼び手が `relay.keychain`・`relay.keychain-prompt` から渡し、
`security` を複数回打つ関数は、始めに決めた期限の残りだけを各回に渡す（Value 2）。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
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
_KINDS = {36: "locked", 128: "denied", 51: "denied", 44: "not_found"}
# `find-generic-password` の属性の出力で、項目のある Keychain のファイルを示す行（引用符つき、または非 ASCII なら 16 進）
_KEYCHAIN_LINE = re.compile(r'keychain: (?:0x(?P<hex>(?:[0-9A-Fa-f]{2})+) *(?:"[^\n]*")?|"(?P<text>[^"\\\n]+)")')
_HEX = re.compile(r"(?:[0-9a-fA-F]{2})+")

# 既定の Keychain のパスと、それを引いた（または引けなかった）時刻
_default_path: Optional[Path] = None
_default_at: Optional[float] = None


@dataclass(frozen=True)
class Result:
    """`security` の結果。`kind` は ok・locked・denied・not_found・unavailable・timeout・failed・too_long。"""

    kind: str
    value: str = field(default="", repr=False)
    code: Optional[int] = None
    seconds: float = 0.0


def service_name(config_dir: Optional[str]) -> str:
    """claude が使う項目のサービス名。設定ディレクトリがあれば、NFC 正規化した文字列の SHA-256 の先頭 8 桁を足す。"""
    if config_dir is None:
        return SERVICE
    digest = hashlib.sha256(unicodedata.normalize("NFC", config_dir).encode("utf-8")).hexdigest()
    return f"{SERVICE}-{digest[:8]}"


def account_name(environ: Mapping[str, str]) -> str:
    """claude が使う項目のアカウント名。`USER` が無いか英数字と `._-` 以外を含めば `claude-code-user`。"""
    user = environ.get("USER")
    return user if user is not None and user.isascii() and _ACCOUNT_OK.fullmatch(user) else FALLBACK_ACCOUNT


def _kind(code: int) -> str:
    """終了コードの種類（決定 8 の表）。表に無い 0 以外は `failed`。"""
    if code in _KINDS:
        return _KINDS[code]
    return "failed"


def _run(args: list[str], stdin: Optional[str], seconds: float) -> Result:
    """`/usr/bin/security` を打つ。上限を越えたらプロセスを止めて `timeout`（`subprocess.run` が止める）。
    上限が残っていなければ起動せずに `timeout`。"""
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


def _keychain_arg(text: str) -> str:
    """対話モードの 1 行へ入れる引数。引用符の中に入れられない文字を含めば ValueError。"""
    if any(c in text for c in '"\\\n'):
        raise ValueError("unquotable")
    return f'"{text}"'


def _add_line(config_dir: str, environ: Mapping[str, str], payload: str, keychain_file: Optional[str] = None) -> str:
    """`security -i` へ渡す書き込みの 1 行（改行を除く）。値は 16 進でだけ入る。`keychain_file` があれば、その
    Keychain の項目を更新する（`-U`）。無ければ新しく作るだけで、既にあれば失敗する。"""
    hexed = payload.encode("utf-8").hex()
    names = f'-a "{account_name(environ)}" -s "{service_name(config_dir)}" -X "{hexed}"'
    if keychain_file is None:
        return f"add-generic-password {names}"
    return f"add-generic-password -U {names} {_keychain_arg(keychain_file)}"


def _line_ok(line: str) -> bool:
    return len(line.encode("utf-8")) <= LINE_LIMIT


def line_fits(config_dir: str, environ: Mapping[str, str], payload: str) -> bool:
    """`create` が渡す 1 行が上限に収まれば真。`security` を起動しない。"""
    return _line_ok(_add_line(config_dir, environ, payload))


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


def read(config_dir: str, environ: Mapping[str, str], seconds: float) -> Result:
    """項目の値を読む。16 進で出た値は元に戻し、戻せない出力は `failed`。"""
    got = _run(["find-generic-password", "-a", account_name(environ), "-s", service_name(config_dir), "-w"], None, seconds)
    if got.kind != "ok":
        return got
    value = _password(got.value)
    if value is None:
        return Result("failed", code=got.code, seconds=got.seconds)
    return Result("ok", value=value, code=got.code, seconds=got.seconds)


def create(config_dir: str, environ: Mapping[str, str], payload: str, seconds: float) -> Result:
    """項目を新しく作り、`payload`（JSON の文字列）を書く。既にあれば失敗する（`-U` を付けない）。1 行に
    収まらなければ `security` を起動せずに `too_long`。"""
    if not line_fits(config_dir, environ, payload):
        return Result("too_long")
    got = _run(["-i"], _add_line(config_dir, environ, payload) + "\n", seconds)
    return Result(got.kind, code=got.code, seconds=got.seconds)


def _keychain_file(out: str) -> Optional[str]:
    """`find-generic-password`（`-w` なし）の属性の出力から、項目のある Keychain のファイルを取る。"""
    for line in out.splitlines():
        found = _KEYCHAIN_LINE.fullmatch(line.strip())
        if found is None:
            continue
        text = found.group("text")
        return text if text is not None else _utf8(bytes.fromhex(found.group("hex")))
    return None


def update(config_dir: str, environ: Mapping[str, str], payload: str, seconds: float) -> Result:
    """既にある項目の値を `payload` に替える。主キーで項目を引いてその Keychain を指定して書くので、更新に失敗しても
    検索の範囲の別の Keychain に新しい項目を作らない（同じ Keychain に作ろうとして重複で失敗する）。"""
    deadline = time.monotonic() + seconds
    found = _run(["find-generic-password", "-a", account_name(environ), "-s", service_name(config_dir)], None, seconds)
    if found.kind != "ok":
        return Result(found.kind, code=found.code, seconds=found.seconds)
    where = _keychain_file(found.value)
    if where is None:
        return Result("failed", code=found.code, seconds=found.seconds)
    try:
        line = _add_line(config_dir, environ, payload, where)
    except ValueError:
        return Result("failed", code=found.code, seconds=found.seconds)
    if not _line_ok(line):
        return Result("too_long", seconds=found.seconds)
    got = _run(["-i"], line + "\n", deadline - time.monotonic())
    return Result(got.kind, code=got.code, seconds=found.seconds + got.seconds)


def delete(config_dir: str, environ: Mapping[str, str], seconds: float) -> Result:
    """主キー（アカウント名とサービス名）の項目だけを消す。見つからなければ消えているとして `ok`。サービス名だけで
    消す分岐は持たない（オーナーを確かめられない項目を残す。打ち直しでも同じ項目だけを指す）。"""
    got = _run(["delete-generic-password", "-a", account_name(environ), "-s", service_name(config_dir)], None, seconds)
    if got.kind == "not_found":
        return Result("ok", code=got.code, seconds=got.seconds)
    return Result(got.kind, code=got.code, seconds=got.seconds)


def exists(config_dir: str, environ: Mapping[str, str], seconds: float) -> Result:
    """サービス名だけで項目を引く（値は読まない）。見つかれば `ok`、無ければ `not_found`。`environ` は使わない。"""
    got = _run(["find-generic-password", "-s", service_name(config_dir)], None, seconds)
    return Result(got.kind, code=got.code, seconds=got.seconds)


def default_keychain_path(seconds: float, retry_after: float) -> Optional[Path]:
    """既定の Keychain のファイルのパス。引いた値も引けなかったことも `retry_after` 秒だけ持ち、その間は
    `security` を打たない。過ぎたら引き直すので、利用者が既定の Keychain を替えても `retry_after` 秒の内に追う。"""
    global _default_path, _default_at
    if _default_at is not None and time.monotonic() - _default_at < retry_after:
        return _default_path
    got = _run(["default-keychain", "-d", "user"], None, seconds)
    text = got.value.strip().strip('"').strip() if got.kind == "ok" else ""
    _default_path, _default_at = (Path(text) if text else None), time.monotonic()
    return _default_path


def reset_default_keychain_path() -> None:
    """持った既定の Keychain のパスと時刻を消す（テストが状態を戻すため）。"""
    global _default_path, _default_at
    _default_path, _default_at = None, None
