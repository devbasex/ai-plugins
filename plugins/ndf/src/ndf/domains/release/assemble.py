"""リリースブランチを組み立て、リリースの PR を作る（GitHub Actions の workflow が打つ）。承認資料の材料もここで組む（`collect`）。

手順（`assemble`）:

1. 設定のリリースの形を確かめる（扱わない形は止まる。I1）。範囲の取り方をリリース方式から決める（`since_decide.kind_of`）
2. リモートの本番ブランチ（とベースブランチ）を取得し、範囲の終点を決める。`release_branch` は本番ブランチの HEAD へ選んだ
   スプリント（`--units`）を集めた先頭、`trunk` は本番ブランチの HEAD、`merge_base_branch` はベースブランチの HEAD
3. 範囲の起点を決め（`trunk`・`release_branch` はバージョンの単位ごとの前のリリースの起点）、変わったファイルからバージョンを上げる
   単位と次のバージョンを決める。上げるものが無ければ何もせずに `not_applicable`
4. 範囲の終点を取り出した、今回の組み立て専用の一時の作業場所（git worktree）を作り、そこで書式の名前のリリースブランチを
   作り（同名のブランチが手元に残っていれば、手順を流す前に止まる）、保存先のアダプターでバージョンを書き、本番のバージョン
   なら CHANGELOG に見出しの書式でセクションを足し、設定の手順（トークン消費の記録など）を流す。手順はリリースブランチの
   上で動くので、今のブランチ名を読める
5. 1 つのコミットにし、そのコミットから資料を組めると確かめてからリモートへ送り、リリースの PR（本番は本番ブランチ宛て、
   開発版はベースブランチ宛て）を作り、承認資料を PR の本文に書く

送る前に止まっても送った後でも、一時の作業場所を無視するファイルごと消し、今回作ったリリースブランチを消す。打った作業場所
（`--root`）はリモートに触れる操作（取得・照会・送信）と参照の解決にだけ使い、ブランチもファイルも変えないので、組み立ての
間に利用者が作ったファイルは消えず、手順を直せば同じ作業場所で打ち直せる。

バージョンアップの PR を作らないリリース方式（`production_pr`・版数を持たない `merge_base_branch`）では組み立てず `NoReleasePr`。
ブランチの名前のバージョンは、バージョンを上げる単位のうち `--plugin` で渡したもの（省けば単位の順の先頭）のバージョンである。

本番のリリースは、本番ブランチ宛ての別のリリースの PR（head がリリースブランチの書式に合うかベースブランチ）が開いている
間は組まずに `ReleaseOpen` で止まる（#2441）。リモート名は `Target.remote` だけを使う（I8）。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import NamedTuple, Optional, Union

from ndf.adapters import git as git_mod
from ndf.adapters.github import PER_PAGE, FileAt, GitHub, GitHubError, text_of
from ndf.adapters.publish import Publisher
from ndf.core import branch_strategy, branch_strategy_legacy, release_config
from ndf.core.branch_strategy import Strategy
from ndf.core.merge_approval import TrailError
from ndf.domains.release import (
    changelog_decide,
    changes_decide,
    forms_decide,
    gather,
    included_decide,
    materials_decide,
    names_decide,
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


class BodyUnwritten(Exception):
    """版上げの PR を作った後に、PR の本文の資料を組めなかった（本文は書かない。#4795）。

    `pr` は作った PR の番号、`refused` は照会の失敗でなく、照会の値で拒んだか（PR が更新された・マージ先に追いついていない）。
    `assemble` は打ち直さず（リモートにリリースブランチが既にあるとして止まる）、`materials --pr <番号>` で資料を作り直す。"""

    def __init__(self, reason: str, pr: int, refused: bool) -> None:
        super().__init__(f"{reason}。#{pr} の本文は書かなかった。`release-steps materials --pr {pr}` で資料を作り直し、その資料で提示する")
        self.pr = pr
        self.refused = refused


# 資料のマージ先と設定のバージョンを読む照会の応答: 既にある PR では PR の HEAD と並べて読んだもの、PR を作る前の集計ではマージ先だけ
Config = Union[release_config.ConfigPair, release_config.BaseConfig]


# `release_branch` の設定で `--units` が空のときの文言
_UNITS_REQUIRED = "release_branch の設定では --units に集めるスプリントブランチを渡す"
# 承認資料のチャネル → 設定の `channels` の行の名前
_CHANNEL_NAMES = {version_decide.PRODUCTION: "stable", version_decide.DEV: "dev"}


@dataclass(frozen=True)
class Target:
    """組み立ての指定。`units` は `release_branch` で集めるスプリントブランチ、`pr` は `production_pr` の本番の PR。

    `push_repo` は送り先であるべき GitHub のリポジトリ（`<所有者>/<リポジトリ>`）。渡せば、送る前に `remote` の push の送り先が
    すべてこのリポジトリかを確かめる（CLI は PR を作るリポジトリを渡す。PR 4854 の t4731591604）。"""

    channel: str
    level: str
    base: str
    production: str
    remote: str
    plugin: Optional[str] = None
    units: tuple[str, ...] = ()
    pr: Optional[int] = None
    push_repo: Optional[str] = None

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


@dataclass(frozen=True)
class _Run:
    """1 回の実行で共用するもの: GitHub の窓口・組み立ての指定・設定から決めたもの・資料のマージ先の設定（照会の応答。#4795）。"""

    hub: GitHub
    target: Target
    setting: _Setting
    merge: _Merge


class _Span(NamedTuple):
    """範囲: 文言に書く終点の名前（無ければ None）・解決済みの終点のコミットの SHA・本番ブランチとの分岐点（無ければ None）。"""

    shown: Optional[str]
    until: str
    fork: Optional[str]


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


def _span(repo_git: git_mod.Git, target: Target, kind: SpanKind) -> tuple[str, str, Optional[str]]:
    """要るブランチを取得し、範囲の終点の参照・その参照を 1 度だけ解決したコミットの SHA・分岐点（ここでは無いので None）を
    返す。`units` は呼び手が組み、既にある PR（`pr` の取り方を含む）は `_pull_span` が組む。

    リモート追跡の参照は別の worktree の取得でも進むので、設定・集計・資料の HEAD には解決した SHA を共用する。参照は
    利用者へ見せる文言にだけ使う（PR 4854 の r2-2）。"""
    gather.fetch(repo_git, target.remote, target.production)
    if kind == SpanKind.BASE:
        gather.fetch(repo_git, target.remote, target.base)
        ref = target.ref(target.base)
        return ref, repo_git.rev_parse(ref), None
    if kind == SpanKind.TRUNK:
        ref = target.ref(target.production)
        return ref, repo_git.rev_parse(ref), None
    if kind == SpanKind.UNITS:
        raise AssembleError(_UNITS_REQUIRED)
    raise AssembleError("本番の PR が承認の対象の設定（production_pr）では --pr に本番の PR の番号を渡す")


def _pull_span(repo_git: git_mod.Git, target: Target, kind: SpanKind, pull: release_config.PullState) -> _Span:
    """既にある PR（`--pr`）の範囲。終点は、照会で固定した PR の HEAD（`pull.head_sha`）を手元へ取得したコミットである。

    取得は `refs/pull/<番号>/head` の 1 回で、取得した SHA が照会の値と違えば `TrailError`（照会と取得の間に PR の HEAD が
    進んだか、リモートが `--repo` と別のリポジトリを指している）。取得の失敗は `GitError`。分岐点は、本番の PR（`pr`）と
    `merge_base_branch`（`base`）で本番ブランチと HEAD から求める。"""
    want = target.production if kind == SpanKind.PR else target.pr_base
    if pull.base_ref != want:
        raise AssembleError(f"#{pull.number} は {want} 宛てでない（{pull.base_ref}）")
    gather.fetch(repo_git, target.remote, target.production)
    if pull.base_ref != target.production:
        gather.fetch(repo_git, target.remote, pull.base_ref)
    head = target.ref(f"pull/{pull.number}")
    done = repo_git.fetch(target.remote, f"+refs/pull/{pull.number}/head:refs/remotes/{head}")
    if done.returncode != 0:
        raise git_mod.GitError(f"{target.remote} の #{pull.number} の先頭を取得できない: {git_mod.mask_urls(done.stderr.strip())}")
    sha = repo_git.rev_parse(head)
    if sha != pull.head_sha:
        raise TrailError(
            f"#{pull.number} の照会で読んだ HEAD {pull.head_sha[:12]} と、{target.remote} から取得した HEAD {sha[:12]} が違う"
            f"（照会と取得の間に PR の HEAD が進んだか、{target.remote} が PR のリポジトリと別のリポジトリを指している）。打ち直す"
        )
    fork = repo_git.merge_base(target.ref(target.production), sha) if kind in (SpanKind.PR, SpanKind.BASE) else None
    return _Span(head, sha, fork)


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


def _write(
    root: Path,
    decl: decl_mod.NdfSettings,
    read: _Read,
    formats: names_decide.NameFormats,
    today: Callable[[], date],
) -> list[str]:
    """保存先でバージョンを書き、見出しの書式で CHANGELOG を書き（日付は `today` で 1 度だけ読む）、設定の手順を流す。
    書き換えてよいパスの前置き（保存先の `paths()`・書いたファイル・CHANGELOG・流した手順の `writes`）を返す。

    単位のセクションには、その単位の範囲（前のリリースの起点から）に入った PR だけを書く（起点の違う単位の和を書かない）。"""
    facts, store, numbers_by_unit = read
    by_name = {u.name: u for u in store.units()}
    log_path = decl.changelog_path(root)
    allowed = {*store.paths(), Path(log_path).relative_to(Path(root).resolve()).as_posix()}
    stamp = today().isoformat()
    for p in facts.planned:
        allowed.update(store.write(by_name[p.plugin], p.next))
        if facts.channel == version_decide.PRODUCTION and log_path.is_file():
            mine = numbers_by_unit[p.plugin]
            entries = [changelog_decide.Entry(f.number, f.title) for f in facts.pulls if f.number in mine]
            new = changelog_decide.block(formats.heading_of(p.plugin, p.next, stamp), entries)
            found = formats.heading_pattern(p.plugin, p.next)
            text = changelog_decide.insert(log_path.read_text(encoding="utf-8"), found, new, formats.versions_pattern())
            log_path.write_text(text, encoding="utf-8")
    for step in decl.for_stage(facts.channel):
        decl_mod.run_step(root, step, facts.planned[0].next)
        allowed.update(step.writes)
    return sorted(allowed)


def _outside(changed: Sequence[str], allowed: Sequence[str]) -> list[str]:
    """変わったパスのうち、書き換えてよいパス（そのパスか、その下のパス）のどれにも当たらないもの。"""
    return [c for c in changed if not any(c == a or c.startswith(f"{a.rstrip('/')}/") for a in allowed)]


def _commit(repo_git: git_mod.Git, message: str, allowed: Sequence[str]) -> str:
    """1 つのコミットにする（送らない）。書き換えたファイルが無ければ空のコミットにする（保存先 `tag` で CHANGELOG の無いとき）。

    書き換えてよいパスの外が変わっていれば、コミットせずに `AssembleError`（設定の手順が申告せずに書いたファイルを送らない）。
    送るのは、そのコミットから資料を組めると確かめた後（`assemble`。検査に落ちてリモートにブランチだけを残さない）。"""
    stray = _outside(repo_git.status_paths(), allowed)
    if stray:
        raise AssembleError(
            f"書き換えてよいパス（保存先・CHANGELOG・手順の writes）の外が変わった: {', '.join(stray)}"
            "（リリースの設定の手順の writes に申告するか、手順が書かないようにする）"
        )
    repo_git.run("add", "--all")
    repo_git.run("commit", "--quiet", "--allow-empty", "-m", message)
    return repo_git.rev_parse("HEAD")


def _open_pr(hub: GitHub, branch: str, base: str, title: str) -> tuple[int, str]:
    """本文を空にして PR を作る。本文は、作った PR の HEAD とマージ先の設定を読み直してから書く（`_published_facts`）。"""
    made = hub.rest("POST", f"/repos/{hub.repo}/pulls", {"title": title, "head": branch, "base": base, "body": ""})
    return int(made["number"]), str(made["html_url"])


def _since_by_unit(
    repo_git: git_mod.Git,
    target: Target,
    setting: _Setting,
    store: store_mod.VersionStore,
    fork: Optional[str],
    published: gather.RemoteTags,
) -> dict[str, str]:
    """単位ごとの範囲の起点（I4）。単位は保存先の `units()`。タグを取得するので、`repo_git` には打った作業場所を渡す。"""
    found = store.units()
    production_ref = target.ref(target.production)
    if setting.kind in (SpanKind.TRUNK, SpanKind.UNITS):
        gather.fetch_tags(repo_git, target.remote)
        return gather.prev_releases(repo_git, store, setting.formats, found, production_ref, published)
    since = since_decide.since_of(setting.kind, production_ref, None, fork)
    if setting.kind == SpanKind.BASE and fork is not None:  # 既にある版上げの PR は、本番ブランチと HEAD の分岐点から数える
        since = fork
    return {u.name: since for u in found}


def _plan(
    scope: gather.Scope,
    run: _Run,
    change_list: Sequence[changes_decide.Change],
    decl: decl_mod.NdfSettings,
    published: gather.RemoteTags,
    shown: str,
) -> list[version_decide.Planned]:
    """バージョンを上げる単位の計画（出し済みのバージョンを繰り上げる）。上げるものが無ければ `NothingToRelease`。

    `shown` は文言に書く範囲の終点（参照の名前か、参照の無いときは SHA）。"""
    target, setting = run.target, run.setting
    planned = gather.clear_shipped(
        gather.plan_bumps(scope, change_list, decl, target.level, target.channel),
        gather.shipped(scope.repo_git, published, scope.store, setting.formats, scope.units, target.ref(target.production)),
        target.level,
        target.channel,
    )
    if not planned:
        sinces = sorted(set(scope.since_by_unit.values()))
        span = f"{sinces[0]}..{shown}" if len(sinces) == 1 else f"単位ごとの起点..{shown}"
        raise NothingToRelease(f"{span} にバージョンを上げる変化が無い")
    return planned


def _bumps_of(
    scope: gather.Scope,
    run: _Run,
    read: tuple[Sequence[changes_decide.Change], decl_mod.NdfSettings, gather.RemoteTags],
    shown: str,
    pull: Optional[release_config.PullState],
) -> list[version_decide.Planned]:
    """バージョンを持つ設定の計画（既にある版上げの PR では `_pulled_plan`、ほかは `_plan`）。持たない設定では空。"""
    change_list, decl, published = read
    if not run.setting.versioned:
        return []
    return _pulled_plan(scope, run, change_list, decl, pull) if pull is not None else _plan(scope, run, change_list, decl, published, shown)


def _pulled_plan(
    scope: gather.Scope, run: _Run, change_list: Sequence[changes_decide.Change], decl: decl_mod.NdfSettings, pull: release_config.PullState
) -> list[version_decide.Planned]:
    """既にある版上げの PR の計画。HEAD は版上げのコミットを含み、保存先のバージョンは既に次のバージョンなので、計画し直さない。

    前のバージョンはマージ先の HEAD の保存先から読む。次のバージョンは、ファイルに書く保存先では HEAD の保存先から、タグだけの保存先では
    head のブランチ名（リリースブランチの書式）と、版上げのコミットの単位ごとの行から読む（承認の時点では次のバージョンのタグが
    まだ無い）。上げた単位が無ければ `NothingToRelease`。"""
    repo_git, until = scope.repo_git, scope.until
    tip = repo_git.rev_parse(run.target.ref(pull.base_ref))
    sinces = {u.name: repo_git.rev_parse(scope.since_by_unit[u.name]) for u in scope.units}
    if isinstance(scope.store, store_mod.TagStore):
        nexts = _tag_nexts(scope, run, change_list, decl, pull, tip)
    else:
        nexts = {
            u.name: v
            for u in scope.units
            if (v := scope.store.read(repo_git, until, u)) is not None and v != scope.store.read(repo_git, tip, u)
        }
    planned = [
        version_decide.Planned(u.name, scope.store.read(repo_git, tip, u) or store_mod.INITIAL, nexts[u.name], sinces[u.name])
        for u in scope.units
        if u.name in nexts
    ]
    if not planned:
        raise NothingToRelease(f"#{pull.number} の HEAD でバージョンを上げた単位が無い")
    return planned


def _tag_nexts(
    scope: gather.Scope,
    run: _Run,
    change_list: Sequence[changes_decide.Change],
    decl: decl_mod.NdfSettings,
    pull: release_config.PullState,
    tip: str,
) -> dict[str, str]:
    """タグだけの保存先での、既にある版上げの PR の単位ごとの次のバージョン（`_pulled_plan`）。"""
    version = run.setting.formats.branch_version(pull.head_ref)
    if version is None:
        raise AssembleError(f"#{pull.number} の head のブランチ {pull.head_ref} がリリースブランチの書式に合わず、次のバージョンを読めない")
    messages = scope.repo_git.log_of(f"{tip}..{scope.until}", "--first-parent", "--format=%B%x00").split("\0")
    approved = next((m for m in messages if record_decide.included_from_message(m.strip()) is not None), None)
    lines = record_decide.units_from_message(approved) if approved is not None else []
    if lines:
        return {unit: v for unit, v, _ in lines}
    wanted = [p.plugin for p in gather.plan_bumps(scope, change_list, decl, run.target.level, run.target.channel)]
    if len(wanted) != 1:
        raise AssembleError(
            f"#{pull.number} の版上げのコミットに単位ごとの行が無く、どの単位のバージョンか決まらない（変わった単位: {', '.join(wanted) or '無し'}）"
        )
    return {wanted[0]: version}


class _Read(NamedTuple):
    """`_facts` が読んだもの: 承認資料の材料・保存先・単位ごとの含む PR の番号（CHANGELOG のセクションへ単位ごとに書く）。"""

    facts: materials_decide.Facts
    store: store_mod.VersionStore
    numbers_by_unit: Mapping[str, frozenset[int]]


def _unit_trailers(read: _Read) -> str:
    """単位が 2 つ以上のとき、リリースのコミットへ書く単位ごとの行（単位・バージョン・その単位の範囲の PR）。1 つなら空。

    リリース記録はこの行から、PR へその単位のバージョンの記録を書く（ブランチ名の単位のバージョンを別の単位の PR へ書かない）。"""
    planned = read.facts.planned
    if len(planned) < 2:
        return ""
    return "".join(f"{record_decide.unit_trailer(p.plugin, p.next, read.numbers_by_unit[p.plugin])}\n" for p in planned)


def _deliveries(section: Mapping) -> list:
    """設定の届け先の行（`release.deliveries`。スキーマで任意のキーで、無ければ空）。"""
    release = section["release"]
    return release["deliveries"] if "deliveries" in release else []


def _head_section(repo_git: git_mod.Git, commit: str) -> Mapping:
    """資料に記すコミット `commit` の設定（`.ndf/project.json` のセクション）。届き方と届け先の行をこの設定から組む。

    作業場所のファイルは未コミットの変更を含みうるので読まず、コミットの中身を git を 1 回だけ起動して読む（PR 4854 の r4 の
    r1-1）。旧い設定のキー・トップレベルの形・スキーマは、メインディレクトリでなくそのコミットの設定で検査する（r1-4・r1-5）。
    検査に落ちれば `branch_strategy.StrategyError`（CLI は `precondition` で返す）。"""
    return branch_strategy.load_at_commit(repo_git, commit).section


def _touches_setting(paths: Sequence[str]) -> bool:
    """変わったパスに、設定のファイル（`.ndf/` の `project.json` ほか旧い設定のファイル）が入るか。"""
    names = {f"{branch_strategy.DECL_DIR}/{name}" for name in branch_strategy_legacy.FILES.values()}
    return any(p in names for p in paths)


def _reach(section: Mapping, target: Target) -> tuple[forms_decide.ApprovalFacts, tuple[forms_decide.Delivery, ...]]:
    """設定のセクションから組む、資料の届き方（`approval`）と届け先（`deliveries`）の欄。"""
    return forms_decide.facts_of(section, target.pr_base), forms_decide.deliveries_of(_deliveries(section), target.channel)


class _Merge(NamedTuple):
    """資料の「マージ先:」「設定のバージョン:」を組むマージ先の設定（照会の応答）と、HEAD がマージ先の HEAD を含むかの確かめ方。"""

    base_ref: str
    file: FileAt
    contains: Callable[[str], bool]


def _merge_of(config: Config, hub: GitHub, repo_git: git_mod.Git) -> _Merge:
    """照会の応答からマージ先の設定を取る。含むかは、GitHub にある HEAD（既にある PR）なら比較の GET、手元にしか無い HEAD
    （PR を作る前の集計と push の前の版上げのコミット）なら手元の Git で確かめる（比較の API は GitHub にある HEAD しか比べられない）。"""
    if isinstance(config, release_config.ConfigPair):
        base_ref = config.pull.base_ref
        return _Merge(base_ref, config.base, lambda head: hub.compare_contains(base_ref, head))
    tip = config.tip_sha
    return _Merge(config.base_ref, config.base, lambda head: repo_git.commit_or_none(tip) is not None and repo_git.is_ancestor(tip, head))


class _Reached(NamedTuple):
    """資料の届き方・届け先・マージ先・設定のバージョン・設定の変更前の操作（`materials_decide.Facts` の同じ名前の欄）。"""

    approval: forms_decide.ApprovalFacts
    deliveries: tuple[forms_decide.Delivery, ...]
    base: str
    config_oid: str
    before: Optional[str]


def _merge_section(merge: _Merge) -> tuple[Mapping, str]:
    """マージ先の設定のセクション（`load` と同じ検査をしたもの）と blob の oid。無い・読めなければ `StrategyError`。"""
    where = f"マージ先 {merge.base_ref}"
    if merge.file.oid is None:
        raise branch_strategy.StrategyError(f"{where} に設定のファイル（{branch_strategy.DECL_DIR}/project.json）が無い")
    return _project_section(merge.file.text, where), merge.file.oid


def _project_section(text: Optional[str], where: str) -> Mapping:
    """照会で読んだ `.ndf/project.json` の本文の `branch_strategy` のセクション。無い・読めなければ `StrategyError`。"""
    try:
        project = json.loads(text) if text is not None else None
    except ValueError as exc:
        raise branch_strategy.StrategyError(f"{where} の設定を読めない: {exc}") from None
    if not isinstance(project, dict):
        raise branch_strategy.StrategyError(f"{where} に設定のファイル（{branch_strategy.DECL_DIR}/project.json）が無い")
    return branch_strategy.of_project(project).section


def _reached(head_section: Mapping, merge: _Merge, head: str, target: Target) -> _Reached:
    """届き方と届け先は HEAD の設定から、マージ先と設定のバージョンはマージ先の設定（照会の応答）から組む（#4795 の「設定の取得元」）。

    2 つのリリースの設定が違えば、マージ先の設定での操作を変更前として持つ。違ううえに HEAD がマージ先の HEAD を含まなければ、
    マージした後の設定が決まらないので `TrailError`。マージ先の設定が無い・壊れていれば `branch_strategy.StrategyError`。"""
    approval, deliveries = _reach(head_section, target)
    base_section, oid = _merge_section(merge)
    before = None
    if release_config.release_differs(base_section, head_section):
        if not merge.contains(head):
            raise TrailError(
                f"HEAD {head[:12]} はリリースの設定を変えるが、マージ先 {merge.base_ref} の HEAD を含まないので、マージした後の設定が"
                f"決まらない。{merge.base_ref} に追いつかせてから打ち直す"
            )
        before = forms_decide.operation(forms_decide.facts_of(base_section, merge.base_ref))
    return _Reached(approval, deliveries, merge.base_ref, oid, before)


def _facts(
    root: Path, run: _Run, span: _Span, remote_git: Optional[git_mod.Git] = None, pull: Optional[release_config.PullState] = None
) -> _Read:
    """作業場所（HEAD が範囲の終点）から承認資料の材料を読む。バージョンを持つ設定で上げるものが無ければ `NothingToRelease`。

    `span.until` は解決済みのコミットの SHA で、設定・集計・資料の HEAD に共用する（参照を読み直すと、その間に別の worktree の
    取得で参照が進み、設定と資料の HEAD が別のコミットを指しうる。PR 4854 の r2-2）。`span.shown` は文言に書く終点の名前。

    変わったファイルと含む PR は、同じ範囲の起点ごとに 1 回だけ読み、バージョンの判定・指示書の集計・単位ごとの含む PR で共有する。
    `production_pr` では承認の対象の本番の PR（`--pr`）を含む PR に必ず入れ、件名に番号が無くても CI を集める。

    届き方と届け先の行は、メインディレクトリの設定でなく範囲の終点 `until` の設定から組む。`until` はリリースの PR の HEAD
    （`production_pr` では本番の PR の HEAD、ほかはリリースのコミットを載せる元）で、承認の質問も同じ PR の HEAD の設定から
    組む（`reading.pull_release_facts`）。メインディレクトリの設定で組むと、届け先を変える PR では資料に変更前の届け先が、
    質問に変更後の届け先が載る（PR 4854 の r2-1）。どの方式でも `until` のコミットの中身を読み、作業場所の未コミットの
    変更は使わない。`assemble` は版上げのコミットが設定を変えたときだけ、そのコミットの設定から組み直す（r3-1）。

    `remote_git` はリモートに触れる操作（タグの照会と取得）を打つ作業場所で、`root` が一時の作業場所のときは打った作業場所を
    渡す。相対パスのリモートの URL は打った場所を基準に解決されるので、一時の作業場所からは同じリモートを指せない（PR 4854 の
    r5-6）。省けば `root` で打つ。

    「マージ先:」「設定のバージョン:」は `run.merge` から、`pull`（既にある版上げの PR）の計画は `_pulled_plan` で組む（#4795）。"""
    hub, target, setting = run.hub, run.target, run.setting
    shown, until, fork = span
    repo_git = git_mod.Git(root)
    net_git = remote_git or repo_git
    reached = _reached(_head_section(repo_git, until), run.merge, until, target)
    decl = decl_mod.load(root)
    published = gather.RemoteTags(net_git, target.remote)  # 起点・出し済みのバージョン・タグの今のバージョンで 1 回だけ読む
    store = store_mod.only_published(store_mod.load(root, setting.strategy, hub.repo), published.names)
    found = store.units()
    setting.formats.require_unit_names(u.name for u in found)
    # 起点はタグとリモート追跡の参照（作業場所の間で共有する）から読むので、取得と同じ打った作業場所で読む
    since_by_unit = _since_by_unit(net_git, target, setting, store, fork, published)
    paths_by_since = {s: repo_git.changed_files(s, until) for s in set(since_by_unit.values())}
    change_list = gather.changes(paths_by_since, since_by_unit, found, decl)
    scope = gather.Scope(repo_git, store, found, since_by_unit, until)
    planned = _bumps_of(scope, run, (change_list, decl, published), shown or until, pull)
    used = sorted({since_by_unit[p.plugin] for p in planned} or set(since_by_unit.values()))
    numbers_by_since = {s: frozenset(gather.included(repo_git, s, until, target.production, setting.formats)) for s in used}
    numbers = set().union(*numbers_by_since.values())
    if setting.kind == SpanKind.PR and target.pr is not None:
        numbers.add(target.pr)
    paths = sorted({p for s in used for p in paths_by_since[s]})
    facts = materials_decide.Facts(
        target.channel,
        tuple(planned),
        tuple(gather.pull_facts(hub, sorted(numbers))),
        tuple(change_list),
        tuple(changes_decide.instruction_changes(paths)),
        until,
        reached.approval,
        setting.versioned,
        reached.base,
        reached.config_oid,
        reached.deliveries,
        reached.before,
    )
    by_unit = {p.plugin: numbers_by_since[since_by_unit[p.plugin]] for p in planned}
    return _Read(facts, store, by_unit)


def read_config(hub: GitHub, target: Target) -> Config:
    """資料のマージ先と設定のバージョンを読む照会（`collect` へ渡す）。`--pr` を渡せば、その PR の今のマージ先と HEAD の設定を並べて
    読み（`read_pair`）、渡さなければ PR を作る前の集計として、マージ先の設定と HEAD の SHA だけを読む（`read_base`）。"""
    if target.pr is None:
        return release_config.read_base(hub, target.pr_base)
    pull = hub.pull(target.pr)
    return release_config.read_pair(hub, target.pr, pull.base_ref, pull.head_sha)


def collect(root: Path, hub: GitHub, target: Target, strategy: Strategy, config: Optional[Config] = None) -> materials_decide.Facts:
    """承認資料の材料（版上げの計画を含む。ブランチを残さない）。上げるものが無ければ `NothingToRelease`。

    `config` は `read_config` の照会の応答で、資料の「マージ先:」「設定のバージョン:」をここから組む（#4795）。省けば `read_config` で読む。

    - 既にある PR（`ConfigPair`。`--pr` を渡した `materials`。リリース方式を問わない）: 照会で固定した PR の HEAD を手元へ取得して
      集計する（`_pull_span`）。`production_pr` 以外は、その HEAD を取り出した一時の作業場所で読み、バージョンを計画し直さない
    - PR を作る前の集計（`BaseConfig`）: `release_branch` は一時の作業場所で選んだスプリントを集めて読む。`merge_base_branch`・
      `trunk` は作業場所の HEAD が範囲の終点でなければ `AssembleError` で止まる（ほかのブランチのバージョンから計画すると
      バージョンが逆行する）
    """
    setting = _setting(strategy)
    _require_channel(strategy, target.channel)
    repo_git = git_mod.Git(root)
    config = read_config(hub, target) if config is None else config
    run = _Run(hub, target, setting, _merge_of(config, hub, repo_git))
    if isinstance(config, release_config.ConfigPair):
        span = _pull_span(repo_git, target, setting.kind, config.pull)
        if setting.kind == SpanKind.PR:
            return _facts(root, run, span).facts
        with _workspace(repo_git, span.until) as work:
            return _facts(work.path, run, span, remote_git=repo_git, pull=config.pull).facts
    if setting.kind == SpanKind.UNITS:
        selected = target.required_units()
        with (
            _units_errors(),
            units.scratch(repo_git, target.remote, target.production, selected, _provisional(setting.formats)) as made,
        ):
            return _facts(made.path, run, _Span(None, made.head, None), remote_git=repo_git).facts
    shown, until, fork = _span(repo_git, target, setting.kind)
    if repo_git.rev_parse("HEAD") != until:
        raise AssembleError(f"worktreeの HEAD が {shown} の HEAD でない（範囲の終点で打つ）")
    return _facts(root, run, _Span(shown, until, fork)).facts


def _build_units(repo_git: git_mod.Git, pins: units.Pins, branch: str) -> str:
    with _units_errors():
        return units.build(repo_git, pins, branch)


# 版上げを組む一時の作業場所の名前の頭
WORK_PREFIX = "ndf-release-assemble-"


@dataclass
class _Work:
    """版上げを組む一時の作業場所。`made` は今回作った手元のリリースブランチ（作っていなければ None）。"""

    path: Path
    git: git_mod.Git
    made: Optional[str] = None
    added: bool = False


@contextmanager
def _workspace(repo_git: git_mod.Git, commit: str) -> Iterator[_Work]:
    """`commit` を detached HEAD で取り出した、今回の組み立て専用の作業場所（PR 4854 の r4-2・r4-5）。

    抜けるときは成功でも失敗でも、作業場所を無視するファイルごと消し、今回作ったリリースブランチを消す（送った後は手元に
    要らない）。利用者の作業場所は読みも書きもしないので、組み立ての間に利用者が作ったファイルは消えず、版上げの手順が
    書いたキャッシュや生成物は次の実行に残らない。片付けは今回のものだけに限り、外せなかったものは消さずに標準エラーへ
    パスと理由を出す（`_clean_up`）。元の例外は隠さない。

    `worktree add` はサブモジュールを展開しない。`commit` が `.gitmodules` を持つときだけ、打った作業場所で初期化済みの
    サブモジュール（共有の設定に URL があるもの）を、`commit` が固定したコミットで取り出す（`--init` を付けないので、初期化して
    いないサブモジュールは取り出さない）。版上げの手順がサブモジュールのツールを使う利用先でも、打った作業場所と同じ
    ツールで動く（PR 4854 の r5-7）。"""
    parent = Path(tempfile.mkdtemp(prefix=WORK_PREFIX))
    path = parent / "work"
    work = _Work(path, git_mod.Git(path))
    try:
        added = repo_git.attempt("worktree", "add", "--quiet", "--detach", "--", str(path), commit)
        if added.returncode != 0:
            raise AssembleError(f"組み立ての一時の作業場所を作れない: {git_mod.mask_urls(added.stderr.strip())}")
        work.added = True
        if (path / ".gitmodules").is_file():
            subs = work.git.attempt("submodule", "update", "--quiet", "--recursive")
            if subs.returncode != 0:
                raise AssembleError(f"組み立ての一時の作業場所にサブモジュールを取り出せない: {git_mod.mask_urls(subs.stderr.strip())}")
        yield work
    finally:
        for line in _clean_up(repo_git, work, parent):
            print(line, file=sys.stderr)


def _clean_up(repo_git: git_mod.Git, work: _Work, parent: Path) -> list[str]:
    """一時の作業場所と今回作ったリリースブランチを片付け、片付けられずに残したものとその理由を返す（空なら残りは無い）。

    - 作業場所は `worktree remove` でそのパスだけを外す。外せなければディレクトリも登録も残す。`worktree prune` は打たない
      （パスを選べず、利用者のほかの作業場所の登録まで消しうる。PR 4854 の t4731591592）
    - ブランチは作業場所を外した後に消す。外す前に読んだ今回の値と比べ（`update-ref -d <参照> <値>`）、値が動いた・別の
      作業場所が取り出した・作業場所を外せなかったときは残す（PR 4854 の t4731591300・t4731591599）"""
    ref = f"refs/heads/{work.made}" if work.made is not None else None
    oid = _branch_value(repo_git, ref) if ref is not None else None
    if work.added:
        removed = repo_git.attempt("worktree", "remove", "--force", "--", str(work.path))
        if removed.returncode != 0:
            why = git_mod.mask_urls(removed.stderr.strip())
            left = [f"組み立ての一時の作業場所 {work.path} を外せないので残した（{why}）。`git worktree remove --force {work.path}` で外す"]
            return left + ([f"{work.made} はその作業場所が取り出しているので残した"] if ref is not None else [])
    shutil.rmtree(parent, ignore_errors=True)
    if ref is None:
        return []
    if oid is None:
        return [f"{work.made} の値を読めないので残した"]
    try:
        used = any(w.branch == work.made for w in repo_git.worktrees())
    except git_mod.GitError:  # 使用中か確かめられなければ消さずに残す
        used = True
    if used:
        return [f"{work.made} を別の作業場所が取り出している（か確かめられない）ので残した"]
    deleted = repo_git.attempt("update-ref", "-d", ref, oid)
    if deleted.returncode != 0:
        return [f"{work.made} が今回の値 {oid} から動いたので残した（{git_mod.mask_urls(deleted.stderr.strip())}）"]
    return []


def _branch_value(repo_git: git_mod.Git, ref: str) -> Optional[str]:
    """参照 `ref` の今の値（読めなければ None）。"""
    try:
        return repo_git.commit_or_none(ref)
    except git_mod.GitError:  # noqa: NDF401 外部コマンド: 値を読めなければ消さずに残す
        return None


def _require_push_to(repo_git: git_mod.Git, target: Target) -> None:
    """`target.push_repo` を渡したとき、`target.remote` の push の送り先（`pushurl`・`pushInsteadOf` を反映）がすべてそのリポジトリ
    でなければ `AssembleError`（PR 4854 の t4731591604）。送り先を読めない・GitHub の URL でないものも違うとみなす。

    手順を流しブランチを作る前に確かめ、違えば何も送らずに止まる。文言には URL でなく `<所有者>/<リポジトリ>` だけを出す。"""
    want = target.push_repo
    if want is None:
        return
    try:
        found = repo_git.push_repos(target.remote)
    except git_mod.GitError as exc:
        raise AssembleError(f"{target.remote} の push の送り先を読めない（送らない）: {exc}") from None
    if not found or any(r is None or r.lower() != want.lower() for r in found):
        shown = ", ".join(r or "（GitHub のリポジトリでない）" for r in found) or "（無し）"
        raise AssembleError(f"{target.remote} の push の送り先 {shown} が PR を作る {want} でない（送らない）")


def _create_branch(work: _Work, branch: str) -> None:
    """作業場所でリリースブランチ `branch` を作って切り替え、作れたら `work.made` に記す。作れなければ `AssembleError`。

    `post-checkout` の hook は切り替えが済んだ後に動き、その終了コードが `switch` の終了コードになる。そこで失敗のときは
    HEAD がそのブランチを指すかを確かめ、指していれば今回作ったものとして片付けへ回す（PR 4854 の r4-4）。同名のブランチが
    既にあれば `switch` は切り替えずに失敗し、作業場所は detached HEAD のままなので、既存のブランチは消さない。"""
    created = work.git.attempt("switch", "--quiet", "--create", branch)
    if created.returncode == 0:
        work.made = branch
        return
    named = work.git.attempt("symbolic-ref", "--quiet", "--short", "HEAD")
    if named.returncode == 0 and named.stdout.strip() == branch:
        work.made = branch
    raise AssembleError(
        f"手元に {branch} を作れない（同名のブランチが残っていれば消し、post-checkout の hook が落ちたなら直してから打ち直す）: "
        f"{git_mod.mask_urls(created.stderr.strip())}"
    )


def assemble(root: Path, hub: GitHub, target: Target, strategy: Strategy, *, today: Callable[[], date] = date.today) -> Built:
    """リリースブランチを組み立てて PR を作る。材料は範囲の終点を取り出してから読む。`today` は CHANGELOG の見出しの日付。

    組み立ては範囲の終点から作る一時の作業場所で行い、送る前に止まっても送った後でも、その作業場所と作ったブランチを消す
    （`_workspace`）。`root` の作業場所はリモートに触れる操作と参照の解決にだけ使い、ブランチもファイルも変えない。

    `strategy` は CLI がメインディレクトリの HEAD のコミットから読んだ設定で、未コミットの編集を含まない（PR 4854 の r5-5）。

    資料の「マージ先:」「設定のバージョン:」は、push の前にマージ先の設定と HEAD の SHA を照会で読み（`read_base`）、版上げのコミットが
    リリースの設定を変えるならマージ先の HEAD を含むかを手元の Git で確かめる（含まなければ何も送らない）。PR を作った後に、
    PR の HEAD とマージ先の設定を 1 回の照会で読み直して（`read_pair`）本文を組む。読めない・PR が更新された・マージ先に
    追いついていなければ、本文を書かずに `BodyUnwritten`（#4795）。"""
    setting = _setting(strategy)
    if setting.kind == SpanKind.PR or not setting.versioned:
        raise NoReleasePr(
            f"リリース方式 {strategy.release_strategy}（承認の対象 {strategy.section['approval']['target']}）はバージョンアップの PR を作らない"
        )
    _require_channel(strategy, target.channel)
    repo_git = git_mod.Git(root)
    merge = _merge_of(release_config.read_base(hub, target.pr_base), hub, repo_git)
    pins: Optional[units.Pins] = None
    if setting.kind == SpanKind.UNITS:
        with _units_errors():
            pins = units.pin(repo_git, target.remote, target.production, target.required_units())
        span = _Span(None, pins.production, None)
    else:
        span = _Span(*_span(repo_git, target, setting.kind))
    with _workspace(repo_git, span[1]) as work:
        if pins is not None:
            span = _Span(None, _build_units(work.git, pins, _provisional(setting.formats)), None)
        branch, version, title, facts = _build(_Run(hub, target, setting, merge), work, today, span, pins, repo_git)
    number, url = _open_pr(hub, branch, target.pr_base, title)
    facts = _published_facts(hub, target, facts, number, repo_git)
    Publisher(hub).edit_body(number, materials_decide.render(facts))
    return Built(branch, version, number, url, facts)


def _published_facts(
    hub: GitHub, target: Target, facts: materials_decide.Facts, number: int, repo_git: git_mod.Git
) -> materials_decide.Facts:
    """作った PR の HEAD とマージ先の設定を 1 回の照会で読み直し、本文の届き方とマージ先・設定のバージョンを組み直す（#4795）。

    照会の失敗・push した SHA と違う HEAD（`PairMoved`）・マージ先に追いついていない・設定が読めないときは `BodyUnwritten`。"""
    try:
        pair = release_config.read_pair(hub, number, target.pr_base, facts.head)
        head_section = _project_section(pair.head.text, f"#{number} の HEAD")
        reached = _reached(head_section, _merge_of(pair, hub, repo_git), facts.head, target)
    except release_config.PairMoved as exc:
        raise BodyUnwritten(str(exc), number, refused=True) from None
    except GitHubError as exc:
        raise BodyUnwritten(f"#{number} の HEAD とマージ先の設定を読めない（{exc}）", number, refused=False) from None
    except (TrailError, branch_strategy.StrategyError, forms_decide.FormUnsupported) as exc:
        raise BodyUnwritten(str(exc), number, refused=True) from None
    return facts._replace(**reached._asdict())


def _build(
    run: _Run,
    work: _Work,
    today: Callable[[], date],
    span: _Span,
    pins: Optional[units.Pins],
    repo_git: git_mod.Git,
) -> tuple[str, str, str, materials_decide.Facts]:
    """一時の作業場所 `work`（HEAD が範囲の終点 `span`）でリリースブランチを組み、検査を通ったコミットを送る。
    返すのはブランチ名・次のバージョン・PR の題・資料の材料。

    リモートに触れる操作（タグ・リリースブランチの照会と送信）は、取得と同じ打った作業場所 `repo_git` で行う。相対パスの
    リモートの URL は打った場所を基準に解決されるためである（PR 4854 の r5-6）。作業場所は同じオブジェクトを共有するので、
    送るのは一時の作業場所で作ったコミットの SHA である。"""
    hub, target, setting = run.hub, run.target, run.setting
    read = _facts(work.path, run, span, remote_git=repo_git)
    facts = read.facts
    if target.is_production:
        opened = open_releases(hub, target, setting.formats)
        if opened:
            listed = ", ".join(f"#{n}" for n in opened)
            raise ReleaseOpen(f"{target.production} 宛てのリリースの PR {listed} が開いている（閉じた後に打ち直す）")
    branch_unit = _select_branch_unit(facts.planned, target.plugin)
    branch = setting.formats.branch_of(branch_unit.next)
    _require_push_to(repo_git, target)
    if repo_git.attempt("ls-remote", "--exit-code", "--heads", "--", target.remote, branch).returncode == 0:
        raise AssembleError(f"{target.remote} に {branch} が既にある（前の組み立ての PR を先に片付ける）")
    if pins is not None:  # 計画と同じ SHA から、名前だけ本物のリリースブランチで組み直す
        facts = facts._replace(head=_build_units(work.git, pins, branch))
    # 手順と commit の hook が今のブランチ名を読めるよう、リリースブランチは手順を流す前に作る。手元に同名のブランチが残って
    # いれば、ここで止まり、手順を流さない（PR 4854 の r3-1・r3-4）
    _create_branch(work, branch)
    allowed = _write(work.path, decl_mod.load(work.path), read, setting.formats, today)
    title = included_decide.RELEASE_TITLE.format(unit=branch_unit.plugin, version=branch_unit.next)
    message = f"{title}\n\n{record_decide.included_trailer(p.number for p in facts.pulls)}\n{_unit_trailers(read)}"
    head = _commit(work.git, message, allowed)
    # 指示書と設定の変化には、組み立てのコミット（手順の writes を含む）で変えたものも足す（承認するコミットの最終差分に合わせる）。
    # 改名を移動先だけにまとめると、設定のファイルを別名へ移したことを見逃すので、移動元も数える（PR 4854 の r2-1）
    committed = work.git.changed_files(facts.head, head, "--no-renames")
    written = changes_decide.instruction_changes(committed)
    # 届き方と届け先は、手順の writes が設定を変えたときだけ、そのコミットの設定から組み直して検査する（r3-1）。変えなければ
    # `_facts` が同じ中身の設定から組んだものを使い、読み直さない（r4 の r1-7）。検査は送る前に済ませる（r4 の r1-3）。リリースの
    # 設定がマージ先と違えば、版上げのコミットがマージ先の HEAD を含むかも送る前に手元の Git で確かめる（#4795）
    if _touches_setting(committed):
        facts = facts._replace(**_reached(_head_section(work.git, head), run.merge, head, target)._asdict())
    repo_git.run("push", "--quiet", "--", target.remote, ":".join((head, f"refs/heads/{branch}")))
    return branch, branch_unit.next, title, facts._replace(head=head, instructions=tuple(sorted({*facts.instructions, *written})))
