"""`ndf run` の空きを作る手順のうち、オーナーのいない古いものの片付け（#5890）。

- 古いバージョンのプラグインのキャッシュ（`<CLAUDE_CONFIG_DIR>/plugins/cache/<マーケットプレイス>/ndf/<バージョン>`）と、`bin/ndf` が
  バージョンごとに作る venv（`<キャッシュのホーム>/ndf/venv/<バージョン>`。作業場所のものは `<バージョン>+src.<hash>`）を消す。残すのは今のバージョン・1 つ前・今より新しいものと、
  動いているプロセスの引数・実行ファイル・環境変数がその下を指すもの。名前がバージョンの形（`X.Y.Z…`）でないディレクトリは触らない
  （hook の lock の hash の venv は `hooks.env.prune` が持つ）
- `ndf-run-<リポジトリ>-<連番>` の tmux のサーバーのうち、記録（`detached-runs/<名前>.json`）が無いか Issue を持たないものを閉じる。`ndf supervisor --detach` のものは除く
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Optional

import psutil
from packaging.version import VERSION_PATTERN, Version

from ndf import identity
from ndf.core import places
from ndf.domains.hooks import env as hook_env
from ndf.domains.run import detach

# バージョンの名前のディレクトリ（`12.2.3`・`12.2.3.dev1` など）。数字だけの名前（hash）をバージョンと読まない
_HEAD_RE = re.compile(r"^\d+\.\d+\.\d+")
_FULL_RE = re.compile(r"^" + VERSION_PATTERN + r"$", re.VERBOSE | re.IGNORECASE)


def _dir_version(name: str) -> Optional[Version]:
    return Version(name) if _HEAD_RE.match(name) and _FULL_RE.match(name) else None


def process_texts() -> list[str]:
    """動いているプロセスの引数・実行ファイル・環境変数の値。読めないプロセスは飛ばす。"""
    texts: list[str] = []
    for proc in psutil.process_iter():
        for read in (proc.cmdline, lambda p=proc: [p.exe()], lambda p=proc: list(p.environ().values())):
            texts += [t for t in _read_proc(read) if t]
    return texts


def _read_proc(read: Callable[[], list[str]]) -> list[str]:
    try:
        return read()
    except (psutil.Error, OSError):  # 終わった・権限の無いプロセスは読まない
        return []


def _in_use(path: Path, texts: Sequence[str]) -> bool:
    heads = {str(path), str(path.resolve())}
    return any(h + os.sep in t or t.endswith(h) for t in texts for h in heads)


def old_versions(base: Path, current: str, texts: Sequence[str]) -> list[Path]:
    """`base` の下のバージョンのディレクトリのうち消すもの（今のもの・1 つ前・新しいもの・使っているものを除く）。"""
    now = _dir_version(current)
    if now is None or not base.is_dir():
        return []
    found = sorted((v, d) for d in base.iterdir() if d.is_dir() and (v := _dir_version(d.name)) is not None)
    older = [(v, d) for v, d in found if v < now]
    if not older:
        return []
    # 1 つ前は、作業場所の venv（`<バージョン>+src.<hash>`。#7647）を同じバージョンに数えて選ぶ
    previous = older[-1][0].public
    return [d for v, d in older if v.public != previous and not _in_use(d, texts)]


def remove_old_versions(bases: Iterable[Path], current: str, texts: Sequence[str]) -> list[str]:
    """`bases` のそれぞれから古いバージョンを消す。返すのは消せなかった文。"""
    notes = []
    for base in bases:
        for path in old_versions(base, current, texts):
            try:
                shutil.rmtree(path)
            except OSError as exc:
                notes.append(f"古いバージョンを消せない: {path}: {exc}")
    return notes


def version_bases(environ: Mapping[str, str]) -> list[Path]:
    """バージョンごとに分かれた保存先: プラグインのキャッシュ（キャッシュから入れたときだけ）と `bin/ndf` の venv。"""
    ident = identity.load()
    bases = []
    if ident.root.name == identity.version_of(ident.root) and ident.root.parent.name == ident.name:
        bases.append(ident.root.parent)
    bases.append(hook_env.Ident.of(ident.root, environ).venv_root)
    return bases


def clean_old_versions(environ: Mapping[str, str] = os.environ, texts: Optional[Callable[[], list[str]]] = None) -> list[str]:
    """今より古いバージョンのキャッシュと venv を、使われていないものだけ消す。返すのは消せなかった文。"""
    current = identity.version_of(identity.load().root)
    if current is None:
        return ["今のバージョンを読めないので古いバージョンを消さない"]
    return remove_old_versions(version_bases(environ), current, (texts or process_texts)())


def _socket_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("TMUX_TMPDIR") or "/tmp") / f"tmux-{os.getuid()}"


def close_idle_servers(main: Path, folder: Path, environ: Mapping[str, str] = os.environ) -> list[str]:
    """このリポジトリの `ndf-run-*` の tmux のサーバーのうち、記録上どの Issue も流していないものを閉じる。返すのは閉じられなかった文。

    名前は `<前置き><連番>` に限る（リポジトリ `foo` の前置きで `ndf-run-foo-bar-1` を閉じない）。`ndf supervisor --detach` のサーバーは
    queue の記録の保存先にマーカーがあるので閉じない（#6236）。"""
    sockets = _socket_dir(environ)
    if not sockets.is_dir():
        return []
    head = detach.server_prefix(main)
    queue = places.resolve("ndf-queue", main) / detach.FOLDER
    notes = []
    for sock in sorted(sockets.iterdir()):
        name = sock.name
        if not (name.startswith(head) and name[len(head) :].isdigit()):
            continue
        if detach.listed_issues(folder, name) or (queue / f"{name}.json").exists():
            continue
        tmux = detach.server(environ, name)
        if tmux.has(name) and not tmux.kill(name).ok:
            notes.append(f"tmux のサーバー {name} を閉じられない")
    return notes
