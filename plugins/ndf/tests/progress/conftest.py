"""ndf.progress のテストが共有する fixture。

ステートマシンの DB の保存先は 2 つある。**ローカル（conductor の手元・CI の Runner）は SQLite、Factory は PostgreSQL の URL** を
`NDF_PROGRESS_DB` で渡す。同じテストを両方の保存先で流すため、`progress_url` は SQLite と PostgreSQL の 2 つに
パラメータで分かれる。PostgreSQL は使い捨ての DB を `initdb` と `pg_ctl` で起動する（GitHub Actions の ubuntu の Runner は
PostgreSQL を入れてある）。手元に無ければ PostgreSQL の側だけ飛ばし、CI（環境変数 `CI`）では落とす。
SQLite に固有の検査・バックアップ・戻し（P1-1・P1-2・P1-5）は `test_store_sqlite.py`、PostgreSQL で行わないことの確かめ（P1-4）は
`test_store_pg.py` にある。
"""

from __future__ import annotations

import copy
import functools
import json
import subprocess
import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import event as sa_event

from ndf import identity
from ndf.contracts import named_cap
from ndf.core import durable
from ndf import contracts
from ndf.progress import command, definition, model, store
from ndf.progress.lane import launch, liveness
from ndf.progress.plan import keep, merge_sync
from ndf.progress.plan import run as plan_run

# モードの定義はテストの間に変わらない。読むたびに流す公式のスキーマでの検査（1 回 0.3〜1.7 秒）をモードごとに 1 回で済ませる
_load_definition = functools.cache(definition.load_definition)


@pytest.fixture(autouse=True)
def _definition_checked_once(monkeypatch):
    monkeypatch.setattr(definition, "load_definition", _load_definition)


def _definition_before_the_split(mode: str):
    """切り替え（#3702）の前の並びの定義。standard・legacy-refactor の設計承認ゲートが工程「設計」にある。

    この並びは切り替えの前に作ったスプリントの保存した定義に残り、そのまま流れる（決定 10）。documentation の工程「設計」も
    同じ形である。今の定義の文書から、ステップのモードの指定と工程表の行を戻して組む。ほかのモードは今の定義を返す。
    """
    if mode not in ("standard", "legacy-refactor"):
        return _load_definition(mode)
    mode_doc = contracts.load_json(f"{definition.MODES_DIR}/{mode}.json")
    docs = copy.deepcopy(definition._stage_docs())
    for step in docs["design"]["do"]:
        (body,) = step.values()
        if "modes" in body["metadata"]["ndf"]:
            body["metadata"]["ndf"]["modes"] = ["documentation", "legacy-refactor", "standard"]
        if "design-mvv" in step or "design-merge" in step:
            del body["metadata"]["ndf"]["modes"]
    review = docs["document-review"]
    review["do"] = [step for step in review["do"] if next(iter(step)) in ("docs-pr", "docs-review", "docs-merge")]
    for step in review["do"]:
        (body,) = step.values()
        del body["metadata"]["ndf"]["modes"]
    meta = review["metadata"]["ndf"]
    meta["inputs"] = ["worktree", "branch"]
    del meta["optional_inputs"], meta["outputs"]
    plan_meta = docs["plan"]["metadata"]["ndf"]
    del plan_meta["outputs"], plan_meta["optional_outputs"]
    docs["implement"]["metadata"]["ndf"]["optional_inputs"] = ["branch"]
    mode_doc = copy.deepcopy(mode_doc)
    rows = {next(iter(row)): row for row in mode_doc["do"]}
    plan_row = rows.pop("計画")
    plan_row["計画"]["run"]["workflow"]["name"] = "plan"
    names = list(rows)
    names.insert(names.index("ドキュメントレビュー") + 1, "計画")
    mode_doc["do"] = [plan_row if n == "計画" else rows[n] for n in names]
    return definition.build(mode_doc, docs)


@pytest.fixture
def design_gate_in_the_design_stage(monkeypatch, _definition_checked_once):
    """設計承認ゲートの仕組みを、切り替えの前の並び（工程「設計」にゲートがある）で確かめる。"""
    monkeypatch.setattr(definition, "load_definition", functools.cache(_definition_before_the_split))


@pytest.fixture(scope="session")
def pg_server(tmp_path_factory, start_postgres):
    """使い捨ての PostgreSQL の URL（テストごとに DB を分けるため、末尾の DB 名は付けない）。"""
    with start_postgres(tmp_path_factory) as server:
        yield server


@pytest.fixture
def pg_url(pg_server):
    """テストごとに新しい DB を作った PostgreSQL の URL。"""
    bindir, base = pg_server
    name = "t" + uuid.uuid4().hex[:16]
    subprocess.run(
        [bindir / "createdb", "-h", "127.0.0.1", "-p", base.rsplit(":", 1)[1], "-U", "ndf", name], check=True, capture_output=True
    )
    return f"{base}/{name}"


@pytest.fixture(autouse=True)
def _no_progress_db(monkeypatch):
    """実行した人の `NDF_PROGRESS_DB` を読まない。"""
    monkeypatch.delenv("NDF_PROGRESS_DB", raising=False)


def _plugin_entry(root):
    """名前 `ndf` の `plugin.json` を持つプラグインの根を作り、その `bin/ndf` を返す（`installed_entry` が選ぶ起動先）。"""
    manifest = identity.manifest_path(root)
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"name": "ndf", "version": root.name}), encoding="utf-8")
    return identity.entrypoint(root)


@pytest.fixture
def plugin_entry():
    """プラグインの根を受け、`plugin.json` を書いて `bin/ndf` を返す関数（バージョンは根のディレクトリの名前）。"""
    return _plugin_entry


def _refuse(what):
    def refuse(*_a, **_k):
        raise AssertionError(f"{what} を呼んだ（待たず、子のプロセスも起動しないテスト）")

    return refuse


@pytest.fixture
def no_wait_no_child(monkeypatch):
    """本物の時間の待ちと子のプロセスの起動を、呼ばれたら落ちる偽にする。"""
    # DBOS が使う croniter は、初めて読み込むときに子のプロセス（`file`）を起動する。偽にする前に読み込んでおく
    durable._load()

    monkeypatch.setattr(time, "sleep", _refuse("time.sleep"))
    monkeypatch.setattr(subprocess, "Popen", _refuse("subprocess.Popen"))


@pytest.fixture
def detached(monkeypatch):
    """`start` が切り離して起動する `lanes keep` の呼び出し（起動せずに記録する）。"""
    calls = []
    monkeypatch.setattr(plan_run, "record_dir", lambda cwd, plan: cwd / ".record" / plan)
    monkeypatch.setattr(keep, "save_start", lambda record, cwd, environ: None)
    monkeypatch.setattr(keep, "alive", lambda record: False)
    monkeypatch.setattr(keep, "ensure", lambda where, plan, view, environ: ("idle", None))
    monkeypatch.setattr(keep, "detach", lambda name, cwd, env: calls.append((name, cwd)) or 4242)
    return calls


@pytest.fixture
def no_lock_wait(monkeypatch):
    """書き込みの排他を待つ SQLite の接続の待ちを 0 にする（`busy_timeout=0`）。読むだけの経路が `BEGIN IMMEDIATE` に戻る回帰を、
    既定の `busy_timeout` まで待たずに `store_busy` で落とす。"""
    real = store._sqlite_engine

    def engine(path, until=None):
        made = real(path, until)

        @sa_event.listens_for(made, "connect")
        def _no_wait(dbapi_conn, _record):
            dbapi_conn.execute("PRAGMA busy_timeout=0")

        return made

    monkeypatch.setattr(store, "_sqlite_engine", engine)


@pytest.fixture
def no_git(tmp_path, monkeypatch, detached, no_wait_no_child):
    """Git も `ndf relay ls` も子のプロセスで打たない作業ディレクトリ（`git init` しない）。保存先とリポジトリの識別を固定の値にし、
    生死の材料をラッパーの無い一覧にする。待ちと子のプロセスの起動は、呼ばれたら落ちる偽にする。"""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    root = tmp_path / "store"
    monkeypatch.setattr(command, "store_root_of", lambda _cwd: root)
    monkeypatch.setattr(command, "repo_id", lambda _cwd: "https://example.invalid/o/work")
    # 一覧の設定は主の作業ディレクトリ（git で求める）から読む。この作業ディレクトリは `git init` しないので、その場所を主とする
    monkeypatch.setattr(merge_sync, "main_worktree_of", lambda cwd: cwd)

    def probes(repo, name):
        return liveness.Probes(functools.partial(launch.wrapper_name, repo, name), lambda: {}, lambda _sid: None)

    monkeypatch.setattr(plan_run, "probes", probes)
    yield work
    durable.release_store(root)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """git で初めた空のリポジトリ（作業ディレクトリをそこへ移す）。終わったら保存先の共有のロックを放す。"""
    path = tmp_path / "work"
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.chdir(path)
    yield path
    durable.release_store(command.store_root_of(path))


@pytest.fixture
def st(repo):
    """`repo` のチェックアウトの保存先の SQLite のステートマシンの DB。保存先を用意してから開く（`ndf progress` のサブコマンドと同じ順）。"""
    root = durable.prepare_store(command.store_root_of(repo)).root
    with store.open_store(store.default_url(root), root) as opened:
        yield opened


@pytest.fixture
def root(tmp_path):
    """チェックアウトの保存先。終わったら `prepare_store` が持った共有のロックを放す。"""
    path = tmp_path / "repo" / ".git" / "ndf" / "state"
    path.mkdir(parents=True)
    yield path
    durable.release_store(path)


@pytest.fixture(params=["sqlite", "postgresql"])
def progress_url(request, root):
    """同じテストを SQLite と PostgreSQL の両方で流す接続先。"""
    if request.param == "sqlite":
        return store.default_url(root)
    return request.getfixturevalue("pg_url")


@pytest.fixture
def opened(progress_url, root):
    with store.open_store(progress_url, root) as st:
        yield st


@pytest.fixture
def conflicts(monkeypatch):
    """`store.append_events` を差し替える関数。先頭の `times` 回だけ `Conflict` を出してから元の関数へ渡し、`times` が
    None なら毎回出す。設定するたびに、その設定の呼出回数（`{"n": 回数}`）を新しく返す。"""
    real = store.append_events

    def arrange(times):
        calls = {"n": 0}

        def append_events(*a, **k):
            calls["n"] += 1
            if times is None or calls["n"] <= times:
                raise store.Conflict("ぶつかった")
            return real(*a, **k)

        monkeypatch.setattr(store, "append_events", append_events)
        return calls

    return arrange


@pytest.fixture
def refused():
    """断られる操作の理由を返す関数。トランザクションの内側で `fn(conn)` を打ち、`Refused` がトランザクションの外へ
    伝わって（書いた分を戻して）から捕まえる。"""

    def run(st, fn):
        with pytest.raises(model.Refused) as got, store.transaction(st) as conn:
            fn(conn)
        return got.value.reason

    return run


class _Lane:
    machine_id = "lane:a"


class _View:
    lanes = {"a": _Lane()}


class _Row:
    key = "r1"
    input = {"kind": "sprint", "issues": [1]}


@pytest.fixture
def fake_launch_lane(monkeypatch, tmp_path):
    """`run.launch_lane` の読み取り（接続・最初の入力・レーンの一覧・稼働中のレーン）を偽にし、`installed_entry`・`replace`・
    ラッパーの一覧（`seen["table"]`）の呼び出しを数える関数。`record(seat)` が `seen["replace"]` に足す値を決める。返す
    `launch_with(how, *results, cap)` は上限を `cap` にし、`replace` が `results` を順に返すようにしてから、レーン a の作業 r1 を
    `how` で起動する。"""

    def arrange(record=lambda seat: seat):
        seen = {"table": {}, "replace": [], "ls": 0, "entry": 0}
        answers: list[dict] = []
        root = tmp_path / "cache" / "1.0.0"
        manifest = identity.manifest_path(root)
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"name": "ndf", "version": "1.0.0"}', encoding="utf-8")
        entry = identity.entrypoint(root)

        @contextmanager
        def conn(_spec):
            yield None

        def chosen(cwd):
            seen["entry"] += 1
            return entry

        def wrappers(run=None, activity=False):
            seen["ls"] += 1
            return seen["table"]

        def replace(repo, plan_name, lane_name, cwd, first, seat):
            seen["replace"].append(record(seat))
            return answers.pop(0)

        monkeypatch.setattr(plan_run, "_conn", conn)
        monkeypatch.setattr(plan_run, "first_input", lambda c, pid, act: "入力")
        monkeypatch.setattr(plan_run.lane, "read_view", lambda c, pid: (_View(), {"a": [_Row()]}))
        monkeypatch.setattr(plan_run.machine, "lanes_of", lambda view, rows: plan_run.machine.PlanLanes("plan:own", (("w-b", True),)))
        monkeypatch.setattr(launch, "installed_entry", chosen)
        monkeypatch.setattr(launch, "replace", replace)
        monkeypatch.setattr(launch, "wrappers", wrappers)
        spec = {
            "repo": "o/r",
            "plan": "p6",
            "cwd": str(tmp_path),
            "plan_id": "plan:own",
            "root": str(tmp_path / "store"),
            "url": f"sqlite:///{tmp_path}/state.db",
        }

        def launch_with(how, *results, cap):
            named_cap.write(identity.load().state_dir, cap)
            answers[:] = list(results)
            return plan_run.launch_lane.__wrapped__(spec, "a", "r1", how)

        return SimpleNamespace(launch_with=launch_with, seen=seen, entry=entry)

    return arrange


@pytest.fixture
def dbos_session(tmp_path):
    """耐久ワークフローを流す DBOS のセグメント（リトライの間隔はテストの設定で 0 秒）。"""
    root = tmp_path / "dbos"
    with durable.session(root, "test-5550-busy"):
        yield
    durable.release_store(root)
