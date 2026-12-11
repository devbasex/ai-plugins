"""続きの起動の最初の入力（起動先を選び、`/goal` コマンドの行を付ける）。

`launch_lane` の回答の後の続き（`resume`）と、返送の起動し直し（`_relaunch`）は、同じレーン・同じ行・同じ本文なら同じ入力を
同じ起動先で打つ。組めなければ打たずに失敗を返し、`launch_lane` だけが、もう一度起動しないことを表す `final` を付ける。
`launch.replace` は差し替え、本物の子プロセスを持ち込まない。
"""

from __future__ import annotations

import pytest

from ndf import identity
from ndf.progress import lane, plan, store
from ndf.progress.lane import launch
from ndf.progress.plan import run
from plan_decls import NO_SEAT, REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

OK = {"ok": True, "detail": "起動した"}
BODY = "入力"


@pytest.fixture
def progress_url(root):
    """入力の組み立ては DB の種類によらないので、本物の DB で確かめるのは SQLite だけにする。"""
    return store.default_url(root)


@pytest.fixture
def real(opened, progress_url, root, tmp_path, monkeypatch):
    """本物の DB に計画を作り、レーン a の作業 r1 を始める。`replace` は（入力, 席）を記録して `answers` を順に返し、
    `installed_entry` は呼ばれた回数を数える。"""
    seen: dict = {"replace": [], "entry": 0}
    answers: list[dict] = []

    def replace(repo, plan_name, lane_name, cwd, first, seat):
        seen["replace"].append((first, seat))
        return answers.pop(0)

    cache = tmp_path / "cache" / "1.0.0"
    manifest = identity.manifest_path(cache)
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"name": "ndf", "version": "1.0.0"}', encoding="utf-8")
    entry = identity.entrypoint(cache)

    def chosen(cwd):
        seen["entry"] += 1
        return entry

    monkeypatch.setattr(launch, "replace", replace)
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: {})
    monkeypatch.setattr(launch, "installed_entry", chosen)
    monkeypatch.setattr(run, "first_input", lambda conn, pid, act: BODY)
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
        view, _ = lane.read_plan(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, "a-r1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", sid)
        _, rows = lane.read_view(conn, pid)
    work = next(r for r in rows["a"] if r.key == "r1")
    spec = {"url": progress_url, "root": str(root), "plan_id": pid, "plan": view.name, "repo": REPO, "cwd": str(tmp_path)}
    return spec, work, entry, seen, answers


def test_a_resume_and_a_relaunch_send_the_same_goal_input_for_the_same_row_and_body(real):
    """回答の後の続きと返送の起動し直しは、同じ行・同じ本文に、起動先の導入先から組んだ同じ `/goal` の行を付けて打つ。"""
    spec, work, entry, seen, answers = real
    answers[:] = [OK, OK]
    assert run.launch_lane.__wrapped__(spec, "a", "r1", {"resume": "s1", "seq": 3}) == OK
    assert run._relaunch(spec, "a", "r1", BODY, work) == OK
    (by_launch, _), (by_relaunch, _) = seen["replace"]
    assert by_launch == by_relaunch == launch.with_goal("a", work, BODY, entry)
    assert by_launch.startswith("/goal /ndf:development-workflow #1 -- ") and by_launch.endswith(BODY)


@pytest.mark.parametrize(
    "call",
    [
        lambda spec, work: run.launch_lane.__wrapped__(spec, "a", "r1", {"resume": "s1", "seq": 3}),
        lambda spec, work: run._relaunch(spec, "a", "r1", BODY, work),
    ],
    ids=["resume", "relaunch"],
)
def test_the_entry_is_chosen_once_and_kept_for_the_retry_without_a_seat(real, call):
    """起動先は 1 回だけ選び、`/goal` の行の前置きと席の指定を外したもう一度の起動の両方に同じ起動先を渡す。
    `absent` はどちらにも付けず、席の指定付きの 1 回目は留め置きも待機のレーンも渡さない。"""
    spec, work, entry, seen, answers = real
    answers[:] = [NO_SEAT, OK]
    assert call(spec, work) == {**OK, "no_seat": True}
    assert seen["entry"] == 1
    (first, seated), (again, unseated) = seen["replace"]
    assert first == again == launch.with_goal("a", work, BODY, entry)
    assert seated.entry == unseated.entry == entry
    assert seated.absent is unseated.absent is False
    assert (seated.seated, seated.held, seated.standby) == (True, (), ())
    assert unseated.seated is False


@pytest.mark.parametrize("how", [{"cancel": "s1"}, {"goal": "s1"}])
def test_other_continuing_launches_send_the_first_input_without_adding_a_goal_line(real, how):
    """中止と `/goal` の入れ直しの続きは、最初の入力に `/goal` の行を足さずに、選んだ起動先で打つ。"""
    spec, _work, entry, seen, answers = real
    answers[:] = [OK]
    assert run.launch_lane.__wrapped__(spec, "a", "r1", how) == OK
    ((first, seat),) = seen["replace"]
    assert first == BODY and seat.entry == entry


def _unsupported(*_args, **_kwargs):
    raise launch.Unsupported("前置きを組めない")


def test_a_resume_that_cannot_build_the_goal_line_fails_finally_without_launching(real, monkeypatch):
    """回答の後の続きで `/goal` の行を組めなければ、打たずに、もう一度起動しない失敗（`final`）を返す。"""
    spec, _work, _entry, seen, _answers = real
    monkeypatch.setattr(launch, "with_goal", _unsupported)
    got = run.launch_lane.__wrapped__(spec, "a", "r1", {"resume": "s1", "seq": 3})
    assert got == {"ok": False, "final": True, "detail": "前置きを組めない"}
    assert seen["replace"] == []


def test_a_relaunch_that_cannot_build_the_goal_line_fails_without_the_final_mark(real, monkeypatch):
    """返送の起動し直しで `/goal` の行を組めなければ、打たずに `final` の無い失敗を返す（返送の再試行に任せる）。"""
    spec, work, _entry, seen, _answers = real
    monkeypatch.setattr(launch, "with_goal", _unsupported)
    assert run._relaunch(spec, "a", "r1", BODY, work) == {"ok": False, "detail": "前置きを組めない"}
    assert seen["replace"] == []


def test_a_resume_for_a_row_the_lane_does_not_have_fails_finally_without_launching(real):
    """回答の後の続きの行がレーンに無ければ、`/goal` の行を組まずに、もう一度起動しない失敗を返す。"""
    spec, _work, _entry, seen, _answers = real
    got = run.launch_lane.__wrapped__(spec, "a", "r9", {"resume": "s1", "seq": 3})
    assert got == {"ok": False, "final": True, "detail": "レーン a に行 r9 が無い"}
    assert seen["replace"] == []
