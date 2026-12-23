"""`ndf.domains.run.release_checks`: 版上げに含まれる PR の残った確認を、バージョンごとの「v<バージョン> の確認」の Issue 1 つにまとめる（#6453）。"""

from __future__ import annotations

import re
from datetime import date
from types import SimpleNamespace
from typing import Any

from ndf.domains.queue import start_waits, verify_plan
from ndf.domains.run import human_guide, release_checks, remeasure, start_conditions
from ndf.domains.run.issues import GitHubIssues

WAITING = {"nodes": [{"name": start_conditions.LABEL}]}
GATE = "is:pr is:merged head:release/v1.2.4"


class Hub:
    """まとめに使う分だけの GitHub。Issue は番号 → REST の行（`title`・`body`・`state`・`labels`）で持つ。"""

    repo = "o/r"

    def __init__(self) -> None:
        self.rows: dict[int, dict[str, Any]] = {}
        self.comments: dict[int, list[str]] = {}

    def add(self, number: int, body: str, labels: tuple[str, ...] = (start_conditions.LABEL,), title: str = "t") -> None:
        self.rows[number] = {"number": number, "title": title, "body": body, "state": "open", "labels": list(labels)}

    def nodes(self, numbers: list[int], node: str, _fields: str) -> dict[int, dict]:
        assert node == "issue"
        out = {}
        for n in numbers:
            row = self.rows.get(n)
            out[n] = {} if row is None else {
                "state": row["state"].upper(), "body": row["body"], "labels": {"nodes": [{"name": x} for x in row["labels"]]}
            }  # fmt: skip
        return out

    def pages(self, path: str, query: dict) -> list[dict]:
        assert path == "/repos/o/r/issues" and query["state"] == "all"
        rows = [r for r in self.rows.values() if query["labels"] in r["labels"]]
        return [{**r, "html_url": f"https://github.com/o/r/issues/{r['number']}"} for r in rows]

    def issue_body(self, number: int) -> SimpleNamespace:
        return SimpleNamespace(body=self.rows[number]["body"])

    def rest(self, method: str, path: str, payload: dict | None = None) -> dict:
        if method == "POST" and path == "/repos/o/r/issues":
            number = max([100, *self.rows]) + 1
            self.add(number, payload["body"], tuple(payload["labels"]), payload["title"])
            return {"number": number}
        found = re.fullmatch(r"/repos/o/r/issues/(\d+)(/comments)?", path)
        assert found is not None, path
        number = int(found[1])
        if found[2]:
            self.comments.setdefault(number, []).append(payload["body"])
        elif method == "PATCH":
            self.rows[number].update(payload)
        return self.rows[number]


def _conditions(*lines: str) -> str:
    return f"本文\n\n{start_conditions.HEADING}\n\n" + "\n".join(lines) + "\n"


def _summary(hub: Hub, version: str = "1.2.4") -> dict[str, Any]:
    return next(r for r in hub.rows.values() if r["title"] == f"v{version} の確認")


def _gathered(hub: Hub) -> int | None:
    pulls = {5: "変更\n\nRefs #3\n", 6: "変更\n\nRefs #4\n", 7: "変更\n\nRefs #3\n"}
    return release_checks.gather_into(GitHubIssues.of(hub), "1.2.4", GATE, pulls)


def test_rows_of_the_included_issues_go_into_one_issue_grouped_by_environment() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 本人のアカウントでログインし直す", "- [x] check: pc: 済んだ行", "- check: screen: 一覧の件数を見る"))
    hub.add(4, _conditions("- check: device: 実機で起動する"))
    number = _gathered(hub)
    summary = _summary(hub)
    assert number == summary["number"] and set(summary["labels"]) == {start_conditions.LABEL, release_checks.LABEL}
    rows = [c["text"] for c in start_conditions.read_conditions(summary["body"])]
    assert rows == [
        f"count: `{GATE}` >= 1",  # 版上げの PR のマージまで、ndf verify は確かめ始めない
        "check: device: 実機で起動する（#4・PR #6）",
        "check: screen: 一覧の件数を見る（#3・PR #5）",
        "human: 本人のアカウントでログインし直す（#3・PR #5）",
    ]
    assert release_checks.origin_numbers(summary["body"]) == [3, 4]
    assert hub.rows[3]["state"] == "open"  # 元の Issue はリリースまで閉じない


def test_issues_with_other_conditions_left_or_without_the_waiting_label_are_not_gathered() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る", "- after: #9"))  # 確認のほかの条件が残る
    hub.add(4, _conditions("- human: 画面を見る"), labels=())  # 条件待ちでない
    assert _gathered(hub) is None
    assert not [r for r in hub.rows.values() if release_checks.LABEL in r["labels"]]


def test_gathering_again_files_no_second_issue() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る"))
    first = _gathered(hub)
    assert _gathered(hub) == first
    assert len([r for r in hub.rows.values() if release_checks.LABEL in r["labels"]]) == 1


def test_release_closes_the_original_issues_and_moves_the_previous_summary_rows() -> None:
    hub = Hub()
    old = _conditions("- [x] check: screen: 済んだ（#1・PR #2）", "- human: 前のバージョンの確認（#1・PR #2）", "- count: `x` >= 1")
    hub.add(50, f"{release_checks.MARK}\n{old}", (start_conditions.LABEL, release_checks.LABEL), "v1.2.3 の確認")
    hub.add(3, _conditions("- human: 画面を見る"))
    number = _gathered(hub)
    assert release_checks.move_on_release(GitHubIssues.of(hub), "1.2.4") == number
    assert hub.rows[3]["state"] == "closed" and f"#{number}" in hub.comments[3][0]
    assert hub.rows[50]["state"] == "closed" and f"#{number}" in hub.comments[50][0]
    rows = [c["text"] for c in start_conditions.read_conditions(_summary(hub)["body"])]
    assert rows[-1] == "human: 前のバージョンの確認（#1・PR #2）" and "check: screen: 済んだ（#1・PR #2）" not in rows
    release_checks.move_on_release(GitHubIssues.of(hub), "1.2.4")  # もう一度実行しても閉じ直さず、行を重ねない
    assert len(hub.comments[3]) == 1 and len(hub.comments[50]) == 1
    assert [c["text"] for c in start_conditions.read_conditions(_summary(hub)["body"])] == rows


def test_手順と行える場所は_元の_Issue_からまとめへも_次のまとめへも行と一緒に移る() -> None:
    guide = human_guide.Guide("https://example.com/list", "絞り込みを押す", "件数が減る", "特定の OS の実機", "iOS")
    old = human_guide.with_guide("human: 起動を見る", guide._replace(place="スマートフォン", detail=None))
    hub = Hub()
    hub.add(50, _conditions(f"- {old}（#1・PR #2）"), (start_conditions.LABEL, release_checks.LABEL), "v1.2.3 の確認")
    hub.add(3, _conditions(f"- {human_guide.with_guide('human: 件数を見る', guide)}"))
    _gathered(hub)
    release_checks.move_on_release(GitHubIssues.of(hub), "1.2.4")
    rows = [c["text"] for c in start_conditions.read_conditions(_summary(hub)["body"]) if c["kind"] == start_conditions.HUMAN]
    assert [human_guide.without_guide(r) for r in rows] == ["human: 件数を見る", "human: 起動を見る"]
    assert [human_guide.read_guide(r) for r in rows] == [guide, guide._replace(place="スマートフォン", detail=None)]
    assert release_checks.row_origins(rows) == [1, 3]


def test_rows_of_the_previous_summary_are_not_moved_into_a_closed_summary() -> None:
    hub = Hub()
    hub.add(50, _conditions("- human: 前のバージョンの確認"), (start_conditions.LABEL, release_checks.LABEL), "v1.2.3 の確認")
    hub.add(3, _conditions("- human: 画面を見る"))
    number = _gathered(hub)
    hub.rows[number]["state"] = "closed"
    release_checks.move_on_release(GitHubIssues.of(hub), "1.2.4")
    assert hub.rows[50]["state"] == "open" and 50 not in hub.comments


def test_release_without_a_summary_changes_nothing() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る"))
    assert release_checks.move_on_release(GitHubIssues.of(hub), "1.2.4") is None
    assert hub.rows[3]["state"] == "open" and hub.comments == {}


def test_approval_material_names_the_rows_left() -> None:
    hub = Hub()
    assert release_checks.confirmations_note(GitHubIssues.of(hub), "1.2.4") == "v1.2.4 にまとめる確認は無い"
    hub.add(3, _conditions("- human: 画面を見る", "- check: screen: 件数を見る"))
    hub.add(4, _conditions("- check: device: 起動する"))
    _gathered(hub)
    note = release_checks.confirmations_note(GitHubIssues.of(hub), "1.2.4")
    assert "残り 3 件（AI が確かめる 2 件・人の確認 1 件）" in note
    assert f"issues/{_summary(hub)['number']}" in note


def _waits(body: str) -> dict[str, Any]:
    return start_waits.refreshed_waits([{"number": 101, "updated_at": "t", "body": body}], [])[0]


def test_a_settled_summary_with_only_human_rows_is_closed_instead_of_run() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る"))
    _gathered(hub)
    assert start_waits.verified(_waits(_summary(hub)["body"]))
    assert not start_waits.verified(_waits(_conditions("- human: 画面を見る")))  # まとめでない Issue は今までどおり流す


def test_check_rows_of_the_summary_wait_for_the_release_merge() -> None:
    hub = Hub()
    hub.add(4, _conditions("- check: device: 起動する"))
    _gathered(hub)
    row = _waits(_summary(hub)["body"])
    assert verify_plan.checkable_rows([row]) == []
    for c in row["awaiting"]:
        c["met"] = c["met"] or c["kind"] == start_conditions.COUNT
    assert [r["environment"] for r in verify_plan.checkable_rows([row])] == ["device"]


def test_測り直しの行はまとめで日付を外し_リリースの日から数え直し_もう一度実行しても動かない() -> None:
    row = remeasure.row_text({"environment": "pc", "metric": "起動の秒", "value": "4 秒"}, 14)
    hub = Hub()
    hub.add(3, _conditions(f"- {remeasure.dated(row, date(2020, 1, 1))}"))  # マージの日から数えた日付
    _gathered(hub)
    assert f"- {row}（#3・PR #5）" in _summary(hub)["body"]
    release_checks.move_on_release(GitHubIssues.of(hub), "1.2.4")
    released = _summary(hub)["body"]
    assert remeasure.undated(row) not in released and "2020-01-15" not in released
    rows = [c for c in start_conditions.read_conditions(released) if c["kind"] == start_conditions.CHECK]
    assert len(rows) == 1 and remeasure.undated(rows[0]["text"]) == f"{row}（#3・PR #5）" != rows[0]["text"]
    release_checks.move_on_release(GitHubIssues.of(hub), "1.2.4")
    assert _summary(hub)["body"] == released


def test_a_previous_summary_with_no_rows_left_is_closed_without_changing_the_new_one() -> None:
    # 現状固定（#6762）: move_on_release を分ける前の振る舞いを記録する
    hub = Hub()
    old = _conditions("- [x] human: 済んだ（#1・PR #2）", "- count: `x` >= 1")
    hub.add(50, f"{release_checks.MARK}\n{old}", (start_conditions.LABEL, release_checks.LABEL), "v1.2.3 の確認")
    hub.add(3, _conditions("- human: 画面を見る"))
    number = _gathered(hub)
    before = _summary(hub)["body"]
    assert release_checks.move_on_release(GitHubIssues.of(hub), "1.2.4") == number
    assert _summary(hub)["body"] == before
    assert hub.rows[50]["state"] == "closed" and hub.comments[50] == [f"残っていた確認は #{number}（v1.2.4 の確認）へ移した。"]
