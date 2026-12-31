"""`ndf.domains.run.release_checks`: 版上げに含まれる PR の残った確認を、同じ機会に済ませられる小さな Issue に分ける（#6453・#7065）。"""

from __future__ import annotations

import re
from datetime import date
from types import SimpleNamespace
from typing import Any

import pytest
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
        self.rows[number] = {"number": number, "title": title, "body": body, "state": "open", "labels": list(labels), "user": {"id": 1}}

    def nodes(self, numbers: list[int], node: str, _fields: str) -> dict[int, dict]:
        assert node == "issue"
        out = {}
        for n in numbers:
            row = self.rows.get(n)
            out[n] = {} if row is None else {
                "state": row["state"].upper(), "body": row["body"], "labels": {"nodes": [{"name": x} for x in row["labels"]]},
                "milestone": None,
            }  # fmt: skip
        return out

    def pages(self, path: str, query: dict) -> list[dict]:
        assert path == "/repos/o/r/issues" and query["state"] == "all"
        rows = [r for r in self.rows.values() if query["labels"] in r["labels"]]
        return [{**r, "html_url": f"https://github.com/o/r/issues/{r['number']}"} for r in rows]

    def viewer(self) -> SimpleNamespace:
        return SimpleNamespace(login="runner", account_id=1)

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


def _checks(hub: Hub, version: str = "1.2.4") -> dict[str, dict[str, Any]]:
    """`version` の確認の Issue（機会の名前 → 行）。"""
    head = f"v{version} の確認: "
    return {r["title"].removeprefix(head): r for r in hub.rows.values() if r["title"].startswith(head)}


def _texts(row: dict[str, Any]) -> list[str]:
    return [c["text"] for c in start_conditions.read_conditions(row["body"])]


PULLS = {5: "変更\n\nRefs #3\n", 6: "変更\n\nRefs #4\n", 7: "変更\n\nRefs #3\n"}


def _gathered(hub: Hub, version: str = "1.2.4", gate: str = GATE) -> list[int]:
    return release_checks.gather_into(GitHubIssues.of(hub), version, gate, PULLS)


def _release(hub: Hub, version: str = "1.2.4") -> None:
    release_checks.move_on_release(GitHubIssues.of(hub), version)


def _guided(what: str, place: str, detail: str | None = None) -> str:
    return human_guide.with_guide(f"human: {what}", human_guide.Guide("https://example.com/list", "押す", "表が出る", place, detail))


def test_確認は_AI_の行を環境ごとに_人の行を行える場所ごとに分けて起票し_行の手順と元の_Issue_を引き継ぐ() -> None:
    hub = Hub()
    phone, mac = _guided("件数を見る", "スマートフォン"), _guided("起動を見る", "特定の OS の実機", "macOS")
    hub.add(3, _conditions(f"- {phone}", f"- {mac}", "- [x] check: pc: 済んだ行", "- check: screen: 件数を見る", "- human: 手順の無い行"))
    hub.add(4, _conditions("- check: device: 実機で起動する", "- check: screen: 並びを見る"))
    numbers = _gathered(hub)
    found = _checks(hub)
    assert sorted(r["number"] for r in found.values()) == sorted(numbers)
    gate = f"count: `{GATE}` >= 1"  # 版上げの PR のマージまで、ndf verify は確かめ始めない
    assert {name: _texts(r) for name, r in found.items()} == {
        "AI（環境 device）": [gate, "check: device: 実機で起動する（#4・PR #6）"],
        "AI（環境 screen）": [gate, "check: screen: 件数を見る（#3・PR #5）", "check: screen: 並びを見る（#4・PR #6）"],
        "人（スマートフォン）": [gate, f"{phone}（#3・PR #5）"],
        "人（特定の OS の実機: macOS）": [gate, f"{mac}（#3・PR #5）"],
        "人（行える場所の記載なし）": [gate, "human: 手順の無い行（#3・PR #5）"],
    }
    assert all(set(r["labels"]) == {start_conditions.LABEL, release_checks.LABEL} for r in found.values())
    assert release_checks.origin_numbers(found["AI（環境 screen）"]["body"]) == [3, 4]
    assert hub.rows[3]["state"] == "open"  # 元の Issue はリリースまで閉じない


def test_issues_with_other_conditions_left_or_without_the_waiting_label_are_not_gathered() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る", "- after: #9"))  # 前の Issue を待つ行は、元の Issue に残す
    hub.add(4, _conditions("- human: 画面を見る"), labels=())  # 条件待ちでない
    assert _gathered(hub) == []
    assert not [r for r in hub.rows.values() if release_checks.LABEL in r["labels"]]


def test_gathering_again_files_no_second_issue() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る", "- check: pc: 起動する"))
    _gathered(hub)
    hub.rows[3]["body"] = _conditions("- check: pc: 画面を見る")  # 承認を待つ間に、元の Issue の行の文が変わった
    before = dict(hub.rows)
    assert _gathered(hub) == [] and hub.rows == before


def test_起票の途中で止まっても_実行し直すと残りだけを起票する(monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る", "- check: pc: 起動する", "- check: screen: 件数を見る"))
    real = hub.rest

    def failing(method: str, path: str, payload: dict | None = None) -> dict:
        if method == "POST" and path.endswith("/issues") and _checks(hub):
            raise OSError("途中で止まった")
        return real(method, path, payload)

    with monkeypatch.context() as patched:
        patched.setattr(hub, "rest", failing)
        with pytest.raises(OSError):
            _gathered(hub)
    assert len(_checks(hub)) == 1
    assert len(_gathered(hub)) == 2 and _gathered(hub) == []
    assert sorted(t for r in _checks(hub).values() for t in _texts(r)[1:]) == [
        "check: pc: 起動する（#3・PR #5）",
        "check: screen: 件数を見る（#3・PR #5）",
        "human: 画面を見る（#3・PR #5）",
    ]


def test_リリースは元の_Issue_を閉じ_前のバージョンの確認の_Issue_は移さず閉じずに残す() -> None:
    hub = Hub()
    old = f"{release_checks.MARK}\n{_conditions('- human: 前のバージョンの確認（#1・PR #2）', '- human: 画面を見る（#3・PR #2）')}"
    hub.add(50, old, (start_conditions.LABEL, release_checks.LABEL), "v1.2.3 の確認")
    hub.add(3, _conditions("- human: 画面を見る", "- check: pc: 起動する", "- check: screen: 件数を見る"))
    pc, screen = _gathered(hub)
    assert set(_checks(hub)) == {"AI（環境 pc）", "AI（環境 screen）"}  # 前の Issue にある行は、もう一度起票しない
    for _ in range(2):  # もう一度実行しても閉じ直さない
        _release(hub)
    assert hub.rows[3]["state"] == "closed" and len(hub.comments[3]) == 1
    assert f"#{pc}" in hub.comments[3][0] and f"#{screen}" in hub.comments[3][0]
    assert (hub.rows[50]["state"], hub.rows[50]["body"]) == ("open", old) and 50 not in hub.comments
    assert [len(_texts(r)) for r in _checks(hub).values()] == [2, 2]


def test_1_つにまとめた前の形の確認の_Issue_があるバージョンは_分けた_Issue_を足さない() -> None:
    hub = Hub()
    body = f"{release_checks.MARK}\n{_conditions('- human: 画面を見る（#3・PR #5）')}\n{release_checks.ORIGINS}\n\n- #3（PR #5）\n"
    hub.add(50, body, (start_conditions.LABEL, release_checks.LABEL), "v1.2.4 の確認")
    hub.add(3, _conditions("- human: 画面を見る"))
    assert _gathered(hub) == []
    _release(hub)
    assert (hub.rows[3]["state"], hub.rows[50]["state"]) == ("closed", "open")


def test_出さずにやめたバージョンの確認は閉じ_出すバージョンで起票し直す() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る"))
    (dropped,) = _gathered(hub)
    (made,) = _gathered(hub, "1.3.0", "is:pr is:merged head:release/v1.3.0")
    assert (hub.rows[dropped]["state"], hub.rows[made]["state"]) == ("closed", "open")
    assert "human: 画面を見る（#3・PR #5）" in _texts(hub.rows[made])


def test_release_without_checks_changes_nothing() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る"))
    _release(hub)
    assert hub.rows[3]["state"] == "open" and hub.comments == {}


def test_approval_material_sums_the_rows_left() -> None:
    hub = Hub()
    assert release_checks.confirmations_note(GitHubIssues.of(hub), "1.2.4") == "v1.2.4 に残る確認は無い"
    hub.add(3, _conditions("- human: 画面を見る", "- check: screen: 件数を見る"))
    hub.add(4, _conditions("- check: device: 起動する"))
    numbers = _gathered(hub)
    note = release_checks.confirmations_note(GitHubIssues.of(hub), "1.2.4")
    assert "残り 3 件（AI が確かめる 2 件・人の確認 1 件）" in note
    assert len(numbers) == 3 and all(f"issues/{n}" in note for n in numbers)


def _waits(body: str) -> dict[str, Any]:
    return start_waits.refreshed_waits([{"number": 101, "updated_at": "t", "body": body}], [])[0]


def _only(hub: Hub) -> dict[str, Any]:
    (row,) = _checks(hub).values()
    return row


def test_a_settled_summary_with_only_human_rows_is_closed_instead_of_run() -> None:
    hub = Hub()
    hub.add(3, _conditions("- human: 画面を見る"))
    _gathered(hub)
    assert start_waits.verified(_waits(_only(hub)["body"]))
    assert not start_waits.verified(_waits(_conditions("- human: 画面を見る")))  # 確認の Issue でない Issue は今までどおり流す


def test_check_rows_of_the_summary_wait_for_the_release_merge() -> None:
    hub = Hub()
    hub.add(4, _conditions("- check: device: 起動する"))
    _gathered(hub)
    row = _waits(_only(hub)["body"])
    assert verify_plan.checkable_rows([row]) == []
    for c in row["awaiting"]:
        c["met"] = c["met"] or c["kind"] == start_conditions.COUNT
    assert [r["environment"] for r in verify_plan.checkable_rows([row])] == ["device"]


def test_測り直しの行は別の_Issue_で日付を外し_リリースの日から数え直し_もう一度実行しても動かない() -> None:
    row = remeasure.row_text({"environment": "pc", "metric": "起動の秒", "value": "4 秒"}, 14)
    assert row is not None
    hub = Hub()
    hub.add(3, _conditions(f"- {remeasure.dated(row, date(2020, 1, 1))}", "- check: pc: 起動する"))  # マージの日から数えた日付
    _gathered(hub)
    made = _checks(hub)["AI（環境 pc の測り直し）"]
    assert _texts(made)[1:] == [f"{row}（#3・PR #5）"] and _texts(_checks(hub)["AI（環境 pc）"])[1:] == ["check: pc: 起動する（#3・PR #5）"]
    _release(hub)
    released = made["body"]
    (text,) = _texts(made)[1:]
    assert "2020-01-15" not in released and remeasure.undated(text) == f"{row}（#3・PR #5）" != text
    _release(hub)
    assert made["body"] == released
