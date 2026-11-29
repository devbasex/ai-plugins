"""`ndf loop acceptance`: 受け入れ条件の確認の区分の記録・読み取り・検証（#2144・#1682）。"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest

from ndf.adapters import github
from ndf.contracts import result
from ndf.core.plan import inputs_decide as inputs
from ndf.domains.loop import acceptance
from ndf.domains.loop import acceptance_decide as acc
from ndf.domains.loop import cli as loop_cli

BODY = """## 目的

x

## 受け入れ条件

- [ ] 1 つ目
- [x] 2 つ目
```text
- [ ] コードブロックの中は数えない
```
- [ ] 3 つ目（手動確認（マージ前）: arm64 で建てる）

## 関連

- [ ] セクションの外は数えない
"""


def test_criteria_are_counted_outside_code_blocks_in_the_section():
    found = acc.criteria(BODY)
    assert [(c.number, c.text) for c in found] == [
        (1, "1 つ目"),
        (2, "2 つ目"),
        (3, "3 つ目（手動確認（マージ前）: arm64 で建てる）"),
    ]


def test_recording_adds_the_table_and_a_pre_merge_row_without_means_counts_as_unrecorded():
    body = acc.recorded_body(BODY, {1: "pytest tests/x.py"}, [2])
    assert acc.read_checks(body) == {1: acc.Check("マージ前", "pytest tests/x.py"), 2: acc.Check("リリース後", "")}
    assert [c.number for c in acc.unrecorded(body)] == [3]
    assert body.startswith(BODY.rstrip("\n")) and acc.criteria(body) == acc.criteria(BODY)
    again = acc.recorded_body(body, {3: "docker build で確かめた"}, [])
    assert acc.unrecorded(again) == [] and again.count(inputs.CHECKS_HEADING) == 1
    no_means = again.replace("docker build で確かめた", "—")
    assert [c.number for c in acc.unrecorded(no_means)] == [3]


def test_means_with_a_pipe_or_a_newline_round_trip_through_the_table():
    # パイプや改行を含むコマンドを表へそのまま埋めると、列と行が割れて手段が欠ける
    means = "pytest tests/x.py -q | tail -3\ngrep 'a\\|b' x"
    body = acc.recorded_body(BODY, {1: means}, [2])
    assert acc.read_checks(body)[1] == acc.Check("マージ前", means)
    again = acc.recorded_body(body, {3: "docker build で確かめた"}, [])
    assert acc.read_checks(again)[1] == acc.Check("マージ前", means) and acc.unrecorded(again) == []


def test_recording_keeps_the_text_around_the_table_in_the_checks_section():
    # 確認のセクションの説明文・小見出しは利用者が書いたもので、表だけを置き換える
    section = f"{inputs.CHECKS_HEADING}\n\n前提: arm64 の機械で確かめる\n\n| 条件 | 区分 | 手段 |\n| :--- | :--- | :--- |\n| 1 | マージ前 | pytest |\n\n### 証跡\n\n- ログは x に置いた\n"
    body = acc.recorded_body(BODY + "\n" + section, {}, [2])
    assert "前提: arm64 の機械で確かめる" in body and "### 証跡" in body and "- ログは x に置いた" in body
    assert acc.read_checks(body) == {1: acc.Check("マージ前", "pytest"), 2: acc.Check("リリース後", "")}
    assert body.count("| 条件 | 区分 | 手段 |") == 1


@pytest.mark.parametrize(("pre", "post"), [({9: "x"}, []), ({1: "x"}, [1])])
def test_recording_refuses_unknown_numbers_and_both_kinds(pre, post):
    with pytest.raises(acc.AcceptanceError):
        acc.recorded_body(BODY, pre, post)


@pytest.fixture
def issue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    held = {"body": BODY}
    monkeypatch.setattr(acceptance, "read_body", lambda cwd, n: held["body"])
    monkeypatch.setattr(acceptance, "write_body", lambda cwd, n, body: held.update(body=body))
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


def test_check_stops_as_incomplete_while_a_manual_check_is_left(issue, loop):
    # #1682: 手動確認（マージ前）を行えなかった条件は記録が無く、実装のプランが完了で返らない
    got = loop("check", "--issue", "7")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert [g["name"] for g in got["gaps"]] == ["1", "2", "3"]
    assert loop("record", "--issue", "7", "--pre-merge", "1=pytest", "--pre-merge", "2=pytest", "--post-release", "3")["status"] == "ok"
    assert loop("check", "--issue", "7")["status"] == "ok"
    assert [i["name"] for i in loop("show", "--issue", "7")["items"]] == ["1", "2", "3"]


def test_record_with_a_bad_argument_stops_as_invalid(issue, loop):
    got = loop("record", "--issue", "7", "--pre-merge", "1")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"
    assert issue["body"] == BODY


def test_record_with_means_read_back_as_none_stops_as_invalid(issue, loop):
    # 手段 `—` は表の読み戻しで手段なしとなり行が消える。ok（変更なし）で返さず止める（#3886 の r2-1）
    got = loop("record", "--issue", "7", "--pre-merge", "1=—")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"
    assert issue["body"] == BODY


def test_record_with_means_read_back_as_none_stops_even_if_a_later_table_has_the_row(issue, loop):
    # 後続の表に同じ番号の有効な行があっても、今回の行を単独で読み戻して止める（#3886 の r3-1）
    later = "| 条件 | 区分 | 手段 |\n| :--- | :--- | :--- |\n| 1 | マージ前 | pytest |\n"
    issue["body"] = BODY + f"\n{inputs.CHECKS_HEADING}\n\n{later}\n説明\n\n{later}"
    before = issue["body"]
    got = loop("record", "--issue", "7", "--pre-merge", "1=—")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"
    assert issue["body"] == before


def test_record_updates_the_first_table_even_if_a_later_table_has_an_old_row(issue, loop, monkeypatch):
    # 書き換える表と読み戻す表は同じ先頭の表。後続の表の古い行で読み戻しが上書きされず、1 回の PATCH で ok（#3886 の r4-1）
    later = "| 条件 | 区分 | 手段 |\n| :--- | :--- | :--- |\n| 1 | マージ前 | pytest |\n"
    issue["body"] = BODY + f"\n{inputs.CHECKS_HEADING}\n\n{later}\n説明\n\n{later}"
    writes: list[str] = []
    monkeypatch.setattr(acceptance, "write_body", lambda cwd, n, body: (writes.append(body), issue.__setitem__("body", body)))
    got = loop("record", "--issue", "7", "--pre-merge", "1=pytest -q")
    assert got["status"] == "ok" and len(writes) == 1
    assert acc.read_checks(issue["body"])[1] == acc.Check("マージ前", "pytest -q")


def test_a_record_only_in_a_later_table_is_still_read(issue, loop, monkeypatch):
    # 後続の表にしかない番号の記録は引き継ぐ。同じ番号は先頭の表が勝つ（#3886 の r5-1）
    first = "| 条件 | 区分 | 手段 |\n| :--- | :--- | :--- |\n| 1 | マージ前 | pytest a |\n"
    later = "| 条件 | 区分 | 手段 |\n| :--- | :--- | :--- |\n| 1 | マージ前 | 古い |\n| 2 | リリース後 | — |\n"
    issue["body"] = BODY + f"\n{inputs.CHECKS_HEADING}\n\n{first}\n説明\n\n{later}"
    assert acc.read_checks(issue["body"]) == {1: acc.Check("マージ前", "pytest a"), 2: acc.Check("リリース後", "")}
    writes: list[str] = []
    monkeypatch.setattr(acceptance, "write_body", lambda cwd, n, body: (writes.append(body), issue.__setitem__("body", body)))
    got = loop("record", "--issue", "7", "--pre-merge", "1=pytest -q")
    assert got["status"] == "ok" and len(writes) == 1
    assert acc.read_checks(issue["body"])[1] == acc.Check("マージ前", "pytest -q")
    assert acc.read_checks(issue["body"])[2] == acc.Check("リリース後", "")


def test_a_valid_later_row_wins_over_an_invalid_first_row(issue, loop, monkeypatch):
    # 先頭の表の無効な行は番号を塞がず、後続の表の有効な記録を引き継ぐ（#3886 の r6-1）
    first = "| 条件 | 区分 | 手段 |\n| :--- | :--- | :--- |\n| 1 | マージ前 | pytest a |\n| 2 | マージ前 | — |\n"
    later = "| 条件 | 区分 | 手段 |\n| :--- | :--- | :--- |\n| 2 | マージ前 | pytest -q |\n"
    issue["body"] = BODY + f"\n{inputs.CHECKS_HEADING}\n\n{first}\n説明\n\n{later}"
    assert acc.read_checks(issue["body"])[2] == acc.Check("マージ前", "pytest -q")
    monkeypatch.setattr(acceptance, "write_body", lambda cwd, n, body: issue.__setitem__("body", body))
    assert loop("record", "--issue", "7", "--post-release", "3")["status"] == "ok"
    assert acc.read_checks(issue["body"])[2] == acc.Check("マージ前", "pytest -q")


def test_a_later_table_with_other_columns_is_skipped(issue):
    # 列のそろわない見出し付きの表は別の表として読み飛ばす（#3886 の r6-2）
    first = "| 条件 | 区分 | 手段 |\n| :--- | :--- | :--- |\n| 1 | マージ前 | pytest a |\n"
    other = "| 手順 | 実施時期 | コマンド |\n| :--- | :--- | :--- |\n| 2 | マージ前 | pytest -q |\n"
    issue["body"] = BODY + f"\n{inputs.CHECKS_HEADING}\n\n{first}\n説明\n\n{other}"
    assert acc.read_checks(issue["body"]) == {1: acc.Check("マージ前", "pytest a")}
    assert inputs.check_kinds(issue["body"]) == {1: "マージ前"}
    # 見出しの無い表は先頭の表の列の順で読む
    issue["body"] = BODY + f"\n{inputs.CHECKS_HEADING}\n\n{first}\n説明\n\n| 2 | マージ前 | pytest -q |\n"
    assert acc.read_checks(issue["body"])[2] == acc.Check("マージ前", "pytest -q")
    # 区切りの行だけ先頭の `|` を省いた後続の表も、見出しの列の順で読む（#3886 の r7-1）
    other = "| 区分 | 条件 | 手段 |\n--- | --- | ---\n| マージ前 | 2 | pytest -q |\n"
    issue["body"] = BODY + f"\n{inputs.CHECKS_HEADING}\n\n{first}\n説明\n\n{other}"
    assert acc.read_checks(issue["body"])[2] == acc.Check("マージ前", "pytest -q")
    assert inputs.check_kinds(issue["body"]) == {1: "マージ前", 2: "マージ前"}
    # 見出しの無い表のデータ行の直後の、列数の違う区切りは見出しと取り違えない（#3886 の r8-1）
    issue["body"] = BODY + f"\n{inputs.CHECKS_HEADING}\n\n{first}\n説明\n\n| 2 | マージ前 | pytest -q |\n--- | ---\n"
    assert acc.read_checks(issue["body"])[2] == acc.Check("マージ前", "pytest -q")
    assert inputs.check_kinds(issue["body"]) == {1: "マージ前", 2: "マージ前"}


def test_an_issue_without_criteria_has_nothing_to_check(issue, loop):
    issue["body"] = "## 目的\n\nx\n"
    assert loop("check", "--issue", "7")["status"] == "ok"


def test_record_keeps_the_existing_rows_and_check_names_only_the_numbers(issue, loop):
    # 課題 1 つ・--criteria なしの照らしの結果と、記録の追記が既存の行を残すことを縛る（#3879）
    assert loop("record", "--issue", "7", "--pre-merge", "1=pytest")["status"] == "ok"
    assert loop("record", "--issue", "7", "--post-release", "2")["status"] == "ok"
    assert acc.read_checks(issue["body"]) == {1: acc.Check("マージ前", "pytest"), 2: acc.Check("リリース後", "")}
    got = loop("check", "--issue", "7")
    assert got["status"] == "stopped" and [g["name"] for g in got["gaps"]] == ["3"]


@pytest.fixture
def issues(monkeypatch: pytest.MonkeyPatch) -> dict[int, str]:
    # 課題 1 は条件 1・2 に記録があり 3 に無い。課題 2 は記録が無い
    held = {1: acc.recorded_body(BODY, {1: "pytest"}, [2]), 2: BODY}
    monkeypatch.setattr(acceptance, "read_body", lambda cwd, n: held[n])
    monkeypatch.setattr(acceptance, "read_bodies", lambda cwd, ns: {n: held[n] for n in ns})
    return held


def test_check_with_criteria_looks_only_at_the_criteria_of_the_unit(issues, loop):
    assert loop("check", "--issue", "1", "--criteria", "1:1", "--criteria", "1:2")["status"] == "ok"
    got = loop("check", "--issue", "1")
    assert got["status"] == "stopped" and [g["name"] for g in got["gaps"]] == ["3"]


def test_check_with_criteria_returns_only_the_items_of_those_criteria(issues, loop):
    # 条件を指定した課題は items も同じ番号に絞る（#3886 の r1-2）
    got = loop("check", "--issue", "1", "--criteria", "1:1")
    assert got["status"] == "ok" and [i["name"] for i in got["items"]] == ["1:1"]


def test_check_over_several_issues_names_the_gap_with_the_issue(issues, loop):
    got = loop("check", "--issue", "1", "--issue", "2", "--criteria", "1:1", "--criteria", "2:3")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert [g["name"] for g in got["gaps"]] == ["2:3"]
    got = loop("check", "--issue", "1", "--issue", "2")
    assert [g["name"] for g in got["gaps"]] == ["1:3", "2:1", "2:2", "2:3"]


@pytest.mark.parametrize("value", ["1:9", "3:1", "1", "1:x"])
def test_check_refuses_criteria_outside_the_issues_or_the_body(issues, loop, value):
    got = loop("check", "--issue", "1", "--issue", "2", "--criteria", value)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "invalid"


def _reverting(issue: dict[str, str], monkeypatch: pytest.MonkeyPatch, times: int) -> None:
    # ロックの外の書き手が、書いた直後に本文を記録の前へ戻す（times 回まで）
    left = {"n": times}

    def write(cwd: Path, n: int, body: str) -> None:
        issue["body"] = BODY if left["n"] > 0 else body
        left["n"] -= 1

    monkeypatch.setattr(acceptance, "write_body", write)


def test_record_reapplies_when_the_row_was_reverted(issue, loop, monkeypatch):
    _reverting(issue, monkeypatch, 1)
    assert loop("record", "--issue", "7", "--pre-merge", "1=pytest")["status"] == "ok"
    assert acc.read_checks(issue["body"]) == {1: acc.Check("マージ前", "pytest")}


def test_record_with_a_literal_br_in_the_means_writes_once(issue, loop, monkeypatch):
    # 手段のリテラルの `<br>` は表の読み戻しで改行になる。読み戻し同士で比べ、同じ本文を書き直さない（#3886 の r1-1）
    writes: list[str] = []
    monkeypatch.setattr(acceptance, "write_body", lambda cwd, n, body: (writes.append(body), issue.__setitem__("body", body)))
    got = loop("record", "--issue", "7", "--pre-merge", '1=grep "<br>" report.html')
    assert got["status"] == "ok" and len(writes) == 1
    assert loop("record", "--issue", "7", "--pre-merge", '1=grep "<br>" report.html')["status"] == "ok" and len(writes) == 1


def test_record_stops_as_incomplete_when_the_row_keeps_being_reverted(issue, loop, monkeypatch):
    _reverting(issue, monkeypatch, 100)
    got = loop("record", "--issue", "7", "--pre-merge", "1=pytest", "--post-release", "2")
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert [g["name"] for g in got["gaps"]] == ["7:1", "7:2"]


def test_check_over_several_issues_reads_the_bodies_in_one_query(monkeypatch, loop):
    # まとめた課題の本文は 1 回のクエリで読み、課題ごとに REST を呼ばない（#3908 の r1-8）。union の
    # issueOrPullRequest の本文は型ごとのインラインフラグメントで選ぶ（#3908 の r2-1）
    queries: list[str] = []

    class Hub(github.GitHub):
        def __post_init__(self) -> None:
            pass  # api を渡さないダミーなので、二次レート制限の待ちの知らせ先（api.config.throttler）も組まない

        def graphql(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
            queries.append(query)
            aliases = re.findall(r"(\w+): issueOrPullRequest\(number: (\d+)\) \{ ", query)
            return {"repository": {alias: {"body": BODY} for alias, _n in aliases}}

    monkeypatch.setattr(acceptance, "_hub", lambda cwd: Hub("o/r", None))
    monkeypatch.setattr(acceptance, "read_body", lambda cwd, n: pytest.fail("課題ごとに読んだ"))
    got = loop("check", "--issue", "1", "--issue", "2")
    assert len(queries) == 1 and [g["name"] for g in got["gaps"]][:1] == ["1:1"]
    for n in (1, 2):
        assert f"issueOrPullRequest(number: {n}) {{ ... on Issue {{ body }} ... on PullRequest {{ body }} }}" in queries[0]


def test_check_with_no_criteria_is_ok_without_reading_the_bodies(loop, monkeypatch: pytest.MonkeyPatch):
    # #4369 の決定 9: 条件を持たない単位は、記録の無い条件があっても ok
    monkeypatch.setattr(acceptance, "read_body", lambda cwd, n: pytest.fail("本文を読んだ"))
    monkeypatch.setattr(acceptance, "read_bodies", lambda cwd, ns: pytest.fail("本文を読んだ"))
    got = loop("check", "--issue", "1", "--issue", "2", "--no-criteria")
    assert got["status"] == "ok" and "#1, #2" in got["summary"]


def test_check_refuses_no_criteria_together_with_criteria(tmp_path: Path):
    argv = ["--cwd", str(tmp_path), "acceptance", "check", "--issue", "1", "--criteria", "1:1", "--no-criteria"]
    with pytest.raises(SystemExit) as stopped:
        loop_cli.main(argv)
    assert stopped.value.code != 0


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

    assert acc.table_digest("表") == hashlib.sha256("表".encode()).hexdigest()[:12]


def test_same_rows_ignores_number_order_and_format_but_not_version_kind_or_means():
    copy = [acc.CopyRow(V2, "リリース後", ""), acc.CopyRow(V1, "マージ前", "a | b")]
    assert acc.same_rows(TABLE_A, copy)
    renumbered = TABLE_A._replace(rows=tuple(r._replace(number=r.number + 5) for r in reversed(TABLE_A.rows)))
    assert acc.same_rows(renumbered, copy)
    assert not acc.same_rows(TABLE_A, [acc.CopyRow(V2, "リリース後", ""), acc.CopyRow(V1, "マージ前", "c")])
    assert not acc.same_rows(TABLE_A, [acc.CopyRow(V2, "マージ前", "x"), acc.CopyRow(V1, "マージ前", "a | b")])
    assert not acc.same_rows(TABLE_A, [acc.CopyRow(V2, "リリース後", ""), acc.CopyRow(V2, "マージ前", "a | b")])


def test_without_tables_removes_matching_tables_and_returns_the_ones_left():
    body = _checks_body(TABLE_A, TABLE_B, tail="\n## 関連\n\ny\n")
    saved_b = acc.table_sources(body)[(RUN_B, DOC)]
    assert saved_b.startswith(f"### 実行 {RUN_B} / {DOC}")
    copy_a = [acc.CopyRow(V1, "マージ前", "a | b"), acc.CopyRow(V2, "リリース後", "")]
    out, left = acc.without_tables(body, {(RUN_A, DOC): copy_a}, {(RUN_B, DOC): saved_b})
    assert left == []
    assert inputs.read_tables(out) == {}
    assert out.startswith("## 目的\n\nx\n\n## 受け入れ条件の確認\n")
    assert out.endswith("## 関連\n\ny\n")


def test_without_tables_keeps_tables_that_changed_and_ignores_pairs_already_gone():
    body = _checks_body(TABLE_A, TABLE_B)
    saved_b = acc.table_sources(body)[(RUN_B, DOC)]
    changed = body.replace("| 1 | マージ前 | t |", "| 1 | マージ前 | u |")
    out, left = acc.without_tables(
        changed, {(RUN_A, DOC): [acc.CopyRow(V1, "マージ前", "other")], ("ffffffffffff", DOC): []}, {(RUN_B, DOC): saved_b}
    )
    assert out == changed
    assert left == [(RUN_A, DOC), (RUN_B, DOC)]
