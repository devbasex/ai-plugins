"""リリースの対応の記録を作り、記録の PR へ書き、読む（`release-steps record-acceptance`。#4735 の決定 2・決定 4）。

- 作る（`build_map`）: 含めた PR と、「通した工程」の `確認の表` の Issue の本文を、GitHub のまとめた読み取りで 1 回ずつ読む。
  含めた PR はマージ済みでなければ止まる（リリースの PR と同じ PR が `strict` の squash で未マージの場合だけ受ける）
- 書く: `release-steps record`（`record.write`・`record_unversioned.write_unversioned`）は記録の PR のリリース記録の JSON に入れる。
  手で置いたリリース記録には `record-acceptance` が対応の記録だけのコメントを 1 回足す。同じ値と単位の有効な記録があれば書かない
- 読む（`read_map`）: 記録の PR のコメントを 1 回読み、信用する書き手の有効な記録を返す（選び方は `acceptance_record_decide.valid_map`）

`record-acceptance --reason`（訂正）は、本番へ入れたコミットの要求仕様書の読み出し（`requirements_history.release_docs`）の後に足す。
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.github import Authored, GitHub, Pull, text_of
from ndf.adapters.github_pulls import PULL_FIELDS, closing_keyword_issues
from ndf.adapters.publish import Publisher
from ndf.core import run_trailer_decide
from ndf.core.plan import inputs_decide
from ndf.domains.release import record_decide
from ndf.domains.release.acceptance_record_decide import (
    AcceptanceError,
    AcceptanceMap,
    RunEntry,
    first_targets,
    render_acceptance,
    table_copy,
    valid_map,
)

# 含めた PR を読む GraphQL の選択（`Pull.from_graphql` が読む項目に、マージした時刻とマージコミットの第 1 親を足す）
MERGED_FIELDS = f"{PULL_FIELDS} mergedAt mergeCommit {{ oid parents(first: 1) {{ nodes {{ oid }} }} }}"
# 本文の `Refs #<番号>` の行（`progress.issue_values.requirements_refs` が書く形）
_REFS = re.compile(r"^Refs((?:\s+#[1-9][0-9]*)+)\s*$", re.MULTILINE)
_NUMBER = re.compile(r"#([1-9][0-9]*)")
# 書いた結果
WRITTEN, KEPT = "written", "kept"


class _Facts(NamedTuple):
    """含めた PR 1 本の、対応の記録に固定する値と本文。`trusted` は本文の書き手を信用するか。"""

    head: str
    base: str
    merged_at: str
    body: str
    trusted: bool


def referenced_issues(body: str, repo: str) -> tuple[int, ...]:
    """「通した工程」の行が無い PR の Issue: 本文の `Refs #<番号>` の行と closing keywords の番号（小さい順・重複なし）。"""
    found = {int(n) for m in _REFS.finditer(body) for n in _NUMBER.findall(m.group(1))}
    return tuple(sorted(found | set(closing_keyword_issues(body, repo))))


def _merge_parent(raw: Mapping[str, Any]) -> str:
    """GraphQL の PR のマージコミットの第 1 親（読めなければ空）。"""
    commit = raw.get("mergeCommit")
    parents = commit.get("parents") if isinstance(commit, dict) else None
    nodes = parents.get("nodes") if isinstance(parents, dict) else None
    return text_of(nodes[0].get("oid")) if isinstance(nodes, list) and nodes and isinstance(nodes[0], dict) else ""


def _squash_facts(hub: GitHub, release: Pull, commit: str) -> _Facts:
    """`strict` の squash で未マージのリリースの PR の値（`base` は本番へ入れたコミットの第 1 親、`merged_at` は空）。"""
    parents = hub.commit_parents(commit)
    if not parents:
        raise AcceptanceError(f"本番へ入れたコミット {commit} の親が読めない。対応の記録を作れない")
    return _Facts(release.head_sha, parents[0], "", release.body, hub.trusts(release.authored))


def _pull_facts(hub: GitHub, numbers: Sequence[int], release: Optional[Pull], commit: str) -> dict[int, _Facts]:
    """含めた PR の値（1 回のまとめた読み取り）。マージしていない PR があれば `AcceptanceError`（何も書かない）。"""
    raw = hub.nodes(numbers, "pullRequest", MERGED_FIELDS)
    out = {}
    for n in numbers:
        if release is not None and n == release.number and not release.merged:
            out[n] = _squash_facts(hub, release, commit)
            continue
        got = raw[n]
        pulled = Pull.from_graphql(got) if got else None
        base = _merge_parent(got)
        if pulled is None or not pulled.merged or not base:
            raise AcceptanceError(f"#{n} はマージした PR でない（マージコミットが読めない）。対応の記録を作れない")
        out[n] = _Facts(pulled.head_sha, base, text_of(got.get("mergedAt")), pulled.body, hub.trusts(pulled.authored))
    return out


def _run_entry(n: int, facts: _Facts, trailer: Optional[run_trailer_decide.Trailer], bodies: Mapping[int, str], repo: str) -> RunEntry:
    """含めた PR 1 本の `runs` の 1 件。「通した工程」の行が無ければ `Refs` と closing keywords の Issue だけを持つ。

    確認の表は、`確認の表` の行の Issue の本文の、その実行と要求仕様書の組の表をコピーする（表が無ければ行の無い表）。"""
    if trailer is None:
        return RunEntry(n, facts.head, facts.base, facts.merged_at, referenced_issues(facts.body, repo), "", "", ())
    tables = []
    for issue, path in trailer.tables:
        table = inputs_decide.read_tables(bodies[issue] if issue in bodies else "").get((trailer.run, path))
        tables.append(table_copy(path, table.rows if table is not None else ()))
    return RunEntry(n, facts.head, facts.base, facts.merged_at, trailer.issues, trailer.run, trailer.mode, tuple(tables))


def build_map(hub: GitHub, rec: record_decide.Record, release: Optional[Pull], commit: str) -> AcceptanceMap:
    """リリース記録 `rec` の含めた PR から対応の記録を作る。`release` は本番へ入れた PR（作らない形では None）、`commit` は本番へ
    入れたコミット。

    含めた PR と `確認の表` の Issue の本文を各 1 回のまとめた読み取りで読む。信用しない書き手の PR の本文からは
    「通した工程」の行を読まない。マージしていない PR があれば `AcceptanceError`。"""
    if not commit:
        raise AcceptanceError(f"値 {rec.version} の本番へ入れたコミットが読めない。対応の記録を作れない")
    facts = _pull_facts(hub, rec.included, release, commit)
    trailers = {n: run_trailer_decide.parse_trailer(f.body) if f.trusted else None for n, f in facts.items()}
    wanted = sorted({issue for t in trailers.values() if t is not None for issue, _ in t.tables})
    got = hub.nodes(wanted, "issue", "body") if wanted else {}
    bodies = {n: text_of(v.get("body")) for n, v in got.items()}
    runs = tuple(_run_entry(n, facts[n], trailers[n], bodies, hub.repo) for n in rec.included)
    made = AcceptanceMap(
        commit, release.number if release else None, release.head_sha if release else None, runs, {}, rec.version, rec.unit
    )
    return made._replace(targets=first_targets(made))


def trusted_comments(hub: GitHub, number: int) -> list[tuple[Authored, bool]]:
    """PR `number` のコメント（古い順）と、書き手を信用するか。"""
    return [(c, hub.trusts(c)) for c in hub.comments(number)]


def read_map(hub: GitHub, pr: int, version: str, unit: Optional[str]) -> AcceptanceMap:
    """記録の PR `pr` のコメントを 1 回読み、値 `version`・単位 `unit` の有効な対応の記録を返す。無ければ `AcceptanceError`。"""
    found = valid_map(trusted_comments(hub, pr), version, unit)
    if found is None:
        where = f"値 {version}" + (f"・単位 {unit}" if unit is not None else "")
        raise AcceptanceError(f"#{pr} に{where}の対応の記録が無い。release-steps record-acceptance を打つ")
    return found


class Given(NamedTuple):
    """`record-acceptance` の引数。"""

    pr: int
    version: str
    commit: str
    release_pr: Optional[int]
    included: tuple[int, ...]
    unit: Optional[str]


def given_of(args: argparse.Namespace) -> Given:
    return Given(args.pr, args.version, args.commit, args.release_pr, tuple(sorted(set(args.included))), args.unit)


def _release_pull(hub: GitHub, number: Optional[int], commit: str) -> Optional[Pull]:
    """本番へ入れた PR。未マージ（`strict` の squash）ならマージのコミットを本番へ入れたコミットにして返す。"""
    if number is None:
        return None
    pull = hub.pull(number)
    return pull if pull.merged else pull._replace(merge_sha=commit)


def record_acceptance(hub: GitHub, given: Given, require_writer: Callable[[GitHub], None]) -> tuple[str, AcceptanceMap, str]:
    """手で置いたリリース記録に対応の記録を足す。記録の PR に同じ値と単位の有効な記録があれば書かずに `KEPT` を返す。

    返す値は（`WRITTEN` か `KEPT`、対応の記録、書いたコメントの URL（書かなければ空））。書く前に `require_writer` で書く token の
    書き手を確かめる（`record.require_trusted_writer`。`record` がこのモジュールを読むので呼び手が渡す）。含めた PR が未マージなら
    `AcceptanceError`（何も書かない）。"""
    held = valid_map(trusted_comments(hub, given.pr), given.version, given.unit)
    if held is not None:
        return KEPT, held, ""
    rec = record_decide.Record(given.version, given.release_pr or given.pr, given.included, given.unit)
    made = build_map(hub, rec, _release_pull(hub, given.release_pr, given.commit), given.commit)
    require_writer(hub)
    return WRITTEN, made, Publisher(hub).comment(given.pr, render_acceptance(made, given.pr)).url


def add_record_acceptance(p: argparse.ArgumentParser) -> None:
    """`release-steps record-acceptance` の引数（`--pr`・`--root`・`--repo` は CLI の共通の登録が足す）。"""
    p.add_argument("--version", required=True, help="リリース記録の `バージョン:` の値（出したものを指す値）")
    p.add_argument("--commit", required=True, help="本番へ入れたコミット")
    p.add_argument("--release-pr", type=int, help="本番へ入れた PR（リリースの PR を作らない形では省く）")
    p.add_argument(
        "--included",
        type=int,
        action="append",
        required=True,
        help="本番へ入れた変更に含めた PR（`スプリント:` の行の PR。繰り返せる。記録を置いた PR がリリースの PR でなければそれも含める）",
    )
    p.add_argument("--unit", help="リリースの単位の名前（単位が 2 つ以上のときだけ）")
