"""リリースの対応の記録を作り、記録の PR へ書き、読む（`release-steps record-acceptance`。#4735 の決定 2・決定 4）。

- 作る（`build_map`）: 含めた PR と、「通した工程」の `確認の表` の Issue の本文を、GitHub のまとめた読み取りで 1 回ずつ読む。
  含めた PR はマージ済みでなければ止まる（リリースの PR と同じ PR が `strict` の squash で未マージの場合だけ受ける）
- 書く: `release-steps record`（`record.write`・`record_unversioned.write_unversioned`）は記録の PR のリリース記録の JSON に入れる。
  手で置いたリリース記録には `record-acceptance` が対応の記録だけのコメントを 1 回足す。同じ値と単位の有効な記録があれば書かない
- 読む（`read_map`）: 記録の PR のコメントを 1 回読み、信用する書き手の有効な記録を返す（選び方は `acceptance_record_decide.valid_map`）

- 訂正する（`record-acceptance --reason`）: 訂正の前と後の記録で、Issue ごとに本番へ入れた要求仕様書（`requirements_history.release_docs`）
  と選ぶ実行の値を読み比べ、同じ Issue は前の確認対象のハッシュ値を引き継ぐ（`acceptance_record_decide.corrected_targets`）
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters import redmine
from ndf.adapters.github import Authored, GitHub, Pull, text_of
from ndf.adapters.github_pulls import PULL_FIELDS, closing_keyword_issues
from ndf.adapters.publish import Publisher
from ndf.core import run_trailer_decide
from ndf.core.plan import inputs_decide
from ndf.adapters.git import Git
from ndf.core import requirements_history
from ndf.core.requirements_decide import Doc, RequirementsError, missing_gaps, needs_requirements
from ndf.domains.release import record_decide, record_read
from ndf.domains.release.acceptance_record_decide import (
    AcceptanceError,
    AcceptanceMap,
    RunEntry,
    chosen_run,
    oldest_base,
    corrected_targets,
    first_targets,
    map_issues,
    render_acceptance,
    table_copy,
    valid_map,
)

# 含めた PR を読む GraphQL の選択（`Pull.from_graphql` が読む項目に、マージした時刻とマージコミットの第 1 親を足す）
MERGED_FIELDS = f"{PULL_FIELDS} mergedAt mergeCommit {{ oid parents(first: 1) {{ nodes {{ oid }} }} }}"


def _refs(prefix: str) -> re.Pattern[str]:
    """本文の `Refs {prefix}#<番号>` の行（`progress.issue_values.requirements_refs` と `pr` のテンプレートが書く形）。"""
    return re.compile(rf"^Refs((?:\s+{re.escape(prefix)}#[1-9][0-9]*)+)\s*$", re.MULTILINE)


def _ref_number(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\S){re.escape(prefix)}#([1-9][0-9]*)")


# 対応の記録を足せないときの案内（Issue の管理先が Redmine で、キーを持たないプロセス）
def no_key() -> str:
    """対応の記録を足せないときの停止理由（`ndf relay run` の会話なら、キーを持つ会話の始め方を添える）。"""
    return f"対応の記録を足すには API キーが必要（環境変数 {redmine.KEY_ENV} を入れて起動した会話で打つ{redmine.keyed_start_hint()}）"


# 書いた結果
WRITTEN, KEPT = "written", "kept"


class _Facts(NamedTuple):
    """含めた PR 1 本の、対応の記録に固定する値と本文。`trusted` は本文の書き手を信用するか。"""

    head: str
    base: str
    merged_at: str
    body: str
    trusted: bool


def referenced_issues(body: str, repo: str, prefix: str = "") -> tuple[int, ...]:
    """「通した工程」の行が無い PR の Issue: 本文の `Refs {prefix}#<番号>` の行と closing keywords の番号（小さい順・重複なし）。

    `prefix` が空でなければ（`redmine`）`Refs` の行だけを読み、GitHub の closing keywords の番号は拾わない（#5418）。"""
    number = _ref_number(prefix)
    found = {int(n) for m in _refs(prefix).finditer(body) for n in number.findall(m.group(1))}
    return tuple(sorted(found if prefix else found | set(closing_keyword_issues(body, repo))))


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


def _run_entry(
    n: int, facts: _Facts, trailer: Optional[run_trailer_decide.Trailer], bodies: Mapping[int, str], repo: str, prefix: str = ""
) -> RunEntry:
    """含めた PR 1 本の `runs` の 1 件。「通した工程」の行が無ければ `Refs` と closing keywords の Issue だけを持つ。

    確認の表は、`確認の表` の行の Issue の本文の、その実行と要求仕様書の組の表をコピーする（表が無ければ行の無い表）。"""
    if trailer is None:
        return RunEntry(n, facts.head, facts.base, facts.merged_at, referenced_issues(facts.body, repo, prefix), "", "", ())
    tables = []
    for issue, path in trailer.tables:
        table = inputs_decide.read_tables(bodies[issue] if issue in bodies else "").get((trailer.run, path))
        tables.append(table_copy(path, table.rows if table is not None else ()))
    return RunEntry(n, facts.head, facts.base, facts.merged_at, trailer.issues, trailer.run, trailer.mode, tuple(tables))


# 確認の表を持つ Issue の番号 → 本文
ReadBodies = Callable[[Sequence[int]], Mapping[int, Optional[str]]]


class IssueSource(NamedTuple):
    """対応の記録を作るときの Issue の読み先（#5418）。呼び出し側が管理先で選ぶ（`github_issues`・`acceptance_ensure.issue_source_of`）。

    `read` は本文の読み取り、`prefix` は参照の接頭辞（`tracker.ref_prefix`）、`defer` は対応の記録を後回しにするか
    （本文を読むキーを持たない CD。`acceptance_ensure.defers_acceptance`）。"""

    read: ReadBodies
    prefix: str = ""
    defer: bool = False


def github_issues(hub: GitHub) -> IssueSource:
    """Issue の本文を GitHub の Issue から 1 回のまとめた読み取りで読む。"""

    def read(numbers: Sequence[int]) -> dict[int, Optional[str]]:
        return {n: text_of(v.get("body")) for n, v in hub.nodes(numbers, "issue", "body").items()}

    return IssueSource(read)


def build_map(hub: GitHub, rec: record_decide.Record, release: Optional[Pull], commit: str, source: IssueSource) -> AcceptanceMap:
    """リリース記録 `rec` の含めた PR から対応の記録を作る。`release` は本番へ入れた PR（作らない形では None）、`commit` は本番へ
    入れたコミット。

    含めた PR と `確認の表` の Issue の本文を各 1 回のまとめた読み取りで読む。信用しない書き手の PR の本文からは
    「通した工程」の行を読まない。マージしていない PR があれば `AcceptanceError`。`source` は Issue の本文の読み先と参照の接頭辞
    （`redmine` なら `redmine#<番号>` の形だけを読む。#5418）。"""
    if not commit:
        raise AcceptanceError(f"値 {rec.version} の本番へ入れたコミットが読めない。対応の記録を作れない")
    facts = _pull_facts(hub, rec.included, release, commit)
    trailers = {n: run_trailer_decide.parse_trailer(f.body, source.prefix) if f.trusted else None for n, f in facts.items()}
    wanted = sorted({issue for t in trailers.values() if t is not None for issue, _ in t.tables})
    bodies = {n: text_of(body) for n, body in source.read(wanted).items()} if wanted else {}
    runs = tuple(_run_entry(n, facts[n], trailers[n], bodies, hub.repo, source.prefix) for n in rec.included)
    made = AcceptanceMap(
        commit, release.number if release else None, release.head_sha if release else None, runs, {}, rec.version, rec.unit
    )
    return made._replace(targets=first_targets(made))


def trusted_comments(hub: GitHub, number: int) -> list[tuple[Authored, bool]]:
    """PR `number` のコメント（古い順）と、書き手を信用するか。"""
    return [(c, hub.trusts(c)) for c in hub.comments(number)]


def saved_targets(path: str) -> Optional[dict[int, str]]:
    """保存した `records` の出力（結果 JSON か、その `outputs`）の Issue ごとの確認対象のハッシュ値。対応の記録が無ければ None。

    読めなければ `OSError`・`ValueError`、形が違えば `KeyError`・`TypeError`・`ValueError`。"""
    with open(path, encoding="utf-8") as f:
        got = json.load(f)
    outputs = got["outputs"] if isinstance(got, dict) and isinstance(got.get("outputs"), dict) else got
    rows = outputs.get("acceptance_targets") if isinstance(outputs, dict) else None
    if not isinstance(rows, list):
        return None
    return {int(r["issue"]): str(r["target"]) for r in rows}


def held_map(hub: GitHub, pr: int, version: str, unit: Optional[str]) -> Optional[AcceptanceMap]:
    """記録の PR `pr` のコメントを 1 回読み、信用する書き手の、値 `version`・単位 `unit` の有効な対応の記録（無ければ None）。"""
    return valid_map(trusted_comments(hub, pr), version, unit)


def read_map(hub: GitHub, pr: int, version: str, unit: Optional[str], ensure: Optional[record_read.Ensure] = None) -> AcceptanceMap:
    """記録の PR `pr` のコメントを 1 回読み、値 `version`・ユニット `unit` の有効な対応の記録を返す。無ければ `AcceptanceError`。

    `ensure` があれば、`record_read.read_with_map` と同じ代表のリリース記録（信用する書き手だけ）を選んで渡し、足した対応の記録を返す。
    選べる記録が無ければ `ensure` を呼ばない（#5418）。"""
    comments = hub.comments(pr)
    found = valid_map([(c, hub.trusts(c)) for c in comments], version, unit)
    if found is None and ensure is not None:
        rep = record_read.representative_of(hub, pr, record_read.Selection(version, None, unit), comments)[1]
        if rep is not None:
            return ensure(pr, rep)
    if found is None:
        where = f"値 {version}" + (f"・単位 {unit}" if unit is not None else "")
        raise AcceptanceError(f"#{pr} に{where}の対応の記録が無い。release-steps record-acceptance を打つ")
    return found


class Given(NamedTuple):
    """`record-acceptance` の引数。`reason` は訂正の理由（訂正でなければ None）。"""

    pr: int
    version: str
    commit: str
    release_pr: Optional[int]
    included: tuple[int, ...]
    unit: Optional[str]
    reason: Optional[str] = None


def given_of(args: argparse.Namespace) -> Given:
    return Given(args.pr, args.version, args.commit, args.release_pr, tuple(sorted(set(args.included))), args.unit, args.reason)


# 対応の記録と番号から、本番へ入れた要求仕様書を読む関数（`released_docs` を包んだもの）
ReadDocs = Callable[[AcceptanceMap, frozenset[int]], Sequence[Doc]]


def with_requirements(m: AcceptanceMap) -> frozenset[int]:
    """要求仕様書を持つ Issue（その Issue を含む実行のどれかが、要求仕様書を求めるモードか、モードが空）。"""
    return frozenset(n for n in map_issues(m) if any(needs_requirements(r.mode) for r in m.runs if n in r.issues))


def released_docs(
    git: Git, remote: str, m: AcceptanceMap, numbers: Sequence[int], repo: str, warnings: Optional[list[str]] = None
) -> list[Doc]:
    """対応の記録 `m` の本番へ入れた要求仕様書を、`numbers` の順に返す（同じ番号は 1 回）。無い番号があれば `incomplete` で止まる。

    新旧の形が並んで残っていて新しい形を採ったなどの注意は、`warnings` を渡せばそこへ足す。"""
    wanted = list(dict.fromkeys(numbers))
    docs = requirements_history.release_docs(git, remote, m.as_json(), frozenset(wanted), repo, oldest_base(m))
    if warnings is not None:
        warnings.extend(docs.warnings)
    found = {d.issue: d for d in docs}
    missing = [n for n in wanted if n not in found]
    if missing:
        reason = "本番へ入れたコミットにも PR の履歴にも要求仕様書が無い"
        gaps = missing_gaps(missing, reason)
        raise RequirementsError("incomplete", f"{reason}（{'・'.join(f'#{n}' for n in missing)}）", gaps)
    return [found[n] for n in wanted]


def readings(m: AcceptanceMap, read_docs: ReadDocs) -> dict[int, Any]:
    """Issue ごとの、確認対象のハッシュ値を比べる読み出し結果（`commit`・選ぶ実行の値・本番へ入れた要求仕様書のパスと内容）。

    要求仕様書を読めない Issue は `requirements` を None にする（前後の片方だけ None なら違うものになる）。"""
    docs = {d.issue: d for d in read_docs(m, with_requirements(m))}
    out = {}
    for n in map_issues(m):
        run = chosen_run(m, n)
        doc = {"path": docs[n].path, "body": docs[n].body} if n in docs else None
        out[n] = {"commit": m.commit, "run": run.compared() if run is not None else {}, "doc": doc}
    return out


def _release_pull(hub: GitHub, number: Optional[int], commit: str) -> Optional[Pull]:
    """本番へ入れた PR。未マージ（`strict` の squash）ならマージのコミットを本番へ入れたコミットにして返す。"""
    if number is None:
        return None
    pull = hub.pull(number)
    return pull if pull.merged else pull._replace(merge_sha=commit)


def record_acceptance(
    hub: GitHub, given: Given, require_writer: Callable[[GitHub], None], source: IssueSource, read_docs: Optional[ReadDocs] = None
) -> tuple[str, AcceptanceMap, str]:
    """手で置いたリリース記録に対応の記録を足すか、`given.reason` があれば有効な記録を訂正する。

    足すとき、記録の PR に同じ値と単位の有効な記録があれば書かずに `KEPT` を返す。訂正は作り直した記録を、前と後の読み出し結果
    （`readings`。要求仕様書は `read_docs` で読む）を比べた確認対象のハッシュ値で、元を残したまま追記する。訂正する記録が無ければ
    `AcceptanceError`。返す値は（`WRITTEN` か `KEPT`、対応の記録、書いたコメントの URL（書かなければ空））。書く前に
    `require_writer` で書く token の書き手を確かめる（`record.require_trusted_writer`。`record` がこのモジュールを読むので呼び手が
    渡す）。含めた PR が未マージか、Issue の本文を読むキーが無ければ `AcceptanceError`（何も書かない）。"""
    held = held_map(hub, given.pr, given.version, given.unit)
    if given.reason is None and held is not None:
        return KEPT, held, ""
    if source.defer:
        raise AcceptanceError(no_key())
    if given.reason is not None and (held is None or read_docs is None):
        raise AcceptanceError(f"#{given.pr} に値 {given.version} の訂正する対応の記録が無い。--reason を付けずに打つ")
    rec = record_decide.Record(given.version, given.release_pr or given.pr, given.included, given.unit)
    made = build_map(hub, rec, _release_pull(hub, given.release_pr, given.commit), given.commit, source)
    if given.reason is not None and held is not None and read_docs is not None:
        made = made._replace(targets=corrected_targets(held.targets, readings(held, read_docs), readings(made, read_docs)))
    require_writer(hub)
    return WRITTEN, made, Publisher(hub).comment(given.pr, render_acceptance(made, given.pr, given.reason)).url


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
    p.add_argument("--reason", help="有効な対応の記録を訂正する理由（訂正の記録を追記し、元の記録は残す）")
