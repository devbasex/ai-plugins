"""この変更より前に作ったスプリントへの、チェックアウトの識別の書き足し（`ndf.progress.run._drive`。#5300 の決定 5、Task 7）。

識別の無いスプリントには、`next`・`work` のエントリポイントが、進捗の保存先がこのチェックアウトの既定の SQLite のときだけ書き足す。
共有の保存先（`NDF_PROGRESS_DB`）では、元のチェックアウトを示す記録が無いので書き足さない。
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest
import sqlalchemy as sa

from ndf.core import places
from ndf.domains.records import issues_ask
from ndf.progress import command, run, store

pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")

SPEC = "docs/specifications/x.md"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """リモートのある git のリポジトリ（作業ディレクトリをそこへ移す）。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    path = tmp_path / "r"
    path.mkdir()
    git_sandbox.sh(path, "init", "-q", "-b", "main")
    git_sandbox.sh(path, "remote", "add", "origin", "https://github.com/o/r.git")
    (path / "README.md").write_text("x\n", encoding="utf-8")
    git_sandbox.sh(path, "add", "-A")
    git_sandbox.sh(path, "commit", "-qm", "root", identity=True)
    monkeypatch.chdir(path)
    monkeypatch.delenv("NDF_MACHINE_ID", raising=False)
    places.forget()
    yield path
    places.forget()


@pytest.fixture
def env() -> SimpleNamespace:
    launched: list[str] = []
    e = run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: launched.append(tid),
        prepare=lambda r, work_dir, cwd: None,
        sleep=lambda _s: None,
    )
    return SimpleNamespace(env=e, launched=launched)


def _sprint(capsys: pytest.CaptureFixture[str], last_result: Any) -> str:
    assert command.main(["new", "s1", "--mode", "light", "--issues", "5300"]) == 0
    return last_result(capsys.readouterr().out)["metrics"]["machine_id"]


def _opened(url: str, root: Path) -> store.Store:
    return store.open_existing(url, root)


def _drop_checkout(st: store.Store, machine_id: str) -> None:
    """この変更より前に作ったスプリントを模す（定義の文脈からチェックアウトの識別を外す）。"""
    with store.transaction(st) as conn:
        rev, saved = store.read_definition(conn, machine_id)
        saved = {**saved, "context": {k: v for k, v in saved["context"].items() if k != places.CONTEXT_CHECKOUT}}
        where = (store.DEFINITIONS.c.machine_id == machine_id, store.DEFINITIONS.c.rev == rev)
        conn.execute(sa.update(store.DEFINITIONS).where(*where).values(definition=saved))


def _checkout_of(st: store.Store, machine_id: str) -> Any:
    return run.read(st, machine_id).context().get(places.CONTEXT_CHECKOUT)


@pytest.fixture
def tid(repo: Path, capsys: pytest.CaptureFixture[str], last_result: Any) -> str:
    return _sprint(capsys, last_result)


@pytest.fixture
def default_store(repo: Path, tid: str) -> Iterator[store.Store]:
    state = places.prepare(places.STATE, repo)
    with _opened(store.default_url(state), state) as opened:
        yield opened


def test_next_writes_the_checkout_id_into_an_older_sprint_on_the_default_sqlite(repo, env, tid, default_store):
    _drop_checkout(default_store, tid)
    assert _checkout_of(default_store, tid) is None

    run.advance(default_store, tid, repo, env.env)

    assert _checkout_of(default_store, tid) == places.read_checkout_id(repo)


def test_next_keeps_a_checkout_id_that_is_already_recorded(repo, env, tid, default_store):
    recorded = _checkout_of(default_store, tid)
    (repo / ".ndf" / "var" / "checkout-id").write_text("f" * 32 + "\n", encoding="utf-8")
    before = len(run.read(default_store, tid).events)

    run.advance(default_store, tid, repo, env.env)

    assert _checkout_of(default_store, tid) == recorded
    added = run.read(default_store, tid).events[before:]
    assert not [e for e in added if places.CONTEXT_CHECKOUT in (e.draft.payload or {}).get("outputs", {})]


def test_next_does_not_write_the_checkout_id_on_a_shared_store(repo, env, capsys, last_result, tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir()
    url = f"sqlite:///{shared / 'progress.sqlite'}"
    monkeypatch.setenv("NDF_PROGRESS_DB", url)
    tid = _sprint(capsys, last_result)
    state = places.prepare(places.STATE, repo)
    with _opened(url, state) as st:
        _drop_checkout(st, tid)

        run.advance(st, tid, repo, env.env)

        assert _checkout_of(st, tid) is None


@pytest.mark.parametrize("outside", [False, True])
def test_next_does_not_write_the_checkout_id_from_a_place_that_is_not_the_store_checkout(repo, env, tid, default_store, tmp_path, outside):
    """保存先が動かしている場所のチェックアウトのものでなければ書き足さない（別の clone と、Git の外）。"""
    other = tmp_path / "other"
    other.mkdir()
    if not outside:
        git_sandbox.sh(other, "init", "-q", "-b", "main")
    _drop_checkout(default_store, tid)

    run.advance(default_store, tid, other, env.env)

    assert _checkout_of(default_store, tid) is None


def test_propose_passes_the_precondition_after_next_wrote_the_checkout_id(repo, env, tid, default_store):
    _drop_checkout(default_store, tid)
    rel = "issues/7/memo.md"
    (repo / rel).parent.mkdir(parents=True)
    (repo / rel).write_text("memo\n", encoding="utf-8")
    req = issues_ask.Proposal("cleanup", [rel], {rel: SPEC}, {rel: f"commit:{'1' * 40},blob:{'b' * 40}"}, tid, None)

    class Hub:
        def aliased_partial(self, selections: dict[str, str]) -> tuple[dict[str, Any], list[Any]]:
            return {k: _answer(v) for k, v in selections.items()}, []

    def _answer(_sel: str) -> Any:  # 確定仕様の 1 行 1 つのエイリアス（最新の blob・履歴・渡したコミットの blob）
        blob = {"oid": "b" * 40}
        return {"target": {"file": blob}, "compare": {"status": "BEHIND"}, "at": {"object": blob}}

    before = issues_ask.propose_list(default_store, repo, req, hub=lambda _repo: Hub())  # type: ignore[arg-type,return-value]
    assert (before["status"], before["cause"]["kind"]) == ("stopped", "precondition")

    run.advance(default_store, tid, repo, env.env)

    after = issues_ask.propose_list(default_store, repo, req, hub=lambda _repo: Hub())  # type: ignore[arg-type,return-value]
    assert after["status"] == "ok", after
