"""古いエントリポイント（10.x と 11.2 までの NDF が置いたファイル）を探して片付ける（#5214）。

対象・マーカー・読む呼ぶ先・各バージョンが置いた中身の型は表 `entry-legacy` が持つ。消すのは、マーカーがあって中身が配った形と
同じものだけで、違うものは利用者が編集したものとして残す。ファイルの中身は判定のためにだけ読み、結果と例外には入れない。
"""

from __future__ import annotations

import itertools
import os
import re
import shlex
from pathlib import Path
from typing import Any, Mapping, NamedTuple

from ndf import identity
from ndf.contracts import facts
from ndf.domains.relay import account_registry, registry

TABLE = "entry-legacy"
# 表の `shipped` の中のパスと数の部分
SHELL_WORD = r"""(?:"[^"]*"|'[^']*'|[^\s"']+)"""
PLACEHOLDERS = {"{copy}": SHELL_WORD, "{shellrc}": SHELL_WORD, "{code}": r"\d+"}
UV_TOOL = "ndf-cli"


class Leftover(NamedTuple):
    """結果の `items` の 1 行。`action` は `placed`・`removed`・`kept`、`status` では `present`・`absent`・`leftover`。"""

    path: Path
    action: str
    reason: str


def _accounts(environ: Mapping[str, str]) -> list[Path] | None:
    """登録済みアカウントのディレクトリ。登録簿が読めなければ None。"""
    try:
        store = account_registry.store_dir(environ)
        return [account_registry.account_dir(store, name) for name in account_registry.names(store)]
    except OSError:  # noqa: NDF401 ファイル: 読めない登録簿はアカウントのディレクトリを見ない既定値で続け、片付けの結果で知らせる
        return None


def config_dirs(environ: Mapping[str, str]) -> list[Path]:
    """`relay.py` などを置いた設定ディレクトリ。実体のパスで重なりを除き、`~/.claude`・環境の指定・登録済みアカウントの順に並べる。"""
    home = Path.home() / ".claude"
    found: list[Path] = [home, identity.claude_config_root(environ), account_registry.shared_config_dir(environ)]
    accounts = _accounts(environ)
    if accounts is not None:
        found += accounts
    seen: set[Path] = set()
    out = []
    for path in found:
        real = path.resolve()
        if real not in seen:
            seen.add(real)
            out.append(path if path == home else real)
    return out


def _line_pattern(line: str) -> re.Pattern[str]:
    pattern = re.escape(line)
    for key, regex in PLACEHOLDERS.items():
        pattern = pattern.replace(re.escape(key), regex)
    return re.compile(pattern)


def shipped_lines(text: str, row_id: str) -> tuple[bool, int]:
    """中身が表の型のどれかと同じか（1 行ずつ全体が一致）と、いちばん近い型と違う行の数。型を持たない行は `(False, 0)`。"""
    row = facts.row(TABLE, row_id)
    diffs = []
    for template in row["shipped"] if "shipped" in row else []:
        patterns = [_line_pattern(line) for line in template.splitlines()]
        pairs = itertools.zip_longest(patterns, text.splitlines())
        diffs.append(sum(1 for want, got in pairs if want is None or got is None or not want.fullmatch(got)))
    best = min(diffs) if diffs else 0
    return bool(diffs) and best == 0, best


def _single_path(row: dict[str, Any], environ: Mapping[str, str]) -> Path:
    """保存先が 1 つの行（`bin`・`rc`）のパス。"""
    var, fallback = ("XDG_BIN_HOME", ".local/bin") if row["where"] == "bin" else ("DEVBASE_SHELLRC_DIR", ".shellrc.d")
    base = Path(environ[var]) if environ.get(var) else Path.home() / fallback
    return base / row["name"]


def _in_config(row: dict[str, Any], directory: Path) -> Path:
    return directory / identity.FINAL_NAME / row["name"]


def _exists(path: Path) -> bool:
    return path.is_symlink() or path.exists()


def _is_uv_link(path: Path) -> bool:
    """uv が置いた `ndf-cli` のツールの実行ファイルへのリンクか。古いエントリポイントではない。"""
    return path.is_symlink() and UV_TOOL in Path(os.readlink(path)).parts


def _legacy_file_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:  # noqa: NDF401 ファイル: 読めないファイルは消さずに残す側へ倒す
        return None


def _legacy_removable(path: Path, row: dict[str, Any]) -> tuple[bool, str]:
    """マーカーと配った形の確かめ。`(消してよいか, 理由)`。"""
    text = _legacy_file_text(path)
    if text is None:
        return False, "読めないので残す"
    if "marker" in row and row["marker"] not in text:
        return False, "NDF のマーカーが無いので残す"
    same, diff = shipped_lines(text, row["id"])
    if not same:
        return False, f"マーカーはあるが配った形と違う（{diff} 行）ので残す"
    return True, "マーカーがあり配った形と同じ"


def _called_relays(path: Path, relays: dict[Path, Path]) -> set[Path]:
    """スクリプトの本文が指す `relay.py` を持つ設定ディレクトリ。分からなければ全部（安全側）。"""
    text = _legacy_file_text(path)
    text = "" if text is None else text
    hit = {d for d, relay in relays.items() if {str(relay), shlex.quote(str(relay)), str(relay.resolve())} & _script_words(text)}
    return hit if hit else set(relays)


def _script_words(text: str) -> set[str]:
    """本文に現れるパスの候補（引用符を外した語と、引用符つきの語）。"""
    words = set(text.split())
    return words | {w.strip("\"'") for w in words}


class _Sweep:
    def __init__(self, environ: Mapping[str, str], mode: str, replaced: frozenset[Path]) -> None:
        self.environ = environ
        self.mode = mode
        self.replaced = {p.resolve() for p in replaced} | set(replaced)
        self.out: list[Leftover] = []
        self.rows = {r["id"]: r for r in facts.rows(TABLE)}
        self.running = bool(registry.legacy_running(environ))
        self.dirs = config_dirs(environ)
        # 設定ディレクトリ → その下の relay.py を残す理由
        self.relay_held: dict[Path, str] = {}

    def add(self, path: Path, action: str, reason: str) -> None:
        self.out.append(Leftover(path, action, reason))

    def hold(self, path: Path, why: str) -> None:
        if _exists(path):
            self.add(path, "kept", why)

    def remove(self, path: Path, reason: str) -> bool:
        """`apply` なら消す。消せたら（`plan` は消すと決めたら）`removed` の行を出して真。"""
        if self.mode == "apply":
            try:
                path.unlink()
            except OSError as exc:
                self.add(path, "kept", f"消せないので残す（{exc.strerror or type(exc).__name__}）")
                return False
        self.add(path, "removed", reason)
        return True

    def decide(self, path: Path, row: dict[str, Any]) -> bool:
        """消す（`plan` は消すと決める）なら真。残すなら行を出して偽。無いものは何も出さず偽。"""
        if not _exists(path):
            return False
        if row["era"] == 10 and self.running:
            self.add(path, "kept", "10.x のラッパーが動いているので残す")
            return False
        ok, reason = _legacy_removable(path, row)
        if not ok:
            self.add(path, "kept", reason)
            return False
        return self.remove(path, reason)

    def status(self) -> list[Leftover]:
        for row in self.rows.values():
            paths = [_in_config(row, d) for d in self.dirs] if row["where"] == "config" else [_single_path(row, self.environ)]
            for path in paths:
                if _exists(path) and not _is_uv_link(path):
                    self.add(path, "leftover", f"古いエントリポイント（{row['name']}）が残っている")
        return self.out

    def run(self) -> list[Leftover]:
        """シェルが読む順（上流から下流）にステップごとに。上流を残したら、その下流を残す側へ回す。"""
        loader = _single_path(self.rows["ndf-relay-sh"], self.environ)
        if not self.decide(loader, self.rows["ndf-relay-sh"]) and _exists(loader):
            self.relay_held = {d: f"{loader.name} を残すので、それが読む先も残す" for d in self.dirs}
        loader_held = dict(self.relay_held)
        relays = {d: _in_config(self.rows["relay-py"], d) for d in self.dirs}
        for rid in ("bin-ndf-relay", "bin-ndf"):
            self.bin_script(_single_path(self.rows[rid], self.environ), self.rows[rid], relays)
        for d in self.dirs:
            self.config_dir(d, loader_held.get(d), relays[d])
        return self.out

    def bin_script(self, path: Path, row: dict[str, Any], relays: dict[Path, Path]) -> None:
        if path.resolve() in self.replaced or path in self.replaced:
            if _exists(path):
                self.add(path, "removed", "uv の ndf で置き換える" if self.mode == "plan" else "uv の ndf で置き換えた")
        elif not _is_uv_link(path) and not self.decide(path, row) and _exists(path):
            for d in _called_relays(path, relays):
                self.relay_held.setdefault(d, f"{path.name} を残すので、それが呼ぶ先も残す")

    def config_dir(self, directory: Path, loader_why: str | None, relay: Path) -> None:
        shellrc = _in_config(self.rows["shellrc"], directory)
        if loader_why is not None:
            self.hold(shellrc, loader_why)
        elif not self.decide(shellrc, self.rows["shellrc"]) and _exists(shellrc):
            self.relay_held.setdefault(directory, "shellrc を残すので、それが呼ぶ先も残す")
        gone = False
        if directory in self.relay_held:
            self.hold(relay, self.relay_held[directory])
        else:
            gone = self.decide(relay, self.rows["relay-py"])
        for rid in ("relay-root", "relay-version"):
            path = _in_config(self.rows[rid], directory)
            if not _exists(path):
                continue
            if gone:
                self.remove(path, "隣の relay.py を消したので消す")
            else:
                why = self.relay_held[directory] if directory in self.relay_held else "隣に NDF が置いた relay.py が無いので残す"
                self.add(path, "kept", why)


def sweep(environ: Mapping[str, str], mode: str, replaced: frozenset[Path] = frozenset()) -> list[Leftover]:
    """表の対象を探して判定する。`mode` は `apply`（消す）・`plan`（同じ判定で、消さずに返す）・`status`（判定せず残りを並べる）。

    `replaced` は `uv tool install --force` が `ndf-cli` のリンクで置き換える（`plan`）か置き換えた（`apply`）対象のパス。
    上流を残したら、表の `with` をたどって、まだ消していない下流も残す。登録簿が読めなければ、アカウントのディレクトリを
    見ずに続け、見なかったことを `kept` の 1 行で知らせる。
    """
    work = _Sweep(environ, mode, replaced)
    out = work.status() if mode == "status" else work.run()
    if _accounts(environ) is None:
        out.append(Leftover(account_registry.store_dir(environ), "kept", "登録簿が読めないので、アカウントのディレクトリは見ていない"))
    return out
