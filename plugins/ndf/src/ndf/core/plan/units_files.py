"""単位のファイル・実装計画・上限の読み手と、実装計画の表の書き手（docs/specifications/ndf-review-units-file-and-design-gate.md の「単位のファイル」と「コマンド `ndf plan units`」、#3702 の決定 3・7・11）。

単位のファイルは `issues/<番号の並び>/plan.units.json` で、組の実装計画は同じディレクトリの `plan.md` である。読み元は
worktree かコミット（`Tree`）で、判定は `units_decide.judge` に渡す。ファイルは書き換えない（表は全文を返し、書くのは呼び手）。
読めないもの・形の違うものは `UnitsFileError`（停止理由の種類は `invalid`）にする。
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import END_OF_OPTIONS, Git
from ndf.contracts import limits
from ndf.core.production_merge import PROJECT_FILE
from ndf.core.plan import inputs_decide, issue_paths, queue_decide, review_units_decide
from ndf.core.plan import units_decide as ud
from ndf.core.plan.review_units_decide import PlanDoc, Unit, has_units, task_bodies, unit_key

SCHEMA = "workflow/review-units.schema.json"
LIMITS_SCHEMA = "schemas/ndf-settings/project.schema.json#/$defs/ReviewUnits"
LIMITS_KEY = "workflow.review_units"
# 単位のファイルと設計書の名前の形（名前の番号の並びが課題。詳細設計書は設計書に数えない）
# 単位の回の保存先の、レビューした HEAD のファイル（`ndf cross-review run` の `--reviewed-out` の出力先）
REVIEWED_HEAD = "reviewed-head"
# 独立した単位を持たない扱い（設計書の「設計の結果」の表の値）
EXCLUDED_HANDLINGS = frozenset({inputs_decide.MERGE_HANDLING, "閉じる"})
# 設計書の無い課題（設計書を省いた課題）の扱い
IMPLEMENT_HANDLING = "実装する"

_SYMLINK_MODE = "120000"
_TASK_ID = re.compile(r"T[1-9][0-9]*")
_PARALLEL_TITLE = "並列と直列"
_UNITS_HEAD = (
    review_units_decide.NAME_COLUMN,
    review_units_decide.TASKS_COLUMN,
    review_units_decide.CRITERIA_COLUMN,
    "見込みの差分の行数",
    review_units_decide.ORDER_COLUMN,
    "先に要る単位",
    "マージの順",
    "実際の行数",
)
_PARALLEL_HEAD = (
    review_units_decide.ORDER_COLUMN,
    "この実行順の単位",
    "並列に進められる単位",
    "直列に残す依存と理由",
)
# 旧版の render が「並列と直列」の表に書いた 3 列目の見出し。旧版で検査を通った実装計画を、版上げの後も同じ内容のまま通す
_LEGACY_PARALLEL_HEADS = ("並列に流れる単位（依存が無く、触るファイルが重ならない）",)
_NONE = review_units_decide.NO_CRITERIA
_JOIN = "、"


class UnitsFileError(contracts.ContractError):
    """単位のファイル・上限の設定を読めないか、形が違う。呼び手は `invalid` で止める。"""


class Tree(NamedTuple):
    """読み元。`commit` が無ければ worktree（`root` はリポジトリの根）、あればそのコミットの中身を読む。パスは根からの相対。"""

    root: Path
    commit: Optional[str] = None
    # コミットの読み取りの git に当てる締め切り（`time.monotonic()` の値。`Git.deadline`）
    deadline: Optional[float] = None

    def _git(self) -> Git:
        return Git(self.root, deadline=self.deadline)

    def listing(self) -> dict[str, Optional[tuple[str, str, str]]]:
        """`issues/` の直下の項目（ファイルのほか、ディレクトリとリンクも含む）と、Issue のディレクトリの中の項目（`issues/<ディレクトリ>/<名前>`）。

        値はコミットなら (モード, 種類, id)、worktree なら None。Issue のディレクトリは 1 階層だけ下り、その下のディレクトリは数えない
        （コミットは 1 回の `ls-tree -r -t` で読む）。Issue のディレクトリがリンクなら、中を読まない。
        """
        top = issue_paths.folder()
        if self.commit is not None:
            return {path: entry for path, entry in self._entries(f"{top}/", recursive=True).items() if _listed_path(top, path)}
        found = self.root / top
        if not found.is_dir():
            return {}
        out: dict[str, Optional[tuple[str, str, str]]] = {}
        for p in found.iterdir():
            out[f"{top}/{p.name}"] = None
            if issue_paths.ISSUE_DIR.match(p.name) and p.is_dir() and not p.is_symlink():
                out.update({f"{top}/{p.name}/{q.name}": None for q in p.iterdir()})
        return out

    def names(self) -> list[str]:
        """`listing` のパスの並び。"""
        return sorted(self.listing())

    def read(self, path: str) -> Optional[str]:
        """ファイルの本文。無ければ None。

        リポジトリの根からの相対でないパス・ディレクトリ・シンボリックリンク・UTF-8 でない中身は `UnitsFileError`。
        """
        return self.read_all([path])[path]

    def read_all(
        self, paths: Sequence[str], listing: Optional[Mapping[str, Optional[tuple[str, str, str]]]] = None
    ) -> dict[str, Optional[str]]:
        """`read` をまとめて行う。コミットの読み取りは git の起動が件数に依らない。`listing` を渡すと項目を調べ直さない。"""
        for path in paths:
            # 絶対パスは `root / path` で根が落ちるので、開く前に断る
            if PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts:
                raise UnitsFileError(f"{path}: リポジトリの根からの相対パスでないものは読まない")
        if self.commit is not None:
            data = self._committed(paths, listing)
        else:
            data = {path: self._working(path) for path in paths}
        return {path: _decode(path, found) for path, found in data.items()}

    def _working(self, path: str) -> Optional[bytes]:
        full = self.root / path
        # 途中のディレクトリのリンクと `..` も、解決した先が書いたとおりのパスと違うことで拾う
        if full.is_symlink() or (full.exists() and full.resolve() != self.root.resolve() / path):
            raise UnitsFileError(f"{path}: シンボリックリンクか、根の中を直に指さないパスは読まない")
        if full.is_dir():
            raise UnitsFileError(f"{path}: ディレクトリは読まない")
        return full.read_bytes() if full.is_file() else None

    def _committed(
        self, paths: Sequence[str], listing: Optional[Mapping[str, Optional[tuple[str, str, str]]]]
    ) -> dict[str, Optional[bytes]]:
        if not paths:
            return {}
        entries = self._entries(*paths) if listing is None else listing
        ids: dict[str, str] = {}
        for path in paths:
            if path not in entries:
                continue
            mode, kind, oid = entries[path]
            if mode == _SYMLINK_MODE:
                raise UnitsFileError(f"{path}: シンボリックリンクは読まない")
            if kind != "blob":
                raise UnitsFileError(f"{path}: ディレクトリは読まない")
            ids[path] = oid
        blobs = dict(zip(ids, self._git().blobs(*ids.values()))) if ids else {}
        return {path: blobs[path] if path in blobs else None for path in paths}

    def _entries(self, *specs: str, recursive: bool = False) -> dict[str, tuple[str, str, str]]:
        """コミットの `git ls-tree` の {パス: (モード, 種類, id)}。`recursive` なら下のディレクトリも（ディレクトリ自身を含めて）たどる。"""
        options = ["-r", "-t"] if recursive else []
        out = self._git().run_bytes("ls-tree", "-z", *options, END_OF_OPTIONS, str(self.commit), "--", *specs)
        found: dict[str, tuple[str, str, str]] = {}
        for record in out.decode("utf-8", "replace").split("\0"):
            if record:
                meta, _, path = record.partition("\t")
                mode, kind, oid = meta.split(" ", 2)
                found[path] = (mode, kind, oid)
        return found


def _listed_path(top: str, path: str) -> bool:
    """`listing` に入れるパスか。`issues/` の直下の項目と、Issue のディレクトリの直下の項目（その下の階層は数えない）。"""
    parts = PurePosixPath(path).relative_to(top).parts
    return len(parts) == 1 or (len(parts) == 2 and issue_paths.ISSUE_DIR.match(parts[0]) is not None)


def _decode(path: str, data: Optional[bytes]) -> Optional[str]:
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnitsFileError(f"{path}: UTF-8 で読めない（{exc.start} バイト目）") from None


class Collected(NamedTuple):
    """スプリントの課題の振り分け。`omitted` は実装計画を省いた課題、`excluded` は扱いが「マージする」「閉じる」の課題、
    `missing` はどちらでもないのに単位のファイルが無い課題。`handlings` は課題ごとの（扱い, 統合先）。"""

    files: tuple[ud.UnitFile, ...]
    omitted: tuple[int, ...]
    excluded: tuple[int, ...]
    missing: tuple[int, ...]
    handlings: Mapping[int, tuple[str, Optional[int]]]


class Targets(NamedTuple):
    """読み元から 1 度集めた、`issues/` の項目の一覧（`Tree.listing`）と課題の振り分け。"""

    listing: Mapping[str, Optional[tuple[str, str, str]]]
    found: Collected


class TaskGap(NamedTuple):
    """実装計画と単位のファイルのタスクの食い違い。`duplicated` は実装計画で 2 回以上現れる番号。"""

    plan: str
    duplicated: tuple[str, ...]
    only_plan: tuple[str, ...]
    only_units: tuple[str, ...]


class Report(NamedTuple):
    """確かめの結果。`task_gaps`・`stale_tables`（表を書き直すと変わる実装計画）は `docs` を指定したときだけ入る。

    `files` は判定した単位のファイル（省いた課題の 1 単位を含む）である。`handlings` は課題から確かめたときだけ入る。
    `criteria` は判定に渡した課題ごとの受け入れ条件の数である。
    """

    judgement: ud.Judgement
    missing: tuple[int, ...]
    task_gaps: tuple[TaskGap, ...]
    stale_tables: tuple[str, ...]
    files: tuple[ud.UnitFile, ...]
    handlings: Mapping[int, tuple[str, Optional[int]]]
    criteria: Mapping[int, int]


# --- 読み手 -------------------------------------------------------------------------------------


def find_paths(tree: Tree, issues: Sequence[int], names: Optional[Sequence[str]] = None) -> dict[int, str]:
    """課題の番号 → ファイル名の番号の並びにその課題を持つ単位のファイル。無い課題は入らない。2 つあれば `UnitsFileError`。

    `names` に `tree.names()` を渡すと、一覧を取り直さない。
    """
    wanted = set(issues)
    out: dict[int, str] = {}
    for path in tree.names() if names is None else names:
        for issue in sorted(issue_paths.units_issues(path) & wanted):
            if issue in out:
                raise UnitsFileError(f"#{issue} の単位のファイルが 2 つある: {out[issue]}、{path}")
            out[issue] = path
    return out


def paths_naming(names: Sequence[str], issues: Sequence[int]) -> set[str]:
    """ファイル名の番号の並びに `issues` のどれかを持つ単位のファイル。`find` と違い、同じ課題のファイルが 2 つあっても止めない。"""
    wanted = set(issues)
    return {path for path in names if issue_paths.units_issues(path) & wanted}


def load(tree: Tree, path: str) -> ud.UnitFile:
    """スキーマとパスを検査して読む。名前が単位のファイルの形なら、名前の番号と中の `issues` の一致も確かめる。"""
    return parse_text(path, tree.read(path))


def parse_text(path: str, text: Optional[str]) -> ud.UnitFile:
    """読んだ本文を `load` と同じ検査で解析する。`text` が None（ファイルが無い）なら `UnitsFileError`。"""
    if text is None:
        raise UnitsFileError(f"{path}: 単位のファイルが無い")
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise UnitsFileError(f"{path}: {exc.lineno} 行目が JSON として読めない（{exc.msg}）") from None
    # 読んだ中身を誤りの文に写さない（場所と規則の名前だけを出す）
    errs = contracts.broken_places(doc, SCHEMA)
    if errs:
        raise UnitsFileError(f"{path}: 形が違う: {'; '.join(_with_task_id(e, doc) for e in errs)}")
    named = issue_paths.units_issues(path)
    if named and named != frozenset(doc["issues"]):
        raise UnitsFileError(f"{path}: issues がファイル名の番号と違う: {doc['issues']}")
    return ud.parse(doc, path)


def _with_task_id(error: str, doc: Any) -> str:
    """`tasks/<添字>` を指すスキーマの誤りに、タスクの `id` を添える。形の違う `id` は添えない。"""
    found = re.match(r"tasks/(\d+)\b", error)
    if not found:
        return error
    task = doc["tasks"][int(found.group(1))]
    tid = task["id"] if isinstance(task, dict) and "id" in task else None
    return f"タスク {tid}（{error}）" if isinstance(tid, str) and _TASK_ID.fullmatch(tid) else error


def limits_of(project: Mapping[str, Any]) -> ud.Limits:
    """`.ndf/project.json` の `workflow.review_units` を、上限の設定の既定より先に当てる。目安が上限以上なら誤り。"""
    workflow = project["workflow"] if "workflow" in project else None
    declared = workflow["review_units"] if isinstance(workflow, Mapping) and "review_units" in workflow else {}
    errs = contracts.schema_errors(declared, LIMITS_SCHEMA)
    if errs:
        raise UnitsFileError(f"{LIMITS_KEY} の形が違う: {'; '.join(errs)}")
    defaults = ud.Limits(int(limits.value("review-units.target-lines", "count")), int(limits.value("review-units.max-lines", "count")))
    # 設定のキー `<欄>_lines` は、`Limits` の欄の名前に `_lines` を足したもの
    got = defaults._replace(**{key.removesuffix("_lines"): int(value) for key, value in declared.items()})
    if got.target >= got.max:
        raise UnitsFileError(f"{LIMITS_KEY} の target_lines（{got.target}）は max_lines（{got.max}）より小さくする")
    return got


def collect(tree: Tree, issues: Sequence[int], omitted: Sequence[int]) -> Collected:
    """課題ごとの扱いを当て、読むファイルと欠落を返す。扱いは省略の指定より先に当てる。"""
    return _collect(tree, tree.listing(), issues, omitted)


def targets_from(
    tree: Tree,
    listing: Mapping[str, Optional[tuple[str, str, str]]],
    issues: Sequence[int],
    omitted: Sequence[int],
    handled: Mapping[int, tuple[str, Optional[int]]],
    parsed: Mapping[str, ud.UnitFile],
) -> Targets:
    """同じ `tree` から読み済みの項目の一覧・扱い・解析済みの単位のファイルで対象を組む（読んだものは読み直さない）。"""
    return Targets(listing, _collect(tree, listing, issues, omitted, handled, parsed))


def _collect(
    tree: Tree,
    listing: Mapping[str, Optional[tuple[str, str, str]]],
    issues: Sequence[int],
    omitted: Sequence[int],
    handled: Optional[Mapping[int, tuple[str, Optional[int]]]] = None,
    parsed: Mapping[str, ud.UnitFile] = MappingProxyType({}),
) -> Collected:
    wanted = tuple(sorted(set(issues)))
    if handled is None:
        handled = _handlings(tree, listing, wanted)
    excluded = tuple(n for n in wanted if handled[n][0] in EXCLUDED_HANDLINGS)
    skipped = tuple(n for n in wanted if n in set(omitted) and n not in excluded)
    rest = [n for n in wanted if n not in excluded and n not in skipped]
    found = find_paths(tree, rest, sorted(listing))
    paths = list(dict.fromkeys(found[n] for n in rest if n in found))
    texts = tree.read_all([path for path in paths if path not in parsed], listing)
    files = tuple(parsed[path] if path in parsed else parse_text(path, texts[path]) for path in paths)
    return Collected(files, skipped, excluded, tuple(n for n in rest if n not in found), handled)


def design_paths(names: Sequence[str], issues: Sequence[int]) -> list[str]:
    """ディレクトリの番号の並びに課題のどれかを持つ設計書（`issues/<番号の並び>/design.md`）のパス。"""
    return [path for path in names if issue_paths.design_only_issues(path) & set(issues)]


def _design_rows(
    tree: Tree, listing: Mapping[str, Optional[tuple[str, str, str]]], issues: Sequence[int]
) -> dict[int, list[tuple[str, Optional[int]]]]:
    """課題ごとの、名前の番号にその課題を持つ設計書の「設計の結果」の（扱い, 統合先）。設計書のパスの順に並ぶ。"""
    wanted = set(issues)
    found = {path: issue_paths.design_only_issues(path) & wanted for path in sorted(listing)}
    named = {path: hits for path, hits in found.items() if hits}
    texts = tree.read_all(list(named), listing)
    rows: dict[int, list[tuple[str, Optional[int]]]] = {}
    for path, text in texts.items():
        if text is None:
            continue
        table = inputs_decide.design_handlings(text)
        for issue in sorted(named[path] & table.keys()):
            rows.setdefault(issue, []).append(table[issue])
    return rows


def _handlings(
    tree: Tree, listing: Mapping[str, Optional[tuple[str, str, str]]], issues: Sequence[int]
) -> dict[int, tuple[str, Optional[int]]]:
    """課題ごとの（扱い, 統合先）。

    扱いが割れる課題は独立した単位を持つ扱いを取り、設計書に行の無い課題は「実装する」である。
    """
    rows = _design_rows(tree, listing, issues)
    out: dict[int, tuple[str, Optional[int]]] = {}
    for issue in issues:
        found = rows[issue] if issue in rows else [(IMPLEMENT_HANDLING, None)]
        out[issue] = next((row for row in found if row[0] not in EXCLUDED_HANDLINGS), found[0])
    return out


def handlings(
    tree: Tree, issues: Sequence[int], listing: Optional[Mapping[str, Optional[tuple[str, str, str]]]] = None
) -> dict[int, tuple[str, Optional[int]]]:
    """課題ごとの、設計書の「設計の結果」の（扱い, 統合先）。`listing` に `tree.listing()` を渡すと、一覧を取り直さない。"""
    return _handlings(tree, tree.listing() if listing is None else listing, tuple(sorted(set(issues))))


def project_of(tree: Tree) -> dict[str, Any]:
    """読み元の `.ndf/project.json`。無いか、オブジェクトでなければ空。JSON として読めなければ `UnitsFileError`。"""
    text = tree.read(PROJECT_FILE)
    if text is None:
        return {}
    try:
        found = json.loads(text)
    except json.JSONDecodeError as exc:
        raise UnitsFileError(f"{PROJECT_FILE}: {exc.lineno} 行目が JSON として読めない（{exc.msg}）") from None
    return found if isinstance(found, dict) else {}


def issues_referred(files: Sequence[ud.UnitFile]) -> tuple[int, ...]:
    """ファイルの課題と、タスクの受け入れ条件が指すすべての課題。"""
    referred = {int(ref.partition(":")[0]) for f in files for t in f.tasks for ref in t.criteria}
    return tuple(sorted(referred.union(*(f.issues for f in files))))


def check(tree: Tree, issues: Sequence[int], omitted: Sequence[int], limits: ud.Limits, criteria: Mapping[int, int], docs: bool) -> Report:
    """`judge` の結果に、単位のファイルが無い課題を足す。`docs` なら実装計画のタスクと 2 つの表も突き合わせる。

    実装計画を省いた課題は、課題全体の 1 単位（`units_decide.single`）として判定に加える。
    """
    listing = tree.listing()
    return check_collected(tree, Targets(listing, _collect(tree, listing, issues, omitted)), limits, criteria, docs)


def check_collected(tree: Tree, targets: Targets, limits: ud.Limits, criteria: Mapping[int, int], docs: bool) -> Report:
    """`check` を、同じ `tree` から集め済みの対象（`supplemented`）に当てる。単位のファイルは読み直さない。"""
    listing, found = targets
    files = [*found.files, *map(ud.single, found.omitted)]
    judged = _report(tree, listing, files, ud.judge(files, limits, criteria), criteria, docs)
    return judged._replace(missing=found.missing, handlings=found.handlings)


def check_files(tree: Tree, files: Sequence[ud.UnitFile], limits: ud.Limits, criteria: Mapping[int, int], docs: bool) -> Report:
    """直に指したファイルを確かめる。課題から探さないので、欠落は見ない。"""
    return _report(tree, tree.listing(), files, ud.judge(files, limits, criteria), criteria, docs)


def _report(
    tree: Tree,
    listing: Mapping[str, Optional[tuple[str, str, str]]],
    files: Sequence[ud.UnitFile],
    judgement: ud.Judgement,
    criteria: Mapping[int, int],
    docs: bool,
) -> Report:
    """判定の結果に、`docs` なら実装計画との突き合わせを足す。`missing` は空で返す。"""
    gaps: list[TaskGap] = []
    stale: list[str] = []
    # 省いた課題の 1 単位はパスが空で、組の実装計画が無い
    plans = {paired_plan(f.path): f for f in (files if docs else ()) if f.path}
    for plan, text in tree.read_all(list(plans), listing).items():
        unit_file = plans[plan]
        # 実装計画が無ければ、単位のファイルのタスクがすべて片側だけになる
        gap = _task_gap(plan, "" if text is None else text, unit_file)
        if gap is not None:
            gaps.append(gap)
        if text is not None and _stale(text, judgement.views, unit_file.path):
            stale.append(plan)
    return Report(judgement, (), tuple(gaps), tuple(stale), tuple(files), {}, dict(criteria))


def _stale(plan: str, views: Sequence[ud.View], file: str) -> bool:
    """表を書き直すと実装計画が変わるか。「並列と直列」の生成表の見出しの行だけは、旧版の列の見出しを今の見出しとみなす。

    見出しの行の位置は書き直しで得たものを使い、全文を解析し直さない。表の行数が違えば位置がずれるが、そのときは
    見出しの行のほかも違うので、結果は変わらない。本文やコードブロックに引いた旧版の見出しは読み替えない。
    """
    old = _newlines(plan)
    new, head = _render(old, views, file)
    if new == old or head is None:
        return new != old
    lines = old.split("\n")
    if head < len(lines):
        for legacy in _LEGACY_PARALLEL_HEADS:
            lines[head] = lines[head].replace(f"| {legacy} |", f"| {_PARALLEL_HEAD[2]} |")
    return new != "\n".join(lines)


def paired_plan(units_path: str) -> str:
    """単位のファイルと組の実装計画のパス。"""
    return issue_paths.plan_of_units(units_path)


class Rewrite(NamedTuple):
    """実装計画 1 つの、読んだ本文（`before`）と表を書き直した全文（`after`）。"""

    before: str
    after: str


def rendered(tree: Tree, issues: Sequence[int], omitted: Sequence[int], limits: ud.Limits) -> dict[str, Rewrite]:
    """表を書き直すと中身が変わる実装計画の {パス: `Rewrite`}。実装計画の無いファイルは含めない（書くのは呼び手）。"""
    listing = tree.listing()
    found = _collect(tree, listing, issues, omitted)
    # 表に出る値は受け入れ条件の数に依らないので、数は渡さない（参照の違反は確かめが返す）
    views = ud.judge([*found.files, *map(ud.single, found.omitted)], limits, {}, propose=False).views
    files = {paired_plan(f.path): f.path for f in found.files}
    out: dict[str, Rewrite] = {}
    for plan, text in tree.read_all(list(files), listing).items():
        if text is None:
            continue
        new = render_tables(text, views, files[plan])
        if new != _newlines(text):
            out[plan] = Rewrite(text, new)
    return out


# --- 流す単位の並び ------------------------------------------------------------------------------


def supplemented(tree: Tree, issues: Sequence[int], omitted: Sequence[int], plans: Sequence[PlanDoc]) -> Targets:
    """単位のファイルも単位の欄も無い課題を、実装計画を省いた課題と同じ課題 1 つの 1 単位にした対象（`check_collected` に渡す）。

    単位の欄があるのにファイルが無い課題は、分けたはずの変更を 1 本にしないために止める（#3702 の決定 10）。
    """
    listing = tree.listing()
    found = _collect(tree, listing, issues, omitted)
    split = [n for n in found.missing if any(n in p.issues and has_units(p.text) for p in plans)]
    if split:
        names = "、".join(f"#{n}" for n in split)
        raise UnitsFileError(f"{names} は実装計画にレビューの単位の欄があるのに、単位のファイルが無い")
    return Targets(listing, found._replace(omitted=tuple(sorted((*found.omitted, *found.missing))), missing=()))


def lineup_from_files(views: Sequence[ud.View], files: Sequence[ud.UnitFile]) -> tuple[Unit, ...]:
    """単位のファイルの判定の結果を、流す単位の並び（マージの順）にする。代表の課題は、担当タスクの課題の最小の番号。"""
    keys = {(v.file, v.name): unit_key(min(v.issues), v.name) for v in views}
    tasks = {(f.path, t.id): t for f in files if not f.whole for t in f.tasks}
    units = []
    for v in sorted(views, key=lambda view: view.merge):
        # 実装計画を省いた課題の単位はファイルのパスが空で、担当タスクを持たない
        held = ud.in_dependency_order([tasks[(v.file, tid)] for tid in v.tasks]) if v.file else []
        criteria = (c.split(":") for c in v.criteria)
        units.append(
            Unit(
                v.name,
                min(v.issues),
                paired_plan(v.file) if v.file else "",
                tuple(int(t.id[1:]) for t in held),
                tuple((int(issue), int(number)) for issue, number in criteria),
                not v.file,
                tuple(keys[(file, name)] for file, name, _ in v.after),
                v.merge,
                tuple((t.id, t.issue) for t in held),
                touches=tuple(v.touches),
            )
        )
    return tuple(units)


def task_texts(
    tree: Tree, units: Sequence[Unit], listing: Optional[Mapping[str, Optional[tuple[str, str, str]]]] = None
) -> dict[str, list[str]]:
    """単位のキー（`unit_key`）ごとの、担当タスクの「タスク分解」の本文（依存の順）。補った単位は入らない。

    実装計画はまとめて 1 回で読み、1 度だけ解析する。本文が無いか、見出しが 2 つ以上あるタスクがあれば止める。
    `listing` を渡すと、その一覧のパスでコミットを読む（移行の前のコミットを移した後のパスで読む。#5484）。
    """
    held = [u for u in units if not u.supplemented]
    texts = tree.read_all(list(dict.fromkeys(u.plan for u in held)), listing)
    parsed = {path: task_bodies(text) if text is not None else {} for path, text in texts.items()}
    out: dict[str, list[str]] = {}
    for unit in held:
        bodies = parsed[unit.plan]
        lack = [f"Task {n}" for n in unit.tasks if n not in bodies]
        if lack:
            raise UnitsFileError(f"{unit.plan}: 単位 {unit.name} の {'、'.join(lack)} の本文が無い（コミット {tree.commit}）")
        found = [(n, bodies[n]) for n in unit.tasks]
        twice = [f"Task {n}" for n, body in found if body is None]
        if twice:
            raise UnitsFileError(f"{unit.plan}: 単位 {unit.name} の {'、'.join(twice)} の見出しが 2 つ以上ある（コミット {tree.commit}）")
        out[unit_key(unit.issue, unit.name)] = [body for _, body in found if body is not None]
    return out


# --- 結果の項目 ---------------------------------------------------------------------------------


def unit_items(report: Report) -> list[dict[str, Any]]:
    """単位ごとの `kind: unit`。省いた課題の単位は `file` が空で `lines` が null である。"""
    issue_of = {(f.path, t.id): t.issue for f in report.files for t in f.tasks}
    items = []
    for v in report.judgement.views:
        item = {key: list(value) if isinstance(value, tuple) else value for key, value in v._asdict().items()}
        del item["actual_lines"]
        item["after"] = [{"file": f, "unit": n, "reason": reason} for f, n, reason in v.after]
        # 省いた課題の単位はパスがどれも空だが、合成のタスクの課題は単位の課題と同じである
        item["tasks"] = [{"id": t, "issue": issue_of[(v.file, t)] if v.file else v.issues[0]} for t in v.tasks]
        items.append({"kind": "unit", **item})
    return items


def design_units_of(report: Report, head: str, branch: str, issues: Sequence[int], limits: ud.Limits) -> dict[str, Any]:
    """承認の記録の材料（結果の `outputs.design_units`）。`head` は確かめで読んだコミット、`branch` はスプリントブランチ。"""
    return {
        "head": head,
        "branch": branch,
        "issues": sorted(set(issues)),
        "handling": {str(n): {"handling": handling, "into": into} for n, (handling, into) in report.handlings.items()},
        "omitted": [f.issues[0] for f in report.files if f.whole],
        "limits": limits._asdict(),
        ud.CRITERIA_KEY: {str(n): count for n, count in report.criteria.items()},
        "units": unit_items(report),
    }


def stop_findings(report: Report) -> list[ud.Finding]:
    """止める理由の並び。規則の番号のほか、欠落は `missing`、タスクの食い違いは `tasks`、表の食い違いは `tables`。"""
    found = [ud.Finding("missing", "", f"#{issue} の単位のファイルが無い") for issue in report.missing]
    for gap in report.task_gaps:
        sides = (
            ("重なる番号", gap.duplicated),
            ("実装計画だけにある", gap.only_plan),
            ("単位のファイルだけにある", gap.only_units),
        )
        reason = "、".join(f"{label} {'・'.join(ids)}" for label, ids in sides if ids)
        found.append(ud.Finding("tasks", "", f"{gap.plan}: タスクが一致しない（{reason}）"))
    found += [
        ud.Finding("tables", "", f"{plan}: 表が単位のファイルと違う（ndf plan units render で書き直す）") for plan in report.stale_tables
    ]
    return [*report.judgement.violations, *found]


def split_items(report: Report) -> list[dict[str, Any]]:
    """分け方の案ごとの `kind: split`。"""
    return [
        {
            "kind": "split",
            "file": p.file,
            "unit": p.unit,
            "units": [{"name": u.name, "tasks": list(u.tasks), "after": [_edge_doc(e) for e in u.after]} for u in p.units],
            "resplit": list(p.resplit),
            "remaining": [f._asdict() for f in p.remaining],
            "repoint": [{"file": f, "unit": u, "issue": issue} for f, u, issue in p.repoint],
        }
        for p in report.judgement.proposals
    ]


def _edge_doc(edge: ud.Edge) -> dict[str, Any]:
    """単位のファイルの `after` の形。"""
    return {key: value for key, value in edge._asdict().items() if value is not None}


def _task_gap(plan: str, text: str, unit_file: ud.UnitFile) -> Optional[TaskGap]:
    """「タスク分解」の `### Task N` の番号と、単位のファイルのタスクの `id` の食い違い。無ければ None。"""
    numbers = review_units_decide.task_numbers(text)
    counts = Counter(numbers)
    ours = {int(t.id[1:]) for t in unit_file.tasks}
    duplicated, only_plan, only_units = (
        tuple(f"T{n}" for n in sorted(found))
        for found in ([n for n, count in counts.items() if count > 1], counts.keys() - ours, ours - counts.keys())
    )
    return TaskGap(plan, duplicated, only_plan, only_units) if duplicated or only_plan or only_units else None


def differs(a: ud.UnitFile, b: ud.UnitFile) -> bool:
    """パスと実際の行数を除いて、並びと中身が違うか。"""

    def bare(f: ud.UnitFile) -> ud.UnitFile:
        return f._replace(path="", units=tuple(u._replace(actual_lines=None) for u in f.units))

    return bare(a) != bare(b)


# --- 実装計画の表 -------------------------------------------------------------------------------


def render_tables(plan: str, views: Sequence[ud.View], file: Optional[str] = None) -> str:
    """実装計画の「レビューの単位」と「並列と直列」の表を書き直した全文（改行は LF）。

    `views` は全ファイルのユニットで、`file` のユニットだけを行にする（省けばすべて）。別のファイルのユニットは依存と並列の相手として
    名前に課題の番号を添える。置き換えるのは、列の見出しが生成する表のものを持つ表（下位の見出しより手前）だけで、前後の文と
    ほかの表は残す。その表が無ければ、セクションのほかの表と下位の見出しより手前（どちらも無ければ終わり）に足し、セクションが
    無ければ「タスク分解」の後（「並列と直列」は「レビューの単位」の後）に足す。
    """
    return _render(_newlines(plan), views, file)[0]


def _render(plan: str, views: Sequence[ud.View], file: Optional[str]) -> tuple[str, Optional[int]]:
    """`render_tables` の全文と、置き換えた「並列と直列」の表の見出しの行の番号（足したときは None）。"""
    mine = [v for v in views if file is None or v.file == file]
    text, _ = _put_table(
        plan,
        review_units_decide.UNITS_HEADING,
        review_units_decide.REQUIRED_COLUMNS,
        _markdown_table(_UNITS_HEAD, _unit_cells(mine, views)),
        review_units_decide.TASKS_HEADING,
    )
    return _put_table(
        text,
        _PARALLEL_TITLE,
        _PARALLEL_HEAD[:2],
        _markdown_table(_PARALLEL_HEAD, _parallel_rows(mine, views)),
        review_units_decide.UNITS_HEADING,
    )


def item_table(items: Sequence[Mapping[str, Any]]) -> list[str]:
    """`unit_items` の単位の、承認資料の表の行（「レビューの単位」の表から「実際の行数」の列を除いたもの）。

    別のファイルの依存先と、複数のファイルにある名前の単位は、名前にそのファイルの最小の課題の番号を添える。
    """
    issue = {(u["file"], u["name"]): min(u["issues"], default=0) for u in items}
    count = Counter(name for _, name in issue)

    def name(file: str, unit: str, other: bool = False, note: str = "") -> str:
        marked = other or count[unit] > 1
        notes = ([f"#{issue[(file, unit)]}"] if marked else []) + ([note] if note else [])
        return f"{unit}（{'。'.join(notes)}）" if notes else unit

    rows = [
        [
            name(u["file"], u["name"]),
            _JOIN.join(f"{t['id']}（#{t['issue']}）" for t in u["tasks"]),
            "・".join(u[ud.CRITERIA_KEY]) or _NONE,
            _NONE if u["lines"] is None else str(u["lines"]),
            str(u["order"]),
            _JOIN.join(name(a["file"], a["unit"], a["file"] != u["file"], a["reason"]) for a in u["after"]) or _NONE,
            str(u["merge"]),
        ]
        for u in items
    ]
    return _markdown_table(_UNITS_HEAD[:-1], rows)


def _newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _markdown_table(head: Sequence[str], rows: Sequence[Sequence[str]]) -> list[str]:
    lines = [head, ["---"] * len(head), *rows]
    return [inputs_decide.pipe_row([inputs_decide.cell(c) for c in row]) for row in lines]


_ISSUE_INDEX: list[Any] = [(), {}]
"""直前の `views` の写しとその索引（単位 → 最小の課題の番号）。表は行ごとに同じ `views` で `_namer` を呼ぶので、索引は表ごとに 1 回だけ作る。
同じ `views` かは、各単位が同じオブジェクトかで確かめる（呼び出し側が中身を差し替えても古い索引を使わない）。"""


def _namer(of: ud.View, views: Sequence[ud.View]):
    """`of` のファイルから見た単位の表記。別のファイルの単位は、そのファイルの最小の課題の番号を添える。"""
    snapshot, issue = _ISSUE_INDEX
    if len(snapshot) != len(views) or any(a is not b for a, b in zip(snapshot, views)):
        issue = {(v.file, v.name): min(v.issues, default=0) for v in views}
        _ISSUE_INDEX[:] = [tuple(views), issue]

    def name(key: tuple[str, str], note: str = "") -> str:
        notes = ([] if key[0] == of.file else [f"#{issue[key]}"]) + ([note] if note else [])
        return f"{key[1]}（{'。'.join(notes)}）" if notes else key[1]

    return name


def _unit_cells(mine: Sequence[ud.View], views: Sequence[ud.View]) -> list[list[str]]:
    rows = []
    for v in mine:
        name = _namer(v, views)
        criteria = sorted(v.criteria, key=lambda c: tuple(map(int, c.split(":"))))
        rows.append(
            [
                v.name,
                "Task " + "・".join(t.removeprefix("T") for t in v.tasks),
                "・".join(criteria) or _NONE,
                _NONE if v.lines is None else str(v.lines),
                str(v.order),
                _JOIN.join(name((f, n), reason) for f, n, reason in v.after) or _NONE,
                str(v.merge),
                "" if v.actual_lines is None else str(v.actual_lines),
            ]
        )
    return rows


def _closures(views: Sequence[ud.View]) -> dict[tuple[str, str], set[tuple[str, str]]]:
    """単位ごとの、間接を含む先に要る単位。"""
    direct = {(v.file, v.name): dict.fromkeys((f, n) for f, n, _ in v.after) for v in views}
    return {key: set(ud._needed_closure(key, direct)) for key in direct}


def _parallel_rows(mine: Sequence[ud.View], views: Sequence[ud.View]) -> list[list[str]]:
    """実行順ごとの 1 行。並列に進められるユニットは、どちらからも依存で届かず、触る範囲（`queue_decide.shared_hits`）が重ならないユニットである。

    計画を省いた課題の単位（`units_decide.single`。パスが空）は触るファイルが分からず直列に流すので、並列の相手にしない。
    """
    closure = _closures(views)
    rows = []
    for order in sorted({v.order for v in mine}):
        group = [v for v in mine if v.order == order]
        parallel, serial = [], []
        for v in group:
            name, key = _namer(v, views), (v.file, v.name)
            apart = ((o.file, o.name) for o in views if v.file and o.file and not queue_decide.shared_hits(v.touches, o.touches))
            others = [name(k) for k in apart if k != key and k not in closure[key] and key not in closure[k]]
            parallel.append(f"{v.name}: {_JOIN.join(others) or _NONE}")
            serial += [f"{name((f, n))} → {v.name}: {reason}" for f, n, reason in v.after]
        rows.append([str(order), _JOIN.join(v.name for v in group), "\n".join(parallel), "\n".join(serial) or _NONE])
    return rows


def _put_table(text: str, title: str, columns: Sequence[str], table: list[str], after: str) -> tuple[str, Optional[int]]:
    """`title` のセクションの、列の見出しに `columns` を持つ表を `table` にする。無ければ足す。

    置き換えたときは表の先頭の行の番号も返し、足したときは None を返す。
    """
    lines = text.split("\n")
    slot = review_units_decide.table_slot(text, title, columns)
    if slot is None:
        previous = review_units_decide.table_slot(text, after, ())
        return _add_block(lines, len(lines) if previous is None else previous.end, [f"## {title}", "", *table]), None
    if slot.table is None:
        return _add_block(lines, slot.at, table), None
    lines[slot.table.start : slot.table.stop] = table
    return "\n".join(lines), slot.table.start


def _add_block(lines: list[str], at: int, block: list[str]) -> str:
    """`at` の行の手前へ、前後を 1 行の空行で区切って `block` を足す。末尾は改行 1 つにする。"""
    before, rest = lines[:at], lines[at:]
    while before and not before[-1].strip():
        before.pop()
    return "\n".join([*before, *([""] if before else []), *block, "", *rest]).rstrip("\n") + "\n"
