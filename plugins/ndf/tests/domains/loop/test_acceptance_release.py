"""`ndf loop acceptance show --release`（`ndf.domains.loop.acceptance_release`。#4735 の詳細設計の「確認の記録」）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from ndf.adapters.github import Authored
from ndf.contracts import result
from ndf.core.requirements_decide import Doc, parse_doc
from ndf.domains.loop import cli as loop_cli
from ndf.domains.records import requirements_cmd
from ndf.domains.release import acceptance_record
from ndf.domains.release import acceptance_record_decide as ard

RUN, OTHER_RUN = "5d1c9e0a44b7", "0123456789ab"
VERSION = "1.2.4"


def _doc(issue: int, *criteria: str) -> Doc:
    text = f"元の Issue: https://github.com/o/r/issues/{issue}\n\n## 受け入れ条件\n\n" + "".join(f"- [ ] {c}\n" for c in criteria)
    return parse_doc(f"issues/issue-{issue}-requirements.md", text.encode(), source="release", commit="c" * 40, repo="o/r")


DOCS = {7: _doc(7, "甲", "乙"), 8: _doc(8, "丙")}


def _table(doc: Doc, *rows: tuple[str, str, str]) -> dict[str, Any]:
    return {"requirements": doc.path, "rows": [{"criterion": c, "kind": k, "means": m} for c, k, m in rows]}


def _map(*more: ard.RunEntry) -> ard.AcceptanceMap:
    d7, d8 = DOCS[7].criteria, DOCS[8].criteria
    runs = (
        ard.RunEntry(
            21,
            "h" * 40,
            "b" * 40,
            "2026-11-01T00:00:00Z",
            (7, 8),
            OTHER_RUN,
            "standard",
            (_table(DOCS[7], (d7[0].digest, "マージ前", "古い")),),
        ),
        ard.RunEntry(
            22,
            "i" * 40,
            "b" * 40,
            "2026-11-02T00:00:00Z",
            (7,),
            RUN,
            "standard",
            (_table(DOCS[7], (d7[1].digest, "リリース後", ""), ("ffffffffffff", "マージ前", "直す前")),),
        ),
        ard.RunEntry(
            23, "j" * 40, "b" * 40, "2026-11-01T12:00:00Z", (8,), RUN, "standard", (_table(DOCS[8], (d8[0].digest, "マージ前", "test_c")),)
        ),
        ard.RunEntry(24, "k" * 40, "b" * 40, "2026-11-01T00:00:00Z", (9,), "", "legacy-refactor", ()),
        *more,
    )
    m = ard.AcceptanceMap("c" * 40, None, None, runs, {}, VERSION, None)
    return m._replace(targets=ard.first_targets(m))


class _Hub:
    repo = "o/r"

    def __init__(self, *maps: ard.AcceptanceMap) -> None:
        self.bodies = [ard.render_acceptance(maps[0], 30)] + [ard.render_acceptance(m, 30, "直した") for m in maps[1:]]

    def comments(self, number: int) -> list[Authored]:
        return [Authored("octocat", "OWNER", b) for b in self.bodies]

    def trusts(self, authored: Authored) -> bool:
        return True


@pytest.fixture
def show(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, last_result) -> Callable[..., dict]:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", "https://github.com/o/r.git"], check=True)
    asked: list[list[int]] = []

    def released(git, remote, m, numbers, repo):
        asked.append(list(numbers))
        return [DOCS[n] for n in numbers]

    monkeypatch.setattr(acceptance_record, "released_docs", released)
    state: dict[str, Any] = {"hub": _Hub(_map()), "asked": asked}
    monkeypatch.setattr(requirements_cmd, "hub_of", lambda repo: state["hub"])

    def run(*issues: int, targets: ard.AcceptanceMap | None = None) -> dict:
        saved = tmp_path / "records.json"
        rows = ard.target_rows(None, targets or _map())
        saved.write_text(json.dumps({"outputs": {"acceptance_targets": rows}}), encoding="utf-8")
        argv = [x for n in issues for x in ("--issue", str(n))]
        argv += ["--release", "30", "--version", VERSION, "--records", str(saved)]
        loop_cli.main(["--cwd", str(tmp_path), "acceptance", "show", *argv])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == []
        return got

    run.state = state  # type: ignore[attr-defined]
    return run


def test_show_release_returns_each_issue_the_rows_of_its_latest_run(show) -> None:
    got = show(7, 8, 9)
    assert got["status"] == "ok"
    by = {i["issue"]: i for i in got["items"]}
    # #7 は最も新しくマージした #22 の行だけ。条件の文が変わった行は数えない。#8 は #23
    assert (by[7]["pr"], by[7]["run"], [(c["number"], c["kind"]) for c in by[7]["checks"]]) == (22, RUN, [(2, "リリース後")])
    assert [s["digest"] for s in by[7]["skipped"]] == ["ffffffffffff"]
    assert (by[8]["pr"], [c["means"] for c in by[8]["checks"]]) == (23, ["test_c"])
    assert by[7]["body"] == DOCS[7].body and by[7]["source"] == "release"
    # すべての実行が legacy-refactor の #9 だけが「要求仕様書なし」で、要求仕様書を読まない
    assert by[9]["kind"] == "requirements" and "checks" not in by[9]
    assert show.state["asked"] == [[7, 8]]


def test_show_release_stops_when_records_is_older_than_a_correction(show) -> None:
    before = _map()
    fixed = before._replace(targets={**before.targets, 7: "999999999999"})
    show.state["hub"] = _Hub(before, fixed)
    got = show(8, targets=before)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "precondition" and "records" in got["cause"]["detail"]
    # 訂正で Issue が足されただけでも止まる（--issue に渡していない Issue でも）
    added = before._replace(targets={**before.targets, 10: "aaaaaaaaaaaa"})
    show.state["hub"] = _Hub(before, added)
    assert show(8, targets=before)["cause"]["kind"] == "precondition"
    assert show(8, targets=added)["status"] == "ok"


def test_show_release_without_a_chosen_run_returns_no_rows(show) -> None:
    m = _map(ard.RunEntry(25, "l" * 40, "b" * 40, "2026-11-03T00:00:00Z", (8,), "", "", ()))
    show.state["hub"] = _Hub(m)
    (item,) = show(8, targets=m)["items"]
    assert (item["pr"], item["run"], item["checks"]) == (25, "", [])
