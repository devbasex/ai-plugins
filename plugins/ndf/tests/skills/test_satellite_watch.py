"""satellite の見張り（assets/watch.sh）のテスト。経路・gh・sleep を偽物にし、待たずに決まった周だけ回す。"""

import os
import subprocess
from pathlib import Path

import pytest

WATCH = Path(__file__).parents[2] / "skills" / "satellite" / "assets" / "watch.sh"

# 周ごとの出力を読む偽物。`<名前>.<周>` を出し、無ければ `<名前>.<周>.err` を標準エラーに出して失敗する
SOURCE = """#!/bin/sh
turn=$(cat "$FAKE/turn")
name=$(basename "$0")
cat "$FAKE/$name.$turn" 2>/dev/null && exit 0
cat "$FAKE/$name.$turn.err" >&2
exit 1
"""
# 待つ代わりに周を進め、最後の周なら見張りを終える
SLEEP = """#!/bin/sh
echo ---
turn=$(($(cat "$FAKE/turn") + 1))
echo "$turn" > "$FAKE/turn"
[ -e "$FAKE/gh.$turn" ] || [ -e "$FAKE/gh.$turn.err" ] || kill "$PPID"
"""


class Failed(str):
    """失敗の出力。"""


BASE = "計画 running\nIssue app#7 running\n質問 01234567 消してよいか\n報告 03:04 済み"
PRS = "PR #1 OPEN CI の失敗=0 直し\nPR #2 MERGED CI の失敗=0 前の直し"
GH_DOWN = Failed("connecting\nHTTP 401: Bad credentials\n")
REACH_DOWN = Failed("Error: No such container\r\n")


@pytest.fixture
def watch(tmp_path):
    def run(*turns):
        """周ごとの（セッションの状態, PR の一覧）を渡し、周ごとの知らせの行を返す。"""
        for name, body in {"reach": SOURCE, "gh": SOURCE, "sleep": SLEEP}.items():
            (tmp_path / name).write_text(body)
            (tmp_path / name).chmod(0o755)
        (tmp_path / "turn").write_text("0")
        for n, turn in enumerate(turns):
            for name, text in zip(("reach", "gh"), turn):
                (tmp_path / f"{name}.{n}{'.err' if isinstance(text, Failed) else ''}").write_text(text)
        env = {
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "FAKE": str(tmp_path),
            "SATELLITE_REACH": "reach",
            "SATELLITE_STATE": str(tmp_path / "watch.state"),
            "SATELLITE_REPO": "acme/app",
        }
        done = subprocess.run(["bash", str(WATCH)], env=env, capture_output=True, text=True, timeout=60, check=False)
        assert done.stderr == ""
        return [part.splitlines() for part in done.stdout.split("---\n")[:-1]]

    return run


def test_session_changes_come_out_while_only_gh_fails(watch):
    now = BASE.replace("app#7 running", "app#7 stuck") + "\nIssue app#8 failed\n質問 89abcdef 出してよいか"
    assert watch((BASE, PRS), (now, GH_DOWN))[1] == [
        "[変化] Issue app#7 stuck",
        "[変化] Issue app#8 failed",
        "[変化] 質問 89abcdef 出してよいか",
    ]


def test_pr_changes_come_out_while_only_the_session_fails(watch):
    assert watch((BASE, PRS), (REACH_DOWN, PRS.replace("#1 OPEN", "#1 MERGED")))[1] == ["[変化] PR #1 MERGED CI の失敗=0 直し"]


def test_questions_come_out_while_only_the_plan_fails(watch):
    now = "読めない 計画 PlaceError: 保存先が無い\n質問 01234567 消してよいか\n質問 89abcdef 出してよいか\n報告 03:04 済み"
    assert watch((BASE, PRS), (now, PRS), (BASE, PRS))[1:] == [
        ["[変化] 質問 89abcdef 出してよいか"],
        ["[消えた] 質問 89abcdef 出してよいか"],
    ]


@pytest.mark.parametrize("down", [(REACH_DOWN, PRS), (BASE, GH_DOWN), (REACH_DOWN, GH_DOWN)])
def test_only_rows_changed_since_before_the_failure_come_out_after_it(watch, down):
    after = (BASE.replace("質問 01234567 消してよいか\n", ""), PRS.replace("失敗=0 直し", "失敗=1 直し"))
    assert watch((BASE, PRS), down, after)[1:] == [[], ["[変化] PR #1 OPEN CI の失敗=1 直し", "[消えた] 質問 01234567 消してよいか"]]


PLAN_DOWN = "読めない 計画 PlaceError: 保存先が無い\n質問 01234567 消してよいか\n報告 03:04 済み"
ASK_DOWN = "計画 running\nIssue app#7 running\n読めない 質問 止まった\n報告 03:04 済み"


@pytest.mark.parametrize(
    ("down", "said", "names"),
    [
        ((BASE, GH_DOWN), "gh（HTTP 401: Bad credentials）", "gh"),
        ((REACH_DOWN, PRS), "経路（Error: No such container）", "経路"),
        ((Failed(""), PRS), "経路（終了コード 1（出力なし））", "経路"),
        ((PLAN_DOWN, PRS), "計画（PlaceError: 保存先が無い）", "計画"),
        ((ASK_DOWN, GH_DOWN), "質問（止まった）、gh（HTTP 401: Bad credentials）", "質問、gh"),
    ],
)
def test_the_third_failure_in_a_row_names_what_cannot_be_read(watch, down, said, names):
    assert watch((BASE, PRS), down, down, down, down, (BASE, PRS))[1:] == [
        [],
        [],
        [f"3 回続けて読めない: {said}"],
        [],
        [f"また読めるようになった: {names}"],
    ]


def test_closed_prs_are_not_listed_when_gh_is_read_for_the_first_time(watch):
    assert watch((BASE, GH_DOWN), (BASE, PRS))[1] == ["[変化] PR #1 OPEN CI の失敗=0 直し"]
