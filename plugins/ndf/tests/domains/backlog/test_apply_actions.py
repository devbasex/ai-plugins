"""apply の判定の反映・起票・記録（journal）と、マイルストーンの説明の `### 順位` のセクション・見積もりの Size の重ね。"""

from __future__ import annotations

import json
from pathlib import Path

from backlog_apply import apply_plan

from ndf.adapters.github import GitHubError
from ndf.domains.backlog import actions, actions_decide, model, table_decide

UPDATED = "2026-11-01T00:00:00Z"


def _act(fake, n: int, verdict: str, changes: dict | None = None, **extra) -> dict:
    i = fake.issues[n]
    out = {"number": n, "verdict": verdict, "updated_at": i["updated"], "digest": model.snapshot_digest(i), **extra}
    return {**out, "changes": changes} if changes is not None else out


def _apply(run_issues, tmp_path: Path, plan: dict) -> dict:
    return apply_plan(run_issues, tmp_path, plan, run_id="r1")


def test_verdicts_are_reflected_and_not_written_twice(repo_dir, fake, run_issues, tmp_path):
    for n in (1, 2, 3):
        fake.issue(n, body="元の本文", labels=("old",))
    plan = {"actions": [_act(fake, 1, "追記が要る", {"body": "元の本文\n\n追記", "add_labels": ["bug"], "remove_labels": ["old"]}),
                        _act(fake, 2, "閉じてよい", {"state": "closed", "state_reason": "completed"}),
                        _act(fake, 3, "要判断", {"state": "closed"})]}  # fmt: skip
    got = _apply(run_issues, tmp_path, plan)
    assert got["status"] == "ok"
    assert got["metrics"]["applied"] == [1, 2] and got["metrics"]["closed"] == [2] and got["metrics"]["returned"] == [3]
    assert fake.issues[1]["body"].endswith("追記") and fake.issues[1]["labels"] == ["bug"]
    assert fake.issues[2]["state"] == "closed" and fake.issues[3]["state"] == "open"
    writes = len(fake.writes)
    again = _apply(run_issues, tmp_path, plan)
    assert again["metrics"]["already"] == [1, 2] and len(fake.writes) == writes


WAITS = "本文\n\n## 着手の条件\n\n- after: #9\n"


def test_adding_a_start_condition_adds_the_waiting_label_before_the_body(repo_dir, fake, run_issues, tmp_path):
    """キューにある Issue の本文に着手の条件を足すと、条件待ちのラベルも付く。条件を増やさない直しには付けない（#7093）。"""
    fake.issue(1, body="本文")
    fake.issue(2, body=WAITS)
    fake.issue(3, body="本文")
    bodies = {1: WAITS, 2: f"{WAITS}\n## 補足\n\n追記", 3: WAITS.replace("- after", "- [x] after")}
    plan = {"actions": [_act(fake, n, "追記が要る", {"body": body}) for n, body in bodies.items()]}
    assert _apply(run_issues, tmp_path, plan)["metrics"]["applied"] == [1, 2, 3]
    assert [fake.issues[n]["labels"] for n in (1, 2, 3)] == [["ndf: waiting"], [], []]
    first = [w for w in fake.writes if "/issues/1" in str(w)]
    assert "labels" in str(first[0]) and "着手の条件" in str(first[1])  # 本文だけが書かれた間に始まらない


def test_wont_do_waits_for_approval_as_a_gate(repo_dir, fake, run_issues, tmp_path):
    fake.issue(4)
    plan = {"actions": [_act(fake, 4, "やらない", {"state": "closed", "state_reason": "not_planned"})]}
    got = _apply(run_issues, tmp_path, plan)
    assert got["status"] == "gate" and got["metrics"]["needs_approval"] == [4]
    assert got["routes"]["approved"]["argv"][:3] == ["ndf", "issues", "apply"] and fake.issues[4]["state"] == "open"
    plan["actions"][0]["approved"] = True
    assert _apply(run_issues, tmp_path, plan)["metrics"]["applied"] == [4]
    assert fake.issues[4]["state"] == "closed"


def test_issue_changed_after_the_plan_is_skipped(repo_dir, fake, run_issues, tmp_path):
    fake.issue(5, body="前")
    act = _act(fake, 5, "書き直しが要る", {"body": "後"})
    fake.issue(5, body="誰かが書き換えた", updated="2026-11-02T00:00:00Z")
    got = _apply(run_issues, tmp_path, {"actions": [act]})
    assert got["status"] == "gate" and got["metrics"]["skipped_changed"] == [5]
    assert fake.issues[5]["body"] == "誰かが書き換えた"


def test_wrong_actions_write_nothing(repo_dir, fake, run_issues, tmp_path):
    fake.issue(1)
    plan = {"actions": [{"number": 1, "verdict": "閉じる", "updated_at": UPDATED, "digest": "x", "changes": {"milestone": "M"}}]}
    got = _apply(run_issues, tmp_path, plan)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid" and fake.writes == []


def test_create_marks_decisions_and_is_recorded(repo_dir, fake, run_issues, tmp_path):
    base = {"title": "新しい課題", "body": "本文", "sources": [{"kind": "issue", "value": "#1"}], "mvv_basis": "Value 3"}
    plan = {"create": [{**base, "kind": "policy", "mvv_verdict": "follow"},
                       {**base, "kind": "policy", "title": "迷う課題", "mvv_verdict": "unsure"},
                       {"kind": "policy", "title": "出典なし"},
                       {**base, "kind": "needs", "title": "見直しの調査の種類"}]}  # fmt: skip
    got = _apply(run_issues, tmp_path, plan)
    created = {c["title"]: c for c in got["metrics"]["created"]}
    assert created["新しい課題"]["labels"] == ["policy"]
    assert created["迷う課題"]["labels"] == ["policy", "needs-decision"]
    assert [r["title"] for r in got["metrics"]["create_rejected"]] == ["出典なし", "見直しの調査の種類"]
    made = fake.issues[created["新しい課題"]["number"]]
    assert "## 出典" in made["body"] and "Value 3" in made["body"]
    count = len(fake.issues)
    again = _apply(run_issues, tmp_path, plan)
    assert all(c["already"] for c in again["metrics"]["created"]) and len(fake.issues) == count


def _rank(run_issues, tmp_path: Path, *extra: str) -> dict:
    col = lambda step: {"step": step, "why": "根拠"}  # noqa: E731
    rows = [{"number": n, "ubv": col(1 + n % 3), "tc": col(1), "rr_oe": col(1), "size": col(1), "digest": f"d{n}"} for n in range(1, 9)]
    scores = tmp_path / "s.json"
    scores.write_text(json.dumps({"issues": rows}))
    return run_issues("rank", "--repo", "acme/widgets", "--scores", str(scores), *extra)


def test_apply_writes_the_rank_section_and_keeps_the_rest(repo_dir, fake, run_issues, tmp_path):
    for n in range(1, 9):
        fake.issue(n, milestone="01")
    fake.milestones = {"01": 1}
    fake.descriptions = {1: "目的の文\n\n### 順位\n\n古い表\n\n## 後ろのセクション\n\n残す"}
    ranked = _rank(run_issues, tmp_path)
    got = _apply(run_issues, tmp_path, {"rank": ranked["metrics"]["digest"]})
    assert got["status"] == "ok" and got["metrics"]["tables"]["written"] == ["01"]
    desc = fake.descriptions[1]
    assert desc.startswith("目的の文\n\n### 順位\n\n| 順位 |") and desc.endswith("## 後ろのセクション\n\n残す") and "古い表" not in desc


def test_rank_section_halves_rows_when_the_description_is_too_long(repo_dir, fake, run_issues, tmp_path):
    for n in range(1, 9):
        fake.issue(n, milestone="01")
    fake.milestones = {"01": 1}
    ranked = _rank(run_issues, tmp_path)
    full = len(table_decide.replace_section("", table_decide.render(ranked["items"][0])))
    fake.max_description = full - 200
    got = _apply(run_issues, tmp_path, {"rank": ranked["metrics"]["digest"]})
    limit = got["metrics"]["tables"]["truncated"]["01"]
    assert limit in (4, 2, 1, 0) and "件は表に載せていない" in fake.descriptions[1]


def test_unwritable_rank_section_stops_with_gaps(repo_dir, fake, run_issues, tmp_path):
    for n in range(1, 9):
        fake.issue(n, milestone="01")
    fake.milestones = {"01": 1}
    ranked = _rank(run_issues, tmp_path)
    fake.max_description = 5
    got = _apply(run_issues, tmp_path, {"rank": ranked["metrics"]["digest"]})
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert got["gaps"] == [{"kind": "write", "name": "01", "reason": "順位の表を書けない"}]


def test_rank_section_steps_down_to_half():
    assert [table_decide.next_limit(8, x) for x in (None, 4, 2, 1, 0)] == [4, 2, 1, 0, None]


def test_sizes_from_estimate_records_replace_the_size(repo_dir, fake, run_issues, tmp_path):
    for n in range(1, 9):
        fake.issue(n, milestone="01")
    sizes = tmp_path / "sizes.json"
    sizes.write_text(json.dumps({"issues": [{"number": 3, "size": 8}, {"number": 4, "size": "over"}]}))
    got = _rank(run_issues, tmp_path, "--sizes", str(sizes))
    rows = {r["number"]: r for r in got["items"][0]["rows"]}
    assert rows[3]["size"] == 8 and rows[3]["sources"]["size"] == "records" and rows[4]["size"] == "over"
    assert rows[1]["sources"]["size"] == "llm" and got["metrics"]["sized"] == [3, 4]
    sizes.write_text(json.dumps({"issues": [{"number": 3, "size": 7}]}))
    assert _rank(run_issues, tmp_path, "--sizes", str(sizes))["cause"]["kind"] == "invalid"


# --- 現状固定: actions._write（書き込みの順と、途中で落ちたときに書けた分だけを記録へ残す振る舞い） ---


class StubRest:
    """`repo` と `rest` だけを持つ偽物。1 件の課題を持ち、書き込みを順に記録する。`fail_at` 番目の書き込みで落ちる。"""

    repo = "acme/widgets"

    def __init__(self, labels: list[str], fail_at: int | None = None) -> None:
        self.cur = {"title": "題", "body": "元", "state": "open", "milestone": None, "assignees": [], "labels": list(labels),
                    "updated_at": UPDATED}  # fmt: skip
        self.fail_at = fail_at
        self.writes: list[tuple[str, str, object]] = []

    def rest(self, method: str, path: str, body: object = None) -> dict:
        if method == "GET":
            return {**self.cur, "labels": [{"name": lb} for lb in self.cur["labels"]]}
        if self.fail_at is not None and len(self.writes) + 1 == self.fail_at:
            self.fail_at = None
            raise GitHubError(f"落ちた: {method} {path}", 500)
        self.writes.append((method, path.removeprefix("/repos/acme/widgets/issues/9"), body))
        if method == "PATCH":
            self.cur.update({k: v for k, v in body.items() if k in ("title", "body", "state")})
        elif method == "POST":
            self.cur["labels"] += [lb for lb in body["labels"] if lb not in self.cur["labels"]]
        else:
            self.cur["labels"].remove(path.rsplit("/", 1)[1])
        return {}


def _stub_plan(gh: StubRest) -> dict:
    changes = {"body": "新", "add_labels": ["bug"], "remove_labels": ["old", "stale"]}
    act = {"number": 9, "verdict": "追記が要る", "updated_at": UPDATED, "digest": model.snapshot_digest(gh.cur), "changes": changes}
    return {"actions": [act]}


def _written(labels: list[str], body: str = "新") -> str:
    """StubRest の Issue へ本文 `body` と `labels` を書いた後の要約値。"""
    return model.snapshot_digest({"title": "題", "body": body, "state": "open", "milestone": None, "labels": labels})


def _journal_rows(tmp_path: Path) -> list[dict]:
    return list(actions.Journal(tmp_path).rows.values())


def test_write_order_and_applied_record(tmp_path):
    gh = StubRest(["old", "stale", "keep"])
    got = actions.apply_actions(gh, actions.Journal(tmp_path), _stub_plan(gh))
    assert gh.writes == [("POST", "/labels", {"labels": ["bug"]}), ("PATCH", "", {"body": "新"}),
                         ("DELETE", "/labels/old", None), ("DELETE", "/labels/stale", None)]  # fmt: skip
    assert got["buckets"]["applied"] == [9] and got["items"][0]["reason"] == "body, +bug, -old, -stale"
    digest = _written(["keep", "bug"])
    assert _journal_rows(tmp_path) == [
        {"result": "applied", "fields": ["body"], "add_labels": ["bug"], "remove_labels": ["old", "stale"], "digest": digest}
    ]


def test_write_failing_first_leaves_no_record(tmp_path):
    gh = StubRest(["old", "stale"], fail_at=1)
    got = actions.apply_actions(gh, actions.Journal(tmp_path), _stub_plan(gh))
    assert got["buckets"]["failed"] == [9] and got["failed"] == [{"number": 9, "error": "落ちた: POST /repos/acme/widgets/issues/9/labels"}]
    assert gh.writes == [] and _journal_rows(tmp_path) == []


def test_write_failing_midway_records_partial_digest_and_resumes(tmp_path):
    gh = StubRest(["old", "stale"], fail_at=4)
    plan = _stub_plan(gh)
    got = actions.apply_actions(gh, actions.Journal(tmp_path), plan)
    # ラベルの追加・本文・1 つ目の外しまで書けて、2 つ目の外しで落ちる
    assert got["buckets"]["failed"] == [9] and [w[0] for w in gh.writes] == ["POST", "PATCH", "DELETE"]
    assert _journal_rows(tmp_path) == [{"result": "partial", "digest": _written(["stale", "bug"])}]
    # 打ち直しは自分の書き込みを並行の更新と取り違えず、残りだけを書く
    again = actions.apply_actions(gh, actions.Journal(tmp_path), plan)
    assert again["buckets"]["applied"] == [9] and again["items"][0]["reason"] == "-stale"
    assert gh.writes[3:] == [("DELETE", "/labels/stale", None)] and gh.cur["labels"] == ["bug"]
    assert _journal_rows(tmp_path)[0]["result"] == "applied" and _journal_rows(tmp_path)[0]["remove_labels"] == ["stale"]


def test_write_failing_after_labels_records_partial(tmp_path):
    gh = StubRest(["old"], fail_at=2)
    got = actions.apply_actions(gh, actions.Journal(tmp_path), _stub_plan(gh))
    assert got["buckets"]["failed"] == [9] and gh.writes == [("POST", "/labels", {"labels": ["bug"]})]
    assert _journal_rows(tmp_path) == [{"result": "partial", "digest": _written(["old", "bug"], body="元")}]


def test_apply_adds_the_rank_section_to_a_description_without_one(repo_dir, fake, run_issues, tmp_path):
    for n in range(1, 9):
        fake.issue(n, milestone="01")
    fake.milestones = {"01": 1}
    fake.descriptions = {1: "目的"}
    ranked = _rank(run_issues, tmp_path)
    got = _apply(run_issues, tmp_path, {"rank": ranked["metrics"]["digest"]})
    assert got["status"] == "ok" and got["metrics"]["tables"]["written"] == ["01"]
    assert fake.descriptions[1].startswith("目的\n\n### 順位\n\n| 順位 |")


def test_the_body_of_a_verify_issue_is_not_rewritten(repo_dir, fake, run_issues, tmp_path):
    """`ndf verify` は「確かめる行」のセクションだけを読むので、棚卸しが本文に行を足しても確かめられずに残る（#7188）。"""
    fake.issue(6, body="## 確かめる行\n\n- #1: check: ci: 見る", labels=("ndf: verify",))
    appended = {"body": "## 確かめる行\n\n- #1: check: ci: 見る\n\n## 追記\n\n- #2: check: ci: 見る"}
    verdict = next(v for v in actions_decide.VERDICTS if v.startswith("追記"))
    got = _apply(run_issues, tmp_path, {"actions": [_act(fake, 6, verdict, appended)]})
    assert got["metrics"]["returned"] == [6] and got["metrics"]["applied"] == []
    assert fake.issues[6]["body"].endswith("- #1: check: ci: 見る") and fake.writes == []
