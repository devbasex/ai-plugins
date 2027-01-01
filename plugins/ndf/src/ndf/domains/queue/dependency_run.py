"""`ndf supervisor` が起動する、依存の巡回の 1 回の確認（`ndf supervisor --dependencies`。#7778。設計は `issues/7705/design.md`）。始める時期は `dependency_patrol` が決める。

1. 共有の記録（`dependency_record`）を読み、外部サービスが受け持つようになった依存の Issue を任せる（`_hand_over_all`）
2. 見る時期の来た依存があるか、更新に気づいたサブリポジトリがあれば、新しいバージョンを探す（`dependency_look`）。外部サービスが受け持つ種類は探さず、
   期限を過ぎた種類だけ、止まったかを決めるために 1 回探す（`_settle_silent`）
3. 見つけた更新を AI に読ませて上げるか見送るかを決める（`dependency_judge`）。もう決めた更新と、更新が無い回は AI を呼ばない
4. **判断を共有の記録に書けたときだけ起票する**（`dependency_issue`）。ほかの計画が先に書いていれば何も作らないので、同じ更新の Issue が 2 件できない

終わらなかった更新（上限を超えた・AI の回答が決まらない・`ndf run` が Issue を進めている）は、次に見る時刻を早めて、次の回でやり直す。
"""

from __future__ import annotations

import json
import time
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli
from ndf.adapters.github import GitHub, client
from ndf.adapters.github_pulls import head_in_repo
from ndf.contracts import limits, result
from ndf.core import json_files, tracker
from ndf.domains.queue import authors, debt_run, dependency_issue, dependency_judge, dependency_record, release_run
from ndf.domains.queue.base_span import Base
from ndf.domains.queue.dependency_issue import HandOver, Outcome, Place
from ndf.domains.queue.dependency_judge import Change, Decision, Evidence, Judged
from ndf.domains.queue.dependency_kinds import owned_kind
from ndf.domains.queue.dependency_look import OSV, SUB_REPOSITORY, Found, Look, Module, Past, look_dependencies, next_look, osv_read_for
from ndf.domains.queue.dependency_owner import OVERDUE, OWNER, SERVICE, owners_of
from ndf.domains.queue.dependency_pulls import raises_module, service_pulls
from ndf.domains.queue.dependency_record import Record
from ndf.domains.queue.dependency_scope import allow_rules, ignore_rules, is_left_out, is_ours, names_repository, search_scope
from ndf.domains.queue.dependency_services import Repository, read_outside, read_plans, read_repository
from ndf.domains.queue.dependency_version import read_numbered
from ndf.domains.run import record as run_record
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.spend import Spend

TOOL = cli.tool_of(f"{__package__}.cli")
OPTION = "--dependencies"
# 結果の metrics のキー
KEY = "dependency_look"
LIMIT = "queue.dependency-patrol"
# 入力・起動したプロセスの記録・標準出力・標準エラーのファイル（`ndf run` の記録の保存先の中）
IN, STARTED, OUT, ERR = "dependency-run.in.json", "dependency-run.json", "dependency-run.out", "dependency-run.err"
# 判断の記録に残す件数（依存ごと）
KEPT_DECISIONS = 5
ELSEWHERE = "理由は、判断した PC にある"
_SUB = f"{SUB_REPOSITORY}/"
# 記録の `told` で、使っているバージョンの書かれていないサブリポジトリを表す頭
UNPINNED = "unpinned/"


class Asked(NamedTuple):
    """1 回の確認の入力。`at` は確認の時刻、`subs` はサブリポジトリ（`owner/repo`）、`planned` はそのうち計画に入っていて周ごとに取得しているもの、
    `noticed` は更新に気づいたので、見る時刻を待たずに見るもの、`expected` はこのリポジトリをメインとするので、使っているバージョンが書かれているはずのもの。"""

    at: str
    subs: Sequence[str]
    planned: Sequence[str]
    noticed: Sequence[str]
    expected: Sequence[str] = ()


class Taken(Exception):
    """ほかの計画が先に記録を書いた。この回は何も作らない。"""


@dataclass
class Turn:
    """1 回の確認の材料と、途中の値。`before` は読んだときの記録、`now` は書く記録。"""

    base: Base
    folder: Path
    hub: GitHub
    place: Place
    repo: Repository
    asked: Asked
    before: Record
    now: Record
    spent: Spend = field(default_factory=Spend)
    filed: list[dict[str, Any]] = field(default_factory=list)
    planned_pulls: list[dict[str, Any]] = field(default_factory=list)
    stop: list[int] = field(default_factory=list)
    told: list[str] = field(default_factory=list)
    unread: dict[str, str] = field(default_factory=dict)
    # 終わらなかった更新 → 早める前の、次に見る時刻と、脆弱性の直しか。`osv_at` は早める前の、脆弱性を読んだ時刻
    unfinished: dict[str, tuple[str, bool]] = field(default_factory=dict)
    osv_at: Optional[str] = None
    environment: Mapping[str, str] = field(default_factory=dict)

    @property
    def at(self) -> datetime:
        return datetime.fromisoformat(self.asked.at)

    @property
    def retry_at(self) -> datetime:
        return self.at + timedelta(seconds=limits.value(LIMIT, "interval"))


# --- 記録の行 ---


def _module_of(row: Mapping[str, Any]) -> Module:
    seen = row["first_seen"]
    return Module(
        row["current"],
        datetime.fromisoformat(row["looked_at"]),
        datetime.fromisoformat(row["next_at"]),
        tuple(datetime.fromisoformat(at) for at in row["published"]),
        None if seen is None else (seen[0], datetime.fromisoformat(seen[1])),
        tuple(row["files"]),
    )


def _module_row(module: Module) -> dict[str, Any]:
    return {
        "current": module.current,
        "looked_at": module.looked_at.isoformat(),
        "next_at": module.next_at.isoformat(),
        "published": [at.isoformat() for at in module.published],
        "first_seen": None if module.first_seen is None else [module.first_seen[0], module.first_seen[1].isoformat()],
        "files": list(module.files),
    }


def _decision_row(judged: Judged, at: str) -> dict[str, Any]:
    return {
        "version": judged.version,
        "choice": str(judged.decision),
        "at": at,
        "issue": None,
        "reason": judged.reason,
        "evidence": None if judged.evidence is None else judged.evidence._asdict(),
        "changes": [change._asdict() for change in judged.changes],
        "corrected": judged.corrected,
        "environment": dict(judged.environment),
        "sources": list(judged.sources),
    }


def _judged_of(row: Mapping[str, Any]) -> Optional[Judged]:
    """記録の行の判断。ほかの PC の判断で、理由が記録に無ければ None。"""
    if "reason" not in row:
        return None
    return Judged(
        Decision(row["choice"]),
        row["version"],
        row["reason"],
        None if row["evidence"] is None else Evidence(**row["evidence"]),
        tuple(Change(change["description"], tuple(change["terms"])) for change in row["changes"]),
        row["corrected"],
        row["environment"],
        tuple(row["sources"]),
    )


def _owned_by(record: Record, key: str) -> tuple[str, Sequence[str]]:
    """依存 `key` の、担当を決める種類と、書いたファイル。"""
    files = record.modules[key]["files"] if key in record.modules else []
    return owned_kind(key.partition("/")[0], files), files


def _put_decision(turn: Turn, key: str, row: Mapping[str, Any]) -> None:
    """判断の行を先頭に置く。同じ判断の行があれば置き換える。待てば直る失敗の行は回数に数えないので、残る件数を使わないよう最新だけを持つ。"""
    rows = turn.now.decisions[key] if key in turn.now.decisions else []
    kept = [r for r in rows if r["choice"] != Decision.WAIT and (r["version"], r["at"]) != (row["version"], row["at"])]
    turn.now.decisions[key] = [dict(row), *kept][:KEPT_DECISIONS]


def _last_decision(record: Record, key: str) -> Optional[dict[str, Any]]:
    return record.decisions[key][0] if key in record.decisions else None


def _filed_issue(record: Record, key: str) -> Optional[int]:
    """依存 `key` の、最後に起票した Issue。"""
    return next((r["issue"] for r in (record.decisions[key] if key in record.decisions else []) if r["issue"] is not None), None)


# --- 担当の交替 ---


def _hand_over_all(turn: Turn, pulls: Sequence[Mapping[str, Any]]) -> None:
    """外部サービスが受け持つようになった依存の Issue を、決定 9 の表のとおりに片付ける。"""
    for key in [key for key in turn.now.decisions if _filed_issue(turn.now, key) is not None]:
        kind, files = _owned_by(turn.now, key)
        owner = turn.now.owners[kind] if kind in turn.now.owners else None
        if owner is None or owner[OWNER] != SERVICE or owner[OVERDUE] or is_ours(turn.now.owners, kind, files):
            continue
        rows = [row for row in dependency_issue.read_updates(turn.place, key) if row["state"] == "open"]
        if rows and not _is_handed(turn, key, rows[0]["number"], owner["service"], pulls):
            continue
        turn.now.decisions.pop(key)
        turn.now.modules.pop(key, None)


def _is_handed(turn: Turn, key: str, number: int, service: str, pulls: Sequence[Mapping[str, Any]]) -> bool:
    """開いている Issue `number` を閉じて任せたか。こちらを続けるか、止まるのを待つなら偽。"""
    has_own = any(
        head_in_repo(p["head"], turn.hub.repo) and tracker.run_issue(str(p["head"]["ref"]), Path(turn.base.git.workdir())) == number
        for p in pulls
    )
    offered = any(raises_module(p, key.partition("/")[2]) for p in service_pulls(pulls, turn.hub.repo))
    does = dependency_issue.hand_over_of(dependency_issue.is_running(turn.place.git, number), has_own, offered)
    if does is HandOver.CLOSE:
        dependency_issue.close_handed_over(turn.place, key, service)
    elif does is HandOver.STOP:
        turn.stop.append(number)
    return does is HandOver.CLOSE


# --- 検索 ---


def _find_updates(turn: Turn) -> list[Found]:
    """見る時期が来ていれば探し、`ndf supervisor` が受け持つ依存の更新を返す。"""
    owners = turn.now.owners
    scope = search_scope(turn.repo.files, owners, read_plans(turn.repo), turn.asked.subs)
    kinds = sorted({f.kind for f in turn.repo.files if f.path not in scope.left_files})
    silent = [kind for kind in kinds if owners[kind][OVERDUE]]
    # 受け持たなくなった種類は、また受け持ったときにすぐ探す
    turn.now = replace(turn.now, searched=[kind for kind in turn.now.searched if kind in kinds])
    modules = {key: _module_of(row) for key, row in turn.now.modules.items()}
    if not kinds:
        _tell_people(turn, _unpinned_subs(turn, scope.left_files, frozenset()))
        return []
    past = _own_past(turn, modules)
    if not _is_search_due(turn, kinds, silent, past):
        return []
    look = look_dependencies(Path(turn.base.git.workdir()), turn.base.head, past, turn.at, turn.hub, scope)
    turn.unread.update(look.unread)
    _settle_silent(turn, silent, look)
    # 担当は探す前の表で決める。止まったと決めた種類は、次の回から受け持つ
    mine = {k: m for k, m in look.modules.items() if is_ours(owners, owned_kind(k.partition("/")[0], m.files), m.files)}
    found = _drop_left_out(turn, look, mine, scope.left_files)
    timed = {k: m._replace(next_at=_next_at(turn, k, m, modules.get(k), found)) for k, m in mine.items()}
    _keep_look(turn, look, past.modules, timed)
    turn.now = replace(turn.now, searched=[kind for kind in kinds if kind not in silent])
    return found


def _own_past(turn: Turn, modules: Mapping[str, Module]) -> Past:
    """前回までの記録 `modules` のうち、受け持つ依存のもの。更新に気づいたサブリポジトリは、見る時刻が来たものとする。"""
    noticed = {f"{_SUB}{name}".lower() for name in turn.asked.noticed}
    ours = {k: m._replace(next_at=turn.at) if k.lower() in noticed else m for k, m in modules.items() if _is_ours_key(turn, k)}
    read_at = turn.now.vulnerabilities_at
    return Past(ours, None if read_at is None else datetime.fromisoformat(read_at))


def _is_search_due(turn: Turn, kinds: Sequence[str], silent: Sequence[str], past: Past) -> bool:
    """見る時刻が来たか、期限を過ぎた種類 `silent` か、探す種類 `kinds` にまだ探していない種類があるか。"""
    due = next_look(past)
    return due is None or due <= turn.at or bool(silent) or not set(kinds) <= set(turn.now.searched)


def _drop_left_out(turn: Turn, look: Look, mine: Mapping[str, Module], left_files: Collection[str]) -> list[Found]:
    """受け持つ依存 `mine` の、上げられるバージョンのある更新。人が設定で外したものは、バージョンの書かれていないサブリポジトリと合わせて知らせ、除く。"""
    found = [f for f in look.found if f.key in mine and f.new is not None]
    ignored, allowed = ignore_rules(turn.repo), allow_rules(turn.repo)
    out = {f for f in found if is_left_out(ignored, allowed, f)}
    # 読めなかったものがあれば、書かれていないとは決めない
    unpinned = [] if set(look.unread) - {OSV} else _unpinned_subs(turn, left_files, look.pinned)
    _tell_people(turn, [*(k for k in look.off if _is_ours_key(turn, k)), *(f.key for f in out), *unpinned])
    return [f for f in found if f not in out]


def _keep_look(turn: Turn, look: Look, ours: Mapping[str, Module], timed: Mapping[str, Module]) -> None:
    """探した結果を書く記録に入れる。受け持つ依存 `ours` の行は、次に見る時刻を決めた `timed` に替え、ほかの行は残す。"""
    others = {k: row for k, row in turn.now.modules.items() if k not in ours}
    turn.now = replace(
        turn.now,
        modules={**others, **{k: _module_row(m) for k, m in timed.items()}},
        vulnerabilities_at=None if look.vulnerabilities_at is None else look.vulnerabilities_at.isoformat(),
    )
    turn.environment = look.environment


def _is_ours_key(turn: Turn, key: str) -> bool:
    return is_ours(turn.now.owners, *_owned_by(turn.now, key))


def _settle_silent(turn: Turn, silent: Sequence[str], look: Look) -> None:
    """期限を過ぎた種類 `silent` に、上げられるバージョンのある依存の名前を渡して、止まったかを決める。読めなかったものがあれば、無いとは決めない。"""
    names = {kind: {f.name for f in look.found if f.new and owned_kind(f.kind, f.files) == kind} for kind in silent}
    has_read = not set(look.unread) - {OSV}
    known = {kind: found for kind, found in names.items() if found or has_read}
    if known:
        activities, _pulls = read_outside(turn.hub, turn.repo)
        turn.now = replace(turn.now, owners=owners_of(turn.repo.files, activities, turn.now.owners, turn.at, known))


def _next_at(turn: Turn, key: str, module: Module, before: Optional[Module], found: Sequence[Found]) -> datetime:
    """次に見る時刻。サブリポジトリの時刻は、ここで決める間隔（`_sub_interval`）で置き換える。"""
    if key in turn.unread:
        return max(module.next_at, turn.retry_at)
    if module.looked_at != turn.at or not key.startswith(_SUB):
        return module.next_at
    return turn.at + _sub_interval(turn, key, before, found)


def _sub_interval(turn: Turn, key: str, before: Optional[Module], found: Sequence[Found]) -> timedelta:
    """サブリポジトリを次に見るまでの間隔。更新に気づけるもの（計画に入っている・知らせで気づいた）を 1 日、ほかを 6 時間とする。"""
    often, seldom = (timedelta(seconds=seconds) for seconds in (limits.value(LIMIT, "interval"), limits.seconds(LIMIT)))
    name, prior = key.removeprefix(_SUB).lower(), _last_decision(turn.before, key)
    if name in {n.lower() for n in turn.asked.planned}:
        return seldom
    if any(f.key == key and (prior is None or prior["version"] != f.new) for f in found):
        return seldom if name in {n.lower() for n in turn.asked.noticed} else often
    return seldom if before is not None and before.next_at - before.looked_at > often else often


def _unpinned_subs(turn: Turn, left_files: Collection[str], pinned: Collection[str]) -> list[str]:
    """使っているバージョンがどのファイルにも書かれていないサブリポジトリの、知らせのキー。探さないファイル `left_files` は、名前があれば書かれているとみなす。"""
    absent = [name for name in turn.asked.expected if name not in pinned]
    return [f"{UNPINNED}{name}" for name in absent if not names_repository(turn.base.git, turn.base.head, left_files, name)]


def _tell_people(turn: Turn, keys: Iterable[str]) -> None:
    """人が設定で外した依存と、バージョンの書かれていないサブリポジトリを、まだ知らせていなければ知らせる。"""
    turn.told = sorted(set(keys) - set(turn.now.told))
    turn.now = replace(turn.now, told=[*turn.now.told, *turn.told])


# --- 判断 ---


def _judge_all(turn: Turn, found: Sequence[Found], pulls: Sequence[Mapping[str, Any]]) -> list[tuple[Found, Judged]]:
    """更新を順に判断し、起票するものを返す。前の回から回したものと脆弱性の直しを先に扱い、上限を超えた分は次の回へ回す。"""
    waited = [row["key"] for row in turn.now.waiting]
    order = sorted(found, key=lambda f: (not f.vulnerabilities, waited.index(f.key) if f.key in waited else len(waited)))
    room = {"file": int(limits.value(LIMIT, "count")), "judge": int(limits.value(dependency_judge.LIMIT, "count"))}
    offered = service_pulls(pulls, turn.hub.repo)
    waiting, upgrades = [], []
    for one in order:
        if _is_settled(turn, one) or _left_to_pull(turn, one, offered):
            continue
        urgent, prior = bool(one.vulnerabilities), _reusable(turn, one)
        if not urgent and (room["file"] <= 0 or (prior is None and room["judge"] <= 0)):
            waiting.append({"key": one.key, "version": one.new, "at": turn.asked.at})
            _retry(turn, one)
            continue
        judged = prior if prior is not None else _judge_one(turn, one)
        room["judge"] -= not urgent and prior is None
        if judged.decision is Decision.UPGRADE:
            room["file"] -= not urgent
            upgrades.append((one, judged))
            _retry(turn, one)  # 起票できるまでは、次の回でやり直す更新とする
    turn.now = replace(turn.now, waiting=waiting)
    return upgrades


def _is_settled(turn: Turn, found: Found) -> bool:
    """この更新は、もう扱い終えているか。進めている `ndf run` があれば、止まるまで待つ。"""
    row, number = _last_decision(turn.now, found.key), _filed_issue(turn.now, found.key)
    is_open = number is not None and not turn.place.issues.is_closed(number)
    if number is not None and is_open and row is not None and row["version"] != found.new:
        if _is_newer(row["version"], str(found.new)):  # 脆弱性の直しなど、待たずに選んだバージョンより古いものへは戻さない
            return True
        if dependency_issue.is_running(turn.place.git, number):
            _retry(turn, found)
            return True
    if row is None or row["version"] != found.new:
        return False
    if row["choice"] == Decision.NONE:
        return _has_given_up(turn.now, found.key)
    if row["choice"] == Decision.SKIP:
        judged = _judged_of(row)
        return judged is None or not dependency_judge.needs_judging(judged, str(found.new), turn.environment)
    return row["issue"] is not None and (is_open or turn.place.issues.closed_by_writer(row["issue"]))


def _has_given_up(record: Record, key: str) -> bool:
    """直近のバージョンの判断が、決まらないまま上限の回数に達したか。達していれば、次のバージョンが出るまで判断しない。待てば直る失敗は数えない。"""
    version = record.decisions[key][0]["version"]
    rows = [r for r in record.decisions[key] if r["version"] == version and r["choice"] == Decision.NONE]
    return len(rows) >= limits.value(dependency_judge.LIMIT, "attempts")


def _is_newer(one: str, other: str) -> bool:
    """バージョン `one` が `other` より新しいか。比べられなければ偽。"""
    a, b = read_numbered(one), read_numbered(other)
    return a is not None and b is not None and a.numbers > b.numbers


def _left_to_pull(turn: Turn, found: Found, offered: Sequence[Mapping[str, Any]]) -> bool:
    """止まった外部サービスが、同じ依存を上げる PR を開いたままなら、その PR を計画に入れて Issue を作らない。こちらの Issue がもう開いていれば続ける。"""
    number = _filed_issue(turn.now, found.key)
    pull = next((p for p in offered if raises_module(p, found.name)), None)
    if pull is None or (number is not None and not turn.place.issues.is_closed(number)):
        return False
    if not pull["draft"] and authors.is_free(pull, turn.place.issues.my_id()):
        turn.planned_pulls.append({"pr": int(pull["number"]), "why": f"止まった外部サービスが開いたままの、{found.name} を上げる PR"})
    return True


def _reusable(turn: Turn, found: Found) -> Optional[Judged]:
    """前に「上げる」と決めたが、まだ起票していない同じバージョンの判断。"""
    row = _last_decision(turn.now, found.key)
    is_same = row is not None and row["version"] == found.new and row["choice"] == Decision.UPGRADE
    return _judged_of(row) if row is not None and is_same else None


def _judge_one(turn: Turn, found: Found) -> Judged:
    judged = dependency_judge.judge_upgrade(found, turn.environment, turn.hub)
    turn.spent += judged.spent
    _put_decision(turn, found.key, _decision_row(judged, turn.asked.at))
    if judged.decision in dependency_judge.UNDECIDED:
        _retry(turn, found)
    if judged.decision is Decision.WAIT:
        turn.unread[found.key] = f"{judged.version} へ上げるかを決められなかったので、次の回でやり直す: {judged.reason}"
    return judged


def _retry(turn: Turn, found: Found) -> None:
    """終わらなかった更新を、次の回で見直す。脆弱性の直しは、脆弱性を問い合わせる時期も早める。"""
    row, is_urgent = turn.now.modules[found.key], bool(found.vulnerabilities)
    if is_urgent and not any(urgent for _, urgent in turn.unfinished.values()):
        turn.osv_at = turn.now.vulnerabilities_at
        turn.now = replace(turn.now, vulnerabilities_at=osv_read_for(turn.retry_at).isoformat())
    turn.unfinished.setdefault(found.key, (row["next_at"], is_urgent))
    turn.now.modules[found.key] = {**row, "next_at": turn.retry_at.isoformat()}


def _restore_times(turn: Turn, key: str) -> None:
    """`_retry` で早めた時刻を、扱い終えたので元へ戻す。脆弱性を問い合わせる時期は、残りの脆弱性の直しが無くなったら戻す。"""
    next_at, is_urgent = turn.unfinished.pop(key)
    turn.now.modules[key] = {**turn.now.modules[key], "next_at": next_at}
    if is_urgent and not any(urgent for _, urgent in turn.unfinished.values()):
        turn.now = replace(turn.now, vulnerabilities_at=turn.osv_at)


# --- 起票と記録 ---


def _save_record(turn: Turn) -> None:
    """記録を書く。担当と知らせだけがほかの計画に書き換えられていれば合わせて書き、検索と判断も書かれていれば `Taken`。"""
    if turn.now == turn.before:
        return
    main = Path(turn.base.git.workdir())
    written = dependency_record.write_dependencies(main, turn.hub, turn.folder, turn.now)
    if written is None:
        fresh = _read_record(main, turn.folder)
        if replace(fresh, sha="", owners={}, told=[]) != replace(turn.before, sha="", owners={}, told=[]):
            raise Taken
        owners = turn.now.owners if turn.now.owners != turn.before.owners else fresh.owners
        told = [*fresh.told, *(name for name in turn.now.told if name not in fresh.told)]
        turn.now = replace(turn.now, sha=fresh.sha, owners=owners, told=told)
        written = dependency_record.write_dependencies(main, turn.hub, turn.folder, turn.now)
        if written is None:
            raise Taken
    turn.now = replace(turn.now, sha=written.sha)
    turn.before = _copied(turn.now)


def _file_judged(turn: Turn, upgrades: Sequence[tuple[Found, Judged]]) -> None:
    """記録を書けた後に起票し、Issue の番号を記録に足す。途中で落ちても、番号の無い判断は次の回でまた起票する。"""
    for found, judged in upgrades:
        try:
            filed = dependency_issue.file_update(turn.place, found, judged)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件を起票できなくても、ほかの更新は起票し、次の回でやり直す
            turn.unread[found.key] = f"更新の Issue を書けない: {type(exc).__name__}: {exc}"
            continue
        if filed.outcome is Outcome.WAITING:
            continue
        row = _last_decision(turn.now, found.key)
        if row is not None:
            _put_decision(turn, found.key, {**row, "issue": filed.number})
            _restore_times(turn, found.key)
        if filed.outcome in (Outcome.CREATED, Outcome.REWRITTEN):
            turn.filed.append({"number": filed.number, "urgent": bool(found.vulnerabilities)})


def _read_record(main: Path, folder: Path) -> Record:
    return dependency_record.with_reasons(folder, dependency_record.read_dependencies(main))


def _copied(record: Record) -> Record:
    """書き換えても元の記録に触れない写し。"""
    return replace(record, modules=dict(record.modules), decisions={key: list(rows) for key, rows in record.decisions.items()})


# --- 1 回 ---


def _begin_turn(main: Path, asked: Asked) -> Turn:
    base, folder = debt_run.patrol_base(main), debt_run.patrol_folder(main)
    hub = GitHub(base.git.remote_repo(base.git.remote()), client())
    issues = GitHubIssues.of(hub)
    before = _read_record(main, folder)
    return Turn(base, folder, hub, Place(issues, base.git, base.head), read_repository(base), asked, before, _copied(before))


def _go_through(turn: Turn) -> None:
    if any(_filed_issue(turn.now, key) is not None for key in turn.now.decisions):
        _hand_over_all(turn, _pulls_now(turn.hub))
    found = _find_updates(turn)
    upgrades = _judge_all(turn, found, _pulls_now(turn.hub)) if found else []
    _save_record(turn)
    _file_judged(turn, upgrades)
    _save_record(turn)


def _pulls_now(hub: GitHub) -> list[dict[str, Any]]:
    return hub.pages(f"/repos/{hub.repo}/pulls", {"state": "open"})


def check_dependencies(main: Path, asked: Asked) -> dict[str, Any]:
    """1 回確かめ、結果 JSON を返す。"""
    clock, turn, error = time.monotonic(), None, None
    said = "依存の更新を確かめた"
    try:
        turn = _begin_turn(main, asked)
        _go_through(turn)
    except Taken:
        if turn is not None:
            turn.told = []  # 知らせは、先に書いた計画に任せる
        said = "ほかの計画が先に依存の更新を確かめたので、この回は何も作らない"
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub・AI のどの失敗でも、理由を返し、次の間隔でやり直す
        said = error = f"依存の更新を確かめられない: {type(exc).__name__}: {exc}"
    metrics = {"at": asked.at, **_turn_fields(turn), "error": error, "seconds": round(time.monotonic() - clock, 1)}
    if error is not None:
        return result.stopped(TOOL, "precondition", said, metrics={KEY: metrics})
    return result.result(TOOL, result.OK, said, metrics={KEY: metrics})


def _turn_fields(turn: Optional[Turn]) -> dict[str, Any]:
    if turn is None:
        return {"owners": None, "kinds": {}, "filed": [], "pulls": [], "stop": [], "left": [], "subs": [], "unread": {}, **Spend().fields()}
    return {
        "owners": turn.now.owners,
        "kinds": _kinds_shown(turn),
        "filed": turn.filed,
        "pulls": turn.planned_pulls,
        "stop": turn.stop,
        "left": turn.told,
        "subs": sorted(key.removeprefix(_SUB) for key in turn.now.modules if key.startswith(_SUB)),
        "unread": {**turn.unread, **_undecided_reasons(turn.now)},
        **turn.spent.fields(),
    }


def _undecided_reasons(record: Record) -> dict[str, str]:
    """判断をやめた依存 → `--status` に出す理由。"""
    rows = {key: rows[0] for key, rows in record.decisions.items() if _has_given_up(record, key)}
    said = "へ上げるかを続けて決められないので、次のバージョンが出るまで判断しない"
    return {key: f"{row['version']} {said}: {_decision_reason(row)}" for key, row in rows.items()}


def _kinds_shown(turn: Turn) -> dict[str, dict[str, Any]]:
    """`--status` に出す、担当を決める種類 → 次に見る時刻と直近の判断。"""
    times: dict[str, list[datetime]] = {}
    for key, row in turn.now.modules.items():
        times.setdefault(_owned_by(turn.now, key)[0], []).append(datetime.fromisoformat(row["next_at"]))
    latest: dict[str, dict[str, Any]] = {}
    for key, rows in turn.now.decisions.items():
        kind, row = _owned_by(turn.now, key)[0], rows[0]
        if kind not in latest or latest[kind]["at"] < row["at"]:
            shown = {name: row[name] for name in ("version", "choice", "at", "issue")}
            latest[kind] = {"name": key.partition("/")[2], **shown, "reason": _decision_reason(row)}
    return {
        kind: {
            "next_at": min(times[kind]).isoformat() if kind in times else None,
            "judged": latest[kind] if kind in latest else None,
        }
        for kind in {**times, **latest}
    }


def _decision_reason(row: Mapping[str, Any]) -> str:
    return str(row["reason"]) if "reason" in row else ELSEWHERE


# --- 計画が読み書きするもの ---


def write_look_input(folder: Path, asked: Asked) -> None:
    """起動する 1 回の入力を書く。"""
    json_files.write_json(folder / IN, asked._asdict())


def look_result(folder: Path) -> dict[str, Any]:
    """`ndf supervisor` が読む、終わった 1 回の結果（metrics の `KEY`）。結果を出さずに終わっていれば `error` に理由。"""
    try:
        return dict(json.loads(release_run.written_last(folder / OUT))["metrics"][KEY])
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた子は結果 JSON を出さない
        reason = f"依存の更新の確認が結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}"
        return {"at": run_record.now(), **_turn_fields(None), "error": reason, "seconds": None, **Spend(unread=1).fields()}


def main(main_dir: Path) -> dict[str, Any]:
    """`ndf supervisor --dependencies` の本体。"""
    return check_dependencies(main_dir, Asked(**json.loads((debt_run.patrol_folder(main_dir) / IN).read_text(encoding="utf-8"))))
