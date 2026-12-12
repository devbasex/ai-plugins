"""用語集の本体（1 語 1 ファイル）の名前とパスの規則（#2884）。

本体の保存の形を知るのはこのモジュールだけである。ここには、語からファイル名を導く規則・「同じ語」と「同じパス」の
キー・コンテキストの id の規則・リポジトリの外に出ないパスの確かめと、本体の読み書きを置く。一時ファイルを経る書き込みは
`glossary_write`、一時ファイルの記録と片付けは `glossary_temps`、アクセス権は `glossary_access` が持つ。外から呼ぶ名前は設計書 `issues/2884/design.md` の「データ構造」の規則と一致させる。
"""

from __future__ import annotations

import errno
import hashlib
import itertools
import json
import os
import re
import sys
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import Any, Optional
from urllib.parse import unquote

from ndf.core import places
from ndf.domains.records import jsonfile
from ndf.domains.records.glossary_access import read_dir_beneath
from ndf.domains.records.glossary_temps import is_temp, sweep_temps
from ndf.domains.records.glossary_write import replace_files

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


def _is_link(entry: Path | os.DirEntry[str]) -> bool:
    """シンボリックリンクか、Windows のジャンクションなど別の場所を指す再解析ポイントか。無いパスは False。"""
    if entry.is_symlink():
        return True
    if sys.platform != "win32":
        return False
    try:
        info = entry.stat(follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いパスは別の場所を指さない
        return False
    # 名前の代わりを表すビット（IsReparseTagNameSurrogate）。クラウド同期などの再解析ポイントは立てない
    return bool(info.st_reparse_tag & 0x20000000)


def safe_path(root: Path, rel: str) -> Path:
    """`root` からの相対パスを返す。外に出る・絶対パス・`..`・リンク（ジャンクションを含む）なら `outside_repo` で止まる。"""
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
        if _is_link(current):
            raise _path_error(rel, "シンボリックリンクかジャンクション")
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


def _every_name(name: str) -> bool:
    return True


def _scan_entries(
    root: Path, rel: str, items: list[dict[str, Any]], wanted: Callable[[str], bool] = _every_name
) -> list[tuple[str, os.DirEntry[str]]]:
    """`rel` の下の（NFC の名前、エントリ）を名前順に返す。無ければ空。

    一時ファイルと、`wanted` が False を返す名前は調べない。リンクは `outside_repo`、読めないものは `invalid_file` を `items` に足す。
    """
    try:
        with os.scandir(safe_path(root, rel)) as it:
            entries = list(it)
    except StoreError as exc:
        items.extend(exc.items)
        return []
    except FileNotFoundError:
        return []
    except OSError as exc:
        items.append(_invalid_item(rel, f"ディレクトリとして読めない（{exc.strerror}）"))
        return []
    out = []
    for entry in entries:
        name = unicodedata.normalize("NFC", entry.name)
        if is_temp(entry.name) or not wanted(name):
            continue
        try:
            if _is_link(entry):
                items.append({"path": f"{rel}/{entry.name}", "reason": "outside_repo"})
            else:
                out.append((name, entry))
        except OSError as exc:
            items.append(_invalid_item(f"{rel}/{entry.name}", f"調べられない（{exc.strerror}）"))
    return sorted(out, key=lambda e: e[0])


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


def _plan_terms(
    root: Path, source: str, terms: Sequence[Mapping[str, Any]]
) -> tuple[list[tuple[Path, str]], list[tuple[Iterable[str], Path]]]:
    by_context: dict[str, list[Mapping[str, Any]]] = {}
    for term in terms:
        by_context.setdefault(term["context"], []).append(term)
    pairs: list[tuple[Path, str]] = []
    listings: list[tuple[Iterable[str], Path]] = []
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
    # 書き込みの記録の一覧は、コンテキストの数によらず 1 度だけ読む
    sweep_temps(listings)
    for _, directory in listings:
        directory.mkdir(parents=True, exist_ok=True)
    replace_files(pairs)
    return [p.relative_to(root).as_posix() for p, _ in pairs]


def _is_json_name(name: str) -> bool:
    return name.endswith(".json")


def _is_context_id(name: str) -> bool:
    try:
        check_context_id(name)
    except StoreError:  # noqa: NDF401 ファイル: 規則に合わない名前は用語集を構成しない
        return False
    return True


def tree_digest(root: Path, source: str) -> str:
    """新しい形の用語集を構成するファイル（`README.md`・`contexts/*.json`・`terms/<id>/*.json`）だけの内容を表す SHA-256。

    ほかの名前のファイルは、リンクでも数えず止まらない。構成するファイルとその親がリンクなら `outside_repo` で止まる。
    """
    items: list[dict[str, Any]] = []
    # 本体からの相対のディレクトリ → その中のファイルの名前。親のディレクトリは、同じディレクトリのファイルの間で 1 度だけ開く
    groups: dict[str, list[str]] = {}
    try:
        if safe_path(root, f"{source}/{README}").is_file():
            groups[""] = [README]
    except StoreError as exc:
        items.extend(exc.items)
    terms = _scan_entries(root, f"{source}/{TERMS_DIR}", items, _is_context_id)
    for rel in [CONTEXTS_DIR, *(f"{TERMS_DIR}/{entry.name}" for _, entry in terms if entry.is_dir())]:
        found = _scan_entries(root, f"{source}/{rel}", items, _is_json_name)
        names = [entry.name for _, entry in found if entry.is_file()]
        if names:
            groups[rel] = names
    if items:
        raise StoreError.from_items(items)
    files = sorted(f"{rel_dir}/{name}" if rel_dir else name for rel_dir, names in groups.items() for name in names)
    h = hashlib.sha256()
    # パスの昇順に 1 ファイルずつハッシュへ加え、本文は 1 ファイル分だけ持つ。同じディレクトリのファイルは昇順で
    # 連続するので、続くファイルの間で親を 1 度だけ開く
    for rel_dir, group in itertools.groupby(files, key=lambda rel: rel.rpartition("/")[0]):
        rels = list(group)
        bodies = iter(rels)

        def add(body: bytes, bodies: Iterator[str] = bodies) -> None:
            h.update(next(bodies).encode("utf-8") + b"\0" + body + b"\0")

        _read_members(root, source, rel_dir, [rel.rpartition("/")[2] for rel in rels], add)
    return h.hexdigest()


def _read_members(root: Path, source: str, rel_dir: str, names: list[str], sink: Callable[[bytes], None]) -> None:
    """列挙した後でリンクに差し替わっていても、たどらずに `outside_repo` で止まる。"""
    where = f"{source}/{rel_dir}" if rel_dir else source
    try:
        read_dir_beneath(root, where, names, sink)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise _path_error(where, "列挙した後でリンクに替わった") from exc
        raise
