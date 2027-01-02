"""コミットのコードを言語ごとに測る指標（#1319 の cross-refactoring の測定を戻したもの。#6102）。

ツールはバージョンを固定せず、最新を一時実行する（`TOOLS`。#6507）。最新を取れなければ手元のキャッシュのバージョンで測り直す（`OFFLINE`）。測れない指標は理由の識別子（`REASONS`）を `Gap` で残し、測定を止めない。

| 指標 | 測り方 | 言語 |
| --- | --- | --- |
| 関数の複雑度と行数 | lizard | `languages` の表で `lizard` が偽でないもの |
| 重複の塊（空行を除く同じ行の並び。import だけ・閉じるタグや括弧だけの並びは数えない） | 自前（ツールが無くても測れる） | すべて |
| 重複の箇所（import だけ・閉じるタグや括弧だけの並びは数えない） | jscpd | すべて |
| copy-dup | `ndf check` の規則の関数 | Python |
| 使われない関数・import（経路・イベント・pydantic の検証などを登録するデコレータの付いた関数は数えない） | vulture | Python |
| import の循環 | 構文木 | Python |

Python の複雑度も lizard で数える。#1319 が使った ruff（mccabe）は条件式の `and`・`or` と内包表記の `if` を数えず、15 を超える関数が
0 個になって起票のきっかけにならないためである。重複も symilar は 800 ファイルで 2 分を超えるので、ほかの言語と同じ jscpd で測る。
"""

from __future__ import annotations

import ast
import csv
import json
import re
import subprocess
import tempfile
import time
import warnings
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from shutil import which
from typing import Any, NamedTuple, Optional

from ndf import process_group
from ndf.adapters import git
from ndf.checks import copy_dup
from ndf.checks.model import load_rules
from ndf.contracts import limits
from ndf.domains.run import children
from ndf.domains.run.import_only import Line, import_only, line_kinds, matched_lines
from ndf.testing.related import PACKAGE_MARKERS, PYTHON_SUFFIX, code_language, imports_of, is_test_file

# 測れなかった理由
TOOL_MISSING = "tool_missing"
UNSUPPORTED_LANGUAGE = "unsupported_language"
TOOL_FAILED = "tool_failed"
UNREADABLE_OUTPUT = "unreadable_output"
TOOL_TIMEOUT = "tool_timeout"
REASONS = (TOOL_MISSING, UNSUPPORTED_LANGUAGE, TOOL_FAILED, UNREADABLE_OUTPUT, TOOL_TIMEOUT)

# jscpd が重複と数える最小の行数（#1319 の決定 14）
DUPLICATE_MIN_LINES = 8
# 関数を経路かイベントに登録するデコレータ（FastAPI・Starlette）。枠組みが呼ぶ関数なので、使われないコードに数えない。登録先の変数の名前は問わない
_REGISTERING = (
    *("get", "post", "put", "patch", "delete", "options", "head", "trace", "api_route", "route", "websocket", "websocket_route"),
    *("on_event", "middleware", "exception_handler"),
)
# pydantic がクラスを作るときに登録して呼ぶデコレータ。名前だけを import して点の無い形（`@field_validator`）でも付ける
_PYDANTIC = ("model_validator", "field_validator", "field_serializer", "model_serializer", "computed_field")
_IGNORED_DECORATORS = ",".join([*(f"@*.{name}" for name in (*_REGISTERING, *_PYDANTIC)), *(f"@{name}" for name in _PYDANTIC)])
# ツール → 起動の頭（バージョンを固定せず最新を使う）と、正常とみなす終了コード。vulture は使われないコードがあると 3 で終わる
TOOLS: dict[str, tuple[list[str], tuple[int, ...]]] = {
    "lizard": (["uvx", "lizard", "--csv", "-i", "-1", "."], (0,)),
    "jscpd": (
        ["npx", "-y", "jscpd", ".", "--absolute", "--no-gitignore", "--min-lines", str(DUPLICATE_MIN_LINES)]
        + ["--reporters", "json", "--silent", "-o"],
        (0,),
    ),
    "vulture": (["uvx", "vulture", "--min-confidence", "60", "--ignore-decorators", _IGNORED_DECORATORS, "."], (0, 3)),
}
# ランナー → 手元のキャッシュだけで起動する引数。最新を取れずに落ちたら、これを足して 1 回だけ起動し直す
OFFLINE = {"uvx": "--offline", "npx": "--offline"}
# 閉じるタグ・閉じる括弧・区切りの記号だけの断片（空白を除いたもの）。偶然に一致し、共通化する中身が無い
_CLOSING_ONLY = re.compile(r"(?:</[^<>]*>|/?>|[)\]},;:])+")
_UNUSED = re.compile(r"^(.+?):(\d+): unused (?:function|method|import) '(.+?)'")


class Unmeasured(Exception):
    """指標を測れない。`reason` は `REASONS` のどれか。"""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}")
        self.reason, self.detail = reason, detail


class Gap(NamedTuple):
    """測れなかった指標 1 つ。"""

    metric: str
    language: str
    reason: str
    detail: str = ""


class Function(NamedTuple):
    path: str
    name: str
    line: int
    complexity: int
    lines: int


class Clone(NamedTuple):
    """同じ中身の箇所。`places` は（パス, 始まりの行, 終わりの行）。"""

    lines: int
    places: tuple[tuple[str, int, int], ...]
    fragment: str = ""  # 空白を除いた中身。測ったファイルに無い場所だけなら空


class Named(NamedTuple):
    """パスの並びと、その説明を持つ 1 件（copy-dup・使われないコード）。"""

    paths: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Snapshot:
    """1 つのコミットの指標。測れなかった指標は空で、`gaps` に理由がある。"""

    files: Mapping[str, int] = field(default_factory=dict)  # パス → 行数（空行を除く）
    functions: tuple[Function, ...] = ()
    blocks: tuple[frozenset[str], ...] = ()  # 重複の塊ごとの、現れるファイル
    block_places: tuple[Clone, ...] = ()  # 続く塊を 1 つにまとめた場所（長い順）
    clones: tuple[Clone, ...] = ()
    copies: tuple[Named, ...] = ()
    unused: tuple[Named, ...] = ()
    cyclic: tuple[str, ...] = ()  # import の循環に入るファイル
    gaps: tuple[Gap, ...] = ()

    def complex_functions(self, over: int) -> list[Function]:
        """複雑度が `over` を超える関数。複雑な順。"""
        return sorted((f for f in self.functions if f.complexity > over), key=lambda f: -f.complexity)

    def gaps_of(self, metric: str) -> set[tuple[str, str]]:
        """指標 `metric` を測れなかった言語と理由。"""
        return {(g.language, g.reason) for g in self.gaps if g.metric == metric}


def language_of(path: str) -> Optional[str]:
    """コードの言語の id（`domains/languages` の表）。コードでなければ None。"""
    row = code_language(path)
    return None if row is None else row["id"]


def _reads_functions(path: str) -> bool:
    """lizard で関数を測る言語のファイルか。"""
    row = code_language(path)
    return row is not None and ("lizard" not in row or row["lizard"])


def read_code(repo_git: git.Git, commit: str, specs: Sequence[str]) -> dict[str, list[str]]:
    """`commit` の `specs` の中の、テストを除くコードのファイルと行。"""
    done = repo_git.attempt("grep", "-I", "--null", "-e", "", commit, "--", *specs)  # 1 回の起動で全ファイルの行を読む
    files: dict[str, list[str]] = defaultdict(list)
    for row in done.stdout.split("\n"):
        name, sep, text = row.partition("\0")
        if sep:
            files[name.removeprefix(f"{commit}:")].append(text)
    return {p: lines for p, lines in files.items() if language_of(p) and not is_test_file(p)}


def measure(files: Mapping[str, Sequence[str]], block_lines: int) -> Snapshot:
    """`files`（パス → 行）の指標を測る。"""
    end = time.monotonic() + limits.seconds("run.code-metrics")
    gaps: list[Gap] = []
    languages = {language for p in files if (language := language_of(p))}
    others = {language for p in files if not p.endswith(PYTHON_SUFFIX) and (language := language_of(p))}
    with tempfile.TemporaryDirectory(prefix="ndf-metrics-") as made:
        root, out = Path(made).resolve() / "code", Path(made).resolve() / "out"
        for d in (root, out):
            d.mkdir()
        for path, lines in files.items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text("\n".join(lines) + "\n", encoding="utf-8")

        def tool(metric: str, name: str, unsupported: Iterable[str], read: Callable[[str], Sequence[Any]], *args: str) -> tuple[Any, ...]:
            skipped = languages & set(unsupported)
            gaps.extend(Gap(metric, language, UNSUPPORTED_LANGUAGE) for language in sorted(skipped))
            if not languages - skipped:
                return ()
            try:
                return tuple(read(_launch(name, args, root, end)))
            except Unmeasured as exc:
                gaps.extend(Gap(metric, language, exc.reason, exc.detail) for language in sorted(languages - skipped))
                return ()

        functions = tool("complexity", "lizard", {language_of(p) for p in files if not _reads_functions(p)}, parse_lizard)
        clones = tool("clones", "jscpd", (), lambda _said: read_jscpd(out, root), str(out))
        unused = tool("unused", "vulture", others, parse_vulture)
    trees = _python_trees(files)
    gaps += [Gap(m, language, UNSUPPORTED_LANGUAGE) for m in ("copies", "cyclic") for language in sorted(others)]
    blocks, places, clones = _duplicates(files, block_lines, clones)
    sizes = {p: sum(1 for line in lines if line.strip()) for p, lines in files.items()}
    return Snapshot(sizes, functions, blocks, places, clones, _copy_dups(trees), unused, cyclic_files(files, trees), tuple(gaps))


def _launch(name: str, args: Sequence[str], root: Path, end: float) -> str:
    """ツールを `root` で起動し、標準出力を返す。期限 `end` を過ぎたら組ごと止める。

    最新の取得（ネットワーク）に失敗して落ちたときに測定を止めないよう、落ちたら手元のキャッシュのバージョンで 1 回だけ起動し直す。
    どちらも落ちたら、最初の起動の理由を残す。
    """
    head, passing = TOOLS[name]
    if which(head[0]) is None:
        raise Unmeasured(TOOL_MISSING, f"{head[0]}（{name}）")
    code, out, err = _spawn(name, [*head, *args], root, end)
    if code not in passing:
        retried = _spawn(name, [head[0], OFFLINE[head[0]], *head[1:], *args], root, end)
        if retried[0] not in passing:
            raise Unmeasured(TOOL_FAILED, f"{name} の終了コード {code}: {' / '.join(err.strip().splitlines()[-3:])}")
        out = retried[1]
    return out


def _spawn(name: str, argv: list[str], root: Path, end: float) -> tuple[int, str, str]:
    """`argv` を `root` で 1 回起動し、終了コード・標準出力・標準エラーを返す。期限 `end` を過ぎたら組ごと止める。"""
    with children.launches() as started:
        proc = subprocess.Popen(
            argv, cwd=root, text=True, errors="replace", start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )  # fmt: skip
        started(proc.pid)
        try:
            out, err = proc.communicate(timeout=max(end - time.monotonic(), 0.0))
        except subprocess.TimeoutExpired:
            process_group.stop_group(proc)
            raise Unmeasured(TOOL_TIMEOUT, name) from None
        except BaseException:
            process_group.stop_group(proc)
            raise
    return proc.returncode, out, err


def parse_lizard(text: str) -> list[Function]:
    """lizard の CSV（1 行 11 列）から関数の指標。"""
    try:
        rows = [(r[6], r[7], int(r[9]), int(r[1]), int(r[4]), len(r)) for r in csv.reader(text.splitlines()) if r]
    except (IndexError, ValueError) as exc:
        raise Unmeasured(UNREADABLE_OUTPUT, f"lizard の CSV: {exc}") from exc
    if any(columns != 11 for *_, columns in rows):
        raise Unmeasured(UNREADABLE_OUTPUT, "lizard の CSV の列が 11 でない")
    found = [Function(str(PurePosixPath(path)), name, line, cc, lines) for path, name, line, cc, lines, _ in rows]
    return [f for f in found if _reads_functions(f.path)]


def read_jscpd(out: Path, root: Path) -> list[Clone]:
    """jscpd の報告から重複の箇所。報告が無い（調べるファイルが 0 本）なら 0 箇所。"""
    report = out / "jscpd-report.json"
    if not report.is_file():
        return []
    try:
        found = json.loads(report.read_text(encoding="utf-8"))["duplicates"]
        sides = [(int(d["lines"]), [d["firstFile"], d["secondFile"]]) for d in found]
        return [Clone(n, tuple((_inside(s["name"], root), int(s["start"]), int(s["end"])) for s in pair)) for n, pair in sides]
    except (KeyError, TypeError, ValueError) as exc:
        raise Unmeasured(UNREADABLE_OUTPUT, f"jscpd の報告: {exc}") from exc


def _inside(name: str, root: Path) -> str:
    return name.removeprefix(f"{root}/")


def parse_vulture(text: str) -> list[Named]:
    """vulture の出力から、使われない関数・メソッド・import。"""
    hits = [m for line in text.splitlines() if (m := _UNUSED.match(line))]
    return [Named((str(PurePosixPath(m[1])),), f"`{PurePosixPath(m[1])}:{m[2]}` の `{m[3]}`") for m in hits]


def _duplicates(
    files: Mapping[str, Sequence[str]], size: int, clones: Iterable[Clone]
) -> tuple[tuple[frozenset[str], ...], tuple[Clone, ...], tuple[Clone, ...]]:
    """自前の塊・その場所と、jscpd の `clones` から共通化する中身の無い並びを除いたもの。"""
    kinds = {p: line_kinds(p, lines) for p, lines in files.items()}
    read = (c._replace(fragment=_fragment(c.places, files)) for c in clones)
    return *repeated_blocks(files, size, kinds), tuple(c for c in read if _sharable(c, files, kinds))


def _fragment(places: Iterable[tuple[str, int, int]], files: Mapping[str, Sequence[str]]) -> str:
    """`places` で一致した並びの、空白を除いた中身。"""
    texts = [[text for line in files[p][start - 1 : end] if (text := "".join(line.split()))] for p, start, end in places if p in files]
    return "".join(texts[0][matched_lines(texts)]) if texts else ""


def _sharable(found: Clone, files: Mapping[str, Sequence[str]], kinds: Mapping[str, Sequence[Line]]) -> bool:
    """共通化する中身があるか。import だけの並びと、閉じるタグ・閉じる括弧・区切りの記号だけの並びには無い。"""
    return not _CLOSING_ONLY.fullmatch(found.fragment) and not import_only(found.places, files, kinds)


def repeated_blocks(
    files: Mapping[str, Sequence[str]], size: int, kinds: Mapping[str, Sequence[Line]]
) -> tuple[tuple[frozenset[str], ...], tuple[Clone, ...]]:
    """空行を除いて続く `size` 行の塊のうち 2 か所以上に現れるものの、塊ごとのファイルと、続く塊をまとめた場所。

    続く塊をまとめた場所に共通化する中身が無ければ（`_sharable`）、その中の塊も数えない（`kinds` は `line_kinds` の行の種類）。
    """
    numbered = {p: [(n, text.strip()) for n, text in enumerate(lines, 1) if text.strip()] for p, lines in files.items()}
    seen: dict[tuple[str, ...], list[tuple[str, int]]] = defaultdict(list)
    for p, rows in numbered.items():
        for i in range(len(rows) - size + 1):
            seen[tuple(text for _, text in rows[i : i + size])].append((p, i))
    repeated = [tuple(at) for at in seen.values() if len(at) > 1]
    starts = set(repeated)

    def shifted(at: tuple[tuple[str, int], ...], by: int) -> tuple[tuple[str, int], ...]:
        return tuple((p, i + by) for p, i in at)

    blocks, places = list[frozenset[str]](), list[Clone]()
    for at in repeated:
        if shifted(at, -1) in starts:  # 前の塊の続き
            continue
        more = 0
        while shifted(at, more + 1) in starts:
            more += 1
        spots = tuple((p, numbered[p][i][0], numbered[p][i + size + more - 1][0]) for p, i in at)
        found = Clone(size + more, spots, _fragment(spots, files))
        if _sharable(found, files, kinds):
            places.append(found)
            blocks += [frozenset(p for p, _ in at)] * (more + 1)
    return tuple(blocks), tuple(sorted(places, key=lambda c: -c.lines))


def _python_trees(files: Mapping[str, Sequence[str]]) -> dict[str, ast.Module]:
    found = {path: _parsed("\n".join(lines)) for path, lines in files.items() if path.endswith(PYTHON_SUFFIX)}
    return {path: tree for path, tree in found.items() if tree is not None}


def _parsed(source: str) -> Optional[ast.Module]:
    """構文木。今の Python で読めなければ None（そのファイルは数えない）。"""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # 測る相手のコードの警告は出さない
            return ast.parse(source)
    except (SyntaxError, ValueError):  # noqa: NDF401 利用者の入力: 測る相手のコード。読めないファイルは数えない
        return None


def _copy_dups(trees: Mapping[str, ast.Module]) -> tuple[Named, ...]:
    """`ndf check` の copy-dup の件。同名の最上位の関数、同じ文字列の順で、それぞれ多くのファイルにある順。"""
    found = sorted(copy_dup.unkept(trees, load_rules()), key=lambda f: ("文字列" in f.detail, -len(f.related)))
    return tuple(Named((f.path, *f.related), f.detail.rpartition(": ")[0]) for f in found)


def _module_file(path: str, files: Iterable[str]) -> str:
    """import の名前の起点（`PACKAGE_MARKERS` の続くいちばん上のディレクトリの親）から数えたパス。"""
    top = PurePosixPath(path).parent
    while any(str(top / marker) in files for marker in PACKAGE_MARKERS):
        top = top.parent
    return str(PurePosixPath(path).relative_to(top))


def cyclic_files(files: Mapping[str, Sequence[str]], trees: Iterable[str]) -> tuple[str, ...]:
    """import をたどると自分へ戻る Python のファイル。"""
    inner = {p: _module_file(p, files) for p in trees}
    names = {f.removesuffix(".py").removesuffix("/__init__").replace("/", "."): p for p, f in inner.items()}
    graph = {p: {names[n] for n in imports_of("\n".join(files[p]), f) if n in names} - {p} for p, f in inner.items()}

    def returns(start: str) -> bool:
        seen, left = set(graph[start]), list(graph[start])
        while left and start not in seen:
            fresh = graph[left.pop()] - seen
            seen |= fresh
            left += fresh
        return start in seen

    return tuple(sorted(p for p in graph if returns(p)))
