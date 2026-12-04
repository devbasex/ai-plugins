"""古いエントリポイント（10.x と 11.2 までの NDF が置いたファイル）を探して片付ける（#5214）。

対象・マーカー・読む呼ぶ先（`with`）・各バージョンが置いた中身の型は表 `entry-legacy` が持つ。消すのは、リンクでない通常のファイルで、
マーカーがあって中身が配った形と同じものだけで、違うものは利用者が編集したものとして残す。マーカーを持たない行（`relay.root`・
`relay.version`）は、それを `with` に持つ行（`relay.py`）と同じ所にあるときだけ一緒に判定し、先に消す（消せなければ `relay.py` を残し、
次の片付けで `relay.py` のマーカーから確かめ直せるようにする）。ファイルの中身は判定のためにだけ読み、結果と例外には入れない。
"""

from __future__ import annotations

import itertools
import os
import re
import shlex
import tomllib
from pathlib import Path
from typing import Any, Mapping, NamedTuple

from ndf import identity
from ndf.contracts import facts
from ndf.domains.relay import account_registry, registry

TABLE = "entry-legacy"
# 表の `shipped` の中のパスと数の部分。パスはシェルの 1 語で、引用した部分をつないだ語（`shlex.quote` の `'a'"'"'b'`）も含む。
# 引用の外は 1 文字ずつ数え、語の切れ目が 1 通りに決まるようにする（引用の外を `+` で束ねると、合わない行で分け方を試し直し続ける）
SHELL_WORD = r"""(?:"[^"]*"|'[^']*'|[^\s"'])+"""
# `relay.root` の 1 行（旧い `ndf relay install` を打ったプラグインのルートの絶対パス。Claude Code のキャッシュの下とは限らない
# `--plugin-dir` の導入も含む）と、`relay.version` の 1 行（そのプラグインの `plugin.json` のバージョン）。形だけでは NDF が書いた
# ものと決めず、2 つが組で合うか（`_pair_reason`）も確かめる
PLUGIN_ROOT = r"/[^\n]*"
SEMVER = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?"
PLACEHOLDERS = {"{copy}": SHELL_WORD, "{shellrc}": SHELL_WORD, "{code}": r"\d+", "{root}": PLUGIN_ROOT, "{semver}": SEMVER}
UV_TOOL = "ndf-cli"
# uv のツールの環境の導入記録（`[tool] entrypoints` の各 `install-path` が uv の置いた実行ファイルのパス）
UV_RECEIPT = "uv-receipt.toml"
# スクリプトへの引数を表す語。呼ぶ先を表さない
ARGS_WORDS = frozenset({"$@", "$*"})
# 実行の時に展開されて値が決まる語に含まれる文字。本文だけでは呼ぶ先が分からない
EXPANDS = re.compile(r"[$`*?]|^~")
# 旧い NDF が組で書く 2 つの行（`relay.root` が指すプラグインのバージョンを `relay.version` に書く）
ROOT_ROW, VERSION_ROW = "relay-root", "relay-version"
NOT_REGULAR = "NDF が置いた通常のファイルではない（リンクなど）ので残す"


class Leftover(NamedTuple):
    """結果の `items` の 1 行。`action` は `placed`・`removed`・`kept`、`status` では `present`・`absent`・`leftover`。"""

    path: Path
    action: str
    reason: str


def _registry(environ: Mapping[str, str]) -> tuple[Path, list[Path] | None]:
    """登録簿の保存先と、登録済みアカウントのディレクトリ。登録簿が読めなければディレクトリは None。"""
    store = account_registry.store_dir(environ)
    try:
        return store, [account_registry.account_dir(store, name) for name in account_registry.names(store)]
    except OSError:  # 読めない登録簿はアカウントのディレクトリを見ない既定値で続け、片付けの結果で知らせる
        return store, None


def _dirs(environ: Mapping[str, str], accounts: list[Path] | None) -> list[Path]:
    home = Path.home() / ".claude"
    found: list[Path] = [home, identity.claude_config_root(environ), account_registry.shared_config_dir(environ)]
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


def config_dirs(environ: Mapping[str, str]) -> list[Path]:
    """`relay.py` などを置いた設定ディレクトリ。実体のパスで重なりを除き、`~/.claude`・環境の指定・登録済みアカウントの順に並べる。"""
    return _dirs(environ, _registry(environ)[1])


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


def _reads(row: dict[str, Any]) -> list[str]:
    """行が読む・呼ぶ先の行の id（列 `with` は任意で、無ければ空）。"""
    return row["with"] if "with" in row else []


def _upstream_first(rows: Mapping[str, dict[str, Any]]) -> list[str]:
    """表の行の id を、読む・呼ぶ側（上流）が `with` の先より前になる順に並べる。並べ方が決まらない所は表の順。"""
    pending = dict.fromkeys(rows)
    out: list[str] = []
    while pending:
        ready = [rid for rid in pending if not any(rid in _reads(rows[other]) for other in pending)]
        if not ready:
            raise facts.FactsError(f"事実の表 {TABLE} の with が循環している（{', '.join(pending)}）")
        out.append(ready[0])
        del pending[ready[0]]
    return out


def _downstream(rows: Mapping[str, dict[str, Any]], rid: str) -> list[str]:
    """`with` をたどって届く行の id（`rid` 自身を除く）。"""
    seen: list[str] = []
    stack = list(_reads(rows[rid]))
    while stack:
        down = stack.pop()
        if down not in seen:
            seen.append(down)
            stack += _reads(rows[down])
    return seen


def _single_path(row: dict[str, Any], environ: Mapping[str, str]) -> Path:
    """保存先が 1 つの行（`bin`・`rc`）のパス。"""
    var, fallback = ("XDG_BIN_HOME", ".local/bin") if row["where"] == "bin" else ("DEVBASE_SHELLRC_DIR", ".shellrc.d")
    base = Path(environ[var]) if environ.get(var) else Path.home() / fallback
    return base / row["name"]


def _in_config(row: dict[str, Any], directory: Path) -> Path:
    return directory / identity.FINAL_NAME / row["name"]


def _exists(path: Path) -> bool:
    return path.is_symlink() or path.exists()


def _regular(path: Path) -> bool:
    """NDF が置く形（リンクでない通常のファイル）か。NDF は保存先へ通常のファイルを書くだけで、リンクを置かない。"""
    return not path.is_symlink() and path.is_file()


def _is_uv_link(path: Path) -> bool:
    """uv が置いた `ndf-cli` のツールの実行ファイルへのリンクか。古いエントリポイントではない。

    リンク先が `<ツールの保存先>/ndf-cli/bin/<名前>` の形で、そのツールの環境の導入記録の `[tool] entrypoints` に、`install-path` が
    リンク自体のパスで `name` がリンク先の名前の項目があるときだけ真。名前が `ndf-cli` のディレクトリを指すだけのリンクと、導入の後に
    同じ環境の別の実行ファイルへ張り替えたリンクは、利用者が置いたものとして残す側へ回す。
    """
    if not path.is_symlink():
        return False
    target = Path(os.path.join(path.parent, os.readlink(path)))
    env = target.parent.parent
    if target.parent.name != "bin" or env.name != UV_TOOL:
        return False
    try:
        receipt = tomllib.loads((env / UV_RECEIPT).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):  # noqa: NDF401 ファイル: 記録が読めないリンクは uv のものと見なさず残す側へ倒す
        return False
    tool = receipt.get("tool")
    points = tool.get("entrypoints") if isinstance(tool, dict) else None
    if not isinstance(points, list):
        return False
    here = os.path.realpath(path.parent)
    for point in points:
        if not isinstance(point, dict) or point.get("name") != target.name:
            continue
        placed = point.get("install-path")
        if isinstance(placed, str) and Path(placed).name == path.name and os.path.realpath(Path(placed).parent) == here:
            return True
    return False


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
    marked = "marker" in row
    if marked and row["marker"] not in text:
        return False, "NDF のマーカーが無いので残す"
    same, diff = shipped_lines(text, row["id"])
    if not same:
        return False, f"{'マーカーはあるが' if marked else ''}配った形と違う（{diff} 行）ので残す"
    return True, "マーカーがあり配った形と同じ" if marked else "配った形と同じ"


def _script_words(text: str) -> set[str] | None:
    """シェルの本文のコメントを除いた語（引用を外した形）。コメントは行末まで読み飛ばす（末尾のバックスラッシュも含む）。
    シェルの語として読めないか、改行を含む語（行の継続・引用の中の改行。継続をつなぐかは引用の種類で変わり、ここでは
    シェルと同じに解けない）があれば None。"""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        words = set(lexer)
    except ValueError:  # noqa: NDF401 ファイル: 引用の閉じない本文は呼ぶ先が分からないとして安全側へ倒す
        return None
    return None if any("\n" in w for w in words) else words


def _pair_reason(root: Path, version: Path) -> str | None:
    """`relay.root`・`relay.version` が旧い NDF の書いた組と確かめられなければ、残す理由。確かめられれば None。

    旧い NDF は、`relay.root` にプラグインのルートを、`relay.version` にそのプラグインの `plugin.json` のバージョンを、いつも
    組で書く。どちらかが無い・ルートが NDF のプラグインでない・バージョンが合わない組は、利用者が向け直したか書き換えたものと
    区別できないので残す。`relay.root` を消した後に `relay.version` を消せなかった前回の片付けの続き（`relay.root` が無い）は、
    前回に組を確かめているので、残った `relay.version` の形だけで続ける。
    """
    if not _exists(root):
        return None
    root_text, version_text = _legacy_file_text(root), _legacy_file_text(version) if _exists(version) else None
    if root_text is None or version_text is None:
        return f"{version.name} が無く、{root.name} が NDF の書いた組か確かめられないので残す"
    plugin = Path(root_text.strip())
    try:
        manifest = identity.read_manifest(plugin)
    except (OSError, ValueError):  # 指す先のプラグインが読めない組は確かめられないので残す側へ倒す
        manifest = None
    if not isinstance(manifest, dict) or manifest.get("name") != identity.FINAL_NAME or manifest.get("version") != version_text.strip():
        return f"{root.name} の指すプラグインのバージョンが {version.name} と合わない（NDF が組で書いた形と違う）ので残す"
    return None


def _called_dirs(path: Path, targets: Mapping[Path, Path]) -> set[Path]:
    """スクリプトの実行する行（コメントを除く）が指す先（`targets` の値）を持つ設定ディレクトリ。

    本文が読めない・展開で値が決まる語（`$HOME` など）がある・指す先と同じ名前の相対パス（作業ディレクトリで指す先が変わる）が
    ある・指す先が 1 つも分からないときは、呼ぶ先をすべて決められないので全部（安全側）。
    """
    text = _legacy_file_text(path)
    words = None if text is None else _script_words(text)
    names = {target.name for target in targets.values()}
    if words is None or any(EXPANDS.search(w) or (Path(w).name in names and not w.startswith("/")) for w in words - ARGS_WORDS):
        return set(targets)
    named = words | {os.path.realpath(w) for w in words if w.startswith("/")}
    hit = {d for d, target in targets.items() if {str(target), os.path.realpath(target)} & named}
    return hit if hit else set(targets)


class _Sweep:
    def __init__(self, environ: Mapping[str, str], mode: str, replaced: frozenset[Path]) -> None:
        self.environ = environ
        self.mode = mode
        self.replaced = {p.resolve() for p in replaced} | set(replaced)
        self.out: list[Leftover] = []
        self.rows = {r["id"]: r for r in facts.rows(TABLE)}
        self.store, self.accounts = _registry(environ)
        self.dirs = _dirs(environ, self.accounts)
        # (設定ディレクトリ, 行の id) → 上流を残したので残す理由
        self.held: dict[tuple[Path | None, str], str] = {}
        self._running: bool | None = None

    def running(self) -> bool:
        """10.x のラッパーが動いているか。消すと決めかけた 10.x の行があるときだけ、1 回だけ調べる。"""
        if self._running is None:
            self._running = bool(registry.legacy_running(self.environ))
        return self._running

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

    def judge(self, path: Path, row: dict[str, Any]) -> tuple[bool, str]:
        if not _regular(path):
            return False, NOT_REGULAR
        ok, reason = _legacy_removable(path, row)
        if ok and row["era"] == 10 and self.running():
            return False, "10.x のラッパーが動いているので残す"
        return ok, reason

    def places(self, row: dict[str, Any]) -> list[tuple[Path | None, Path]]:
        if row["where"] == "config":
            return [(d, _in_config(row, d)) for d in self.dirs]
        return [(None, _single_path(row, self.environ))]

    def status(self) -> list[Leftover]:
        for row in self.rows.values():
            for _, path in self.places(row):
                if _exists(path) and not _is_uv_link(path):
                    self.add(path, "leftover", f"古いエントリポイント（{row['name']}）が残っている")
        return self.out

    def run(self) -> list[Leftover]:
        """シェルが読む順（上流から下流）に行ごとに。上流を残したら、表の `with` をたどって下流を残す側へ回す。"""
        self.hold_link_targets()
        for rid in _upstream_first(self.rows):
            row = self.rows[rid]
            if "marker" not in row:
                continue  # それを `with` に持つ行と一緒に判定する
            for directory, path in self.places(row):
                self.step(row, directory, path)
        return self.out

    def hold_link_targets(self) -> None:
        """表の対象の位置にあるリンク（利用者が置いたもので、残す）が、別の位置の対象の実体を指すなら、その実体も残す。
        残した実体の行は、ほかの残した行と同じく `with` をたどって読む・呼ぶ先も残す。uv のリンクは指す先が対象でないので数えない。"""
        found: dict[str, tuple[Path | None, str]] = {}
        links: list[Path] = []
        for rid, row in self.rows.items():
            for directory, path in self.places(row):
                if path.is_symlink():
                    links.append(path)
                elif path.exists():
                    found[os.path.realpath(path)] = (directory, rid)
        for link in links:
            hit = found.get(os.path.realpath(link))
            if hit is not None:
                self.held.setdefault(hit, f"{link} のリンクが指すので残す")

    def step(self, row: dict[str, Any], directory: Path | None, path: Path) -> None:
        near = (
            []
            if directory is None
            else [(self.rows[c], _in_config(self.rows[c], directory)) for c in _reads(row) if "marker" not in self.rows[c]]
        )
        if self.not_legacy(row, path, [item for _, item in near]):
            return
        held = self.held.get((directory, row["id"]))
        if held is not None:
            self.add(path, "kept", held)
            for _, item in near:
                self.hold(item, held)
        else:
            ok, reason = self.judge(path, row)
            if ok and self.remove_with(path, reason, directory, near):
                return
            if not ok:
                self.add(path, "kept", reason)
                for _, item in near:
                    self.hold(item, f"隣の {row['name']} を残すので残す")
        self.keep_downstream(row, directory, path)

    def not_legacy(self, row: dict[str, Any], path: Path, near: list[Path]) -> bool:
        """判定の要らない位置（無い・uv が置き換える・uv のリンク）なら、要る行だけを出して真。"""
        if row["where"] == "bin" and (path in self.replaced or path.resolve() in self.replaced):
            if _exists(path):
                self.add(path, "removed", "uv の ndf で置き換える" if self.mode == "plan" else "uv の ndf で置き換えた")
            return True
        if not _exists(path):
            for item in near:
                self.hold(item, f"隣に NDF が置いた {row['name']} が無いので残す")
            return True
        return row["where"] == "bin" and _is_uv_link(path)

    def remove_with(self, path: Path, reason: str, directory: Path | None, near: list[tuple[dict[str, Any], Path]]) -> bool:
        """マーカーを持たない隣のファイル（`path` が読む）を先に確かめる。どれかが NDF の置いた形でない（リンク・利用者の書き換え・
        残すと決めた）なら、`path` と隣のファイルをすべて残す。どれも NDF の置いた形なら隣を `with` の順に先に消し、全部消せたときだけ `path` を
        消す。消せなかったらそこで止め、残りと `path` を残して、次の片付けでマーカーと組から確かめ直せるようにする。"""
        present = [(row, item) for row, item in near if _exists(item)]
        foreign = self.first_foreign(directory, present) or self.unpaired(directory, near)
        if foreign is not None:
            item, why = foreign
            self.add(item, "kept", why)
            self.add(path, "kept", f"隣の {item.name} が NDF の置いた形でないので、それを読む {path.name} も残す")
            for other in [other for _, other in present if other != item]:
                self.add(other, "kept", f"隣の {item.name} を残すので残す")
            return False
        for index, (_, item) in enumerate(present):
            if not self.remove(item, f"隣の {path.name} を NDF が置いたと確かめ、自身も配った形と同じなので消す"):
                # 残りも消さない。組が欠けると次の片付けで確かめ直せなくなるため（`_pair_reason`）
                for _, rest in present[index + 1 :]:
                    self.add(rest, "kept", f"隣の {item.name} を消せなかったので、次の片付けで確かめ直せるように残す")
                self.add(path, "kept", "隣のファイルを消せなかったので、次の片付けで確かめ直せるように残す")
                return False
        return self.remove(path, reason)

    def first_foreign(self, directory: Path | None, present: list[tuple[dict[str, Any], Path]]) -> tuple[Path, str] | None:
        """隣のファイルのうち、最初に見つかった NDF の置いた形でないもの（残すと決めたものを含む）と理由。無ければ None。"""
        for row, item in present:
            held = self.held.get((directory, row["id"]))
            ok, why = (False, held) if held is not None else self.judge(item, row)
            if not ok:
                return item, why
        return None

    def unpaired(self, directory: Path | None, near: list[tuple[dict[str, Any], Path]]) -> tuple[Path, str] | None:
        """隣に `relay.root`・`relay.version` の組を持つ行なら、組の確かめ（`_pair_reason`）に通らない `relay.root` と理由。"""
        paths = {row["id"]: item for row, item in near}
        if directory is None or ROOT_ROW not in paths or VERSION_ROW not in paths:
            return None
        why = _pair_reason(paths[ROOT_ROW], paths[VERSION_ROW])
        return None if why is None else (paths[ROOT_ROW], why)

    def keep_downstream(self, row: dict[str, Any], directory: Path | None, path: Path) -> None:
        """残した `row` が読む・呼ぶ先（表の `with` をたどった行）を残す。設定ディレクトリの行は同じ所、`bin` の行は本文が指す所、
        ほか（`rc`）はすべての設定ディレクトリ。"""
        down = _downstream(self.rows, row["id"])
        if directory is not None:
            dirs: set[Path] = {directory}
        elif row["where"] == "bin":
            dirs = set()
            for rid in _reads(row):
                dirs |= _called_dirs(path, {d: _in_config(self.rows[rid], d) for d in self.dirs})
        else:
            dirs = set(self.dirs)
        why = f"{path.name} を残すので、それが読む・呼ぶ先も残す"
        for d in dirs:
            for rid in down:
                self.held.setdefault((d, rid), why)


def sweep(environ: Mapping[str, str], mode: str, replaced: frozenset[Path] = frozenset()) -> list[Leftover]:
    """表の対象を探して判定する。`mode` は `apply`（消す）・`plan`（同じ判定で、消さずに返す）・`status`（判定せず残りを並べる）。

    `replaced` は `uv tool install --force` が `ndf-cli` のリンクで置き換える（`plan`）か置き換えた（`apply`）対象のパス。
    上流を残したら、表の `with` をたどって、まだ消していない下流も残す。登録簿が読めなければ、アカウントのディレクトリを
    見ずに続け、見なかったことを `kept` の 1 行で知らせる。
    """
    work = _Sweep(environ, mode, replaced)
    out = work.status() if mode == "status" else work.run()
    if work.accounts is None:
        out.append(Leftover(work.store, "kept", "登録簿が読めないので、アカウントのディレクトリは見ていない"))
    return out
