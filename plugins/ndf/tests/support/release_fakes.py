"""まとめたリリースのテストが共有する、差し替えた外への呼び出し（`shared.Ports`）と、計画を組み立てて進める手順。"""

from __future__ import annotations

from plan_decls import REPO, doc
from plan_decls import decl as _decl

from ndf.progress import lane, plan, store
from ndf.progress.plan import RELEASE_KIND
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_shared as shared
from ndf.progress.plan import run_decide

POLICY = run_decide.Policy(poll=30.0, attempts=2)


def snapshot_with_release(release, state="running", wakeable=(), overlaps=()):
    snap = run_decide.snapshot(state, False, list(wakeable), [["a", "r1", "s1"]])
    snap = run_decide.with_halts(run_decide.with_stalls(snap, []), [])
    return run_decide.with_release(run_decide.with_progress(snap, [], list(overlaps)), release)


def decide_release(state, done):
    nxt = run_decide.decide(POLICY, state, done)
    return nxt.act, nxt.state


def create_release_plan(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc(_decl("a", [[1]]), rules=["develop へ出す"]), True)


def read_plan(st, pid):
    with store.transaction(st) as conn:
        return lane.read_plan(conn, pid)[0]


class FakeReleasePorts:
    """差し替えた外への呼び出し（`shared.Ports`）。PR の状態・ブランチの先頭・開いた版上げの PR・CD の実行・プランの結果を持ち、
    呼ばれた順を `calls` に残す。"""

    def __init__(
        self, pulls=None, branches=None, results=None, refuse_delete=False, bump=None, runs=(), parents=None, strategy=None, inputs=None
    ):
        self.pulls = dict(pulls or {})
        self.branches = dict(branches or {})
        self.results = dict(results or {})
        self.refuse_delete = refuse_delete
        self.bump = bump
        self.runs = list(runs)
        self.parents = dict(parents or {})
        self.calls = []
        self.discarded = []
        self.left = ""
        self.pushed = None
        self.latest = 7
        self.late = False
        self.listed_after = []
        # 版上げの PR の番号 → そろったリリース記録（`Ports.release_record`）
        self.records = {}
        # `Ports.strategy` が返す設定と、`Ports.workflow_inputs` が返す CD の workflow の入力の名前
        self.current_strategy = strategy
        self.inputs = frozenset({"step", "level", "pr", "prs", "dispatch"} if inputs is None else inputs)
        # 起動の入力の全体（`calls` は組み立ての `step` と桁だけを持つ）
        self.dispatched = []
        self.pull_calls = []
        self.pull_batches = []
        # `Ports.pull_heads`（質問の間に HEAD を照らす観測と記録の前の判定の照会）の 1 回の呼び出しの番号の組
        self.head_batches = []
        # `Ports.reaches(commit, of)` の回答（(commit, of) → 辿れるか。無い組は辿れない）と、呼んだ組
        self.reached = {}
        self.reach_calls = []
        # まとめの PR の番号 → `Ports.bundle_landed` が返す、入ったコミットのバージョンと届け先
        self.bundles = {}
        # `Ports.latest_run` を打った回数
        self.latest_calls = 0
        # CD の実行の id → その実行が注記で残した、作った PR（`Ports.made_by`）
        self.made = {OWN_RUN["id"]: [OWN_MADE]}
        # マージの起動の識別子（`Ports.new_dispatch` が作った順）と、手元の時計（`Ports.now`）を読んだ回数
        self.dispatch_ids = []
        self.clock = 0
        # マージキューに入っている PR の番号・起動の後に外された PR の番号と、`queued_pull`・`dequeued_after` の呼び出し
        self.queued = set()
        self.dequeued = set()
        self.queue_calls = []
        self.dequeue_calls = []
        # 本番ブランチから辿れないコミット（`Ports.on_production`）と、取り消された実行の id → 取り消した主体（`Ports.cancel_cause`）
        self.off_production = set()
        self.cancel_causes = {}
        # CD と同じ判定で承認が今は有効でない PR の番号（`Ports.approval_lapsed`）と、その呼び出し
        self.lapsed = set()
        self.lapse_calls = []

    def ports(self):
        return shared.Ports(
            dispatch=self._dispatch,
            # 版上げの PR があり、実行を指定していなければ、その PR を作った実行を返す
            latest_run=self._latest,
            cd_runs=self._runs,
            made_by=lambda run: self.made.get(run, []),
            overdue=lambda at: self.late,
            open_bump=lambda: self.bump,
            start_plan=self._start,
            plan_result=lambda generation: self.results.get(generation),
            parent=lambda commit: self.parents.get(commit),
            pull=self._pull,
            pulls=self._pulls,
            pull_heads=self._pull_heads,
            close_pull=self._close,
            branch_head=lambda branch: self.branches.get(branch),
            delete_branch=self._delete,
            discard_local=self._discard,
            pushed_head=lambda branch: self.pushed,
            release_record=lambda number: self.records.get(number),
            reaches=self._reaches,
            bundle_landed=lambda number: self.bundles.get(number),
            strategy=lambda: self.current_strategy,
            workflow_inputs=lambda: self.inputs,
            queued_pull=self._queued_pull,
            approval_lapsed=self._approval_lapsed,
            # 閉じた PR は、リリース記録かまとめの PR のバージョンを持てば `strict` の squash で入れたとみなす
            squash_landed=lambda number: number in self.records or number in self.bundles,
            dequeued_after=self._dequeued_after,
            on_production=lambda commit: commit not in self.off_production,
            cancel_cause=lambda run: self.cancel_causes.get(run, "unknown"),
            now=self._now,
            new_dispatch=self._new_dispatch,
        )

    def _queued_pull(self, number):
        """PR とキューを同じ応答で読む照会（1 回の呼び出しを `queue_calls` に残す）。"""
        self.queue_calls.append(number)
        got = self.pulls.get(number)
        return None if got is None else {**got, "queued": number in self.queued}

    def _approval_lapsed(self, number):
        self.lapse_calls.append(number)
        return f"#{number} の承認の判定: 承認が取り消された" if number in self.lapsed else None

    def _dequeued_after(self, number, at):
        self.dequeue_calls.append((number, at))
        return number in self.dequeued

    def _now(self):
        self.clock += 1
        return f"n{self.clock}"

    def _new_dispatch(self):
        self.dispatch_ids.append(f"d{len(self.dispatch_ids) + 1}")
        return self.dispatch_ids[-1]

    def merge_run(self, run_id=30, status="completed", conclusion="success", pr=900):
        """最後のマージの起動に結び付く CD の実行（表示名が PR と起動の識別子に合う。識別子を渡していなければ `dispatch=` は空）。"""
        title = f"ndf merge pr={pr} approval= dispatch={self.dispatch_ids[-1] if self.dispatch_ids else ''}"
        url = f"https://github.example/runs/{run_id}"
        return {**OWN_RUN, "id": run_id, "status": status, "conclusion": conclusion, "display_title": title, "html_url": url}

    def _pull(self, number):
        self.pull_calls.append(number)
        return self.pulls.get(number)

    def _pulls(self, numbers):
        """一括照会。1 回の呼び出しを番号の組で `pull_batches` に残す。"""
        self.pull_batches.append(tuple(numbers))
        return {n: self.pulls.get(n) for n in numbers}

    def _pull_heads(self, numbers):
        """HEAD だけを読む照会。組み立て向けの `landed` は返さない。"""
        self.head_batches.append(tuple(numbers))
        return {n: None if self.pulls.get(n) is None else {k: v for k, v in self.pulls[n].items() if k != "landed"} for n in numbers}

    def _reaches(self, commit, of):
        self.reach_calls.append((commit, of))
        return self.reached.get((commit, of), False)

    def _latest(self):
        self.latest_calls += 1
        return self.latest

    def _runs(self, after):
        self.listed_after.append(after)
        return self.runs if self.runs or self.bump is None else [OWN_RUN]

    def _discard(self, branch, published):
        self.discarded.append((branch, tuple(published)))
        return self.left

    def _dispatch(self, inputs):
        # 組み立ての起動は桁、マージの起動は版上げの PR の番号を持つ
        self.dispatched.append(dict(inputs))
        self.calls.append(("dispatch", inputs["step"], inputs["pr"] if inputs["step"] == "merge" else inputs["level"]))
        return f"t{len(self.calls)}"

    def _start(self, launch):
        made = (launch["pr"], launch["branch"], launch["assembled_head"])
        self.calls.append(("start", launch["generation"], tuple(launch["batch"]), launch["level"], *made))

    def _close(self, number):
        self.calls.append(("close", number))
        self.pulls[number] = {**self.pulls[number], "state": "closed"}
        if self.bump is not None and self.bump["pr"] == number:
            self.bump = None

    def _delete(self, branch, commit):
        self.calls.append(("delete", branch, commit))
        if self.refuse_delete or self.branches.get(branch) != commit:
            return "リモートが断った"
        del self.branches[branch]
        return ""


# `BUMP` の PR を作った、成功した組み立ての実行と、その実行が注記で残した作った PR
OWN_RUN = {
    "id": 8,
    "status": "completed",
    "conclusion": "success",
    "created_at": "2000-01-01T00:00:00Z",
    "updated_at": "2000-01-01T00:02:00Z",
}
OWN_MADE = {"pr": 900, "branch": "release/v1.0.1", "head": "c0"}
RECORD = {"pr": 900, "branch": "release/v1.0.1", "recorded_head": "c1"}


def open_request(st, pid, body, actor="workflow"):
    with store.transaction(st) as conn:
        return plan.open_request(conn, pid, body, "理由", actor)


def release_request(st, pid, lane_name="a"):
    return open_request(st, pid, {"kind": RELEASE_KIND, "lane": lane_name, "pr": 10}, "organizer")


def close_request(st, pid, key, level=None, resume_run=None):
    with store.transaction(st) as conn:
        if resume_run is not None:
            plan.resume_cancelled(conn, pid, key, "再開する", resume_run)
        else:
            plan.close_request(conn, pid, key, "閉じる", level=level)


BUMP = {"pr": 900, "branch": "release/v1.0.1", "head": "c0", "created_at": "2000-01-01T00:01:00Z"}
VALUES = {"pr": 900, "branch": "release/v1.0.1", "assembled_head": "c0"}
MATERIAL = {"path": "/s/material-draft.md", "sha256": "a" * 64, "file_sha256": "b" * 64}
# 提示まで進んだプランのステップごとの出力（書き足しの後の HEAD は c1 で、その親は組み立ての時点の HEAD c0）
STEPS = {
    "guide-head": {"state": "missing", "head": "c1"},
    "gate": {"questions": "/s/gate/questions.json", "head": "c1", "material": MATERIAL},
    "reading": {"questions": "/s/questions.json"},
    "present": {"repo": "o/r", "head": "c1", "presentation": 11, "after": 0},
}
PRESENTED = {"status": "gate", "step": "present", "summary": "提示した", "steps": STEPS, "values": VALUES}


def assembled(st, where, hub, *batch):
    """開始と起動の後、版上げの PR を見つけてプランを起動したところまで進める（呼び出しは 2 回）。"""
    assert ra.advance_assembly(where, list(batch), hub.ports())["step"] == "start"
    hub.bump = dict(BUMP)
    assert ra.advance_assembly(where, list(batch), hub.ports())["step"] == "launch"


def ready_to_ask(st, where, hub, first):
    assembled(st, where, hub, first)
    hub.results[1] = PRESENTED
    hub.parents["c1"] = "c0"
    return ra.advance_assembly(where, [first], hub.ports())["request"]


def place(url, root, st):
    """計画（レーン a）を作り、`advance_assembly`・`advance_settle` へ渡す保存先の値を返す。"""
    return {"url": url, "root": str(root), "plan_id": create_release_plan(st), "plan": "p"}


# --- 承認の後のテストが共有する手順 ---------------------------------------------------------------------------


def sprint_lane(st, pid, extra=None):
    """レーン a の最初の行を実行中にして、そのスプリントを指すレーンのリリースのリクエストを開く。（リクエスト, スプリントの ID）。
    `extra` はリクエストの中身へ足す値（`prs`・`heads`）。"""
    with store.transaction(st) as conn:
        view, rows = lane.read_view(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, "a-1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", rows["a"][0].key, sid)
    body = {"kind": RELEASE_KIND, "lane": "a", "pr": 10, "id": "lane-release-1", "sprint_state": sid, **(extra or {})}
    return open_request(st, pid, body, "organizer"), sid


def answered(st, where, hub, result="approved", level=None, extra=None):
    """組み立てて承認の質問を開き、回答を記録したところまで進める。（リクエスト, `release_ready`, スプリントの ID）。"""
    pid = where["plan_id"]
    first, sid = sprint_lane(st, pid, extra)
    ready = ready_to_ask(st, where, hub, first)
    with store.transaction(st) as conn:
        plan.answer_request(conn, pid, ready, plan.RequestAnswer(result, "利用者の回答", "human"))
    hub.calls.clear()
    # 組み立ての版上げの PR を片付けた形にして、実行の一覧は指定した分だけを返す
    hub.bump, hub.runs, hub.latest = None, [], 20
    return first, ready, sid


def settle_hub():
    return FakeReleasePorts(pulls={900: {"state": "open", "head": "c1"}}, branches={"release/v1.0.1": "c1"})


def land(hub):
    hub.pulls[900] = {"state": "merged", "head": "c1"}
    hub.records[900] = {"version": "1.0.1", "release": 11}
