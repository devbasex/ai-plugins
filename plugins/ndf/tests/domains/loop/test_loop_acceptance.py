"""`ndf loop acceptance`: 受け入れ条件の確認の区分の記録・読み取り・検証（#2144・#1682・#4735）。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from ndf.adapters import github
from ndf.contracts import result
from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import Doc, RequirementsError, parse_doc
from ndf.domains.loop import acceptance
from ndf.domains.loop import acceptance_decide as acc
from ndf.domains.loop import cli as loop_cli
from ndf.domains.release import acceptance_prune as prune_tables

RUN = "5d1c9e0a44b7"
OTHER_RUN = "0123456789ab"
BODY = "## 報告\n\nx\n"


def _doc(issue: int, *criteria: str) -> Doc:
    text = f"元の Issue: https://github.com/o/r/issues/{issue}\n\n## 受け入れ条件\n\n" + "".join(f"- [ ] {c}\n" for c in criteria)
    return parse_doc(f"issues/issue-{issue}-requirements.md", text.encode(), source="worktree", commit=None, repo="o/r")


DOC7 = _doc(7, "1 つ目", "2 つ目", "3 つ目（手動確認（マージ前）: arm64 で建てる）")


def _rows(body: str, doc: Doc = DOC7, run: str = RUN) -> dict[int, acc.Check]:
    return inputs.counted(inputs.read_tables(body).get((run, doc.path)), [(c.number, c.digest) for c in doc.criteria])


def _kinds(body: str, doc: Doc = DOC7, run: str = RUN) -> dict[int, tuple[str, str]]:
    return {n: (r.kind, r.means) for n, r in _rows(body, doc, run).items()}


# --- 表の書き換え（acceptance_decide.recorded_body） ---


def test_recording_adds_the_section_and_the_table_of_the_run_and_the_document():
    body = acc.recorded_body(BODY, RUN, DOC7.path, DOC7.criteria, {1: "pytest tests/x.py"}, [2])
    assert body.startswith(BODY.rstrip("\n")) and f"### 実行 {RUN} / {DOC7.path}" in body
    assert _kinds(body) == {1: ("マージ前", "pytest tests/x.py"), 2: ("リリース後", "")}
    again = acc.recorded_body(body, RUN, DOC7.path, DOC7.criteria, {3: "docker build で確かめた"}, [])
    assert set(_kinds(again)) == {1, 2, 3} and again.count(inputs.CHECKS_HEADING) == 1


def test_means_with_a_pipe_or_a_newline_round_trip_through_the_table():
    means = "pytest tests/x.py -q | tail -3\ngrep 'a\\|b' x"
    body = acc.recorded_body(BODY, RUN, DOC7.path, DOC7.criteria, {1: means}, [2])
    assert _kinds(body)[1] == ("マージ前", means)


def test_recording_changes_only_the_table_of_the_pointed_run():
    # 前の実行の record は後の実行の表を変えない。ほかの組の表とセクションの説明文は残る
    first = acc.recorded_body(BODY, OTHER_RUN, DOC7.path, DOC7.criteria, {1: "前の実行"}, [])
    noted = first.replace(inputs.CHECKS_HEADING + "\n", inputs.CHECKS_HEADING + "\n\n前提: arm64 の機械で確かめる\n")
    body = acc.recorded_body(noted, RUN, DOC7.path, DOC7.criteria, {2: "今の実行"}, [])
    assert _kinds(body, run=OTHER_RUN) == {1: ("マージ前", "前の実行")}
    assert _kinds(body) == {2: ("マージ前", "今の実行")}
    assert "前提: arm64 の機械で確かめる" in body
    assert acc.recorded_body(body, RUN, DOC7.path, DOC7.criteria, {2: "今の実行"}, []) == body


def test_reordering_keeps_the_rows_and_a_changed_criterion_is_unrecorded_but_kept():
    body = acc.recorded_body(BODY, RUN, DOC7.path, DOC7.criteria, {1: "a", 2: "b"}, [])
    swapped = _doc(7, "2 つ目", "1 つ目（直した）", "3 つ目（手動確認（マージ前）: arm64 で建てる）")
    assert _kinds(body, swapped) == {1: ("マージ前", "b")}
    # ハッシュ値の合わない行（直す前の「1 つ目」）は、record が消さずに残す
    again = acc.recorded_body(body, RUN, swapped.path, swapped.criteria, {}, [3])
    table = inputs.read_tables(again)[(RUN, swapped.path)]
    assert DOC7.criteria[0].digest in {r.version for r in table.rows}
    assert _kinds(again, swapped) == {1: ("マージ前", "b"), 3: ("リリース後", "")}


def test_a_table_in_an_html_comment_is_not_replaced():
    example = f"<!-- 記入例\n{inputs.CHECKS_HEADING}\n\n{acc.table_text(inputs.RunTable(RUN, DOC7.path, (inputs.TableRow('マージ前', '例', DOC7.criteria[0].digest, 1),)))}\n-->\n"
    body = acc.recorded_body(example, RUN, DOC7.path, DOC7.criteria, {1: "新しい"}, [])
    assert body.startswith(example.rstrip("\n")) and _kinds(body) == {1: ("マージ前", "新しい")}


@pytest.mark.parametrize(("pre", "post"), [({9: "x"}, []), ({1: "x"}, [1])])
def test_recording_refuses_unknown_numbers_and_both_kinds(pre, post):
    with pytest.raises(acc.AcceptanceError):
        acc.recorded_body(BODY, RUN, DOC7.path, DOC7.criteria, pre, post)


# --- コマンド ---


@pytest.fixture
def issue(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    held: dict[str, Any] = {"body": BODY, "docs": {7: DOC7}, "writes": []}

    def write(cwd: Path, n: int, body: str) -> None:
        held["writes"].append(body)
        held["body"] = body

    def find(cwd: Path, numbers: list[int], base: Optional[str]) -> dict[int, Doc]:
        missing = [n for n in numbers if n not in held["docs"]]
        if missing:
            raise RequirementsError(
                "incomplete", "要求仕様書が無い", [{"kind": "requirements", "name": f"#{n}", "reason": "無い"} for n in missing]
            )
        return {n: held["docs"][n] for n in numbers}

    monkeypatch.setattr(acceptance, "read_body", lambda cwd, n: held["body"])
    monkeypatch.setattr(acceptance, "read_bodies", lambda cwd, ns: {n: held["body"] for n in ns})
    monkeypatch.setattr(acceptance, "write_body", write)
    monkeypatch.setattr(acceptance, "find_docs", find)
    return held


@pytest.fixture
def loop(tmp_path: Path, capsys: pytest.CaptureFixture[str], last_result: Callable[[str], dict]) -> Callable[..., dict]:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)

    def run(*argv: str) -> dict[str, Any]:
        loop_cli.main(["--cwd", str(tmp_path), "acceptance", *argv])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == []
        return got

    return run


def _record(loop: Callable[..., dict], *argv: str, digest: str = DOC7.criteria_digest, run: str = RUN) -> dict:
    return loop("record", "--issue", "7", "--run", run, "--criteria-digest", digest, *argv)


def test_check_stops_as_incomplete_until_every_criterion_of_the_document_is_recorded(issue, loop):
    # 本文に条件が無くても、要求仕様書の条件の番号で書ける
    got = loop("check", "--issue", "7", "--run", RUN)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert [g["name"] for g in got["gaps"]] == ["1", "2", "3"]
    assert _record(loop, "--pre-merge", "1=pytest", "--pre-merge", "2=pytest", "--post-release", "3")["status"] == "ok"
    assert loop("check", "--issue", "7", "--run", RUN)["status"] == "ok"
    # 別の実行の表は数えない
    assert loop("check", "--issue", "7", "--run", OTHER_RUN)["status"] == "stopped"


def test_record_without_change_reads_once_and_does_not_write(issue, loop, monkeypatch):
    assert _record(loop, "--pre-merge", "1=pytest")["status"] == "ok" and len(issue["writes"]) == 1
    reads: list[int] = []
    monkeypatch.setattr(acceptance, "read_body", lambda cwd, n: (reads.append(n), issue["body"])[1])
    got = _record(loop, "--pre-merge", "1=pytest")
    assert got["status"] == "ok" and "変更なし" in got["summary"] and reads == [7] and len(issue["writes"]) == 1


@pytest.mark.parametrize(
    ("argv", "kind"),
    [
        (("--pre-merge", "9=x"), "invalid"),
        (("--pre-merge", "1=—"), "invalid"),
        (("--pre-merge", "1"), "invalid"),
    ],
)
def test_record_with_a_bad_argument_writes_nothing(issue, loop, argv, kind):
    got = _record(loop, *argv)
    assert got["status"] == "stopped" and got["cause"]["kind"] == kind and issue["writes"] == []


def test_record_with_another_criteria_digest_stops_as_check_failed(issue, loop):
    got = _record(loop, "--pre-merge", "1=pytest", digest="0" * 12)
    assert got["cause"]["kind"] == "check_failed" and DOC7.criteria_digest in got["cause"]["detail"] and issue["writes"] == []


def test_record_and_check_without_a_document_stop_as_incomplete(issue, loop):
    issue["docs"] = {}
    for got in (_record(loop, "--post-release", "1"), loop("check", "--issue", "7", "--run", RUN)):
        assert got["cause"]["kind"] == "incomplete" and [g["name"] for g in got["gaps"]] == ["#7"]
    assert issue["writes"] == []


@pytest.mark.parametrize("command", ["record", "check", "show"])
def test_record_check_and_show_require_the_run(tmp_path: Path, command: str):
    argv = ["--cwd", str(tmp_path), "acceptance", command, "--issue", "7"]
    with pytest.raises(SystemExit) as stopped:
        loop_cli.main(argv)
    assert stopped.value.code != 0


def test_a_run_of_another_form_is_refused(issue, loop):
    assert _record(loop, "--post-release", "1", run="main")["cause"]["kind"] == "invalid"


def _reverting(issue: dict[str, Any], monkeypatch: pytest.MonkeyPatch, times: int) -> None:
    # ロックの外の書き手が、書いた直後に本文を記録の前へ戻す（times 回まで）
    left = {"n": times}

    def write(cwd: Path, n: int, body: str) -> None:
        issue["body"] = BODY if left["n"] > 0 else body
        left["n"] -= 1

    monkeypatch.setattr(acceptance, "write_body", write)


def test_record_reapplies_when_the_row_was_reverted(issue, loop, monkeypatch):
    _reverting(issue, monkeypatch, 1)
    assert _record(loop, "--pre-merge", "1=pytest")["status"] == "ok"
    assert _kinds(issue["body"]) == {1: ("マージ前", "pytest")}


def test_record_with_a_literal_br_in_the_means_writes_once(issue, loop):
    # 手段のリテラルの `<br>` は表の読み戻しで改行になる。読み戻し同士で比べ、同じ本文を書き直さない（#3886 の r1-1）
    assert _record(loop, "--pre-merge", '1=grep "<br>" report.html')["status"] == "ok" and len(issue["writes"]) == 1
    assert _record(loop, "--pre-merge", '1=grep "<br>" report.html')["status"] == "ok" and len(issue["writes"]) == 1


def test_record_stops_as_incomplete_when_the_row_keeps_being_reverted(issue, loop, monkeypatch):
    _reverting(issue, monkeypatch, 100)
    got = _record(loop, "--pre-merge", "1=pytest", "--post-release", "2")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert [g["name"] for g in got["gaps"]] == ["7:1", "7:2"]


def _reverting_to(issue: dict[str, Any], monkeypatch: pytest.MonkeyPatch, prior: str) -> list[str]:
    # ロックの外の書き手が、書いた直後に本文を毎回 prior へ戻し続ける。書こうとした本文を返す
    tried: list[str] = []

    def write(cwd: Path, n: int, body: str) -> None:
        tried.append(body)
        issue["body"] = prior

    monkeypatch.setattr(acceptance, "write_body", write)
    issue["body"] = prior
    return tried


def test_unsettled_record_reports_each_gap_the_detail_and_the_items_of_the_last_body(issue, loop, monkeypatch):
    # 当て直す回数を変えると detail の回数と書く回数が追う。items は最後に読んだ本文（記録の前）から数える
    monkeypatch.setattr(acceptance, "reapply_limit", lambda: 2)
    tried = _reverting_to(issue, monkeypatch, BODY)
    got = _record(loop, "--pre-merge", "1=pytest", "--post-release", "2")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    reason = "書いた記録が本文から消され続けた"
    assert got["gaps"] == [
        {"kind": "criterion", "name": "7:1", "reason": reason},
        {"kind": "criterion", "name": "7:2", "reason": reason},
    ]
    assert got["cause"]["detail"] == ("#7: 当て直しを 2 回しても条件 [1, 2] の記録が本文にそろわない（ロックの外の書き手が上書きしている）")
    assert got.get("items", []) == [] and len(tried) == 3


def test_unsettled_record_names_only_the_criteria_missing_and_counts_the_rows_kept(issue, loop, monkeypatch):
    # 条件 1 は前の record の記録が残り、条件 2 だけが消され続ける
    prior = acc.recorded_body(BODY, RUN, DOC7.path, DOC7.criteria, {1: "pytest"}, [])
    _reverting_to(issue, monkeypatch, prior)
    got = _record(loop, "--pre-merge", "1=pytest", "--post-release", "2")
    assert got["cause"]["kind"] == "incomplete" and [g["name"] for g in got["gaps"]] == ["7:2"]
    assert "条件 [2] の記録が本文にそろわない" in got["cause"]["detail"]
    assert f"当て直しを {acceptance.reapply_limit()} 回しても" in got["cause"]["detail"]
    assert got["items"] == [{"kind": "criterion", "name": "1", "result": "マージ前", "means": "pytest"}]


def test_unsettled_record_counts_a_row_with_other_means_as_missing(issue, loop, monkeypatch):
    # 本文に条件 1 の行があっても、手段が今回と違えばそろっていない。items には本文に残った行（古い手段）を返す
    prior = acc.recorded_body(BODY, RUN, DOC7.path, DOC7.criteria, {1: "古い手段"}, [])
    _reverting_to(issue, monkeypatch, prior)
    got = _record(loop, "--pre-merge", "1=新しい手段")
    assert [g["name"] for g in got["gaps"]] == ["7:1"]
    assert got["items"] == [{"kind": "criterion", "name": "1", "result": "マージ前", "means": "古い手段"}]


def test_show_returns_the_counted_rows_and_the_rows_left_uncounted(issue, loop):
    _record(loop, "--pre-merge", "1=pytest", "--post-release", "2")
    issue["docs"] = {7: _doc(7, "1 つ目（直した）", "2 つ目", "3 つ目（手動確認（マージ前）: arm64 で建てる）")}
    got = loop("show", "--issue", "7", "--run", RUN)
    (item,) = got["items"]
    assert (item["path"], item["issue"], item["run"]) == (DOC7.path, 7, RUN)
    assert [(c["number"], c["kind"]) for c in item["checks"]] == [(2, "リリース後")]
    assert [(s["number"], s["digest"]) for s in item["skipped"]] == [(1, DOC7.criteria[0].digest)]


@pytest.fixture
def issues(issue: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> dict[int, str]:
    issue["docs"] = {7: DOC7, 8: _doc(8, "甲", "乙")}
    held = {7: BODY, 8: BODY}
    monkeypatch.setattr(acceptance, "read_bodies", lambda cwd, ns: {n: held[n] for n in ns})
    return held


def test_check_with_criteria_looks_only_at_those_criteria_and_needs_their_digest(issues, loop):
    digest = f"7:{DOC7.criteria_digest}"
    got = loop("check", "--issue", "7", "--issue", "8", "--run", RUN, "--criteria", "7:1", "--criteria-digest", digest)
    # 7 は条件 1 だけ、8 は全条件を照らす
    assert [g["name"] for g in got["gaps"]] == ["7:1", "8:1", "8:2"]
    lacking = loop("check", "--issue", "7", "--run", RUN, "--criteria", "7:1")
    assert lacking["cause"]["kind"] == "invalid"
    stale = loop("check", "--issue", "7", "--run", RUN, "--criteria", "7:1", "--criteria-digest", "7:" + "0" * 12)
    assert stale["cause"]["kind"] == "check_failed"


@pytest.mark.parametrize("value", ["9:1", "7:4", "x"])
def test_check_refuses_criteria_outside_the_issues_or_the_document(issues, loop, value):
    got = loop("check", "--issue", "7", "--run", RUN, "--criteria", value, "--criteria-digest", f"7:{DOC7.criteria_digest}")
    assert got["cause"]["kind"] == "invalid"


def test_check_in_legacy_refactor_is_ok_without_reading(loop, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(acceptance, "find_docs", lambda *a: pytest.fail("要求仕様書を読んだ"))
    monkeypatch.setattr(acceptance, "read_bodies", lambda cwd, ns: pytest.fail("本文を読んだ"))
    assert loop("check", "--issue", "7", "--run", RUN, "--mode", "legacy-refactor")["status"] == "ok"


def test_check_in_another_mode_reads_the_document(issue, loop):
    assert loop("check", "--issue", "7", "--run", RUN, "--mode", "standard")["status"] == "stopped"


def test_check_over_several_issues_reads_the_bodies_in_one_query(issue, monkeypatch, loop):
    # まとめた Issue の本文は 1 回のクエリで読み、Issue ごとに REST を呼ばない（#3908 の r1-8）
    queries: list[str] = []
    issue["docs"] = {1: _doc(1, "甲"), 2: _doc(2, "乙")}

    class Hub(github.GitHub):
        def __post_init__(self) -> None:
            pass  # api を渡さないダミーなので、二次レート制限の待ちの知らせ先（api.config.throttler）も組まない

        def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
            queries.append(query)
            aliases = re.findall(r"(\w+): issueOrPullRequest\(number: (\d+)\) \{ ", query)
            return {"repository": {alias: {"body": BODY} for alias, _n in aliases}}

    monkeypatch.undo()
    monkeypatch.setattr(acceptance, "find_docs", lambda cwd, ns, base: {n: issue["docs"][n] for n in ns})
    monkeypatch.setattr(acceptance, "_hub", lambda cwd: Hub("o/r", None))
    monkeypatch.setattr(acceptance, "read_body", lambda cwd, n: pytest.fail("Issue ごとに読んだ"))
    got = loop("check", "--issue", "1", "--issue", "2", "--run", RUN)
    assert len(queries) == 1 and [g["name"] for g in got["gaps"]] == ["1:1", "2:1"]


def test_check_with_no_criteria_is_ok_without_reading(loop, monkeypatch: pytest.MonkeyPatch):
    # #4369 の決定 9: 条件を持たない単位は、記録の無い条件があっても ok
    monkeypatch.setattr(acceptance, "find_docs", lambda *a: pytest.fail("要求仕様書を読んだ"))
    monkeypatch.setattr(acceptance, "read_bodies", lambda cwd, ns: pytest.fail("本文を読んだ"))
    got = loop("check", "--issue", "1", "--issue", "2", "--run", RUN, "--no-criteria")
    assert got["status"] == "ok" and "#1, #2" in got["summary"]


def test_check_refuses_no_criteria_together_with_criteria(tmp_path: Path):
    argv = ["--cwd", str(tmp_path), "acceptance", "check", "--issue", "1", "--run", RUN, "--criteria", "1:1", "--no-criteria"]
    with pytest.raises(SystemExit) as stopped:
        loop_cli.main(argv)
    assert stopped.value.code != 0


def test_new_run_returns_a_different_12_hex_value_each_time(loop):
    runs = [loop("new-run")["outputs"]["run"] for _ in range(2)]
    assert all(re.fullmatch(r"[0-9a-f]{12}", r) for r in runs) and runs[0] != runs[1]


# 実行と要求仕様書の組ごとの確認の表の書き出し・比較・削除（#4735 の Task 9）

RUN_A, RUN_B = "5d1c9e0a44b7", "0123456789ab"
DOC = "issues/issue-7-requirements.md"
V1, V2 = "3f9a0c1b7d2e", "8b41e6a0c95f"
TABLE_A = inputs.RunTable(RUN_A, DOC, (inputs.TableRow("マージ前", "a | b", V1, 1), inputs.TableRow("リリース後", "", V2, 2)))
TABLE_B = inputs.RunTable(RUN_B, DOC, (inputs.TableRow("マージ前", "t", V1, 1),))


def _checks_body(*tables: inputs.RunTable, tail: str = "") -> str:
    return "## 目的\n\nx\n\n## 受け入れ条件の確認\n\n" + "\n\n".join(acc.table_text(t) for t in tables) + "\n" + tail


def test_table_text_round_trips_through_read_tables():
    text = acc.table_text(TABLE_A)
    assert text.split("\n")[0] == f"### 実行 {RUN_A} / {DOC}"
    assert inputs.read_tables(_checks_body(TABLE_A, TABLE_B)) == {(RUN_A, DOC): TABLE_A, (RUN_B, DOC): TABLE_B}


def test_table_digest_is_the_first_12_hex_of_sha256():
    import hashlib

    assert prune_tables.table_digest("表") == hashlib.sha256("表".encode()).hexdigest()[:12]


def test_same_rows_ignores_number_order_and_format_but_not_version_kind_or_means():
    copy = [prune_tables.CopyRow(V2, "リリース後", ""), prune_tables.CopyRow(V1, "マージ前", "a | b")]
    assert prune_tables.same_rows(TABLE_A, copy)
    renumbered = TABLE_A._replace(rows=tuple(r._replace(number=r.number + 5) for r in reversed(TABLE_A.rows)))
    assert prune_tables.same_rows(renumbered, copy)
    assert not prune_tables.same_rows(TABLE_A, [prune_tables.CopyRow(V2, "リリース後", ""), prune_tables.CopyRow(V1, "マージ前", "c")])
    assert not prune_tables.same_rows(TABLE_A, [prune_tables.CopyRow(V2, "マージ前", "x"), prune_tables.CopyRow(V1, "マージ前", "a | b")])
    assert not prune_tables.same_rows(TABLE_A, [prune_tables.CopyRow(V2, "リリース後", ""), prune_tables.CopyRow(V2, "マージ前", "a | b")])


def test_without_tables_removes_matching_tables_and_returns_the_ones_left():
    body = _checks_body(TABLE_A, TABLE_B, tail="\n## 関連\n\ny\n")
    saved_b = prune_tables.table_sources(body)[(RUN_B, DOC)]
    assert saved_b.startswith(f"### 実行 {RUN_B} / {DOC}")
    copy_a = [prune_tables.CopyRow(V1, "マージ前", "a | b"), prune_tables.CopyRow(V2, "リリース後", "")]
    out, left = prune_tables.without_tables(body, {(RUN_A, DOC): copy_a}, {(RUN_B, DOC): saved_b})
    assert left == []
    assert inputs.read_tables(out) == {}
    assert out.startswith("## 目的\n\nx\n\n## 受け入れ条件の確認\n")
    assert out.endswith("## 関連\n\ny\n")


def test_without_tables_keeps_tables_that_changed_and_ignores_pairs_already_gone():
    body = _checks_body(TABLE_A, TABLE_B)
    saved_b = prune_tables.table_sources(body)[(RUN_B, DOC)]
    changed = body.replace("| 1 | マージ前 | t |", "| 1 | マージ前 | u |")
    out, left = prune_tables.without_tables(
        changed, {(RUN_A, DOC): [prune_tables.CopyRow(V1, "マージ前", "other")], ("ffffffffffff", DOC): []}, {(RUN_B, DOC): saved_b}
    )
    assert out == changed
    assert left == [(RUN_A, DOC), (RUN_B, DOC)]
