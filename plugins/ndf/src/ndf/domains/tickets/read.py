"""Redmine のチケットの読み取りとコピー（#5418）。

キーを持つかどうかで Redmine かコピーかを選ぶ唯一の場所（`client_of`）。キーを持たないプロセスは Redmine へ接続せず、コピーだけを読む
（不変条件 I1）。キーの送り先は環境変数 `REDMINE_URL` で、設定の `url` と違うか、プロジェクトの設定が接続を変える変数を定義していれば、
送らずに止まる（決定 5）。

コピーは `tickets/<所有者>/<リポジトリ>/copies/<接続先>/<番号>.json`。一時ファイルからの置き換えで書くので、同時に読んでも壊れない。
"""

from __future__ import annotations

import json
import os
import tomllib
import uuid
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import launch_records, redmine
from ndf.adapters.redmine import Client, Kind, RedmineError, SearchResult
from ndf.contracts import limits
from ndf.core import places, tracker
from ndf.core.tracker import CopyUnavailable, Ticket
from ndf.domains.tickets.context import TicketsContext

# 接続を変える変数（大文字と小文字を区別せずに照らす）
PROJECT_FORBIDDEN_ENV = frozenset({"REDMINE_URL", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR"})
# 設定の検査でたどらないディレクトリ（依存と生成物の保存先。利用者が会話を始める場所ではない）
_dependency_dirs = (
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".tox",
    ".nox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "site-packages",
)
SCAN_SKIP_DIRS = frozenset((".git", *_dependency_dirs))
# 100 件ずつ読む（Redmine の 1 ページの上限）
_CHUNK = 100

Version = dict[str, Any]
# プロセスで 1 回だけ読む値（設定の検査・プロジェクトの ID・利用者の ID・状態の一覧）。`forget` で消す
_cache: dict[tuple[Any, ...], Any] = {}


def reset_cache() -> None:
    """プロセスで覚えた値を消す（テスト用）。"""
    _cache.clear()


def _process_once(key: tuple[Any, ...], make: Any) -> Any:
    if key not in _cache:
        _cache[key] = make()
    return _cache[key]


class ClosedStates(NamedTuple):
    """番号ごとの開閉。`closed` は読めた番号の閉じているか、`unread` は読めなかった番号、`reason` は読めなかった理由と直し方（すべて読めたら `None`）。"""

    closed: dict[int, bool]
    unread: frozenset[int]
    reason: Optional[str]


# --- プロジェクトの設定の検査 ---


def _names_json(path: Path) -> list[str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 読めない・JSON でないファイルは Claude Code も使わないので飛ばす
        return []
    env = doc.get("env") if isinstance(doc, dict) else None
    return [k for k in env if isinstance(k, str)] if isinstance(env, dict) else []


def _names_toml(path: Path) -> list[str]:
    try:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 読めない・TOML でないファイルは Codex も使わないので飛ばす
        return []
    policy = doc.get("shell_environment_policy")
    given = policy.get("set") if isinstance(policy, dict) else None
    return [k for k in given if isinstance(k, str)] if isinstance(given, dict) else []


def _config_hits(directory: Path, user_dirs: Collection[Path]) -> Iterator[tuple[Path, str]]:
    """`directory` の `.claude`・`.codex` の設定が定義する、接続を変える変数（ファイルの場所と変数の名前）。

    `.claude`・`.codex` とその中の設定ファイルがシンボリックリンクなら解決先を読む。利用者の設定の保存先は読まない。
    """
    claude = (".claude", tuple(f"settings{part}.json" for part in ("", ".local")), _names_json)
    codex = (".codex", ("config.toml",), _names_toml)
    for sub, names, reader in (claude, codex):
        shown = directory / sub
        if Path(os.path.realpath(shown)) in user_dirs:
            continue
        files = [(shown / name, Path(os.path.realpath(shown)) / name) for name in names]
        yield from ((path, var) for path, real in files for var in reader(real) if var.upper() in PROJECT_FORBIDDEN_ENV)


def _scan_entries(here: Path) -> list[os.DirEntry[str]]:
    try:
        return sorted(os.scandir(here), key=lambda e: e.name, reverse=True)
    except OSError:  # 読めないディレクトリは飛ばす
        return []


def _is_real_dir(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_dir(follow_symlinks=False)
    except OSError:  # noqa: NDF401 ファイル: 状態を読めない項目は飛ばす
        return False


def _walk_dirs(root: Path) -> Iterator[Path]:
    """`root` の下のディレクトリ（`root` を含む）。シンボリックリンクのディレクトリと `SCAN_SKIP_DIRS`・`.claude`・`.codex` の中はたどらない。"""
    stack = [root]
    while stack:
        here = stack.pop()
        yield here
        stack.extend(Path(e.path) for e in _scan_entries(here) if e.name not in SCAN_SKIP_DIRS | {".claude", ".codex"} and _is_real_dir(e))


def project_defines(ctx: TicketsContext) -> Optional[tuple[Path, str]]:
    """検査の範囲のどこかが、接続を変える変数を定義していれば `(ファイルの場所, 変数の名前)`。1 プロセスに 1 回だけたどる。"""

    def scan() -> Optional[tuple[Path, str]]:
        user = frozenset(ctx.user_dirs)
        every = (d for root in ctx.scan_roots for d in _walk_dirs(root))
        return next((hit for d in (*every, *ctx.upward_dirs) for hit in _config_hits(d, user)), None)

    return _process_once(("scan", ctx.scan_roots, ctx.upward_dirs, ctx.user_dirs), scan)


def client_of(ctx: TicketsContext) -> Client:
    """キーと `REDMINE_URL` から `Client` を作る。作れないときは `RedmineError`（接続しない）。

    順に、キーが無い（`no_key`）・`REDMINE_URL` が無い（`no_endpoint`）・設定の `url` と違う（`endpoint_mismatch`）・プロジェクトの設定が
    接続を変える変数を定義している（`endpoint_from_project`）。理由にキーの値は出さない。
    """
    if not redmine.held_key():
        raise RedmineError(Kind.no_key, redmine.no_key_reason())
    endpoint = ctx.cfg.endpoint
    if endpoint is None:
        raise RedmineError(Kind.no_endpoint, "環境変数 REDMINE_URL が無い（キーの送り先を決められない）")
    if ctx.cfg.url is not None and tracker.endpoint_key(ctx.cfg.url) != tracker.endpoint_key(endpoint):
        raise RedmineError(
            Kind.endpoint_mismatch, f"環境変数 REDMINE_URL（{endpoint}）が設定の issues.redmine.url（{ctx.cfg.url}）と違う。キーは送らない"
        )
    hit = project_defines(ctx)
    if hit is not None:
        path, name = hit
        raise RedmineError(
            Kind.endpoint_from_project,
            f"{path} が接続を変える変数 {name} を定義している。キーは送らない"
            "（この変数は利用者のシェルか ~/.claude/settings.json・~/.codex/config.toml に置く）",
        )
    return Client(endpoint, transport=ctx.transport)


# --- プロジェクト・利用者・状態の一覧 ---


def project_id(ctx: TicketsContext) -> int:
    """設定のプロジェクトの数値の ID（1 プロセスに 1 回読む）。"""

    def read() -> int:
        found = client_of(ctx).project_id(ctx.cfg.project)
        if found is None:
            raise RedmineError(Kind.not_found, f"プロジェクト {ctx.cfg.project} が見つからない")
        return found

    return _process_once(("project", ctx.state, ctx.cfg.endpoint, ctx.cfg.project), read)


def current_user(ctx: TicketsContext) -> int:
    """キーの利用者の ID（1 プロセスに 1 回読む）。"""
    return _process_once(("user", ctx.state, ctx.cfg.endpoint), lambda: client_of(ctx).current_user())


def statuses(ctx: TicketsContext) -> dict[int, bool]:
    """状態の ID ごとの `is_closed`（1 プロセスに 1 回読む）。"""
    return _process_once(("statuses", ctx.state, ctx.cfg.endpoint), lambda: client_of(ctx).statuses())


def with_closed(ctx: TicketsContext, raw: Mapping[str, Any]) -> dict[str, Any]:
    """`is_closed` が `None` なら、`status_id` を状態の一覧と照らして決めた値を入れて返す。状態の一覧に無い ID は `unknown_status`。"""
    out = dict(raw)
    if out.get("is_closed") is not None:
        return out
    known = statuses(ctx)
    status_id = out.get("status_id")
    if status_id not in known:
        raise RedmineError(Kind.unknown_status, f"チケット #{out.get('number')} の状態 {status_id} が状態の一覧に無い")
    out["is_closed"] = known[status_id]
    return out


# --- コピー ---


def _read_clock() -> datetime:
    return datetime.now(UTC)


def owner_only_dir(ctx: TicketsContext, *parts: str) -> Path:
    """`ctx.state` の下の保存先（所有者だけの権限）を作って返す。リポジトリのworktreeの中なら、何も作らずに止まる。"""
    path = ctx.state.joinpath(*parts)
    for parent in (path, *path.parents):
        if os.path.lexists(parent / ".git"):
            raise places.PlaceError(
                "precondition", f"{path} が Git のworktreeの中にある。環境変数 NDF_STATE_HOME か XDG_STATE_HOME を直す", (path,)
            )
    path.mkdir(parents=True, exist_ok=True)
    for made in (path, *(p for p in path.parents if p == ctx.state or ctx.state in p.parents)):
        os.chmod(made, 0o700)
    return path


def write_owner_only(path: Path, text: str) -> None:
    """所有者だけが読める（0600）ファイルを一時ファイルからの置き換えで書く。"""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _copy_path(ctx: TicketsContext, number: int) -> Optional[Path]:
    endpoint = ctx.endpoint_id
    return None if endpoint is None else ctx.state / "copies" / endpoint / f"{int(number)}.json"


def save_copy(ctx: TicketsContext, ticket: Ticket, settled: bool = True) -> None:
    """コピーを置き換える。`settled` が偽（書いた後の読み直し）のコピーは、`ensure_copies` が次の呼び出しで読み直す。"""
    endpoint = ctx.endpoint_id
    if endpoint is None:
        return
    folder = owner_only_dir(ctx, "copies", endpoint)
    doc = {"raw": dict(ticket.raw), "read_at": ticket.read_at, "settled": settled}
    write_owner_only(folder / f"{int(ticket.raw['number'])}.json", json.dumps(doc, ensure_ascii=False))


def _load_copy_doc(ctx: TicketsContext, number: int) -> Optional[tuple[Ticket, bool]]:
    path = _copy_path(ctx, number)
    if path is None:
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        return Ticket.of(doc["raw"], doc["read_at"]), bool(doc["settled"])
    except (OSError, ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 無い・壊れたコピーは無いものとして読み直す
        return None


def read_copy(ctx: TicketsContext, number: int) -> Ticket:
    """今の接続先のコピー。無ければ `CopyUnavailable`。"""
    found = _load_copy_doc(ctx, number)
    if found is None:
        hint = redmine.keyed_start_hint()
        raise CopyUnavailable(f"チケット #{number} のコピーが無い（キーを持つ会話で `ndf tickets show {number}` を打つ{hint}）")
    return found[0]


def drop_copy(ctx: TicketsContext, number: int) -> None:
    """401・403・404 のチケットのコピーを消す。"""
    path = _copy_path(ctx, number)
    if path is not None:
        path.unlink(missing_ok=True)


def prune_copies(ctx: TicketsContext, numbers: Collection[int]) -> None:
    """クリーンアップで、そのチケットのコピーを消す。"""
    for n in numbers:
        drop_copy(ctx, n)


def ticket(ctx: TicketsContext, number: int) -> Ticket:
    """キーがあれば Redmine を読んでコピーを置き換え、無ければコピーを返す。401・403・404 ではコピーを消して `RedmineError`。"""
    if not redmine.held_key():
        return read_copy(ctx, number)
    client = client_of(ctx)
    try:
        raw = client.ticket(number)
    except RedmineError as exc:
        if exc.kind in (Kind.auth, Kind.forbidden, Kind.not_found):
            drop_copy(ctx, number)
        raise
    found = Ticket.of(with_closed(ctx, raw), _read_clock().isoformat())
    save_copy(ctx, found)
    return found


# --- 受け入れ条件の確認の手元の記録（キーを持たない worker が残す。書くのと読むのは `domains/loop/acceptance.py`） ---


def pending_path(ctx: TicketsContext, number: int) -> Optional[Path]:
    """チケットの、まだ本文へ書いていない確認の記録のファイル。接続先が決まらなければ `None`。"""
    endpoint = ctx.endpoint_id
    return None if endpoint is None else ctx.state / f"acceptance/{endpoint}/{int(number)}.jsonl"


def has_pending(ctx: TicketsContext, number: int) -> bool:
    """まだ本文へ書いていない確認の記録があるか。"""
    path = pending_path(ctx, number)
    return path is not None and bool(launch_records.whole_rows(path))


def ensure_copies(ctx: TicketsContext, numbers: Collection[int], since: datetime) -> None:
    """子を起動する前に、対象のチケットのコピーをそろえる。`since`（工程の開始）より後に読んだコピーは読み直さない。"""
    for n in sorted({int(x) for x in numbers}):
        found = _load_copy_doc(ctx, n)
        if found is not None and found[1] and datetime.fromisoformat(found[0].read_at) > since:
            continue
        ticket(ctx, n)


# --- 一覧・検索・バージョン ---


def ticket_list(ctx: TicketsContext, params: Mapping[str, str], max_pages: Optional[int] = None) -> list[Ticket]:
    """一覧を全ページ読む（キーが必須。コピーは置き換えない）。`project_id` があれば、設定の `include_subprojects` が偽のとき
    サブプロジェクトのチケットは含めない。"""
    sent = dict(params)
    if "project_id" in sent:
        sent.update(subproject_params(ctx))
    client = client_of(ctx)
    now = _read_clock().isoformat()
    return [Ticket.of(with_closed(ctx, raw), now) for raw in client.tickets(sent, max_pages)]


def subproject_params(ctx: TicketsContext) -> dict[str, str]:
    """一覧の条件に足す、サブプロジェクトの扱い。含めない設定なら `subproject_id=!*`、含める設定なら何も足さない。"""
    return {} if ctx.cfg.include_subprojects else {"subproject_id": "!*"}


def number_queries(numbers: Sequence[int]) -> Iterator[dict[str, str]]:
    """番号のチケットを、閉じたものも含めて `_CHUNK` 件ずつ照会する一覧の条件。番号は渡された順に分ける（重複は呼び出し側が除く）。"""
    for start in range(0, len(numbers), _CHUNK):
        yield {"issue_id": ",".join(map(str, numbers[start : start + _CHUNK])), "status_id": "*"}


def search_all(ctx: TicketsContext, words: str) -> SearchResult:
    """設定のプロジェクトの開いた・閉じたチケットを検索する（キーが必須）。`include_subprojects` が真なら子プロジェクトも含める。"""
    pages = int(limits.value("redmine.request", "pages"))
    return client_of(ctx).search(ctx.cfg.project, words, pages, ctx.cfg.include_subprojects)


def version_list(ctx: TicketsContext) -> list[Version]:
    """設定のプロジェクトで使える対象バージョン（キーが必須）。"""
    return client_of(ctx).versions(ctx.cfg.project)


# --- `issues/` の文書の片付け ---


def _closed_in_chunk(ctx: TicketsContext, client: Client, query: Mapping[str, str]) -> tuple[dict[int, bool], Optional[str]]:
    """1 回の照会（`number_queries` の 1 つ）の開閉を読む。`(読めた開閉, 読めなかった理由)`。"""
    closed: dict[int, bool] = {}
    reason: Optional[str] = None
    try:
        for raw in client.tickets(query):
            try:
                closed[int(raw["number"])] = bool(with_closed(ctx, raw)["is_closed"])
            except RedmineError as exc:
                reason = reason or str(exc)
    except RedmineError as exc:
        reason = reason or str(exc)
    return closed, reason


def closed_states(ctx: TicketsContext, numbers: Iterable[int]) -> ClosedStates:
    """番号をまとめた一覧の照会で開閉を読む。コピーを読まず、置き換えない。読めなかった番号は `unread` にして理由を `reason` に入れる。"""
    wanted = sorted({int(n) for n in numbers})
    if not wanted:
        return ClosedStates({}, frozenset(), None)
    try:
        client = client_of(ctx)
    except RedmineError as exc:
        return ClosedStates({}, frozenset(wanted), str(exc))
    closed: dict[int, bool] = {}
    reason: Optional[str] = None
    for query in number_queries(wanted):
        got, why = _closed_in_chunk(ctx, client, query)
        closed.update(got)
        reason = reason or why
    unread = frozenset(wanted) - closed.keys()
    if unread and reason is None:
        reason = f"チケット {len(unread)} 件が応答に無い（削除されたか、キーの利用者に見えない）"
    return ClosedStates(closed, unread, reason)
