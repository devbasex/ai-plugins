"""`ndf verify` の確かめの結果を元の Issue へ書く（#6386。設計は docs/ndf/detail/queue-verify.md の「確かめの結果」「検証困難」）。

AI は行ごとの結果（決まった形の JSON）を返すだけで、本文を書くのはここである。結果は 4 つ:

| 結果 | 元の Issue にすること |
| --- | --- |
| 通った | `check:` の行の先頭を `- [x]` にし、`## 確かめの結果` に日時・NDF のバージョン・環境・確かめの Issue・見たものを書く。条件が全部済めば閉じる |
| 通らなかった | 不具合の Issue を起票し、`## 確かめの結果` にその URL を書く。行にはチェックを付けない |
| 確かめられなかった | `## 確かめの結果` に理由を書いて行を残す |
| 検証困難 | 行をチェックを付けずに外し、`## 確かめの結果` に理由を書く。残りの条件が全部済めば閉じる。起きたことを検知する `count:` の行があれば、別の Issue に切り出す（ラベル `ndf: watch`） |

- 証拠の無い「通った」（見たものが空・画面の写しのファイルが無い）は、確かめられなかったとして書く
- チェックを付けるのは確かめの Issue に入れた `check:` の行だけで、`human:`・`decide:` の行には AI が何を返しても付けない
- 結果は `## 進行` でなく `## 確かめの結果` に書く。`## 進行` の書き換えは人の作業（`human:`）が済んだこととして読まれるためである
- 同じ結果を 2 回書いても 1 回と同じになる（チェック済みの行・同じ結果の行・同じ題の起票を重ねない）
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Optional, Protocol

from ndf import identity
from ndf.domains.run import start_conditions

RESULTS = "## 確かめの結果"
# 行ごとの結果
PASSED, FAILED, UNVERIFIED, DIFFICULT = "passed", "failed", "unverified", "difficult"
RESULT_WORDS = {PASSED: "通った", FAILED: "通らなかった", UNVERIFIED: "確かめられなかった", DIFFICULT: "検証困難"}
# 検証困難から切り出した、起きたことを検知して閉じる Issue の目印のラベル（キューに入れない）
WATCH_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: watch"
NO_EVIDENCE = "通ったと返したが、見たもの（出力の抜き書きか画面の写し）が無い"
_NUMBER = re.compile(r"(\d+)$")


class Issues(Protocol):
    """Issue の管理先（`run.trackers.Tracker`）のうち、ここが使う口。"""

    def link(self, number: int) -> str: ...

    def body(self, number: int) -> str: ...

    def file(self, title: str, text: str, after: str) -> str: ...

    def put_in_body(self, number: int, heading: str, section: str) -> None: ...

    def is_closed(self, number: int) -> bool: ...

    def close(self, number: int, note: str) -> None: ...

    def add_label(self, number: int, name: str) -> None: ...


def judged(answer: Mapping[str, Any], exists: Callable[[str], bool]) -> dict[str, Any]:
    """AI の行の回答 `answer`（`row`・`result`・`evidence`・`shots`・`reason`・`watch`）を、スクリプトが確かめた結果にする。証拠の無い「通った」と、写しのファイル（`exists` で見る）が
    無い「通った」は、確かめられなかったにする。知らない結果も確かめられなかったにする（通ったことにしない）。"""
    out = dict(answer)
    if answer["result"] not in RESULT_WORDS:
        return {**out, "result": UNVERIFIED, "reason": f"知らない結果: {answer['result']}"}
    if answer["result"] == PASSED and (not str(answer["evidence"]).strip() or not all(exists(str(s)) for s in answer["shots"])):
        return {**out, "result": UNVERIFIED, "reason": NO_EVIDENCE}
    if answer["result"] == DIFFICULT and not str(answer["reason"]).strip():
        return {**out, "result": UNVERIFIED, "reason": "検証困難と返したが、何が難しいかの理由が無い"}
    return out


def apply_result(issues: Issues, row: Mapping[str, Any], answer: Mapping[str, Any], context: Mapping[str, Any]) -> dict[str, Any]:
    """確かめの Issue に入れた行 `row`（`issue`・`text`）へ、確かめた結果 `answer`（`judged` の後）を書く。

    `context` は `at`（日時）・`version`（NDF のバージョン）・`environment`・`verify_issue`（確かめの Issue の番号）・`since`（起票の重複を
    探す起点の時刻）。書いた結果（`result`・`checked`・`closed`・`filed`）を返す。"""
    number, result = int(row["issue"]), answer["result"]
    body = issues.body(number)
    stamp = f"{context['at']}・NDF {context['version']}・環境 {context['environment']}・確かめの Issue #{context['verify_issue']}"
    filed: Optional[str] = None
    checked = False
    if result == PASSED:
        changed = start_conditions.check_condition(body, row["text"], f"確かめた: {stamp}", (start_conditions.CHECK,))
        if changed is not None and changed != body:
            section = start_conditions.conditions_text(changed)
            issues.put_in_body(number, start_conditions.HEADING, f"{start_conditions.HEADING}\n\n{section}\n")
            checked = True
    elif result == FAILED:
        filed = issues.file(f"確かめで通らなかった: {row['text']}", _failure_text(issues, row, answer, stamp), context["since"])
    elif result == DIFFICULT:
        _drop_row(issues, number, body, row["text"])
        filed = _cut_watch(issues, row, answer, context["since"])
    extra = "".join(f" {v}" for v in (answer["evidence"] if result == PASSED else answer["reason"], filed and f"→ {filed}") if v)
    _add_result_line(issues, number, f"- {RESULT_WORDS[result]}: {row['text']}（{stamp}）{extra}")
    closed = _close_if_done(issues, number, row["text"])
    return {"result": result, "checked": checked, "closed": closed, "filed": filed}


def _failure_text(issues: Issues, row: Mapping[str, Any], answer: Mapping[str, Any], stamp: str) -> str:
    return (
        f"マージ後の確かめ（ndf verify）で、条件が通らなかった。\n\n- 元の Issue: {issues.link(int(row['issue']))}\n"
        f"- 条件: {row['text']}\n- 確かめ: {stamp}\n- 起きたこと: {answer['reason']}\n- 見たもの: {answer['evidence']}\n"
    )


def _cut_watch(issues: Issues, row: Mapping[str, Any], answer: Mapping[str, Any], since: str) -> Optional[str]:
    """検証困難の行を、起きたことを検知する `count:` の行で書いた別の Issue に切り出す（ラベル `ndf: watch`）。検知の行が無ければ切り出さない。"""
    watch = [w for w in answer["watch"] if start_conditions.typed(w) and str(w).startswith(f"{start_conditions.COUNT}:")]
    if not watch:
        return None
    text = (
        f"検証困難として外した条件を、実際に起きたことで確かめる（ndf verify）。\n\n- 元の Issue: {issues.link(int(row['issue']))}\n"
        f"- 条件: {row['text']}\n- 難しい理由: {answer['reason']}\n\n{start_conditions.conditions_section(watch)}"
    )
    url = issues.file(f"起きたことで確かめる: {row['text']}", text, since)
    found = _NUMBER.search(url)
    if found is not None:
        issues.add_label(int(found[1]), WATCH_LABEL)
    return url


def _drop_row(issues: Issues, number: int, body: str, text: str) -> None:
    """本文の `## 着手の条件` から、文が `text` の `check:` の行を外す。"""
    section = start_conditions.conditions_text(body)
    if section is None:
        return
    lines = section.splitlines()
    kept = [
        line
        for line in lines
        if not (
            (c := start_conditions.condition_of(line)) is not None and c["kind"] == start_conditions.CHECK and c["text"].startswith(text)
        )
    ]
    if kept != lines:
        issues.put_in_body(number, start_conditions.HEADING, f"{start_conditions.HEADING}\n\n" + "\n".join(kept) + "\n")


def _add_result_line(issues: Issues, number: int, line: str) -> None:
    body = issues.body(number)
    found = start_conditions.section_text(body, RESULTS)
    kept = [] if found is None else found.splitlines()
    if line not in kept:
        issues.put_in_body(number, RESULTS, f"{RESULTS}\n\n" + "\n".join([*kept, line]) + "\n")


def _close_if_done(issues: Issues, number: int, text: str) -> bool:
    """条件が全部済んだ（チェック済みか、外して残りが無い）元の Issue を閉じる。閉じたか。"""
    body = issues.body(number)
    left = start_conditions.read_conditions(body)
    if start_conditions.conditions_text(body) is None or any(not c["checked"] for c in left) or issues.is_closed(number):
        return False
    issues.close(number, f"マージ後の確かめ（{text}）が済み、着手の条件がすべて済んだ")
    return True


def write_answers(
    issues: Issues,
    rows: Sequence[Mapping[str, Any]],
    answers: Sequence[Mapping[str, Any]],
    context: Mapping[str, Any],
    exists: Callable[[str], bool],
) -> list[dict[str, Any]]:
    """確かめの Issue の行 `rows` へ、AI の回答 `answers`（行の文 `row` ごと）を書く。確かめの Issue に入れていない行（`human:` など）への
    回答は読まない。回答の無い行は、確かめられなかったとして書く。"""
    by_text = {str(a["row"]): a for a in answers}
    out = []
    for row in rows:
        answer = by_text[row["text"]] if row["text"] in by_text else unverified_answer(row["text"], "AI の回答にこの行が無い")
        out.append(apply_result(issues, row, judged(answer, exists), context))
    return out


def unverified_answer(text: str, reason: str) -> dict[str, Any]:
    """行 `text` を確かめられなかったとする回答。"""
    return {"row": text, "result": UNVERIFIED, "evidence": "", "shots": [], "reason": reason, "watch": []}
