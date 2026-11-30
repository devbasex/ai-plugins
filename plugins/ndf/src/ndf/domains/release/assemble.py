"""リリースブランチを組み立て、リリースの PR を作る（GitHub Actions の workflow が打つ）。承認資料の材料もここで組む（`collect`）。

手順（`assemble`）:

1. 設定のリリースの形を確かめる（扱わない形は止まる。I1）。範囲の取り方をリリース方式から決める（`since_decide.kind_of`）
2. リモートの本番ブランチ（とベースブランチ）を取得し、範囲の終点を決める。`release_branch` は本番ブランチの HEAD へ選んだ
   スプリント（`--units`）を集めた先頭、`trunk` は本番ブランチの HEAD、`merge_base_branch` はベースブランチの HEAD
3. 範囲の起点を決め（`trunk`・`release_branch` はバージョンの単位ごとの前のリリースの起点）、変わったファイルからバージョンを上げる
   単位と次のバージョンを決める。上げるものが無ければ何もせずに `not_applicable`
4. 含む PR の本文・コミット・変えたファイルを読み、PR を単位ごとに振り分けて変更点のブロックを組み（`notes_decide`）、伏せ字の
   検査に通す。本文を読めなければ `GitHubError`、提示のコメントの形が上限を超えれば `TooLong` で、何も書かずに止まる（I2）
5. 範囲の終点から書式の名前のリリースブランチを作り、保存先のアダプターでバージョンを書き、設定の手順（トークン消費の記録など）を
   流す。CHANGELOG は書かない（I6）
6. 1 つのコミット（含む PR・単位ごとの PR・全単位の変更点の SHA-256 の行）にしてリモートへ送り、リリースの PR（本番は本番
   ブランチ宛て、開発版はベースブランチ宛て）を作り、変更点のブロックを載せた承認資料を PR の本文に書く

バージョンアップの PR を作らないリリース方式（`production_pr`・版数を持たない `merge_base_branch`）では組み立てず `NoReleasePr`。
ブランチの名前のバージョンは、バージョンを上げる単位のうち `--plugin` で渡したもの（省けば単位の順の先頭）のバージョンである。

本番のリリースは、本番ブランチ宛ての別のリリースの PR（head がリリースブランチの書式に合うかベースブランチ）が開いている
間は組まずに `ReleaseOpen` で止まる（#2441）。リモート名は `Target.remote` だけを使う（I8）。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.adapters import git as git_mod
from ndf.adapters.github import PER_PAGE, GitHub, text_of
from ndf.adapters.publish import Publisher
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import (
    changes_decide,
    forms_decide,
    gather,
    included_decide,
    materials_decide,
    names_decide,
    notes_decide,
    record_decide,
    route_decide,
    since_decide,
    units,
    version_decide,
)
from ndf.domains.release import ndf_settings as decl_mod
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.since_decide import SpanKind


class NothingToRelease(Exception):
    """バージョンを上げる単位が無い。"""


class NoReleasePr(Exception):
    """設定のリリース方式はバージョンアップの PR を作らない（`production_pr`・版数を持たない `merge_base_branch`）。"""


class ReleaseOpen(Exception):
    """本番ブランチ宛ての別のリリースの PR が開いている（閉じるまで組まない）。"""


class AssembleError(Exception):
    """組み立ての前提が無い（ブランチが既にある・名前の単位が上げる対象に無い・引数が足りない）。"""


class TooLong(AssembleError):
    """変更点を載せた承認資料を提示のコメントの形にすると、長さの上限を超える。`excess` は超えた文字数、`items` は PR ごとに
    変更点へ入る文字数（`{"kind": "pull", "number", "chars"}`。大きい順）で、直す先を示す。"""

    def __init__(self, excess: int, items: list[dict]) -> None:
        super().__init__(
            f"変更点を載せた承認資料が提示のコメントの上限を {excess} 文字超える"
            "（items の chars の大きい PR から、本文の利用者向けの変化と移行の手順を縮めて打ち直す）"
        )
        self.excess = excess
        self.items = items


# `release_branch` の設定で `--units` が空のときの文言
_UNITS_REQUIRED = "release_branch の設定では --units に集めるスプリントブランチを渡す"
# 承認資料のチャネル → 設定の `channels` の行の名前
_CHANNEL_NAMES = {version_decide.PRODUCTION: "stable", version_decide.DEV: "dev"}


@dataclass(frozen=True)
class Target:
    """組み立ての指定。`units` は `release_branch` で集めるスプリントブランチ、`pr` は `production_pr` の本番の PR。"""

    channel: str
    level: str
    base: str
    production: str
    remote: str
    plugin: Optional[str] = None
    units: tuple[str, ...] = ()
    pr: Optional[int] = None

    @property
    def is_production(self) -> bool:
        """本番のリリースか。"""
        return self.channel == version_decide.PRODUCTION

    @property
    def pr_base(self) -> str:
        """リリースの PR のマージ先（本番は本番ブランチ、開発版はベースブランチ）。"""
        return self.production if self.is_production else self.base

    def ref(self, name: str) -> str:
        """リモートのブランチの参照（`<remote>/<name>`）。"""
        return f"{self.remote}/{name}"

    def required_units(self) -> tuple[str, ...]:
        """`release_branch` の設定で集めるスプリントブランチ。空なら `AssembleError`。"""
        if not self.units:
            raise AssembleError(_UNITS_REQUIRED)
        return self.units


@dataclass(frozen=True)
class Built:
    """組み立ての結果。"""

    branch: str
    version: str
    pr: int
    url: str
    facts: materials_decide.Facts


@dataclass(frozen=True)
class _Setting:
    """1 回の実行で設定から決めたもの。"""

    strategy: Strategy
    kind: SpanKind
    form: forms_decide.Form
    formats: names_decide.NameFormats
    versioned: bool


def _require_channel(strategy: Strategy, channel: str) -> None:
    """チャネル `channel` が設定の `channels` で使えなければ `AssembleError`（本番は `stable`、開発版は `dev` の行が要る）。"""
    name = _CHANNEL_NAMES[channel]
    if not any(row["name"] == name for row in strategy.section["channels"]):
        raise AssembleError(f"設定の channels に {name} の行が無く、チャネル {channel} のリリースは組めない")


def _setting(strategy: Strategy) -> _Setting:
    release = strategy.section["release"]
    form = forms_decide.form_of(release["form"])
    return _Setting(strategy, since_decide.kind_of(strategy), form, names_decide.formats_of(release), route_decide.route_of(strategy).bump)


def _provisional(formats: names_decide.NameFormats) -> str:
    """単位を集める前に件名へ書く仮のリリースブランチの名前（承認資料の材料を読むときだけ使う）。"""
    return formats.branch_of(store_mod.INITIAL)


def _span(repo_git: git_mod.Git, target: Target, kind: SpanKind, hub: GitHub) -> tuple[str, Optional[str]]:
    """要るブランチを取得し、範囲の終点と（`pr` の取り方では）本番ブランチとの分岐点を返す。`units` は呼び手が組む。"""
    gather.fetch(repo_git, target.remote, target.production)
    if kind == SpanKind.BASE:
        gather.fetch(repo_git, target.remote, target.base)
        return target.ref(target.base), None
    if kind == SpanKind.TRUNK:
        return target.ref(target.production), None
    if kind == SpanKind.UNITS:
        raise AssembleError(_UNITS_REQUIRED)
    if target.pr is None:
        raise AssembleError("本番の PR が承認の対象の設定（production_pr）では --pr に本番の PR の番号を渡す")
    pull = hub.pull(target.pr)
    if pull.base_ref != target.production:
        raise AssembleError(f"#{target.pr} は本番ブランチ {target.production} 宛てでない（{pull.base_ref}）")
    head = target.ref(f"pull/{target.pr}")
    done = repo_git.fetch(target.remote, f"+refs/pull/{target.pr}/head:refs/remotes/{head}")
    if done.returncode != 0:
        raise git_mod.GitError(f"{target.remote} の #{target.pr} の先頭を取得できない: {done.stderr.strip()}")
    return head, repo_git.merge_base(target.ref(target.production), head)


@contextmanager
def _units_errors() -> Iterator[None]:
    """スプリントブランチを集める失敗（`units.UnitsError`）を `AssembleError` にする。"""
    try:
        yield
    except units.UnitsError as exc:
        raise AssembleError(str(exc)) from None


def _select_branch_unit(planned: Sequence[version_decide.Planned], unit_name: Optional[str]) -> version_decide.Planned:
    """リリースブランチの名前のバージョンを決める単位の計画（`unit_name` が None なら単位の順の先頭）。"""
    if unit_name is None:
        return planned[0]
    hit = [p for p in planned if p.plugin == unit_name]
    if not hit:
        raise AssembleError(f"{unit_name} はバージョンを上げる対象に無い（上げるもの: {', '.join(p.plugin for p in planned)}）")
    return hit[0]


def open_releases(hub: GitHub, target: Target, formats: names_decide.NameFormats) -> list[int]:
    """本番ブランチ宛ての開いているリリースの PR（head がリリースブランチの書式に合うかベースブランチ）の番号。

    1 ページ（`PER_PAGE` 件）で読み切れなければ、確かめられないとして `AssembleError`。
    """
    rows = hub.rest("GET", f"/repos/{hub.repo}/pulls", params={"state": "open", "base": target.production, "per_page": PER_PAGE})
    found = rows if isinstance(rows, list) else []
    if len(found) >= PER_PAGE:
        raise AssembleError(f"{target.production} 宛ての開いている PR が {PER_PAGE} 件以上あり、リリースの PR の有無を確かめられない")
    heads = [(int(r["number"]), text_of(r["head"]["ref"])) for r in found if isinstance(r, dict)]
    return sorted(n for n, ref in heads if formats.is_release_branch(ref) or (ref == target.base and target.base != target.production))


def _write(root: Path, decl: decl_mod.NdfSettings, read: _Read) -> list[str]:
    """保存先でバージョンを書き、設定の手順を流す。書き換えてよいパスの前置き（保存先の `paths()`・書いたファイル・流した手順の
    `writes`）を返す。CHANGELOG は書かず、書いてよいパスにも足さない（変更点は PR の本文が持つ。I6）。"""
    facts, store = read.facts, read.store
    by_name = {u.name: u for u in store.units()}
    allowed = set(store.paths())
    for p in facts.planned:
        allowed.update(store.write(by_name[p.plugin], p.next))
    for step in decl.for_stage(facts.channel):
        decl_mod.run_step(root, step, facts.planned[0].next)
        allowed.update(step.writes)
    return sorted(allowed)


def _outside(changed: Sequence[str], allowed: Sequence[str]) -> list[str]:
    """変わったパスのうち、書き換えてよいパス（そのパスか、その下のパス）のどれにも当たらないもの。"""
    return [c for c in changed if not any(c == a or c.startswith(f"{a.rstrip('/')}/") for a in allowed)]


def _commit_and_push(repo_git: git_mod.Git, remote: str, branch: str, message: str, allowed: Sequence[str]) -> str:
    """1 つのコミットにしてリモートへ送る。書き換えたファイルが無ければ空のコミットにする（保存先 `tag` で手順が何も書かないとき）。

    書き換えてよいパスの外が変わっていれば、コミットせずに `AssembleError`（設定の手順が申告せずに書いたファイルを送らない）。"""
    stray = _outside(repo_git.status_paths(), allowed)
    if stray:
        raise AssembleError(
            f"書き換えてよいパス（保存先・手順の writes）の外が変わった: {', '.join(stray)}"
            "（リリースの設定の手順の writes に申告するか、手順が書かないようにする）"
        )
    repo_git.run("add", "--all")
    repo_git.run("commit", "--quiet", "--allow-empty", "-m", message)
    repo_git.run("push", "--quiet", "--", remote, f"HEAD:refs/heads/{branch}")
    return repo_git.rev_parse("HEAD")


def _open_pr(hub: GitHub, publisher: Publisher, branch: str, base: str, title: str, body: str) -> tuple[int, str]:
    """PR を作り、本文を書く。変更点のブロックの内側は打つ環境に依らない規則で検査する（SHA-256 を求めた文字列と同じにする）。

    publisher は変更点の伏せ字の検査で使ったものを受け取り、公開範囲の照会の結果を使い回す（GitHub への照会を増やさない）。
    """
    made = hub.rest("POST", f"/repos/{hub.repo}/pulls", {"title": title, "head": branch, "base": base, "body": ""})
    number = int(made["number"])
    publisher.edit_body(number, body, steady=notes_decide.inner_spans)
    return number, str(made["html_url"])


def _since_by_unit(
    repo_git: git_mod.Git,
    target: Target,
    setting: _Setting,
    store: store_mod.VersionStore,
    fork: Optional[str],
    published: gather.RemoteTags,
) -> dict[str, str]:
    """単位ごとの範囲の起点（I4）。単位は保存先の `units()`。"""
    found = store.units()
    production_ref = target.ref(target.production)
    if setting.kind in (SpanKind.TRUNK, SpanKind.UNITS):
        gather.fetch_tags(repo_git, target.remote)
        return gather.prev_releases(repo_git, store, setting.formats, found, production_ref, published)
    since = since_decide.since_of(setting.kind, production_ref, None, fork)
    return {u.name: since for u in found}


def _plan(
    scope: gather.Scope,
    target: Target,
    setting: _Setting,
    change_list: Sequence[changes_decide.Change],
    decl: decl_mod.NdfSettings,
    published: gather.RemoteTags,
) -> list[version_decide.Planned]:
    """バージョンを上げる単位の計画（出し済みのバージョンを繰り上げる）。上げるものが無ければ `NothingToRelease`。"""
    planned = gather.clear_shipped(
        gather.plan_bumps(scope, change_list, decl, target.level, target.channel),
        gather.shipped(scope.repo_git, published, scope.store, setting.formats, scope.units, target.ref(target.production)),
        target.level,
        target.channel,
    )
    if not planned:
        sinces = sorted(set(scope.since_by_unit.values()))
        span = f"{sinces[0]}..{scope.until}" if len(sinces) == 1 else f"単位ごとの起点..{scope.until}"
        raise NothingToRelease(f"{span} にバージョンを上げる変化が無い")
    return planned


class _Read(NamedTuple):
    """`_facts` が読んだもの: 承認資料の材料・保存先・単位ごとの範囲の含む PR の番号（`Ndf-Unit-Pulls`）と、単位ごとに変更点へ
    載せる PR の番号（番号の順。代表の単位は単位の外の PR を含む。変更点を組まない材料では空）。代表の単位・単位の外の PR・
    載らない PR は材料（`facts`）が持つ。"""

    facts: materials_decide.Facts
    store: store_mod.VersionStore
    numbers_by_unit: Mapping[str, frozenset[int]]
    placed: Mapping[str, tuple[int, ...]]


def _unit_trailers(read: _Read) -> str:
    """単位が 2 つ以上のとき、リリースのコミットへ書く単位ごとの行（単位・バージョン・その単位の範囲の PR）。1 つなら空。
    代表の単位の行には、代表へ載せた単位の外の PR を足す。

    リリース記録はこの行から、PR へその単位のバージョンの記録を書く（ブランチ名の単位のバージョンを別の単位の PR へ書かない）。"""
    facts = read.facts
    if len(facts.planned) < 2:
        return ""
    lines = []
    for p in facts.planned:
        numbers = read.numbers_by_unit[p.plugin] | (frozenset(facts.outside) if p.plugin == facts.representative else frozenset())
        lines.append(f"{record_decide.unit_trailer(p.plugin, p.next, numbers)}\n")
    return "".join(lines)


def notes_trailers(notes: Sequence[notes_decide.UnitNotes]) -> str:
    """リリースのコミットへ書く、全単位の変更点の SHA-256 の行（`Ndf-Notes`。組み直しのコミットも同じ行を書く）。"""
    return "".join(f"{notes_decide.notes_trailer(n.unit, n.version, n.sha256)}\n" for n in notes)


def _deliveries(strategy: Strategy) -> list:
    """設定の届け先の行（`release.deliveries`。スキーマで任意のキーで、無ければ空）。"""
    release = strategy.section["release"]
    return release["deliveries"] if "deliveries" in release else []


def _eligible_outside(
    scope: gather.Scope,
    hub: GitHub,
    target: Target,
    setting: _Setting,
    published: gather.RemoteTags,
    commits_by_since: Mapping[str, dict[int, str]],
    representative: str,
) -> dict[int, str]:
    """単位の外の PR を集める範囲（`gather.outside_span`）の PR の番号からコミットの SHA への対応（除く番号を外したもの）。

    範囲の起点が `commits_by_since` にあれば、読んだコミットをそのまま使う。"""
    lookup = gather.BumpLookup(setting.formats, target.remote, target.production, setting.strategy.section["merge"], published)
    span = gather.outside_span(scope, hub, setting.kind, lookup, scope.since_by_unit[representative])
    reached = commits_by_since.get(span.start)
    if reached is None:
        reached = gather.included_commits(scope.repo_git, span.start, scope.until, target.production, setting.formats)
    return {n: sha for n, sha in reached.items() if n not in span.excluded}


def _facts(root: Path, hub: GitHub, target: Target, setting: _Setting, until: str, fork: Optional[str]) -> _Read:
    """作業場所（HEAD が範囲の終点）から承認資料の材料を読む。バージョンを持つ設定で上げるものが無ければ `NothingToRelease`。

    変わったファイルと含む PR は、同じ範囲の起点ごとに 1 回だけ読み、バージョンの判定・指示書の集計・単位ごとの含む PR で共有する。
    `production_pr` では承認の対象の本番の PR（`--pr`）を含む PR に必ず入れ、件名に番号が無くても CI を集める。

    版上げの PR を組む設定では、単位の外の PR を集める範囲（`gather.outside_span`）の PR（`_eligible_outside`）も読み、含む PR と
    合わせた本文を 1 度だけ取得してから、変えたファイルで単位へ振り分ける（`_place_pulls`。振り分けが本文の中身を読むため、取得の後に置く）。"""
    repo_git = git_mod.Git(root)
    decl = decl_mod.load(root)
    published = gather.RemoteTags(repo_git, target.remote)  # 起点・出し済みのバージョン・タグの今のバージョンで 1 回だけ読む
    store = store_mod.only_published(store_mod.load(root, setting.strategy, hub.repo), published.names)
    found = store.units()
    setting.formats.require_unit_names(u.name for u in found)
    since_by_unit = _since_by_unit(repo_git, target, setting, store, fork, published)
    paths_by_since = {s: repo_git.changed_files(s, until) for s in set(since_by_unit.values())}
    change_list = gather.changes(paths_by_since, since_by_unit, found, decl)
    scope = gather.Scope(repo_git, store, found, since_by_unit, until)
    planned = _plan(scope, target, setting, change_list, decl, published) if setting.versioned else []
    used = sorted({since_by_unit[p.plugin] for p in planned} or set(since_by_unit.values()))
    commits_by_since = {s: gather.included_commits(repo_git, s, until, target.production, setting.formats) for s in used}
    numbers = {n for got in commits_by_since.values() for n in got}
    if setting.kind == SpanKind.PR and target.pr is not None:
        numbers.add(target.pr)
    by_unit = {p.plugin: frozenset(commits_by_since[since_by_unit[p.plugin]]) for p in planned}
    composing = setting.versioned and setting.kind != SpanKind.PR  # 版上げの PR を組む設定だけ変更点を組む
    representative = _select_branch_unit(planned, target.plugin).plugin if composing else ""
    eligible = _eligible_outside(scope, hub, target, setting, published, commits_by_since, representative) if composing else {}
    fetched = {f.number: f for f in gather.pull_facts(hub, sorted(numbers | set(eligible)))}
    placement = _Placement({}, (), ())
    if composing:
        placement = _place_pulls(repo_git, found, by_unit, commits_by_since, eligible, fetched, representative)
    paths = sorted({p for s in used for p in paths_by_since[s]})
    facts = materials_decide.Facts(
        target.channel,
        tuple(planned),
        tuple(fetched[n] for n in sorted(fetched) if n in numbers or n in placement.outside),
        tuple(change_list),
        tuple(changes_decide.instruction_changes(paths)),
        repo_git.rev_parse(until),
        setting.form,
        setting.versioned,
        forms_decide.deliveries_of(_deliveries(setting.strategy), target.channel),
        representative=representative,
        outside=placement.outside,
        unplaced=placement.unplaced,
    )
    return _Read(facts, store, by_unit, placement.placed)


class _Placement(NamedTuple):
    """PR の振り分け: 単位ごとに変更点へ載せる PR・代表の単位へ載せた単位の外の PR・どの単位の変更点にも載らない PR。"""

    placed: dict[str, tuple[int, ...]]
    outside: tuple[int, ...]
    unplaced: tuple[int, ...]


def _changes_unit(files: frozenset[str], unit_dir: str) -> bool:
    """変えたファイルに単位のディレクトリ（根なら空文字で、すべてが当たる）の下のものがあるか。"""
    return unit_dir == "" or any(changes_decide.under(f, unit_dir) is not None for f in files)


def _place(
    dirs: Mapping[str, str],
    by_unit: Mapping[str, frozenset[int]],
    pulls: Mapping[int, tuple[frozenset[str], str]],
    eligible: frozenset[int],
    representative: str,
) -> _Placement:
    """詳細設計の振り分けの表の 4 行。`dirs` は全単位のディレクトリ、`by_unit` は上げる単位ごとの範囲の含む PR（上げる単位の順）、
    `pulls` は本文を読めた PR（PR でない番号は入らない）の変えたファイルと本文、`eligible` は単位の外の PR を集める範囲の番号
    （除く番号を外したもの）。

    1. 単位のディレクトリが根なら、単位の範囲の含む PR をすべてその単位に載せる
    2. PR の変えたファイルに単位のディレクトリの下があれば、その単位に載せる（複数の単位に当たればそれぞれ）
    3. どの単位のディレクトリも変えず、本文に変更点（`has_notes`）があり、集める範囲にあれば、代表の単位に載せる
    4. どの単位のディレクトリも変えず、3 に当たらない範囲の含む PR は、どの単位の変更点にも載らない
    """
    placed = {u: [n for n in sorted(ns) if n in pulls and _changes_unit(pulls[n][0], dirs[u])] for u, ns in by_unit.items()}
    ranged = frozenset().union(*by_unit.values())
    stray = sorted(n for n in pulls if (n in ranged or n in eligible) and not any(_changes_unit(pulls[n][0], d) for d in dirs.values()))
    outside = tuple(n for n in stray if n in eligible and notes_decide.has_notes(pulls[n][1]))
    unplaced = tuple(n for n in stray if n in ranged and n not in outside)
    placed[representative] = sorted({*placed[representative], *outside})
    return _Placement({u: tuple(ns) for u, ns in placed.items()}, outside, unplaced)


def _place_pulls(
    repo_git: git_mod.Git,
    found: Sequence[store_mod.Unit],
    by_unit: Mapping[str, frozenset[int]],
    commits_by_since: Mapping[str, dict[int, str]],
    eligible: Mapping[int, str],
    fetched: Mapping[int, materials_decide.PullFact],
    representative: str,
) -> _Placement:
    """本文を読めた PR（`fetched`）の変えたファイルを読み、単位へ振り分ける（`_place`）。

    ディレクトリを持つ単位が無ければ、変えたファイルは読まない。"""
    commits = {n: sha for got in (*commits_by_since.values(), eligible) for n, sha in got.items() if n in fetched}
    files = gather.changed_by_pull(repo_git, commits) if any(u.dir for u in found) else {}
    pulls = {n: (files[n] if n in files else frozenset(), fetched[n].body) for n in commits}
    return _place({u.name: u.dir for u in found}, by_unit, pulls, frozenset(eligible), representative)


def _unit_inputs(read: _Read) -> list[notes_decide.UnitInput]:
    """単位ごとの変更点の入力（上げる単位の順。PR は番号の順）。"""
    by_number = {p.number: p for p in read.facts.pulls}
    return [
        notes_decide.UnitInput(
            p.plugin, p.next, tuple(notes_decide.PullBody(n, by_number[n].title, by_number[n].body) for n in read.placed[p.plugin])
        )
        for p in read.facts.planned
    ]


def _with_notes(read: _Read, publisher: Publisher) -> _Read:
    """単位ごとの変更点を組んで材料に入れる。載せる単位が無い材料（版上げの PR を組まない設定）はそのまま返す。

    各ブロックは伏せ字の検査（ブロックの内側は打つ環境に依らない規則）に通した文字列で組み直し、SHA-256 も通した後の文字列から
    求める。ブロックに秘密の環境変数の値があれば `SteadySecret`。"""
    if not read.placed:
        return read
    got = compose_notes(_unit_inputs(read), publisher)
    return read._replace(facts=read.facts._replace(notes=got.notes, unmatched=got.unmatched))


def compose_notes(units: Sequence[notes_decide.UnitInput], publisher: Publisher) -> notes_decide.Composed:
    """単位ごとの変更点を組み、各ブロックを伏せ字の検査に通した文字列と、その文字列の SHA-256 にする（組み直しも同じ手順）。

    本文の書き込み（`edit_body(steady=inner_spans)`）は同じ規則で検査するので、書いた本文のブロックはこの値と一致する。"""
    got = notes_decide.build(units)
    safe, _dropped = publisher.guarded(*(n.block for n in got.notes), steady=notes_decide.inner_spans)
    notes = tuple(n._replace(block=b, sha256=notes_decide.digest(b)) for n, b in zip(got.notes, safe, strict=True))
    return got._replace(notes=notes)


def check_length(material: str, units: Sequence[notes_decide.UnitInput]) -> None:
    """承認資料 `material` を提示のコメントの形にした長さが上限を超えれば `TooLong`（書く前に確かめ、何も書かない）。"""
    over = notes_decide.excess(material)
    if over > 0:
        items = [{"kind": "pull", "number": n, "chars": c} for n, c in notes_decide.pull_chars(units)]
        raise TooLong(over, items)


def collect(root: Path, hub: GitHub, target: Target, strategy: Strategy) -> materials_decide.Facts:
    """承認資料の材料（版上げの計画と、組み立てと同じ変更点を含む。ブランチを残さない）。上げるものが無ければ `NothingToRelease`。

    `release_branch` は一時の作業場所で選んだスプリントを集めて読む。`merge_base_branch`・`trunk` は作業場所の HEAD が範囲の
    終点でなければ `AssembleError` で止まる（ほかのブランチのバージョンから計画するとバージョンが逆行する）。
    """
    setting = _setting(strategy)
    _require_channel(strategy, target.channel)
    repo_git = git_mod.Git(root)
    if setting.kind == SpanKind.UNITS:
        selected = target.required_units()
        with (
            _units_errors(),
            units.scratch(repo_git, target.remote, target.production, selected, _provisional(setting.formats)) as made,
        ):
            return _with_notes(_facts(made.path, hub, target, setting, made.head, None), Publisher(hub)).facts
    until, fork = _span(repo_git, target, setting.kind, hub)
    if setting.kind != SpanKind.PR and repo_git.rev_parse("HEAD") != repo_git.rev_parse(until):
        raise AssembleError(f"worktreeの HEAD が {until} の HEAD でない（範囲の終点で打つ）")
    return _with_notes(_facts(root, hub, target, setting, until, fork), Publisher(hub)).facts


def _build_units(repo_git: git_mod.Git, pins: units.Pins, branch: str) -> str:
    with _units_errors():
        return units.build(repo_git, pins, branch)


def assemble(root: Path, hub: GitHub, target: Target, strategy: Strategy) -> Built:
    """リリースブランチを組み立てて PR を作る。材料は範囲の終点を取り出してから読み、変更点を組んで長さを確かめてから書く。"""
    setting = _setting(strategy)
    if setting.kind == SpanKind.PR or not setting.versioned:
        raise NoReleasePr(
            f"リリース方式 {strategy.release_strategy}（承認の対象 {strategy.section['approval']['target']}）はバージョンアップの PR を作らない"
        )
    _require_channel(strategy, target.channel)
    repo_git = git_mod.Git(root)
    pins = None
    if setting.kind == SpanKind.UNITS:
        with _units_errors():
            pins = units.pin(repo_git, target.remote, target.production, target.required_units())
        until, fork = _build_units(repo_git, pins, _provisional(setting.formats)), None
    else:
        until, fork = _span(repo_git, target, setting.kind, hub)
        repo_git.run("switch", "--quiet", "--detach", until)
    publisher = Publisher(hub)  # 伏せ字の検査と本文の書き込みで公開範囲の照会の結果を共有する
    read = _with_notes(_facts(root, hub, target, setting, until, fork), publisher)
    check_length(materials_decide.render(read.facts), _unit_inputs(read))
    facts = read.facts
    if target.is_production:
        opened = open_releases(hub, target, setting.formats)
        if opened:
            listed = ", ".join(f"#{n}" for n in opened)
            raise ReleaseOpen(f"{target.production} 宛てのリリースの PR {listed} が開いている（閉じた後に打ち直す）")
    branch_unit = _select_branch_unit(facts.planned, target.plugin)
    branch = setting.formats.branch_of(branch_unit.next)
    if repo_git.attempt("ls-remote", "--exit-code", "--heads", "--", target.remote, branch).returncode == 0:
        raise AssembleError(f"{target.remote} に {branch} が既にある（前の組み立ての PR を先に片付ける）")
    if pins is not None:  # 計画と同じ SHA から、名前だけ本物のリリースブランチで組み直す
        facts = facts._replace(head=_build_units(repo_git, pins, branch))
    repo_git.run("switch", "--quiet", "--create", branch, facts.head)
    allowed = _write(root, decl_mod.load(root), read)
    title = included_decide.RELEASE_TITLE.format(unit=branch_unit.plugin, version=branch_unit.next)
    trailers = f"{record_decide.included_trailer(p.number for p in facts.pulls)}\n{_unit_trailers(read)}{notes_trailers(facts.notes)}"
    message = f"{title}\n\n{trailers}"
    head = _commit_and_push(repo_git, target.remote, branch, message, allowed)
    # 指示書と設定の変化には、組み立てのコミット（手順の writes を含む）で変えたものも足す（承認するコミットの最終差分に合わせる）
    written = changes_decide.instruction_changes(repo_git.changed_files(facts.head, head))
    facts = facts._replace(head=head, instructions=tuple(sorted({*facts.instructions, *written})))
    number, url = _open_pr(hub, publisher, branch, target.pr_base, title, materials_decide.render(facts))
    return Built(branch, branch_unit.next, number, url, facts)
