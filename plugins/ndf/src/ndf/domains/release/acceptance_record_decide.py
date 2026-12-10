"""リリースの対応の記録の型・確認対象のハッシュ値・実行の選び方・有効な記録の選び方（判断だけ。#4735 の決定 2・決定 4）。

対応の記録は、何を本番へ入れ、どの実行で何を確かめたかを、リリースした時点で記録の PR のコメントに固定したものである
（設計（分割）の「リリースの対応の記録」）。リリース後テストは、PR の本文と Issue の確認の表を読み直さずにこの記録を読む。

| 保存先 | 形 |
| --- | --- |
| リリース記録（`record_decide.RECORD_MARK`）の JSON | キー `ACCEPTANCE_KEY` に対応の記録を入れる（`release-steps record` が書く） |
| 対応の記録のコメント（`ACCEPTANCE_MARK`）の JSON | `version`・単位が 2 つ以上のときだけ `unit`・`record`（記録の PR）・`ACCEPTANCE_KEY`、訂正なら `reason` |

対応の記録の形の正はスキーマ `release-verification` の `$defs/acceptance` である。確認対象のハッシュ値は Issue ごとに持ち、
テストの合否をどの内容に対するものかに結ぶ（設計（分割）の「リリースの対応の記録」）。`acceptance_digest` で作る。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional, Protocol, TypeVar

from ndf import cli, contracts, identity
from ndf.contracts import result
from ndf.core.plan.inputs_decide import TableRow
from ndf.core.requirements_decide import DIGEST_CHARS
from ndf.domains.release import record_decide

# リリース記録の JSON のキー（正はスキーマの `$defs/acceptance_key`）
ACCEPTANCE_KEY = record_decide.ACCEPTANCE_KEY
# 対応の記録だけのコメントのマーカー（手で置いたリリース記録に足すときと訂正）
ACCEPTANCE_MARK = f"<!-- {identity.FIXED_WORDS['workflow_namespace']}:release-acceptance -->"
# 対応の記録の形
ACCEPTANCE_SCHEMA = f"{record_decide.ACCEPTANCE_SCHEMA_FILE}#/$defs/{ACCEPTANCE_KEY}"


class AcceptanceError(Exception):
    """対応の記録を作れない・読めない（含めた PR が未マージ・記録が無い・投稿の後に編集された・形が違う）。

    `command` は、打てば先へ進めるコマンド（結果 JSON の `command` の形）。呼び出し側が結果の `next` に載せる。"""

    def __init__(self, detail: str, command: Optional[dict[str, Any]] = None) -> None:
        super().__init__(detail)
        self.command = command


class Deferred(NamedTuple):
    """対応の記録を後回しにしたリリース記録のユニット（#5418）。`commit` は本番へ入れたコミット（決められなければ None）。"""

    pr: int
    version: str
    unit: Optional[str]
    commit: Optional[str]
    release_pr: Optional[int]
    included: tuple[int, ...]


def acceptance_command(d: Deferred) -> dict[str, Any]:
    """後回しにした対応の記録を足す `release-steps record-acceptance`。コミットが決まらなければ、打つ側が `--commit` を埋める。"""
    argv = ["--pr", str(d.pr), "--version", d.version]
    argv += ["--commit", d.commit] if d.commit is not None else []
    argv += ["--release-pr", str(d.release_pr)] if d.release_pr is not None else []
    argv += [word for n in d.included for word in ("--included", str(n))]
    argv += ["--unit", d.unit] if d.unit is not None else []
    return result.command(cli.tool_of(f"{__package__}.cli"), "record-acceptance", *argv, ask=() if d.commit is not None else ("commit",))


class Commented(Protocol):
    """コメント 1 件の本文と、投稿の後に編集されたか（`ndf.adapters.github.Authored` が満たす）。"""

    @property
    def body(self) -> str: ...

    @property
    def edited(self) -> bool: ...


# `candidate_comments` が受け取って返すコメントの型
C = TypeVar("C", bound=Commented)


class RowCopy(NamedTuple):
    """確認の表の 1 行のコピー（`criterion` は条件のハッシュ値。リリース後の行の `means` は空）。"""

    criterion: str
    kind: str
    means: str


class TableCopy(NamedTuple):
    """実行と要求仕様書の組の確認の表のコピー（`requirements` は要求仕様書のパス）。"""

    requirements: str
    rows: tuple[RowCopy, ...]

    def as_json(self) -> dict[str, Any]:
        return {**self._asdict(), "rows": [r._asdict() for r in self.rows]}


def table_copy(path: str, rows: Sequence[TableRow]) -> dict[str, Any]:
    """要求仕様書 `path` の確認の表の行（`inputs_decide.read_tables` が読んだもの）のコピーの JSON。"""
    return TableCopy(path, tuple(RowCopy(r.version, r.kind, r.means) for r in rows)).as_json()


class RunEntry(NamedTuple):
    """`runs` の 1 件。本番へ入れた PR 1 本の「通した工程」の行と、その実行の確認の表のコピー。"""

    pr: int
    head: str
    base: str
    merged_at: str
    issues: tuple[int, ...]
    run: str
    mode: str
    tables: tuple[dict[str, Any], ...]

    def as_json(self) -> dict[str, Any]:
        return {**self._asdict(), "issues": list(self.issues), "tables": [dict(t) for t in self.tables]}

    def compared(self) -> dict[str, Any]:
        """確認対象のハッシュ値を作るときに比べる値（`base`・`merged_at` の訂正では変えない）。"""
        got = self.as_json()
        return {k: got[k] for k in _COMPARED}


# 確認対象のハッシュ値を作るときに比べる、選ぶ実行の値
_COMPARED = ("pr", "head", "run", "mode", "tables")


class AcceptanceMap(NamedTuple):
    """対応の記録。`targets` は Issue ごとの確認対象のハッシュ値、`version`・`unit` は指すリリース記録の値と単位（JSON には書かない）。"""

    commit: str
    release_pr: Optional[int]
    release_head: Optional[str]
    runs: tuple[RunEntry, ...]
    targets: dict[int, str]
    version: str
    unit: Optional[str]

    def as_json(self) -> dict[str, Any]:
        got: dict[str, Any] = {"commit": self.commit}
        if self.release_pr is not None:
            got.update(release_pr=self.release_pr, release_head=self.release_head)
        got["runs"] = [r.as_json() for r in self.runs]
        got["targets"] = [{"issue": n, "target": t} for n, t in sorted(self.targets.items())]
        return got


def _ordered(value: Any) -> Any:
    """`canonical` の並べ方。オブジェクトの並び（`tables` と `rows`）は、キーを名前順にした JSON の順に並べる。

    表のキーは `requirements`・`rows`、行のキーは `criterion`・`kind`・`means` の順になるので、表は要求仕様書のパス、行は条件の
    ハッシュ値の順に並ぶ。数の並び（`issues`）は並べ替えない。"""
    if isinstance(value, Mapping):
        return {k: _ordered(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        items = [_ordered(v) for v in value]
        if items and all(isinstance(v, Mapping) for v in items):
            items.sort(key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True))
        return items
    return value


def canonical(value: Any) -> bytes:
    """キーを名前順、空白なし、UTF-8 の JSON。`tables` は要求仕様書のパス、`rows` は条件のハッシュ値の順に並べる。"""
    return json.dumps(_ordered(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def acceptance_digest(*parts: Any) -> str:
    """`parts` を順に並べた配列の `canonical` の SHA-256 の先頭 `DIGEST_CHARS` 桁。"""
    return hashlib.sha256(canonical(list(parts))).hexdigest()[:DIGEST_CHARS]


def chosen_run(m: AcceptanceMap, issue: int) -> Optional[RunEntry]:
    """Issue `issue` を含み、マージが最も新しい実行。`merged_at` が空の実行（未マージの squash）は最も新しいとみなす。"""
    found = [r for r in m.runs if issue in r.issues]
    if not found:
        return None
    return max(found, key=lambda r: (r.merged_at == "", r.merged_at))


def oldest_base(m: AcceptanceMap) -> Optional[str]:
    """最も古くマージされた PR の `base`（`merged_at` が空の PR は最も新しいとみなす）。実行が無ければ None。"""
    if not m.runs:
        return None
    return min(m.runs, key=lambda r: (r.merged_at == "", r.merged_at)).base


def copy_rows(run: RunEntry, path: str) -> tuple[RowCopy, ...]:
    """実行 `run` の、要求仕様書 `path` の確認の表のコピーの行。表が無ければ行の無い並び。"""
    for table in run.tables:
        got = TableCopy(**table)
        if got.requirements == path:
            return tuple(RowCopy(**row) for row in got.rows)
    return ()


def map_issues(m: AcceptanceMap) -> list[int]:
    """対応の記録が指す Issue（小さい順）。"""
    return sorted({n for r in m.runs for n in r.issues})


def first_targets(m: AcceptanceMap) -> dict[int, str]:
    """最初の記録の Issue ごとの確認対象のハッシュ値。`commit`・Issue の番号・選ぶ実行の値から作り、要求仕様書は読まない。"""
    out = {}
    for n in map_issues(m):
        run = chosen_run(m, n)
        out[n] = acceptance_digest(m.commit, n, run.compared() if run is not None else {})
    return out


def corrected_targets(prev: Mapping[int, str], before: Mapping[int, Any], after: Mapping[int, Any]) -> dict[int, str]:
    """訂正の後の Issue ごとの確認対象のハッシュ値。訂正の前と後の読み出し結果が同じ Issue は前の値を引き継ぎ、違うか足された
    Issue は前の値（無ければ空）と訂正後の読み出し結果から新しい値を作る。元の内容に戻しても前の値には戻らない。"""
    out = {}
    for n, got in after.items():
        same = n in prev and n in before and canonical(before[n]) == canonical(got)
        out[n] = prev[n] if same else acceptance_digest(prev[n] if n in prev else "", got)
    return out


def map_of(raw: Any, version: str, unit: Optional[str]) -> Optional[AcceptanceMap]:
    """JSON を型にする。形がスキーマ（`ACCEPTANCE_SCHEMA`）に合わなければ None。"""
    if contracts.schema_errors(raw, ACCEPTANCE_SCHEMA):
        return None
    runs = tuple(RunEntry(**{**r, "issues": tuple(r["issues"]), "tables": tuple(r["tables"])}) for r in raw["runs"])
    targets = {t["issue"]: t["target"] for t in raw["targets"]}
    release_pr = raw["release_pr"] if "release_pr" in raw else None
    release_head = raw["release_head"] if "release_head" in raw else None
    return AcceptanceMap(raw["commit"], release_pr, release_head, runs, targets, version, unit)


def render_acceptance(m: AcceptanceMap, record_pr: int, reason: Optional[str] = None) -> str:
    """対応の記録だけのコメントの本文（手で置いたリリース記録に足すときと、`reason` を持つ訂正）。"""
    payload: dict[str, Any] = {"version": m.version, "record": record_pr, ACCEPTANCE_KEY: m.as_json()}
    if m.unit is not None:
        payload["unit"] = m.unit
    if reason is not None:
        payload["reason"] = reason
    issues = " ".join(f"#{n}" for n in map_issues(m)) or "無し"
    title = "リリースの対応の記録の訂正" if reason is not None else "リリースの対応の記録"
    block = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return f"{ACCEPTANCE_MARK}\n## {title}\n\n対象の値: {m.version}\n対象の Issue: {issues}\n\n```json\n{block}\n```\n"


def _candidate(body: str, version: str, unit: Optional[str]) -> Optional[tuple[Any, bool]]:
    """コメント 1 件が値 `version`・単位 `unit` の対応の記録を持てば（JSON, 訂正か）。持たなければ None。"""
    rec = record_decide.parse_record(body)
    if rec is not None:
        if (rec.version, rec.unit) == (version, unit) and rec.acceptance is not None:
            return rec.acceptance, False
        return None
    got = record_decide.payload_of(body, ACCEPTANCE_MARK)
    if got is None or (got.get("version"), got.get("unit")) != (version, unit) or ACCEPTANCE_KEY not in got:
        return None
    return got[ACCEPTANCE_KEY], "reason" in got


def _may_hold(body: str, version: str, unit: Optional[str]) -> bool:
    """コメント 1 件が値 `version`・単位 `unit` の対応の記録の候補か。JSON が読めない記録も候補にする（信用する書き手なら
    `valid_maps` が `UnreadableRecord` で止まる）。"""
    try:
        return _candidate(body, version, unit) is not None
    except record_decide.UnreadableRecord:  # noqa: NDF401 利用者の入力: 書き手を照会してから valid_maps が扱う
        return True


def candidate_comments(comments: Sequence[C], version: str, unit: Optional[str], trusts: Callable[[C], bool]) -> list[tuple[C, bool]]:
    """`valid_maps` に渡す組（古い順）。値 `version`・単位 `unit` の対応の記録の候補だけを残し、その書き手だけを `trusts` で照会する
    （候補でないコメントの書き手の権限は照会しない）。"""
    return [(c, trusts(c)) for c in comments if _may_hold(c.body, version, unit)]


def valid_map(comments: Sequence[tuple[Commented, bool]], version: str, unit: Optional[str]) -> Optional[AcceptanceMap]:
    """信用する書き手（組の 2 つ目が真）の、値 `version`・単位 `unit` の対応の記録のうち、訂正が無ければ最初、あれば最も新しい
    訂正を選ぶ（`comments` は古い順）。無ければ None。対応の記録を持つコメントが投稿の後に編集されているか、選んだ記録の
    形が違えば `AcceptanceError`。"""
    return valid_maps(comments, version, unit)[1]


def valid_maps(
    comments: Sequence[tuple[Commented, bool]], version: str, unit: Optional[str]
) -> tuple[Optional[AcceptanceMap], Optional[AcceptanceMap]]:
    """（訂正の前の最初の記録、`valid_map` が選ぶ記録）。最初の記録が無く訂正だけがあれば、1 つ目は訂正の最初のもの。"""
    first: Optional[Any] = None
    corrected: Optional[Any] = None
    earliest: Optional[Any] = None
    for comment, trusted in comments:
        got = _candidate(comment.body, version, unit) if trusted else None
        if got is None:
            continue
        if comment.edited:
            raise AcceptanceError(f"値 {version} の対応の記録のコメントが投稿の後に編集されている。編集されたコメントは読まない")
        raw, is_correction = got
        earliest = raw if earliest is None else earliest
        if is_correction:
            corrected = raw
        elif first is None:
            first = raw
    chosen = corrected if corrected is not None else first
    if chosen is None:
        return None, None
    return _typed(first if first is not None else earliest, version, unit), _typed(chosen, version, unit)


def _typed(raw: Any, version: str, unit: Optional[str]) -> AcceptanceMap:
    made = map_of(raw, version, unit)
    if made is None:
        raise AcceptanceError(f"値 {version} の対応の記録の形が違う（スキーマ {ACCEPTANCE_SCHEMA}）")
    return made


def target_rows(first: Optional[AcceptanceMap], chosen: AcceptanceMap) -> list[dict[str, Any]]:
    """`records` の `acceptance_targets`: Issue ごとの確認対象のハッシュ値と、最初の記録（訂正の前）から変わったか足されたか。"""
    before = first.targets if first is not None else {}
    return [{"issue": n, "target": t, "changed": n not in before or before[n] != t} for n, t in sorted(chosen.targets.items())]
