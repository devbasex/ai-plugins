"""設計を書けば終わる Issue（作りは別の Issue で行う）を、承認の後に実装から流し直さないための記録（#7400）。本文と回答を読んで返すだけの純粋な関数。

設計の PR の受け入れ条件と残りを、設計の承認の後に何をすれば済むかで分け（`sort_left`）、マージの後に本文の章 `HEADING` に残す。`ndf supervisor` は承認の後にこの章を読む。

- 実装が残る: 今までどおり流して作る
- 確かめ（`check:`・`human:`）だけが残る: 流さずに、それだけを行う。起票などの作業は、この Issue を運用の Issue（`operation`）にしてオーガナイザーへ渡す
- 何も残らない: 流さずに閉じる
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.domains.run import criteria_marks, design_move, leftover, operation, start_conditions

# `## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
HEADING = "## ndf run が残した設計の承認の後の残り"
# 記録の項目: 本文の章に書く文（`left_text`）。設計の承認を求めない PR では None
KEY = "after_design"
_NOTHING, _REMAINS = "- 実装: 無し", "- 実装: 残る"
# 設計の承認で済む受け入れ条件の行・確かめで済む受け入れ条件の行の頭
_APPROVED, _CHECKED = "- 承認で済む: ", "- 確かめで済む: "
# 「書いた。設計の承認を待つ」の形で終わる文。「未実装。設計の承認を待つ」や「実装は設計の承認を待つ」は当てない
_WRITTEN = "書いた|書いてある|描いた|作った|直した|入れた|足した|載せた|まとめた|決めた"
_WAITS = re.compile(rf"[（(]?[^（）()。:：]*(?:{_WRITTEN})[。、]\s*設計の承認(?:だけ)?を待つ。?[）)]?\s*$")


class Left(NamedTuple):
    """設計の PR の残り。`unmet` は承認だけを待つ行を除いた残りの行、`builds` は実装が残るか、`approved` は設計の承認で済む受け入れ条件、
    `checked` は確かめで済む受け入れ条件。"""

    unmet: list[str]
    builds: bool
    approved: list[str]
    checked: list[str]


def _approval_waits(answers: Sequence[Mapping[str, Any]], unmet: Sequence[str]) -> dict[str, str]:
    """書き終えて設計の承認だけを待つ受け入れ条件。"""
    rows = [_WAITS.sub("", u) for u in unmet if _WAITS.search(u)]
    return criteria_marks.keyed([*rows, *(r["criterion"] for r in answers if not r["met"] and _WAITS.search(str(r["test"])))])


def _builds(answers: Sequence[Mapping[str, Any]], rest: Sequence[str], left: Mapping[str, str], unmet_code: bool) -> bool:
    """残りの行 `rest` と、済んでいない受け入れ条件 `left` に、実装が残るか。"""
    if rest and not leftover.only_checks(rest):
        return True
    answered = criteria_marks.keyed(r["criterion"] for r in answers)
    return bool(left) and (unmet_code or not rest or not left.keys() <= answered.keys())


def sort_left(body: str, answers: Sequence[Mapping[str, Any]], unmet: Sequence[str], unmet_code: bool) -> Optional[Left]:
    """設計の PR の残り `unmet` を、承認の後に何をすれば済むかで分ける。残りに設計の承認が無ければ None。

    `answers` は受け入れ条件ごとの可否（`material.answered_criteria`）、`unmet_code` は AI の回答。閉じてよいか分からないときは、実装が残る側へ倒す:
    可否の回答が無い条件がある・満たしていない条件があるのに残りの行が無いか AI がコードの作業があると回答した・確かめでない残りの行がある・本文に条件が 1 つも無い。"""
    if not any(map(criteria_marks.mentions_design, unmet)):
        return None
    kept = [u for u in unmet if not _WAITS.search(u)]
    rest = [u for u in kept if not criteria_marks.mentions_design(u)]
    waiting = _approval_waits(answers, unmet)
    done = {**criteria_marks.tested_criteria(answers), **waiting}
    open_rows = criteria_marks.keyed(criteria_marks.plain_criteria(body))
    left = {key: text for key, text in open_rows.items() if key not in done}
    builds = not criteria_marks.has_criteria(body) or _builds(answers, rest, left, unmet_code)
    # 実装が残る PR の「満たした」は、設計の文書で確かめたものだけにマージの後にチェックを付ける（`met_by_design`）
    settled = waiting if builds else done
    return Left(kept, builds, [text for key, text in open_rows.items() if key in settled], [] if builds else list(left.values()))


def met_by_design(answers: Sequence[Mapping[str, Any]]) -> Optional[list[Mapping[str, Any]]]:
    """実装が残る設計の PR の受け入れ条件の可否のうち、設計の文書で満たしたもの（根拠がファイルの場所か Issue・PR）。
    まだ作っていないので、テストで確かめたという回答は数えない（#7278）。1 件も無ければ None（可否を回答していないのと同じ）。"""
    found = [r for r in answers if r["met"] and r["test"] and criteria_marks.kind(r["test"]) != criteria_marks.TEST]
    return found if len(found) > 0 else None


def left_text(left: Left) -> str:
    """承認の後の残り `left` を本文の章に書く文（見出しは除く）。"""
    rows = [*(f"{_APPROVED}{text}" for text in left.approved), *(f"{_CHECKED}{text}" for text in left.checked)]
    return "\n".join([_REMAINS if left.builds else _NOTHING, *rows])


def _settling(body: str, *heads: str) -> dict[str, str]:
    """本文の章に残した受け入れ条件のうち、行の頭が `heads` のもの（照らす形 → 文）。"""
    text = start_conditions.section_text(body, HEADING)
    lines = [] if text is None else text.splitlines()
    return criteria_marks.keyed(line.removeprefix(head) for head in heads for line in lines if line.startswith(head))


def approved_body(body: str) -> Optional[str]:
    """設計の承認で済む受け入れ条件の行にチェックを付けた本文。変える行が無ければ None。"""
    return criteria_marks.checked_body(body, _settling(body, _APPROVED))


def is_settled(body: Optional[str]) -> bool:
    """設計の承認が済み、実装するものが残っていないか。着手の条件の確かめ（`check:`・`human:`）は残っていてよい。

    「変更要求」の回答がある・回答の無い判断が残る・章を書いた後に受け入れ条件が足された・運用の Issue の手順が残る、のどれかなら偽。"""
    text = start_conditions.section_text(body, HEADING)
    if body is None or text is None or _NOTHING not in text.splitlines():
        return False
    if design_move.is_waiting(body) or not design_move.design_approved(body) or leftover.decision_waits([], body):
        return False
    if operation.next_step(operation.steps_of(body)) is not None:
        return False
    listed = _settling(body, _APPROVED, _CHECKED)
    return all(key in listed for key in criteria_marks.keyed(criteria_marks.plain_criteria(body)))
