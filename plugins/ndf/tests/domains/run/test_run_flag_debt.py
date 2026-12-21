"""外す時機を過ぎたフィーチャートグルを `ndf run --release` が数えて起票する（`flag_debt`。#6710。本物の git と、偽の GitHub）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest

from ndf.domains.run import flag_debt, refactoring, start_conditions
from ndf.domains.run import release as run_release

from . import test_run_release

made = test_run_release.made  # 1.2.3 を出した後のリポジトリと偽の GitHub


class LabeledHub(test_run_release.Hub):
    """起票した Issue の本文を読み、ラベルを付けられる偽の GitHub。"""

    def _filed(self, number: int) -> dict[str, Any]:
        return next(i for i in self.issues if i["number"] == number)

    def rest(self, method: str, path: str, payload: dict | None = None) -> dict:
        if path.endswith("/labels"):
            issue = self._filed(int(path.split("/")[-2]))
            issue["labels"] = (payload or {})["labels"]
            return issue
        return super().rest(method, path, payload)

    def issue_body(self, number: int) -> SimpleNamespace:
        return SimpleNamespace(body=self._filed(number)["body"])


@pytest.fixture(autouse=True)
def _labeled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(test_run_release, "Hub", LabeledHub)


def _flagged(made: SimpleNamespace, since: str, on_since: str | None, unit_dir: str = "plugins/sample") -> None:
    """1.1.0 も出していたリポジトリのユニットの設定のスキーマに、フィーチャートグルを 1 つ入れる。"""
    rules = {"since": since, "on_since": on_since, "issue": 7}
    schema = {"properties": {"features": {"properties": {"digest": {"type": "boolean", "x-ndf": rules}}}}}
    test_run_release._write(made.work, f"{unit_dir}/{flag_debt.SCHEMA}", schema)
    git_sandbox.sh(made.work, "add", "-A")
    git_sandbox.sh(made.work, "commit", "-q", "-m", "Merge pull request #6 from o/flag")
    git_sandbox.sh(made.work, "tag", "sample--v1.1.0", "sample--v1.2.3^{commit}")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main", "--tags")


def test_issue_6710_既定を_On_にして_2_つ目の_MINOR_に達したフラグは外すリファクタリングの_Issue_になる(made: SimpleNamespace) -> None:
    _flagged(made, "1.0.0", "1.1.0")
    got = run_release.release("minor", made.work)["debt"]
    (issue,) = made.hub.issues
    assert got["flags"] == [{"flag": "features.digest", "kind": "remove", "since": "1.1.0", "minors": 2, "issue": issue["html_url"]}]
    assert refactoring.is_refactoring(issue["title"]) and "features.digest" in issue["title"]
    assert "labels" not in issue  # 決めることは無いので、待たずに流せる


def test_issue_6710_既定で_On_にしないまま_3_つの_MINOR_に達したフラグは決める_Issue_になり決まるまで待つ(made: SimpleNamespace) -> None:
    _flagged(made, "1.0.0", None)
    got = run_release.release("minor", made.work)["debt"]
    (issue,) = made.hub.issues
    assert got["flags"] == [{"flag": "features.digest", "kind": "decide", "since": "1.0.0", "minors": 3, "issue": issue["html_url"]}]
    assert not refactoring.is_refactoring(issue["title"])
    assert issue["labels"] == [start_conditions.LABEL]
    assert [c["kind"] for c in start_conditions.read_conditions(issue["body"])] == [start_conditions.DECIDE]


@pytest.mark.parametrize("on_since", ["1.1.0", None])
def test_issue_6710_時機の前のフラグは数えず起票しない(made: SimpleNamespace, on_since: str | None) -> None:
    _flagged(made, "1.0.0", on_since)
    got = run_release.release("patch", made.work)["debt"]
    assert not {"flags", "flags_error"} & set(got) and made.hub.issues == []


def test_issue_6710_同じフラグの開いた_Issue_があれば次の版上げで重ねて起票しない(made: SimpleNamespace) -> None:
    _flagged(made, "1.0.0", "1.1.0")
    first = run_release.release("minor", made.work)["debt"]["flags"][0]["issue"]
    _merge_change(made)
    again = run_release.release("patch", made.work)
    assert (again["version"], again["debt"]["flags"][0]["issue"], len(made.hub.issues)) == ("1.3.1", first, 1)


def _merge_change(made: SimpleNamespace) -> None:
    """次の版上げに入る PR を main へ入れる。"""
    git_sandbox.sh(made.work, "pull", "-q", "origin", "main")
    git_sandbox.sh(made.work, "commit", "-q", "--allow-empty", "-m", "Merge pull request #7 from o/next")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")


def test_issue_6710_出すユニットのものでないスキーマのフラグは数えない(made: SimpleNamespace) -> None:
    _flagged(made, "1.0.0", "1.1.0", unit_dir="plugins/other")
    assert "flags" not in run_release.release("minor", made.work)["debt"]
    assert made.hub.issues == []


def test_issue_6710_フラグを読めなくてもバージョンは出し終え理由を返す(made: SimpleNamespace) -> None:
    _flagged(made, "1.0.0", "読めない値")
    got = run_release.release("minor", made.work)
    assert got["version"] == "1.3.0" and "読めない値" in got["debt"]["flags_error"]
    assert got["debt"]["exceeded"] == []  # 負債の測定の結果は残す


@pytest.mark.parametrize(
    ("since", "version", "released", "minors"),
    [
        ("12.5.0", "12.5.9", ["12.5.0", "12.5.8"], 0),  # PATCH は数えない
        ("12.5.0", "12.7.0", ["12.4.0", "12.5.0", "12.6.0", "12.6.1"], 2),
        ("12.9.0", "13.0.0", ["12.8.0", "12.9.0"], 1),  # MAJOR の版上げも 1 つ
        ("12.8.0", "13.1.0", ["12.8.0", "12.9.0", "13.0.0", "14.0.0"], 3),  # 後のバージョンは数えない
    ],
)
def test_issue_6710_過ぎた_MINOR_は出したバージョンから数える(since: str, version: str, released: list[str], minors: int) -> None:
    assert flag_debt.minors_after(since, version, released) == minors
