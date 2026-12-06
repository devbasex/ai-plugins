"""メインディレクトリを編集しようとしたときの案内の判断（純粋な関数。ファイルも git も触らない）。

書き込み先のパスを受け、メインディレクトリの下で許可パスの外のものだけを案内の対象にする。worktree の中で打った
書き込み・メインディレクトリの外の書き込みは対象にしない。**案内は止めない。** 意図した操作ならそのまま続けられる。

パスは字面で畳む（`.` と `..`）。畳まずに前方一致で比べると、`<メイン>/a/../../外` が `<メイン>/` で始まって見える。
"""

from __future__ import annotations

import posixpath
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from ndf import identity, values
from ndf.core import json_pointer

# 許可パスの既定（設定に guard.allow_paths の配列が無いとき）。知識と設定の保存先と、git の無視の設定のファイル
GITIGNORE = ".gitignore"
DEFAULT_ALLOW_PATHS = (
    "issues/",
    "docs/",
    ".claude/",
    ".codex/",
    ".kiro/",
    ".agents/",
    ".serena/",
    identity.FIXED_WORDS["ndf_settings_dir"] + "/",
    GITIGNORE,
)
# 読める worktree の設定（`.ndf/worktree.json`）のバージョン
WORKTREE_VERSION = 1
# 案内に並べるパスの上限（超えた分は件数へ丸める）
MAX_LISTED = 5
SUMMARY = "メインディレクトリを編集しています。開発は {wdir}/<ブランチ名> の worktree で行ってください"
CONTEXT = """この編集先は、リポジトリを clone したメインディレクトリです。

{paths}

開発の変更は worktree の中で行います。まだ用意していなければ `ndf worktree create <ブランチ名>` で
{wdir}/<ブランチ名> に作り、そこへ移ってから編集してください。

この編集を止めてはいません。意図した操作であればそのまま続けてください。"""
UNREAD = (
    "このコマンドは構文を読み切れないため、メインディレクトリへの書き込みかを判定していません（止めてはいません）。"
    "書き込むなら、開発の変更は {wdir}/<ブランチ名> の worktree の中で行ってください。"
)


def normalize(path: str, base: str) -> str:
    """`base` を起点に絶対パスへ直し、`.` と `..` を字面で畳む。"""
    return posixpath.normpath(posixpath.join(base, path))


def relative_to(path: str, root: str) -> Optional[str]:
    """`root` からの相対パス（`root` そのものは `.`）。`root` の外なら `None`。"""
    if path == root:
        return "."
    prefix = root.rstrip("/") + "/"
    return path[len(prefix) :] if path.startswith(prefix) else None


def allow_paths(settings: dict[str, Any]) -> tuple[str, ...]:
    """worktree の設定の値から、案内を出さないパス。`guard.allow_paths` の配列があればそれ（空の配列は何も許さない）、無ければ既定。"""
    guard = settings.get("guard")
    items = guard.get("allow_paths") if isinstance(guard, dict) else None
    if not isinstance(items, list):
        return DEFAULT_ALLOW_PATHS
    return tuple(x for x in items if isinstance(x, str) and x)


def is_allowed(rel: str, entries: Iterable[str]) -> bool:
    """末尾が `/` の項目は前方一致（ディレクトリそのものも含む）、それ以外は完全一致とその配下。"""
    for entry in entries:
        if entry.endswith("/"):
            if rel == entry[:-1] or rel.startswith(entry):
                return True
        elif rel == entry or rel.startswith(entry + "/"):
            return True
    return False


@dataclass(frozen=True)
class Location:
    """判断に要る位置。パスは実体へ解決した絶対パス。"""

    main_dir: str
    in_worktree: bool
    allow_paths: tuple[str, ...]
    worktrees_rel: str


def flagged(targets: Iterable[str], base: str, where: Location) -> list[str]:
    """書き込み先のうち案内の対象（メインディレクトリからの相対パス、重なりを除いた順）。"""
    if where.in_worktree:
        return []
    out: list[str] = []
    for target in targets:
        rel = relative_to(normalize(target, base), where.main_dir)
        if rel is None or rel == "." or rel in out:
            continue
        if is_allowed(rel, (where.worktrees_rel + "/", *where.allow_paths)):
            continue
        out.append(rel)
    return out


@dataclass(frozen=True)
class Notice:
    summary: str
    context: str
    # 案内に名前を載せたパス（件数にまとめたパスは含まない）
    listed: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        """hook が会話へ入れる文（要約と本文）。"""
        return f"{self.summary}\n\n{self.context}"


def notice(paths: list[str], worktrees_rel: str, unread: bool = False, room: Optional[int] = None) -> Optional[Notice]:
    """案内の文。構文を読み切れなければ、その旨を先に返す。対象が無ければ `None`。

    `room` を渡すと、`Notice.text` がその字数に収まるパスだけを、前から順に（収まらない長いパスは飛ばして）`MAX_LISTED` 件まで
    載せ、残りは件数にまとめる（hook の注入の上限で、名前を載せたつもりのパスが切れないようにする）。1 件も載らなければ
    件数だけの案内を返し、それも収まらなければ `None`。
    """
    summary = SUMMARY.format(wdir=worktrees_rel)
    if unread:
        got = Notice(summary, UNREAD.format(wdir=worktrees_rel))
        return got if room is None or len(got.text) <= room else None
    if not paths:
        return None
    # 採否は字数の足し算で決め、案内の文は最後に 1 度だけ組み立てる
    fixed = len(summary) + 2 + len(CONTEXT.format(paths="", wdir=worktrees_rel))
    chosen: list[str] = []
    names = 0  # 載せた名前の行の字数（改行を含む）
    for p in paths:
        if len(chosen) == MAX_LISTED:
            break
        line = len(_line(p)) + 1
        if room is None or fixed + names + line + _rest_size(len(chosen) + 1, len(paths)) <= room:
            chosen.append(p)
            names += line
    if room is not None and fixed + names + _rest_size(len(chosen), len(paths)) > room:
        return None
    lines = [_line(p) for p in chosen]
    if len(paths) > len(chosen):
        lines.append(_rest_line(len(chosen), len(paths)))
    return Notice(summary, CONTEXT.format(paths="\n".join(lines), wdir=worktrees_rel), tuple(chosen))


def _line(path: str) -> str:
    return f"- {path}"


def _rest_line(listed: int, total: int) -> str:
    """名前を載せなかった分を件数にまとめた行。"""
    rest = total - listed
    return f"- ほか {rest} 件" if listed else f"- {rest} 件（パスが長いため名前を省いた）"


def _rest_size(listed: int, total: int) -> int:
    """`listed` 件の名前の行に続く件数の行の字数。名前の行は後ろの改行まで数えるので、件数の行が無ければ最後の改行の 1 字を引く。"""
    if total > listed:
        return len(_rest_line(listed, total))
    return -1 if listed else 0


def worktree_usable(data: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> bool:
    """共有の worktree の設定 `data` を使えるか（バージョンが読めるバージョンで、ブランチ戦略へ移した旧いキーが残っていない）。

    `rows` は改名表の行の並び。`ndf_settings.load` はこれが偽なら理由を添えて止め、hook の guard `main-dir-write` は何も出さない。
    """
    if data.get("version") != WORKTREE_VERSION:
        return False
    olds = (r.get("old") for r in rows if isinstance(r, Mapping) and r.get("file") == "worktree" and values.concerns_section(r))
    return not any(isinstance(old, str) and json_pointer.has(data, old) for old in olds)
