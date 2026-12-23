"""改善の測り直しの行（#6713）: 日付の書き換えと、日が来るまで確かめに回さないこと。"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from ndf.domains.run import flow, remeasure

from .test_run import Fake, drive

ROW = remeasure.row_text({"environment": "pc", "metric": "起動の秒", "value": "4 秒"}, 14)
DATED = remeasure.dated(ROW, date(2026, 12, 21))


def test_日付はリリースの日から数え_数え直すときは日付の無い行に戻せる() -> None:
    assert DATED.startswith("check: pc: 2027-01-04 以降（リリースから 14 日後）に、起動の秒 ")
    assert remeasure.dated(DATED, date(2027, 1, 1)) == DATED  # もう一度書いても日付は動かない
    assert remeasure.undated(DATED) == ROW
    other = "check: pc: 一覧を見る"
    assert (remeasure.dated(other, date(2026, 12, 21)), remeasure.undated(other)) == (
        other,
        other,
    )


@pytest.mark.parametrize(
    "written",
    [
        ROW,
        DATED,
        "check: pc: リリースから 14 日後、起動の秒を測り、4 秒より良くなったことを見る",  # 文を変えて書き写した行（#6791）
    ],
)
def test_AI_が書き写した測り直しの行は_本文の行と並べず_1_つにする(written: str) -> None:
    body = f"速くする\n\n## 受け入れ条件\n\n- [ ] 速い\n- [ ] {ROW}\n"
    assert remeasure.kept_unmet(body, ["human: 実機で見える", written]) == ["human: 実機で見える", ROW]


def test_測り直しでない_check_の行は残す() -> None:
    body = f"速くする\n\n## 受け入れ条件\n\n- [ ] {ROW}\n"
    assert remeasure.kept_unmet(body, ["check: pc: 一覧を見る"]) == ["check: pc: 一覧を見る", ROW]


@pytest.mark.parametrize(
    ("text", "today", "due"),
    [
        (DATED, date(2027, 1, 3), False),
        (DATED, date(2027, 1, 4), True),
        (ROW, date(2099, 1, 1), False),  # リリースが日付を書くまで待つ
        ("check: pc: 2027-01-04 以降に、費用を測る", date(2027, 1, 3), False),
        (
            "check: pc: 2027-02-30 以降に、費用を測る",
            date(2027, 1, 3),
            True,
        ),  # 無い日付では待たせない
        ("check: pc: 一覧を見る", date(2026, 12, 21), True),
    ],
)
def test_日が来た行だけを確かめに回す(text: str, today: date, due: bool) -> None:
    assert bool(remeasure.due_rows([{"text": text}], today)) is due


def test_ndf_run_は_AI_が測り直しを残りに書かなくても_日付を付けて着手の条件に書き_Issue_を閉じない(
    repo: Path,
) -> None:
    outside = Fake(repo)
    outside.issue_text = {
        "title": "直す",
        "body": f"速くする\n\n## 受け入れ条件\n\n- [ ] 速い\n- [ ] {ROW}\n",
    }
    left = "human: 実機で見える 【開く所】 一覧の画面 【すること】 開き直す 【よい状態】 表が出る 【行える場所】 スマートフォン"
    outside.unmet = (left,)
    before = datetime.now(timezone.utc).date()
    data = drive(repo, outside)
    after = datetime.now(timezone.utc).date()
    assert flow.issue_result(data) == flow.PARTIAL and "close" not in outside.calls
    assert outside.waited in [[(7, [left, remeasure.dated(ROW, before + timedelta(days=n))])] for n in range((after - before).days + 1)]
