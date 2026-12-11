"""管理先が Redmine のリポジトリの受け入れ条件の確認（#5418）。

キーを持たない worker の record は手元に残り、show と check がそれを数え、キーを持つ会話がチケットの本文へ書く。Redmine は偽物で、外へつながない。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fake_redmine import status
from tickets_world import World, joined, without_key

from ndf.contracts import result
from ndf.core import issue_body
from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import parse_doc
from ndf.core.tracker import WriteError
from ndf.domains.loop import acceptance
from ndf.domains.loop import cli as loop_cli
from ndf.domains.release import acceptance_prune, acceptance_record
from ndf.domains.records import requirements_cmd
from ndf.domains.tickets import read as tickets_read

RUN = "5d1c9e0a44b7"
PATH = "issues/7/requirements.md"
TEXT = "元の Issue: redmine#7\n\n## 受け入れ条件\n\n- [ ] 1 つ目\n- [ ] 2 つ目\n- [ ] 3 つ目\n"
DOC = parse_doc(PATH, TEXT.encode(), source="worktree", commit=None, repo="o/r")


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    w = joined(tmp_path, monkeypatch)
    w.fake.add(7, description="報告")
    monkeypatch.setattr(acceptance, "find_docs", lambda cwd, ns, base: {n: DOC for n in ns})
    monkeypatch.setattr(acceptance, "_hub", lambda cwd: pytest.fail("GitHub を読んだ"))
    monkeypatch.setattr("ndf.core.places.prepare_locks", lambda cwd: w.root / "locks")
    tickets_read.ticket(w.ctx, 7)  # コピーを置く（前景のコマンドが子を起動する前に読む）
    w.fake.requests.clear()
    return w


@pytest.fixture
def loop(world: World, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]) -> Callable[..., dict]:
    def run(*argv: str) -> dict[str, Any]:
        loop_cli.main(["--cwd", str(world.main), "acceptance", *argv])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == []
        return got

    return run


def _record(loop: Callable[..., dict], *argv: str) -> dict[str, Any]:
    return loop("record", "--issue", "7", "--run", RUN, "--criteria-digest", DOC.criteria_digest, *argv)


def _rows(world: World) -> dict[str, tuple[str, str]]:
    """チケットの本文の確認の表の行（条件のハッシュ値 → 区分と手段）。"""
    sections = issue_body.split_body(world.fake.issues[7]["description"]).sections
    table = inputs.read_tables(sections).get((RUN, PATH))
    return {r.version: (r.kind, r.means) for r in table.rows} if table is not None else {}


def test_a_worker_without_a_key_records_on_hand_and_check_counts_it(world, loop, monkeypatch) -> None:
    without_key(monkeypatch)
    got = _record(loop, "--pre-merge", "1=pytest a", "--pre-merge", "2=pytest b")
    assert got["status"] == "ok" and "手元に記録した" in got["summary"] and [i["name"] for i in got["items"]] == ["1", "2"]
    left = loop("check", "--issue", "7", "--run", RUN)
    assert left["status"] == "stopped" and [g["name"] for g in left["gaps"]] == ["3"]
    _record(loop, "--post-release", "3", "--pre-merge", "1=pytest c")
    assert loop("check", "--issue", "7", "--run", RUN)["status"] == "ok"
    shown = loop("show", "--issue", "7", "--run", RUN)["items"][0]["checks"]
    # 同じ条件の 2 回目の記録が残る
    assert [(c["number"], c["means"]) for c in shown] == [(1, "pytest c"), (2, "pytest b"), (3, "")]
    assert world.fake.requests == [] and _rows(world) == {}


def test_the_records_on_hand_hold_no_key_and_only_the_owner_reads_them(world, loop, monkeypatch) -> None:
    without_key(monkeypatch)
    _record(loop, "--pre-merge", "1=pytest a")
    path = tickets_read.pending_path(world.ctx, 7)
    assert path is not None and path.stat().st_mode & 0o777 == 0o600
    row = json.loads(path.read_text(encoding="utf-8"))
    assert set(row) == {"id", "run", "path", "criteria", "pre_merge", "post_release"} and "報告" not in json.dumps(row, ensure_ascii=False)


def test_a_session_with_a_key_writes_the_records_on_hand_first(world, loop, monkeypatch) -> None:
    with monkeypatch.context() as m:
        without_key(m)
        _record(loop, "--pre-merge", "1=worker")
    got = _record(loop, "--pre-merge", "2=会話")
    assert got["status"] == "ok" and [i["name"] for i in got["items"]] == ["1", "2"]
    assert _rows(world) == {DOC.criteria[0].digest: ("マージ前", "worker"), DOC.criteria[1].digest: ("マージ前", "会話")}
    assert acceptance.pending_records(world.main, 7) == [] and world.fake.issues[7]["description"].startswith("報告")


def test_reading_with_a_key_writes_the_records_on_hand_in_one_update(world, loop, monkeypatch) -> None:
    with monkeypatch.context() as m:
        without_key(m)
        _record(loop, "--pre-merge", "1=a")
        _record(loop, "--pre-merge", "2=b", "--post-release", "3")
    assert loop("check", "--issue", "7", "--run", RUN)["status"] == "ok"
    assert world.fake.count("PUT", r"/issues/7\.json") == 1 and len(_rows(world)) == 3
    assert loop("check", "--issue", "7", "--run", RUN)["status"] == "ok" and world.fake.count("PUT", r"/issues/7\.json") == 1


def _entry(number: int) -> acceptance.PendingRecord:
    return acceptance.PendingRecord(RUN, PATH, tuple(DOC.criteria), {number: f"test_{number}"}, ())


def test_a_record_added_while_flushing_stays_for_the_next_flush(world, monkeypatch) -> None:
    acceptance.save_pending(world.main, 7, _entry(1))
    rewrite = issue_body.rewrite

    def while_writing(*args: Any, **kw: Any) -> issue_body.Rewritten:
        got = rewrite(*args, **kw)
        acceptance.save_pending(world.main, 7, _entry(2))  # ロックを持ったままならここで待ち続ける
        return got

    with monkeypatch.context() as m:
        m.setattr(issue_body, "rewrite", while_writing)
        acceptance.flush_pending(world.main, 7)
    assert [e.pre_merge for e in acceptance.pending_records(world.main, 7)] == [{2: "test_2"}] and len(_rows(world)) == 1
    acceptance.flush_pending(world.main, 7)
    assert acceptance.pending_records(world.main, 7) == [] and len(_rows(world)) == 2


def test_a_failed_write_keeps_the_records_on_hand(world) -> None:
    acceptance.save_pending(world.main, 7, _entry(1))
    world.fake.rules.append((lambda r: r.method == "PUT", status(403)))
    with pytest.raises(WriteError):
        acceptance.flush_pending(world.main, 7)
    assert len(acceptance.pending_records(world.main, 7)) == 1


def test_the_record_reports_an_edit_it_overwrote(world, loop) -> None:
    def edited(request: httpx.Request) -> httpx.Response:
        world.fake.human_edit(7, "報告を直した", user=8)
        return world.fake.route(request, json.loads(request.content))

    world.fake.rules.append((lambda r: r.method == "PUT", edited))
    got = _record(loop, "--pre-merge", "1=a")
    assert got["status"] == "ok" and [(o["issue"], o["user_id"]) for o in got["outputs"]["overwritten"]] == [(7, 8)]
    assert "上書きした" in got["warnings"][0]


@pytest.mark.parametrize(("argv", "state"), [(("check",), "stopped"), (("show",), "ok"), (("check", "--criteria", "7:9"), "stopped")])
def test_reading_reports_an_edit_overwritten_by_the_records_on_hand(world, loop, argv: tuple[str, ...], state: str) -> None:
    def edited(request: httpx.Request) -> httpx.Response:
        world.fake.human_edit(7, "報告を直した", user=8)
        return world.fake.route(request, json.loads(request.content))

    acceptance.save_pending(world.main, 7, _entry(1))
    world.fake.rules.append((lambda r: r.method == "PUT", edited))
    digest = ("--criteria-digest", f"7:{DOC.criteria_digest}") if "--criteria" in argv else ()
    got = loop(argv[0], "--issue", "7", "--run", RUN, *argv[1:], *digest)
    assert got["status"] == state and [(o["issue"], o["user_id"]) for o in got["outputs"]["overwritten"]] == [(7, 8)]
    assert "上書きした" in got["warnings"][0]
    # 1 回の上書きは 1 回だけ伝える
    assert "warnings" not in loop("show", "--issue", "7", "--run", RUN)


def test_without_a_copy_the_worker_stops_and_names_the_command(world, loop, monkeypatch) -> None:
    without_key(monkeypatch)
    tickets_read.drop_copy(world.ctx, 7)
    got = loop("check", "--issue", "7", "--run", RUN)
    assert got["cause"]["kind"] == "precondition" and "ndf tickets show 7" in got["summary"]


# --- 確認の表の整理（残す表をチケットの注記に残す） ---


class _Hub:
    """GitHub のコメントを読み書きしたら落とす。"""

    repo = "o/r"

    def __getattr__(self, name: str) -> Any:
        pytest.fail(f"GitHub を呼んだ: {name}")


def _notes(world: World) -> list[Any]:
    found = (issue_body.decode_block(j["notes"]) for j in world.fake.issues[7]["journals"])
    return [b for b in found if b is not None and b.kind == acceptance_prune.NOTE_KIND]


def _prune(world: World) -> dict[str, Any]:
    return acceptance_prune.prune_one(acceptance_prune.table_place(world.main, _Hub()), issue_body.BodyLocks(world.main), 7, {}).item  # type: ignore[arg-type]


def test_prune_keeps_the_table_in_one_note_and_removes_it_from_the_body(world, loop, monkeypatch) -> None:
    _record(loop, "--pre-merge", "1=a")
    body = world.fake.issues[7]["description"]
    got = _prune(world)
    note = next(j for j in world.fake.issues[7]["journals"] if j["notes"])
    assert got["saved"] == [{"run": RUN, "path": PATH, "url": f"redmine#7#change-{note['id']}"}]
    assert got["removed"] == [{"run": RUN, "path": PATH}] and _rows(world) == {} and len(_notes(world)) == 1
    # 同じ表をもう一度残しても注記は増えない
    world.fake.issues[7]["description"] = body
    assert _prune(world)["saved"] == got["saved"] and len(_notes(world)) == 1
    # 内容の違う表は別の注記になる
    _record(loop, "--pre-merge", "1=b")
    assert _prune(world)["saved"] != got["saved"] and len(_notes(world)) == 2


def test_prune_does_not_trust_the_same_note_of_another_user(world, loop) -> None:
    _record(loop, "--pre-merge", "1=a")
    body = world.fake.issues[7]["description"]
    _prune(world)
    for journal in world.fake.issues[7]["journals"]:
        journal["user"] = {"id": 8}
    (world.ctx.state / "writes.jsonl").unlink()
    world.fake.issues[7]["description"] = body
    _prune(world)
    assert len(_notes(world)) == 2


def test_prune_keeps_the_table_when_the_note_cannot_be_written(world, loop) -> None:
    _record(loop, "--pre-merge", "1=a")
    world.fake.rules.append((lambda r: r.method == "PUT", status(403)))
    with pytest.raises(WriteError):
        _prune(world)
    assert len(_rows(world)) == 1 and _notes(world) == []


def test_the_prune_command_uses_the_tickets(world, loop, monkeypatch) -> None:
    _record(loop, "--pre-merge", "1=a")

    class FakeGit:
        def __init__(self, cwd: Any) -> None:
            self.cwd = Path(cwd)

        def toplevel(self) -> Path:
            return self.cwd

        def remote(self) -> str:
            return "origin"

        def remote_repo(self, remote: str | None = None) -> str:
            return "o/r"

    from ndf.domains.loop import acceptance_release

    monkeypatch.setattr(acceptance_release.git, "Git", FakeGit)
    monkeypatch.setattr(requirements_cmd, "hub_of", lambda repo: _Hub())
    monkeypatch.setattr(acceptance_record, "read_map", lambda *a: pytest.fail("記録を読んだ"))
    got = loop("prune", "--issue", "7", "--no-release")
    assert got["status"] == "ok" and got["items"][0]["saved"][0]["url"].startswith("redmine#7#change-")
    world.fake.rules.append((lambda r: r.method == "GET", status(500)))
    failed = loop("prune", "--issue", "7", "--no-release")
    assert failed["cause"]["kind"] == "incomplete" and failed["items"][0]["result"] == "failed"
