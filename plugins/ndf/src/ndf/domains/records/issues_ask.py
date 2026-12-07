"""人に聞く一覧の `ndf records issues propose` と、人の回答の `answer`（#5300 の決定 5。詳細設計の issues_cmd）。

`propose` は質問の前に一覧を保存し、識別子と一覧のファイルの SHA-256 を返す。`answer` はその一覧への人の回答を、一覧のスプリントの
工程の記録へ追記する（拒否なら、行ごとの拒否のキーをリポジトリごとの記録へ同じトランザクションで追記する）。どちらもファイルを
動かさない。退避と完全な削除（`cleanup`）と移行（`migrate`）は、ここで記録した承認を読む。

片付けの行は、AI が確かめた中身を移した先（確定仕様のパスか、このリポジトリの Issue・PR の URL）と、確かめたときに読んだその
バージョンを持つ。`progress.command` は読まない（`progress.command` が完了・中止の後にこのパッケージを呼ぶので、読むと依存の輪になる）。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import secrets
import stat
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from ndf.adapters import github_pulls
from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import internal, limits, result
from ndf.core import durable_locks, places
from ndf.domains.records import glossary, issues_decide
from ndf.domains.records.issues_decide import Answer
from ndf.domains.records.issues_scan import TOOL, ScanError, scan
from ndf.progress import model, stages, store

OPERATIONS = ("migrate", "settings", "cleanup")
CLEANUP, SETTINGS = "cleanup", "settings"
ANSWERED, REFUSED_EVENT = "issues_answered", "issues_refused"
# 一覧のファイル（表 ndf-files の行。パスの <id> は一覧の識別子）と、その親の中のロックのファイル。ロックは消さない
_LIST_ROW, _LIST_ID_PART, _LOCK = "issues-list", "<id>", "lock"
# 拒否のキーの秘密の値（表 ndf-files の行）とその長さ（バイト）
_SECRET_ROW, _SECRET_BYTES = "issues-refusal-key", 32
# 退避の記録の保存先（`cleanup` が一覧ごとに作る。再実行の判定でだけ有無を見る）
_QUARANTINE = "issues-cleanup"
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
# 1 回の照会に入れる選択の上限（contracts/limits/。アダプターの `GitHub.aliased` と同じ値）
_BATCH = "github.graphql-batch"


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


def _declared_list(main: Path, list_id: str) -> Path:
    """表 ndf-files の行 issues-list のパスの `<id>` を、一覧の識別子で埋めたもの。"""
    _var(main)
    return Path(str(places.file_path(_LIST_ROW, main)).replace(_LIST_ID_PART, list_id))


def _lists_dir(main: Path) -> Path:
    folder = places.file_path(_LIST_ROW, main).parent
    _var(main)
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder


def _list_path(main: Path, list_id: str) -> Path:
    if not _LIST_ID.fullmatch(list_id):
        raise AskError("invalid", f"一覧の識別子の形が違う: {list_id!r}")
    return _declared_list(main, list_id)


def _sprint_facts(conn: Any, machine_id: str) -> Optional[SprintFacts]:
    """スプリントのリポジトリ・状態・文脈。スプリント（階層 `sprint`）でなければ None。"""
    meta = store.read_machine(conn, machine_id)
    if meta is None or meta["level"] != "sprint":
        return None
    rev, saved = store.read_definition(conn, machine_id)
    raw = internal.read_record(internal.STAGE_SNAPSHOT, saved)
    events = store.read_events(conn, machine_id)
    context = stages.compose_context(raw["context"], stages.recorded_outputs(events, rev))
    return SprintFacts(machine_id, meta["repo"], model.table_state("sprint", events), context, events[-1].seq if events else 0)


def _ended(sp: SprintFacts) -> bool:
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
    if _ended(sp):
        raise AskError("precondition", f"スプリント {machine_id} は{model.label(sp.state)}で、回答を書けない")
    if sp.repo != ident:
        raise AskError("precondition", f"スプリント {machine_id} はこのリポジトリのものでない")
    _check_checkout(sp, places.read_checkout_id(root))
    if root != main and sp.context.get("worktree") != str(root):
        raise AskError("precondition", f"{root} はスプリント {machine_id} の作業場所でない")
    return sp


# --- 一覧の行 -----------------------------------------------------------------------------------------


def _file_sha(root: Path, rel: str) -> Optional[str]:
    """作業場所の中の通常のファイルの SHA-256。無い・途中か末尾がリンク・通常のファイルでなければ None。

    作業場所を起点に 1 つずつリンクをたどらずに開くので、親のディレクトリのリンクを介した作業場所の外のファイルを読まない。"""
    parts = PurePosixPath(rel).parts
    fd: Optional[int] = None
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        for name in parts[:-1]:
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = inner
        leaf = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except OSError:  # noqa: NDF401 利用者の入力: 無い・リンク・ディレクトリでないパスは、呼び手が invalid で断る
        return None
    finally:
        if fd is not None:
            os.close(fd)
    with os.fdopen(leaf, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        return _digest(f.read())


def _relative_inside(rel: str) -> bool:
    """作業場所の中を指す、正規化した形（`./`・連続する `/`・末尾の `/` が無い）の相対パスか。"""
    p = PurePosixPath(rel)
    return bool(p.parts) and p.as_posix() == rel and not p.is_absolute() and ".." not in p.parts and "\\" not in rel


def _destination_kind(dest: str, repo: str) -> tuple[str, Any]:
    """中身を移した先を（種類, 値）にする。Issue・PR は一覧のリポジトリの中のものに限る。確定仕様はリポジトリの根からのパス。"""
    m = _GITHUB_URL.fullmatch(dest)
    if m:
        if f"{m.group(1)}/{m.group(2)}".casefold() != repo.casefold():
            raise AskError("invalid", f"中身を移した先 {dest} が一覧のリポジトリ {repo} の外にある")
        return "url", (int(m.group(4)), _URL_TYPES[m.group(3)])
    if "://" in dest or not _relative_inside(dest):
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
        if not _relative_inside(rel):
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


def _version_selections(firsts: Mapping[str, ListRow], repo: str) -> dict[str, str]:
    """中身を移した先のバージョンを 1 回で読む選択（移した先とバージョンの組に 1 つのエイリアス）。確定仕様は渡されたコミットでの
    blob・既定のブランチの最新のコミットでの blob・履歴、Issue・PR は種類と本文。"""
    out: dict[str, str] = {}
    for name, row in firsts.items():
        kind, value = _destination_kind(str(row.destination), repo)
        if kind == "spec":
            commit = _known(row.destination_version)["commit"]
            out[name] = _SPEC.format(path=json.dumps(value), commit=json.dumps(commit), expr=json.dumps(commit + ":" + value))
        else:
            out[name] = _BODY.format(value[0])
    return out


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


def _verdict(row: ListRow, node: Any, repo: str, *, whole: bool) -> Optional[bool]:
    """行の、渡された移した先のバージョンが今のものと同じなら True、違えば False、決められなければ None。

    確定仕様は、渡したコミットが既定のブランチの履歴にあり、そこでの blob と最新のコミットでの blob が渡した blob と同じこと
    （最新のコミットが進んでいても、そのパスの中身が同じなら受け付ける）。Issue・PR は、URL の種類（`issues`・`pull`）が GitHub の
    応答の種類と同じで、今の本文の SHA-256 が渡した値と同じこと。`whole` が偽（誤りと一緒に返った部分的な値）なら、無い値は
    読めなかったとみなし、ある値だけで違いを決める（例: 履歴の比較が読めなくても、最新のコミットの blob が違えば False）。"""
    kind, value = _destination_kind(str(row.destination), repo)
    version = _known(row.destination_version)
    if kind == "spec":
        blob = version["blob"]
        got = [
            (_dig(node, "at", "object", "oid"), lambda v: v == blob),
            (_dig(node, "target", "file", "oid"), lambda v: v == blob),
            (_dig(node, "compare", "status"), lambda v: v in _IN_HISTORY),
        ]
    else:
        digest = version["body_sha256"]
        got = [
            (_dig(node, "kind"), lambda v: v == value[1]),
            (_dig(node, "body"), lambda v: isinstance(v, str) and _digest(v.encode("utf-8")) == digest),
        ]
    if any(v is not None and not same(v) for v, same in got):
        return False
    if all(v is not None for v, _ in got):
        return True
    return False if whole else None


def _partial(exc: GitHubError, batch: Sequence[str]) -> tuple[dict[str, Any], set[str]]:
    """失敗した 1 回の照会（名前の並び `batch`）で GitHub が返した値（名前 → 値）と、誤りで読めなかった名前。

    アダプターは 1 回の照会の i 番目の選択を別名 `github_pulls.alias(i)` で送る。誤りの `path` が別名を指せばその名前を、
    指さない誤りがあれば値の無い名前をすべて、読めなかったとする（`GitHub.aliased_partial` と同じ数え方）。"""
    repo = github_pulls.partial_repository(exc)
    if not repo:
        return dict.fromkeys(batch), set(batch)
    aliases = {github_pulls.alias(i): name for i, name in enumerate(batch)}
    named = github_pulls.named_aliases(exc)
    loose = bool(exc.paths) and not github_pulls.points_only_at(exc, aliases)
    got = {name: repo.get(a) for a, name in aliases.items()}
    return got, {name for a, name in aliases.items() if a in named or (loose and repo.get(a) is None)}


def _check_versions(rows: Sequence[ListRow], hub: GitHub, repo: str, *, resending: bool) -> Optional[str]:
    """一覧のリポジトリへの照会（`github.graphql-batch` 件ごとに 1 回）で、中身を移した先のバージョンを裏付ける。

    照会ごとに、読めた値で決まる違いを先に見て、違う行が 1 つでもあればその時点で `invalid`（残りは照会しない）。誤りで値の
    欠けた行は、欠けていない値で違いが決まらなければ未確認にする。新しく保存する一覧（`resending` が偽）は未確認の行が
    1 つでもあれば保存できないので、その照会の値を見た後で残りを照会しない。再実行は、残りの照会で違いが見つかりうるので
    続ける（残りも読めない失敗 `blocks_rest` なら続けない）。未確認の行があれば、そのパスと理由の文を返す。"""
    names, firsts = _alias_plan(rows)
    selections = _version_selections(firsts, repo)
    keys = list(selections)
    size = int(limits.value(_BATCH, "count"))
    unknown: set[str] = set()
    errors: list[str] = []
    for start in range(0, len(keys), size):
        batch = keys[start : start + size]
        try:
            got, missed = hub.aliased({k: selections[k] for k in batch}), set()
        except GitHubError as exc:
            (got, missed), stop = _partial(exc, batch), exc.blocks_rest or not resending
            errors.append(str(exc))
        else:
            stop = False
        verdicts = {n: _verdict(firsts[n], got.get(n), repo, whole=n not in missed) for n in batch}
        stale = [rows[i].path for i in range(len(rows)) if verdicts.get(names[i]) is False]
        if stale:
            raise AskError("invalid", f"中身を移した先が、確かめた後に変わった。確かめ直す: {', '.join(stale)}")
        unknown |= {n for n, v in verdicts.items() if v is None}
        if stop:
            unknown |= set(keys[start + size :])
            break
    if not unknown:
        return None
    paths = ", ".join(rows[i].path for i in range(len(rows)) if names[i] in unknown)
    return f"中身を移した先のバージョンを GitHub から読めない（{paths}）: {'; '.join(errors)}"


def _migration_rows(root: Path, req: Proposal) -> list[ListRow]:
    """移行と設定の一覧の行。`paths` を省くと、その操作で承認が必要な行をすべて載せる。"""
    found = scan(root)
    if req.operation == SETTINGS:
        globs = [r for r in issues_decide.legacy_items((), (), None, found.globs) if "reason" in r]
        settings = glossary.settings_file(root).relative_to(root).as_posix()
        sha = _file_sha(root, settings)
        rows = [ListRow(settings, sha)] if globs and sha is not None else []
    else:
        plan = issues_decide.migration_plan(
            found.files, in_main=False, unmovable={}, occupied=found.occupied, links=found.links, irregular=found.irregular
        )
        rows = [ListRow(r["path"], _file_sha(root, r["path"]), target=r["target"]) for r in plan.awaiting]
    if req.paths:
        unknown = sorted(set(req.paths) - {r.path for r in rows})
        if unknown:
            raise AskError("invalid", f"承認が必要な行に無いパス: {', '.join(unknown)}")
        rows = [r for r in rows if r.path in set(req.paths)]
    return rows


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
    events = found[machine_id] if machine_id in found else []
    out = []
    names = [f.name for f in dataclasses.fields(Reply)]
    for ev in events:
        p = ev.draft.payload
        if p is not None:
            r = Reply(**{name: p.get(name) for name in names})
            out.append(Answer(r.list_id, r.list_sha256, r.value, r.by, r.via, r.answer_id, ev.seq))
    return out


def _read_listed(path: Path) -> tuple[dict[str, Any], bytes]:
    data = path.read_bytes()
    try:
        return json.loads(data), data
    except ValueError:
        raise AskError("precondition", f"一覧のファイル {path} を JSON として読めない") from None


def _resendable(main: Path, folder: Path, request: tuple[Any, ...], answered: set[str]) -> Optional[tuple[str, str, list[ListRow]]]:
    """同じリクエストで、まだ回答も退避の記録も無い一覧（識別子, SHA-256, 保存した行）。"""
    quarantine = _var(main) / _QUARANTINE
    for path in sorted(folder.glob("*.json")):
        listed, data = _read_listed(path)
        if _request_of(listed) == request and path.stem not in answered and not os.path.lexists(quarantine / path.stem):
            return path.stem, _digest(data), [ListRow(**row) for row in listed["rows"]]
    return None


def _write_list(main: Path, listed: Mapping[str, Any]) -> str:
    """一覧のファイルを `0600` で書く（一時のファイルに書いてから名前を変える）。保存した後に書き換えない。"""
    data = (json.dumps(listed, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode("utf-8")
    final = _list_path(main, listed["list_id"])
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
        sp = _check_sprint(_sprint_facts(conn, machine_id), machine_id, root, main, ident)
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
    folder = _lists_dir(main)
    with durable_locks.exclusive_lock(folder / _LOCK):
        resent = _saved_result(st, main, folder, listed, rows, lambda resending: _verify_destinations(rows, hub, repo, resending=resending))
        if resent is not None:
            return resent
        list_id = uuid.uuid4().hex
        listed.update(list_id=list_id, repo=repo, repo_id=sp.repo, purge_trigger=_purge_trigger(req.operation, machine_id, root, main))
        if req.operation == CLEANUP:
            for i, row in enumerate(rows):
                row.target = str(_var(main) / _QUARANTINE / list_id / str(i) / PurePosixPath(row.path).name)
            listed["rows"] = [dataclasses.asdict(r) for r in rows]
        sha = _write_list(main, listed)
    return _proposed(list_id, sha, rows, resent=False)


def _saved_result(
    st: store.Store,
    main: Path,
    folder: Path,
    listed: Mapping[str, Any],
    rows: Sequence[ListRow],
    verify: Callable[[bool], Optional[str]],
) -> Optional[dict[str, Any]]:
    """同じリクエストの再実行なら、前に保存した一覧の結果。新しく保存するなら None。

    片付けは `verify`（引数は再実行か）で移した先を照らしてから返す。照会の間に回答か退避の記録ができた一覧は返さず、
    新しく保存する側へ回す（そのとき GitHub を読めなかった行があれば `github` で止める）。"""
    machine_id, cleanup = listed["machine_id"], listed["operation"] == CLEANUP

    def again() -> Optional[tuple[str, str, list[ListRow]]]:
        with store.transaction(st) as conn:
            answered = {a.list_id for a in _replies_in(conn, machine_id)}
        return _resendable(main, folder, _request_of(listed), answered)

    found = again()
    if not cleanup:
        return None if found is None else _proposed(*found, resent=True)
    unread = verify(found is not None)
    found = again() if found is not None else None
    if found is not None:
        return _proposed(*found, resent=True, unread=unread)
    if unread is not None:
        raise AskError("github", unread)
    return None


def _verify_destinations(rows: Sequence[ListRow], hub: Callable[[str], GitHub], repo: str, *, resending: bool) -> Optional[str]:
    """片付けの行の、移した先のバージョンを今のものと照らす。変わったと確かめられたら `invalid`（同じリクエストの再実行でも前の一覧を返さない）。

    同じリクエストの再実行（`resending`）で GitHub を読めなかったときだけは止めず、読めなかった理由を返す。前の一覧は保存の時点で照らし済みで、
    完全な削除の前にも移した先を確かめ直すので、一時的な障害で保存済みの識別子と SHA-256 を受け取れなくなるのを避ける。"""
    unread = _check_versions(rows, hub(repo), repo, resending=resending)
    if unread is not None and not resending:
        raise AskError("github", unread)
    return unread


def _purge_trigger(operation: str, machine_id: str, root: Path, main: Path) -> Optional[dict[str, Any]]:
    """片付けの一覧の、完全に削除する契機のスプリント（その完了か中止で消す）と、一覧の作業場所が worktree か（偽ならメインディレクトリ）。ほかの操作は持たない。"""
    if operation != CLEANUP:
        return None
    return {"machine_id": machine_id, "in_worktree": root != main}


def _proposed(list_id: str, sha: str, rows: Sequence[ListRow], *, resent: bool, unread: Optional[str] = None) -> dict[str, Any]:
    """`unread` は、同じリクエストの再実行で移した先を GitHub から読めなかった理由（警告に載せる）。"""
    items = [{k: v for k, v in dataclasses.asdict(r).items() if v is not None and k not in _UNSHOWN} for r in rows]
    how = "前に保存した一覧を返した（同じリクエストの再実行）" if resent else "一覧を保存した"
    warnings = [f"移した先が保存の後に変わっていないかを確かめられなかった（完全な削除の前に確かめ直す）: {unread}"] if unread else []
    metrics = {"list": list_id, "sha256": sha}
    return result.result(TOOL, result.OK, f"{how}: {len(items)} 行（{list_id}）", items=items, metrics=metrics, warnings=warnings)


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


def _check_route(via: Optional[str], answer_id: Optional[str]) -> None:
    if via not in issues_decide.VIAS:
        raise AskError(
            "precondition", f"回答の経路（--via）が {', '.join(issues_decide.VIAS)} のどれでもない。経路の無い回答は承認に数えない"
        )
    if via == issues_decide.LANE and not answer_id:
        raise AskError("precondition", "--via lane には質問のリクエストの ID（--answer-id）が必要")


def answer(st: store.Store, reply: Reply, *, machine_env: Optional[str], main_dir: Path) -> dict[str, Any]:
    """一覧への人の回答を、一覧のスプリントへ `issues_answered` で、拒否なら行ごとのキーを `issues_refused` で、1 つのトランザクションで書く。

    同じ回答・同じ経路の再送は、前の事象の番号を返して何も書かない。ファイルには触れない。"""
    try:
        return _write_reply(st, reply, machine_env, main_dir)
    except AskError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except model.Refused as exc:
        return result.stopped(TOOL, "precondition", f"回答を書けない: {exc.reason}")
    except places.PlaceError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except durable_locks.StoreStopped as exc:
        return exc.stopped(TOOL)


def _read_asked(main: Path, list_id: str, list_sha256: str) -> dict[str, Any]:
    """質問した一覧。ファイルから求めた SHA-256 が質問に添えた値と合わなければ `precondition`。"""
    path = _list_path(main, list_id)
    if not path.is_file():
        raise AskError("precondition", f"一覧 {list_id} が無い")
    listed, data = _read_listed(path)
    if _digest(data) != list_sha256:
        raise AskError("precondition", f"一覧 {list_id} のファイルが、質問に添えた SHA-256 と合わない（質問の後に変わった）。聞き直す")
    return listed


def _write_reply(st: store.Store, reply: Reply, machine_env: Optional[str], main: Path) -> dict[str, Any]:
    if reply.value not in (issues_decide.APPROVED, issues_decide.REFUSED):
        raise AskError("invalid", f"回答 {reply.value} は {issues_decide.APPROVED} か {issues_decide.REFUSED} でない")
    _check_route(reply.via, reply.answer_id)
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
        sp = _sprint_facts(conn, machine_id)
        if sp is None or _ended(sp):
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


def _append_refusals(conn: Any, repo_id: str, listed: Mapping[str, Any], secret: bytes) -> None:
    """拒否の行ごとのキーを、スプリントのリポジトリ（`repo_id`。一覧のファイルの値は使わない）の記録（無ければ作る）へ追記する。
    組そのもの（パス・作業場所）は書かない。"""
    mid = model.repo_machine_id(repo_id)
    if store.read_machine(conn, mid) is None:
        try:
            store.create_machine(conn, (model.REPO_LEVEL, repo_id, model.REPO_ISSUES), None, None, [])
        except model.Refused as exc:
            if exc.current_id != mid:
                raise
            # 別のスプリントの拒否が先に同じ記録を作った。トランザクションごと読み直し、作られた記録へ追記する
            raise store.Conflict(f"リポジトリの記録 {mid} を同時に作った") from None
    drafts = [model.EventDraft(REFUSED_EVENT, store.ACTOR, None, payload={"key": k}) for k in _row_refusal_keys(listed, secret)]
    store.append_latest(conn, mid, drafts)


def _row_refusal_keys(listed: Mapping[str, Any], secret: bytes) -> Iterable[str]:
    for row in listed["rows"]:
        yield issues_decide.refusal_key(secret, listed["repo"], listed["root"], listed["operation"], row["path"], str(row["sha256"]))


def _reply_result(reply: Reply, seqs: Sequence[int], *, resent: bool) -> dict[str, Any]:
    how = "同じ回答の再送なので何も書いていない" if resent else f"回答（{reply.value}）を記録した"
    metrics = {"list": reply.list_id, "sha256": reply.list_sha256, "seqs": list(seqs)}
    return result.result(TOOL, result.OK, f"一覧 {reply.list_id} への{how}", metrics=metrics)
