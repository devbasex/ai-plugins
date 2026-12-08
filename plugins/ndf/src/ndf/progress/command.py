"""サブコマンド `ndf progress`: スプリントのステートマシンを作り、読み、conductor の操作で状態を変える。

ndf progress new <スプリント名> --mode <モード> --issues <番号>... [--pace <進め方>] [--disable <工程>=<理由>]...
                 [--requirements <要求と受け入れ条件の出力>] [--parent <親のステートマシンの ID>]
                 [--carry <中止したステートマシンの ID>]
ndf progress new <スプリント名> --loop <ループの名前> --parent <レーンのステートマシンの ID>
ndf progress show <ステートマシンの ID>
ndf progress disable|enable <ステートマシンの ID> <工程> --reason <理由>
ndf progress retry <ステートマシンの ID> <工程> --reason <理由> [--later reopen|keep]
ndf progress finish <ステートマシンの ID> <工程> --output <出力のファイル> --reason <理由> [--record-pr <番号>] [--no-release]
ndf progress check <ステートマシンの ID> <工程> --output <出力のファイル> [--no-release]
ndf progress cancel <ステートマシンの ID> --reason <理由>
ndf progress restore --from <バックアップ>
ndf progress docs-only --base <ベースブランチ> [--remote <リモート名>]
ndf progress gathered [--branch <スプリントブランチ>] [--remote <リモート名>]
ndf progress units run <ステートマシンの ID>   # 工程「実装」だけを流す（`ndf.progress.units_cli`）

`retry`・`finish`・`check` は引数の形だけをここに置き、`ndf.progress.gate.finishing` が受ける。

どのサブコマンドも今の位置（`--cwd`。既定はカレントディレクトリ）のリポジトリを対象にする。`--cwd` を指定したときは、結果の後続コマンド
（`next`・`routes` の `ndf progress` と `ndf answer`）にも同じ指定を足し、別の場所からそのまま打てるようにする。

結果は結果 JSON の 1 行で返す。このサブコマンドを打つのはレーンの conductor で、書く事象の書き手は conductor になる。
`check` だけは何も書かず、工程の出力を書いた supervisor が `finish` と同じ規則で確かめるために打つ。
工程を流す `next` と、承認ゲートの回答を書く `answer` は P1b（#3092）が足す。

`--loop` はレーンの開発ループの行（`kind: loop`）のステートマシンを作る。工程を持たないので、開発ループが止まった後に
`ndf progress next` を打つと完了になり、スプリントと同じ口（`Env.ended`）でレーンの行を終える。計画を止めたときは
スプリントと同じく `ndf progress cancel` で中止にする（#3558）。
"""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import functools
import subprocess
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

import sqlalchemy as sa

from ndf import contracts, identity
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.contracts import causes, facts, internal, result
from ndf.core import branch_strategy, durable, places
from ndf.progress import definition, model, requirements_stage, stages, store
from ndf.progress.settings_roots import declared_stages, ndf_settings, read_json, roots_once, settings_root
from ndf.testing import means

# 結果 JSON の tool の名前はサブコマンドの名前（パッケージの名前）と同じ
TOOL = __package__.rpartition(".")[2]
ACTOR = store.ACTOR
PROJECT_FILE = identity.FIXED_WORDS["ndf_settings_dir"] + "/project.json"
# プロジェクト MVV の設定（表 ndf-files の mvv。スプリントの文脈の mvv_ref の出所）
MVV_FILE = identity.FIXED_WORDS["ndf_settings_dir"] + "/" + facts.value("ndf-files", "mvv", "path")
# サブコマンド disable・enable が書く事象の種類
TOGGLE_KINDS = {"disable": "disabled", "enable": "enabled"}
# ステートマシンの作成の時点で済んでいる工程（要求と受け入れ条件）の終了の理由
DONE_AT_CREATION = "ステートマシンの作成の時点で済んでいる"
# 開発ループの行のステートマシンの定義（工程を持たない。モードの名前の代わりに置く）
LOOP_SNAPSHOT = stages.Snapshot(mode="loop", definition_version="1.0.0", sha256="", height=0, stages=())


# --- 保存先とリポジトリ ------------------------------------------------------------------


def store_root_of(cwd: Path) -> Path:
    return places.prepare(places.STATE, cwd)


# リポジトリの識別は下の層（`core.places`）が持つ。呼び出し元（`command.repo_id`）は今の名前で読む（#5300）
repo_id = places.repo_id


# --- 工程の定義の条件（`when`）の語のうち、ステートマシンの外（git の差分と設定のファイル・スプリントの文脈）から求める語 ---
# `ndf.progress.run` の `Env.facts` の既定（`facts_of`）。ステートマシンから求める語（`run.TABLE_FACTS`）はここに無い。


class FactUnknown(Exception):
    """工程の定義の条件（`when`）の語を、今の材料から求められない。"""

    def __init__(self, word: str) -> None:
        super().__init__(f"条件 {word} を求められない")
        self.word = word


DOC_FILES = ("**/*.md",)  # `.ndf/project.json` の `docs.files` を省いたときの文書のファイル
BEHAVIOR_DOCS: tuple[str, ...] = ()  # 同じく `docs.behavior`（振る舞いを決める文書。省けば無し）
# 差分の語（`diff_kinds` のキー）
DIFF_WORDS = contracts.schema_enum(model.NDF_SCHEMA, "/$defs/diff_word")


def diff_kinds(files: set[str], docs: set[str], behavior: set[str]) -> dict[str, bool]:
    """差分の語の値。振る舞いを決める文書は文書の部分集合。文書だけは、文書が 1 件以上でコードと振る舞いの文書が 0 件。"""
    code, behavior = files - docs, behavior & docs
    return {
        "code_in_diff": bool(code),
        "docs_only_diff": bool(files) and not code and not behavior,
        "behavior_docs_in_diff": bool(behavior),
    }


def _pathspecs(project: Mapping[str, Any], key: str, default: tuple[str, ...]) -> list[str]:
    """設定のパターン（根からのパス全体に当てる glob。`!` は前が当てたものを外す）を git の pathspec にする。"""
    value = definition.dig(project, "docs", key)
    patterns = value if isinstance(value, list) and all(isinstance(p, str) for p in value) else default
    return [f":(exclude,glob){p[1:]}" if p.startswith("!") else f":(glob){p}" for p in patterns]


def behavior_declared(cwd: Path) -> bool:
    """`.ndf/project.json` が `docs.behavior`（振る舞いを決める文書のパターンの並び）を定義しているか。"""
    value = definition.dig(ndf_settings(cwd, PROJECT_FILE), "docs", "behavior")
    return isinstance(value, list) and all(isinstance(p, str) for p in value)


def strategy(cwd: Path) -> branch_strategy.Strategy:
    """リポジトリの根のブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）。読めなければ `FactUnknown`。"""
    try:
        return branch_strategy.load(settings_root(cwd))
    except branch_strategy.StrategyError as exc:
        raise FactUnknown(f"ブランチ戦略の設定を読めない: {exc.reason}") from exc


def separate_production(cwd: Path) -> bool:
    """本番ブランチがベースブランチと別か（工程の条件 `prod_branch`。`trunk` では同じ）。"""
    got = strategy(cwd)
    return got.production != got.base


def _context_git_head(context: Mapping[str, Any], cwd: Path) -> tuple[Git, str]:
    """文脈の `worktree`（無ければ `cwd`）で打つ git と、文脈の `branch`（無ければ `HEAD`）の HEAD。"""
    return Git(Path(context.get("worktree") or cwd)), str(context.get("branch") or "HEAD")


# 工程の始まり（`base_refs_once` の中）で求めた起点: (作業場所, ベースブランチ) → 参照。範囲の外では None で、覚えない
_BASE_REFS: contextvars.ContextVar[Optional[dict[tuple[Optional[Path], str], str]]] = contextvars.ContextVar("base_refs", default=None)


@contextlib.contextmanager
def base_refs_once() -> Iterator[None]:
    """この中の `base_ref` は、同じ作業場所とベースブランチの起点を 1 回だけ求める（#3908 の r2-5）。

    工程の始まりは条件 `code_in_diff` の判定と既定のリファクタリングの組み立てで同じ起点を使う。範囲を工程の始まりに
    限り、設定（リモート名）が後で変わっても古い起点を使い続けない。
    """
    token = _BASE_REFS.set({})
    try:
        with roots_once():
            yield
    finally:
        _BASE_REFS.reset(token)


def base_ref(git: Git, base: str) -> str:
    """差分の起点の参照: 作業場所で `base` が読めればそのブランチ名、読めなければ `<リモート名>/<base>`（#3908）。

    工程の条件 `code_in_diff`（`_sprint_range`）とリファクタリングの既定の起動（`refactor_values`）が同じ起点を使い、
    `base_refs_once` の中では先に求めた起点を引き継ぐ（git を打ち直さない）。
    """
    held = _BASE_REFS.get()
    key = (git.cwd.resolve() if git.cwd is not None else None, base)
    if held is not None and key in held:
        return held[key]
    try:
        git.rev_parse(base)
        ref = base
    except GitError:
        # 手元に無いベースブランチは、取得し直したリモートの参照で見る
        ref = f"{git.remote()}/{base}"
    if held is not None:
        held[key] = ref
    return ref


def _sprint_range(context: Mapping[str, Any], cwd: Path) -> tuple[Git, str]:
    """スプリントブランチとベースブランチ（ブランチ戦略の設定のスプリントの PR のマージ先。手元に無ければ `<リモート名>/`）の分岐点からの範囲。"""
    base = strategy(cwd).pr_target("sprint")
    if base.startswith("-"):
        raise FactUnknown(f"差分を求められない: ベースブランチ {base} が - で始まる")
    git, head = _context_git_head(context, cwd)
    ref = base_ref(git, base)
    return git, f"{git.merge_base(ref, head)}...{head}"


def _diff_names(git: Git, rng: str, specs: list[str] | None) -> set[str]:
    """範囲の差分のパス。`specs` が `None` なら全体、空の並びなら空（`git diff` を打たない。打つと全体が返る）。

    改名は旧い名前と新しい名前の両方を出す（`--no-renames`。新しい名前だけだと、コードを `.md` へ改名した差分が文書だけになる）。
    """
    if specs is None:
        specs = []
    elif not specs:
        return set()
    return {p for p in git.run("diff", "--name-only", "--no-renames", "-z", rng, "--", *specs).split("\0") if p}


def range_diff_kinds(git: Git, rng: str, cwd: Path) -> dict[str, bool]:
    """範囲 `rng` の差分を、`.ndf/project.json` の `docs.files`・`docs.behavior`（省けば既定）で分ける。git が読めなければ `GitError`。"""
    project = ndf_settings(cwd, PROJECT_FILE)
    files = _diff_names(git, rng, None)
    docs = _diff_names(git, rng, _pathspecs(project, "files", DOC_FILES))
    return diff_kinds(files, docs, _diff_names(git, rng, _pathspecs(project, "behavior", BEHAVIOR_DOCS)))


def docs_only(git: Git, rng: str, cwd: Path) -> bool:
    """範囲の差分が文書だけか（工程の条件 `docs_only_diff` と同じ判定。#3617 の I8a）。"""
    return range_diff_kinds(git, rng, cwd)["docs_only_diff"]


def sprint_diff_kinds(context: Mapping[str, Any], cwd: Path) -> dict[str, bool]:
    """スプリントの差分を分ける（`range_diff_kinds`）。ブランチ戦略と `docs` の設定は、1 回だけ求めた同じ根から読む。"""
    try:
        with roots_once():
            git, rng = _sprint_range(context, cwd)
            return range_diff_kinds(git, rng, cwd)
    except GitError as exc:
        raise FactUnknown(f"差分を求められない: {exc}") from exc


def unreviewed_range(context: Mapping[str, Any], cwd: Path) -> tuple[Git, str, str]:
    """つなぎ目（文脈の `gathered` からスプリントブランチの HEAD まで）の範囲を確かめて返す（git・範囲 `<gathered>..<HEAD>`・`gathered`）。

    HEAD は文脈の `branch`（無ければ `HEAD`）で、git は文脈の `worktree`（無ければ `cwd`）で打つ。`gathered` がコミットとして
    読めない・worktree のブランチが文脈の `branch` と違う・`gathered` が HEAD の祖先でなければ `FactUnknown`。ベースブランチへ
    倒さない（倒すと、つなぎ目だけを読む工程が全差分を読む。#3879 構成要素 3）。
    """
    git, head = _context_git_head(context, cwd)
    try:
        gathered = git.rev_parse(str(context["gathered"]))
        checked = git.head_name()
        if "branch" in context and checked != head:
            raise FactUnknown(f"worktree のブランチ {checked} が文脈のブランチ {head} と違う")
        if not git.is_ancestor(gathered, head):
            raise FactUnknown(f"集めた時点 {gathered} が HEAD {git.rev_parse(head)} の祖先でない")
    except GitError as exc:
        raise FactUnknown(f"つなぎ目を求められない: {exc}") from exc
    return git, f"{gathered}..{head}", gathered


def code_in_unreviewed_diff(context: Mapping[str, Any], cwd: Path) -> bool:
    """つなぎ目にコードのファイルがあるか（工程の条件 `code_in_unreviewed_diff`）。

    文脈に `gathered` が無ければ真（`gathered` を書く前に始まったスプリントは、今のとおり差分の中身を問わずにレビューする）。
    手元の HEAD に加えて、レビューする PR の HEAD（リモートのスプリントブランチ）も見て、どちらかの `gathered` の後にコードが
    あれば真にする。cross-review はリモートと同期してからレビューするので、別の作業場所から push されたコードを手元の
    ブランチだけで見落として工程を飛ばさない（PR 3904 の指摘）。
    """
    if "gathered" not in context:
        return True
    git, rng, gathered = unreviewed_range(context, cwd)
    try:
        ranges = [rng, *_remote_unreviewed_range(git, context, gathered)]
        return any(range_diff_kinds(git, r, cwd)["code_in_diff"] for r in ranges)
    except GitError as exc:
        raise FactUnknown(f"つなぎ目の差分を求められない: {exc}") from exc


def _remote_unreviewed_range(git: Git, context: Mapping[str, Any], gathered: str) -> list[str]:
    """レビューする PR の HEAD（`<リモート>/<スプリントブランチ>`）までのつなぎ目。取得してから範囲 `<gathered>..<HEAD>` を返す。

    リモートを持たないリポジトリ（PR が無い）と detached HEAD（ブランチが決まらない）では手元の範囲だけを見るので空を返す。
    取得できない・`gathered` が HEAD の祖先でなければ `FactUnknown`（PR の中身を確かめずに工程を飛ばさない）。
    """
    name = str(context.get("branch") or git.head_name())
    if name == "HEAD" or not git.run("remote").split():
        return []
    far = git.remote()
    try:
        git.fetch_branch_or_raise(far, name)
    except GitError as exc:
        raise FactUnknown(f"レビューする PR の HEAD を取得できない: {exc}") from exc
    tip = git.rev_parse(f"refs/remotes/{far}/{name}")
    if not git.is_ancestor(gathered, tip):
        raise FactUnknown(f"集めた時点 {gathered} が {far}/{name} の HEAD {tip} の祖先でない")
    return [f"{gathered}..{tip}"]


def open_unit_prs(git: Git, remote: str, branch: str) -> list[int]:
    """マージ先が `branch` の開いた PR の番号（中身を問わずすべて数える。設計の PR は実装のフェーズの前にマージ済み）。テストが差し替える。"""
    return [n for n, _ in github.GitHub(git.remote_repo(remote), github.client()).open_heads(branch)]


def gathered_commit(cwd: Path, branch: str | None, remote: str | None) -> dict[str, Any]:
    """すべての単位の PR をスプリントブランチへマージした時点のコミット（文脈の `gathered`）を確かめて返す結果 JSON（#3879）。

    スプリントブランチ（`branch`。省けば `cwd` の worktree のブランチ）を `<remote>/<branch>` へ取得し、その HEAD を `gathered` にする。
    次のときは書かずに `precondition` で止まり、理由に直し方を書く: worktree が detached HEAD・worktree のブランチが `branch` と
    違う（祖先の確かめが別のブランチの HEAD に対して行われる。`unreviewed_range` と同じ確かめ）・マージ先が `branch` の開いた PR が
    1 つでもある・リモートが GitHub でない・`<remote>/<branch>` を取得できない（push していない）・worktree の HEAD が
    `<remote>/<branch>` を含まない（工程「コードレビュー」の `unreviewed_range` が祖先を確かめるため）。`branch` がスプリントの
    PR のマージ先と同じなら単位の PR は無いので、開いた PR を問わない（`pace: fast` の課題はベースブランチへ直接入る）。
    """
    git = Git(cwd)
    checked = git.head_name()
    name = branch if branch else checked
    far = remote if remote else git.remote()
    if name.startswith("-") or far.startswith("-"):
        return result.stopped(TOOL, "invalid", f"ブランチかリモートが - で始まる: {name!r} {far!r}")
    if checked == "HEAD":
        detail = "worktree が detached HEAD で、ブランチを決められない。git switch <スプリントブランチ> でチェックアウトしてから打つ"
        return result.stopped(TOOL, "precondition", detail)
    if checked != name:
        detail = f"worktree のブランチ {checked} が --branch の {name} と違う。{name} の worktree で打つか、git switch {name} でチェックアウトしてから打つ"
        return result.stopped(TOOL, "precondition", detail)
    try:
        target = strategy(cwd).pr_target("sprint")
    except FactUnknown:
        target = None
    if name != target:
        try:
            waiting = open_unit_prs(git, far, name)
        except GitError as exc:
            detail = f"マージ先が {name} の PR を読めない（{exc}）。GitHub のリポジトリを指すリモートを --remote で渡して打つ"
            return result.stopped(TOOL, "precondition", detail)
        if waiting:
            listed = "・".join(f"#{n}" for n in waiting)
            detail = f"マージ先が {name} の開いた PR が 1 つでもあれば止まる（{listed}）。マージするか閉じてから打つ"
            return result.stopped(TOOL, "precondition", detail)
    try:
        git.fetch_branch_or_raise(far, name)
    except GitError as exc:
        detail = f"{far} の {name} を取得できない（{exc}）。git push {far} {name} で push してから打つ"
        return result.stopped(TOOL, "precondition", detail)
    tip = git.rev_parse(f"refs/remotes/{far}/{name}")
    if not git.is_ancestor(tip, "HEAD"):
        detail = f"worktree の HEAD が {far}/{name}（{tip}）を含まない。git merge --ff-only {far}/{name} でマージしてから打つ"
        return result.stopped(TOOL, "precondition", detail)
    return result.result(TOOL, result.OK, f"集めた時点は {far}/{name} の {tip}", outputs={"gathered": tip})


def facts_of(words: tuple[str, ...], context: Mapping[str, Any], cwd: Path) -> dict[str, bool]:
    """工程の定義の条件（`when`）の語のうち、ステートマシンの外から求める語の値。求められない語は `FactUnknown`。"""
    kinds = functools.cache(lambda: sprint_diff_kinds(context, cwd))
    known: dict[str, Callable[[], bool]] = {
        **{w: (lambda w=w: kinds()[w]) for w in DIFF_WORDS},
        "code_in_unreviewed_diff": lambda: code_in_unreviewed_diff(context, cwd),
        # 古い工程の定義が持つ語（#4566 の決定 7。更新の前に作ったスプリントのために残す）
        "ci_declared": lambda: definition.dig(ndf_settings(cwd, PROJECT_FILE), "test", "ci", "only") is True,
        # テストを確かめる手段がある（#4566。既定の起動の組み立て `refactor_values` と同じ `means.decide` を通す）
        "tests_verifiable": lambda: means.decide(ndf_settings(cwd, PROJECT_FILE)).kind != means.Kind.NONE,
        "prod_branch": lambda: separate_production(cwd),
        "release_record": lambda: "product_version" in context,
        "design_pr": lambda: "design_pr" in context,
    }
    unknown = [w for w in words if w not in known]
    if unknown:
        raise FactUnknown(f"条件 {unknown[0]} を求める手段が無い")
    out = {}
    with roots_once():  # 語ごとに設定を読んでも、根は 1 回だけ求める
        for w in words:
            try:
                out[w] = known[w]()
            except FactUnknown as exc:
                raise FactUnknown(f"条件 {w} を求められない（{exc}）") from exc
    return out


# --- ステートマシンの読み書き ---------------------------------------------------------------------


class Current(NamedTuple):
    """同じ改訂で読んだステートマシンの状態の一組。"""

    rev: int  # 最新の改訂
    raw: dict[str, Any]  # 定義の文書
    snapshot: stages.Snapshot  # 定義の文書から組み立てた定義
    events: list[model.Event]  # 事象


def read_current(conn: Any, machine_id: str) -> Current:
    """ステートマシンの最新の改訂・定義の文書・定義・事象。ステートマシンが無ければ `model.Refused`。"""
    if store.read_machine(conn, machine_id) is None:
        raise model.Refused(f"ステートマシン {machine_id} は無い")
    rev, saved = store.read_definition(conn, machine_id)
    raw = internal.read_record(internal.STAGE_SNAPSHOT, saved)
    return Current(rev, raw, definition.with_current_optional_inputs(stages.snapshot_from(raw)), store.read_events(conn, machine_id))


def read_own_current(cwd: Path, machine_id: str) -> Current:
    """`cwd` のリポジトリのステートマシン `machine_id` を読むだけで読む（保存先を作らない。無ければ `store.StoreNotReady`）。

    ステートマシンが無い・別のリポジトリのものなら `model.Refused`。リポジトリの突き合わせは定義も事象も読む前に行い、
    拒否の文にどちらのリポジトリの識別も載せない（`NDF_PROGRESS_DB` で共有する DB でも所属を漏らさない）。"""
    root = store_root_of(cwd)
    with store.open_existing(store.default_url(root), root) as st, store.transaction(st) as conn:
        meta = store.read_machine(conn, machine_id)
        if meta is None:
            raise model.Refused(f"ステートマシン {machine_id} は無い")
        if meta["repo"] != repo_id(cwd):
            raise model.Refused(f"ステートマシン {machine_id} はこのリポジトリのものでない")
        return read_current(conn, machine_id)


# 追記の打ち直し（`requirements_stage` も使うので store が持つ）。呼び手は今の名前で読む
append_attempts, retrying_transaction = store.append_attempts, store.retrying_transaction


def _append(
    st: store.Store, machine_id: str, build: Callable[[int, stages.Snapshot, list[model.Event]], list[model.EventDraft]]
) -> list[int]:
    """今の改訂と事象を読み、`build` が作った下書きを追記する。番号がぶつかれば読み直して作り直す。"""

    def write(conn: Any) -> list[int]:
        rev, _, snap, events = read_current(conn, machine_id)
        drafts = build(rev, snap, events)
        return store.append_events(conn, machine_id, drafts, events[-1].seq if events else 0)

    return retrying_transaction(st, write)


def _row(stage: stages.StageDef, stage_progress: model.RowState | None) -> dict[str, Any]:
    """工程の定義（stage）と進捗の記録（stage_progress。まだ無ければ None）から表の 1 行を作る。"""
    state = stage_progress.state if stage_progress else None
    return {
        "stage": stage.name,
        "phase": stage.phase,
        "state": state,
        "label": model.label(state),
        "at": stage_progress.at.isoformat() if stage_progress and stage_progress.at else None,
        "reason": stage_progress.reason if stage_progress else None,
        "gates": [model.gate_label(st.gate) for st in stage.steps if st.gate],
        # finish の出力が要る文脈のキー（工程の定義の outputs。型は contracts/workflow/context.schema.json）
        "outputs": list(stage.outputs),
    }


def _rows(snap: stages.Snapshot, events: list[model.Event], rev: int) -> list[dict[str, Any]]:
    progress = model.fold(events, rev)
    return [_row(stage, progress.get(stage.name)) for stage in snap.stages]


# --- サブコマンド ------------------------------------------------------------------------------


def _new_drafts(snap: stages.Snapshot, enabled: dict[str, stages.Enablement], finished: list[tuple[str, str]]) -> list[model.EventDraft]:
    drafts = [model.EventDraft("created", ACTOR, s.name, rev=1) for s in snap.stages]
    for name, en in enabled.items():
        if not en.enabled:
            drafts.append(model.EventDraft("disabled", ACTOR, name, reason=en.reason, payload={"source": en.source}, rev=1))
    for name, output in finished:
        drafts.append(model.EventDraft("manual_finished", ACTOR, name, reason=DONE_AT_CREATION, payload={"output": output}, rev=1))
    return drafts


def mvv_ref(cwd: Path) -> str | None:
    """スプリントが参照する承認済みプロジェクト MVV の sha256（MVV の設定の versions の最後）。設定・承認が無ければ None。"""
    versions = ndf_settings(cwd, MVV_FILE).get("versions")
    last = versions[-1] if isinstance(versions, list) and versions and isinstance(versions[-1], dict) else {}
    sha = last.get("sha256")
    return sha if isinstance(sha, str) else None


class Carry(NamedTuple):
    """流し直しの写し元（`--carry`）。"""

    name: str  # 写し元のスプリント名
    repo: str  # 写し元のリポジトリの識別（`repo_id`）
    current: Current


def machine_context(current: Current) -> dict[str, Any]:
    """スプリントの文脈。作成の時点の値に、最新の改訂で工程が書いた出力（`outputs_recorded`）を順に重ねる。"""
    return stages.compose_context(current.raw["context"], stages.recorded_outputs(current.events, current.rev))


def note_checkout(st: store.Store, machine_id: str, cwd: Path) -> None:
    """この変更より前に作ったスプリントの工程の記録にチェックアウトの識別が無ければ、書き足す（`next`・`work`。#5300 の決定 5）。

    書き足すのは、保存先がこのチェックアウトの既定の SQLite（`NDF_PROGRESS_DB` を設定していない）のときだけ。この保存先は
    ほかの clone から書かれないので、そこにあるスプリントはこのチェックアウトで作ったものである。共有の保存先には元の
    チェックアウトを示す記録が無いので書き足さない。worktree のパスとブランチ名は別のホストの clone でも同じになりうるので
    根拠にしない。記録の形は作成（`_prepare_new`）と同じ文脈のキーで、どの工程にも属さない出力として書く。"""
    if not st.url == store.default_url(st.root) == f"{durable.SQLITE_PREFIX}{st.root / store.DB_NAME}":
        return
    try:  # 保存先が `cwd` のチェックアウトのものでなければ（別の clone・Git の外）、`cwd` の識別はこのスプリントの根拠にならない
        if places.resolve(places.STATE, cwd) != st.root:
            return
    except places.PlaceError:  # noqa: NDF401 外部コマンド: git の外は保存先を求められず、書き足さない
        return

    def write(conn: Any) -> list[int]:
        current = read_current(conn, machine_id)
        if model.is_terminal(model.table_state("sprint", current.events)) or places.CONTEXT_CHECKOUT in machine_context(current):
            return []
        outputs = {places.CONTEXT_CHECKOUT: places.checkout_id(cwd)}
        draft = model.EventDraft(stages.OUTPUTS_EVENT, ACTOR, payload={"outputs": outputs}, rev=current.rev)
        return store.append_events(conn, machine_id, [draft], current.events[-1].seq if current.events else 0)

    retrying_transaction(st, write)


def _read_carry(st: store.Store, machine_id: str) -> Carry:
    with store.transaction(st) as conn:
        current = read_current(conn, machine_id)
        meta = store.read_machine(conn, machine_id)
    assert meta is not None  # read_current が無いステートマシンを断る
    return Carry(meta["name"], meta["repo"], current)


def _check_carry(a: argparse.Namespace, carry: Carry, repo: str) -> dict[str, Any]:
    """`--carry` の写し元が中止済みで、名前が違い、同じリポジトリと課題番号のものか確かめ、写し元の文脈を返す。"""
    if model.table_state("sprint", carry.current.events) != "cancelled":
        raise definition.WorkflowDefError([f"--carry のステートマシンが中止されていない: {a.carry}"])
    if carry.name == a.name:
        raise definition.WorkflowDefError([f"流し直しは元と違う名前で作る（元の名前: {carry.name}）"])
    if carry.repo != repo:
        raise definition.WorkflowDefError([f"--carry のステートマシンのリポジトリ {carry.repo} が作る先 {repo} と違う"])
    source = machine_context(carry.current)
    if sorted(source["issues"]) != sorted(a.issues):
        raise definition.WorkflowDefError([f"--carry のステートマシンの issues {source['issues']} が --issues {a.issues} と違う"])
    return source


def _carried(a: argparse.Namespace, snap: stages.Snapshot, disables: Mapping[str, str], carry: Carry | None, repo: str) -> dict[str, Any]:
    """無効にした工程の定義の `outputs` のキーを、中止した写し元の文脈から取る。写せなければ `WorkflowDefError`。

    `optional_outputs` のキーは写し元にあれば写す。`--carry` を渡したら、写すキーが無くても写し元を確かめる（黙って受けない）。"""
    disabled = [s for s in snap.stages if s.name in disables]
    keyed = [(s.name, key) for s in disabled for key in s.outputs if key not in s.optional_outputs]
    if carry is None:
        if not keyed:
            return {}
        names = sorted({name for name, _ in keyed})
        raise definition.WorkflowDefError(
            [f"出力のキーを持つ工程を無効にするには --carry で中止したステートマシンを渡す: {', '.join(names)}"]
        )
    source = _check_carry(a, carry, repo)
    missing = [f"{name} の {key}" for name, key in keyed if key not in source]
    if missing:
        raise definition.WorkflowDefError([f"--carry のステートマシンの文脈に無い出力のキー: {', '.join(missing)}"])
    return {key: source[key] for s in disabled for key in s.outputs if key in source}


def _new_doc(snap: stages.Snapshot, context: dict[str, Any], enabled: Mapping[str, stages.Enablement]) -> dict[str, Any]:
    """保存する定義の改訂の文書。文脈も文書も核で今の形を確かめてから返す（形が違えば書かずに `InternalError`）。"""
    written = internal.write_record("context", context)
    enablement = {k: vars(v) for k, v in enabled.items()}
    return internal.write_record(internal.STAGE_SNAPSHOT, {**stages.snapshot_dict(snap), "context": written, "enablement": enablement})


def _prepare_new(
    a: argparse.Namespace, cwd: Path, snap: stages.Snapshot, carry: Carry | None = None, repo: str = ""
) -> tuple[dict[str, Any], list[model.EventDraft]]:
    """引数の --disable と文脈を確かめ、保存する定義の改訂の文書と最初の事象の下書きを作る。

    出力のキーを持つ工程を無効にしたら、そのキーを `carry`（`--carry` の中止したステートマシン）の文脈から写す。
    `--requirements` の要求仕様書は `cwd` のメインディレクトリから読む。"""
    disables = dict(item.split("=", 1) for item in a.disable)
    unknown = stages.unknown_stages(snap, disables)
    if unknown:
        raise definition.WorkflowDefError([f"--disable の工程がモード {a.mode} に無い: {', '.join(unknown)}"])
    enabled = stages.resolve_enabled(snap, None, declared_stages(cwd, PROJECT_FILE), disables)
    finished, docs = [], {}
    if a.requirements is not None:
        given = read_json(Path(a.requirements))
        finished, docs = requirements_stage.creation_finish(snap, a.requirements, given, cwd, a.issues)
    run_of = requirements_stage.context_run(machine_context(carry.current), a.carry) if carry else None
    context = {"issues": a.issues, "mode": a.mode, "pace": a.pace, "mvv_ref": mvv_ref(cwd), **_carried(a, snap, disables, carry, repo)}
    context.update({**docs, "run": run_of or requirements_stage.run_mark(model.machine_id("sprint", repo, a.name))})
    # チェックアウトの識別。人に聞く一覧（`ndf records issues propose`）が、このチェックアウトのスプリントかを照らす（#5300 の決定 5）
    context[places.CONTEXT_CHECKOUT] = places.checkout_id(cwd)
    errs = contracts.schema_errors(context, definition.CONTEXT)
    if errs:
        raise definition.WorkflowDefError([f"スプリントの文脈: {e}" for e in errs])
    return _new_doc(snap, context, enabled), _new_drafts(snap, enabled, finished)


def _loop_new(a: argparse.Namespace) -> tuple[stages.Snapshot, dict[str, Any], list[model.EventDraft]]:
    """開発ループの行のステートマシン（工程なし）。レーンの子にしか作れず、スプリントの引数とは混ぜない。"""
    mixed = [
        flag
        for flag, given in (
            ("--mode", a.mode),
            ("--issues", a.issues),
            ("--requirements", a.requirements),
            ("--disable", a.disable),
            ("--carry", a.carry),
        )
        if given
    ]
    if mixed:
        raise definition.WorkflowDefError([f"--loop は {', '.join(mixed)} と一緒に渡せない"])
    if a.parent is None:
        raise definition.WorkflowDefError(["--loop にはレーンのステートマシン（--parent）が要る"])
    return LOOP_SNAPSHOT, _new_doc(LOOP_SNAPSHOT, {"issues": []}, {}), []


def _sprint_new(
    a: argparse.Namespace, cwd: Path, st: store.Store, repo: str
) -> tuple[stages.Snapshot, dict[str, Any], list[model.EventDraft]]:
    snap = definition.load_definition(a.mode)
    carry = _read_carry(st, a.carry) if a.carry is not None else None
    doc, drafts = _prepare_new(a, cwd, snap, carry, repo)
    return snap, doc, drafts


def _cmd_new(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    # 引数の不足はリポジトリの識別（origin の URL を解く）より先に invalid で返す
    if a.loop is None and (a.mode is None or not a.issues):
        raise definition.WorkflowDefError(["--mode と --issues（開発ループの行なら --loop）を渡す"])
    if a.loop is not None:
        snap, doc, drafts = _loop_new(a)
        repo = repo_id(cwd)
    else:
        repo = repo_id(cwd)  # 写し元の確かめ（--carry）と保存で同じ識別子を使う
        with roots_once():  # 設定の読み出しと、要求仕様書を読むメインディレクトリの判定で、根を 1 回だけ求める
            snap, doc, drafts = _sprint_new(a, cwd, st, repo)
    with store.transaction(st) as conn:
        tid = store.create_machine(conn, ("sprint", repo, a.name), a.parent, doc, drafts)
        current = read_current(conn, tid)
    rows = _rows(snap, current.events, current.rev)
    off = [r["stage"] for r in rows if r["state"] == "disabled"]
    summary = f"ステートマシン {tid} を作った（{len(rows)} 行、無効 {len(off)} 行）"
    return result.result(TOOL, result.OK, summary, items=rows, metrics={"machine_id": tid, "rows": len(rows), "disabled": off})


def ratifies(ev: model.Event) -> bool:
    """事象が、起きたリリースの追認の回答か。"""
    return ev.draft.payload is not None and ev.draft.payload.get(model.AFTER_RELEASE) is True


def _cmd_show(a: argparse.Namespace, _cwd: Path, st: store.Store) -> dict[str, Any]:
    with store.transaction(st) as conn:
        current = read_current(conn, a.machine_id)
    rev, _, snap, events = current
    rows = _rows(snap, events, rev)
    whole = model.table_state("sprint", events)
    # 起きたリリースの追認の回答は、事前の承認と取り違えないように示す（#4520）
    history = [{**e.as_dict(), **({"note": "追認"} if ratifies(e) else {})} for e in events]
    metrics = {"machine_id": a.machine_id, "mode": snap.mode, "rev": rev, "state": whole, "history": history}
    metrics["run"] = requirements_stage.context_run(machine_context(current), a.machine_id)  # 手で確かめた結果を記録する担当が読む
    return result.result(
        TOOL, result.OK, f"ステートマシン {a.machine_id} は{model.label(whole)}（{len(rows)} 行）", items=rows, metrics=metrics
    )


def write_stage_event(a: argparse.Namespace, st: store.Store, kind: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    def build(rev: int, snap: stages.Snapshot, _events: list[model.Event]) -> list[model.EventDraft]:
        stage = snap.stage(a.stage)
        if kind == "disabled" and stage.gates:
            raise model.Refused(stages.gate_refusal(stage))
        return [model.EventDraft(kind, ACTOR, a.stage, reason=a.reason, payload=payload, rev=rev)]

    seqs = _append(st, a.machine_id, build)
    return result.result(
        TOOL,
        result.OK,
        f"ステートマシン {a.machine_id} の {a.stage} に {kind} を書いた",
        metrics={"machine_id": a.machine_id, "seqs": seqs},
    )


def _cmd_toggle(a: argparse.Namespace, _cwd: Path, st: store.Store) -> dict[str, Any]:
    return write_stage_event(a, st, TOGGLE_KINDS[a.action], None)


def _cmd_cancel(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    def build(rev: int, snap: stages.Snapshot, events: list[model.Event]) -> list[model.EventDraft]:
        folded = model.fold(events, rev)
        live = [s.name for s in snap.stages if s.name in folded and not model.is_terminal(folded[s.name].state)]
        drafts = [model.EventDraft("cancelled", ACTOR, name, reason=a.reason, rev=rev) for name in live]
        return [*drafts, model.EventDraft("cancelled", ACTOR, None, reason=a.reason, rev=rev)]

    with store.run_lock(st, a.machine_id):
        seqs = _append(st, a.machine_id, build)
    rows = len(seqs) - 1
    out = result.result(
        TOOL,
        result.OK,
        f"ステートマシン {a.machine_id} を中止した（中止にした行 {rows}）",
        metrics={"machine_id": a.machine_id, "cancelled_rows": rows},
    )
    if issue_docs is None:
        return out
    # 中止の事象を書いた後に、退避した文書の完全な削除を打つ。止まっても中止は取り消さない（#5300 の決定 5）
    warnings: list[str] = []
    return with_warnings(issue_docs.with_purge(out, st, cwd, a.machine_id, warnings), after=warnings)


def _cmd_restore(a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    root = store_root_of(cwd)
    url = store.default_url(root)
    retired = store.restore(url, root, Path(a.source))
    items = [{"restored": str(store.sqlite_path(url)), "from": a.source, "retired": str(retired)}]
    return result.result(TOOL, result.OK, f"ステートマシンの DB をバックアップ {a.source} から戻した", items=items)


def _cmd_docs_only(a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    """`base` のリモートの参照から HEAD までの差分が文書だけなら `not_applicable`、そうでなければ `ok`。git が読めなければ `precondition`。"""
    if not a.base or a.base.startswith("-"):
        return result.stopped(TOOL, "invalid", f"--base が空か - で始まる: {a.base!r}")
    try:
        git = Git(cwd)
        remote = a.remote if a.remote else git.remote()
        if remote.startswith("-"):
            return result.stopped(TOOL, "invalid", f"--remote が - で始まる: {remote!r}")
        rng = f"{remote}/{a.base}...HEAD"
        kinds = range_diff_kinds(git, rng, cwd)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"差分を読めない: {exc}")
    metrics = {k: int(v) for k, v in kinds.items()}
    if kinds["docs_only_diff"]:
        return result.stopped(TOOL, "not_applicable", f"{rng} の差分は文書だけ", metrics=metrics)
    return result.result(TOOL, result.OK, f"{rng} の差分は文書だけでない", metrics=metrics)


def _cmd_gathered(a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    try:
        return gathered_commit(cwd, a.branch, a.remote)
    except github.GitHubError as exc:
        return result.stopped(TOOL, "precondition", f"マージ先が {a.branch or 'HEAD のブランチ'} の PR を GitHub から読めない: {exc}")


Command = Callable[[argparse.Namespace, Path, store.Store], dict[str, Any]]


def _answer_commands(handlers: tuple[Command, ...]) -> dict[str, Command]:
    """止まった後に conductor が選ぶ手のサブコマンド。名前は回答の語彙（表 answers）の行で、`_cmd_<回答>` が受ける。"""
    out = {a: h for h in handlers for a in facts.ids(result.ANSWERS) if h.__name__ == f"_cmd_{a}"}
    if len(out) != len(handlers):
        raise LookupError(
            f"表 {result.ANSWERS} に無い回答のサブコマンド: {sorted({h.__name__ for h in handlers} - {h.__name__ for h in out.values()})}"
        )
    return out


COMMANDS: dict[str, Command] = {
    "new": _cmd_new,
    "show": _cmd_show,
    "disable": _cmd_toggle,
    "enable": _cmd_toggle,
    **_answer_commands((_cmd_cancel,)),
}


# --- エントリポイント --------------------------------------------------------------------------------


def _disable_item(value: str) -> str:
    name, sep, reason = value.partition("=")
    if not sep or not name.strip() or not reason.strip():
        raise argparse.ArgumentTypeError(f"--disable は <工程>=<理由> の形にする: {value}")
    return value


def add_cwd(parsers: Iterable[argparse.ArgumentParser]) -> None:
    """サブコマンドの解析器のすべてへ `--cwd`（対象のリポジトリの中の位置）を足す。`run_main` が受ける。"""
    for p in parsers:
        p.add_argument("--cwd", type=Path, default=None, help="対象のリポジトリの中の位置（既定はカレントディレクトリ）")


def add_stage_target(p: argparse.ArgumentParser, *, reason: bool = True) -> None:
    """工程を指すサブコマンドの共通の引数（machine_id・stage・--reason）を足す。run の answer も同じ形で受ける。

    reason が偽なら --reason を足さない（check のように何も書かないサブコマンド用）。
    """
    p.add_argument("machine_id")
    p.add_argument("stage", help="工程の名前（工程表の行名）")
    if reason:
        p.add_argument("--reason", required=True)


# `request-status` の `request_id` の説明（外のオーガナイザーが打つ時点と、結果の扱い）
REQUEST_ID_HELP = (
    "リリースのリクエストの id。ファイルでリクエストを受け取る外部オーガナイザーは、利用者にリクエストを表示する直前に "
    "`ndf progress request-status <リクエストの sprint_state> <リクエストの id> --cwd <リクエストを出したレーンのリポジトリ>` "
    "を実行する。並行開発の計画で受け取ったリクエストでは実行しない。成功して metrics.valid が true のときだけ表示する。"
    "false ならリクエストを破棄する。コマンドが失敗した場合は表示せずに再試行する"
)


# 下位の命令を足す関数（`run.add_driving`。P1a は P1b を読めないので、呼び出し元が渡す）
AddSubcommands = Callable[["argparse._SubParsersAction[argparse.ArgumentParser]"], None]


def _add_stage_writes(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """工程の状態を手で書くサブコマンド（retry・finish）と、finish と同じ規則で確かめる check の引数。"""
    retry = sub.add_parser("retry", help="工程に retry を書く")
    add_stage_target(retry)
    retry.add_argument(
        "--later",
        choices=("reopen", "keep"),
        help="終了した工程では必須。reopen は後ろの工程も開き直し、keep は指定した工程だけを開き直す。失敗した工程の打ち直しには指定できない",
    )
    retry.add_argument(
        "--carry", action="store_true", help="会話で受けた設計 PR の回答のファイルを工程の状態へ読み込む（失敗した工程の打ち直しだけ）"
    )
    finish = sub.add_parser("finish", help="工程に finish を書く")
    add_stage_target(finish)
    finish.add_argument("--output", required=True, help="工程の出力の規約に合う JSON のファイル")
    finish.add_argument("--record-pr", type=int, help="デプロイの工程のリリース記録を持つ PR（省けば文脈の release_pr か pr）")
    check = sub.add_parser("check", help="工程の出力を finish と同じ規則で確かめる（書かない）")
    add_stage_target(check, reason=False)
    check.add_argument("--output", required=True, help="確かめる工程の出力の JSON のファイル")
    check.set_defaults(record_pr=None)
    finish.add_argument("--no-release", action="store_true", help="デプロイの工程をリリースしないで終える（デプロイなしの記録が要る）")
    check.add_argument(
        "--no-release", action="store_true", help="リリースしない場合の出力形式を検査する。デプロイなしの記録は `finish` で確かめる"
    )


def parser(driving: Optional[AddSubcommands] = None, extra: Iterable[AddSubcommands] = ()) -> argparse.ArgumentParser:
    """`driving` は工程を流すサブコマンドの引数を足す関数。受けるのは gate.entry で、ここでは規約の生成の入力に載せるだけ。
    `driving` の分には `--cwd` を足す。`extra` は、上の層が持つサブコマンドを並びへ足す関数（`units_cli.add_parsers`）で、
    `--cwd` は自分で足す。"""
    ap = argparse.ArgumentParser(prog=f"ndf {TOOL}", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="action", required=True)
    new = sub.add_parser("new", help="スプリントのステートマシンを作る")
    new.add_argument("name", help="スプリント名")
    new.add_argument("--mode")
    new.add_argument("--issues", type=int, nargs="+")
    new.add_argument("--loop", help="開発ループの行のステートマシンを作る（工程なし。ループの名前）")
    new.add_argument("--pace", default="normal")
    new.add_argument("--disable", type=_disable_item, action="append", default=[], help="<工程>=<理由>")
    new.add_argument("--requirements", help="要求と受け入れ条件の出力（工程の出力の規約に合う JSON）")
    new.add_argument("--parent", help="親のステートマシン（レーンのステートマシン）の ID")
    new.add_argument("--carry", help="無効にした工程の出力のキーを、中止したこのステートマシンの文脈から写す")
    sub.add_parser("show", help="ステートマシンを表示する").add_argument("machine_id")
    for name in ("disable", "enable"):
        add_stage_target(sub.add_parser(name, help=f"工程に {name} を書く"))
    _add_stage_writes(sub)
    asking = sub.add_parser("question", help="承認ゲートの工程の質問・承認資料・回答のコマンドを作る")
    add_stage_target(asking, reason=False)
    asking.add_argument("--pr", type=int, help="設計承認ゲートの対象の PR（文脈に design_pr が無いとき）")
    status = sub.add_parser("request-status", help="リリースのリクエストの ID が今の質問のものかを返す（書かない）")
    status.add_argument("machine_id", help="リリースのリクエストの sprint_state")
    status.add_argument("request_id", help=REQUEST_ID_HELP)
    cancel = sub.add_parser("cancel", help="ステートマシンを中止する")
    cancel.add_argument("machine_id")
    cancel.add_argument("--reason", required=True)
    sub.add_parser("restore", help="バックアップからステートマシンの DB を戻す").add_argument("--from", dest="source", required=True)
    docs = sub.add_parser("docs-only", help="ベースブランチからの差分が文書だけかを返す")
    docs.add_argument("--base", required=True, help="ベースブランチ")
    docs.add_argument("--remote", help="リモート名（省けば worktree の設定の remote か既定）")
    gathered = sub.add_parser(
        "gathered", help="単位の PR をすべて集めた時点のスプリントブランチのコミットを返す（工程「実装」の出力 gathered）"
    )
    gathered.add_argument("--branch", help="スプリントブランチ（省けば worktree のブランチ）")
    gathered.add_argument("--remote", help="リモート名（省けば worktree の設定の remote か既定）")
    if driving is not None:
        driving(sub)
    sub.add_parser("reread", help="承認の前の確認をやり直し、承認ゲートの待ちを出し直す").add_argument("machine_id")
    # 受けるのは gate.entry
    requirements_stage.add_parser(sub.add_parser(requirements_stage.ACTION, help="要求仕様書を記録と照らして worktree へ移す"))
    add_cwd(sub.choices.values())
    for add in extra:
        add(sub)
    return ap


class MigrationDrive(Protocol):
    """移行の計画を見る 1 回の駆動（`run.Drive` が満たす）。`st` と `machine_id` は計画の承認の読み出しと返すコマンドの `--machine` に、
    `scans` は作業場所ごとに読んだ計画（1 回の駆動で 1 回だけ読む）に、`warnings` は結果に載せる警告に使う。"""

    st: store.Store
    machine_id: str
    cwd: Path
    scans: dict[Path, Any]
    warnings: list[str]


class IssueDocs(Protocol):
    """Issue の文書の移行と片付け（`ndf.domains.records.issues_entry` が満たす。#5300 の決定 3・5）。progress は上の層の domains を
    読めないので、一番上のエントリポイントが `set_issue_docs` で差し込む。差し込まれていなければ移行も片付けもしない。"""

    def drive_entry(self, st: store.Store, cwd: Path, warnings: list[str]) -> bool: ...
    def migration_move(self, tool: str, context: Mapping[str, Any], action: str, drive: MigrationDrive) -> Optional[dict[str, Any]]: ...
    def with_purge(
        self, out: dict[str, Any], st: store.Store, cwd: Path, machine_id: str, warnings: list[str], *, launched: bool = False
    ) -> dict[str, Any]: ...
    def unsent_migration(self, git: Git, root: Path, tip: str) -> bool: ...
    def collecting(self) -> contextlib.AbstractContextManager[Callable[[], None]]: ...
    def migration_pairs(self, root: Path) -> tuple[tuple[str, str], ...]: ...
    def relink(
        self, docs: Mapping[str, str], pairs: Sequence[tuple[str, str]], existing: Iterable[str], pointed: Optional[dict[str, set[str]]]
    ) -> dict[str, str]: ...
    def migration_commits(self, git: Git, root: Path, tip: str, head: str) -> tuple[list[str], list[str]]: ...
    def raw_blobs(self, git: Git, bodies: Sequence[bytes]) -> list[str]: ...
    def link_targets(self, base: str, text: str) -> set[str]: ...


issue_docs: Optional[IssueDocs] = None


def set_issue_docs(docs: Optional[IssueDocs]) -> None:
    """Issue の文書の移行と片付けを差し込む（一番上のエントリポイントが起動時に 1 回呼ぶ）。"""
    global issue_docs
    issue_docs = docs


def with_warnings(out: dict[str, Any], before: Sequence[str] = (), after: Sequence[str] = ()) -> dict[str, Any]:
    """結果の `warnings` の前に `before`、後ろに `after` を足す。足すものが無ければ結果に触れない。"""
    if before or after:
        out["warnings"] = [*before, *(out["warnings"] if "warnings" in out else []), *after]
    return out


def prepare_checkout_store(cwd: Path) -> tuple[Path, str]:
    """チェックアウトの保存先を求めて用意し、（用意した保存先, ステートマシンの DB の URL）を返す。"""
    root = store_root_of(cwd)
    url = store.default_url(root)
    store.sqlite_path(url)  # 受けない URL の形は、保存先を用意する前に断る
    ready = durable.prepare_store(root, datetime.now(UTC))
    return ready.root, url


def with_store(cwd: Path, handler: Command, a: argparse.Namespace) -> dict[str, Any]:
    """チェックアウトの保存先のステートマシンの DB を開いて `handler` を打ち、DB を開いた間の警告を結果の後ろへ足す。"""
    root, url = prepare_checkout_store(cwd)
    with store.open_store(url, root) as st:
        return with_warnings(handler(a, cwd, st), after=st.warnings)


def _dispatch(a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
    if a.action == "restore":
        return _cmd_restore(a, cwd)
    if a.action == "docs-only":
        return _cmd_docs_only(a, cwd)
    if a.action == "gathered":
        return _cmd_gathered(a, cwd)
    return with_store(cwd, COMMANDS[a.action], a)


# 停止理由へ変換する例外の種類（main が受け、stopped_from が理由へ変える）
STOPPABLE = (
    model.Refused,
    durable.StoreStopped,
    internal.InternalError,
    contracts.ContractError,
    GitError,
    identity.IdentityError,
    places.PlaceError,
    subprocess.CalledProcessError,
    sa.exc.SQLAlchemyError,
)


def stopped_db(tool: str, exc: Exception) -> dict[str, Any]:
    """store が包み直さなかった DB の誤りの止まった結果。本文は SQL・値・接続先を含みうるので種類の名前だけを出す。"""
    return result.stopped(tool, store.StoreUnreachable.kind, f"ステートマシンの DB を使えない: {type(exc).__name__}")


def stopped_refused(tool: str, exc: model.Refused) -> dict[str, Any]:
    """断った操作の止まった結果。既にあるステートマシンの id があれば metrics へ載せる。"""
    metrics = {"current_id": exc.current_id} if exc.current_id else {}
    return result.stopped(tool, "refused", exc.reason, metrics=metrics)


def _workflow_def_error(exc: definition.WorkflowDefError) -> dict[str, Any]:
    return result.stopped(TOOL, "invalid", str(exc), items=[{"error": e} for e in exc.errors])


def _cause_only(cause: str) -> Callable[[Exception], dict[str, Any]]:
    """付加情報を持たず、停止理由の語だけが決まる例外の変換。"""
    return lambda exc: result.stopped(TOOL, cause, str(exc))


# 例外の種類 → 止まった結果への変換（前から引く）
_STOPPED_FROM: tuple[tuple[type[Exception], Callable[[Any], dict[str, Any]]], ...] = (
    (sa.exc.SQLAlchemyError, functools.partial(stopped_db, TOOL)),
    (model.Refused, functools.partial(stopped_refused, TOOL)),
    (durable.StoreStopped, lambda exc: exc.stopped(TOOL)),
    (internal.InternalError, lambda exc: result.stopped(TOOL, exc.kind, str(exc))),
    # WorkflowDefError は ContractError の子なので、理由の語だけの行より前で受ける
    (definition.WorkflowDefError, _workflow_def_error),
    (contracts.ContractError, _cause_only("invalid")),
    (GitError, _cause_only("invalid")),
    (identity.IdentityError, _cause_only("config_broken")),
    (places.PlaceError, lambda exc: result.stopped(TOOL, exc.kind, exc.detail)),
)


def stopped_from(exc: Exception) -> dict[str, Any]:
    """STOPPABLE の種類を受け、結果 JSON の停止理由にする。表に無い種類は CalledProcessError。"""
    for kind, convert in _STOPPED_FROM:
        if isinstance(exc, kind):
            return convert(exc)
    return result.stopped(TOOL, "precondition", f"git の中で打つ（チェックアウトの保存先を求められない）: {exc}")


def _target_cwd(a: argparse.Namespace) -> Path:
    """対象の位置。`--cwd` があれば絶対パスにし、無ければカレントディレクトリ。"""
    cwd = getattr(a, "cwd", None)  # `--cwd` を持たない解析器（`ndf answer`）もここを通る
    return cwd.resolve() if cwd else Path.cwd()


def run_main(ap: argparse.ArgumentParser, dispatch: Callable[[argparse.Namespace, Path], dict[str, Any]], argv: list[str]) -> int:
    """引数を読んで `dispatch` を打ち、結果 JSON を出す。STOPPABLE の例外は停止理由にする。"""
    try:
        a = ap.parse_args(argv)
    except SystemExit as exc:
        # 使い方の誤りは argparse が標準エラーへ書いた。--help は 0
        return causes.exit_code("invalid") if exc.code else 0
    with contextlib.nullcontext(lambda: None) if issue_docs is None else issue_docs.collecting() as drop_reports:
        try:
            out = dispatch(a, _target_cwd(a))
            carried = True
        except STOPPABLE as exc:
            # 工程が例外で止まった結果は、エントリポイントが読んだ報告の警告を持たないので、報告を消さずに次の next・work へ残す
            out, carried = stopped_from(exc), False
        if getattr(a, "cwd", None) is not None:
            result.carry_cwd(out, _target_cwd(a), (TOOL, "answer"))
        code, delivered = result.emit_delivered(out)
        if delivered and carried:  # 背景の削除の報告は、結果に載せて出し終えた分だけ消す（#5300 の決定 5）
            drop_reports()
        return code


def main(argv: list[str], driving: Optional[AddSubcommands] = None, extra: Iterable[AddSubcommands] = ()) -> int:
    return run_main(parser(driving, extra), _dispatch, argv)
