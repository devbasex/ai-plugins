"""`asks_user` と `lane_report_only` の今の振る舞い（#5350 の決定 3）。

どちらもかぎ括弧の引用の中身（行をまたぐ引用も）を外した本文を読む。引用を外す処理の持ち方を変えても、
見出しの判定と本文の文の判定が同じ結果を返すことを確かめる。
"""

from __future__ import annotations

import pytest

from ndf.domains.hooks import reply_wait


def _read(text: str) -> tuple[bool, bool]:
    lines = reply_wait.prose_lines(text)
    return reply_wait.asks_user(lines), reply_wait.lane_report_only(lines)


@pytest.mark.parametrize(
    ("text", "asks", "report_only"),
    [
        ("修正を終えました。", False, True),
        ("修正を終えました。マージしてよいですか？", True, False),
        # 引用の中の質問は本人の質問に数えない。引用を外した残り（「と出ました。」）は過去の言い切りでない
        ("ログの抜粋です。「続けてもよいですか？」と出ました。", False, False),
        ("修正を終えました。「続けますか？」と表示されました。", False, True),
        # 行をまたぐ引用も中身を外す
        ("ログの抜粋です。\n『処理を止めました。\n続けてもよいですか？』", False, False),
        ("修正を終えました。\n『処理を止めました。\n続けてもよいですか？』", False, True),
        ("ログの抜粋です。\n『処理を止めました。\n続けてもよいですか？』\nこちらは再開してよいですか？", True, False),
        # 見出しの質問は asks_user が拾い、lane_report_only は見出しを読まない
        ("# マージしてよいですか？\n差分を載せました。", True, True),
        ("# 結果\n修正を終えました。", False, True),
        # 見出しの中の引用も外してから見出しの種類を決める
        ("# 「承認してよいですか？」の扱い\n修正を終えました。", False, True),
        ("レーン lfoo が承認を待っています。", False, True),
        ("修正を終えました。\n- 一覧を直しました\n- 確認中です", False, False),
        # インラインコードの中のかぎ括弧は引用の開閉に数えず、間の質問を消さない
        ("`「` の扱いを直しました。\nマージしてよいですか？\n`」` も直しました。", True, False),
        ("", False, True),
    ],
)
def test_asks_user_and_lane_report_only_read_the_unquoted_prose(text, asks, report_only):
    assert _read(text) == (asks, report_only)
