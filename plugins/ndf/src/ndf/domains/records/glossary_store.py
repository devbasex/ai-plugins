"""用語集の本体（1 語 1 ファイル）の名前とパスの規則（#2884）。

本体の保存の形を知るのはこのモジュールだけである。ここには、語からファイル名を導く規則・「同じ語」と「同じパス」の
キー・コンテキストの id の規則・リポジトリの外に出ないパスの確かめを置く。どれも副作用の無い関数で、ファイルを
書かない。外から呼ぶ名前は設計書 `issues/2884/design.md` の「データ構造」の規則と一致させる。
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any, Optional
from urllib.parse import unquote

from ndf.core import places

# 文書の保存先（コミットしない）。本体のディレクトリとは実パスで重ねない
DOC_DIR = places.relpath("glossary-doc")

# 語ファイルの名前で `%XX` に置き換える文字（`%` はエンコードの目印なので自分自身も置き換える）
ESCAPED = '%/\\:*?"<>|'
# 語ファイルの名前の上限（UTF-8 のバイト数。`.json` を含む）
MAX_NAME_BYTES = 255

# コンテキストの id の規則: 英小文字・数字・`-` だけで、`-` で始まらず終わらず、続かない
CONTEXT_ID = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
MAX_ID_LENGTH = 64
# Windows の予約デバイス名（`ntpath.isreserved` と同じ判定。上付きの数字を含む）。語ファイルの名前では先頭の 1 文字を置き換える
_DEVICE_NAMES = frozenset({"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {f"{d}{n}" for d in ("COM", "LPT") for n in "0123456789¹²³"})
# コンテキストの id に使えない名前。予約デバイス名のうち id の構文に合うもの（id は英小文字だけなので小文字にする）
RESERVED_IDS = frozenset(n.lower() for n in _DEVICE_NAMES if CONTEXT_ID.fullmatch(n.lower()))

_FORMATS = {"json": True, "json-files": False}


class StoreError(ValueError):
    """本体の読み書きとパスの規則に反した。

    `reason` は停止理由の分類、`items` は利用者へ返す項目（どの項目も自分の `reason` を持つ）。設定全体の誤りは
    `reason` が `config` で `items` が空。項目ごとの違反は `from_items` で作り、`reason` は項目の理由が 1 種類ならそれ、
    混ざれば `mixed` になる。
    """

    def __init__(self, message: str, reason: str = "config", items: Optional[list[dict[str, Any]]] = None) -> None:
        super().__init__(message)
        self.reason = reason
        self.items: list[dict[str, Any]] = items if items is not None else []

    @classmethod
    def from_items(cls, items: list[dict[str, Any]], message: str = "") -> "StoreError":
        """項目から例外を作る。`items` は 1 件以上で、どれも `reason` を持つ。"""
        reasons = {i["reason"] for i in items}
        reason = next(iter(reasons)) if len(reasons) == 1 else "mixed"
        return cls(message or f"用語集の本体の規則に反する（{reason}）", reason, items)


def is_legacy(config: Mapping[str, Any]) -> bool:
    """設定の `format` が無いか `json` なら True（旧い単一ファイル）、`json-files` なら False。それ以外は止まる。"""
    fmt = config["format"] if "format" in config else "json"
    if not isinstance(fmt, str) or fmt not in _FORMATS:
        raise StoreError.from_items([{"reason": "legacy_format", "detail": str(fmt)}], f"用語集の設定の format が不明: {fmt!r}")
    return _FORMATS[fmt]


def check_context_id(cid: str) -> None:
    """コンテキストの id が規則に合わなければ `invalid_context_id` で止まる。"""
    if not isinstance(cid, str) or not CONTEXT_ID.fullmatch(cid):
        detail = "英小文字・数字・`-` だけで、`-` で始まらず終わらず、続かない"
    elif len(cid) > MAX_ID_LENGTH:
        detail = f"{MAX_ID_LENGTH} 文字以下"
    elif cid in RESERVED_IDS:
        detail = "Windows の予約デバイス名"
    else:
        return
    raise StoreError.from_items(
        [{"context": cid, "reason": "invalid_context_id", "detail": detail}], f"コンテキストの id が規則に反する: {cid!r}"
    )


def term_key(term: str) -> str:
    """「同じ語」の比べるキー（NFC にして `casefold`）。"""
    return unicodedata.normalize("NFC", term).casefold()


def path_key(filename: str) -> str:
    """「同じパス」のキー（NFD → `casefold` → NFD）。大文字小文字を区別しない保存先で同じファイルになる名前は同じ値になる。"""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", filename).casefold())


def _escape(ch: str) -> str:
    return "".join(f"%{b:02X}" for b in ch.encode("utf-8"))


def _is_escaped(ch: str) -> bool:
    return ch in ESCAPED or ord(ch) < 0x20 or unicodedata.category(ch) == "Cf"


def term_filename(term: str) -> str:
    """語から語ファイルの名前（`.json` 付き）を導く。UTF-8 で 255 バイトを超えれば `name_too_long`。"""
    if not term:
        raise StoreError.from_items([{"term": term, "reason": "invalid_file", "detail": "term が空"}], "語が空")
    name = "".join(_escape(c) if _is_escaped(c) else c for c in unicodedata.normalize("NFC", term))
    if name.startswith("."):
        name = _escape(name[0]) + name[1:]
    if name.endswith((".", " ")):
        name = name[:-1] + _escape(name[-1])
    if name.partition(".")[0].rstrip(" ").upper() in _DEVICE_NAMES:
        name = _escape(name[0]) + name[1:]
    name += ".json"
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        raise StoreError.from_items(
            [{"term": term, "reason": "name_too_long", "detail": f"UTF-8 で {MAX_NAME_BYTES} バイトを超える"}],
            f"語のファイル名が {MAX_NAME_BYTES} バイトを超える: {term!r}",
        )
    return name


def name_to_term(filename: str) -> str:
    """導いた名前から語を戻す（`%XX` を戻して NFC にする）。名前が導いたものかは `term_filename` と比べて確かめる。"""
    if not filename.endswith(".json"):
        raise StoreError.from_items(
            [{"path": filename, "reason": "invalid_file", "detail": ".json で終わらない"}],
            f"語ファイルの名前が .json で終わらない: {filename}",
        )
    try:
        return unicodedata.normalize("NFC", unquote(filename.removesuffix(".json"), errors="strict"))
    except UnicodeDecodeError as exc:
        raise StoreError.from_items(
            [{"path": filename, "reason": "invalid_file", "detail": "`%XX` が UTF-8 として読めない"}],
            f"語ファイルの名前が読めない: {filename}",
        ) from exc


def _path_error(rel: str, why: str) -> StoreError:
    return StoreError.from_items([{"path": rel, "reason": "outside_repo"}], f"{why}: {rel}")


def safe_path(root: Path, rel: str) -> Path:
    """`root` からの相対パスを返す。外に出る・絶対パス・`..`・シンボリックリンクなら `outside_repo` で止まる。"""
    # 実際のファイル操作と同じ規則で分ける（Windows では `\` も区切りで、`C:` はドライブ指定。POSIX ではどちらも普通の文字）
    path = Path(rel)
    if path.drive or path.root:
        raise _path_error(rel, "絶対パス")
    parts = path.parts
    if ".." in parts:
        raise _path_error(rel, "`..` を含む")
    # Windows では途中の要素の `C:` がドライブ指定、`a:b` が代替データストリームとして読み替えられる
    if os.name == "nt" and any(":" in part for part in parts):
        raise _path_error(rel, "`:` を含む要素")
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise _path_error(rel, "シンボリックリンク")
    if not current.resolve().is_relative_to(root.resolve()):
        raise _path_error(rel, "実パスがリポジトリの外")
    return current


def _path_keys(parts: tuple[str, ...]) -> list[str]:
    return [path_key(p) for p in parts]


def _covers_path(outer: Path, inner: Path) -> bool:
    """ファイルシステム上で `outer` が `inner` 自身か祖先なら True。

    存在する祖先は `samefile` で比べ、まだ無い末尾は `path_key` で比べる（大文字小文字・正規化を区別しない保存先でも
    同じ場所になる名前を重なりとみなす。設定はクローンの間で共有するので、いちばん厳しい保存先の規則に合わせる）。
    """
    base, tail = outer, []
    while not base.exists() and base != base.parent:
        tail.insert(0, base.name)
        base = base.parent
    for anc in (inner, *inner.parents):
        if anc.exists() and os.path.samefile(anc, base):
            rest = _path_keys(inner.relative_to(anc).parts)
            return rest[: len(tail)] == _path_keys(tuple(tail))
    return False


def check_separate(root: Path, source: str) -> None:
    """設定の本体のディレクトリを確かめる。文書の保存先と実パスで重なれば `outside_repo` で止まる。

    設定はクローンの間で共有するので、Windows で絶対パス・ドライブ指定・代替データストリームになる値は、どの OS でも拒む。
    """
    if PureWindowsPath(source).root or ":" in source:
        raise _path_error(source, "Windows でリポジトリの中を指さない")
    src = safe_path(root, source).resolve()
    doc = safe_path(root, DOC_DIR).resolve()
    ks, kd = _path_keys(src.parts), _path_keys(doc.parts)
    n = min(len(ks), len(kd))
    if ks[:n] == kd[:n] or _covers_path(src, doc) or _covers_path(doc, src):
        raise _path_error(source, f"文書の保存先 {DOC_DIR} と重なる")
