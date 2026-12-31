"""集めた事実から、リポジトリの段階（`phase`）の判定・根拠・推す値を決める純粋な処理（#7714）。

受け取るのは事実（`phase_facts`）・判定の表・今の時刻だけである。会話の種類もフロントの有無も受け取らないので、どこから呼んでも同じ結果になる。
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any, NamedTuple, Optional

from ndf.core import upgrades
from ndf.core.approval_wait import INITIAL as INITIAL
from ndf.core.settings import SETTINGS_DIR
from ndf.domains.project import phase_facts as pf
from ndf.domains.project.items import EXISTING as EXISTING
from ndf.domains.project.items import NEW as NEW
from ndf.domains.project.phase_facts import Fact, Facts

# 判定: 新しいかほとんど空・中身がある・調べきれない・対象外
UNKNOWN, SKIPPED = "unknown", "skipped"
EARLY, PRODUCTION = "early", "production"
# 人へ見せる、事実の名前と数え方
NAMES = {
    pf.COMMITS: ("コミット", "個"),
    pf.PROGRAM_FILES: ("プログラムのファイル", "個"),
    pf.FILES: ("ファイルの合計", "個"),
    pf.RELEASES: ("リリース", "件"),
    pf.TAGS: ("タグ", "件"),
    pf.DEPLOYMENTS: ("デプロイ", "件"),
    pf.ENVIRONMENTS: ("デプロイの環境", "件"),
    pf.PAGES: ("GitHub Pages", ""),
    pf.PACKAGES: ("公開したパッケージ", "件"),
    pf.OUTSIDE_USERS: ("作る人以外で Issue か PR を書いた人", "人"),
}
_NO_LIST = "パッケージの一覧は権限が無く確かめていない（パッケージとコンテナの定義は無い）"
_NOT_SURE = "公開したパッケージの有無は確かめられなかった"


class Judged(NamedTuple):
    """判定・根拠・推す値（決められず、今のままを推すなら None）・その理由。"""

    verdict: str
    reason: str
    recommended: Optional[str]
    why: str


def judge_phase(facts: Facts, rules: Mapping[str, Any], now: datetime) -> Judged:
    """判定は、当たった行のうち最も上の行で決める。推す値は、どの判定でも決める。"""
    hits = {name: (verdict, reason) for name, verdict, find in _ROWS if (reason := find(facts, rules)) is not None}
    verdict, reason = next(iter(hits.values()), (NEW, _new_reason(facts)))
    return Judged(verdict, reason, *_pick_value(facts, rules, now, set(hits)))


def since_text(fact: Fact) -> str:
    """跡の最初の日の句（時刻が分からなければ空）。"""
    return "" if fact.first is None else f"（{str(fact.first)[:10]} から）"


def fact_phrase(name: str, fact: Fact) -> str:
    """読めた事実の 1 句（「コミット 3 個」）。"""
    label, unit = NAMES[name]
    return f"{label} {fact.value} {unit}{'（途中まで数えた）' if fact.more else ''}" if unit else label


def traces_of(facts: Facts) -> list[str]:
    """ある公開の跡の句。"""
    return [fact_phrase(name, facts[name]) for name in pf.TRACES if facts[name].value]


def packages_unlisted(facts: Facts) -> bool:
    """権限の不足でパッケージの一覧だけを読めず、どのブランチにもパッケージとコンテナの定義が無いか。"""
    defined = facts[pf.ANY_PACKAGE_FILES]
    return facts[pf.PACKAGES].scope == pf.PACKAGES_SCOPE and defined.read and not defined.value


# --- 判定の行（上から順） ---


def _already_set(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    value = facts[pf.PHASE].value
    return f"phase がもう {value} に決まっている" if value is not None else None


def _declined(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    return f"phase を決めないと、人が {SETTINGS_DIR}/{upgrades.RECORD} に残している" if facts[pf.DECLINED].value else None


def _taken_back(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    sha = facts[pf.AUTO_WRITTEN].value
    return f"段階を自動で書いたコミット {sha[:7]} を、人が取り消している" if sha else None


def _git_unread(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    return _unread_reason(facts, (pf.PHASE, *pf.FROM_GIT))


def _many_commits(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    return _above_line(facts, rules, pf.COMMITS)


def _many_files(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    programs = _above_line(facts, rules, pf.PROGRAM_FILES)
    return programs if programs is not None else _above_line(facts, rules, pf.FILES)


def _deploys(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    found = facts[pf.DEPLOY_FILES].value
    return f"デプロイの設定かワークフローのファイルがある: {few(found)}" if found else None


def _packaged(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    found = facts[pf.PACKAGE_FILES].value
    return f"パッケージかコンテナの定義があり、公開していないと確かめられない: {few(found)}" if found else None


def _github_unread(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    needed = (pf.REPOSITORY, pf.FORK, pf.ARCHIVED, pf.CAN_PUSH, *pf.TRACES)
    return _unread_reason(facts, [n for n in needed if n != pf.PACKAGES or not packages_unlisted(facts)])


def _not_ours(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    if facts[pf.FORK].value:
        return "フォークである"
    if facts[pf.ARCHIVED].value:
        return "アーカイブ済みである"
    return "書き込みの権限が無い" if facts[pf.CAN_PUSH].value is False else None


def _published(facts: Facts, rules: Mapping[str, Any]) -> Optional[str]:
    found = traces_of(facts)
    return f"公開の跡がある: {'・'.join(found)}" if found else None


_ROWS: tuple[tuple[str, str, Callable[[Facts, Mapping[str, Any]], Optional[str]]], ...] = (
    ("declared", SKIPPED, _already_set),
    ("left_unset", SKIPPED, _declined),
    ("taken_back", SKIPPED, _taken_back),
    ("git_unread", UNKNOWN, _git_unread),
    ("commits", EXISTING, _many_commits),
    ("files", EXISTING, _many_files),
    ("deploys", EXISTING, _deploys),
    ("packaged", UNKNOWN, _packaged),
    ("github_unread", UNKNOWN, _github_unread),
    ("not_ours", SKIPPED, _not_ours),
    ("published", EXISTING, _published),
)
# 中身があると決める、手元の行
_CONTENT = ("commits", "files", "deploys")


def _above_line(facts: Facts, rules: Mapping[str, Any], name: str) -> Optional[str]:
    fact, limit = facts[name], rules["almost_empty"][name]
    return f"{fact_phrase(name, fact)}（ほとんど空は {limit} 以下）" if fact.read and fact.value > limit else None


def _unread_reason(facts: Facts, names: Iterable[str]) -> Optional[str]:
    """読めなかった事実の理由（同じ理由は 1 回）。"""
    whys = dict.fromkeys(why for name in names if (why := facts[name].why) is not None)
    return f"調べきれない: {'・'.join(whys)}" if whys else None


def few(names: list[str]) -> str:
    """名前の並びの、始めの 3 つの句。"""
    return "・".join(names[:3]) + ("など" if len(names) > 3 else "")


def _new_reason(facts: Facts) -> str:
    counts = "・".join(fact_phrase(name, facts[name]) for name in (pf.COMMITS, pf.PROGRAM_FILES, pf.FILES))
    return f"{counts}・公開の跡なし" + (f"。{_NO_LIST}" if packages_unlisted(facts) else "")


# --- 推す値 ---


def _pick_value(facts: Facts, rules: Mapping[str, Any], now: datetime, hits: set[str]) -> tuple[Optional[str], str]:
    """推す値と理由。設計の「中身のあるリポジトリで推す値」の表を、上から見る。"""
    traces = traces_of(facts)
    if traces:
        return _by_use(facts, rules["recommend"], now, "・".join(traces))
    only_packaged = "packaged" in hits and facts[pf.PACKAGES].scope is not None and hits.isdisjoint(_CONTENT)
    unread = _unread_reason(facts, (*pf.FROM_GIT, pf.REPOSITORY, *(n for n in pf.TRACES if n != pf.PACKAGES)))
    if unread is None and (facts[pf.PACKAGES].read or packages_unlisted(facts) or only_packaged):
        said = f"。{_NO_LIST}" if packages_unlisted(facts) else f"。{_NOT_SURE}" if "packaged" in hits else ""
        return INITIAL, f"公開の跡（リリース・タグ・デプロイ・公開したパッケージなど）が無い{said}"
    why = unread if unread is not None else f"調べきれない: {facts[pf.PACKAGES].why}"
    return None, f"公開の跡は見つからないが、{why}。決めるまでは運用中と同じに扱う"


def _by_use(facts: Facts, lines: Mapping[str, int], now: datetime, traces: str) -> tuple[str, str]:
    """公開の跡があるときの推す値。跡の古さ・新しさと、作る人以外の人の数で決める。"""
    outside = facts[pf.OUTSIDE_USERS]
    people = fact_phrase(pf.OUTSIDE_USERS, outside) if outside.read else f"作る人以外の人の数は読めなかった（{outside.why}）"
    firsts = [datetime.fromisoformat(t) for name in pf.TRACES if (t := facts[name].first) is not None]
    lasts = [datetime.fromisoformat(t) for name in pf.TRACES if (t := facts[name].last) is not None]
    old = bool(firsts) and min(firsts) <= now - timedelta(days=lines["old_days"])
    active = bool(lasts) and max(lasts) >= now - timedelta(days=lines["active_days"])
    if old and active and outside.read and outside.value >= lines["outside_users"]:
        return PRODUCTION, f"{lines['old_days']} 日以上前から直近まで公開の跡がある（{traces}）。{people}"
    return EARLY, f"公開の跡がある（{traces}）。{people}"
