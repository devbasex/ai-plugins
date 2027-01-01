"""メインリポジトリの設定 `queue.sub_patrols` から、サブリポジトリの巡回の種類ごとに、動かすかと頻度を決める（#7256）。

設定はメインリポジトリの共有の設定（`.ndf/settings.json`）にある。種類ごとの決め方は次のとおり。

| メインの設定 | 動かすか | 頻度 |
| --- | --- | --- |
| 種類を書いた | 動かす | 書いた値。書いていない値は、サブリポジトリの今の既定 |
| サブリポジトリを書いたが、種類が無い | 動かさない | — |
| `same_as_main` | メインが動かしていれば動かす | メインの値 |
| サブリポジトリを書いていない | 棚卸しと文書の巡回だけを動かす | サブリポジトリの今の既定 |

依存の巡回だけは、サブリポジトリ自身の `queue.dependencies` が偽なら、どう選んでいても動かさない（#7779）。頻度はどのリポジトリでも同じで、設定に
書く項目は無い。Vision への提案も、サブリポジトリ自身のトグルが Off か、間隔が 0 なら動かさない（#7961）。

計画に設定を持つメインが 2 つ以上あれば、どれか 1 つでも動かすなら動かし、頻度は動かすメインの短い方にする。
設定を持つメインが無いか、リポジトリ自身がメイン（自分の `queue.sub_patrols` を持ち、ほかのメインに書かれていない）なら、この設定では
決めない（`None`。サブリポジトリとして扱わない）。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core import settings, sub_repository
from ndf.core.setting_decisions import value_errors
from ndf.domains.queue import debt_run, discover_run, doc_patrol_run, health, judge_materials, proposal_run, stocktake_run
from ndf.domains.queue.dependency_kinds import KEY as DEPENDENCIES
from ndf.domains.queue.dependency_kinds import SETTING as DEPENDENCIES_SETTING
from ndf.domains.queue.dependency_services import POLICY
from ndf.domains.queue.shape import VERSIONED
from ndf.domains.run import destination

KEY = sub_repository.PATROLS_KEY
SAME_AS_MAIN = "same_as_main"
# 巡回の種類（設定に書く語）
DISCOVER, DEBT, HEALTH, STOCKTAKE, DOCS = "discover", "debt", "health", sub_repository.STOCKTAKE, sub_repository.DOCS
PROPOSALS = proposal_run.KEY
# 種類の、人が読む名前
LABELS = {
    DISCOVER: "課題発見",
    DEBT: "負債の測定とリファクタリング",
    HEALTH: "健全さの見張り",
    STOCKTAKE: "棚卸し",
    DOCS: "文書の巡回",
    DEPENDENCIES: "依存の巡回",
    PROPOSALS: "Vision への提案",
}
KINDS = tuple(LABELS)
# 設定に書いていないサブリポジトリでも、今と同じく動かす種類
UNLISTED = sub_repository.KEPT_PATROLS
# 頻度の項目。数え方は今の設定（秒・本・日・行）と同じ
INTERVAL, MERGED, DAYS, AUDIT_DAYS, LINES = "interval_seconds", "merged_pulls", "days", "audit_days", "changed_lines"
# 課題発見の、待っている Issue が少なくなったときにも始めるしきい値と、最短の間隔。`same_as_main` のときだけ頻度に入る
BELOW, MIN_SECONDS = "below", "min_seconds"
# 頻度の項目のすべて。健全さの見張りの頻度には、このほかに、自分の間隔を持つ見るものの ID → 秒が入る
FIELDS = (INTERVAL, MERGED, DAYS, AUDIT_DAYS, LINES, BELOW, MIN_SECONDS)
# 0 が「その契機では動かさない」を表す項目
_ZERO_IS_OFF = (MERGED, DAYS, AUDIT_DAYS, LINES)

Frequency = dict[str, float]


class Patrol(NamedTuple):
    """サブリポジトリの巡回 1 種類の決まり。`chosen` は、書いていないサブリポジトリの今までどおりの巡回でなく、メインが選んだか。

    `frequency` に `INTERVAL` の無い棚卸しは、間隔でなくリリースごとに流す（バージョンを持つリポジトリの今の既定）。"""

    runs: bool
    chosen: bool = False
    same_as_main: bool = False
    frequency: Mapping[str, float] = {}


OFF = Patrol(False)


def patrols_in(main: Path, env: Mapping[str, str]) -> Optional[dict[str, Any]]:
    """メインディレクトリ `main` の、サブリポジトリ（`owner/repo` の小文字）→ 設定の値。書いていなければ None。
    誤った種類や頻度の値は、誤りの場所を示して `SettingsError`。"""
    got = settings.Settings(main, main, env).resolve(KEY)
    if got.scope == settings.DEFAULT:
        return None
    errors = value_errors(got.value, got.definition)
    if errors:
        raise settings.SettingsError(f"{got.path} の {KEY} が誤り: {'; '.join(errors)}")
    return {name.lower(): value for name, value in got.value.items()}


def _discover_default(root: Path, env: Mapping[str, str]) -> Frequency:
    timing = discover_run.timing_of(str(root), env)
    return {INTERVAL: timing.interval, BELOW: timing.below, MIN_SECONDS: timing.min_seconds}


def _debt_default(root: Path, env: Mapping[str, str]) -> Frequency:
    timing = debt_run.patrol_timing(str(root), env)
    return {MERGED: timing.merged_pulls, DAYS: timing.days, AUDIT_DAYS: timing.audit_days}


def _health_default(root: Path, _env: Mapping[str, str]) -> Frequency:
    return {INTERVAL: health.health_interval(), **health.own_intervals(root)}


def _stocktake_default(root: Path, _env: Mapping[str, str]) -> Frequency:
    form = judge_materials.repo_rules(destination.config_in(root), "")["release"]
    return {INTERVAL: stocktake_run.interval()} if form is None or form[VERSIONED] is False else {}


def _docs_default(root: Path, _env: Mapping[str, str]) -> Frequency:
    setting = doc_patrol_run.base_setting(root)
    return {LINES: doc_patrol_run.default_lines() if setting is None else setting.changed_lines}


def _dependencies_default(_root: Path, _env: Mapping[str, str]) -> Frequency:
    return {INTERVAL: limits.value(POLICY, "interval")}


def _proposals_default(root: Path, env: Mapping[str, str]) -> Frequency:
    return {INTERVAL: proposal_run.proposal_interval(root, env)}


def _allows_proposals(root: Path, env: Mapping[str, str]) -> bool:
    """リポジトリ `root` 自身の設定が、自動の提案を使い（トグル）、止めていないか。"""
    return settings.Settings(root, root, env).feature(proposal_run.FEATURE) and proposal_run.proposal_interval(root, env) > 0


def allows_dependencies(root: Path, env: Mapping[str, str]) -> bool:
    """リポジトリ `root` 自身の設定が、依存の巡回を止めていないか。"""
    return bool(settings.Settings(root, root, env).resolve(DEPENDENCIES_SETTING).value)


# 種類 → リポジトリの今の頻度を読む口
_DEFAULTS: dict[str, Callable[[Path, Mapping[str, str]], Frequency]] = {
    DISCOVER: _discover_default,
    DEBT: _debt_default,
    HEALTH: _health_default,
    STOCKTAKE: _stocktake_default,
    DOCS: _docs_default,
    DEPENDENCIES: _dependencies_default,
    PROPOSALS: _proposals_default,
}
# 種類 → リポジトリ自身の設定が、その巡回を許すか（無い種類は、いつも許す）
_ALLOWS: dict[str, Callable[[Path, Mapping[str, str]], bool]] = {DEPENDENCIES: allows_dependencies, PROPOSALS: _allows_proposals}


def _allows(root: Path, kind: str, env: Mapping[str, str]) -> bool:
    return kind not in _ALLOWS or _ALLOWS[kind](root, env)


def _same_as(main: Path, sub: Path, kind: str, env: Mapping[str, str]) -> Patrol:
    if kind == DOCS and doc_patrol_run.base_setting(main) is None:  # メインが文書を巡回していない
        return OFF
    if not _allows(main, kind, env):
        return OFF
    # 棚卸しの間隔は所有PC の設定なのでメインと同じ値になり、リリースごとに流すかだけがサブリポジトリの形で決まる
    return Patrol(True, True, True, _DEFAULTS[kind](sub if kind == STOCKTAKE else main, env))


def _patrol_of(main: Path, listed: Mapping[str, Any], name: str, sub: Path, kind: str, env: Mapping[str, str]) -> Patrol:
    """1 つのメインの設定 `listed` から見た、サブリポジトリ `name` の種類 `kind` の決まり。"""
    if name not in listed:
        return Patrol(True, frequency=_DEFAULTS[kind](sub, env)) if kind in UNLISTED else OFF
    if not _allows(sub, kind, env):  # 止めたリポジトリの依存は外へ送らず、提案も作らない
        return OFF
    if listed[name] == SAME_AS_MAIN:
        return _same_as(main, sub, kind, env)
    if kind not in listed[name]:
        return OFF
    current = {k: v for k, v in _DEFAULTS[kind](sub, env).items() if k not in (BELOW, MIN_SECONDS)}
    return Patrol(True, True, frequency=_with_written(kind, current, listed[name][kind]))


def _with_written(kind: str, current: Mapping[str, float], written: Mapping[str, float]) -> Frequency:
    """今の頻度 `current` に、メインが書いた頻度を重ねる。健全さの見張りの、自分の間隔を持つ見るものは、書いた間隔より早くは測らない。"""
    if kind == HEALTH and INTERVAL in written:
        return {f: max(v, written[INTERVAL]) for f, v in current.items()} | written
    return {**current, **written}


def _shorter(field: str, values: Iterable[float]) -> float:
    """頻度の項目 `field` の、いちばん早く次の巡回が来る値。しきい値 `BELOW` は大きいほど早く来る。"""
    if field == BELOW:
        return max(values)
    return min((v for v in values if v > 0 or field not in _ZERO_IS_OFF), default=0)


def _value_of(frequency: Mapping[str, float], field: str) -> Optional[float]:
    """頻度の項目の値。健全さの見張りの見るもの（`FIELDS` に無い名前）は、自分の間隔が無ければ全体の間隔で測る。どちらも無ければ None。"""
    return frequency.get(field if field in frequency or field in FIELDS else INTERVAL)


def _combined(found: Sequence[Patrol]) -> Patrol:
    """メインごとの決まりを 1 つにする。動かすメインが無ければ動かさない。"""
    running = [p for p in found if p.runs]
    if not running:
        return OFF
    fields = dict.fromkeys(f for p in running for f in p.frequency)
    frequency = {f: _shorter(f, [v for p in running if (v := _value_of(p.frequency, f)) is not None]) for f in fields}
    return Patrol(True, any(p.chosen for p in running), any(p.same_as_main for p in running), frequency)


def patrol_for(mains: Iterable[Path], name: str, sub: Path, kind: str, env: Mapping[str, str]) -> Optional[Patrol]:
    """サブリポジトリ `name`（`owner/repo`。メインディレクトリは `sub`）の、種類 `kind` の巡回の決まり。`mains` は計画のほかのリポジトリの
    メインディレクトリ。メインの設定で決めないリポジトリなら None。設定が誤りなら `SettingsError`。"""
    name = name.lower()
    read = [(main, patrols_in(main, env)) for main in mains]
    written = [(main, listed) for main, listed in read if listed is not None]
    if not any(name in listed for _main, listed in written) and (not written or patrols_in(sub, env) is not None):
        return None
    return _combined([_patrol_of(main, listed, name, sub, kind, env) for main, listed in written])
