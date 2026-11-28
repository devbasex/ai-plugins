"""出したリリースのリクエストの記録・取り下げ・有効性の問い合わせ（#4520 の決定 9）。

ステートマシンの DB と外のオーガナイザーの保存先は本物で、作業（プラン）と GitHub は偽物にする。
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import merge_hub
import pytest
from plan_decls import REPO, decl, doc
from result_json import last_result

from ndf.core import durable
from ndf.progress import command, gate, lane, model, plan, run, store
from ndf.progress.gate import answering, asking, entry, finishing, release, requests, targets
from ndf.progress.plan import external

ISSUE = 4520
DESIGN = "設計"
DEPLOY = "デプロイ"
ISSUED = "request_issued"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lanes = _load("lanes")


@pytest.fixture
def env(repo, monkeypatch):
    values = lanes.values(repo, "sprint/s1")
    hub = merge_hub.MergeHub()
    e = run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=lambda r, cwd, work_dir, answer: lanes.ok_result(r, values),
        prepare=lambda r, work_dir, cwd: None,
        records=lambda cwd: lanes._NoRecords(),
        sleep=lambda s: None,
    )
    monkeypatch.setattr(finishing, "github_records", lambda cwd: lanes._NoRecords())
    monkeypatch.setattr(finishing, "shared_hub", lambda cwd: lambda: hub)
    monkeypatch.delenv("NDF_ORGANIZER_DIR", raising=False)
    return SimpleNamespace(env=e, hub=hub)


def _new(capsys, *extra: str) -> str:
    code = command.main(["new", "s1", "--mode", "standard", "--issues", str(ISSUE), *extra])
    out = last_result(capsys.readouterr().out)
    assert code == 0, out
    return out["metrics"]["machine_id"]


def _lane_sprint(st, capsys) -> tuple[str, str]:
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, doc(decl("a", [[ISSUE], [2]])), True)
        view, _ = lane.read_plan(conn, pid)
    tid = _new(capsys, "--parent", view.lanes["a"].machine_id)
    with store.transaction(st) as conn:
        lane.start_row(conn, pid, "a", "r1", tid)
    return pid, tid


def _at_release(st, tid, repo, env):
    """設計を承認し、リリース承認ゲートの待ちまで流してその質問を返す。"""
    assert lanes.turn(st, tid, repo, env.env)["status"] == "gate"
    lanes.answer(st, tid, DESIGN, "approved", "承認する")
    assert lanes.turn(st, tid, repo, env.env)["status"] == "gate"
    q = gate.waiting(run.read(st, tid))
    assert q is not None and q.gate == "release"
    return q


def _organizer(tmp_path: Path, name: str = "org") -> dict:
    return {"NDF_ORGANIZER_DIR": str(tmp_path / name), "NDF_ORGANIZER_LANE": "a", "NDF_VERSION": "11.0.0"}


def _send(st, tid, q, env: dict) -> dict | None:
    return gate.request_release(st, run.read(st, tid), q, env)


def _issued(st, tid) -> list[dict]:
    return [e.draft.payload for e in run.read(st, tid).events if e.draft.kind == ISSUED]


def _present(st, q, target) -> None:
    path = asking.presented_path(st.root, q)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(target.as_dict()))


def _retry(capsys, tid: str, stage: str = DESIGN, later: str = "reopen") -> dict:
    finishing.main(["retry", tid, stage, "--reason", "変更を求められた", "--later", later])
    return last_result(capsys.readouterr().out)


def _status(capsys, tid: str, ident: str) -> dict:
    finishing.main(["request-status", tid, ident])
    return last_result(capsys.readouterr().out)


def _warned(out: dict, *needles: str) -> bool:
    return any(all(n in w for n in needles) for w in out.get("warnings", []))


def test_a_file_request_is_recorded_before_and_after_it_is_written(repo, st, env, capsys, tmp_path):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    anchor = gate.waiting(run.read(st, tid)).id

    sent = _send(st, tid, q, _organizer(tmp_path))
    _send(st, tid, q, _organizer(tmp_path))

    got = _issued(st, tid)
    assert [(p["sink"], p["created"]) for p in got] == [("file", False), ("file", True)]
    body = json.loads(Path(sent["path"]).read_text())
    assert all(p["path"] == sent["path"] and p["id"] == sent["id"] and p["stage"] == DEPLOY and p["gate_id"] == q.id for p in got)
    assert {**got[-1]["body"], "at": None} == {**body, "at": None}
    # 記録は工程の行の事象でないので、質問は変わらない
    assert gate.waiting(run.read(st, tid)).id == anchor


def test_a_request_outside_a_lane_and_organizer_is_recorded_without_a_sink(repo, st, env, capsys):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    assert _send(st, tid, q, {}) is None
    assert [(p["sink"], p["path"]) for p in _issued(st, tid)] == [("none", None)]


def test_reopening_removes_the_request_files_of_every_destination(repo, st, env, capsys, tmp_path):
    """打った側に `NDF_ORGANIZER_DIR` が無くても、記録にある発行先をすべて消す。"""
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    paths = [Path(_send(st, tid, q, _organizer(tmp_path, name))["path"]) for name in ("org1", "org2")]

    out = _retry(capsys, tid)

    assert out["status"] == "ok", out
    assert not any(p.exists() for p in paths)
    assert not _warned(out, "リクエスト")


def test_keeping_the_later_stages_leaves_their_request(repo, st, env, capsys, tmp_path):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    path = Path(_send(st, tid, q, _organizer(tmp_path))["path"])

    assert _retry(capsys, tid, later="keep")["status"] == "ok"

    assert path.exists()


@pytest.mark.parametrize("case", ["copied_before", "rewritten", "collected", "put_back"])
def test_reopening_leaves_files_it_cannot_prove_it_wrote(repo, st, env, capsys, tmp_path, case):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    organizer = _organizer(tmp_path)
    if case == "copied_before":
        # 出す前から同じ中身のファイルがあれば、NDF が作った記録は残らない
        body = external.request_body(release._request_fields(run.read(st, tid), q, "a"), "11.0.0")
        external.write_request(Path(organizer["NDF_ORGANIZER_DIR"]), body)
    sent = _send(st, tid, q, organizer)
    path = Path(sent["path"])
    if case == "rewritten":
        path.write_text(json.dumps({**json.loads(path.read_text()), "lane": "z"}))
    elif case == "collected":
        path.unlink()
    elif case == "put_back":
        # 回収された後に、同じ中身の別のファイルが同じパスへ置かれた
        copy = path.with_name("copy.json")
        copy.write_bytes(path.read_bytes())
        copy.replace(path)
    held = path.read_text() if path.exists() else None

    out = _retry(capsys, tid)

    assert out["status"] == "ok", out
    assert (path.read_text() if path.exists() else None) == held
    assert _warned(out, sent["id"], str(path)), out


@pytest.mark.parametrize("kept", ["readable", "broken", "unwritable"])
def test_a_request_whose_created_record_failed_is_returned_and_withdrawn(repo, st, env, capsys, tmp_path, monkeypatch, kept):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    real = release.requests.record_issued

    def fail_created(*args, **kwargs):
        if kwargs.get("created"):
            raise store.Conflict("ぶつかった")
        real(*args, **kwargs)

    def unwritable(*_args):
        raise OSError("書けない")

    monkeypatch.setattr(release.requests, "record_issued", fail_created)
    if kept == "unwritable":
        monkeypatch.setattr(release.requests, "keep_created", unwritable)
    sent = _send(st, tid, q, _organizer(tmp_path))
    assert sent["kind"] == "file" and any(sent["path"] in w for w in st.warnings)
    left = list(run.work_root(st.root, tid).rglob("*" + requests.CREATED_SUFFIX))
    assert len(left) == (0 if kept == "unwritable" else 1)
    if kept == "broken":
        left[0].write_text("{")

    out = _retry(capsys, tid)

    assert out["status"] == "ok", out
    assert Path(sent["path"]).exists() is (kept != "readable")
    assert _warned(out, sent["id"], sent["path"]) is (kept != "readable"), out
    assert not any(p.exists() for p in left)


def _fail_created(monkeypatch) -> None:
    """作成の記録（`created`）の追記だけを失敗させる。"""
    real = release.requests.record_issued

    def record(*args, **kwargs):
        if kwargs.get("created"):
            raise store.Conflict("ぶつかった")
        real(*args, **kwargs)

    monkeypatch.setattr(release.requests, "record_issued", record)


def test_a_reissued_request_is_matched_with_the_body_kept_with_its_identity(repo, st, env, capsys, tmp_path, monkeypatch):
    """回収の後に NDF のバージョンが変わって再発行し、追記に失敗しても、開き直しで取り下げる。"""
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    organizer = _organizer(tmp_path)
    path = Path(_send(st, tid, q, organizer)["path"])
    path.unlink()
    _fail_created(monkeypatch)
    _send(st, tid, q, {**organizer, "NDF_VERSION": "11.0.1"})

    out = _retry(capsys, tid)

    assert out["status"] == "ok", out
    assert not path.exists()


def test_a_created_record_that_cannot_be_removed_only_warns(repo, st, env, capsys, tmp_path, monkeypatch):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    _fail_created(monkeypatch)
    path = Path(_send(st, tid, q, _organizer(tmp_path))["path"])
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name.endswith(requests.CREATED_SUFFIX):
            raise PermissionError("消せない")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)

    out = _retry(capsys, tid)

    assert out["status"] == "ok", out
    assert not path.exists()
    assert _warned(out, "作成の記録のファイルを消せなかった", requests.CREATED_SUFFIX), out


@pytest.mark.parametrize(
    "kept",
    ['{"body": null, "identity": {}}', '{"body": [], "identity": {}}', '{"body": {}, "identity": 1}', "[]"],
)
def test_a_misshaped_created_record_is_not_used_as_proof(tmp_path, kept):
    path = tmp_path / "request.json"
    path.write_text("{}")
    record = requests._created_path(tmp_path, "r1", path)
    record.parent.mkdir(parents=True)
    record.write_text(kept)

    warnings = requests.withdraw_files([requests.Issued(DEPLOY, "r1", path, {}, False)], tmp_path)

    assert path.exists() and any(str(path) in w for w in warnings)


def test_a_file_put_at_the_path_after_the_check_is_not_removed(tmp_path, monkeypatch):
    path = tmp_path / "request.json"
    path.write_text("{}")
    record = requests.Issued(DEPLOY, "r1", path, {}, True, external.file_identity(path))
    real = Path.rename

    def rename(self, target):
        if self == path:
            # 確かめた後、移す直前に、別のファイルが同じパスへ置かれた
            other = tmp_path / "other.json"
            other.write_text("利用者のファイル")
            other.replace(path)
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)

    warnings = requests.withdraw_files([record], tmp_path / "state")

    assert path.read_text() == "利用者のファイル" and any(str(path) in w for w in warnings)
    assert [p.name for p in tmp_path.iterdir()] == [path.name]


def test_a_file_that_cannot_be_put_back_stops_the_reopen_until_the_path_is_free(tmp_path):
    """移した先の違うファイルは、元のパスを上書きせずに残し、空いてから戻す。"""
    path = tmp_path / "request.json"
    path.write_text("後から置いたファイル")
    aside = tmp_path / f"{requests.ASIDE_PREFIX}{path.name}-x"
    aside.mkdir()
    (aside / path.name).write_text("移したファイル")
    record = requests.Issued(DEPLOY, "r1", path, {}, False)

    with pytest.raises(model.Refused, match=aside.name):
        requests.withdraw_files([record], tmp_path / "state")
    assert path.read_text() == "後から置いたファイル" and (aside / path.name).read_text() == "移したファイル"

    path.unlink()
    requests.withdraw_files([record], tmp_path / "state")

    assert path.read_text() == "移したファイル" and not aside.exists()


def test_a_regular_file_named_like_the_aside_directory_is_left(tmp_path):
    path = tmp_path / "request.json"
    other = tmp_path / f"{requests.ASIDE_PREFIX}{path.name}-x"
    other.write_text("利用者のファイル")

    warnings = requests.withdraw_files([requests.Issued(DEPLOY, "r1", path, {}, False)], tmp_path / "state")

    assert other.read_text() == "利用者のファイル" and any(str(path) in w for w in warnings)


@pytest.mark.parametrize("stop", [PermissionError, KeyboardInterrupt])
def test_a_moved_request_is_removed_by_the_next_reopen(tmp_path, monkeypatch, stop):
    """移した後に削除できないか止まったファイルは、打ち直しで消し、一時ディレクトリも残さない。"""
    folder = tmp_path / "requests"
    folder.mkdir()
    path = folder / "request.json"
    path.write_text("{}")
    record = requests.Issued(DEPLOY, "r1", path, {}, True, external.file_identity(path))
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self.parent.name.startswith(requests.ASIDE_PREFIX):
            raise stop("消せない")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    expected = model.Refused if stop is PermissionError else KeyboardInterrupt
    with pytest.raises(expected):
        requests.withdraw_files([record], tmp_path / "state")
    assert len(list(folder.glob(f"{requests.ASIDE_PREFIX}*/{path.name}"))) == 1

    monkeypatch.setattr(Path, "unlink", real)

    assert requests.withdraw_files([record], tmp_path / "state") == []
    assert list(folder.iterdir()) == []


def test_a_request_file_that_cannot_be_removed_stops_the_reopen(repo, st, env, capsys, tmp_path, monkeypatch):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    path = Path(_send(st, tid, q, _organizer(tmp_path))["path"])
    before = run.read(st, tid).events
    real = Path.rename

    def rename(self, target):
        if self == path:
            raise PermissionError("消せない")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    out = _retry(capsys, tid)
    assert out["cause"]["kind"] == "refused" and str(path) in out["cause"]["detail"], out
    assert run.read(st, tid).events == before

    monkeypatch.setattr(Path, "rename", real)
    assert _retry(capsys, tid)["status"] == "ok"
    assert not path.exists()


def test_reopening_closes_the_open_request_on_the_plan(repo, st, env, capsys):
    pid, tid = _lane_sprint(st, capsys)
    q = _at_release(st, tid, repo, env)
    sent = _send(st, tid, q, {})
    assert [p["sink"] for p in _issued(st, tid)] == ["plan"]

    out = _retry(capsys, tid)

    assert out["status"] == "ok", out
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
    assert view.requests[sent["request"]].closed is not None
    assert not _warned(out, "リクエスト")


def test_a_change_request_on_an_earlier_stage_withdraws_the_release_request(repo, st, env, capsys, tmp_path, monkeypatch):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    path = Path(_send(st, tid, q, _organizer(tmp_path))["path"])
    monkeypatch.setattr(answering, "check_stage_pr", lambda *a: None)
    off = asking.off_wait_question(run.read(st, tid), DESIGN, pr=None)
    # `ndf progress question` が提示した設計 PR を置く
    shown = gate.Target(head="d1", base="main", repo="o/r", pr=7, presentation="p1")
    _present(st, off, shown)
    notes = tmp_path / "notes.md"
    notes.write_text("直す\n")

    out = gate.answer(st, tid, gate.Answer(off.id, "request_changes", "直す", "human:reviewer", "k-change", notes, seen=shown))

    assert out["status"] == "ok" and DEPLOY in [i["stage"] for i in out["items"]], out
    assert not path.exists()


def test_a_request_from_before_the_record_is_left_and_reported(repo, st, env, capsys, tmp_path, monkeypatch):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    organizer = _organizer(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(release.requests, "record_issued", lambda *a, **k: None)
        sent = _send(st, tid, q, organizer)
    monkeypatch.setenv("NDF_ORGANIZER_DIR", organizer["NDF_ORGANIZER_DIR"])

    out = _retry(capsys, tid)

    assert out["status"] == "ok", out
    assert Path(sent["path"]).exists()
    assert _warned(out, sent["id"], "発行先の記録が無い", sent["path"]), out


def test_request_status_is_true_only_for_the_id_of_the_current_question(repo, st, env, capsys, tmp_path, monkeypatch):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    # 記録の無い改修前のリクエストも、今の質問のものなら真
    with monkeypatch.context() as m:
        m.setattr(release.requests, "record_issued", lambda *a, **k: None)
        first = _send(st, tid, q, _organizer(tmp_path))
    before = run.read(st, tid).events
    out = _status(capsys, tid, first["id"])
    assert out["status"] == "ok" and out["metrics"]["valid"] is True, out
    assert run.read(st, tid).events == before
    assert _status(capsys, tid, "lane-release-other")["metrics"]["valid"] is False
    # 資料を出し直した後は、前の ID は偽
    shown = gate.Target(head="h2", base="main", repo="o/r", pr=8, presentation="p2")
    _present(st, q, shown)
    assert _status(capsys, tid, first["id"])["metrics"]["valid"] is False
    current = requests.current_request(run.read(st, tid), st.root)
    assert current != first["id"] and _status(capsys, tid, current)["metrics"]["valid"] is True


def test_request_status_is_false_after_the_reopen_even_when_the_file_remains(repo, st, env, capsys, tmp_path):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    sent = _send(st, tid, q, _organizer(tmp_path))
    path = Path(sent["path"])
    path.write_text(json.dumps({**json.loads(path.read_text()), "lane": "z"}))

    assert _retry(capsys, tid)["status"] == "ok"

    assert path.exists()
    assert _status(capsys, tid, sent["id"])["metrics"]["valid"] is False


def test_request_status_does_not_read_github(repo, st, env, capsys, monkeypatch):
    """GitHub を読まない。"""
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    monkeypatch.setattr(targets.TargetReader, "read", lambda *a, **k: pytest.fail("GitHub を読んだ"))
    assert _status(capsys, tid, gate.request_id(q))["metrics"]["valid"] is True
    assert env.hub.calls == []


def test_an_answer_without_a_trail_also_reports_a_request_from_before_the_record(repo, st, env, capsys, tmp_path, monkeypatch):
    """証跡を書かない回答（対象の結び付かない質問）の開き直しでも、記録の無いリクエストを知らせる。"""
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    with monkeypatch.context() as m:
        m.setattr(release.requests, "record_issued", lambda *a, **k: None)
        sent = _send(st, tid, q, _organizer(tmp_path))
    monkeypatch.setattr(answering, "check_stage_pr", lambda *a: None)
    monkeypatch.setattr(asking.approval_decide, "target_pr", lambda *a: None)
    off = asking.off_wait_question(run.read(st, tid), DESIGN, pr=None)
    notes = tmp_path / "notes.md"
    notes.write_text("直す\n")

    out = gate.answer(st, tid, gate.Answer(off.id, "request_changes", "直す", "human:reviewer", "k-bare", notes))

    assert out["status"] == "ok" and _warned(out, sent["id"], "発行先の記録が無い"), out


def test_a_question_read_before_the_reopen_is_not_issued(repo, st, env, capsys, tmp_path):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    organizer = _organizer(tmp_path)
    assert _retry(capsys, tid)["status"] == "ok"

    assert _send(st, tid, q, organizer) is None

    assert _issued(st, tid) == []
    assert not Path(organizer["NDF_ORGANIZER_DIR"]).exists()


def test_records_from_before_the_reopen_are_not_withdrawn_again(repo, st, env, capsys, tmp_path):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    _send(st, tid, q, _organizer(tmp_path))
    assert requests.issued(run.read(st, tid), [DEPLOY])

    assert _retry(capsys, tid)["status"] == "ok"

    assert requests.issued(run.read(st, tid), [DEPLOY]) == []


@pytest.mark.parametrize("left", [None, "old.txt"], ids=["missing", "legacy"])
def test_request_status_stops_without_writing_when_the_store_is_not_ready(repo, capsys, monkeypatch, tmp_path, left):
    """照会は保存先を作らず、旧い形の保存先を退避しない。"""
    root = tmp_path / "common" / "ndf" / "state"
    monkeypatch.setattr(command, "store_root_of", lambda cwd: root)
    if left is not None:
        root.mkdir(parents=True)
        (root / left).write_text("旧い保存先")

    out = _status(capsys, "sprint:none", "lane-release-other")

    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition", out
    if left is None:
        assert not root.exists()
    else:
        assert [p.name for p in root.parent.iterdir()] == ["state"] and [p.name for p in root.iterdir()] == [left]


def test_request_status_opens_the_store_without_preparing_it(repo, st, env, capsys, monkeypatch):
    """用意の済んだ保存先でも、用意・検査・バックアップをする経路（`open_store`）を通らない。"""
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    monkeypatch.setattr(durable, "prepare_store", lambda *a, **k: pytest.fail("保存先を用意した"))
    monkeypatch.setattr(store, "open_store", lambda *a, **k: pytest.fail("DB を用意して開いた"))

    out = _status(capsys, tid, gate.request_id(q))

    assert out["status"] == "ok" and out["metrics"]["valid"] is True, out


def _show(st, tid, repo, env, monkeypatch, how: str) -> dict:
    """リリース承認の待ちを、自動の流れの表示（`present`）か `ndf progress question` で出し直す。"""

    def observe(_q, material=True):
        return gate.Target()

    if how == "question":
        monkeypatch.setattr(finishing, "github_observe", lambda *a: observe)
        return finishing.ask_question(st, tid, DEPLOY, None, repo)
    return entry.present(st, tid, repo, run.advance(st, tid, repo, env.env), observe)


@pytest.mark.parametrize("how", ["present", "question"])
def test_the_presentation_is_written_under_the_lock_that_issues_the_request(repo, st, env, capsys, monkeypatch, how):
    tid = _new(capsys)
    _at_release(st, tid, repo, env)
    real = asking.show_question
    held = []

    def show(*args, **kwargs):
        with pytest.raises(model.Refused), store.approval_lock(st, tid):
            pass
        held.append(True)
        return real(*args, **kwargs)

    monkeypatch.setattr(asking, "show_question", show)

    _show(st, tid, repo, env, monkeypatch, how)

    assert held == [True]


@pytest.mark.parametrize(("how", "again"), [("present", "next"), ("question", "question")])
def test_a_busy_lock_writes_nothing_and_points_to_the_command_to_run_again(repo, st, env, capsys, monkeypatch, how, again):
    tid = _new(capsys)
    _at_release(st, tid, repo, env)

    @contextlib.contextmanager
    def busy(*_args):
        raise model.Refused("回答か開き直しを書いている")
        yield

    monkeypatch.setattr(store, "approval_lock", busy)
    monkeypatch.setattr(asking, "show_question", lambda *a, **k: pytest.fail("提示を書いた"))

    out = _show(st, tid, repo, env, monkeypatch, how)

    assert out["status"] == "ok" and out["next"]["argv"][1:4] == ["progress", again, tid], out


def test_a_presentation_made_while_reading_the_target_is_not_overwritten(repo, st, env, capsys):
    tid = _new(capsys)
    q = _at_release(st, tid, repo, env)
    newer = gate.Target(head="h2", base="main", repo="o/r", pr=8, presentation="p2")

    def observe(_q, material=True):
        _present(st, q, newer)  # 読んでいる間に、別の呼び出しが提示し終える
        return gate.Target(head="h1", base="main", repo="o/r", pr=8)

    out = entry.present(st, tid, repo, run.advance(st, tid, repo, env.env), observe)

    assert out["next"]["argv"][1:4] == ["progress", "next", tid], out
    assert asking.read_presented(st.root, q) == newer


def test_a_reopen_made_while_reading_the_target_stops_the_presentation(repo, st, env, capsys, monkeypatch):
    tid = _new(capsys)
    _at_release(st, tid, repo, env)
    waiting = run.advance(st, tid, repo, env.env)
    monkeypatch.setattr(asking, "show_question", lambda *a, **k: pytest.fail("提示を書いた"))

    def observe(_q, material=True):
        assert _retry(capsys, tid)["status"] == "ok"  # 読んでいる間に、別の呼び出しが開き直しを確定する
        return gate.Target(head="h1", base="main", repo="o/r", pr=8)

    out = entry.present(st, tid, repo, waiting, observe)

    assert out["next"]["argv"][1:4] == ["progress", "next", tid], out


def test_the_command_to_run_again_keeps_the_target_checkout(tmp_path):
    out = asking.busy_result("sprint:x", tmp_path, "next", "sprint:x")

    assert out["next"]["argv"][1:] == ["progress", "next", "sprint:x", "--cwd", str(tmp_path)]


def test_a_reread_that_meets_a_busy_lock_points_to_wait(repo, st, env, capsys, monkeypatch):
    """読み手役のステップは済んでいるので、`reread` の打ち直しは案内しない。"""
    tid = _new(capsys)
    _at_release(st, tid, repo, env)
    waiting = run.advance(st, tid, repo, env.env)
    monkeypatch.setattr(entry, "reread", lambda *a: waiting)

    @contextlib.contextmanager
    def busy(*_args):
        raise model.Refused("回答か開き直しを書いている")
        yield

    monkeypatch.setattr(store, "approval_lock", busy)

    out = entry._cmd_reread(SimpleNamespace(machine_id=tid), repo, st, lambda _q, material=True: gate.Target())

    assert out["next"]["argv"][1:4] == ["progress", "wait", tid], out


def test_a_wait_that_meets_a_busy_lock_keeps_its_timeout(repo, st, env, capsys, monkeypatch):
    tid = _new(capsys)
    _at_release(st, tid, repo, env)
    waiting = run.advance(st, tid, repo, env.env)
    monkeypatch.setitem(run.COMMANDS, "wait", lambda *a: waiting)

    @contextlib.contextmanager
    def busy(*_args):
        raise model.Refused("回答か開き直しを書いている")
        yield

    monkeypatch.setattr(store, "approval_lock", busy)
    a = SimpleNamespace(action="wait", machine_id=tid, timeout=5.0)

    out = entry._progress(a, repo, st, lambda _q, material=True: gate.Target())

    assert out["next"]["argv"][1:] == ["progress", "wait", tid, "--timeout", "5.0"], out
