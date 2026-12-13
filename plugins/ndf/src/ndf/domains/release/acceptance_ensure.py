"""後回しにしたリリースの対応の記録を、それを読むコマンドが同じプロセスで足す（#5418）。

Issue の管理先が Redmine のリポジトリでは、CD の workflow は API キーを持たず、確認の表のあるチケットの本文を読めない。そこで `record` は
対応の記録を作らずにリリース記録だけを書き（`defers_acceptance`）、キーを持つ会話で対応の記録を読むコマンドが、読む前に足す
（`ensure_of`）。止まるのは、キーが無いときと、本番へ入れたコミットを決められないときだけで、`AcceptanceError.command` に打つコマンドを持つ。

`record`・`record_read`・`acceptance_record` はこのモジュールを読まない（import の輪を作らない）。呼び出し側が関数を渡す。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from filelock import Timeout

from ndf.adapters import redmine
from ndf.adapters.github import GitHub
from ndf.core import acceptance_port, branch_strategy, issue_body, tracker
from ndf.domains import tickets
from ndf.domains.release import acceptance_record, record, record_decide, record_read
from ndf.domains.release.acceptance_record import IssueSource
from ndf.domains.release.acceptance_record_decide import AcceptanceError, AcceptanceMap, Deferred, acceptance_command

DEFERRED_NOTE = "対応の記録は、次に redmine-cli を使える会話で読むときに足す"


def defers_acceptance(root: Path) -> bool:
    """対応の記録を後回しにするか（管理先が Redmine で、このプロセスが redmine-cli を使えない）。"""
    return tracker.redmine_main(root) is not None and not redmine.available()


def issue_source_of(root: Path, hub: GitHub) -> IssueSource:
    """`root` のリポジトリの管理先の、Issue の本文の読み先。

    Redmine では `acceptance.read_bodies` と同じ読み方（`acceptance_port`）をする。API キーを持たない担当が手元に残した確認の記録を
    本文へ書いてから読むので、対応の記録のコピーから確認が欠けない。"""
    main = tracker.redmine_main(root)
    if main is None:
        return acceptance_record.github_issues(hub)

    def read(numbers: Sequence[int]) -> Mapping[int, Optional[str]]:
        try:
            return acceptance_port.bodies_with_pending(main, numbers)
        except (*tickets.FAILURES, issue_body.LockError, Timeout) as exc:
            raise AcceptanceError(f"確認の表のあるチケットの本文を読めない: {exc}") from exc

    return IssueSource(read, tracker.ref_prefix(main), defers_acceptance(main))


def ensure_of(root: Path, hub: GitHub) -> Optional[record_read.Ensure]:
    """対応の記録の無いリリース記録に対応の記録を足す関数。管理先が GitHub なら None（足さない）。"""
    main = tracker.redmine_main(root)
    if main is None:
        return None

    def ensure(pr: int, rec: record_decide.Record) -> AcceptanceMap:
        try:
            production = branch_strategy.load(main).production
        except branch_strategy.StrategyError as exc:
            raise AcceptanceError(f"本番ブランチの名前を設定から読めない: {exc}") from exc
        d = deferred_of(hub, pr, rec, production)
        source = issue_source_of(main, hub)
        if source.defer:
            raise AcceptanceError(f"#{pr} の値 {rec.version} に対応の記録が無い。{acceptance_record.no_key()}", acceptance_command(d))
        return ensure_map(hub, d, source)

    return ensure


def ensure_map(hub: GitHub, d: Deferred, source: IssueSource) -> AcceptanceMap:
    """後回しにした対応の記録を書いて返す。本番へ入れたコミットが決まっていなければ、書かずに `AcceptanceError`。"""
    if d.commit is None:
        raise AcceptanceError(
            f"#{d.pr} の値 {d.version} に対応の記録が無く、本番へ入れたコミットを決められない。--commit に本番へ入れたコミットを渡して足す",
            acceptance_command(d),
        )
    given = acceptance_record.Given(d.pr, d.version, d.commit, d.release_pr, d.included, d.unit)
    return acceptance_record.record_acceptance(hub, given, record.require_trusted_writer, source)[1]


def deferred_of(hub: GitHub, pr: int, rec: record_decide.Record, production: str) -> Deferred:
    """対応の記録の無いリリース記録 `rec` の、後回しにしたユニット。"""
    return Deferred(pr, rec.version, rec.unit, _deferred_commit(hub, rec, production), rec.release, rec.included)


def _deferred_commit(hub: GitHub, rec: record_decide.Record, production: str) -> Optional[str]:
    """本番へ入れたコミット。記録が持っていればそれ、本番の PR がマージ済みならそのマージのコミット、`strict` の squash で閉じた PR なら
    本番ブランチの直近のコミットから探して正規の squash と確かめたもの。決められなければ None。"""
    if rec.commit is not None:
        return rec.commit
    pull = hub.pull(rec.release)
    if pull.merged:
        return pull.merge_sha or None  # noqa: NDF501 ネットワーク: マージの sha を返さない応答は決められないとして扱う
    sha = record._squashed_commit(hub, production, rec.release)
    if sha is None:
        return None
    try:
        return record.landed_commit(hub, rec.release, production, sha, pull)[1]
    except record.NotReleased:  # noqa: NDF401 ネットワーク: 正規の squash と確かめられないコミットは使わない
        return None


def with_deferred(items: Iterable[dict[str, Any]], deferred: Sequence[Deferred]) -> list[dict[str, Any]]:
    """`record` の結果の `items` の、記録の PR の項目に、後回しにしたユニットごとの打つコマンドを足す。2 つ目以降のユニットは項目を足す。"""
    rows = [dict(i) for i in items]
    for d in deferred:
        extra = {"acceptance_deferred": True, "acceptance_command": acceptance_command(d)}
        row = next((r for r in rows if r.get("number") == d.pr and "acceptance_deferred" not in r), None)
        if row is None:
            rows.append({"kind": "pull", "number": d.pr, **extra})
        else:
            row.update(extra)
    return rows


def deferred_note(deferred: Sequence[Deferred]) -> str:
    """`record`・`merge` の説明に足す、後回しにしたユニットの文（無ければ空）。"""
    names = "・".join(f"#{d.pr} の値 {d.version}" + (f"（{d.unit}）" if d.unit is not None else "") for d in deferred)
    return f"。{DEFERRED_NOTE}（{names}）" if names else ""
