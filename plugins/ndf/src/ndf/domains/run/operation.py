"""運用の Issue（#7174）: コードを変えずに、外部のサービスや設定の操作で終わる Issue。オーガナイザーが人と一緒に進め、`ndf run` は流さない。

見分けるのはラベル `LABEL`（Redmine では同じ名前のマーカー）で、`Tracker.is_operation` で読み、`Tracker.add_label` で付ける。

本文の `## 手順` に、手順を 1 行に 1 つ、行う人（`AI`・`人`）を添えて書く。人の手順には、AI が代われず人が行う理由を
すぐ下に 1 行書く。済んだ手順には行頭のチェックを付け、結果を 1 行残す:

    ## 手順

    - [x] AI: 掲載の文の下書きを作る
      - 結果: 下書きを作った
    - [ ] 人: 登録の画面で送信する 【開く所】 … 【すること】 … 【よい状態】 …
      - 理由: 本人の認証が必要

行う人の無い行は人の手順として読む。元に戻せない操作を、AI の手順と取り違えないためである。
章が 2 つ以上あれば最後のものを読む。Redmine では人の文の章を書き換えず、NDF のまとまりに写した章（`Tracker.put_steps`）を後ろに置くためである。
残っている受け入れ条件は `criteria_marks.unchecked_criteria` で読む。
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import NamedTuple, Optional

from ndf import contracts, identity
from ndf.core import issue_body, settings

LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: operation"
HEADING = "## 手順"
# 運用の Issue の項目のキー（分ける工程の AI の回答と記録・計画の事象と結果の JSON）
KEY = "operation"
# 手順を行う人
AI, HUMAN = "AI", "人"
# 計画（`ndf supervisor`）が、順番の来た運用の Issue をオーガナイザーへ渡すか（`queue.operations`。#7175）
# オフの間は、棚卸しと `ndf run` の Issue の分割も、ラベルを付けず、AI への指示に足さない（#7176）
HANDS_OVER: bool = True
# `human:`・`check:` と運用の Issue の使い分け（棚卸しと分割の指示に差し込む）
USE = "workflow/run/operation_use.md"
# 同時に人へ渡す運用の Issue の数の設定
LIMIT_KEY = "queue.max_operations"

# 手順の行（字下げなし）。組は、箇条の記号・行頭のチェック・文
_ROW = re.compile(r"^([-*]|\d+\.)\s+(?:\[([ xX])\]\s+)?(\S.*?)\s*$")
_WHO = re.compile(rf"^({AI}|{HUMAN})\s*[:：]\s*(\S.*)$")
# 手順のすぐ下の、人が行う理由と結果の行
_NOTE = re.compile(r"^\s+[-*]\s+(理由|結果)\s*[:：]\s*(\S.*?)\s*$")


class Step(NamedTuple):
    """手順 1 つ。`who` は行う人（`AI`・`HUMAN`）、`result` は済んだ結果の 1 行、`why` は人が行う理由の 1 行。"""

    who: str
    text: str
    done: bool = False
    result: Optional[str] = None
    why: Optional[str] = None


def hand_limit(env: Mapping[str, str]) -> int:
    """同時に人へ渡す運用の Issue の数。設定のファイルが読めなければ `settings.SettingsError`。"""
    return int(settings.Settings(None, None, env).resolve(LIMIT_KEY).value)


def prompt_rules(name: str) -> str:
    """AI への指示に足す、運用の Issue の決まり（指示のファイル `name` に使い分けを差し込む）。`HANDS_OVER` がオフなら空。"""
    if not HANDS_OVER:
        return ""
    return contracts.load_text(name).rstrip("\n").format(use=contracts.load_text(USE).rstrip("\n"), label=LABEL)


def reason_not_run() -> str:
    """`ndf run` が運用の Issue を流さないときの停止理由。"""
    how = "順番が来ると ndf supervisor がオーガナイザーへ渡す" if HANDS_OVER else "オーガナイザーにこの Issue の番号を伝えて始める"
    return f"運用の Issue（{LABEL}）なので、コードを書かない。オーガナイザーが人と一緒に進める（{how}）"


def _step_lines(body: Optional[str]) -> list[str]:
    """本文の最後の `## 手順` の章の行。章が無ければ空。"""
    if body is None:
        return []
    found = issue_body.section_pattern(HEADING).findall(body.replace("\r\n", "\n"))
    return found[-1].strip().split("\n") if found else []


def _step_rows(lines: Sequence[str]) -> list[tuple[int, Step]]:
    """章の行 `lines` の手順と、その行の添字。"""
    rows: list[tuple[int, Step]] = []
    for i, line in enumerate(lines):
        if found := _ROW.match(line):
            who = _WHO.match(found[3])
            named = (HUMAN, found[3]) if who is None else (who[1], who[2])
            rows.append((i, Step(*named, done=found[2] in ("x", "X"))))
        elif rows and (note := _NOTE.match(line)):
            at, step = rows[-1]
            rows[-1] = (at, step._replace(why=note[2]) if note[1] == "理由" else step._replace(result=note[2]))
    return rows


def steps_of(body: Optional[str]) -> list[Step]:
    """本文の `## 手順` の手順（上から）。章が無ければ空。"""
    return [step for _, step in _step_rows(_step_lines(body))]


def next_step(steps: Iterable[Step]) -> Optional[Step]:
    """次に行う手順（済んでいない最初のもの）。全部済んでいるか、手順が無ければ None。"""
    return next((step for step in steps if not step.done), None)


def steps_together(steps: Sequence[Step]) -> list[int]:
    """次に行う手順と、続けて同じ人が行う手順の番号（1 から）。人の手順なら、この分を 1 件のリクエストにまとめる（#7175）。"""
    left = [(i, step) for i, step in enumerate(steps, 1) if not step.done]
    return [i for i, _step in itertools.takewhile(lambda row: row[1].who == left[0][1].who, left)]


def _note_line(name: str, text: str) -> str:
    return f"  - {name}: {' '.join(text.split())}"


def steps_section(steps: Iterable[Step]) -> str:
    """手順を `## 手順` の章にする（`Tracker.put_steps` へ渡す）。"""
    lines = []
    for step in steps:
        lines.append(f"- [{'x' if step.done else ' '}] {step.who}: {' '.join(step.text.split())}")
        if step.why is not None:
            lines.append(_note_line("理由", step.why))
        if step.result is not None:
            lines.append(_note_line("結果", step.result))
    return f"{HEADING}\n\n" + "\n".join(lines) + "\n"


def finished_steps(body: str, numbers: Iterable[int], result: str) -> Optional[str]:
    """本文の `numbers` 番目（1 から）の手順に済みと結果を付けた `## 手順` の章（`finished_section`）。変わる手順が無ければ None。
    その番号の手順が無ければ `IndexError`。"""
    done = body
    for number in numbers:
        done = finished_section(done, number - 1, result)
    return None if steps_of(done) == steps_of(body) else done


def finished_section(body: str, index: int, result: str) -> str:
    """本文の `index` 番目（0 から）の手順に行頭のチェックと結果の 1 行を付けた `## 手順` の章。ほかの行は残す。
    結果のある済みの手順は変えない（同じ記録を 2 回しても 1 回と同じ）。その番号の手順が無ければ `IndexError`。"""
    lines = _step_lines(body)
    at, step = _step_rows(lines)[index]
    if not (step.done and step.result is not None):
        found = _ROW.match(lines[at])
        assert found is not None  # `_step_rows` が当てた行
        lines[at] = f"{found[1]} [x] {found[3]}"
        if step.result is None:
            lines.insert(at + 1, _note_line("結果", result))
    return f"{HEADING}\n\n" + "\n".join(lines) + "\n"
