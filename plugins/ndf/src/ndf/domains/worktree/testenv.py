"""worktree ごとのテスト環境（設定の `testenv` セクション。起動の定義は `localenv.compose_files`）。

- `assign`: 環境名・スロット・ポートを決めて割り当て表（`allocations`）へ記録する。スロットが尽きたら回収（`reclaim`）を 1 回挟む。
  共用のストア（設定の `shared_store`）があれば、行にデータの接頭辞（`store_prefix`）も書く
- `reclaim`: worktree の消えた割り当てのテスト環境を破棄して解放する（判定は `ndf.testing.testenv`）
- `tag`: 基準のタグ（設定の `golden_tag_paths` の内容の要約）。同じ内容なら同じ値で、焼き直しが要るかを内容で決める
- `bake`: 基準のボリューム（設定の `golden_volumes`）をタグ付きで作る。足りないものだけを作る
- `up`・`stop`・`down`: compose で起動・停止・破棄する。破棄に失敗したらスロットを解放しない
- `run_test`: 設定の `test_kinds.<種類>.run` を、割り当ての値（エントリポイントの URL・証跡の保存先・データの接頭辞）を渡して打つ。
  終了コードはそのまま返す。種類に `service` があれば、そのコンテナが worktree を見ているかを先に確かめる（`reach`）。
  `up`・`run_test` は、共用のストアがあれば先にそれが動いているかを確かめる（`_check_store`）
- `host_worktree`: デーモンから見た worktree のパス。開発コンテナがホストの Docker を使う形（DooD）では、compose のバインドを
  ホストが解くため、`NDF_WORKTREE` をこの値で渡す
- `compose_env`: 割り当て済みのテスト環境をコンテナへ渡す値（割り当てを新しく取らない）

設定・`testenv` セクションが無いリポジトリでは `target` が `None` を返し、どれも打たない。
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional

from filelock import FileLock, Timeout

from ndf import identity
from ndf.adapters.git import Git
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.worktree import container, ndf_settings, deps, allocations, localenv, outcomes, repo, testenv_decide, testenv_store
from ndf.testing import testenv as placement

SECTION = ndf_settings.TESTENV
# 証跡の保存先（worktree の下。用意するときに中の `.gitignore` で追跡から外す）
EVIDENCE = places.relpath("testenv-evidence")
# 同じテスト環境の実行の目印を待つ上限の方針（contracts/limits/）
INUSE_LOCK = "worktree.inuse-lock"
# ホストのパスの対応表を渡す環境変数（`<中のパス>=<ホストのパス>` を `;` で区切る）と、設定の項目
HOST_PATHS_ENV = identity.env_name("host-paths")
HOST_PATHS = "host_paths"


class TestenvError(Exception):
    """処理できない（設定の値が足りない・実行系が無い・割り当て表に書けない・compose が失敗した）。"""


@dataclass(frozen=True)
class Target:
    """対象の worktree と、設定の `testenv`・`localenv` セクション・割り当て表・起動の手段。"""

    path: Path
    main_dir: Path
    section: dict[str, Any]
    compose_files: tuple[str, ...]
    shell: container.Shell
    book: allocations.Allocations

    @property
    def key(self) -> str:
        return str(self.path)

    def contains(self, real: str) -> bool:
        """実体のパス `real` が worktree の配下か（worktree の根そのものは含まない）。"""
        return real.startswith(self.key + os.sep)

    def at(self, *keys: str) -> Any:
        """セクションの入れ子の値（無ければ `None`）。"""
        value: Any = self.section
        for k in keys:
            value = value.get(k) if isinstance(value, dict) else None
        return value


def target(path: Path, shell: Optional[container.Shell] = None) -> Optional[Target]:
    """対象（`path` が worktree の下のディレクトリでも、worktree の根）。設定・セクションが無ければ `None`。"""
    loc = repo.locate(Git(path))
    main_dir = loc.main_dir
    decl = ndf_settings.load(main_dir)
    section = decl.section(SECTION) if decl is not None else None
    if decl is None or section is None:
        return None
    return Target(loc.top, main_dir, section, localenv.compose_files(decl),
                  shell if shell is not None else container.Shell.from_env(), allocations.Allocations.of(Git(main_dir)))  # fmt: skip


# --- 割り当て ------------------------------------------------------------------


@contextmanager
def _store_errors(suffix: str = "") -> Iterator[None]:
    """共用のストアの `StoreError` を `TestenvError` へ包み直す（文言は元の文言に `suffix` を足したもの）。"""
    try:
        yield
    except testenv_store.StoreError as exc:
        raise TestenvError(f"{exc}{suffix}") from exc


def shared_store(t: Target) -> Optional[testenv_store.Store]:
    """設定の共用のストア。無ければ `None`、形が違えば `TestenvError`。"""
    with _store_errors():
        return testenv_store.parse(t.section, t.main_dir.name)


def _check_store(t: Target, environment: str) -> None:
    """共用のストアが動いていて、worktree のプロジェクトで共用のサービスが動いていないかを確かめる（I1）。違えば `TestenvError`。"""
    store = shared_store(t)
    if store is None:
        return
    with _store_errors():
        testenv_store.ensure_running(store, t.shell, environment)


def environment_name(t: Target, branch: Optional[str]) -> str:
    """環境名。`branch` は今のブランチ（detached HEAD なら `None`）。"""
    if branch is not None:
        return testenv_decide.testenv_name(t.main_dir.name, branch)
    return testenv_decide.testenv_name(t.main_dir.name, f"detached-{t.path.name}", t.key)


def assign(t: Target) -> dict[str, Any]:
    """今の割り当て（無ければ取る）。空きが無い・ポートを決められない・共用のストアの設定が誤っていれば `TestenvError`。

    共用のストアがあれば、行に `store_prefix` を書く。設定の前に取った未解放の行にも書き足す（ポートと同じ書き込み）。
    """
    store = shared_store(t)  # 設定の誤りでは行を取らない
    branch = repo.current_branch(Git(t.path))
    name = environment_name(t, branch)
    recorded = branch if branch is not None else ""
    had = t.book.current(t.key) is not None
    row = t.book.acquire(t.key, recorded, name)
    if row is None:
        reclaim(t, limit=1)
        row = t.book.acquire(t.key, recorded, name)
    if row is None:
        raise TestenvError(f"空きスロットが無い（上限 {testenv_decide.SLOTS}）")
    roles = t.at("port_roles")
    try:
        ports = testenv_decide.ports(t.at("port_band"), row["slot"], roles if isinstance(roles, dict) else {})
    except testenv_decide.PortsError as exc:
        if not had:
            t.book.update(t.key, _release)
        raise TestenvError(str(exc)) from exc
    fields: dict[str, Any] = {"ports": ports}
    if store is not None:
        fields["store_prefix"] = row.get("store_prefix") or testenv_decide.store_prefix(row["environment"])
    t.book.update(t.key, lambda r: r.update(fields))
    return {**row, **fields}


def inuse_lock(t: Target, environment: str) -> Path:
    """テストの実行中に握る目印（reap は握られた環境を止めない）。"""
    return t.book.path.parent / f"{environment}.inuse.lock"


def _release(row: dict[str, Any]) -> None:
    row["released_at"] = allocations.now()


def _touch(row: dict[str, Any]) -> None:
    row["last_used_at"] = allocations.now()


# --- compose -------------------------------------------------------------------


def compose_file_args(t: Target) -> list[str]:
    """`docker compose` へ渡す `-f <絶対パス>` の並び。worktree の外（字面・symlink・実体）を指せば `TestenvError`。"""
    out: list[str] = []
    for rel in t.compose_files:
        if not deps.safe_relative(rel):
            raise TestenvError(f"compose_files の {rel} は worktree の外を指す")
        full = t.path / rel
        if full.is_symlink():
            raise TestenvError(f"compose_files の {rel} は symlink（たどらない）")
        real = os.path.realpath(full)
        if not t.contains(real):
            raise TestenvError(f"compose_files の {rel} の実体が worktree の外（{real}）にある")
        out += ["-f", real]
    return out


def _host_paths(t: Target) -> dict[str, str]:
    """明示されたホストのパスの対応表。環境変数があれば設定は読まない。形が違えば `TestenvError`。"""
    text = os.environ.get(HOST_PATHS_ENV, "").strip()
    if text:
        pairs: Any = dict(item.strip().partition("=")[::2] for item in text.split(";") if item.strip())
    else:
        pairs = t.at(HOST_PATHS)
    if pairs is None:
        return {}
    if not isinstance(pairs, dict) or not all(k.startswith("/") and isinstance(v, str) and v for k, v in pairs.items()):
        raise TestenvError(
            f"ホストのパスの対応表（{HOST_PATHS_ENV} か testenv.{HOST_PATHS}）は「<中の絶対パス>=<ホストのパス>」で書く: {pairs}"
        )
    return {posixpath.normpath(k): v for k, v in pairs.items()}


def host_worktree(t: Target, worktree: str) -> Optional[str]:
    """デーモンから見た `worktree` のパス。デーモンから見えなければ `None`。

    明示の対応表 → 開発コンテナ自身のマウントの順に探す。自分のコンテナを引けなければ直す必要が無いとみなし、そのまま返す。
    """
    given = container.translate(worktree, _host_paths(t))
    if given is not None:
        return given
    mounts = t.shell.own_mounts()
    return worktree if mounts is None else container.translate(worktree, mounts)


def _check_visible(t: Target) -> None:
    """worktree がデーモンから見えなければ `TestenvError`（空のバインドで起動すると、初期化が失敗してデータを壊しうる）。"""
    if host_worktree(t, t.key) is None:
        raise TestenvError(
            f"Docker のデーモンから {t.key} が見えないため起動しない（開発コンテナのどのマウントの下にも無い）。"
            "ホストのディレクトリかボリュームをマウントした場所へ worktree を作り直すか、"
            f"対応表を環境変数 {HOST_PATHS_ENV}=<中のパス>=<ホストのパス> か設定の testenv.{HOST_PATHS} で渡す"
        )


def compose_values(t: Target, row: dict[str, Any]) -> dict[str, str]:
    """`row` の環境を起動したときと同じ、compose へ渡す値（worktree は行が持つもののホストのパス）。

    デーモンから見えない worktree は元のパスで渡す（止めるのは `up` だけ。停止・破棄・回収は続ける）。
    """
    network = t.at("shared_network")
    ports = row.get("ports")
    worktree = str(row["worktree"]) if row.get("worktree") else t.key
    seen = host_worktree(t, worktree)
    worktree = worktree if seen is None else seen
    out = testenv_decide.compose_values(row["environment"], row["slot"], worktree, network if isinstance(network, str) else "",
                                        ports if isinstance(ports, dict) else {})  # fmt: skip
    prefix = row.get("store_prefix")
    if isinstance(prefix, str) and prefix:  # 行の値だけを使い、作り直さない
        out[testenv_store.PREFIX_ENV] = prefix
    return out


def _row_files(t: Target, base: Path) -> list[str]:
    """ほかの worktree の行の環境へ渡す `-f <絶対パス>` の並び。`base` の外を指すもの・無いものは渡さない。"""
    out: list[str] = []
    root = os.path.realpath(base)
    for rel in t.compose_files:
        full = base / rel
        real = os.path.realpath(full)
        if deps.safe_relative(rel) and not full.is_symlink() and full.is_file() and real.startswith(root + os.sep):
            out += ["-f", real]
    return out


def _run_compose(t: Target, row: dict[str, Any], files: list[str], cwd: Path, *args: str) -> int:
    return t.shell.docker_run("compose", "-p", row["environment"], *files, *args, env=compose_values(t, row), cwd=cwd).returncode


def compose_row(t: Target, row: dict[str, Any], *args: str) -> int:
    """割り当て表の行の環境へ `docker compose` を打つ（見回り・回収が使う）。定義・値・作業場所は起動したときに揃える。

    worktree が残っていればそこの定義を、消えていればメインディレクトリの同じ定義を渡す（プロセスの現在地から探させない）。
    """
    recorded = row.get("worktree")
    base = Path(recorded) if isinstance(recorded, str) and recorded and Path(recorded).is_dir() else t.main_dir
    return _run_compose(t, row, _row_files(t, base), base, *args)


def compose(t: Target, row: dict[str, Any], *args: str) -> int:
    """`docker compose -p <環境名> -f ... <args>` を打ち、終了コードを返す。定義が 1 件も無ければ打たずに 2。"""
    files = compose_file_args(t)
    return _run_compose(t, row, files, t.path, *args) if files else 2


def compose_env(t: Target) -> dict[str, str]:
    """割り当て済みのテスト環境をコンテナへ渡す値。割り当てが無ければ空（新しく取らない）。"""
    row = t.book.current(t.key)
    if row is None:
        return {}
    out = compose_values(t, row)
    out["COMPOSE_PROJECT_NAME"] = row["environment"]
    files = compose_file_args(t)[1::2]
    if files:
        out["COMPOSE_FILE"] = ":".join(files)
    return out


# --- 基準 ----------------------------------------------------------------------


def tag(t: Target) -> Optional[str]:
    """基準のタグ。設定に `golden_tag_paths` が無ければ `None`。指す対象が無ければ `TestenvError`。"""
    paths = t.at("golden_tag_paths")
    names = [p for p in paths if isinstance(p, str) and p] if isinstance(paths, list) else []
    if not names:
        return None
    listing = Git(t.path).run("ls-tree", "-r", "HEAD", "--", *names)
    if not listing:
        raise TestenvError(f"golden_tag_paths が指す対象が無い: {' '.join(names)}")
    return hashlib.sha1(listing.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]


def bake(t: Target, value: str) -> tuple[int, int]:
    """基準のボリュームを作り、(作った数, 既にあった数) を返す。失敗は `TestenvError`（作りかけは消す）。"""
    if not t.shell.has_docker():
        raise TestenvError("コンテナの実行系が見つからない")
    volumes = t.at("golden_volumes")
    created = existing = 0
    for source, golden in volumes.items() if isinstance(volumes, dict) else []:
        name = f"{golden}-{value}"
        if t.shell.docker_run("volume", "inspect", name).returncode == 0:
            existing += 1
            continue
        if t.shell.docker_run("volume", "create", name).returncode != 0:
            raise TestenvError(f"基準のボリュームを作れない: {name}")
        copied = t.shell.docker_run(
            "run", "--rm", "-v", f"{source}:/from:ro", "-v", f"{name}:/to", "alpine", "sh", "-c", "cd /from && cp -a . /to"
        )
        if copied.returncode != 0:
            t.shell.docker_run("volume", "rm", name)
            raise TestenvError(f"基準を作れない: {name}")
        created += 1
    return created, existing


# --- 起動・停止・破棄 ----------------------------------------------------------


def _tag_to_record(t: Target, row: dict[str, Any], value: Optional[str]) -> Optional[str]:
    """起動が通ったら割り当て表へ書く基準のタグ。ボリュームが残っているかを確かめられないときは書かない（古いデータのまま公開させない）。"""
    if value is None:
        return None
    if not row.get("golden_tag"):
        volumes = t.shell.docker_run("volume", "ls", "-q", *container.in_project(row["environment"]))
        if volumes.returncode != 0 or volumes.stdout.strip():
            return None
    return value


def _record_tag(t: Target, row: dict[str, Any], value: Optional[str]) -> None:
    """起動が通った後に、載せた基準のタグを割り当て表へ書く。"""
    if value is None:
        return
    if not t.book.update(t.key, lambda r: r.update(golden_tag=value)):
        raise TestenvError(f"基準のタグを割り当て表へ記録できない。起動していない: {row['environment']}")


def up(t: Target, profile: Optional[str] = None, value: Optional[str] = None, wait: tuple[str, ...] = ()) -> int:
    """起動する。基準のタグは起動が通ってから割り当て表へ書く（失敗した起動のタグで公開させない）。"""
    if not t.shell.has_docker():
        raise TestenvError("コンテナの実行系が見つからない")
    _check_visible(t)
    row = assign(t)
    _check_store(t, row["environment"])
    recorded = _tag_to_record(t, row, value if value is not None else tag(t))
    services = t.at("profiles", profile) if profile else None
    names = [s for s in services if isinstance(s, str)] if isinstance(services, list) else []
    t.book.update(t.key, _touch)
    if recorded is not None and row.get("golden_tag") != recorded:
        # 載せ替える間は前の基準のタグを公開の判定に使わせない
        t.book.update(t.key, lambda r: r.pop("golden_tag", None))
    rc = compose(t, row, "up", "-d", *names)
    if rc == 0 and wait:
        # 設定のサービスと依存だけを待つ（テストに関係しないサービスの不調で止まらない）
        rc = compose(t, row, "up", "-d", "--wait", *wait)
    if rc == 0:
        _record_tag(t, row, recorded)
    return rc


def stop(t: Target) -> int:
    row = t.book.current(t.key)
    if row is None or not t.shell.has_docker():
        return 0
    return compose(t, row, "stop")


def _discarding(t: Target, volumes: bool = False) -> bool:
    """破棄でデータ（ボリュームと接頭辞の DB・キー）も消すか。求められたときか、設定の `discard_volumes` が許すときだけ（消すと戻せない）。"""
    return volumes or testenv_decide.discards_volumes(t.at("discard_volumes"))


def _down_args(t: Target, volumes: bool = False) -> list[str]:
    """破棄の `compose` の引数（打つ相手は worktree の環境名のプロジェクトだけ。I4）。"""
    return ["down", *(["--volumes"] if _discarding(t, volumes) else [])]


def _prefix_to_drop(row: dict[str, Any], rows: list[dict[str, Any]]) -> Optional[str]:
    """`row` の破棄で消すデータの接頭辞。行が持たないか、未解放の別の行が同じ接頭辞を持てば `None`（I3）。"""
    prefix = row.get("store_prefix")
    if not isinstance(prefix, str) or not prefix:
        return None
    others = (r for r in rows if allocations.active(r) and r.get("worktree") != row.get("worktree"))
    return None if any(r.get("store_prefix") == prefix for r in others) else prefix


def _drop_data(t: Target, row: dict[str, Any]) -> None:
    """共用のストアから `row` の接頭辞の DB とキーを消す。消せなければ `TestenvError`（呼び手は解放しない。I5）。

    判定の直前に割り当て表を読み直す（同じ回収で先に解放した行を、未解放と数えない）。
    """
    store = shared_store(t)
    prefix = _prefix_to_drop(row, t.book.rows()) if store is not None else None
    if store is None or prefix is None:
        return
    with _store_errors(f"。スロットは解放していない: {row['environment']}"):
        testenv_store.drop_prefix(store, t.main_dir, t.shell, prefix)


def down(t: Target, volumes: bool = False) -> int:
    """破棄してスロットを解放する。破棄に失敗したら解放しない（コンテナとポートが残ったまま番号を渡さない）。

    データを消す条件（`_discarding`）なら、共用のストアの接頭辞の DB とキーも消す。消せなければ解放しない（I5）。
    """
    row = t.book.current(t.key)
    if row is None:
        return 0
    shared_store(t)  # 設定の誤りでは破棄しない
    if not t.shell.has_docker():
        raise TestenvError(f"コンテナの実行系が見つからず、破棄できたか確かめられない。スロットは解放していない: {row['environment']}")
    t.book.update(t.key, lambda r: r.pop("golden_tag", None))
    if compose_file_args(t):
        rc = compose(t, row, *_down_args(t, volumes))
    else:  # 定義が無いと compose で破棄できない。コンテナが残っていないと確かめられたときだけ解放する
        left = _workdirs(t, row["environment"])
        rc = 0 if left == [] else 1
    if rc != 0:
        raise TestenvError(f"破棄に失敗した。スロットは解放していない: {row['environment']}")
    if _discarding(t, volumes):
        _drop_data(t, row)
    if not t.book.update(t.key, _release):
        raise TestenvError(f"スロットの解放を割り当て表へ記録できない。down を打ち直す: {row['environment']}")
    return 0


# --- テストの実行 --------------------------------------------------------------


def _real_inside(t: Target, path: Path) -> str:
    """証跡の保存先 `path` の実体のパス。worktree の外を指せば `TestenvError`。"""
    real = os.path.realpath(path)
    if not t.contains(real):
        raise TestenvError(f"証跡の保存先が worktree の外を指す: {real}")
    return real


def _prepare_evidence_root(t: Target) -> None:
    """証跡の保存先を用意する。リンクをたどって worktree の外へ書かないように、外を指していれば `TestenvError`。"""
    _real_inside(t, t.path / EVIDENCE)
    try:
        places.prepare("testenv-evidence", t.path)
    except places.PlaceError as exc:
        raise TestenvError(str(exc)) from exc


def _kind_values(spec: dict[str, Any], ports: dict[str, Any]) -> dict[str, str]:
    """種類の設定から、初期化の抑止（`skip_reset`）とエントリポイントの URL（`base_url_env`）の値を組み立てる。"""
    skip = spec.get("skip_reset")
    values = {str(k): str(v) for k, v in skip.items()} if isinstance(skip, dict) else {}
    base_url, url = spec.get("base_url_env"), _entry_url(spec, ports)
    if isinstance(base_url, str) and url is not None:
        values[base_url] = url
    return values


def _entry_url(spec: dict[str, Any], ports: dict[str, Any]) -> Optional[str]:
    """種類のエントリポイントの URL。種類の `port_role`（既定は http）のポートが無ければ None。"""
    port = ports.get(spec["port_role"] if isinstance(spec.get("port_role"), str) else "http")
    return None if port is None else f"http://localhost:{port}"


def _prepare_evidence(t: Target, environment: str, out: Optional[Path]) -> str:
    """証跡の保存先を決めて作り、実体のパスを返す。worktree の外を指せば `TestenvError`。"""
    where = out if out is not None else t.path / EVIDENCE / f"{environment}-{time.strftime(allocations.COMPACT_STAMP, time.gmtime())}"
    real = _real_inside(t, t.path / where)  # 絶対パスはそのまま使われる
    _prepare_evidence_root(t)
    Path(real).mkdir(parents=True, exist_ok=True)
    return real


def test_values(t: Target, kind: str, row: dict[str, Any], out: Optional[Path]) -> dict[str, str]:
    """テストのコマンドへ渡す値（初期化の抑止・エントリポイントの URL・証跡の保存先）。証跡が worktree の外を指せば `TestenvError`。"""
    spec = t.at("test_kinds", kind)
    spec = spec if isinstance(spec, dict) else {}
    values = _kind_values(spec, row["ports"])
    store = shared_store(t)
    if store is not None and row.get("store_prefix"):
        values[store.prefix_env] = str(row["store_prefix"])
    out_env = spec.get("out_env")
    if isinstance(out_env, str):
        values[out_env] = _prepare_evidence(t, row["environment"], out)
    return values


class Entry(NamedTuple):
    """起動したテスト環境のエントリポイント: URL・画面を確かめるコマンド（設定の `run`。無ければ None）・それへ渡す値。"""

    url: str
    command: Optional[str]
    values: dict[str, str]


def open_entry(t: Target, kind: str) -> Entry:
    """テスト環境を起動し、種類 `kind` のエントリポイントを返す（#6702）。外へは公開しない（公開は `testenv_sweep.expose`）。"""
    spec = t.at("test_kinds", kind)
    spec = spec if isinstance(spec, dict) else {}
    row = assign(t)
    url = _entry_url(spec, row["ports"])
    if url is None:
        raise TestenvError(f"testenv.port_roles に、種類 {kind} のエントリポイントの役割が無い")
    service, command = spec.get("service"), spec.get("run")
    rc = up(t, wait=(service,) if isinstance(service, str) and service else ())
    if rc != 0:
        raise TestenvError(f"テスト環境を起動できない（終了コード {rc}）: {row['environment']}")
    return Entry(url, command if isinstance(command, str) and command else None, test_values(t, kind, row, None))


def reach(t: Target, service: str) -> dict[str, str]:
    """サービスのコンテナが worktree を見ているかを、探りのマーカーを読ませて確かめ、コンテナへ渡す値を返す。

    見ていなければ `TestenvError`（メインディレクトリのコードで走った偽の成功を出さない）。マーカーは必ず消す。
    """
    if not t.shell.has_docker():
        raise TestenvError(f"コンテナの実行系（{t.shell.docker}）が見つからない")
    values = compose_env(t)
    _prepare_evidence_root(t)
    token = secrets.token_hex(16)
    rel = f"{EVIDENCE}/reach-{token}"
    mark = t.path / rel
    mark.write_text(token, encoding="utf-8")
    try:
        done = t.shell.docker_run("compose", "exec", "-T", service, "cat", rel, env=values, cwd=t.path)
    finally:
        mark.unlink(missing_ok=True)
    if done.returncode != 0 or done.stdout.strip() != token:
        raise TestenvError(f"サービス {service} のコンテナが worktree を見ていない（{t.key}）。テストを走らせない")
    return values


def run_test(t: Target, kind: str, out: Optional[Path] = None) -> int:
    """設定の種類のテストを打ち、その終了コードを返す（成否を包み隠さない）。種類の設定が無ければ打たずに 0。"""
    command = t.at("test_kinds", kind, "run")
    if not isinstance(command, str) or not command:
        return 0
    row = assign(t)
    _check_store(t, row["environment"])
    values = test_values(t, kind, row, out)
    service = t.at("test_kinds", kind, "service")
    if isinstance(service, str) and service:
        values = {**reach(t, service), **values}
    t.book.update(t.key, _touch)
    # 実行中は reap の対象から外れるよう、目印を握ったまま走らせる
    try:
        with FileLock(str(inuse_lock(t, row["environment"])), timeout=limits.seconds(INUSE_LOCK)):
            rc = t.shell.attached(["sh", "-c", command], t.path, values)
    except Timeout as exc:
        raise TestenvError(f"同じテスト環境で別の実行が動いている: {row['environment']}") from exc
    t.book.update(t.key, _touch)
    return rc


# --- 回収 ----------------------------------------------------------------------


def _workdirs(t: Target, environment: str) -> Optional[list[str]]:
    """環境のコンテナ（停止済みを含む）の作業ディレクトリ（compose のラベル）。調べられなければ `None`（「無い」と区別する）。"""
    listed = t.shell.docker_run("ps", "-a", *container.in_project(environment), "--format", "{{.Names}}")
    if listed.returncode != 0:
        return None
    names = listed.stdout.split()
    if not names:
        return []
    done = t.shell.docker_run("inspect", "-f", f'{{{{index .Config.Labels "{container.WORKDIR_LABEL}"}}}}', *names)
    return [line.strip() for line in done.stdout.splitlines()] if done.returncode == 0 else [""]


def _reclaim_one(t: Target, row: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    env, wt = row["environment"], Path(row["worktree"])
    item: dict[str, Any] = {"kind": "testenv", "name": env, "worktree": str(wt)}

    def kept(reason: str) -> dict[str, Any]:
        return {**item, "result": outcomes.KEPT, "reason": reason}

    if not placement.location_seen(wt, t.main_dir):
        return kept("worktree の保存先をここから確かめられない")
    if allocations.exposing(row):
        return kept("公開が開いている（unexpose で閉じてから回収する）")
    if not t.shell.has_docker():
        return kept("コンテナの実行系が見つからず、破棄できたか確かめられない")
    workdirs = _workdirs(t, env)
    if workdirs is None:
        return kept("コンテナを調べられない（docker ps が失敗した）")
    owner, why = placement.owner_of(workdirs, [str(r.get("worktree")) for r in rows if r.get("environment") == env])
    if owner == placement.FOREIGN:
        return kept(why)
    if owner == placement.OWN:
        rc = compose_row(t, row, *_down_args(t))
        if rc != 0:
            return kept(f"破棄に失敗した（終了コード {rc}）")
    if _discarding(t):  # コンテナの無い（NONE）行も、共用のストアにデータを書いている
        try:
            _drop_data(t, row)
        except TestenvError as exc:
            return kept(str(exc))
    t.book.update(str(wt), _release)
    return {**item, "result": outcomes.RECLAIMED if owner == placement.OWN else outcomes.RELEASED}


def reclaim(t: Target, limit: Optional[int] = None) -> list[dict[str, Any]]:
    """worktree の消えた割り当てを回収し、1 件ごとの結果を返す。`limit` は解放する数の上限（スロットを空けるとき 1）。

    共用のストアの設定が誤っていれば、何もせずに `TestenvError`。
    """
    shared_store(t)
    rows = t.book.rows()
    items: list[dict[str, Any]] = []
    for row in rows:
        if not allocations.active(row) or Path(str(row.get("worktree"))).exists():
            continue
        items.append(_reclaim_one(t, row, rows))
        if limit is not None and sum(1 for i in items if i["result"] != outcomes.KEPT) >= limit:
            break
    return items
