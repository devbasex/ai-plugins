"""古いエントリポイント（10.x と 11.2 までの NDF が置いたファイル）を探して片付ける（#5214）。

対象・マーカー・読む呼ぶ先（`with`）・各バージョンが置いた中身の型は表 `entry-legacy` が持つ。消すのは、リンクでない通常のファイルで、
マーカーがあって中身が配った形と同じものだけで、違うものは利用者が編集したものとして残す。マーカーを持たない行（プラグインの根と
バージョンを 1 行で書いたもの）は、旧い NDF が書いたと裏づける記録が無く、利用者が向け直したものと区別できないので、消さずに `kept` で並べる。
ファイルの名前は表から読み、ここに書かない（規則 legacy-entry が表の外の古い名前を落とす）。
ファイルの中身は、リンクをたどらずに開いた通常のファイルだけを判定のために読み、結果と例外には入れない。消す直前に、判定した実体が
同じパスにまだあるかを確かめる。
"""

from __future__ import annotations

import itertools
import os
import re
import shlex
import stat
import tomllib
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple

from ndf import identity
from ndf.values import DQUOTE_ESCAPABLE
from ndf.contracts import facts
from ndf.domains.relay import account_registry, registry

TABLE = "entry-legacy"
# 表の `shipped` の中のパスの部分を、各版の生成処理が書いた引用の形だけで受ける。引用の外に続く語（`;true` など）は受けない。
# 受けたパスは、さらに旧版が書けた呼び先（`<設定ディレクトリ>/ndf/<名前>`）かを確かめる（`Known`）。どちらのバージョンも
# `CLAUDE_CONFIG_DIR` が相対パスならそのまま書いたので、相対パスも形としては受ける。
# 10.x の `sh_quote` は `$HOME` の下を `"$HOME/…"`、ほかを `"<パス>"` と書いた（中を引用し直さない）
QUOTED_10 = r'"(?:\$HOME/)?[^"$`\\\n]+"'
# 11.x の `shlex.quote` は、引用の要らない文字だけのパスをそのまま書き、ほかを `'…'` で囲んだ（中の `'` は `'"'"'`）
QUOTED_11 = r"""(?:[A-Za-z0-9_@%+=:,./-]+|'[^'\n]*(?:'"'"'[^'\n]*)*')"""
NUMBER_SLOTS = {"{code}": r"\d+"}
UV_TOOL = "ndf-cli"
# uv のツールの環境の導入記録（`[tool] entrypoints` の各 `install-path` が uv の置いた実行ファイルのパス）
UV_RECEIPT = "uv-receipt.toml"
# スクリプトへの引数を表す語。呼ぶ先を表さない
ARGS_WORDS = frozenset({"$@", "$*"})
# 実行の時に展開されて値が決まる語に含まれる文字。本文だけでは呼ぶ先が分からない
EXPANDS = re.compile(r"[$`*?]|^~")
# シェルで語を区切る文字（空白と制御演算子・リダイレクトの文字）
BLANKS = frozenset(" \t\n")
OPERATORS = frozenset(";&|()<>")
# 引用の外でエスケープか引用を始める文字
QUOTING = frozenset("\\'\"")
NO_RECORD = (
    "旧い NDF が書いたと裏づける記録が無く、利用者が向け直したものと区別できないので消さない。"
    "隣に旧い {copy} が無くても、同じ設定ディレクトリを使うほかのコンテナの旧い NDF が使っていないことを確かめてから削除する"
)
# 残した上流（同じディレクトリの中継の複製か、このファイルを指すリンク）が使うときの理由の後ろに添える
STILL_USED = "隣に旧い {copy} が残るので、{records} と {copy} の両方を残す。手でも削除しない"
# 隣に中継の複製が無いが、残したリンクや上流がこのファイルを指すときの理由の後ろに添える
REFERRED = "参照元が残る間は、ほかのコンテナで使われていなくても手で削除しない"
NOT_REGULAR = "NDF が置いた通常のファイルではない（リンクなど）ので残す"
CHANGED = "判定の後に中身が変わったので残す"


def _copy_row() -> str:
    """中継の複製の行の id（型の変数 `{copy}` にパスが入る行）。"""
    return _path_slots()["{copy}"]


def _record_rows() -> list[str]:
    """プラグインの根・バージョンを 1 行で書いた行の id（マーカーを持たない行）。"""
    return [r["id"] for r in facts.rows(TABLE) if "marker" not in r]


def copy_name() -> str:
    """中継の複製のファイルの名前（表の値）。"""
    return facts.value(TABLE, _copy_row(), "name")


def _named(text: str) -> str:
    """文の `{copy}`・`{records}` を表のファイルの名前で埋める。"""
    names = facts.column(TABLE, "name")
    return text.format(copy=copy_name(), records="・".join(names[r] for r in _record_rows()))


def _path_slots() -> dict[str, str]:
    """型の変数（`{copy}` など）→ その変数にパスが入る行の id（表の列 `slot`）。"""
    return {slot: rid for rid, slot in facts.column(TABLE, "slot").items()}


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
    """中継の複製などを置いた設定ディレクトリ。実体のパスで重なりを除き、`~/.claude`・環境の指定・登録済みアカウントの順に並べる。"""
    return _dirs(environ, _registry(environ)[1])


# (変数, 引用を解いたパス, バージョンの系) が、そのバージョンの生成処理が書けた呼び先かを返す関数
Known = Callable[[str, str, int], bool]


def known_paths(environ: Mapping[str, str], dirs: list[Path]) -> Known:
    """旧版が書けた呼び先かの判定。旧版は設定ディレクトリ（`CLAUDE_CONFIG_DIR` の値をそのまま、無ければ `~/.claude`）に
    `ndf/<名前>` を付けた文字列を書いた（10.x は `os.path.join`、11.x は `pathlib` で組んだ）。引用を解いたパスが、既知の設定
    ディレクトリの綴り（環境の値のまま・登録簿の書き方のまま・それぞれを解決した実体のパス）から、比べる型のバージョンの組み方で作った
    文字列のどれかと、そのまま同じときだけ認める。`..` を畳んだり、呼び先のリンクを解いたりして比べないので、利用者が別名の
    リンクや `alias/../` の形へ向け直したものは認めない。相対パスの `CLAUDE_CONFIG_DIR` で書いたものも、その綴りのまま認める。"""
    rows = {r["id"]: r for r in facts.rows(TABLE)}
    raw = environ.get("CLAUDE_CONFIG_DIR")
    bases = {
        os.path.join(os.path.expanduser("~"), ".claude"),
        str(Path.home() / ".claude"),
        str(identity.claude_config_root(environ)),
        str(account_registry.shared_config_dir(environ)),
        *([raw] if raw else []),
        *(str(d) for d in dirs),
    }
    bases |= {os.path.realpath(base) for base in bases}
    # 10.x は `os.path.join`、11.x は `pathlib` で組んだので、バージョンごとに綴りを分ける（`./cfg` と `cfg` のような違いを混ぜない）
    spell = {
        10: lambda base, name: os.path.join(base, identity.FINAL_NAME, name),
        11: lambda base, name: str(Path(base) / identity.FINAL_NAME / name),
    }
    paths = {
        (key, era): {make(base, rows[rid]["name"]) for base in bases} for key, rid in _path_slots().items() for era, make in spell.items()
    }

    def known(key: str, path: str, era: int) -> bool:
        return path in paths[(key, era)]

    return known


def _unquote(value: str, era: int) -> str:
    """型の変数に入った引用済みのパスを、旧版が引用する前のパスに戻す。"""
    if era == 10:
        inner = value[1:-1]
        return os.path.expanduser("~") + inner[len("$HOME") :] if inner.startswith("$HOME/") else inner
    return shlex.split(value)[0]


def _line_pattern(line: str, era: int) -> tuple[re.Pattern[str], list[str]]:
    """型の 1 行の正規表現と、その中の変数の並び（各変数を 1 つの捕捉の組にする）。パスは `era` のバージョンが書いた引用の形だけを受ける。"""
    slots = {key: QUOTED_10 if era == 10 else QUOTED_11 for key in _path_slots()} | NUMBER_SLOTS
    split = re.split("(" + "|".join(re.escape(key) for key in slots) + ")", line)
    keys = split[1::2]
    pattern = "".join(f"({slots[part]})" if i % 2 else re.escape(part) for i, part in enumerate(split))
    return re.compile(pattern), keys


def _differs(template: str, era: int, lines: list[str], known: Known) -> int:
    """型と違う行の数。同じ変数が別の行や同じ行で違う値（違うパス）になった行と、パスが旧版の書けた呼び先でない行も数える。"""
    seen: dict[str, str] = {}
    slots = _path_slots()
    count = 0
    for want, got in itertools.zip_longest([_line_pattern(line, era) for line in template.splitlines()], lines):
        found = None if want is None or got is None else want[0].fullmatch(got)
        if found is None:
            count += 1
            continue
        same = True
        for key, value in zip(want[1], found.groups()):
            same = seen.setdefault(key, value) == value and same
            same = same and (key not in slots or known(key, _unquote(value, era), era))
        count += 0 if same else 1
    return count


def shipped_lines(text: str, row_id: str, known: Known) -> tuple[bool, int]:
    """中身が表の型のどれかと同じか（1 行ずつ全体が一致し、同じ変数はどこでも同じ値で、パスは `known` が認める呼び先）と、
    いちばん近い型と違う行の数。型を持たない行は `(False, 0)`。"""
    row = facts.row(TABLE, row_id)
    templates = row["shipped"] if "shipped" in row else []
    diffs = [_differs(template, row["era"], text.splitlines(), known) for template in templates]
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


class _Read(NamedTuple):
    """通常のファイルとして読んだ中身と、読んだ実体の識別情報（デバイス・inode・大きさ・更新と変更の時刻・リンクの数）。"""

    data: bytes
    ident: tuple[int, ...]


def _inode_state(st: os.stat_result) -> tuple[int, ...]:
    """実体の識別情報。最後の要素はハードリンクの数。"""
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink)


NOFOLLOW = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)


def _read_nofollow(path: Path | str, dir_fd: int | None = None) -> _Read | None:
    """リンクをたどらずに開き、通常のファイルのときだけ読む。リンク・特殊なファイル・読めないファイルは None（開いた先を読まない）。
    `dir_fd` を渡すと、`path` はそのディレクトリの中の名前。"""
    try:
        fd = os.open(path, NOFOLLOW | getattr(os, "O_NONBLOCK", 0), dir_fd=dir_fd)
    except OSError:  # noqa: NDF401 ファイル: 開けない（リンクを含む）ものは読まずに残す側へ倒す
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        with os.fdopen(os.dup(fd), "rb") as handle:
            return _Read(handle.read(), _inode_state(st))
    except OSError:  # noqa: NDF401 ファイル: 読めないファイルは消さずに残す側へ倒す
        return None
    finally:
        os.close(fd)


class Entrypoints(NamedTuple):
    """導入記録の `[tool] entrypoints` の (name, install-path) の並びと、記録を読んだ `ndf-cli` のディレクトリの実体
    （デバイス番号と inode 番号）。リンクと突き合わせるときにディレクトリが置き換わっていれば、この記録は使わない。"""

    items: tuple[tuple[str, str], ...]
    env: tuple[int, int]


def uv_entrypoints(tool_dir: Path | None) -> Entrypoints | None:
    """`<tool_dir>/ndf-cli/uv-receipt.toml` の `[tool] entrypoints` の (name, install-path)。読めない・形が違うときと、
    `name` か `install-path` が文字列でない項目が 1 件でもあるとき（壊れた記録）は None。項目が 0 件の記録は空の並びを返す。
    1 回の判定（予告・起動直前・片付け）ごとに 1 回だけ読み、リンクの突き合わせ（`is_uv_link`）に渡す。"""
    got = None if tool_dir is None else _read_receipt(Path(tool_dir))
    if got is None:
        return None
    read, env = got
    try:
        receipt = tomllib.loads(read.data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):  # noqa: NDF401 ファイル: 記録が読めなければ uv のリンクと見なさず残す側へ倒す
        return None
    tool = receipt.get("tool")
    points = tool.get("entrypoints") if isinstance(tool, dict) else None
    if not isinstance(points, list):
        return None
    if not all(isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("install-path"), str) for p in points):
        return None
    return Entrypoints(tuple((point["name"], point["install-path"]) for point in points), env)


def is_uv_link(path: Path, tool_dir: Path | None, entries: Entrypoints | None) -> bool:
    """uv が置いた `ndf-cli` のツールの実行ファイルへのリンクか。古いエントリポイントではない。

    リンク先が、呼び出し元が確かめた uv のツールの保存先 `tool_dir` の `ndf-cli/bin/<名前>` で、その環境の導入記録の項目
    （`entries`。`uv_entrypoints` で読んだもの）に、`install-path` がリンク自体のパスで `name` がリンク先の名前の項目があるときだけ
    真。`tool_dir` か `entries` が None・保存先の外の `ndf-cli` を指すリンク・導入の後に同じ環境の別の実行ファイルへ張り替えた
    リンクと、記録を読んだ後に `ndf-cli` のディレクトリが置き換わった（別の環境・リンクになった）ときは、利用者が置いたものとして
    残す側へ回す。導入記録は読まない（呼び出し側が 1 回だけ読んで渡す）。
    """
    if tool_dir is None or entries is None:
        return False
    target = _uv_target(path, tool_dir)
    return target is not None and _uv_recorded(path, target, Path(tool_dir) / UV_TOOL, entries)


def _uv_target(path: Path, tool_dir: Path) -> Path | None:
    """`path` が `tool_dir` の `ndf-cli/bin` の中を指すリンクなら、そのリンク先を返す。リンクの確かめは `readlink` の 1 回だけ。"""
    try:
        target = Path(os.path.join(path.parent, os.readlink(path)))
    except OSError:  # noqa: NDF401 ファイル: リンクでない・無いパスは uv のリンクではない
        return None
    env = Path(tool_dir) / UV_TOOL
    if target.parent.name != "bin" or os.path.realpath(target.parent.parent) != os.path.realpath(env):
        return None
    return target


def _uv_recorded(path: Path, target: Path, env: Path, entries: Entrypoints) -> bool:
    """`ndf-cli` の環境 `env` が記録を読んだときと同じ実体で、導入記録にリンク `path` とリンク先 `target` の名前の項目があるか。"""
    try:
        now = os.lstat(env)
    except OSError:  # noqa: NDF401 ファイル: 環境が無くなっていれば記録は使えないので、利用者のリンクとして残す側へ倒す
        return False
    # 記録を読んだ後に `ndf-cli` が別の環境（リンクを含む）へ置き換わっていれば、読んだ記録と突き合わせない
    if not stat.S_ISDIR(now.st_mode) or (now.st_dev, now.st_ino) != entries.env:
        return False
    here = os.path.realpath(path.parent)
    return any(
        name == target.name and Path(placed).name == path.name and os.path.realpath(Path(placed).parent) == here
        for name, placed in entries.items
    )


def _read_receipt(tool_dir: Path) -> tuple[_Read, tuple[int, int]] | None:
    """`<tool_dir>/ndf-cli/uv-receipt.toml` を、`ndf-cli` と導入記録のどちらもリンクをたどらずに開いて読む。`tool_dir` は呼び出し元が
    確かめた保存先なのでそのまま開く。`ndf-cli` がリンク・導入記録がリンクか通常のファイルでないときは None（開いた先を読まない）。
    読めたら、中身と、開いた `ndf-cli` のディレクトリの (デバイス番号, inode 番号) を返す。"""
    try:
        top = os.open(tool_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError:  # noqa: NDF401 ファイル: 保存先を開けなければ uv のリンクと見なさず残す側へ倒す
        return None
    try:
        env = os.open(UV_TOOL, NOFOLLOW | getattr(os, "O_DIRECTORY", 0), dir_fd=top)
    except OSError:  # noqa: NDF401 ファイル: ndf-cli がリンク・ディレクトリでないときは開いた先を読まずに残す側へ倒す
        return None
    finally:
        os.close(top)
    try:
        read = _read_nofollow(UV_RECEIPT, dir_fd=env)
        st = os.fstat(env)
    except OSError:  # noqa: NDF401 ファイル: 環境の実体を確かめられなければ uv のリンクと見なさず残す側へ倒す
        return None
    finally:
        os.close(env)
    return None if read is None else (read, (st.st_dev, st.st_ino))


def _legacy_removable(path: Path, row: dict[str, Any], known: Known) -> tuple[bool, str, tuple[int, ...] | None]:
    """マーカーと配った形の確かめ。`(消してよいか, 理由, 判定した実体の識別情報)`。リンクと通常でないファイルは開かずに残す。"""
    read = _read_nofollow(path)
    if read is None:
        return False, "通常のファイルとして読めないので残す", None
    if read.ident[-1] != 1:
        return False, "ほかのハードリンクがあり、別の名前から書き換えられうるので残す", None
    text = read.data.decode("utf-8", errors="replace")
    marked = "marker" in row
    if marked and row["marker"] not in text:
        return False, "NDF のマーカーが無いので残す", None
    same, diff = shipped_lines(text, row["id"], known)
    if not same:
        return False, f"{'マーカーはあるが' if marked else ''}配った形と違う（{diff} 行）ので残す", None
    return True, "マーカーがあり配った形と同じ" if marked else "配った形と同じ", read.ident


def _script_words(text: str) -> set[str] | None:
    """シェルの本文のコメントを除いた語（引用とエスケープを外した形）。シェルと同じく、引用の外で語の先頭にある `#` から行末までを
    コメントとして読み飛ばし（末尾のバックスラッシュも含む）、語の途中の `#`（`/b#alt`・`/b\\ #alt`）は語の一部とする。コメントの中は
    調べない。シェルと同じに分けられないときは None。引用が閉じない・行の継続（行末のバックスラッシュ）・引用の中の改行があるとき
    である（継続をつなぐかは引用の種類で変わり、ここではシェルと同じに解けない）。引用の外のブラケット（`accoun[t]`）か
    ブレース（`/accounts/{c,d}/ndf/<名前>`）を含む語は、パス名の展開やブレース展開で値が決まり呼ぶ先を確定できないので、
    これも None。単独の `{`・`}`（関数の本体の区切り）は語の中で組にならないので展開ではない。"""
    words: set[str] = set()
    word: list[str] = []
    started = False  # 語が始まったか（空の引用 `''` だけの語も 1 語）
    bracket = False  # 引用の外の `[` が今の語にあったか
    brace = False  # 引用の外の `{` が今の語にあったか（`{c,d}`・`{1..3}` のブレース展開）
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in BLANKS or c in OPERATORS:
            if started:
                words.add("".join(word))
                word, started, bracket, brace = [], False, False, False
            i += 1
            continue
        if c == "#" and not started:
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        started = True
        if c in QUOTING:
            part, i = _quoted_part(text, i)
            if part is None:
                return None
            word.append(part)
            continue
        if (c == "]" and bracket) or (c == "}" and brace):
            return None
        bracket = bracket or c == "["
        brace = brace or c == "{"
        word.append(c)
        i += 1
    if started:
        words.add("".join(word))
    return words


def _quoted_part(text: str, i: int) -> tuple[str | None, int]:
    """引用の外の `text[i]`（バックスラッシュ・`'`・`"` のどれか）から始まるエスケープか引用を外した中身と、その次の位置。
    行の継続（行末のバックスラッシュ）と、閉じない・改行を含む引用は、シェルと同じに解けないので None。"""
    c = text[i]
    if c == "\\":
        if i + 1 >= len(text) or text[i + 1] == "\n":
            return None, i
        return text[i + 1], i + 2
    if c == "'":
        end = text.find("'", i + 1)
        if end < 0 or "\n" in text[i + 1 : end]:
            return None, i
        return text[i + 1 : end], end + 1
    return _double_quoted_part(text, i + 1)


def _double_quoted_part(text: str, i: int) -> tuple[str | None, int]:
    """二重引用符の中（`i` は開きの次）を、閉じの次の位置とともに返す。閉じない・改行を含むときは None。"""
    out: list[str] = []
    while i < len(text):
        c = text[i]
        if c == '"':
            return "".join(out), i + 1
        if c == "\n":
            return None, i
        if c == "\\" and i + 1 < len(text) and text[i + 1] in DQUOTE_ESCAPABLE:
            if text[i + 1] == "\n":
                return None, i
            out.append(text[i + 1])
            i += 2
            continue
        out.append(c)
        i += 1
    return None, i


def _called_dirs(path: Path, targets: Mapping[Path, Path]) -> set[Path]:
    """スクリプトの実行する行（コメントを除く）が指す先（`targets` の値）を持つ設定ディレクトリ。

    本文が通常のファイルとして読めない（リンク・特殊なファイルは開かない）・展開で値が決まる語（`$HOME` など）がある・指す先と
    同じ名前の相対パス（作業ディレクトリで指す先が変わる）がある・指す先が 1 つも分からないときは、呼ぶ先をすべて決められないので
    全部（安全側）。
    """
    read = _read_nofollow(path)
    words = None if read is None else _script_words(read.data.decode("utf-8", errors="replace"))
    names = {target.name for target in targets.values()}
    if words is None or any(EXPANDS.search(w) or (Path(w).name in names and not w.startswith("/")) for w in words - ARGS_WORDS):
        return set(targets)
    named = words | {os.path.realpath(w) for w in words if w.startswith("/")}
    hit = {d for d, target in targets.items() if {str(target), os.path.realpath(target)} & named}
    return hit if hit else set(targets)


class _Sweep:
    def __init__(self, environ: Mapping[str, str], mode: str, replaced: frozenset[Path], tool_dir: Path | None) -> None:
        self.environ = environ
        self.mode = mode
        self.tool_dir = tool_dir
        # uv の導入記録は、突き合わせるリンクを最初に見つけたときに 1 回だけ読み、同じ片付けの中で使い回す
        self._entries: Entrypoints | None = None
        self._entries_read = False
        self.replaced = {p.resolve() for p in replaced} | set(replaced)
        self.out: list[Leftover] = []
        self.rows = {r["id"]: r for r in facts.rows(TABLE)}
        self.store, self.accounts = _registry(environ)
        self.dirs = _dirs(environ, self.accounts)
        # 呼び先の突き合わせには、登録簿にある書き方のままのアカウントのディレクトリも入れる（旧版はそのまま書いた）
        spelled = list(self.dirs)
        if self.accounts is not None:
            spelled += self.accounts
        self.known = known_paths(environ, spelled)
        # (設定ディレクトリ, 行の id) → 上流を残したので残す理由
        self.held: dict[tuple[Path | None, str], str] = {}
        # 消した（`plan` では消すと決めた）パス
        self.removed: set[Path] = set()
        # `apply` で消した上流の (行, 設定ディレクトリ, パス)。下流を判定する前に置き直されていないかを見る
        self.gone: list[tuple[dict[str, Any], Path | None, Path]] = []
        # `apply` で uv のリンクと判定して飛ばした上流の (行, 設定ディレクトリ, パス)。下流を消す前にランチャーへ置き換わっていないかを見る
        self.linked: list[tuple[dict[str, Any], Path | None, Path]] = []
        # 置き直されたと知らせた上流のパス（`kept` の行を 1 回だけ出す）
        self.restored: set[Path] = set()
        self._running: bool | None = None

    def uv_link(self, path: Path) -> bool:
        """`is_uv_link` と同じ判定を、導入記録を片付けの中で 1 回だけ読む形で行う。保存先の `ndf-cli` を指すリンクでなければ記録を読まない。

        記録を初めて読むときは、読み終えた後にリンク先を取り直して判定する。読む前に取ったリンク先を使うと、読む間に同じパスへ
        置かれたランチャー（中継の複製を呼ぶもの）を uv のリンクとして飛ばし、その呼び先を消してしまう。"""
        if self.tool_dir is None:
            return False
        if not self._entries_read:
            if _uv_target(path, self.tool_dir) is None:
                return False
            self._entries, self._entries_read = uv_entrypoints(self.tool_dir), True
        return is_uv_link(path, self.tool_dir, self._entries)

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

    def remove(self, path: Path, reason: str, ident: tuple[int, ...] | None) -> bool:
        """`apply` なら、判定した実体（`ident`）がまだ同じパスにあるときだけ消す。消せたら（`plan` は消すと決めたら）`removed` の
        行を出して真。判定の後に置き換え・書き換えられていれば消さずに `kept` を出す。

        ファイルは移さない（名前を付け替えると、中断したときに利用者のファイルが別の名前で残りうる）。OS には「この実体なら消す」
        操作が無いので、`lstat` で確かめてから `unlink` するまでのごく短い間に置き換えられた場合と、判定より前から開かれていた
        ファイルへの保存は防げない。ほかのハードリンクがあるファイルは判定の時点で残す側へ回す（`_legacy_removable`）。"""
        if self.mode == "apply":
            try:
                if ident is None or _inode_state(os.lstat(path)) != ident:
                    self.add(path, "kept", CHANGED)
                    return False
                path.unlink()
            except OSError as exc:
                self.add(path, "kept", f"消せないので残す（{exc.strerror or type(exc).__name__}）")
                return False
        self.removed.add(path)
        self.add(path, "removed", reason)
        return True

    def judge(self, path: Path, row: dict[str, Any]) -> tuple[bool, str, tuple[int, ...] | None]:
        if not _regular(path):
            return False, NOT_REGULAR, None
        ok, reason, ident = _legacy_removable(path, row, self.known)
        if ok and row["era"] == 10 and self.running():
            return False, "10.x のラッパーが動いているので残す", None
        return ok, reason, ident

    def places(self, row: dict[str, Any]) -> list[tuple[Path | None, Path]]:
        if row["where"] == "config":
            return [(d, _in_config(row, d)) for d in self.dirs]
        return [(None, _single_path(row, self.environ))]

    def status(self) -> list[Leftover]:
        for row in self.rows.values():
            for _, path in self.places(row):
                if _exists(path) and not self.uv_link(path):
                    self.add(path, "leftover", f"古いエントリポイント（{row['name']}）が残っている")
        return self.out

    def run(self) -> list[Leftover]:
        """シェルが読む順（上流から下流）に行ごとに。上流を残したら、表の `with` をたどって下流を残す側へ回す。"""
        self.hold_link_targets()
        for rid in _upstream_first(self.rows):
            row = self.rows[rid]
            for directory, path in self.places(row):
                if "marker" in row:
                    self.step(row, directory, path)
                else:
                    self.hold(path, self.record_reason(directory, rid))
        return self.out

    def record_reason(self, directory: Path | None, rid: str) -> str:
        """プラグインの根・バージョンを書いた行（マーカーを持たない行）を残す理由。隣に旧い中継の複製が残るか（消していないか）で、手で消して
        よい条件を変える。バージョンの行は旧い NDF の SessionStart も読むので、複製の本文を調べても使われ方は分からない。"""
        held = self.held.get((directory, rid))
        relay = _in_config(self.rows[_copy_row()], directory) if directory is not None else None
        left = relay is not None and _exists(relay) and relay not in self.removed
        if left:
            return (f"{held}。" if held else "") + _named(STILL_USED)
        return f"{held}。{REFERRED}" if held else _named(NO_RECORD)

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
        if self.not_legacy(row, path):
            return
        held = self.held.get((directory, row["id"]))
        if held is not None:
            self.add(path, "kept", held)
        elif self.judge_and_remove(row, directory, path):
            return
        self.keep_downstream(row, directory, path)

    def judge_and_remove(self, row: dict[str, Any], directory: Path | None, path: Path) -> bool:
        """上流が残っていない行を判定し、消してよければ消す。消せたら（`plan` は消すと決めたら）真。残したら `kept` を出して偽。"""
        ok, reason, ident = self.judge(path, row)
        if not ok:
            self.add(path, "kept", reason)
            return False
        # 中身の判定を終えた後、消す直前に、この行を読む・呼ぶ上流が置き直されていないかを確かめ直す
        self.recheck_gone(row["id"])
        held = self.held.get((directory, row["id"]))
        if held is not None:
            self.add(path, "kept", held)
            return False
        if not self.remove(path, reason, ident):
            return False
        if self.mode == "apply" and _reads(row):
            self.gone.append((row, directory, path))
        return True

    def recheck_gone(self, rid: str) -> None:
        """消した上流と uv のリンクとして飛ばした上流のうち、表の `with` をたどると `rid` に届くものだけについて、同じパスに
        新しいファイル（uv のリンクだった所では、uv のリンクでないもの）が置かれていたら、利用者のものとして `kept` を出し、
        それが読む・呼ぶ先を残す。届かない上流（ほかの行だけを読むもの）は確かめない。
        置き直されたファイルは、残りの下流を処理し終えるまで追い続け、確かめるたびに本文から呼ぶ先を決め直す（見つけた後に
        別のアカウントへ向け直されても、その先を残す）。"""
        put_back = [(e, "消した後に同じパスへ新しいファイルが置かれた") for e in self.gone if _exists(e[2])]
        swapped = [(e, "uv のリンクだった所に別のファイルが置かれた") for e in self.linked if _exists(e[2]) and not self.uv_link(e[2])]
        for (row, directory, path), why in [*put_back, *swapped]:
            if rid in _downstream(self.rows, row["id"]):
                if path not in self.restored:
                    self.restored.add(path)
                    self.add(path, "kept", f"{why}ので、それが読む・呼ぶ先も残す")
                self.keep_downstream(row, directory, path)

    def not_legacy(self, row: dict[str, Any], path: Path) -> bool:
        """判定の要らない位置（無い・uv が置き換える・uv のリンク）なら、要る行だけを出して真。"""
        if row["where"] == "bin" and (path in self.replaced or path.resolve() in self.replaced):
            if _exists(path):
                self.add(path, "removed", "uv の ndf で置き換える" if self.mode == "plan" else "uv の ndf で置き換えた")
            return True
        if not _exists(path):
            return True
        if row["where"] == "bin" and self.uv_link(path):
            if self.mode == "apply" and _reads(row):
                self.linked.append((row, None, path))
            return True
        return False

    def keep_downstream(self, row: dict[str, Any], directory: Path | None, path: Path) -> None:
        """残した `row` が読む・呼ぶ先（表の `with` をたどった行）を残す。設定ディレクトリの行（`shellrc`）は同じ所と本文が指す所、
        `bin` の行は本文が指す所、ほか（`rc`）はすべての設定ディレクトリ。本文が指す所を決められなければ、すべての設定ディレクトリ。
        `shellrc` も本文を見るのは、利用者がほかのアカウントの中継の複製を呼ぶように書き換えた（置き直した）ものがあるため。"""
        down = _downstream(self.rows, row["id"])
        if row["where"] == "rc":
            dirs: set[Path] = set(self.dirs)
        else:
            dirs = set() if directory is None else {directory}
            for rid in _reads(row):
                dirs |= _called_dirs(path, {d: _in_config(self.rows[rid], d) for d in self.dirs})
        why = f"{path.name} を残すので、それが読む・呼ぶ先も残す"
        for d in dirs:
            for rid in down:
                self.held.setdefault((d, rid), why)


def sweep(environ: Mapping[str, str], mode: str, replaced: frozenset[Path] = frozenset(), tool_dir: Path | None = None) -> list[Leftover]:
    """表の対象を探して判定する。`mode` は `apply`（消す）・`plan`（同じ判定で、消さずに返す）・`status`（判定せず残りを並べる）。

    `replaced` は `uv tool install --force` が `ndf-cli` のリンクで置き換える（`plan`）か置き換えた（`apply`）対象のパス。
    `tool_dir` は呼び出し元が確かめた uv のツールの保存先で、ここの `ndf-cli` を指すリンクだけを uv のものと見る（None なら見ない）。
    上流を残したら、表の `with` をたどって、まだ消していない下流も残す。登録簿が読めなければ、アカウントのディレクトリを
    見ずに続け、見なかったことを `kept` の 1 行で知らせる。
    """
    work = _Sweep(environ, mode, replaced, tool_dir)
    out = work.status() if mode == "status" else work.run()
    if work.accounts is None:
        out.append(Leftover(work.store, "kept", "登録簿が読めないので、アカウントのディレクトリは見ていない"))
    return out
