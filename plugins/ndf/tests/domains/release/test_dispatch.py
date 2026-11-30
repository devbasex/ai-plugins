"""`release-steps dispatch-merge` が、承認の後に CD の workflow を同じ承認で 1 回だけ起動し、実行とキューを待つ（#4795 の Task 11）。

テスト設計の「条件 5（workflow の起動）」の行と、詳細設計の `dispatch-merge` の「単体テストの観点」を確かめる。偽の GitHub と
偽の時計で動かし、本物の時間を待たない。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.adapters.github import Authored, GitHubError, Viewer
from ndf.core import release_approval
from ndf.core.release_config import PullState
from ndf.domains.release import approval_decide, dispatch, land, route_decide, trail
from ndf.domains.release import cli as release_cli
from ndf.domains.release import dispatch_decide as dd
from ndf.domains.release.approval_decide import RunFacts

from ._fakes import HEAD, FakeHub, pull, section

MAT = trail.material_digest("資料")
CD = {"workflow": "release-cd.yml", "merge_on": "dispatch"}
T0 = 1_800_000_000.0  # 偽の時計の始まり（壁時計の秒）
APPROVAL = 2


def _iso(seconds: float) -> str:
    return dd.iso_of(seconds)


def _file(cd: Optional[dict] = CD) -> str:
    sec = section("web-develop")
    sec["release"]["cd"] = cd
    return json.dumps({"version": 1, "branch_strategy": sec})


def _shown(config: str = "c1") -> Authored:
    fixed = release_approval.Fixed("main", True, config, "workflow_dispatch")
    body = approval_decide.render_request("資料", HEAD, MAT, fixed, "o/r", 7)
    return Authored("octocat", "OWNER", body, author_id=1, comment_id=1, created_at=_iso(T0 - 100))


def _user(answer: str = "approved", comment_id: int = APPROVAL) -> Authored:
    body = approval_decide.render_trail(answer, HEAD, trail.USER_BY, MAT, release_approval.Answering(1, 0))
    return Authored("octocat", "OWNER", body, author_id=1, comment_id=comment_id, created_at=_iso(T0 - 50))


def _run(run_id: int, intent: int, status: str = "completed", conclusion: Optional[str] = "failure", at: float = T0, **kw: Any) -> dict:
    row = {
        "id": run_id, "html_url": f"https://github.com/o/r/actions/runs/{run_id}", "status": status, "conclusion": conclusion,
        "created_at": _iso(at), "display_title": f"ndf merge pr=7 approval={APPROVAL} dispatch={intent}",
        "path": ".github/workflows/release-cd.yml@main", "event": "workflow_dispatch", "head_branch": "main",
    }  # fmt: skip
    return {**row, **kw}


@dataclass
class ActionsHub(FakeHub):
    """`FakeHub` に Actions の端点を足した偽物。書いたコメントは偽の時計の時刻で載り、ID は 100 から振る。"""

    now: list[float] = field(default_factory=lambda: [T0])
    actions_runs: list[dict] = field(default_factory=list)
    artifacts: dict[int, list[str]] = field(default_factory=dict)
    replies: list[Any] = field(default_factory=list)
    dispatched: list[tuple[str, dict, Any]] = field(default_factory=list)
    jobs: dict[int, list[dict]] = field(default_factory=dict)
    notes: dict[int, Any] = field(default_factory=dict)
    page_size: int = 100
    # 起動の要求を受けたら、その ID の実行を一覧へ足す（None なら足さない）
    lists: Optional[dict] = None

    def __post_init__(self) -> None:
        self.made = 100
        # 稼働状況を読むかを決める API の送り先（github.com。稼働状況そのものは各試験が偽物へ差し替える）
        self.api = SimpleNamespace(config=SimpleNamespace(base_url="https://api.github.com"))

    def _comment(self, number: int, body: str) -> dict:
        self.made += 1
        made = Authored("octocat", "OWNER", body, f"https://example.invalid/{number}#{self.made}", author_id=1, comment_id=self.made,
                        created_at=_iso(self.now[0]))  # fmt: skip
        self.comments_of.setdefault(number, []).append(made)
        return {"html_url": made.url, "id": self.made}

    def _dispatch(self, path: str, payload: dict, headers: Any) -> Any:
        self.dispatched.append((path, payload, headers))
        reply = self.replies.pop(0) if self.replies else {"workflow_run_id": 900 + len(self.dispatched), "html_url": "u"}
        if isinstance(reply, Exception):
            raise reply
        run_id = reply.get("workflow_run_id") if isinstance(reply, dict) else None
        if self.lists is not None:
            got = _run(run_id if run_id else 800 + len(self.dispatched), int(payload["inputs"]["dispatch"]), **self.lists)
            self.actions_runs.append(got)
        return reply

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None, headers: Any = None) -> Any:
        if method == "POST" and path.endswith("/comments"):
            self.requests.append((method, path, payload))
            return self._comment(int(path.split("/")[-2]), payload["body"])
        if method == "POST" and path.endswith("/dispatches"):
            return self._dispatch(path, payload, headers)
        if path.endswith("/runs") and "/workflows/" in path:
            page = int(params["page"])
            rows = self.actions_runs[(page - 1) * self.page_size : page * self.page_size]
            return {"workflow_runs": rows, "total_count": len(self.actions_runs)}
        if path.endswith("/jobs"):
            return {"jobs": self.jobs.get(int(path.split("/")[-2]), [])}
        if path.endswith("/annotations"):
            got = self.notes.get(int(path.split("/")[-2]), [])
            if isinstance(got, Exception):
                raise got
            return [{"message": m} for m in got]
        return super().rest(method, path, payload, params)

    def workflow_run(self, run_id: int) -> dict:
        return next(r for r in self.actions_runs if r["id"] == run_id)

    def run_artifacts(self, run_id: int) -> list[dict]:
        return [{"name": n} for n in self.artifacts.get(run_id, [])]


def _hub(comments: Optional[list[Authored]] = None, oid: str = "c1", cd: Optional[dict] = CD, **kw: Any) -> ActionsHub:
    hub = ActionsHub(pulls={7: pull()}, comments_of={7: comments if comments is not None else [_shown(), _user()]}, **kw)
    hub.files = {"main": (_file(cd), oid)}
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = []
    return hub


@pytest.fixture(autouse=True)
def _fake_time(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """偽の時計（`ActionsHub.now` と同じ値を使うため、各試験が hub の時計を `clock` に結ぶ）と、稼働状況の偽物（平常）。"""
    monkeypatch.setattr(dispatch, "actions_status", lambda base_url: "operational")
    return []


def _bind(monkeypatch: pytest.MonkeyPatch, hub: ActionsHub, status: str = "operational") -> None:
    monkeypatch.setattr(dispatch, "clock", lambda: hub.now[0])

    def sleep(seconds: float) -> None:
        hub.now[0] += seconds

    monkeypatch.setattr(dispatch, "sleep", sleep)
    monkeypatch.setattr(dispatch, "actions_status", lambda base_url: status)


def _go(hub: ActionsHub, mode: str = dd.PLAIN, run_id: Optional[int] = None, deadline: Optional[str] = None) -> dict:
    return dispatch.run(hub, dispatch.DispatchArgs(7, APPROVAL, dd.Flags(mode, run_id, deadline)))


def _next_args(got: dict) -> list[str]:
    return list(got["next"]["argv"]) if got.get("next") else []


def _flags(got: dict) -> list[str]:
    """`next` の `dispatch-merge` のうち、`--repo`・`--pr`・`--approval` の後のフラグ（`next` が無ければ None）。"""
    argv = _next_args(got)
    assert not argv or argv[:9] == ["ndf", "release-steps", "dispatch-merge", "--repo", "o/r", "--pr", "7", "--approval", str(APPROVAL)]
    return argv[9:] if argv else None  # type: ignore[return-value]


def _intents(hub: ActionsHub) -> list[Authored]:
    return [c for c in hub.comments_of[7] if release_approval.DISPATCH_MARK in c.body]


def _merged(hub: ActionsHub) -> None:
    hub.pull_override = {"merged": True, "state": "MERGED", "mergedAt": _iso(T0)}
    hub.pulls[7] = hub.pulls[7]._replace(merged=True)


# --- 起動の要求と打ち直し ---


def test_dispatch_sends_one_request_to_the_default_branch_with_the_approval_and_the_intent(monkeypatch: pytest.MonkeyPatch) -> None:
    """起動の要求の送り先・本文・API のバージョンの見出しと、`ref` が照会の既定のブランチ・`dispatch` が意図の記録の ID になる。期限は意図の記録から。"""
    hub = _hub()
    _bind(monkeypatch, hub)
    got = _go(hub)
    assert got["status"] == "ok" and got["outputs"]["dispatch"] == dd.DISPATCHED and got["outputs"]["run_id"] == 901
    [(path, payload, headers)] = hub.dispatched
    [intent] = _intents(hub)
    assert path == "/repos/o/r/actions/workflows/release-cd.yml/dispatches"
    assert payload == {"ref": "main", "return_run_details": True,
                       "inputs": {"step": "merge", "pr": "7", "approval": str(APPROVAL), "dispatch": str(intent.comment_id)}}  # fmt: skip
    assert headers == {"X-GitHub-Api-Version": "2022-11-28"}
    budget = dispatch._limits().budget
    assert _next_args(got)[-4:] == ["--wait-run", "901", "--deadline", _iso(T0 + budget)]
    assert "スロット: merge" in intent.body and "再開: なし" in intent.body and "順番: 1" in intent.body


def test_redispatching_the_same_approval_returns_the_running_run_without_a_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """同じ承認で 2 回打つと起動の要求は 1 回。2 ページ目の実行・`waiting` の実行でも送らない。"""
    hub = _hub(lists={"status": "waiting", "conclusion": None})
    _bind(monkeypatch, hub)
    _go(hub)
    hub.actions_runs[:0] = [_run(500 + i, 1, conclusion="success", display_title="other") for i in range(100)]
    got = _go(hub)
    assert len(hub.dispatched) == 1 and got["outputs"]["dispatch"] == dd.RUNNING and got["outputs"]["run_id"] == 901


def test_a_failed_run_is_dispatched_again_until_the_slot_is_used_up(monkeypatch: pytest.MonkeyPatch) -> None:
    """失敗で終わった後の打ち直しは起動し、同じスロットで 2 回失敗したら送らずに `next` 無しで止まる（取り消しも同じく数える）。"""
    hub = _hub(lists={"status": "completed", "conclusion": "failure"})
    _bind(monkeypatch, hub)
    _go(hub)
    _go(hub)
    got = _go(hub)
    assert len(hub.dispatched) == 2 and got["status"] == "stopped" and got["cause"]["kind"] == "refused" and not got.get("next")
    assert "--reopen" in got["summary"]


def test_a_stale_approval_stops_before_any_request_or_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """承認の後にマージ先の設定を変えると、送らず書かずに `approval_stale` と `outputs.stale: user`。"""
    hub = _hub(oid="c2")
    _bind(monkeypatch, hub)
    got = _go(hub)
    assert got["cause"]["kind"] == "approval_stale" and got["outputs"]["stale"] == "user"
    assert not hub.dispatched and not _intents(hub)


def test_a_later_answer_makes_the_earlier_approval_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    """承認待ちで成功した実行の後（同じ PR に別の承認 B を記録した後）、承認 A の打ち直しは送らずに `approval_stale`。"""
    hub = _hub([_shown(), _user(), _user(comment_id=3)], lists={"conclusion": "success"})
    _bind(monkeypatch, hub)
    got = _go(hub)
    assert got["cause"]["kind"] == "approval_stale" and not hub.dispatched


def test_without_merge_on_dispatch_the_command_is_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub(cd={"workflow": "release-cd.yml"})
    _bind(monkeypatch, hub)
    got = _go(hub)
    assert got["cause"]["kind"] == "invalid" and not hub.dispatched


def test_a_queued_pull_waits_for_the_queue_from_the_enqueued_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """同じ承認の実行が無いまま PR がキューにあれば送らずに `--wait-queue`。期限はキューへの追加時刻から。"""
    hub = _hub()
    hub.pull_override = {"isInMergeQueue": True, "mergeQueueEntry": {"enqueuedAt": _iso(T0 - 10)}}
    _bind(monkeypatch, hub)
    got = _go(hub)
    assert got["outputs"]["dispatch"] == dd.QUEUED and not hub.dispatched
    assert _next_args(got)[-3:] == ["--wait-queue", "--deadline", _iso(T0 - 10 + dispatch._limits().budget)]


# --- マージ済みの後処理と完了の記録 ---


def _done_comment(hub: ActionsHub, run_id: int) -> int:
    body = release_approval.render_merge_done(7, HEAD, APPROVAL, run_id, f"https://github.com/o/r/actions/runs/{run_id}")
    return int(hub._comment(7, body)["id"])


def test_a_merged_pull_without_the_done_record_dispatches_the_post_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    """キューへ追加して成功で終わった実行があっても、完了の記録が無ければ後処理を起動し、`--deadline` を付けない。"""
    hub = _hub(lists={"conclusion": "success"})
    _bind(monkeypatch, hub)
    _go(hub)
    _merged(hub)
    hub.now[0] += 10 * dispatch._limits().budget  # 期限を過ぎていても後処理は起動する
    got = _go(hub)
    assert len(hub.dispatched) == 2 and "スロット: post" in _intents(hub)[-1].body
    assert "--deadline" not in _next_args(got)


def test_the_done_record_with_its_artifact_ends_with_done(monkeypatch: pytest.MonkeyPatch) -> None:
    """完了の記録とその ID の成果物を上げた実行がそろえば `done`。成果物が無ければ数えず、後処理を起動する。"""
    hub = _hub(lists={"conclusion": "success"})
    _bind(monkeypatch, hub)
    _go(hub)
    _merged(hub)
    done = _done_comment(hub, 901)
    got = _go(hub)
    assert got["outputs"]["dispatch"] != dd.DONE and len(hub.dispatched) == 2
    hub.artifacts[901] = [release_approval.DONE_ARTIFACT.format(comment=done)]
    got = _go(hub)
    assert got["outputs"]["dispatch"] == dd.DONE and len(hub.dispatched) == 2


# --- 起動の要求の記録（応答の分け方） ---


@pytest.mark.parametrize("reply", [GitHubError("届かない", 0, unreached=True), GitHubError("502", 502), {}])
def test_an_unconfirmed_request_waits_for_the_listing_without_sending_again(monkeypatch: pytest.MonkeyPatch, reply: Any) -> None:
    """応答なし・5xx・204 の要求の後は、打ち直しも `--recheck` も送らずに `--wait-listed`。"""
    hub = _hub(replies=[reply])
    _bind(monkeypatch, hub)
    first = _go(hub)
    assert "--wait-listed" in _next_args(first) and "run_id" not in first["outputs"]
    for mode in (dd.PLAIN, dd.RECHECK):
        assert "--wait-listed" in _next_args(_go(hub, mode))
    assert len(hub.dispatched) == 1


def test_a_rejected_request_is_sent_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """`422` の応答の記録がある状態では、打ち直しが起動の要求を送る。"""
    hub = _hub(replies=[GitHubError("422", 422)])
    _bind(monkeypatch, hub)
    first = _go(hub)
    assert first["status"] == "stopped" and _next_args(first)[-2:] != ["--wait-listed"]
    _go(hub)
    assert len(hub.dispatched) == 2


def test_a_recorded_run_id_is_waited_for_even_before_it_is_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub()
    _bind(monkeypatch, hub)
    _go(hub)
    got = _go(hub)
    assert _flags(got)[:2] == ["--wait-run", "901"] and len(hub.dispatched) == 1


def test_recheck_without_any_intent_returns_a_plain_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub()
    _bind(monkeypatch, hub)
    got = _go(hub, dd.RECHECK)
    assert got["status"] == "stopped" and not hub.dispatched
    assert not any(a.startswith("--wait") or a == "--recheck" for a in _next_args(got))


def test_wait_listed_moves_to_the_run_of_the_latest_intent(monkeypatch: pytest.MonkeyPatch) -> None:
    """`204` の後の `--wait-listed` は、同じ承認の以前の実行を返さず、新しい意図の記録の ID の実行を待つ。"""
    hub = _hub(replies=[{}])
    _bind(monkeypatch, hub)
    _go(hub)
    [intent] = _intents(hub)
    hub.actions_runs.append(_run(700, 55, conclusion="success"))  # 以前の意図の記録の実行（今回ではない）
    hub.actions_runs.append(_run(701, intent.comment_id, conclusion="failure", at=T0 + 5))
    got = _go(hub, dd.WAIT_LISTED)
    assert got["outputs"]["run_id"] == 701 and got["outputs"].get("dispatch") != dd.DONE
    assert len(hub.dispatched) == 1


@pytest.mark.parametrize(("status", "expected"), [("operational", "--redispatch"), ("major_outage", None)])
def test_wait_listed_after_the_listing_limit_follows_the_actions_status(
    monkeypatch: pytest.MonkeyPatch, status: str, expected: Optional[str]
) -> None:
    """載るまでの上限に当たったら、平常なら `--redispatch`、障害の最中なら送らずに待ち続けて期限で `ci_pending`。"""
    hub = _hub(replies=[{}])
    _bind(monkeypatch, hub, status)
    _go(hub)
    got = _go(hub, dd.WAIT_LISTED)
    assert len(hub.dispatched) == 1
    if expected:
        assert got["status"] == "stopped" and expected in _next_args(got)
        _go(hub, dd.REDISPATCH)
        assert len(hub.dispatched) == 2
    else:
        assert got["cause"]["kind"] == "ci_pending" and not got.get("next")


# --- スロットの確定と再開 ---


def test_a_stale_reading_of_the_same_turn_does_not_send_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    """残りのスロットが同じ順番を 2 つが読んでも、コメントの ID が小さい記録だけが送り、もう片方は `--wait-listed`。"""
    hub = _hub()
    _bind(monkeypatch, hub)
    args = dispatch.DispatchArgs(7, APPROVAL, dd.Flags())
    seen = dispatch.read_state(hub, args)
    assert not isinstance(seen, dict)
    dispatch.send_once(hub, args, seen, release_approval.SLOT_MERGE)
    late = dispatch.send_once(hub, args, seen, release_approval.SLOT_MERGE)
    assert len(hub.dispatched) == 1 and late["outputs"]["dispatch"] == dd.RUNNING and "--wait-listed" in _next_args(late)


def test_reopen_counts_the_slots_again_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """スロットを使い切った後の `--reopen` は承認を取り直さずに 1 回送り、2 回目の `--reopen` は送らずに使い切ったと止まる。"""
    hub = _hub(replies=[{}, {}, {}, {}], lists=None)
    _bind(monkeypatch, hub)
    _go(hub)
    _go(hub, dd.REDISPATCH)
    hub.now[0] += 1000
    assert _go(hub, dd.REDISPATCH)["cause"]["kind"] == "refused"
    got = _go(hub, dd.REOPEN, deadline=_iso(T0 - 1))
    assert len(hub.dispatched) == 3 and got["status"] == "ok" and "stale" not in got["outputs"]
    assert "--deadline" in _next_args(got) and _next_args(got)[-1] == _iso(hub.now[0] + dispatch._limits().budget)
    _go(hub, dd.REDISPATCH)
    again = _go(hub, dd.REOPEN)
    assert len(hub.dispatched) == 4 and "使い切った" in again["summary"] and not again.get("next")


# --- 実行の待ちと取り消し ---


def test_wait_run_returns_the_queue_wait_when_the_run_ends_with_the_pull_queued(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub(lists={"conclusion": "success"})
    _bind(monkeypatch, hub)
    first = _go(hub)
    hub.pull_override = {"isInMergeQueue": True}
    got = _go(hub, dd.WAIT_RUN, 901, _next_args(first)[-1])
    assert got["outputs"]["dispatch"] == dd.QUEUED and _flags(got)[0] == "--wait-queue"


def test_wait_run_after_a_failure_and_a_merge_returns_a_plain_dispatch_without_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub(lists={"conclusion": "failure"})
    _bind(monkeypatch, hub)
    first = _go(hub)
    _merged(hub)
    got = _go(hub, dd.WAIT_RUN, 901, _next_args(first)[-1])
    assert got["status"] == "stopped" and _flags(got) == []
    _go(hub)
    assert len(hub.dispatched) == 2


def test_wait_run_stops_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub(lists={"status": "in_progress", "conclusion": None})
    _bind(monkeypatch, hub)
    first = _go(hub)
    got = _go(hub, dd.WAIT_RUN, 901, _next_args(first)[-1])
    assert got["cause"]["kind"] == "ci_pending" and not got.get("next")


@pytest.mark.parametrize(
    ("notes", "next_plain"),
    [(["The run was canceled by @someone."], False), ([], False), (GitHubError("読めない", 500), False),
     (["The job has exceeded the maximum execution time of 80m0s"], True)],
)  # fmt: skip
def test_a_cancelled_run_without_replacement_is_judged_by_who_cancelled(
    monkeypatch: pytest.MonkeyPatch, notes: Any, next_plain: bool
) -> None:
    """置き換え先の無い取り消しは、人・確かめられない取り消しなら送らずに `cancelled`、運用上の取り消しなら失敗として扱う。"""
    hub = _hub(lists={"conclusion": "cancelled"})
    _bind(monkeypatch, hub)
    first = _go(hub)
    hub.jobs[901] = [{"id": 42, "conclusion": "cancelled"}]
    hub.notes[42] = notes
    waited = _go(hub, dd.WAIT_RUN, 901, _next_args(first)[-1])
    plain = _go(hub)
    if next_plain:
        assert waited["status"] == "stopped" and _flags(waited) == ["--deadline", _next_args(first)[-1]]
        assert len(hub.dispatched) == 2
    else:
        for got in (waited, plain):
            assert got["outputs"]["dispatch"] == dd.CANCELLED and not got.get("next")
        assert len(hub.dispatched) == 1
        _go(hub, dd.AFTER_CANCEL, 901)
        assert len(hub.dispatched) == 2


def test_a_cancelled_run_with_a_later_run_waits_for_the_later_one(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub(lists={"conclusion": "cancelled"})
    _bind(monkeypatch, hub)
    first = _go(hub)
    [intent] = _intents(hub)
    hub.actions_runs.append(_run(950, intent.comment_id, conclusion="failure", at=T0 + 5))
    got = _go(hub, dd.WAIT_RUN, 901, _next_args(first)[-1])
    assert got["outputs"]["run_id"] == 950 and len(hub.dispatched) == 1


def test_wait_queue_after_the_queue_merged_returns_a_plain_dispatch_that_starts_the_post_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = _hub()
    _bind(monkeypatch, hub)
    _merged(hub)
    got = _go(hub, dd.WAIT_QUEUE, deadline=_iso(T0 + 60))
    assert got["status"] == "stopped" and _flags(got) == []
    _go(hub)
    assert len(hub.dispatched) == 1 and "スロット: post" in _intents(hub)[0].body


# --- 純粋な判定 ---


def test_cancel_cause_of_reads_the_three_forms() -> None:
    assert dd.cancel_cause_of(["The run was canceled by @octocat."]) == dd.HUMAN
    assert dd.cancel_cause_of(["The runner has received a shutdown signal. x"]) == dd.OPERATIONAL
    assert dd.cancel_cause_of([]) == dd.cancel_cause_of(None) == dd.cancel_cause_of(["別の注記"]) == dd.UNKNOWN


def test_response_kind_separates_rejections_from_unconfirmed_answers() -> None:
    assert dd.response_kind(422, None) == dd.REJECTED_RESPONSE
    assert dd.response_kind(None, None) == dd.response_kind(502, None) == dd.UNCERTAIN
    assert dd.response_kind(200, 5) == dd.RUN and dd.response_kind(204, None) == dd.ACCEPTED


def test_pick_running_prefers_the_run_in_progress() -> None:
    old = RunFacts.of(_run(1, 1, "queued", None, at=T0))
    new = RunFacts.of(_run(2, 2, "in_progress", None, at=T0 + 9))
    later = RunFacts.of(_run(3, 3, "waiting", None, at=T0 + 20))
    waiting = dispatch._limits().waiting
    assert dd.pick_running([old, new, later], waiting) == new
    assert dd.pick_running([old, later], waiting) == later


def _done_record(comment_id: int = 10, run_id: int = 5) -> release_approval.DoneRecord:
    return release_approval.DoneRecord(comment_id, 7, HEAD, APPROVAL, run_id, "u")


def _facts(**kw: Any) -> RunFacts:
    return RunFacts.of(_run(5, 3, **{"conclusion": "success", **kw}))._replace(
        artifacts=(release_approval.DONE_ARTIFACT.format(comment=10),)
    )


def test_merge_done_counts_only_the_run_that_uploaded_the_artifact_on_the_default_branch() -> None:
    """(d): 設定した workflow を既定のブランチで起動し、成果物を上げた成功の実行の記録だけを数える。"""
    wf, intents = ".github/workflows/release-cd.yml", frozenset({3})
    assert approval_decide.merge_done([_done_record()], {5: _facts()}, wf, "main", intents) is not None
    assert approval_decide.merge_done([_done_record()], {5: _facts(path=wf)}, wf, "main", intents) is not None
    assert approval_decide.merge_done([_done_record()], {5: _facts()._replace(artifacts=("x",))}, wf, "main", intents) is None
    for bad in (
        _facts(path=".github/workflows/other.yml@main"), _facts(path=wf + "@refs/heads/other"), _facts(head_branch="other"),
        _facts(event="push"), _facts(conclusion="failure"), _facts(display_title="ndf merge pr=7 approval=9 dispatch=3"),
    ):  # fmt: skip
        assert approval_decide.merge_done([_done_record()], {5: bad}, wf, "main", intents) is None
    assert approval_decide.merge_done([_done_record()], {5: _facts()}, wf, "main", frozenset({4})) is None
    assert approval_decide.merge_done([_done_record()], {5: None}, wf, "main", intents) is None


def _state(slots: approval_decide.DispatchSlots, flags: dd.Flags = dd.Flags()) -> dd.DispatchState:
    pulled = PullState(7, "main", "release/v1.2.4", HEAD, False, False, None, None)
    return dd.DispatchState(7, APPROVAL, pulled, (), slots, None, None, T0, flags, dd.Limits(1, 1, 300, 3600))


def _intent(comment_id: int, reopen: Optional[int], at: float) -> release_approval.DispatchIntent:
    return release_approval.DispatchIntent(comment_id, APPROVAL, release_approval.SLOT_MERGE, reopen, 1, _iso(at), "")


def test_reopen_accepts_the_stop_by_the_overall_deadline() -> None:
    """スロットが残っていても、通算の期限を過ぎて止まった後の `--reopen` は再開の記録を書く。期限の内でスロットも残っていれば断る。"""
    flags = dd.Flags(dd.REOPEN)
    expired = approval_decide.DispatchSlots((), (_intent(5, None, T0 - 9000),), {})
    assert dd.decide(_state(expired, flags)).kind == dd.WRITE_REOPEN
    fresh = approval_decide.DispatchSlots((), (_intent(5, None, T0 - 10),), {})
    got = dd.decide(_state(fresh, flags))
    assert got.kind == dd.STOPPED and got.cause == dd.REFUSED and "止まっていない" in got.detail


def test_deadline_of_starts_from_the_first_intent_of_the_current_reopen() -> None:
    before = approval_decide.DispatchSlots((), (_intent(5, None, T0 - 9000),), {})
    assert dd.deadline_of(_state(before), None, None) == _iso(T0 - 9000 + 3600)
    reopen = release_approval.DispatchReopen(6, APPROVAL, 1, _iso(T0), "")
    after = before._replace(reopens=(reopen,))
    flags = dd.Flags(dd.REOPEN, deadline=_iso(T0 - 1))
    assert dd.deadline_of(_state(after, flags), flags.deadline, _iso(T0 + 2)) == _iso(T0 + 2 + 3600)
    later = after._replace(intents=(*after.intents, _intent(7, 6, T0 + 2)))
    assert dd.deadline_of(_state(later), None, None) == _iso(T0 + 2 + 3600)


def test_dispatch_slots_keeps_the_first_record_of_each_turn_and_ignores_other_writers() -> None:
    def note(cid: int, body: str, author_id: int = 1, edited: bool = False) -> Authored:
        return Authored("octocat", "OWNER", body, author_id=author_id, comment_id=cid, edited=edited)

    comments = [
        note(10, release_approval.render_dispatch(APPROVAL, "merge", None, 1)),
        note(11, release_approval.render_dispatch(APPROVAL, "merge", None, 1)),
        note(12, release_approval.render_dispatch(APPROVAL, "merge", None, 2), author_id=9),
        note(13, release_approval.render_dispatch(APPROVAL, "merge", None, 2), edited=True),
        note(14, release_approval.render_dispatch_result(10, 204, None, "")),
    ]
    got = approval_decide.dispatch_slots(comments, 1, APPROVAL)
    assert [i.comment_id for i in got.intents] == [10] and got.results[10].status == 204 and got.used("merge") == 1


# --- present・answer の next と release-steps merge の最初の確かめ ---


def test_merge_next_returns_dispatch_merge_only_for_merge_on_dispatch() -> None:
    sec = section("web-develop")
    sec["release"]["cd"] = CD
    strategy = release_cli.branch_strategy.Strategy(sec)
    answered = approval_decide.parse(0, "octocat", _user().body)._replace(comment_id=APPROVAL)
    got = release_cli.merge_next("o/r", 7, (HEAD, "main"), route_decide.Merger.WORKFLOW_DISPATCH, strategy, answered)
    assert got is not None and got["argv"][1:] == ["release-steps", "dispatch-merge", "--repo", "o/r", "--pr", "7", "--approval", "2"]
    sec["release"]["cd"] = {"workflow": "release-cd.yml"}
    plain = release_cli.branch_strategy.Strategy(sec)
    assert release_cli.merge_next("o/r", 7, (HEAD, "main"), route_decide.Merger.WORKFLOW_DISPATCH, plain, answered) is None


def test_release_steps_merge_with_the_done_record_ends_without_merging(monkeypatch: pytest.MonkeyPatch) -> None:
    """待機していた実行の `release-steps merge --approval` は、先の実行が書いた完了の記録を見てマージの判定へ進まずに成功で終わる。
    workflow の token のアカウント（ボット）は、意図の記録を書いた会話のセッションの利用者と別のアカウントにする。"""
    hub = _hub()
    monkeypatch.setattr(hub, "viewer", lambda: Viewer("github-actions[bot]", 41898282))
    hub.actions_runs.append(_run(901, 101, conclusion="success"))
    hub._comment(7, release_approval.render_dispatch(APPROVAL, "merge", None, 1))
    _merged(hub)
    done = _done_comment(hub, 901)
    hub.artifacts[901] = [release_approval.DONE_ARTIFACT.format(comment=done)]
    pair, strategy = land.config_of(hub, hub.pull(7))
    lander = land.Lander(hub, strategy, 60, config_oid="c1", approval=APPROVAL, default_branch=pair.default_branch)
    got = lander.land(7)
    assert got.merged and got.kind is None and not hub.merged and "後処理" in got.detail


def test_a_pull_closed_by_a_squash_fast_forward_with_the_done_record_ends_without_dispatching(monkeypatch: pytest.MonkeyPatch) -> None:
    """`strict` の squash は PR を閉じる（マージ済みにならない）。本番に正規の squash があれば、`dispatch-merge` も
    `release-steps merge --approval` も完了の記録を読み、起動も 2 件目の完了の記録の書き込みもしない。"""
    hub = _hub()
    _bind(monkeypatch, hub)
    squashed, tree = "d" * 40, {"sha": "e" * 40}
    message = f"Land #7\n\n{land.trailers(7, HEAD, 'c' * 40)}\n"
    hub.pulls[7] = pull()._replace(state="closed")
    hub.commits_of["main"] = [{"sha": squashed, "commit": {"message": message}}]
    hub.responses[("GET", f"/repos/o/r/git/commits/{squashed}")] = {"message": message, "tree": tree}
    hub.responses[("GET", f"/repos/o/r/git/commits/{HEAD}")] = {"message": "Release", "tree": tree}
    hub.responses[("GET", f"/repos/o/r/compare/main...{squashed}")] = {"status": "identical"}
    hub.actions_runs.append(_run(901, 101, conclusion="success"))
    hub._comment(7, release_approval.render_dispatch(APPROVAL, "merge", None, 1))
    done = _done_comment(hub, 901)
    hub.artifacts[901] = [release_approval.DONE_ARTIFACT.format(comment=done)]
    assert _go(hub)["outputs"]["dispatch"] == dd.DONE and not hub.dispatched
    pair, strategy = land.config_of(hub, hub.pull(7))
    before = len(hub.comments_of[7])
    got = land.Lander(hub, strategy, 60, config_oid="c1", approval=APPROVAL, default_branch=pair.default_branch).land(7)
    assert got.merged and "後処理" in got.detail and not hub.merged and len(hub.comments_of[7]) == before


def test_cli_dispatch_merge_parses_the_exclusive_flags(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dispatch.DispatchArgs] = []
    monkeypatch.setattr(release_cli, "_hub", lambda args: None)
    monkeypatch.setattr(dispatch, "run", lambda hub, args: seen.append(args) or {"status": "ok"})
    args = release_cli._parser().parse_args(["dispatch-merge", "--pr", "7", "--approval", "2", "--wait-run", "9", "--deadline", "d"])
    release_cli.cmd_dispatch_merge(args)
    assert seen[0] == dispatch.DispatchArgs(7, 2, dd.Flags(dd.WAIT_RUN, 9, "d"))
    with pytest.raises(SystemExit):
        release_cli._parser().parse_args(["dispatch-merge", "--pr", "7", "--approval", "2", "--recheck", "--reopen"])
