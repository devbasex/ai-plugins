"""用語集の本体（1 語 1 ファイル）の名前とパスの規則（#2884）。

本体の保存の形を知るのはこのモジュールだけである。ここには、語からファイル名を導く規則・「同じ語」と「同じパス」の
キー・コンテキストの id の規則・リポジトリの外に出ないパスの確かめを置く。どれも副作用の無い関数で、ファイルを
書かない。外から呼ぶ名前は設計書 `issues/2884/design.md` の「データ構造」の規則と一致させる。
"""

from __future__ import annotations

import contextlib
import errno
import functools
import hashlib
import json
import os
import re
import secrets
import socket
import stat
import sys
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any, Optional
from urllib.parse import unquote

from ndf.contracts.worker_paths import ACL_ACCESS
from ndf.core import places
from ndf.domains.records import jsonfile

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

# 本体の中身の名前（本体のディレクトリからの相対）
README, CONTEXTS_DIR, TERMS_DIR = "README.md", "contexts", "terms"
README_MARK = "<!-- ndf records glossary が作る。手で直さない -->"
# 書く項目の順序。ファイルにこれ以外の項目があれば、その後に項目名の昇順で書く
TERM_KEYS = (
    "term",
    "meaning",
    "source",
    "pending_source",
    "code",
    "deprecated",
    "deprecated_standalone",
    "deprecated_code",
    "deprecated_except",
)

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
    try:
        term.encode("utf-8")
    except UnicodeEncodeError as exc:
        # 項目はそのまま出力へ渡るので、UTF-8 にできない文字を `\udXXX` の形の文字列に直して持たせる
        shown = term.encode("utf-8", "backslashreplace").decode("utf-8")
        raise StoreError.from_items(
            [{"term": shown, "reason": "invalid_file", "detail": "term を UTF-8 にできない"}], f"語を UTF-8 にできない: {shown}"
        ) from exc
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


# ---- 本体の読み書き -------------------------------------------------------------------------------------------------

# `temp_name` が作る一時ファイルの名前（pid・乱数・確認用の値）。この形の判定は `is_temp` だけが持つ
_TEMP = re.compile(r"\.tmp-(\d+)-([0-9a-f]{8})-([0-9a-f]{16})\.tmp")


class ReplaceError(OSError):
    """`replace_files` が名前の変更の途中で止まった。`replaced` は名前を変え終えたパス、`failed` は失敗したパス。"""

    def __init__(self, message: str, replaced: list[Path], failed: Path, changed: bool = False) -> None:
        super().__init__(message)
        self.replaced = replaced
        self.failed = failed
        self.changed = changed


def is_temp(name: str) -> bool:
    """`temp_name` が作る一時ファイルの名前（`.tmp-<pid>-<8 文字の乱数>-<16 文字の確認用の値>.tmp`）の形か。"""
    return _TEMP.fullmatch(name) is not None


@functools.lru_cache(maxsize=1)
def _pid_scope() -> Optional[str]:
    """pid が同じプロセスを指す範囲（Linux は起動ごとの id と PID 名前空間、macOS・Windows はホスト）。分からなければ `None`。"""
    if sys.platform in ("win32", "darwin"):
        return f"{sys.platform}:{socket.gethostname()}"
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        return f"{boot}:{os.readlink('/proc/self/ns/pid')}"
    except OSError:  # noqa: NDF401 ファイル: /proc を読めなければ、一時ファイルを自動で消さない
        return None


def _temp_tag(pid: str, nonce: str) -> Optional[str]:
    scope = _pid_scope()
    return None if scope is None else hashlib.sha256(f"ndf-glossary-temp:{scope}:{pid}:{nonce}".encode()).hexdigest()[:16]


def temp_name() -> str:
    """新しい一時ファイルの名前。確認用の値で、NDF が同じ PID の範囲で作ったことを `sweep_temps` が確かめる。"""
    pid, nonce = str(os.getpid()), secrets.token_hex(4)
    # 範囲が分からない環境では一致しない値にし、誰にも自動で消させない
    return f".tmp-{pid}-{nonce}-{_temp_tag(pid, nonce) or secrets.token_hex(8)}.tmp"


def readme_text() -> str:
    """本体の `README.md` の固定の本文（1 行目がマーカー）。"""
    return (
        f"{README_MARK}\n\n# 用語集の本体\n\n"
        "プロジェクトで使う言葉と意味を、1 語 1 ファイルで持つ。\n\n"
        "- `contexts/<コンテキストの id>.json`: コンテキスト（語の意味が 1 つに決まる範囲）\n"
        "- `terms/<コンテキストの id>/<語のファイル名>.json`: 語\n\n"
        f"語を一覧で読むには、`ndf records glossary render` を打ち、`{DOC_DIR}/index.md` を開く。\n"
    )


def _dump_ordered(data: Mapping[str, Any], keys: Sequence[str]) -> str:
    ordered = [k for k in keys if k in data] + sorted(k for k in data if k not in keys)
    body = ",\n".join(f"  {json.dumps(k, ensure_ascii=False)}: {json.dumps(data[k], ensure_ascii=False)}" for k in ordered)
    return "{\n" + body + "\n}\n"


def format_term(term: Mapping[str, Any]) -> str:
    """語ファイルの本文を固定の形（字下げ 2・項目 1 行・順序固定・末尾の改行）で組む。`context` は書かない。"""
    data = {k: v for k, v in term.items() if k != "context"}
    data["term"] = unicodedata.normalize("NFC", data["term"])
    return _dump_ordered(data, TERM_KEYS)


def _format_context(ctx: Mapping[str, Any]) -> str:
    return _dump_ordered({k: v for k, v in ctx.items() if k != "id"}, ("name", "meaning"))


def _overlap_items(cid: str, entries: Iterable[tuple[str, str, bool]]) -> list[dict[str, Any]]:
    """（語・語ファイルの名前・報告するか）の並びで、先に出たものと重なる語を `duplicate`・`name_collision` にする。"""
    seen_term: set[str] = set()
    seen_path: set[str] = set()
    out: list[dict[str, Any]] = []
    for term, fname, report in entries:
        tk, pk = term_key(term), path_key(fname)
        reason = "duplicate" if tk in seen_term else "name_collision" if pk in seen_path else None
        if reason and report:
            out.append({"context": cid, "term": term, "reason": reason})
        seen_term.add(tk)
        seen_path.add(pk)
    return out


def _invalid_item(path: str, detail: str) -> dict[str, Any]:
    return {"path": path, "reason": "invalid_file", "detail": detail}


def _is_link(entry: os.DirEntry[str]) -> bool:
    """シンボリックリンクか、Windows のジャンクションなど別の場所を指す再解析ポイントか。"""
    if entry.is_symlink():
        return True
    # 名前の代わりを表すビット（IsReparseTagNameSurrogate）。クラウド同期などの再解析ポイントは立てない
    return sys.platform == "win32" and bool(entry.stat(follow_symlinks=False).st_reparse_tag & 0x20000000)


def _scan_entries(root: Path, rel: str, items: list[dict[str, Any]]) -> list[tuple[str, os.DirEntry[str]]]:
    """`rel` の下の（NFC の名前、エントリ）を名前順に返す。無ければ空。

    一時ファイルは飛ばす。リンクは `outside_repo`、ディレクトリとして読めなければ `invalid_file` を `items` に足す。
    """
    found: list[tuple[os.DirEntry[str], bool]] = []
    try:
        with os.scandir(safe_path(root, rel)) as it:
            found = [(entry, _is_link(entry)) for entry in it if not is_temp(entry.name)]
    except StoreError as exc:
        items.extend(exc.items)
    except FileNotFoundError:
        return []
    except OSError as exc:
        items.append(_invalid_item(rel, f"ディレクトリとして読めない（{exc.strerror}）"))
    items.extend({"path": f"{rel}/{entry.name}", "reason": "outside_repo"} for entry, link in found if link)
    return sorted(((unicodedata.normalize("NFC", entry.name), entry) for entry, link in found if not link), key=lambda e: e[0])


def _read_object_entry(entry: os.DirEntry[str], rel: str, items: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    try:
        return jsonfile.read_object(Path(entry.path))
    except (jsonfile.JsonFileError, UnicodeDecodeError):
        items.append(_invalid_item(rel, "JSON のオブジェクトとして読めない"))
        return None


def _nonempty_text(data: Mapping[str, Any], key: str) -> bool:
    return isinstance(data.get(key), str) and bool(data[key])


def _read_contexts(root: Path, source: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    contexts: list[dict[str, Any]] = []
    for name, entry in _scan_entries(root, f"{source}/{CONTEXTS_DIR}", items):
        rel = f"{source}/{CONTEXTS_DIR}/{name}"
        if not entry.is_file() or not name.endswith(".json"):
            items.append(_invalid_item(rel, ".json のファイルでない"))
            continue
        cid = name.removesuffix(".json")
        try:
            check_context_id(cid)
        except StoreError as exc:
            items.extend(exc.items)
            continue
        data = _read_object_entry(entry, rel, items)
        if data is None:
            continue
        if not _nonempty_text(data, "name"):
            items.append(_invalid_item(rel, "name が空でない文字列でない"))
            continue
        # id はファイル名だけが決める。本文に残った `id` は使わない
        contexts.append({"id": cid, **{k: v for k, v in data.items() if k != "id"}})
    return contexts


def read(root: Path, source: str) -> dict[str, Any]:
    """本体を読み、`{contexts, terms}` の辞書で返す。止まる条件はすべて集めて 1 つの `StoreError` にする。"""
    safe_path(root, source)
    items: list[dict[str, Any]] = []
    try:
        if not safe_path(root, f"{source}/{README}").is_file():
            raise StoreError.from_items([{"path": f"{source}/{README}", "reason": "no_store"}], f"用語集の本体が無い: {source}")
    except StoreError as exc:
        if exc.reason == "no_store":
            raise
        items.extend(exc.items)
    contexts = _read_contexts(root, source, items)
    known = {c["id"] for c in contexts}
    terms: list[dict[str, Any]] = []
    for cid, dentry in _scan_entries(root, f"{source}/{TERMS_DIR}", items):
        drel = f"{source}/{TERMS_DIR}/{cid}"
        if not dentry.is_dir():
            items.append(_invalid_item(drel, "ディレクトリでない"))
        elif cid not in known:
            items.append(_invalid_item(drel, "対応するコンテキストが無い"))
        else:
            terms.extend(_read_context_terms(root, source, cid, items))
    if items:
        raise StoreError.from_items(items)
    return {"contexts": contexts, "terms": sorted(terms, key=lambda t: (t["context"], t["term"]))}


def _read_context_terms(root: Path, source: str, cid: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    terms, entries = [], []
    for name, entry in _scan_entries(root, f"{source}/{TERMS_DIR}/{cid}", items):
        rel = f"{source}/{TERMS_DIR}/{cid}/{name}"
        if not entry.is_file() or not name.endswith(".json"):
            items.append(_invalid_item(rel, ".json のファイルでない"))
            continue
        data = _read_object_entry(entry, rel, items)
        if data is None:
            continue
        if not _nonempty_text(data, "term") or not _nonempty_text(data, "meaning"):
            items.append(_invalid_item(rel, "term と meaning が空でない文字列でない"))
            continue
        if not unicodedata.is_normalized("NFC", data["term"]):
            items.append(_invalid_item(rel, "term が NFC でない"))
            continue
        try:
            expected = term_filename(data["term"])
        except StoreError as exc:
            items.extend({"path": rel, **i} for i in exc.items)
            continue
        if expected != name:
            items.append(_invalid_item(rel, f"ファイル名が term から導く名前 {expected} と違う"))
            continue
        terms.append({**data, "context": cid})
        entries.append((data["term"], name, True))
    items.extend(_overlap_items(cid, entries))
    return terms


def build_tree(g: Mapping[str, Any]) -> dict[str, str]:
    """旧い形の辞書から、本体のすべてのファイルを 本体からの相対パス → 本文 で組む。違反はすべて集めて `StoreError`。"""
    items: list[dict[str, Any]] = []
    tree = {README: readme_text()}
    ids = set()
    for ctx in g["contexts"]:
        try:
            check_context_id(ctx["id"])
        except StoreError as exc:
            items.extend(exc.items)
            continue
        ids.add(ctx["id"])
        tree[f"{CONTEXTS_DIR}/{ctx['id']}.json"] = _format_context(ctx)
    entries: dict[str, list[tuple[str, str, bool]]] = {}
    for term in g["terms"]:
        cid = term["context"]
        if cid not in ids:
            items.append({"context": cid, "term": term["term"], "reason": "invalid_context_id", "detail": "contexts に無い"})
            continue
        try:
            fname = term_filename(term["term"])
        except StoreError as exc:
            items.extend({"context": cid, **i} for i in exc.items)
            continue
        entries.setdefault(cid, []).append((unicodedata.normalize("NFC", term["term"]), fname, True))
        tree[f"{TERMS_DIR}/{cid}/{fname}"] = format_term(term)
    for cid, es in entries.items():
        items.extend(_overlap_items(cid, es))
    if items:
        raise StoreError.from_items(items)
    return tree


def _listdir(directory: Path) -> list[os.DirEntry[str]]:
    with os.scandir(directory) as it:
        return list(it)


def _plan_context(root: Path, source: str, cid: str, terms: Sequence[Mapping[str, Any]]) -> tuple[list[tuple[Path, str]], Path, list[str]]:
    """1 つのコンテキストの語の（書く先、本文）の並びと、読んだディレクトリ・名前の一覧を返す。ディレクトリは 1 回だけ読む。"""
    check_context_id(cid)
    ctx_file = safe_path(root, f"{source}/{CONTEXTS_DIR}/{cid}.json")
    if not ctx_file.is_file():
        raise StoreError.from_items(
            [_invalid_item(f"{source}/{CONTEXTS_DIR}/{cid}.json", "コンテキストが無い")], f"コンテキストが無い: {cid}"
        )
    directory = safe_path(root, f"{source}/{TERMS_DIR}/{cid}")
    names = [e.name for e in _listdir(directory)] if directory.is_dir() else []
    actual: dict[str, list[str]] = {}
    for n in names:
        if not is_temp(n):
            actual.setdefault(unicodedata.normalize("NFC", n), []).append(n)
    batch, exact, pairs = [], set(), []
    found: list[dict[str, Any]] = []
    for term in terms:
        fname = term_filename(term["term"])
        batch.append((unicodedata.normalize("NFC", term["term"]), fname, True))
        dest = directory / fname
        if fname in actual:
            exact.add(fname)
            # NFC と NFD の名前が両方あると、どちらを書き直すかを決められない
            if len(actual[fname]) > 1:
                found.append({"context": cid, "term": term["term"], "reason": "duplicate"})
                continue
            dest = safe_path(root, f"{source}/{TERMS_DIR}/{cid}/{actual[fname][0]}")
        pairs.append((dest, format_term(term)))
    # 読めない名前（`%XX` が UTF-8 でない）も、重なりの比べには置き換え文字で戻した語を使う
    existing = [
        (unicodedata.normalize("NFC", unquote(nfc.removesuffix(".json"))), nfc, False)
        for nfc in actual
        if nfc not in exact and nfc.endswith(".json")
    ]
    found += _overlap_items(cid, [*existing, *batch])
    if found:
        raise StoreError.from_items(found)
    return pairs, directory, names


def _plan_terms(root: Path, source: str, terms: Sequence[Mapping[str, Any]]) -> tuple[list[tuple[Path, str]], list[tuple[list[str], Path]]]:
    by_context: dict[str, list[Mapping[str, Any]]] = {}
    for term in terms:
        by_context.setdefault(term["context"], []).append(term)
    pairs, listings = [], []
    for cid, group in by_context.items():
        ps, directory, names = _plan_context(root, source, cid, group)
        pairs += ps
        listings.append((names, directory))
    return pairs, listings


def prepare_terms(root: Path, source: str, terms: Sequence[Mapping[str, Any]]) -> list[tuple[Path, str]]:
    """`write_terms` の前半。既存の語と同じかの判定と書く先の決定だけを行い、（書く先、本文）の並びを返す。何も書かない。"""
    return _plan_terms(root, source, terms)[0]


def write_terms(root: Path, source: str, terms: Sequence[Mapping[str, Any]]) -> list[str]:
    """語ファイルをまとめて書き、実際に書いたファイルの根からの相対パスを返す。判定で止まれば何も書かない。"""
    pairs, listings = _plan_terms(root, source, terms)
    for names, directory in listings:
        sweep_temps(names, directory)
        directory.mkdir(parents=True, exist_ok=True)
    replace_files(pairs)
    return [p.relative_to(root).as_posix() for p, _ in pairs]


def tree_digest(root: Path, source: str) -> str:
    """新しい形の用語集を構成するファイルだけの内容を表す SHA-256。ほかのファイルは数えない。"""
    items: list[dict[str, Any]] = []
    files: dict[str, Path] = {}

    def add_json(rel: str) -> None:
        for name, entry in _scan_entries(root, f"{source}/{rel}", items):
            if name.endswith(".json") and entry.is_file():
                files[f"{rel}/{entry.name}"] = Path(entry.path)

    try:
        readme = safe_path(root, f"{source}/{README}")
        if readme.is_file():
            files[README] = readme
    except StoreError as exc:
        items.extend(exc.items)
    add_json(CONTEXTS_DIR)
    for _, dentry in _scan_entries(root, f"{source}/{TERMS_DIR}", items):
        if dentry.is_dir():
            add_json(f"{TERMS_DIR}/{dentry.name}")
    if items:
        raise StoreError.from_items(items)
    h = hashlib.sha256()
    for rel, path in sorted(files.items()):
        h.update(rel.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return h.hexdigest()


# ---- 書き込み（一時ファイル → 名前の変更）・アクセス権・一時ファイルの片付け ------------------------------------------------


def _file_digest(path: Path) -> Optional[str]:
    """本文の SHA-256。無ければ `None`。通常ファイルでなければ（リンクを含む）、たどらずにどの本文とも一致しない空文字を返す。"""
    try:
        info = os.lstat(path)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いことを `None` で表す
        return None
    if not stat.S_ISREG(info.st_mode):
        return ""
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | getattr(os, "O_NOFOLLOW", 0))) as f:
        return hashlib.sha256(f.read()).hexdigest()


def replace_files(
    pairs: Sequence[tuple[Path, str]], private: bool = False, expected: Optional[Mapping[Path, Optional[str]]] = None
) -> None:
    """渡したファイルをすべて一時ファイルへ書いてから、まとめて名前を変える。

    `expected`（書く先 → 前提の本文の SHA-256。新しいファイルは `None`）を渡すと、名前を変える直前に読み直して確かめ、
    違えば残りをやめて `ReplaceError`（`changed=True`）にする。`private=True` は作成者だけが読み書きできる状態で書く。
    """
    staged: list[tuple[Path, Path]] = []
    try:
        for dest, text in pairs:
            staged.append((_stage_file(dest, text, private), dest))
    except BaseException:
        _remove_staged(t for t, _ in staged)
        raise
    done: list[Path] = []
    for i, (tmp, dest) in enumerate(staged):
        try:
            if expected is not None and dest in expected and _file_digest(dest) != expected[dest]:
                raise ReplaceError(f"書き換える直前に変わっていた: {dest}", done, dest, changed=True)
            os.replace(tmp, dest)
        except BaseException as exc:
            _remove_staged(t for t, _ in staged[i:])
            if isinstance(exc, ReplaceError):
                raise
            if isinstance(exc, OSError):
                raise ReplaceError(f"名前を変えられない: {dest}: {exc}", done, dest) from exc
            raise
        done.append(dest)


def _remove_staged(paths: Iterable[Path]) -> None:
    """一時ファイルを消す。消せないものがあっても残りを消し、呼び元の例外を隠さない（残りは `sweep_temps` が後で消す）。"""
    for path in paths:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 消せない一時ファイルは次の書き込みで消す
            path.unlink()


_CREATE_FLAGS = os.O_CREAT | os.O_EXCL | os.O_WRONLY


def _create_exclusive(dest: Path, restricted: bool) -> tuple[int, Path]:
    """書く先と同じディレクトリへ一時ファイルを新しく作る。名前が既にあれば乱数を変えて作り直す。

    `restricted` なら、作った時点から作成者だけが開ける。後から権限を絞っても、先に開かれた記述子は読めるままだからである。
    """
    clash: Optional[FileExistsError] = None
    for _ in range(100):
        tmp = dest.with_name(temp_name())
        try:
            return (_open_restricted(tmp) if restricted else os.open(tmp, _CREATE_FLAGS, 0o666)), tmp
        except FileExistsError as exc:
            clash = exc
    raise clash or FileExistsError(dest)


def _open_restricted(tmp: Path) -> int:
    if sys.platform == "win32":
        return _open_restricted_windows(tmp)
    if sys.platform == "darwin":
        return _open_restricted_darwin(tmp)
    # Linux は既定の ACL を引き継いでも、0600 のグループのビットが mask になり、ほかの利用者の許可が効かない
    return os.open(tmp, _CREATE_FLAGS, 0o600)


def _open_restricted_darwin(tmp: Path) -> int:
    """macOS: 引き継ぐ ACL はモードビットで抑えられない。ACL を外した作成者だけのディレクトリの中で作り、外へ移す。"""
    holder = tmp.with_name(temp_name())
    os.mkdir(holder, 0o700)
    inner = holder / tmp.name
    try:
        _set_acl_darwin(holder, None)
        fd = os.open(inner, _CREATE_FLAGS, 0o600)
        try:
            os.rename(inner, tmp)
        except BaseException:
            os.close(fd)
            _remove_staged([inner])
            raise
    finally:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 空のディレクトリが残っても読み書きは変わらない
            os.rmdir(holder)
    return fd


def _stage_file(dest: Path, text: str, private: bool) -> Path:
    """書く先と同じディレクトリへ一時ファイルを作り、アクセス権を整えてから本文を書く。"""
    try:
        old: Optional[os.stat_result] = os.lstat(dest)
    except FileNotFoundError:
        old = None
    if old is not None and stat.S_ISLNK(old.st_mode):
        raise OSError(errno.ELOOP, "シンボリックリンクは置き換えない", str(dest))
    fd, tmp = _create_exclusive(dest, restricted=private or old is not None)
    try:
        with os.fdopen(fd, "wb") as f:
            if private:
                _make_private(tmp)
            elif old is not None:
                _match_access(dest, tmp, old)
            f.write(text.encode("utf-8"))
            f.flush()
            if old is not None and not private:
                _confirm_mode(tmp, stat.S_IMODE(old.st_mode))
    except BaseException:
        _remove_staged([tmp])
        raise
    return tmp


def _confirm_mode(tmp: Path, mode: int) -> None:
    """本文を書いた後のモードを確かめる。特権の無い書き込みは set-ID ビットを落とすので 1 度だけ付け直し、戻らなければ `OSError`。"""
    if sys.platform == "win32":  # モードは読み取り専用の属性と拡張子から作った値で、アクセス権は DACL が持つ
        return
    if stat.S_IMODE(os.stat(tmp).st_mode) != mode:
        os.chmod(tmp, mode)
        if stat.S_IMODE(os.stat(tmp).st_mode) != mode:
            raise OSError(errno.EPERM, f"モード {mode:04o} をそろえられない: {tmp}")


def _match_access(src: Path, dst: Path, old: os.stat_result) -> None:
    """元のファイルの所有者・グループ・ACL・モードビットを一時ファイルへそろえる。そろえられなければ `OSError`。"""
    if hasattr(os, "chown") and (old.st_uid, old.st_gid) != (os.stat(dst).st_uid, os.stat(dst).st_gid):
        os.chown(dst, old.st_uid, old.st_gid)
    _copy_access(src, dst)
    os.chmod(dst, stat.S_IMODE(old.st_mode))


def _copy_access(src: Path, dst: Path) -> None:
    """元のファイルの ACL（Windows は所有者とグループも）を一時ファイルへ写す。元に ACL が無ければ引き継いだ ACL を外す。"""
    if sys.platform == "win32":
        _copy_access_windows(src, dst)
    elif sys.platform == "darwin":
        _set_acl_darwin(dst, src)
    else:
        _copy_access_linux(src, dst)


def _acl_linux(path: Path) -> Optional[bytes]:
    try:
        return os.getxattr(path, ACL_ACCESS)
    except OSError as exc:
        if exc.errno in (errno.ENODATA, errno.ENOTSUP):
            return None
        raise


def _copy_access_linux(src: Path, dst: Path) -> None:
    want = _acl_linux(src)
    if want is not None:
        os.setxattr(dst, ACL_ACCESS, want)
    elif _acl_linux(dst) is not None:
        os.removexattr(dst, ACL_ACCESS)
    if _acl_linux(dst) != want:
        raise OSError(errno.EIO, f"ACL を写せなかった: {dst}")


def _set_acl_darwin(dst: Path, src: Optional[Path]) -> None:
    """macOS: `src` の ACL を `dst` へ設定する。`src` が `None`、または ACL が無ければ空の ACL にする。"""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    for fn in (libc.acl_get_file, libc.acl_init):
        fn.restype = ctypes.c_void_p
    acl = None
    if src is not None:
        acl = libc.acl_get_file(os.fsencode(src), 0x100)  # ACL_TYPE_EXTENDED
        if not acl and ctypes.get_errno() != errno.ENOENT:
            raise OSError(ctypes.get_errno(), f"ACL を読めない: {src}")
    if not acl:
        acl = libc.acl_init(0)
    try:
        libc.acl_set_file.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
        if libc.acl_set_file(os.fsencode(dst), 0x100, acl) != 0:
            raise OSError(ctypes.get_errno(), f"ACL を設定できない: {dst}")
    finally:
        libc.acl_free.argtypes = [ctypes.c_void_p]
        libc.acl_free(acl)


_SE_FILE_OBJECT = 1
_OWNER_GROUP_DACL = 0x1 | 0x2 | 0x4
_PROTECTED_DACL = 0x80000000
_UNPROTECTED_DACL = 0x20000000
_SE_DACL_PROTECTED = 0x1000


def _win_check(rc: int, what: str) -> None:
    if rc:
        raise OSError(None, what, None, rc)


def _access_sddl(adv: Any, k32: Any, sd: Any) -> str:
    """セキュリティ記述子の所有者・グループ・DACL を、比べられる文字列にする。"""
    import ctypes

    text = ctypes.c_wchar_p()
    if not adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, _OWNER_GROUP_DACL, ctypes.byref(text), None):
        raise OSError(errno.EIO, "アクセス権を文字列にできない")
    try:
        if not text.value:
            raise OSError(errno.EIO, "アクセス権を文字列にできない")
        return _comparable_sddl(text.value)
    finally:
        k32.LocalFree(text)


def _comparable_sddl(sddl: str) -> str:
    """DACL のフラグから、継承の計算の経緯だけを表す AR・AI を除く。継承を止める P と、各エントリの継承のフラグは残す。"""
    return re.sub(r"D:([A-Z_]*)", lambda m: "D:" + m.group(1).replace("AR", "").replace("AI", ""), sddl, count=1)


def _copy_access_windows(src: Path, dst: Path) -> None:
    """Windows: 元のファイルの DACL・継承を止めているか・所有者・グループを一時ファイルへ写し、読み戻して確かめる。

    継承を止めていない DACL は、設定すると今の親から継承し直される。元と違う結果になれば `OSError` で止まる。
    """
    import ctypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    owner, group, dacl, sd = (ctypes.c_void_p() for _ in range(4))

    def load(path: Path) -> None:
        refs = [ctypes.byref(v) for v in (owner, group, dacl)]
        _win_check(
            adv.GetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, _OWNER_GROUP_DACL, *refs, None, ctypes.byref(sd)),
            f"アクセス権を読めない: {path}",
        )

    load(src)
    try:
        want = _access_sddl(adv, k32, sd)
        control, revision = ctypes.c_ushort(), ctypes.c_ulong()
        if not adv.GetSecurityDescriptorControl(sd, ctypes.byref(control), ctypes.byref(revision)):
            raise OSError(errno.EIO, f"継承を止めているかを読めない: {src}")
        flag = _PROTECTED_DACL if control.value & _SE_DACL_PROTECTED else _UNPROTECTED_DACL
        _win_check(
            adv.SetNamedSecurityInfoW(str(dst), _SE_FILE_OBJECT, _OWNER_GROUP_DACL | flag, owner, group, dacl, None),
            f"アクセス権を設定できない: {dst}",
        )
    finally:
        k32.LocalFree(sd)
    load(dst)
    try:
        if _access_sddl(adv, k32, sd) != want:
            raise OSError(errno.EIO, f"アクセス権が元のファイルと同じにならない: {src}")
    finally:
        k32.LocalFree(sd)


def _owner_only_descriptor(adv: Any, k32: Any) -> Any:
    """Windows: 作成者（今のプロセスのトークンの利用者）だけに読み書きを許し、継承を止めるセキュリティ記述子。`LocalFree` で放す。"""
    import ctypes

    k32.GetCurrentProcess.restype = ctypes.c_void_p
    adv.OpenProcessToken.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)]
    adv.GetTokenInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    token = ctypes.c_void_p()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    try:
        size = ctypes.c_ulong()
        adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser。必要な大きさを得る
        buf = ctypes.create_string_buffer(size.value)
        if not adv.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
        sid_text = ctypes.c_wchar_p()
        if not adv.ConvertSidToStringSidW(ctypes.c_void_p.from_buffer_copy(buf), ctypes.byref(sid_text)):
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
        sddl = f"D:P(A;;FA;;;{sid_text.value})"
    finally:
        k32.CloseHandle(token)
    sd = ctypes.c_void_p()
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    return sd


def _descriptor_dacl(adv: Any, sd: Any) -> Any:
    """記述子の DACL。取り出せなければ `OSError`（NULL の DACL を設定すると全員に許すことになる）。"""
    import ctypes

    dacl, present, defaulted = ctypes.c_void_p(), ctypes.c_int(), ctypes.c_int()
    ok = adv.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted))
    if not ok or not present.value or not dacl.value:
        raise OSError(errno.EIO, "作成者だけの DACL を取り出せない")
    return dacl


def _make_private_windows(path: Path) -> None:
    """Windows: DACL を作成者だけに読み書きを許すものに替え、継承を止める。"""
    import ctypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    sd = _owner_only_descriptor(adv, k32)
    try:
        _win_check(
            adv.SetNamedSecurityInfoW(str(path), _SE_FILE_OBJECT, 0x4 | _PROTECTED_DACL, None, None, _descriptor_dacl(adv, sd), None),
            f"アクセス権を設定できない: {path}",
        )
    finally:
        k32.LocalFree(sd)


def _open_restricted_windows(tmp: Path) -> int:
    """Windows: 作成者だけの DACL を付けて新しいファイルを作る（`os.open` は親の DACL を引き継ぐ）。"""
    import ctypes
    import msvcrt

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("descriptor", ctypes.c_void_p), ("inherit", ctypes.c_int)]

    adv = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    ulong, ptr = ctypes.c_ulong, ctypes.c_void_p
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ulong, ulong, ctypes.POINTER(SecurityAttributes), ulong, ulong, ptr]
    k32.CreateFileW.restype = ptr
    k32.CloseHandle.argtypes = [ptr]
    sd = _owner_only_descriptor(adv, k32)
    try:
        _descriptor_dacl(adv, sd)
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), sd.value, 0)
        # GENERIC_WRITE・読み書きの共有（`os.open` と同じ）・CREATE_NEW・FILE_ATTRIBUTE_NORMAL
        handle = k32.CreateFileW(str(tmp), 0x40000000, 0x1 | 0x2, ctypes.byref(attrs), 1, 0x80, None)
        if handle is None or handle == ptr(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    finally:
        k32.LocalFree(sd)
    try:
        return msvcrt.open_osfhandle(handle, os.O_WRONLY)  # type: ignore[attr-defined]
    except BaseException:
        k32.CloseHandle(handle)
        _remove_staged([tmp])
        raise


def _make_private(path: Path) -> None:
    """作ったばかりのファイルを、本文を書く前に作成者だけが読み書きできる状態にする。できなければ `OSError`。"""
    if sys.platform == "win32":
        _make_private_windows(path)
        return
    if sys.platform == "darwin":
        _set_acl_darwin(path, None)
    elif _acl_linux(path) is not None:
        os.removexattr(path, ACL_ACCESS)
    os.chmod(path, 0o600)
    if stat.S_IMODE(os.stat(path).st_mode) & 0o077:
        raise OSError(errno.EIO, f"作成者だけにできなかった: {path}")


def _pid_state(pid: int) -> str:
    """pid のプロセスが `alive`・`dead`・`unknown` のどれかを返す。Windows では `os.kill` を使わない。"""
    if sys.platform == "win32":
        return _pid_state_windows(pid)
    state = "alive"
    try:
        os.kill(pid, 0)
    except OSError as exc:
        state = "dead" if isinstance(exc, ProcessLookupError) else "alive" if isinstance(exc, PermissionError) else "unknown"
    return state


def _pid_state_windows(pid: int, kernel32: Any = None, last_error: Any = None) -> str:
    if kernel32 is None:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        last_error = ctypes.get_last_error  # type: ignore[attr-defined]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return "dead" if last_error() == 87 else "unknown"  # ERROR_INVALID_PARAMETER: その pid のプロセスが無い
    try:
        import ctypes

        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return "unknown"
        return "alive" if code.value == 259 else "dead"  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def sweep_temps(names: Iterable[str], directory: Path) -> None:
    """`names`（呼び元が読んだ名前の一覧）のうち、強制終了で残った NDF の一時ファイルだけを消す。

    名前の確認用の値で、NDF が今と同じ PID の範囲で作ったことを確かめてから、pid のプロセスが無いことと通常ファイルであることを
    見る。別のコンテナや利用者が作ったものは残す。消せなければ残し、次の書き込みに任せる。
    """
    for name in names:
        match = _TEMP.fullmatch(name)
        if not match or _temp_tag(match[1], match[2]) != match[3]:
            continue
        if int(match[1]) == os.getpid() or _pid_state(int(match[1])) != "dead":
            continue
        path = directory / name
        if path.is_file() and not path.is_symlink():
            _remove_staged([path])
