"""リリースブランチを組み立て、リリースの PR を作る（GitHub Actions の workflow が打つ）。承認資料の材料もここで組む（`collect`）。

手順（`assemble`）:

1. 設定のリリースの形を確かめる（扱わない形は止まる。I1）。範囲の取り方をリリース方式から決める（`since_decide.kind_of`）
2. リモートの本番ブランチ（とベースブランチ）を取得し、範囲の終点を決める。`release_branch` は本番ブランチの HEAD へ選んだ
   スプリント（`--units`）を集めた先頭、`trunk` は本番ブランチの HEAD、`merge_base_branch` はベースブランチの HEAD
3. 範囲の起点を決め（`trunk`・`release_branch` はバージョンの単位ごとの前のリリースの起点）、変わったファイルからバージョンを上げる
   単位と次のバージョンを決める。上げるものが無ければ何もせずに `not_applicable`
4. 含む PR の本文・コミット・変えたファイルを読み、PR を単位ごとに振り分けて変更点のブロックを組み（`notes_decide`）、伏せ字の
   検査に通す。本文を読めなければ `GitHubError`、提示のコメントの形が上限を超えれば `TooLong` で、何も書かずに止まる（I2）
5. 範囲の終点を取り出した、今回の組み立て専用の一時の作業場所（git worktree）で、書式の名前のリリースブランチを作り
   （同名のブランチが手元に残っていれば、手順を流す前に止まる）、保存先のアダプターでバージョンを書き、設定の手順
   （トークン消費の記録など）を流す。手順はリリースブランチの上で動く。CHANGELOG は書かない（I6）。`--prs` で PR を入れて
   組むときは、設定を固定した本番ブランチの先頭のコミットから読み、手順がある段階だけ、本番ブランチの先頭を取り出した別の
   作業場所で流して、手順が書いた差分を当てる（入れた PR の設定とスクリプトを承認の前に実行しない。`trusted_steps.write_pulled`）
6. 1 つのコミット（含む PR・単位ごとの PR・全単位の変更点の SHA-256 の行）にし、そのコミットから資料を組めると確かめてから
   リモートへ送り、リリースの PR（本番は本番ブランチ宛て、開発版はベースブランチ宛て）を作り、変更点のブロックを載せた承認資料を
   PR の本文に書く

送る前に止まっても送った後でも、一時の作業場所を無視するファイルごと消し、今回作ったリリースブランチを消す。打った作業場所
（`--root`）はリモートに触れる操作（取得・照会・送信）と参照の解決にだけ使い、ブランチもファイルも変えないので、組み立ての
間に利用者が作ったファイルは消えず、手順を直せば同じ作業場所で打ち直せる。

範囲の種類が `trunk` で `--prs`（`<番号>@<SHA>`）を渡すと、本番ブランチの最新コミットを起点に、一時の作業場所で本番ブランチへ
まだ入っていないスプリントの PR を指定順にマージしてから 3 以降を行う（本番ブランチそのものは変えない。#5119）。照会・取得・
含むかの検査は `pull_pins` が行う。PR の HEAD が渡した SHA と違えば `HeadsMoved`（I2）、組んだ HEAD が渡した HEAD を含まなければ
PR を作らない（I1）。

バージョンアップの PR を作らないリリース方式（`production_pr`・版数を持たない `merge_base_branch`）では組み立てず `NoReleasePr`。
ブランチの名前のバージョンは、バージョンを上げる単位のうち `--plugin` で渡したもの（省けば単位の順の先頭）のバージョンである。

本番のリリースは、本番ブランチ宛ての別のリリースの PR（head がリリースブランチの書式に合うかベースブランチ）が開いている
間は組まずに `ReleaseOpen` で止まる（#2441）。リモート名は `Target.remote` だけを使う（I8）。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import NamedTuple, Optional, Union

from ndf.adapters import git as git_mod
from ndf.adapters.github import FileAt, GitHub, GitHubError
from ndf.adapters.publish import Publisher
from ndf.core import branch_strategy, branch_strategy_legacy, release_config
from ndf.core.branch_strategy import Strategy
from ndf.core.merge_approval import TrailError
from ndf.domains.release import (
    assembled_pulls,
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
    trusted_steps,
    units,
    pull_pins,
    version_decide,
    workspace,
)
from ndf.domains.release import ndf_settings as decl_mod
from ndf.domains.release import placement as placement_mod
from ndf.domains.release import version_store as store_mod
from ndf.domains.release.since_decide import SpanKind
from ndf.domains.release.pull_pins import PullPin
from ndf.domains.release.workspace import AssembleError


class NothingToRelease(Exception):
    """バージョンを上げる単位が無い。"""


class NoReleasePr(Exception):
    """設定のリリース方式はバージョンアップの PR を作らない（`production_pr`・版数を持たない `merge_base_branch`）。"""


class ReleaseOpen(Exception):
    """本番ブランチ宛ての別のリリースの PR が開いている（閉じるまで組まない）。"""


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


class BodyUnwritten(Exception):
    """版上げの PR を作った後に、PR の本文の資料を組めなかった（本文は書かない。#4795）。

    `pr` は作った PR の番号、`refused` は照会の失敗でなく、照会の値で拒んだか（PR が更新された・マージ先に追いついていない）。
    `assemble` は打ち直さず（リモートにリリースブランチが既にあるとして止まる）、`materials --pr <番号>` で資料を作り直す。"""

    def __init__(self, reason: str, pr: int, refused: bool) -> None:
        super().__init__(
            f"{reason}。#{pr} の本文は書かなかった。`release-steps materials --pr {pr}` で資料を作り直し、その資料を PR の本文へ書いてから"
            "提示する（提示は本文の変更点のブロックをコミットの値と照らす）"
        )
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

    `prs` は `trunk` で本番ブランチへ入れてから組むスプリントの PR（#5119）。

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
    prs: tuple[PullPin, ...] = ()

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
    version: Optional[str]  # まとめの PR（上げる単位が無い）では None
    pr: int
    url: str
    facts: materials_decide.Facts
    bumped: bool = True  # 版上げのコミットを足したか（上げる単位があるか）
    bundled: tuple[int, ...] = ()  # 入れたスプリントの PR の番号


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
    pulled: Optional[units.Pins] = None  # 入れたスプリントの PR（`pull_pins.pin_pulls`。組んだ HEAD が全部を含むかを送る前に確かめる。I1）
    # PR を入れて組むときの、固定した本番ブランチの先頭の設定（PR 5177 の r1-1・r2-1・r7-7）。入れた PR の設定は使わない
    decl: Optional[decl_mod.NdfSettings] = None
    tip: Optional[str] = None  # まとめの PR（`--pr`）の、照会と照らした本番ブランチの先頭（`assembled_pulls.pinned_bundle_tip`）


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

    取得は `refs/pull/<番号>/head` の 1 回で、参照を作らない（`pull_pins.fetch_pull`。利用者のリモート追跡の参照
    `refs/remotes/<remote>/pull/<番号>` を書き換えない。PR 5177 の r2-2）。取得した SHA が照会の値と違えば `TrailError`（照会と取得の間に PR の HEAD が
    進んだか、リモートが `--repo` と別のリポジトリを指している）。取得の失敗は `GitError`。分岐点は、本番の PR（`pr`）と
    `merge_base_branch`（`base`）で本番ブランチと HEAD から求める。"""
    want = target.production if kind == SpanKind.PR else target.pr_base
    if pull.base_ref != want:
        raise AssembleError(f"#{pull.number} は {want} 宛てでない（{pull.base_ref}）")
    gather.fetch(repo_git, target.remote, target.production)
    if pull.base_ref != target.production:
        gather.fetch(repo_git, target.remote, pull.base_ref)
    sha = pull_pins.fetch_pull(repo_git, target.remote, pull.number)
    if sha != pull.head_sha:
        raise TrailError(
            f"#{pull.number} の照会で読んだ HEAD {pull.head_sha[:12]} と、{target.remote} から取得した HEAD {sha[:12]} が違う"
            f"（照会と取得の間に PR の HEAD が進んだか、{target.remote} が PR のリポジトリと別のリポジトリを指している）。打ち直す"
        )
    fork = repo_git.merge_base(target.ref(target.production), sha) if kind in (SpanKind.PR, SpanKind.BASE) else None
    return _Span(None, sha, fork)


@contextmanager
def _units_errors() -> Iterator[None]:
    """スプリントブランチを集める失敗（`units.UnitsError`）を `AssembleError` にする。"""
    try:
        yield
    except units.UnitsError as exc:
        raise AssembleError(str(exc)) from None


def branch_unit_name(names: Sequence[str], unit_name: Optional[str]) -> str:
    """リリースブランチの名前のバージョンを決める代表の単位（`unit_name` があればその単位、無ければ並びの先頭）。
    まとめの PR のバージョンの読み（`bundle_landed`）も同じ規則を呼ぶ。`unit_name` が並びに無ければ `AssembleError`。"""
    if unit_name is None:
        return names[0]
    if unit_name not in names:
        raise AssembleError(f"{unit_name} はバージョンを上げる対象に無い（上げるもの: {', '.join(names)}）")
    return unit_name


def _select_branch_unit(planned: Sequence[version_decide.Planned], unit_name: Optional[str]) -> version_decide.Planned:
    """リリースブランチの名前のバージョンを決める単位の計画（`unit_name` が None なら単位の順の先頭）。"""
    chosen = branch_unit_name([p.plugin for p in planned], unit_name)
    return next(p for p in planned if p.plugin == chosen)


def _write(root: Path, decl: decl_mod.NdfSettings, read: _Read) -> list[str]:
    """保存先でバージョンを書き、設定の手順を流す。書き換えてよいパスの前置き（保存先の `paths()`・書いたファイル・流した手順の
    `writes`）を返す。CHANGELOG は書かず、書いてよいパスにも足さない（変更点は PR の本文が持つ。I6）。"""
    allowed = trusted_steps.write_versions(read.store, read.facts.planned)
    allowed.update(trusted_steps.run_steps(root, decl, read.facts))
    return sorted(allowed)


def _commit(repo_git: git_mod.Git, message: str, allowed: Sequence[str]) -> str:
    """1 つのコミットにする（送らない）。書き換えたファイルが無ければ空のコミットにする（保存先 `tag` で手順が何も書かないとき）。

    書き換えてよいパスの外が変わっていれば、コミットせずに `AssembleError`（設定の手順が申告せずに書いたファイルを送らない）。
    送るのは、そのコミットから資料を組めると確かめた後（`assemble`。検査に落ちてリモートにブランチだけを残さない）。"""
    trusted_steps.require_declared(repo_git.status_paths(), allowed)
    repo_git.run("add", "--all")
    repo_git.run("commit", "--quiet", "--allow-empty", "-m", message)
    return repo_git.rev_parse("HEAD")


def _open_pr(hub: GitHub, branch: str, base: str, title: str) -> tuple[int, str]:
    """本文を空にして PR を作る。本文は、作った PR の HEAD とマージ先の設定を読み直してから書く（`_published_facts`）。"""
    made = hub.rest("POST", f"/repos/{hub.repo}/pulls", {"title": title, "head": branch, "base": base, "body": ""})
    return int(made["number"]), str(made["html_url"])


def _since_by_unit(
    repo_git: git_mod.Git, run: _Run, store: store_mod.VersionStore, fork: Optional[str], published: gather.RemoteTags
) -> dict[str, str]:
    """単位ごとの範囲の起点（I4）。単位は保存先の `units()`。起点はタグと本番ブランチの履歴から読み、タグを取得するので、
    `repo_git` には取得と同じ打った作業場所を渡す。本番ブランチは、照会で固定した先頭 `run.tip`（まとめの PR の `materials --pr`）
    があればそれを読む。リモート追跡の参照は別の作業場所の取得でも進み、版数を確かめたコミットと別の履歴を読みうる（PR 5197 の r5-5）。"""
    target, setting = run.target, run.setting
    found = store.units()
    production_ref = run.tip or target.ref(target.production)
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
    """バージョンを持つ設定の計画（既にある版上げの PR では `_pulled_plan`、ほかは `_plan`）。持たない設定では空。

    まとめの PR（上げる単位が無いまとめ。#5119）は空の計画を返す。既にあるまとめの PR（`materials --pr`）は計画せず、今の HEAD が
    版数を変えていないことを確かめる（`assembled_pulls.require_bundle_kept`）。スプリントの PR を入れて組むとき（`--prs`）は、上げる単位が無く
    （`NothingToRelease`）、設定がまとめの PR の対象（`route_decide.bundle_pull_unsupported`）なら空の計画で続ける。"""
    change_list, decl, published = read
    if not run.setting.versioned:
        return []
    if pull is not None:
        if run.tip is not None:  # 照会で固定したマージ先の設定でまとめの PR（`assembled_pulls.pinned_bundle_tip`）
            assembled_pulls.require_bundle_kept(
                scope.repo_git, run.hub.repo, run.tip or run.target.ref(pull.base_ref), scope.until, pull.number
            )
            return []
        return _pulled_plan(scope, run, change_list, decl, pull)
    try:
        return _plan(scope, run, change_list, decl, published, shown)
    except NothingToRelease as exc:
        if run.pulled is None or not run.pulled.units:
            raise
        why = route_decide.bundle_pull_unsupported(run.setting.strategy)
        if why is not None:
            raise NothingToRelease(f"{exc}（上げる単位の無いまとめの PR も作れない: {why}）") from None
        return []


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

    届き方と届け先の行は、メインディレクトリの設定でなく範囲の終点 `until` の設定から組む。`until` はリリースの PR の HEAD
    （`production_pr` では本番の PR の HEAD、ほかはリリースのコミットを載せる元）で、承認の質問も同じ PR の HEAD の設定から
    組む（`reading.pull_release_facts`）。メインディレクトリの設定で組むと、届け先を変える PR では資料に変更前の届け先が、
    質問に変更後の届け先が載る（PR 4854 の r2-1）。どの方式でも `until` のコミットの中身を読み、作業場所の未コミットの
    変更は使わない。`assemble` は版上げのコミットが設定を変えたときだけ、そのコミットの設定から組み直す（r3-1）。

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


def _eligible_outside(
    scope: gather.Scope, run: _Run, published: gather.RemoteTags, by_since: Mapping[str, dict[int, str]], unit: str, inner: gather.Inner
) -> dict[int, str]:
    """単位の外の PR を集める範囲（`gather.outside_span`）の PR の番号からコミットの SHA への対応（除く番号を外したもの）。

    範囲の起点が `by_since` にあれば読んだコミットを使い、無ければ `_included` と同じ `inner` を渡して重なるマージの内側を読み直さない。"""
    hub, target, setting = run.hub, run.target, run.setting
    lookup = gather.BumpLookup(setting.formats, target.remote, target.production, setting.strategy.section["merge"], published)
    span = gather.outside_span(scope, hub, setting.kind, lookup, scope.since_by_unit[unit])
    reached = by_since.get(span.start)
    if reached is None:
        reached = gather.included_commits(scope.repo_git, span.start, scope.until, target.production, setting.formats, inner)
    return {n: sha for n, sha in reached.items() if n not in span.excluded}


def _facts(
    root: Path,
    run: _Run,
    span: _Span,
    remote_git: Optional[git_mod.Git] = None,
    pull: Optional[release_config.PullState] = None,
    local_git: Optional[git_mod.Git] = None,
) -> _Read:
    """作業場所（HEAD が範囲の終点）から承認資料の材料を読む。バージョンを持つ設定で上げるものが無ければ `NothingToRelease`。

    `span.until` は解決済みのコミットの SHA で、設定・集計・資料の HEAD に共用する（参照を読み直すと、その間に別の worktree の
    取得で参照が進み、設定と資料の HEAD が別のコミットを指しうる。PR 4854 の r2-2）。`span.shown` は文言に書く終点の名前。

    変わったファイルと含む PR は、同じ範囲の起点ごとに 1 回だけ読み、バージョンの判定・指示書の集計・単位ごとの含む PR で共有する。
    `production_pr` では承認の対象の本番の PR（`--pr`）を含む PR に必ず入れ、件名に番号が無くても CI を集める。

    版上げの PR を組む設定では、単位の外の PR を集める範囲（`gather.outside_span`）の PR（`_eligible_outside`）も読み、含む PR と
    合わせた本文を 1 度だけ取得してから、変えたファイルで単位へ振り分ける（`placement.place_pulls`。振り分けが本文の中身を読むため、取得の後に置く）。

    `remote_git` はリモートに触れる操作（タグの照会と取得）を打つ作業場所で、`root` が一時の作業場所のときは打った作業場所を
    渡す。相対パスのリモートの URL は打った場所を基準に解決されるので、一時の作業場所からは同じリモートを指せない（PR 4854 の
    r5-6）。省けば `root` で打つ。`local_git` は `root` で打つ `Git`（一時の作業場所の `work.git`。承認前の PR を入れた作業場所では
    外部の駆動を止めた保護をマージ結果の計算にも引き継ぐ。PR 5197 の r3-1）で、省けば `root` の `Git` を作る。

    「マージ先:」「設定のバージョン:」は `run.merge` から、`pull`（既にある版上げの PR）の計画は `_pulled_plan` で組む（#4795）。"""
    hub, target, setting = run.hub, run.target, run.setting
    shown, until, fork = span
    repo_git = local_git if local_git is not None else git_mod.Git(root)
    net_git = remote_git or repo_git
    reached = _reached(_head_section(repo_git, until), run.merge, until, target)
    decl = run.decl if run.decl is not None else decl_mod.load(root)  # PR を入れたときは本番ブランチの設定を読む
    published = gather.RemoteTags(net_git, target.remote)  # 起点・出し済みのバージョン・タグの今のバージョンで 1 回だけ読む
    store = store_mod.only_published(store_mod.load(root, setting.strategy, hub.repo), published.names)
    found = store.units()
    setting.formats.require_unit_names(u.name for u in found)
    since_by_unit = _since_by_unit(net_git, run, store, fork, published)
    paths_by_since = {s: repo_git.changed_files(s, until) for s in set(since_by_unit.values())}
    change_list = gather.changes(paths_by_since, since_by_unit, found, decl)
    scope = gather.Scope(repo_git, store, found, since_by_unit, until)
    planned = _bumps_of(scope, run, (change_list, decl, published), shown or until, pull)
    used = sorted({since_by_unit[p.plugin] for p in planned} or set(since_by_unit.values()))
    included = _included(run, scope._replace(repo_git=net_git), published, planned, used)
    facts = materials_decide.Facts(
        target.channel,
        tuple(planned),
        tuple(included.fetched[n] for n in sorted(included.fetched) if n in included.numbers or n in included.placement.outside),
        tuple(change_list),
        tuple(changes_decide.instruction_changes(sorted({p for s in used for p in paths_by_since[s]}))),
        until,
        reached.approval,
        setting.versioned,
        reached.base,
        reached.config_oid,
        reached.deliveries,
        before=reached.before,
        representative=included.representative,
        outside=included.placement.outside,
        unplaced=included.placement.unplaced,
    )
    return _Read(facts, store, included.by_unit, included.placement.placed)


class _Included(NamedTuple):
    """範囲の含む PR: 番号・単位ごとの番号・本文を読めた PR・代表の単位（変更点を組まなければ空）・単位への振り分け。"""

    numbers: set[int]
    by_unit: Mapping[str, frozenset[int]]
    fetched: Mapping[int, materials_decide.PullFact]
    representative: str
    placement: placement_mod.Placement


def _included(
    run: _Run, scope: gather.Scope, published: gather.RemoteTags, planned: Sequence[version_decide.Planned], used: Sequence[str]
) -> _Included:
    """範囲の起点 `used` から含む PR を集め、版上げの PR を組む設定では単位の PR を絞り（`own_pulls`）、単位の外の PR を足して振り分ける。

    `scope.repo_git` はリモートに触れられる打った作業場所である（直前の終点の取得が相対パスのリモートを解決する）。"""
    target, setting = run.target, run.setting
    inner: gather.Inner = {}  # 起点ごとの範囲で、同じマージの内側を読み直さない
    commits_by_since = {s: gather.included_commits(scope.repo_git, s, scope.until, target.production, setting.formats, inner) for s in used}
    by_unit = {p.plugin: frozenset(commits_by_since[scope.since_by_unit[p.plugin]]) for p in planned}
    # 版上げの PR を組む設定だけ変更点を組む。上げる単位が無い（まとめの PR）なら、単位ごとに組まず、範囲の含む PR を載せる
    composing = setting.versioned and setting.kind != SpanKind.PR and bool(planned)
    representative = _select_branch_unit(planned, target.plugin).plugin if composing else ""
    by_unit = placement_mod.own_pulls(scope, by_unit, commits_by_since, representative) if composing else by_unit
    numbers = {n for got in (by_unit if composing else commits_by_since).values() for n in got}
    if setting.kind == SpanKind.PR and target.pr is not None:
        numbers.add(target.pr)
    eligible = _eligible_outside(scope, run, published, commits_by_since, representative, inner) if composing else {}
    fetched = {f.number: f for f in gather.pull_facts(run.hub, sorted(numbers | set(eligible)))}
    placement = placement_mod.Placement({}, (), ())
    if composing:
        placement = placement_mod.place_pulls(scope, by_unit, (commits_by_since, eligible), fetched, representative)
    return _Included(numbers, by_unit, fetched, representative, placement)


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


def read_config(hub: GitHub, target: Target) -> Config:
    """資料のマージ先と設定のバージョンを読む照会（`collect` へ渡す）。`--pr` を渡せば、その PR の今のマージ先と HEAD の設定を並べて
    読み（`read_pair`）、渡さなければ PR を作る前の集計として、マージ先の設定と HEAD の SHA だけを読む（`read_base`）。"""
    if target.pr is None:
        return release_config.read_base(hub, target.pr_base)
    pull = hub.pull(target.pr)
    return release_config.read_pair_of(hub, pull)


def collect(root: Path, hub: GitHub, target: Target, strategy: Strategy, config: Optional[Config] = None) -> materials_decide.Facts:
    """承認資料の材料（版上げの計画と、組み立てと同じ変更点を含む。ブランチを残さない）。上げるものが無ければ `NothingToRelease`。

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
        # まとめの PR かは範囲と保存先を選ぶ前に照会で固定した設定で決め、以降もその設定と先頭で組む（PR 5197 の r5-4・r5-5）
        pinned = assembled_pulls.pinned_bundle_tip(repo_git, target.ref(config.pull.base_ref), config)
        if pinned is None and setting.kind == SpanKind.PR:
            return _facts(root, run, span).facts
        tip = pinned.tip if pinned is not None else None
        if pinned is not None:
            _require_channel(pinned.strategy, target.channel)
            merge = run.merge._replace(contains=lambda head: repo_git.is_ancestor(pinned.tip, head))
            run = replace(run, setting=_setting(pinned.strategy), merge=merge)
        run = replace(run, decl=_assembled_settings(repo_git, run.target, span.until, config.pull, tip), tip=tip)
        with workspace.workspace(repo_git, span.until, hookless=True) as work:  # 承認前の PR の Git フックを起動しない（#5187）
            return _facts(work.path, run, span, remote_git=repo_git, pull=config.pull, local_git=work.git).facts
    if setting.kind == SpanKind.UNITS:
        selected = target.required_units()
        with (
            _units_errors(),
            units.scratch(repo_git, target.remote, target.production, selected, _provisional(setting.formats)) as made,
        ):
            return _with_notes(_facts(made.path, run, _Span(None, made.head, None), remote_git=repo_git), Publisher(hub)).facts
    shown, until, fork = _span(repo_git, target, setting.kind)
    if repo_git.rev_parse("HEAD") != until:
        raise AssembleError(f"worktreeの HEAD が {shown} の HEAD でない（範囲の終点で打つ）")
    return _with_notes(_facts(root, run, _Span(shown, until, fork)), Publisher(hub)).facts


def _assembled_settings(
    repo_git: git_mod.Git, target: Target, until: str, pull: release_config.PullState, pinned: Optional[str]
) -> Optional[decl_mod.NdfSettings]:
    """既にある版上げの PR を `--prs` で組んだとき、組み立てで使ったリリースの設定（版上げのコミットの `Ndf-Settings-From` の行が
    指す本番ブランチのコミットの設定）。行が無ければ None で、呼び手は PR の HEAD の設定を読む（PR 5177 の r7-6）。

    版上げのコミットは、マージ先の HEAD から PR の HEAD までを first-parent で辿り、「含む PR」の行を持つ最も新しいコミットである
    （組み立ての後に直しのコミットを積んでも読む）。まとめの PR には版上げのコミットが無いので、入れた PR の設定は使わず、照会と
    照らした本番ブランチの先頭 `pinned` の設定を読む（PR 5197 の r3-8）。"""
    if pinned is not None:
        return decl_mod.load_at(repo_git, pinned)
    tip = repo_git.rev_parse(target.ref(pull.base_ref))
    approved = _bump_message(repo_git, tip, until)
    sha = record_decide.settings_from_message(approved) if approved is not None else None
    return decl_mod.load_at(repo_git, sha) if sha is not None else None


def _bump_message(repo_git: git_mod.Git, tip: str, until: str) -> Optional[str]:
    """`tip..until` を first-parent で新しい順に辿り、「含む PR」の行を持つ最初のコミット（版上げのコミット）のメッセージ。
    無ければ None。"""
    messages = repo_git.log_of(f"{tip}..{until}", "--first-parent", "--format=%B%x00").split("\0")
    return next((m for m in messages if record_decide.included_from_message(m.strip()) is not None), None)


def _build_units(repo_git: git_mod.Git, pins: units.Pins, branch: str) -> str:
    with _units_errors():
        return units.build(repo_git, pins, branch)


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


def assemble(root: Path, hub: GitHub, target: Target, strategy: Strategy) -> Built:
    """リリースブランチを組み立てて PR を作る。材料は範囲の終点を取り出してから読み、変更点を組んで長さを確かめてから書く。

    組み立ては範囲の終点から作る一時の作業場所で行い、送る前に止まっても送った後でも、その作業場所と作ったブランチを消す
    （`workspace.workspace`）。`root` の作業場所はリモートに触れる操作と参照の解決にだけ使い、ブランチもファイルも変えない。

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
    unsupported = route_decide.bundle_unsupported(strategy) if target.prs else None
    if unsupported is not None:
        raise AssembleError(f"--prs で未マージのスプリントの PR を入れて組めない設定である: {unsupported}")
    repo_git = git_mod.Git(root)
    merge = _merge_of(release_config.read_base(hub, target.pr_base), hub, repo_git)
    pins: Optional[units.Pins] = None
    pulled: Optional[units.Pins] = None
    if setting.kind == SpanKind.UNITS:
        with _units_errors():
            pins = units.pin(repo_git, target.remote, target.production, target.required_units())
        span = _Span(None, pins.production, None)
    elif target.prs:
        pulled = pull_pins.pin_pulls(hub, repo_git, target)
        span = _Span(None, pulled.production, None)
    else:
        span = _Span(*_span(repo_git, target, setting.kind))
    decl = decl_mod.load_at(repo_git, pulled.production) if pulled is not None else None  # 入れた PR の設定を使わない
    with workspace.workspace(repo_git, span[1], hookless=pulled is not None) as work:  # 入れた PR の Git フックを起動しない（#5187）
        if pins is not None:
            span = _Span(None, _build_units(work.git, pins, _provisional(setting.formats)), None)
        elif pulled is not None:
            span = _Span(None, _build_units(work.git, pulled, _provisional(setting.formats)), None)
        publisher = Publisher(hub)  # 伏せ字の検査と本文の書き込みで公開範囲の照会の結果を共有する
        run = _Run(hub, target, setting, merge, pulled, decl)
        branch, version, title, facts = _build(run, work, publisher, span, pins, repo_git)
    number, url = _open_pr(hub, branch, target.pr_base, title)
    facts = _published_facts(hub, target, facts, number, repo_git)
    # 変更点のブロックの内側は打つ環境に依らない規則で検査する（SHA-256 を求めた文字列と同じにする）
    publisher.edit_body(number, materials_decide.render(facts), steady=notes_decide.inner_spans)
    bundled = tuple(pull_pins.pinned_number(name) for name, _, _ in pulled.units) if pulled is not None else ()
    return Built(branch, version, number, url, facts, bumped=version is not None, bundled=bundled)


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


def _require_free_branch(repo_git: git_mod.Git, target: Target, branch: str) -> None:
    """送り先に書けて、`branch` がまだ無いこと（前の組み立ての PR が残っていれば、先に片付けてもらう）。"""
    _require_push_to(repo_git, target)
    if repo_git.remote_head(target.remote, branch) is not None:
        raise AssembleError(f"{target.remote} に {branch} が既にある（前の組み立ての PR を先に片付ける）")


def _require_none_open(hub: GitHub, target: Target, setting: _Setting) -> None:
    """本番ブランチ宛てのリリースの PR が開いていないこと（開いていれば、閉じた後に打ち直す）。"""
    if target.is_production:
        opened = assembled_pulls.open_releases(hub, target.production, target.base, setting.formats, setting.strategy)
        if opened:
            listed = ", ".join(f"#{n}" for n in opened)
            raise ReleaseOpen(f"{target.production} 宛てのリリースの PR {listed} が開いている（閉じた後に打ち直す）")


def _release_message(run: _Run, read: _Read, title: str) -> str:
    """版上げのコミットのメッセージ（題・含めた PR・単位・変更点・資料の設定のトレーラー）。"""
    trailers = (
        f"{record_decide.included_trailer(p.number for p in read.facts.pulls)}\n{_unit_trailers(read)}{notes_trailers(read.facts.notes)}"
    )
    if run.pulled is not None:  # 資料を作り直すときに、変更を同じ設定で分類する（PR 5177 の r7-6）
        trailers += f"{record_decide.settings_trailer(run.pulled.production)}\n"
    return f"{title}\n\n{trailers}"


def _build_bundle(
    run: _Run, work: workspace.Work, facts: materials_decide.Facts, repo_git: git_mod.Git
) -> tuple[str, Optional[str], str, materials_decide.Facts]:
    """上げる単位が無いとき、版上げのコミットを足さずに、スプリントの PR を入れた最後のマージコミットをまとめのブランチ
    （`names_decide.bundle_branch`）へ送る。返すのはブランチ名・None（バージョンを上げない）・PR の題・資料の材料。

    まとめの PR は版数を変えない PR である。送る前に本番ブランチの先頭と比べ（`assembled_pulls.require_kept` が `tagging.bundle_drift`
    を呼ぶ）、変わっていれば PR を作らずに止まる（公開はタグを作るのに、リリース記録を書かない PR にしない）。キューへ入れられない構成でも止まる。"""
    target = run.target
    pulled = run.pulled
    if pulled is None or not pulled.units:
        raise AssembleError("バージョンを上げる単位が無く、入れるスプリントの PR も無い（まとめの PR を作れない）")
    numbers = sorted(pull_pins.pinned_number(name) for name, _, _ in pulled.units)
    branch = names_decide.bundle_branch(numbers)
    title = included_decide.BUNDLE_TITLE.format(numbers=", ".join(f"#{n}" for n in numbers))
    assembled_pulls.require_queue_takes_bundle(run.hub, target.production, run.setting.strategy)
    _require_free_branch(repo_git, target, branch)
    head = work.git.rev_parse("HEAD")
    pull_pins.require_contains(work.git, head, pulled)
    hint = "版数の変更はスプリントの PR から外して打ち直す"
    assembled_pulls.require_kept(work.git, run.hub.repo, pulled.production, head, "スプリントの PR ", hint)
    repo_git.run("push", "--quiet", "--", target.remote, ":".join((head, f"refs/heads/{branch}")))
    return branch, None, title, facts._replace(head=head)


def _build(
    run: _Run,
    work: workspace.Work,
    publisher: Publisher,
    span: _Span,
    pins: Optional[units.Pins],
    repo_git: git_mod.Git,
) -> tuple[str, str, str, materials_decide.Facts]:
    """一時の作業場所 `work`（HEAD が範囲の終点 `span`）でリリースブランチを組み、検査を通ったコミットを送る。
    返すのはブランチ名・次のバージョン・PR の題・資料の材料。

    リモートに触れる操作（タグ・リリースブランチの照会と送信）は、取得と同じ打った作業場所 `repo_git` で行う。相対パスの
    リモートの URL は打った場所を基準に解決されるためである（PR 4854 の r5-6）。作業場所は同じオブジェクトを共有するので、
    送るのは一時の作業場所で作ったコミットの SHA である。

    `run.pulled` は入れたスプリントの PR（`pull_pins.pin_pulls`）で、送る前に、版上げのコミットがその HEAD をすべて祖先に持つことを確かめる（I1）。"""
    hub, target, setting = run.hub, run.target, run.setting
    read = _with_notes(_facts(work.path, run, span, remote_git=repo_git, local_git=work.git), publisher)
    check_length(materials_decide.render(read.facts), _unit_inputs(read))
    facts = read.facts
    _require_none_open(hub, target, setting)
    if not facts.planned:  # 上げる単位が無い（まとめの PR。I4）
        return _build_bundle(run, work, facts, repo_git)
    branch_unit = _select_branch_unit(facts.planned, target.plugin)
    branch = setting.formats.branch_of(branch_unit.next)
    _require_free_branch(repo_git, target, branch)
    if pins is not None:  # 計画と同じ SHA から、名前だけ本物のリリースブランチで組み直す
        facts = facts._replace(head=_build_units(work.git, pins, branch))
    # 手順と commit の hook が今のブランチ名を読めるよう、リリースブランチは手順を流す前に作る。手元に同名のブランチが残って
    # いれば、ここで止まり、手順を流さない（PR 4854 の r3-1・r3-4）。PR を入れたときは `trusted_steps.write_pulled` が、本番側の作業場所で同名の
    # ブランチを作って手順を流し、その作業場所を片付けた後に、ここの作業場所でリリースブランチを作る（PR 5177 の r7-4）
    if run.pulled is None or run.decl is None:
        workspace.create_branch(work, branch)
        allowed = _write(work.path, decl_mod.load(work.path), read)
    else:
        trusted = trusted_steps.Trusted(run.pulled.production, run.decl, setting.strategy, hub.repo)
        allowed = trusted_steps.write_pulled(trusted, repo_git, work, branch, (read.facts, read.store))
    title = included_decide.RELEASE_TITLE.format(unit=branch_unit.plugin, version=branch_unit.next)
    head = _commit(work.git, _release_message(run, read, title), allowed)
    if run.pulled is not None:
        pull_pins.require_contains(work.git, head, run.pulled)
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
