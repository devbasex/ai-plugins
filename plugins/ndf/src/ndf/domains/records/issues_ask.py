"""人に聞く一覧の `ndf records issues propose` と、人の回答の `answer`（#5300 の決定 5。詳細設計の issues_cmd）。

`propose` は質問の前に一覧を保存し、識別子と一覧のファイルの SHA-256 を返す。`answer` はその一覧への人の回答を、一覧のスプリントの
工程の記録へ追記する（拒否なら、行ごとの拒否のキーをリポジトリごとの記録へ同じトランザクションで追記する）。どちらもファイルを
動かさない。退避と完全な削除（`cleanup`）と移行（`migrate`）は、ここで記録した承認を読む。

片付けの行は、AI が確かめた中身を移した先（確定仕様のパスか、このリポジトリの Issue・PR の URL）と、確かめたときに読んだその
バージョンを持つ。`progress.command` は読まない（`progress.command` が完了・中止の後にこのパッケージを呼ぶので、読むと依存の輪になる）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import os
import re
import secrets
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import internal, result
from ndf.core import durable_locks, places
from ndf.domains.records import issues_decide, issues_untracked
from ndf.domains.records.issues_decide import Answer
from ndf.domains.records.issues_files import file_bytes, relative_inside
from ndf.domains.records.issues_scan import TOOL, ScanError
from ndf.progress import model, stages, store

OPERATIONS = ("migrate", "settings", "cleanup")
CLEANUP, SETTINGS = "cleanup", "settings"
ANSWERED, REFUSED_EVENT = "issues_answered", "issues_refused"
# 完了した移行が使った一覧の行（リポジトリの記録。同じ行の承認を、次の移行で使い回さない）
MIGRATED_EVENT = "issues_migrated"
# 退避した文書を元のパスへ戻す人の指示（リポジトリの記録。スプリントを終えた後にも書ける）
RESTORE_EVENT = "issues_restore_ordered"
# 一覧のファイル（表 ndf-files の行。パスの <id> は一覧の識別子）と、その親の中のロックのファイル。ロックは消さない
_LIST_ROW, _LIST_ID_PART, LOCK = "issues-list", "<id>", "lock"
# 拒否の記録と、退避・削除のファイル操作を直列にするロックの区画の数。区画は行の拒否のキーから決めるので、同じ行（組）を
# 扱う拒否と退避・削除だけが待ち合い、ほかの行の回答は待たない
_STRIPES = 64
# 拒否のキーの秘密の値（表 ndf-files の行）とその長さ（バイト）
_SECRET_ROW, _SECRET_BYTES = "issues-refusal-key", 32
# 退避の記録の保存先（表 ndf-files の行。`cleanup` が一覧ごとに作る。ここでは再実行の判定で有無を見る）
_QUARANTINE_ROW = "issues-cleanup"
_LIST_ID = places.UUID_HEX  # 一覧の識別子は uuid4 の 16 進（チェックアウトの識別と同じ形）
_SHA = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"
_SPEC_VERSION = re.compile(rf"commit:({_SHA}),blob:({_SHA})")
_BODY_VERSION = re.compile(r"body-sha256:([0-9a-f]{64})")
_GITHUB_URL = re.compile(r"https://github\.com/([^/\s]+)/([^/\s]+)/(issues|pull)/([1-9][0-9]*)")
# URL の種類 → GitHub の応答の `__typename`
_URL_TYPES = {"issues": "Issue", "pull": "PullRequest"}
# 中身を移した先のバージョンを読む GraphQL の選択。1 行に 1 つのエイリアスで読む（照会の件数を行の数に抑える）。
# 確定仕様は、既定のブランチの最新のコミットでの blob・渡したコミットとの比べた結果・渡したコミットでの blob
_SPEC = (
    "defaultBranchRef {{ target {{ ... on Commit {{ file(path: {path}) {{ oid }} }} }} compare(headRef: {commit}) {{ status }} "
    "at: repository {{ object(expression: {expr}) {{ ... on Blob {{ oid }} }} }} }}"
)
# Issue・PR は種類（別名 kind）と本文
_BODY = "issueOrPullRequest(number: {}) {{ kind: __typename ... on Issue {{ body }} ... on PullRequest {{ body }} }}"
# 既定のブランチの履歴に、渡したコミットが含まれるときの比べた結果（GraphQL の `Ref.compare` の `status`）
_IN_HISTORY = ("BEHIND", "IDENTICAL")


class AskError(Exception):
    """一覧を保存しない・回答を書かない理由。`kind` は停止理由の表の語。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


@dataclasses.dataclass(frozen=True)
class Proposal:
    """`propose` のリクエスト。`destinations`・`versions` は元のパス → 中身を移した先・確かめたときに読んだそのバージョン。"""

    operation: str
    paths: Sequence[str] = ()
    destinations: Mapping[str, str] = dataclasses.field(default_factory=dict)
    versions: Mapping[str, str] = dataclasses.field(default_factory=dict)
    machine: Optional[str] = None
    machine_env: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class Reply:
    """`answer` に渡す人の回答。`list_sha256` は質問に添えた一覧のファイルの SHA-256。"""

    list_id: str
    list_sha256: str
    value: str
    by: str
    via: Optional[str]
    answer_id: Optional[str] = None


@dataclasses.dataclass
class ListRow:
    """一覧の 1 行。`target` は移行の移し先か片付けの退避先、`condition` は片付けの候補の条件（パスから決まる）。
    `destination`・`destination_version` は AI が確かめた、中身を移した先と、確かめたときに読んだそのバージョン。"""

    path: str
    sha256: Optional[str]
    target: Optional[str] = None
    condition: Optional[str] = None
    destination: Optional[str] = None
    destination_version: Optional[dict[str, str]] = None
    before: Optional[str] = None
    after: Optional[str] = None
    index_before: Optional[str] = None
    index_after: Optional[str] = None
    # 承認する人に見せる、書き換えで変わる箇所（移行の文書はworktreeのバージョンとインデックスのバージョンの行、設定は対象パスの glob、
    # 用語集の SSOT は語ごとの `pending_source`）。一覧のファイルに載るので、承認はこの中身に結び付く
    changes: Optional[list[dict[str, Any]]] = None
    index_changes: Optional[list[dict[str, Any]]] = None


def listed_rows(listed: Mapping[str, Any]) -> list[ListRow]:
    """一覧のファイルの行。"""
    return [ListRow(**row) for row in listed["rows"]]


# 結果の `items` に載せない、一覧の行の欄
_UNSHOWN = frozenset({"destination_version"})


@dataclasses.dataclass(frozen=True)
class SprintFacts:
    """回答を書くスプリントの、照らすのに使う値。"""

    machine_id: str
    repo: str
    state: Optional[str]
    context: Mapping[str, Any]
    last_seq: int = 0


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _var(main: Path) -> Path:
    return places.prepare(places.VAR, main)


def declared(row: str, main: Path, ident: str) -> Path:
    """表 ndf-files の行 `row` のパスの `<id>` を `ident` で埋めたもの。"""
    _var(main)
    return Path(str(places.file_path(row, main)).replace(_LIST_ID_PART, ident))


def quarantine_dir(main: Path, list_id: str) -> Path:
    """一覧の退避先と退避の記録のディレクトリ。"""
    return declared(_QUARANTINE_ROW, main, list_id)


def lists_dir(main: Path) -> Path:
    folder = places.file_path(_LIST_ROW, main).parent
    _var(main)
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def list_path(main: Path, list_id: str) -> Path:
    if not _LIST_ID.fullmatch(list_id):
        raise AskError("invalid", f"一覧の識別子の形が違う: {list_id!r}")
    return declared(_LIST_ROW, main, list_id)


def sprint_facts(conn: Any, machine_id: str) -> Optional[SprintFacts]:
    """スプリントのリポジトリ・状態・文脈。スプリント（階層 `sprint`）でなければ None。"""
    meta = store.read_machine(conn, machine_id)
    if meta is None or meta["level"] != "sprint":
        return None
    rev, saved = store.read_definition(conn, machine_id)
    raw = internal.read_record(internal.STAGE_SNAPSHOT, saved)
    events = store.read_events(conn, machine_id)
    context = stages.compose_context(raw["context"], stages.recorded_outputs(events, rev))
    return SprintFacts(machine_id, meta["repo"], model.table_state("sprint", events), context, events[-1].seq if events else 0)


def ended(sp: SprintFacts) -> bool:
    return sp.state is not None and model.is_terminal(sp.state)


def _target_sprint(machine: Optional[str], machine_env: Optional[str]) -> str:
    """契機のスプリント。`--machine` か `NDF_MACHINE_ID` のどちらかがあり、両方あれば同じであること。"""
    if not machine and not machine_env:
        raise AskError("precondition", "スプリントが決まらない。--machine か環境変数 NDF_MACHINE_ID を渡す")
    if machine and machine_env and machine != machine_env:
        raise AskError("precondition", f"--machine {machine} と NDF_MACHINE_ID {machine_env} が違うスプリントを指す")
    return str(machine if machine else machine_env)


def _check_checkout(sp: SprintFacts, checkout: Optional[str]) -> None:
    """スプリントの工程の記録のチェックアウトの識別が、このチェックアウトのもの（`checkout`）と同じか。"""
    recorded = sp.context.get(places.CONTEXT_CHECKOUT)
    if recorded is None or recorded != checkout:
        raise AskError(
            "precondition", f"スプリント {sp.machine_id} をこのチェックアウトで作ったと確かめられない（チェックアウトの識別が無いか違う）"
        )


def _check_sprint(sp: Optional[SprintFacts], machine_id: str, root: Path, main: Path, ident: str) -> SprintFacts:
    """一覧を保存してよいスプリントか（作業中・このリポジトリ（識別 `ident`）・このチェックアウト・この作業場所）。"""
    if sp is None:
        raise AskError("precondition", f"スプリント {machine_id} が進捗の保存先に無い")
    if ended(sp):
        raise AskError("precondition", f"スプリント {machine_id} は{model.label(sp.state)}で、回答を書けない")
    if sp.repo != ident:
        raise AskError("precondition", f"スプリント {machine_id} はこのリポジトリのものでない")
    _check_checkout(sp, places.read_checkout_id(root))
    if root != main and sp.context.get("worktree") != str(root):
        raise AskError("precondition", f"{root} はスプリント {machine_id} の作業場所でない")
    return sp


# --- 一覧の行 -----------------------------------------------------------------------------------------


def _file_sha(root: Path, rel: str) -> Optional[str]:
    """作業場所の中の通常のファイルの SHA-256。無い・途中か末尾がリンク・通常のファイルでなければ None。"""
    data = file_bytes(root, rel)
    return _digest(data) if data is not None else None


def _destination_kind(dest: str, repo: str) -> tuple[str, Any]:
    """中身を移した先を（種類, 値）にする。Issue・PR は一覧のリポジトリの中のものに限る。確定仕様はリポジトリの根からのパス。"""
    m = _GITHUB_URL.fullmatch(dest)
    if m:
        if f"{m.group(1)}/{m.group(2)}".casefold() != repo.casefold():
            raise AskError("invalid", f"中身を移した先 {dest} が一覧のリポジトリ {repo} の外にある")
        return "url", (int(m.group(4)), _URL_TYPES[m.group(3)])
    if "://" in dest or not relative_inside(dest):
        raise AskError("invalid", f"中身を移した先 {dest!r} が確定仕様のパスでも GitHub の Issue・PR の URL でもない")
    return "spec", dest


def _version_given(rel: str, kind: str, given: Optional[str]) -> dict[str, str]:
    """`--destination-version` の値を、中身を移した先の種類に合う書式で読む。"""
    if given is None:
        raise AskError("invalid", f"{rel} の中身を移した先のバージョン（--destination-version）が無い")
    pattern, form = (_SPEC_VERSION, "commit:<SHA>,blob:<SHA>") if kind == "spec" else (_BODY_VERSION, "body-sha256:<SHA-256>")
    m = pattern.fullmatch(given)
    if m is None:
        raise AskError("invalid", f"{rel} の中身を移した先のバージョンの書式が違う（{form}）: {given}")
    return {"commit": m.group(1), "blob": m.group(2)} if kind == "spec" else {"body_sha256": m.group(1)}


def _cleanup_rows(root: Path, req: Proposal, repo: str) -> list[ListRow]:
    if not req.paths:
        raise AskError("invalid", "片付けの一覧は --path を省けない（中身を移した先を確かめたファイルだけを載せる）")
    if len(set(req.paths)) != len(req.paths):
        raise AskError("invalid", "同じ --path を 2 回渡している")
    rows = []
    for rel in req.paths:
        if not relative_inside(rel):
            raise AskError("invalid", f"{rel!r} が作業場所の中の正規化した相対パスでない（`./`・連続する `/`・`..` を使わずに渡す）")
        dest = req.destinations.get(rel)
        if not dest:
            raise AskError("invalid", f"{rel} の中身を移した先（--destination）が無い")
        kind, _ = _destination_kind(dest, repo)
        sha = _file_sha(root, rel)
        if sha is None:
            raise AskError("invalid", f"{rel} が作業場所に通常のファイルとして無い")
        version = _version_given(rel, kind, req.versions.get(rel))
        rows.append(ListRow(rel, sha, condition=issues_decide.candidate_condition(rel), destination=dest, destination_version=version))
    return rows


def _alias_plan(rows: Sequence[ListRow]) -> tuple[list[str], dict[str, ListRow]]:
    """行ごとのエイリアスの名前と、名前ごとに照会する代表の行。同じ移した先と同じバージョンの行は 1 つのエイリアスにまとめる。"""
    names: list[str] = []
    firsts: dict[str, ListRow] = {}
    seen: dict[tuple[str, str], str] = {}
    for row in rows:
        key = (str(row.destination), json.dumps(_known(row.destination_version), sort_keys=True))
        name = seen.setdefault(key, f"v{len(seen)}")
        firsts.setdefault(name, row)
        names.append(name)
    return names, firsts


def destination_selection(destination: str, version: Mapping[str, str], repo: str) -> str:
    """中身を移した先の今の状態を読む選択。確定仕様は渡されたコミットでの blob・既定のブランチの最新のコミットでの blob・履歴、
    Issue・PR は種類と本文。中身を移した先が一覧のリポジトリの形でなければ `AskError`。"""
    kind, value = _destination_kind(destination, repo)
    if kind == "spec":
        commit = version["commit"]
        return _SPEC.format(path=json.dumps(value), commit=json.dumps(commit), expr=json.dumps(commit + ":" + value))
    return _BODY.format(value[0])


def _version_selections(firsts: Mapping[str, ListRow], repo: str) -> dict[str, str]:
    """中身を移した先のバージョンを 1 回で読む選択（移した先とバージョンの組に 1 つのエイリアス）。"""
    return {name: destination_selection(str(row.destination), _known(row.destination_version), repo) for name, row in firsts.items()}


def _dig(node: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _known(version: Optional[dict[str, str]]) -> dict[str, str]:
    if version is None:
        raise AskError("invalid", "中身を移した先のバージョンが無い")
    return version


def _same_version(row: ListRow, node: Any, repo: str) -> bool:
    """行の、渡された移した先のバージョンが今のもの（照会の値 `node`）と同じか。

    確定仕様は、渡したコミットが既定のブランチの履歴にあり、そこでの blob と最新のコミットでの blob が渡した blob と同じこと
    （最新のコミットが進んでいても、そのパスの中身が同じなら受け付ける。ファイルが消えていれば違う）。Issue・PR は、URL の種類
    （`issues`・`pull`）が GitHub の応答の種類と同じで、今の本文の SHA-256 が渡した値と同じこと。"""
    kind, value = _destination_kind(str(row.destination), repo)
    version = _known(row.destination_version)
    if kind == "spec":
        blob = version["blob"]
        return (
            _dig(node, "at", "object", "oid") == blob
            and _dig(node, "target", "file", "oid") == blob
            and _dig(node, "compare", "status") in _IN_HISTORY
        )
    return _same_body(node, value[1], version["body_sha256"])


def row_selection(row: ListRow, repo: str) -> str:
    """片付けの行の、中身を移した先の今の状態を読む選択。"""
    return destination_selection(str(row.destination), _known(row.destination_version), repo)


def row_kept(node: Any, row: ListRow, repo: str) -> bool:
    """片付けの行の承認のときに確かめた中身を、今も中身を移した先から取り出せるか。"""
    return destination_kept(node, str(row.destination), _known(row.destination_version), repo)


def destination_kept(node: Any, destination: str, version: Mapping[str, str], repo: str) -> bool:
    """承認のときに確かめた中身を、今も中身を移した先から取り出せるか（`node` は `destination_selection` の照会の値）。

    確定仕様は、既定のブランチの最新のコミットでの blob が同じか、記録したコミットが履歴に含まれること。Issue・PR は、本文の
    SHA-256 が同じこと。"""
    kind, value = _destination_kind(destination, repo)
    if kind == "spec":
        return _dig(node, "target", "file", "oid") == version["blob"] or _dig(node, "compare", "status") in _IN_HISTORY
    return _same_body(node, value[1], version["body_sha256"])


def _same_body(node: Any, type_name: str, digest: str) -> bool:
    body = _dig(node, "body")
    return _dig(node, "kind") == type_name and isinstance(body, str) and _digest(body.encode("utf-8")) == digest


def _check_versions(rows: Sequence[ListRow], hub: GitHub, repo: str) -> None:
    """一覧のリポジトリへの 1 回の照会（分け方と失敗の扱いはアダプターの `GitHub.aliased`）で、中身を移した先のバージョンを
    裏付ける。読めなければ `github`、合わない行が 1 つでもあれば `invalid`。

    一部だけ読めた応答は使わない（読めなかった値で違いを決めきれず、変わった移した先の一覧を返しうるため）。GitHub が戻った
    後にもう一度実行すれば、同じリクエストには同じ一覧を返す。"""
    names, firsts = _alias_plan(rows)
    try:
        got = hub.aliased(_version_selections(firsts, repo))
    except GitHubError as exc:
        raise AskError("github", f"中身を移した先のバージョンを GitHub から読めない。GitHub が戻ってからもう一度実行する: {exc}") from None
    stale = [row.path for i, row in enumerate(rows) if not _same_version(row, got.get(names[i]), repo)]
    if stale:
        raise AskError("invalid", f"中身を移した先が、確かめた後に変わった。確かめ直す: {', '.join(stale)}")


def _migration_rows(root: Path, req: Proposal) -> list[ListRow]:
    """移行と設定の一覧の行。`paths` を省くと、その操作で承認が必要な行をすべて載せる。

    移行の行は、追跡していない文書とステージした追加の、worktreeとインデックスのバージョンごとの元とリンクを直した後の SHA-256 を持つ。
    設定の行は、書き換えるバージョン（`HEAD` にあれば `HEAD` のバージョン、無ければworktreeのファイル）の書き換える前と後の SHA-256 を持つ。"""
    if req.operation == SETTINGS:
        row = issues_untracked.settings_row(root)
        rows = (
            [ListRow(row["path"], row["before"], before=row["before"], after=row["after"], changes=row["changes"])]
            if row is not None
            else []
        )
    else:
        rows = [
            ListRow(
                r["path"],
                r["before"] or r["index_before"],
                target=r["target"],
                changes=r["changes"],
                index_changes=r["index_changes"],
                **_row_versions(r),
            )
            for r in issues_untracked.untracked_rows(root)
        ]
    if req.paths:
        unknown = sorted(set(req.paths) - {r.path for r in rows})
        if unknown:
            raise AskError("invalid", f"承認が必要な行に無いパス: {', '.join(unknown)}")
        rows = [r for r in rows if r.path in set(req.paths)]
    return rows


def _row_versions(row: Mapping[str, Any]) -> dict[str, Optional[str]]:
    return {k: row[k] for k in issues_decide.ROW_VERSIONS}


# --- 一覧の保存 ---------------------------------------------------------------------------------------


def _request_of(listed: Mapping[str, Any]) -> tuple[Any, ...]:
    """再実行の判定に使う、リクエストの中身（作業場所・操作・スプリント・行）。片付けの退避先は識別子から決まるので数えない。"""
    rows = listed["rows"]
    if listed["operation"] == CLEANUP:
        rows = [{k: v for k, v in r.items() if k != "target"} for r in rows]
    return (listed["root"], listed["operation"], listed["machine_id"], json.dumps(rows, sort_keys=True))


def recorded_answers(st: store.Store, machine_id: str) -> list[Answer]:
    """スプリントの `issues_answered`（番号の順）。"""
    with store.transaction(st) as conn:
        return _replies_in(conn, machine_id)


def _replies_in(conn: Any, machine_id: str) -> list[Answer]:
    found = store.read_events_of_kind(conn, [machine_id], ANSWERED)
    return _answers_of(found[machine_id] if machine_id in found else [])


def _answers_of(events: Iterable[Any]) -> list[Answer]:
    """事象のうち `issues_answered` を回答にする（番号の順）。"""
    out = []
    names = [f.name for f in dataclasses.fields(Reply)]
    for ev in events:
        p = ev.draft.payload
        if ev.draft.kind == ANSWERED and p is not None:
            r = Reply(**{name: p.get(name) for name in names})
            out.append(Answer(r.list_id, r.list_sha256, r.value, r.by, r.via, r.answer_id, ev.seq))
    return out


def read_listed(path: Path) -> tuple[dict[str, Any], bytes]:
    data = path.read_bytes()
    try:
        return json.loads(data), data
    except ValueError:
        raise AskError("precondition", f"一覧のファイル {path} を JSON として読めない") from None


def _resendable(main: Path, folder: Path, request: tuple[Any, ...], answered: set[str]) -> Optional[tuple[str, str, list[ListRow]]]:
    """同じリクエストで、まだ回答も退避の記録も無い一覧（識別子, SHA-256, 保存した行）。"""
    for path in sorted(folder.glob("*.json")):
        listed, data = read_listed(path)
        if _request_of(listed) == request and path.stem not in answered and not os.path.lexists(quarantine_dir(main, path.stem)):
            return path.stem, _digest(data), listed_rows(listed)
    return None


def approved_rows(st: store.Store, main: Path, root: Path, operation: str) -> list[list[dict[str, Any]]]:
    """作業場所 `root` の操作 `operation` の一覧のうち、今の承認がある一覧ごとの、承認の後に拒否されていない行（承認の古い順）。

    今の承認は、人の経路を持つ最新の回答が承認で、回答の SHA-256 が一覧のファイルから求め直した値と同じことである
    （`migrate` が書く直前に確かめる。`with_settings` などの指示は書き換えてよい理由にしない）。承認の順は回答の事象の時刻で決める
    （事象の番号はスプリントの中の連番で、スプリントをまたいで比べられない）。完了した移行が使った行（リポジトリの記録の
    `issues_migrated`）と、同じパスを移し終えた時刻より前に承認した行（別の一覧の古い承認）は返さない（移し終えたパスに同じ本文の
    文書を作り直しても、前の承認で移さない。使えるのは、中断した移行の残りと、移し終えた後に承認した行だけ）。行には、書く直前に承認を
    確かめ直すための一覧の識別子（`list_id`）・一覧のファイルの SHA-256（`list_sha256`）・行の番号（`row`）を足す。
    進捗の保存先に無いスプリントの一覧は承認が無いものとして飛ばし、読めない一覧があれば `AskError`。"""
    folder = places.file_path(_LIST_ROW, main).parent
    if not folder.is_dir():
        return []
    mine: list[tuple[str, str, dict[str, Any]]] = []
    for path in sorted(folder.glob("*.json")):
        listed, data = read_listed(path)
        if listed["operation"] == operation and listed["root"] == str(root):
            mine.append((path.stem, _digest(data), listed))
    view = _standing_of(st, {listed["machine_id"] for _, _, listed in mine})
    used = migrated_rows(st, set(view.repos.values())) if mine else {}
    moved_at = _moved_times(mine, used)
    found: list[tuple[tuple[Any, str, int], list[dict[str, Any]]]] = []
    for list_id, sha, listed in mine:
        machine_id = listed["machine_id"]
        if machine_id not in view.repos:
            continue
        approval = issues_decide.latest_approval(view.answers[machine_id], list_id, sha)
        if approval is None:
            continue
        refused = refused_rows(view, listed, approval.seq, main)
        approved_at = view.times[machine_id][approval.seq]
        rows = [
            {**row, "list_id": list_id, "list_sha256": sha, "row": i}
            for i, row in enumerate(listed["rows"])
            if i not in refused and (list_id, i) not in used and not (row["path"] in moved_at and approved_at <= moved_at[row["path"]])
        ]
        found.append(((approved_at, machine_id, approval.seq), rows))
    return [rows for _, rows in sorted(found, key=lambda f: f[0])]


def _standing_of(st: store.Store, machine_ids: Iterable[str]) -> Standing:
    """スプリントごとの回答・事象の時刻とリポジトリの拒否。進捗の保存先に無いスプリントは含めない（`repos` に無い）。"""
    view = Standing({}, {}, {}, {})
    for machine_id in sorted(set(machine_ids)):
        try:
            read_standing(st, [machine_id], view)
        except AskError:  # noqa: S112 ファイル: 進捗の保存先から消えたスプリントの一覧は、承認が無いものとして飛ばす
            continue
    return view


# 承認済みの行（一覧の識別子, 一覧のファイルの SHA-256, 行の番号）
RowRef = tuple[str, str, int]


def migrated_rows(st: store.Store, repos: Iterable[str]) -> dict[tuple[str, int], Any]:
    """リポジトリの記録にある、完了した移行が使った一覧の行（一覧の識別子, 行の番号）→ 移し終えた記録の時刻。"""
    mids = [model.repo_machine_id(r) for r in sorted(set(repos))]
    if not mids:
        return {}
    with store.transaction(st) as conn:
        found = store.read_events_of_kind(conn, mids, MIGRATED_EVENT)
    return {
        (str(e.draft.payload["list"]), int(e.draft.payload["row"])): e.at
        for events in found.values()
        for e in events
        if e.draft.payload is not None
    }


def _moved_times(mine: Sequence[tuple[str, str, Mapping[str, Any]]], used: Mapping[tuple[str, int], Any]) -> dict[str, Any]:
    """パス → そのパスを移し終えた最後の記録の時刻（移し終えた行の一覧から引く）。"""
    out: dict[str, Any] = {}
    for list_id, _, listed in mine:
        for i, row in enumerate(listed["rows"]):
            at = used.get((list_id, i))
            if at is not None and (row["path"] not in out or at > out[row["path"]]):
                out[row["path"]] = at
    return out


def record_migrated(st: store.Store, main: Path, refs: Iterable[RowRef]) -> None:
    """移し終えた行を、一覧のスプリントのリポジトリの記録へ `issues_migrated`（一覧の識別子と行の番号）で追記する。既にあれば足さない。

    パスと作業場所は書かない（一覧の識別子と行の番号から、手元の一覧で引ける）。"""
    wanted = sorted(set(refs))
    machines = {ref: _read_asked(main, ref[0], ref[1])["machine_id"] for ref in wanted}
    if not wanted:
        return

    def write(conn: Any) -> list[int]:
        by_repo: dict[str, list[RowRef]] = {}
        for ref in wanted:
            meta = store.read_machine(conn, machines[ref])
            if meta is not None:
                by_repo.setdefault(str(meta["repo"]), []).append(ref)
        for repo, refs_of in by_repo.items():
            mid = model.repo_machine_id(repo)
            found = store.read_events_of_kind(conn, [mid], MIGRATED_EVENT)
            have = {
                (e.draft.payload["list"], e.draft.payload["row"])
                for e in (found[mid] if mid in found else [])
                if e.draft.payload is not None
            }
            drafts = [
                model.EventDraft(MIGRATED_EVENT, store.ACTOR, None, payload={"list": list_id, "row": row})
                for list_id, _, row in refs_of
                if (list_id, row) not in have
            ]
            if drafts:
                append_to_repo(conn, repo, drafts)
        return []

    store.retrying_transaction(st, write)


@contextlib.contextmanager
def holding(st: store.Store, main: Path, refs: Iterable[RowRef]) -> Iterator[frozenset[RowRef]]:
    """承認済みの行を書く間、その行の拒否の記録と排他し（片付けと同じ区画のロック `RowLocks`）、今も承認があり承認の後に拒否されて
    いない行を返す。ロックを取った後に承認と拒否を読み直す（読んだ後に確定した拒否で、古い承認のまま書かない）。

    一覧のファイルが無い・SHA-256 が合わない・行の番号が一覧に無い行と、スプリントが進捗の保存先に無い行は返さない。"""
    wanted = sorted(set(refs))
    lists: dict[tuple[str, str], Optional[dict[str, Any]]] = {}
    for list_id, sha, _ in wanted:
        if (list_id, sha) not in lists:
            try:
                lists[(list_id, sha)] = _read_asked(main, list_id, sha)
            except AskError:
                lists[(list_id, sha)] = None  # 一覧が無い・質問の後に変わった行は、承認が無いものとして書かない
    usable = [r for r in wanted if (listed := lists[(r[0], r[1])]) is not None and 0 <= r[2] < len(listed["rows"])]
    secret = refusal_secret(main) if usable else b""
    keys = {(list_id, sha): list(row_refusal_keys(listed, secret)) for (list_id, sha), listed in lists.items() if listed is not None}
    with RowLocks(main, [keys[(r[0], r[1])][r[2]] for r in usable]):
        view = _standing_of(st, {lists[(r[0], r[1])]["machine_id"] for r in usable})  # type: ignore[index]
        ok: set[RowRef] = set()
        for (list_id, sha), listed in lists.items():
            if listed is None or listed["machine_id"] not in view.repos:
                continue
            approval = issues_decide.latest_approval(view.answers[listed["machine_id"]], list_id, sha)
            if approval is None:
                continue
            refused = refused_rows(view, listed, approval.seq, main)
            ok |= {r for r in usable if (r[0], r[1]) == (list_id, sha) and r[2] not in refused}
        yield frozenset(ok)


def settings_approved(st: store.Store, main: Path, root: Path, sha256: str) -> bool:
    """作業場所 `root` の設定の書き換え（操作 `settings`）に今の承認があり、承認した「書き換える前」の SHA-256 が `sha256` と同じか。"""
    return settings_approval(st, main, root, sha256) is not None


def settings_approval(st: store.Store, main: Path, root: Path, sha256: str) -> Optional[RowRef]:
    """作業場所 `root` の設定の書き換え（操作 `settings`）の、承認した「書き換える前」の SHA-256 が `sha256` と同じで今の承認がある
    最も新しい行（一覧の識別子, 一覧のファイルの SHA-256, 行の番号）。無ければ None。書く間は `holding` でこの行を確かめ直す。"""
    for rows in reversed(approved_rows(st, main, root, SETTINGS)):
        for row in rows:
            if row["before"] == sha256:
                return (row["list_id"], row["list_sha256"], row["row"])
    return None


def _write_list(main: Path, listed: Mapping[str, Any]) -> str:
    """一覧のファイルを `0600` で書く（一時のファイルに書いてから名前を変える）。保存した後に書き換えない。"""
    data = (json.dumps(listed, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8")
    final = list_path(main, listed["list_id"])
    tmp = final.with_name(f".{listed['list_id']}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.rename(tmp, final)
    return _digest(data)


def propose_list(st: store.Store, root: Path, req: Proposal, *, hub: Callable[[str], GitHub]) -> dict[str, Any]:
    """人に聞く一覧を保存し、識別子（`metrics.list`）と一覧のファイルの SHA-256（`metrics.sha256`）を返す。

    同じリクエストの再実行（作業場所・操作・スプリント・行が同じで、回答も退避の記録も無い一覧がある）には同じ一覧を返す。
    片付けの一覧は、中身を移した先のバージョンを一覧のリポジトリへの 1 回の照会で裏付けてから保存する。"""
    try:
        return _save_list(st, root.resolve(), req, hub)
    except AskError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except ScanError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except places.PlaceError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except durable_locks.StoreStopped as exc:
        return exc.stopped(TOOL)


def _save_list(st: store.Store, root: Path, req: Proposal, hub: Callable[[str], GitHub]) -> dict[str, Any]:
    if req.operation not in OPERATIONS:
        raise AskError("invalid", f"操作 {req.operation} は {', '.join(OPERATIONS)} のどれでもない")
    main = places.main_dir(root)
    machine_id = _target_sprint(req.machine, req.machine_env)
    ident, github_repo = places.repo_ids(root)  # 同じリモートの URL を 1 回だけ読み、識別と GitHub のリポジトリを求める
    with store.transaction(st) as conn:
        sp = _check_sprint(sprint_facts(conn, machine_id), machine_id, root, main, ident)
    if github_repo is None:
        raise AskError("precondition", "作業場所のリモートが GitHub のリポジトリでない")
    repo = github_repo
    rows = _cleanup_rows(root, req, repo) if req.operation == CLEANUP else _migration_rows(root, req)
    if not rows:
        return result.result(TOOL, result.OK, f"{req.operation} で人の承認が必要な行は無い。一覧を保存していない")
    listed: dict[str, Any] = {
        "root": str(root),
        "operation": req.operation,
        "machine_id": machine_id,
        "rows": [dataclasses.asdict(r) for r in rows],
    }
    folder = lists_dir(main)
    with durable_locks.exclusive_lock(folder / LOCK):
        resent = _saved_result(st, main, folder, listed, rows, lambda: _check_versions(rows, hub(repo), repo))
        if resent is not None:
            return resent
        list_id = uuid.uuid4().hex
        listed.update(list_id=list_id, repo=repo, repo_id=sp.repo, purge_trigger=_purge_trigger(req.operation, machine_id, root, main))
        if req.operation == CLEANUP:
            for i, row in enumerate(rows):
                row.target = str(quarantine_dir(main, list_id) / str(i) / PurePosixPath(row.path).name)
            listed["rows"] = [dataclasses.asdict(r) for r in rows]
        sha = _write_list(main, listed)
    return _proposed(list_id, sha, rows, resent=False)


def _saved_result(
    st: store.Store,
    main: Path,
    folder: Path,
    listed: Mapping[str, Any],
    rows: Sequence[ListRow],
    verify: Callable[[], None],
) -> Optional[dict[str, Any]]:
    """同じリクエストの再実行なら、前に保存した一覧の結果。新しく保存するなら None。

    片付けは、再実行でも新しく保存するときでも `verify` で移した先を照らす（読めなければ `github`、変わっていれば `invalid`）。
    照会の間に回答か退避の記録ができた一覧は返さず、新しく保存する側へ回す。"""
    machine_id, cleanup = listed["machine_id"], listed["operation"] == CLEANUP

    def again() -> Optional[tuple[str, str, list[ListRow]]]:
        with store.transaction(st) as conn:
            answered = {a.list_id for a in _replies_in(conn, machine_id)}
        return _resendable(main, folder, _request_of(listed), answered)

    found = again()
    if not cleanup:
        return None if found is None else _proposed(*found, resent=True)
    verify()
    found = again() if found is not None else None
    return None if found is None else _proposed(*found, resent=True)


def _purge_trigger(operation: str, machine_id: str, root: Path, main: Path) -> Optional[dict[str, Any]]:
    """片付けの一覧の、完全に削除する契機のスプリント（その完了か中止で消す）と、一覧の作業場所が worktree か（偽ならメインディレクトリ）。ほかの操作は持たない。"""
    if operation != CLEANUP:
        return None
    return {"machine_id": machine_id, "in_worktree": root != main}


def _proposed(list_id: str, sha: str, rows: Sequence[ListRow], *, resent: bool) -> dict[str, Any]:
    items = [{k: v for k, v in dataclasses.asdict(r).items() if v is not None and k not in _UNSHOWN} for r in rows]
    how = "前に保存した一覧を返した（同じリクエストの再実行）" if resent else "一覧を保存した"
    return result.result(TOOL, result.OK, f"{how}: {len(items)} 行（{list_id}）", items=items, metrics={"list": list_id, "sha256": sha})


# --- 回答 ---------------------------------------------------------------------------------------------


def refusal_secret(main: Path) -> bytes:
    """拒否のキーの秘密の値（メインディレクトリの `.ndf/var/issues-refusal.key`、`0600`）。無ければ乱数で作る。進捗の保存先に置かない。

    作るときは 32 バイトを書き終えてから名前を付ける（作りかけの空のファイルを読ませない）。読むときはリンクをたどらず、
    32 バイトでなければ `precondition` で止める。"""
    path = places.prepare_file(_SECRET_ROW, main)
    try:
        if not os.path.lexists(path):
            places.publish_new(path, secrets.token_bytes(_SECRET_BYTES))
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            data = os.read(fd, _SECRET_BYTES + 1)
        finally:
            os.close(fd)
    except OSError as exc:
        raise AskError("precondition", f"拒否のキーの秘密の値 {path} を読めない: {exc}") from None
    if len(data) != _SECRET_BYTES:
        raise AskError("precondition", f"拒否のキーの秘密の値 {path} が {_SECRET_BYTES} バイトでない")
    return data


def refusal_keys(st: store.Store, repo_id: str) -> set[str]:
    """リポジトリごとの記録にある拒否のキー。スプリントをまたいで読む。"""
    mid = model.repo_machine_id(repo_id)
    with store.transaction(st) as conn:
        found = store.read_events_of_kind(conn, [mid], REFUSED_EVENT)
    return {e.draft.payload["key"] for e in (found[mid] if mid in found else []) if e.draft.payload is not None}


def _stripe(key: str) -> int:
    return int(key[:8], 16) % _STRIPES


class RowLocks:
    """行の拒否のキーから決めた区画のロック（`answer-<区画>.lock`）。入るときに区画の番号の順にすべて取り、抜けるときに放す。
    番号の順に取るので、同時に取る処理どうしは待ち合っても止まらない。"""

    def __init__(self, main: Path, keys: Iterable[str]) -> None:
        self._folder = lists_dir(main)
        self._wanted = sorted({_stripe(k) for k in keys})
        self._held: dict[int, contextlib.ExitStack] = {}

    def __enter__(self) -> RowLocks:
        try:
            for stripe in self._wanted:
                stack = contextlib.ExitStack()
                stack.enter_context(durable_locks.exclusive_lock(self._folder / f"answer-{stripe:02d}.lock"))
                self._held[stripe] = stack
        except BaseException:
            self.release_all()
            raise
        return self

    def release_all(self) -> None:
        for stripe in list(self._held):
            self._held.pop(stripe).close()

    def __exit__(self, *_exc: object) -> None:
        self.release_all()


@dataclasses.dataclass
class Standing:
    """スプリントごとの回答と事象の時刻、リポジトリごとの拒否（時刻とキー）。`seqs` はステートマシンごとに読み終えた事象の番号で、
    次の `read_standing` に渡すと、それより後の事象だけを読み足す。"""

    answers: dict[str, list[Answer]]
    times: dict[str, dict[int, Any]]
    repos: dict[str, str]
    refusals: dict[str, list[tuple[Any, str]]]
    secret: Optional[bytes] = None
    seqs: dict[str, int] = dataclasses.field(default_factory=dict)


def read_standing(st: store.Store, machine_ids: Iterable[str], base: Optional[Standing] = None) -> Standing:
    """スプリントの回答・事象の時刻と、そのリポジトリの拒否を、1 つのトランザクションで読む。

    `base`（前に読んだもの）を渡すと、それを更新して返す。読み終えたスプリントとリポジトリは、`base` の後に足された事象だけを
    読む（ロックを取り直すたびに全履歴を読み直さない）。"""
    out = base if base is not None else Standing({}, {}, {}, {})
    with store.transaction(st) as conn:
        for machine_id in sorted(set(machine_ids)):
            _read_sprint(conn, out, machine_id)
            _read_refusals(conn, out, out.repos[machine_id])
    return out


def _last_read_seq(out: Standing, machine_id: str) -> int:
    """`out` が読み終えたステートマシンの事象の番号（まだ読んでいなければ 0）。"""
    return out.seqs[machine_id] if machine_id in out.seqs else 0


def _read_sprint(conn: Any, out: Standing, machine_id: str) -> None:
    """スプリントの事象を、読み終えた番号の後から読み足し、回答と時刻を足す。"""
    if machine_id not in out.repos:
        meta = store.read_machine(conn, machine_id)
        if meta is None or meta["level"] != "sprint":
            raise AskError("precondition", f"一覧のスプリント {machine_id} が進捗の保存先に無い")
        out.repos[machine_id] = str(meta["repo"])
    events = store.read_events(conn, machine_id, after=_last_read_seq(out, machine_id))
    out.answers.setdefault(machine_id, []).extend(_answers_of(events))
    out.times.setdefault(machine_id, {}).update({e.seq: e.at for e in events})
    if events:
        out.seqs[machine_id] = events[-1].seq


def _read_refusals(conn: Any, out: Standing, repo: str) -> None:
    """リポジトリの拒否を、読み終えた番号より後の分だけ 1 回の問い合わせで読み足す（初めは全部）。

    読み終えた番号は、実際に取り出した拒否の最後の番号にする（別の問い合わせで最大の番号を引くと、その間に確定した拒否を
    読まずに番号だけ進めうる）。種類も条件に入れるので、拒否でない事象は読まない。"""
    mid = model.repo_machine_id(repo)
    found = store.read_events_of_kind(conn, [mid], REFUSED_EVENT, after=_last_read_seq(out, mid))
    fetched = found[mid] if mid in found else []
    if fetched:
        out.seqs[mid] = fetched[-1].seq
    out.refusals.setdefault(repo, []).extend((e.at, e.draft.payload["key"]) for e in fetched if e.draft.payload is not None)


def refused_rows(view: Standing, listed: Mapping[str, Any], approval_seq: int, main: Path) -> set[int]:
    """`view` で、承認（事象の番号 `approval_seq`）より後に同じ組（リポジトリ・作業場所・操作・パス・SHA-256）を拒否された行の番号。"""
    machine_id = listed["machine_id"]
    approved_at = view.times[machine_id][approval_seq]
    later = {key for at, key in view.refusals[view.repos[machine_id]] if at > approved_at}
    if not later:
        return set()
    if view.secret is None:
        view.secret = refusal_secret(main)
    return {i for i, key in enumerate(row_refusal_keys(listed, view.secret)) if key in later}


def refused_after(st: store.Store, listed: Mapping[str, Any], approval_seq: int, main: Path) -> set[int]:
    """承認（事象の番号 `approval_seq`）より後に、同じ組（リポジトリ・作業場所・操作・パス・SHA-256）を拒否された行の番号。"""
    return refused_rows(read_standing(st, [listed["machine_id"]]), listed, approval_seq, main)


def check_route(via: Optional[str], answer_id: Optional[str]) -> None:
    if via not in issues_decide.VIAS:
        raise AskError(
            "precondition", f"回答の経路（--via）が {', '.join(issues_decide.VIAS)} のどれでもない。経路の無い回答は承認に数えない"
        )
    if via == issues_decide.LANE and not answer_id:
        raise AskError("precondition", "--via lane には質問のリクエストの ID（--answer-id）が必要")


def answer(st: store.Store, reply: Reply, *, machine_env: Optional[str], main_dir: Path) -> dict[str, Any]:
    """一覧への人の回答を、一覧のスプリントへ `issues_answered` で、拒否なら行ごとのキーを `issues_refused` で、1 つのトランザクションで書く。

    同じ回答・同じ経路の再送は、前の事象の番号を返して何も書かない。ファイルには触れない。

    拒否は、その一覧の行の拒否のキーから決めた区画のロック（`RowLocks`）の中で書く。`cleanup --list` と `--purge` は、GitHub の
    照会を終えた後、移す・消す行の区画だけを持って承認と拒否を読み直し、ファイルを動かす。拒否は同じ区画の行の処理だけを待ち、
    照会やほかの行の処理を待たない。承認は、退避・削除の判断を広げないのでロックを取らない（取り消しは拒否として書く）。"""
    try:
        with _reply_locks(reply, main_dir):
            return _write_reply(st, reply, machine_env, main_dir)
    except AskError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except model.Refused as exc:
        return result.stopped(TOOL, "precondition", f"回答を書けない: {exc.reason}")
    except places.PlaceError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except durable_locks.StoreStopped as exc:
        return exc.stopped(TOOL)


def _reply_locks(reply: Reply, main: Path) -> contextlib.AbstractContextManager[Any]:
    """拒否なら、その一覧の行の区画のロック。承認はロックを取らない。"""
    if reply.value != issues_decide.REFUSED:
        return contextlib.nullcontext()
    listed = _read_asked(main, reply.list_id, reply.list_sha256)
    return RowLocks(main, row_refusal_keys(listed, refusal_secret(main)))


def _read_asked(main: Path, list_id: str, list_sha256: str) -> dict[str, Any]:
    """質問した一覧。ファイルから求めた SHA-256 が質問に添えた値と合わなければ `precondition`。"""
    path = list_path(main, list_id)
    if not path.is_file():
        raise AskError("precondition", f"一覧 {list_id} が無い")
    listed, data = read_listed(path)
    if _digest(data) != list_sha256:
        raise AskError("precondition", f"一覧 {list_id} のファイルが、質問に添えた SHA-256 と合わない（質問の後に変わった）。聞き直す")
    return listed


def _write_reply(st: store.Store, reply: Reply, machine_env: Optional[str], main: Path) -> dict[str, Any]:
    if reply.value not in (issues_decide.APPROVED, issues_decide.REFUSED):
        raise AskError("invalid", f"回答 {reply.value} は {issues_decide.APPROVED} か {issues_decide.REFUSED} でない")
    check_route(reply.via, reply.answer_id)
    listed = _read_asked(main, reply.list_id, reply.list_sha256)
    machine_id = listed["machine_id"]
    if machine_env and machine_env != machine_id:
        raise AskError("precondition", f"NDF_MACHINE_ID {machine_env} が一覧のスプリント {machine_id} と違う")
    refusing = reply.value == issues_decide.REFUSED
    secret = refusal_secret(main) if refusing else b""
    checkout = places.read_checkout_id(main)
    new = Answer(reply.list_id, reply.list_sha256, reply.value, reply.by, reply.via, reply.answer_id, 0)
    resent = False

    def write(conn: Any) -> list[int]:
        # 番号がぶつかれば（完了・中止や別の回答と重なった）、スプリントの状態と再送の判定から読み直す
        nonlocal resent
        sp = sprint_facts(conn, machine_id)
        if sp is None or ended(sp):
            raise AskError("precondition", f"一覧のスプリント {machine_id} が無いか終わっていて、回答を書けない")
        # 一覧のファイルは手元のものなので、スプリントがこのチェックアウトのものであることを進捗の記録で確かめる
        _check_checkout(sp, checkout)
        prev = issues_decide.resent(_replies_in(conn, machine_id), new)
        if prev is not None:
            resent = True
            return [prev.seq]
        rev, _ = store.read_definition(conn, machine_id)
        payload = {**dataclasses.asdict(reply), "operation": listed["operation"]}
        draft = model.EventDraft(ANSWERED, store.ACTOR, None, payload=payload, rev=rev)
        seqs = store.append_events(conn, machine_id, [draft], sp.last_seq)
        if refusing:
            _append_refusals(conn, sp.repo, listed, secret)
        return seqs

    seqs = store.retrying_transaction(st, write)
    return _reply_result(reply, seqs, resent=resent)


def append_to_repo(conn: Any, repo_id: str, drafts: list[model.EventDraft]) -> None:
    """リポジトリの記録（階層 `repo`。無ければ作る）へ事象を追記する。"""
    mid = model.repo_machine_id(repo_id)
    if store.read_machine(conn, mid) is None:
        try:
            store.create_machine(conn, (model.REPO_LEVEL, repo_id, model.REPO_ISSUES), None, None, [])
        except model.Refused as exc:
            if exc.current_id != mid:
                raise
            # 別の処理が先に同じ記録を作った。トランザクションごと読み直し、作られた記録へ追記する
            raise store.Conflict(f"リポジトリの記録 {mid} を同時に作った") from None
    store.append_latest(conn, mid, drafts)


def record_restore_order(st: store.Store, repo_id: str, order: Mapping[str, Any]) -> None:
    """元のパスへ戻す人の指示（一覧・行・回答者・経路）を、リポジトリの記録へ追記する。同じ指示が既にあれば足さない。

    パスと作業場所は書かない（一覧の識別子と行の番号から、手元の一覧で引ける）。"""

    def write(conn: Any) -> list[int]:
        mid = model.repo_machine_id(repo_id)
        found = store.read_events_of_kind(conn, [mid], RESTORE_EVENT)
        if any(e.draft.payload == dict(order) for e in (found[mid] if mid in found else [])):
            return []
        append_to_repo(conn, repo_id, [model.EventDraft(RESTORE_EVENT, store.ACTOR, None, payload=dict(order))])
        return []

    store.retrying_transaction(st, write)


def _append_refusals(conn: Any, repo_id: str, listed: Mapping[str, Any], secret: bytes) -> None:
    """拒否の行ごとのキーを、スプリントのリポジトリ（`repo_id`。一覧のファイルの値は使わない）の記録へ追記する。
    組そのもの（パス・作業場所）は書かない。"""
    drafts = [model.EventDraft(REFUSED_EVENT, store.ACTOR, None, payload={"key": k}) for k in row_refusal_keys(listed, secret)]
    append_to_repo(conn, repo_id, drafts)


def row_refusal_keys(listed: Mapping[str, Any], secret: bytes) -> Iterable[str]:
    for row in listed["rows"]:
        yield issues_decide.refusal_key(secret, listed["repo"], listed["root"], listed["operation"], row["path"], str(row["sha256"]))


def _reply_result(reply: Reply, seqs: Sequence[int], *, resent: bool) -> dict[str, Any]:
    how = "同じ回答の再送なので何も書いていない" if resent else f"回答（{reply.value}）を記録した"
    metrics = {"list": reply.list_id, "sha256": reply.list_sha256, "seqs": list(seqs)}
    return result.result(TOOL, result.OK, f"一覧 {reply.list_id} への{how}", metrics=metrics)
