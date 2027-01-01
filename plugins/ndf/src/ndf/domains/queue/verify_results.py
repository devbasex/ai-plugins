"""`ndf verify` の確かめの結果を元の Issue へ書く（#6386。設計は docs/ndf/detail/queue-verify.md の「確かめの結果」「検証困難」）。

AI は行ごとの結果（決まった形の JSON）を返すだけで、本文を書くのはここである。結果は次のとおり:

| 結果 | 元の Issue にすること |
| --- | --- |
| 通った | `check:` の行の先頭を `- [x]` にし、`## 確かめの結果` に日時・NDF のバージョン・環境・確かめの Issue・見たものを書く。条件が全部済めば閉じる |
| 通らなかった | 不具合の Issue を起票し、`## 確かめの結果` にその URL を書く。行にはチェックを付けない |
| 通らなかった（改善の測り直し） | 数値が良くならなかった。変更を戻すか次の候補の材料にするかを決める Issue を起票し、行を外す。残りの条件が全部済めば閉じる（#6713） |
| 通らなかった（Vision への提案の効き目） | 期待した変化が出なかった。起票せずに行を外し、提案の台帳に書く。次の提案の回が、直すか消す提案にする（#7962） |
| 測れなかった（同じ） | 2 回続けて確かめられなかったか、検証困難だった。行を外し、提案の台帳に書く。効き目が無かったとは扱わない |
| 確かめられなかった | `## 確かめの結果` に理由を書いて行を残す |
| 検証困難 | 行をチェックを付けずに外し、`## 確かめの結果` に理由を書く。残りの条件が全部済めば閉じる。起きたことを検知する `count:` の行があれば、別の Issue に切り出す（ラベル `ndf: watch`） |

- 証拠の無い「通った」（見たものが空・画面の写しのファイルが無い）は、確かめられなかったとして書く
- チェックを付けるのは確かめの Issue に入れた `check:` の行だけで、`human:`・`decide:` の行には AI が何を返しても付けない。
  利用の記録で確かめた行（`verify_usage`。#6675）だけは、スクリプトが検査を通した `human:` の行にも付ける
- 結果は `## 進行` でなく `## 確かめの結果` に書く。`## 進行` の書き換えは人の作業（`human:`）が済んだこととして読まれるためである
- 同じ結果を 2 回書いても 1 回と同じになる（チェック済みの行・同じ結果の行・同じ題の起票を重ねない）

AI が確かめられない行の仕分け（`verify_plan` の 5 つ）も、ここが元の Issue へ書く（`apply_sort`）。切り出した Issue（`ndf: watch`）は、
`## 着手の条件` の `count:` が全部成り立てば閉じ、`## 期待と違ったことを見る行` の `count:` が 1 つでも成り立てば不具合を起票する（`watch_verdict`）。
手段が足りない行をまとめた Issue の `## 手段を待つ行` からは、元の Issue が閉じた行と済んだ行を外し、待つ行が無くなれば閉じる（`prune_lacking`。#6572）。
2 つの計画が同じ環境の Issue を同時に起票しても、起票の後と掃除のたびに番号の最も小さい 1 件へ待つ行を移して、ほかを閉じる（`merge_lacking`。#6831）。
確かめている間に行が次のバージョンの確認のまとめ へ移ったら、移る前の行に書いた結果を移った先の行へ写す（`copy_result`。#6961）。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any, Optional, Protocol

from ndf import identity
from ndf.core import issue_sections
from ndf.domains.queue import verifications, verify_plan
from ndf.domains.queue.proposal_ledger import State
from ndf.domains.run import design_only, operation, release_checks, remeasure, start_conditions

RESULTS = start_conditions.RESULTS_HEADING
# 行ごとの結果
PASSED, FAILED, UNVERIFIED, DIFFICULT = "passed", "failed", "unverified", "difficult"
RESULT_WORDS = {PASSED: "通った", FAILED: "通らなかった", UNVERIFIED: "確かめられなかった", DIFFICULT: "検証困難"}
# 提案の効き目を測れなかった（AI は返さず、スクリプトだけが決める）と、提案の効き目の結果 → 提案の台帳の状態・人が読む語（#7962）
UNMEASURED = "unmeasured"
_EFFECTS = {
    PASSED: (State.EFFECTIVE, "期待した変化が出た"),
    FAILED: (State.INEFFECTIVE, "期待した変化が出なかった"),
    UNMEASURED: (State.UNMEASURED, "測れなかった"),
}
# 書いた結果が持つ、効き目が決まったことの 1 行の知らせの項目
EFFECT = "effect"
# AI が確かめられない行の仕分けの語（`verify_plan` の仕分けの名前 → 結果の行の語）
SORT_WORDS = {
    verify_plan.WORK: "作業として切り出した",
    verify_plan.LACKING: "手段が足りない",
    verify_plan.PEOPLE: "人にしかできない",
    verify_plan.DUPLICATE: "重複としてまとめた",
}
# 切り出した Issue の、起きて期待と違ったことを見る行の見出し
WATCH_FAILED = "## 期待と違ったことを見る行"
# 検証困難から切り出した、起きたことを検知して閉じる Issue の目印のラベル（キューに入れない）
WATCH_LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: watch"
# AI のステップが時間切れになって確かめられなかった行の、回答と結果の項目（次の回は、ほかの行と組ませない。#7188）
TIMED_OUT = "step_timeout"
# 時間切れになった行を次に流す形（`verify_plan` の `ALONE`・`SPLIT`・`STOPPED`。#7348）と、失敗したステップの回答が持つ失敗の理由
NEXT_FORM, STEP_FAILED = "next_form", "step_failed"
STOPPED_NOTE = "。場面ごとに分けても収まらないので集め直さない。この行を小さい行に分けて書き直すと、また確かめる"
NO_EVIDENCE = "通ったと返したが、見たもの（出力の抜き書きか画面の写し）が無い"
# 測り直しで良くならなかった改善の Issue の題の頭・題の文字数の上限（GitHub の 256 文字に収める）・受け入れ条件・決めること（#6713）
INEFFECTIVE_TITLE = "測り直しで良くならなかった: "
TITLE_CHARS = 200
INEFFECTIVE_CRITERIA = (
    f"{issue_sections.HEADING}\n\n- [ ] 着手の条件で決まったほうを行う。「戻す」なら、効かなかった変更を戻す。"
    "「次の候補の材料にする」なら、効かなかった理由を調べ、同じ数値に効く別の直しを入れる\n"
)
INEFFECTIVE_CHOICE = (
    f"{start_conditions.DECIDE}: 効かなかった変更を戻すか、残して次の候補の材料にするか（選択肢: 戻す / 次の候補の材料にする）"
)
_NUMBER = re.compile(r"(\d+)$")
# 手段が足りない行を環境ごとにまとめる Issue の題の頭と、待つ行の見出し
LACKING_TITLE = "確かめの手段が足りない: 環境 "
LACKING_ROWS = "## 手段を待つ行"


class Issues(verifications.Issues, Protocol):
    """Issue の管理先（`run.trackers.Tracker`）のうち、ここが使う口。検証リクエストの使う口に、起票の使い回しの条件・ラベル・変わった行を足す。"""

    def ref(self, number: int) -> str: ...

    def file(self, title: str, text: str, after: str, reusable: Callable[[dict[str, Any]], bool] = ...) -> str: ...

    def add_label(self, number: int, name: str) -> None: ...

    def changed_rows(self, since: str) -> list[dict[str, Any]]: ...

    def refile(self, number: int, title: str, text: str) -> None: ...

    def is_mine(self, row: Mapping[str, Any]) -> bool: ...


def file_verify(issues: Issues, environment: str, rows: Sequence[Mapping[str, Any]], since: str, busy: Collection[int] = ()) -> int:
    """環境 `environment` の確かめの Issue を起票し、ラベル `ndf: verify` を付けて番号を返す。同じ題の Issue は開いているものだけを使い回す
    （閉じた Issue は `ndf verify` が前の回の結果で終え、足した行を確かめない。#6643）。計画の記録にある番号 `busy`（流している・待つステップ・
    流し直しを待つ）は使い回さない。使い回したときは、本文の確かめる行を `rows` に書き直す（#6923）。"""
    title, text = verify_plan.verify_issue_title(environment), verify_plan.verify_issue_text(environment, rows)
    reused: list[int] = []

    def usable(found: dict[str, Any]) -> bool:
        if not verify_plan.open_issue(found) or int(found["number"]) in busy:
            return False
        reused.append(int(found["number"]))
        return True

    number = int(issues.file(title, text, since, usable).rsplit("/", 1)[1])
    if reused:
        issues.refile(number, title, text)
    issues.add_label(number, verify_plan.VERIFY_LABEL)
    return number


def _watch_lines(lines: Any) -> list[str]:
    """検知の行のうち、`count:` の形で書けたもの。"""
    return [str(w) for w in lines if start_conditions.typed(str(w)) and str(w).startswith(f"{start_conditions.COUNT}:")]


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

    `context` は `at`（日時）・`version`（NDF のバージョン）・`environment`・`verify_issue`（確かめの Issue の番号。仕分けで書くときは None）・`since`（起票の重複を
    探す起点の時刻）・`note_effect`（提案の効き目を提案の台帳へ書く `proposal_ledger.note_effect`。リポジトリは渡してある）。利用の記録で確かめた（`verify_usage`。#6675）ときは、どの記録で確かめたか `by`（E 番号）と、チェックを付けてよい行の種類 `kinds`
    を足す。書いた結果（`result`・`checked`・`closed`・`filed`）を返す。"""
    number = int(row["issue"])
    body = issues.body(number)
    if remeasure.is_effect(row["text"]):
        answer = _settle_effect(row, answer, context, _unverified_before(issues, body, row["text"], context))
    result = answer["result"]
    where = _checked_by(issues, context)
    stamp = f"{context['at']}・NDF {context['version']}・環境 {context['environment']}・{where}"
    filed: Optional[str] = None
    checked = False
    if result == PASSED:
        kinds = tuple(context["kinds"]) if "kinds" in context else (start_conditions.CHECK,)
        changed = start_conditions.check_condition(body, row["text"], f"確かめた: {stamp}", kinds)
        if changed is not None and changed != body:
            section = start_conditions.conditions_text(changed)
            issues.put_in_body(number, start_conditions.HEADING, f"{start_conditions.HEADING}\n\n{section}\n")
            checked = True
    elif result in (FAILED, UNMEASURED):
        filed = _settle_unmet(issues, row, answer, body, stamp, context["since"])
    elif result == DIFFICULT:
        _drop_row(issues, number, body, row["text"])
        filed = _cut_watch(issues, row, answer, context["since"])
    extra = "".join(f" {v}" for v in (answer["evidence"] if result == PASSED else answer["reason"], filed and f"→ {filed}") if v)
    add_result_line(issues, number, f"- {result_word(result)}: {row['text']}（{stamp}）{extra}")
    closed = _close_if_done(issues, number, row["text"])
    effect = {EFFECT: answer[EFFECT]} if EFFECT in answer else {}
    return {"result": result, "checked": checked, "closed": closed, "filed": filed, **effect}


def _settle_unmet(issues: Issues, row: Mapping[str, Any], answer: Mapping[str, Any], body: str, stamp: str, since: str) -> Optional[str]:
    """通らなかったか測れなかった行の後始末をし、起票した Issue の URL（無ければ None）を返す。測った結果が出た行は、測り直し続けないように外す。"""
    number, text = int(row["issue"]), row["text"]
    if answer["result"] == UNMEASURED or EFFECT in answer:  # 直すか消す提案は、次の提案の回が出す（#7962）
        _drop_row(issues, number, body, text)
        return None
    if remeasure.is_remeasure(text):
        filed = _file_ineffective(issues, row, answer, stamp, since)
        _drop_row(issues, number, body, text)
        return filed
    # 行は残って確かめ直すので、直して閉じた不具合を使い回すと、また通らなかったことが閉じた Issue に埋もれる（#6643）
    return issues.file(f"確かめで通らなかった: {text}", _failure_text(issues, row, answer, stamp), since, verify_plan.open_issue)


def result_word(result: str) -> str:
    """結果 `result` の、人が読む語。"""
    return _EFFECTS[UNMEASURED][1] if result == UNMEASURED else RESULT_WORDS[result]


def _unverified_before(issues: Issues, body: str, text: str, context: Mapping[str, Any]) -> bool:
    """行 `text` を、今の確かめの Issue とは別の回でも確かめられなかったか（本文の `## 確かめの結果` から読む）。"""
    section = start_conditions.section_text(body, RESULTS)
    head, here = f"- {RESULT_WORDS[UNVERIFIED]}: {text}（", f"・{_checked_by(issues, context)}）"
    return any(line.startswith(head) and here not in line for line in ([] if section is None else section.splitlines()))


def _settle_effect(row: Mapping[str, Any], answer: Mapping[str, Any], context: Mapping[str, Any], again: bool) -> dict[str, Any]:
    """Vision への提案の効き目の行 `row` の結果 `answer` を、期待した変化が出た・出なかった・測れなかったのどれかに決め、提案の台帳へ書き、
    1 行の知らせ（`EFFECT`）を添える（#7962）。初めて確かめられなかった行（`again` が偽）は決めず、後で確かめ直す。"""
    if answer["result"] == UNVERIFIED and not again:
        return dict(answer)
    settled = dict(answer)
    if answer["result"] in (UNVERIFIED, DIFFICULT):
        why = "2 回続けて確かめられなかった" if answer["result"] == UNVERIFIED else RESULT_WORDS[DIFFICULT]
        settled |= {"result": UNMEASURED, "reason": f"{why}: {answer['reason']}"}
    state, word = _EFFECTS[settled["result"]]
    origin = release_checks.split_origin(row["text"])[1] or int(row["issue"])
    # 提案の台帳はだれでも読めることがあるので、AI が見たものは書かず、どこで確かめたかだけを残す
    reason = settled["measured_text"] if "measured_text" in settled else f"環境 {context['environment']} での確かめ"
    context["note_effect"](origin, state, reason, settled.get("value"))
    said = f"。{settled['measured_text']}" if "measured_text" in settled else ""
    return {**settled, EFFECT: f"Vision への提案から作った #{origin} の効き目: {word}{said}"}


def _checked_by(issues: Issues, context: Mapping[str, Any]) -> str:
    """結果の行に書く、どこで確かめたか: 利用の記録の E 番号・仕分け・確かめの Issue。"""
    if "by" in context:
        return str(context["by"])
    return "仕分け" if context["verify_issue"] is None else f"確かめの Issue {issues.ref(context['verify_issue'])}"


def _failure_text(issues: Issues, row: Mapping[str, Any], answer: Mapping[str, Any], stamp: str) -> str:
    return (
        f"マージ後の確かめ（ndf verify）で、条件が通らなかった。\n\n- 元の Issue: {issues.link(int(row['issue']))}\n"
        f"- 条件: {row['text']}\n- 確かめ: {stamp}\n- 起きたこと: {answer['reason']}\n- 見たもの: {answer['evidence']}\n"
    )


def _file_ineffective(issues: Issues, row: Mapping[str, Any], answer: Mapping[str, Any], stamp: str, since: str) -> str:
    """測り直しで数値が良くならなかった改善の、変更を戻すか次の候補の材料にするかを決める Issue を起票し、URL を返す（#6713）。
    決めるまで流さないよう、`decide:` の着手の条件と条件待ちのラベルを付ける。"""
    text = (
        "課題発見（ndf discover）が見つけた改善を入れたが、リリースの後に測り直しても数値が良くならなかった。\n\n"
        f"- 元の Issue: {issues.link(int(row['issue']))}\n- 条件: {row['text']}\n- 測り直し: {stamp}\n"
        f"- 結果: {answer['reason']}\n- 見たもの: {answer['evidence']}\n\n{INEFFECTIVE_CRITERIA}\n"
        f"{start_conditions.conditions_section([INEFFECTIVE_CHOICE])}"
    )
    url = issues.file(f"{INEFFECTIVE_TITLE}{row['text']}"[:TITLE_CHARS], text, since, verify_plan.open_issue)
    found = _NUMBER.search(url)
    if found is not None:
        issues.add_label(int(found[1]), start_conditions.LABEL)
    return url


def _cut_watch(issues: Issues, row: Mapping[str, Any], answer: Mapping[str, Any], since: str) -> Optional[str]:
    """検証困難の行を、起きたことを検知する `count:` の行で書いた別の Issue に切り出す（ラベル `ndf: watch`）。検知の行が無ければ切り出さない。"""
    watch = _watch_lines(answer["watch"])
    if not watch:
        return None
    failed = _watch_lines(answer["watch_failed"] if "watch_failed" in answer else [])
    marks = f"\n{WATCH_FAILED}\n\n" + "".join(f"- {w}\n" for w in failed) if failed else ""
    text = (
        f"検証困難として外した条件を、実際に起きたことで確かめる（ndf verify）。\n\n- 元の Issue: {issues.link(int(row['issue']))}\n"
        f"- 条件: {row['text']}\n- 難しい理由: {answer['reason']}\n\n{start_conditions.conditions_section(watch)}{marks}"
    )
    url = issues.file(f"起きたことで確かめる: {row['text']}", text, since)
    found = _NUMBER.search(url)
    if found is not None:
        issues.add_label(int(found[1]), WATCH_LABEL)
    return url


def _drop_row(issues: Issues, number: int, body: str, text: str, instead: Optional[str] = None) -> None:
    """本文の `## 着手の条件` から、文が `text` の `check:` の行を外す（`instead` があれば、その行に置き換える）。"""
    section = start_conditions.conditions_text(body)
    if section is None:
        return
    lines = section.splitlines()
    kept = [
        line
        if not (
            (c := start_conditions.condition_of(line)) is not None and c["kind"] == start_conditions.CHECK and c["text"].startswith(text)
        )
        else f"- {instead}"
        if instead is not None
        else None
        for line in lines
    ]
    kept = [line for line in kept if line is not None]
    if kept != lines:
        issues.put_in_body(number, start_conditions.HEADING, f"{start_conditions.HEADING}\n\n" + "\n".join(kept) + "\n")


def add_result_line(issues: Issues, number: int, line: str, heading: str = RESULTS) -> None:
    """本文の見出し `heading` の章に 1 行足す（同じ行があれば足さない）。"""
    body = issues.body(number)
    found = start_conditions.section_text(body, heading)
    kept = [] if found is None else found.splitlines()
    if line not in kept:
        issues.put_in_body(number, heading, f"{heading}\n\n" + "\n".join([*kept, line]) + "\n")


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
        if answer.get(NEXT_FORM) == verify_plan.STOPPED:
            answer = {**answer, "reason": f"{answer['reason']}{STOPPED_NOTE}"}
        out.append({**apply_result(issues, row, judged(answer, exists), context), **timeout_marks(answer)})
    return out


def timeout_marks(found: Mapping[str, Any]) -> dict[str, Any]:
    """回答か結果 `found` の、時間切れの項目（時間切れになったか・次に流す形）だけ。"""
    return {k: found[k] for k in (TIMED_OUT, NEXT_FORM) if k in found}


def _collected(parts: Iterable[Mapping[str, Any]], key: str) -> list[Any]:
    """回答 `parts` の並びの項目 `key` を、順に 1 つの並びにつなぐ。"""
    return [found for p in parts for found in p[key]]


def joined(parts: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """1 行を場面ごとに確かめた回答 `parts` を、行の回答 1 つにまとめる（#7348）。全部の場面が通ったときだけ通ったとし、通らなかった場面が
    あれば通らなかった、確かめられなかった場面があれば確かめられなかったとする。済んだ場面の結果は理由に残す。"""
    if len(parts) == 1:
        return dict(parts[0])
    results = {p["result"] for p in parts}
    result = next(r for r in (FAILED, UNVERIFIED, DIFFICULT, PASSED) if r in results)
    scenes = [f"場面 {i}: {RESULT_WORDS[p['result']]}（{p['reason'] or p['evidence']}）" for i, p in enumerate(parts, 1)]
    marks = {k: v for p in parts for k, v in timeout_marks(p).items()} if result == UNVERIFIED else {}
    return {
        "row": parts[0]["row"],
        "result": result,
        "evidence": " / ".join(str(p["evidence"]) for p in parts if p["evidence"]),
        "shots": _collected(parts, "shots"),
        "reason": "" if result == PASSED else " / ".join(scenes),
        "watch": _collected(parts, "watch"),
        "watch_failed": _collected((p for p in parts if "watch_failed" in p), "watch_failed"),
        **marks,
    }


def copy_result(
    issues: Issues, run: Mapping[str, Any], row: Mapping[str, Any], moved: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    """確かめの Issue `run`（`issue`・`environment`）が移る前の行（`moved` の `issue`・`result`）に書いた結果を、移った先の行 `row` へ
    写す（#6961）。見たものは移る前の行の結果にあるので、写したことだけを書く。`context` は `at`・`version`・`since`。"""
    said = f"確かめの Issue {issues.ref(run['issue'])} が {issues.ref(moved['issue'])} の行で確かめた結果を写した"
    answer = {"row": row["text"], "result": moved["result"], "evidence": said, "shots": [], "reason": said, "watch": []}
    return apply_result(issues, row, answer, {**context, "environment": run["environment"], "verify_issue": run["issue"]})


def unverified_answer(text: str, reason: str) -> dict[str, Any]:
    """行 `text` を確かめられなかったとする回答。"""
    return {"row": text, "result": UNVERIFIED, "evidence": "", "shots": [], "reason": reason, "watch": []}


def apply_sort(issues: Issues, row: Mapping[str, Any], sorted_: Mapping[str, Any], context: Mapping[str, Any]) -> dict[str, Any]:
    """AI が確かめられない行 `row`（`issue`・`text`・`environment`・`what`）へ、直した仕分け `sorted_`（`sort`・`reason`・`watch`・`watch_failed`）を書く。

    | 仕分け | 元の Issue にすること |
    | --- | --- |
    | 人にしかできない | 行を `human:` に書き換える |
    | 検証困難 | `apply_result` の検証困難と同じ（行を外し、検知の行があれば切り出す） |
    | 人にしかできない・重複（Vision への提案の効き目の行） | 測れなかったとして行を外し、提案の台帳に書く（#7962） |
    | 手段が足りない | 環境ごとに 1 件の Issue にまとめて行を足し、行は残す |
    | 作業 | 作業の Issue を起票して行を外す。設計の承認が済んだ Issue（`design_only`）なら、起票せずにその Issue の手順へ移し、運用の Issue にする（#7400） |
    | 重複 | 行を外す |

    `context` は `at`・`version`・`since`・`note_effect`。書いた結果（`sort`・`closed`・`filed`）を返す。"""
    sort, number, text = sorted_["sort"], int(row["issue"]), str(row["text"])
    if sort == verify_plan.DIFFICULT or (sort in (verify_plan.PEOPLE, verify_plan.DUPLICATE) and remeasure.is_effect(text)):
        watch = {"watch": sorted_["watch"], "watch_failed": sorted_["watch_failed"]}
        answer = {**unverified_answer(text, str(sorted_["reason"])), "result": DIFFICULT, **watch}
        got = apply_result(issues, row, answer, {**context, "environment": row["environment"], "verify_issue": None})
        return {"sort": sort, **{k: v for k, v in got.items() if k in ("closed", "filed", EFFECT)}}
    filed: Optional[str] = None
    body = issues.body(number)
    if sort == verify_plan.PEOPLE:
        _drop_row(issues, number, body, text, f"{start_conditions.HUMAN}: {row['what']}")
    elif sort == verify_plan.LACKING:
        filed = _file_lacking(issues, row, context["since"])
    elif sort == verify_plan.WORK and _goes_to_steps(row, body):
        _move_to_steps(issues, number, body)
        add_result_line(issues, number, f"- この Issue の手順へ移した: {text}（{context['at']}・NDF {context['version']}・仕分け）")
        return {"sort": sort, "closed": False, "filed": None}
    elif sort == verify_plan.WORK:
        filed = issues.file(f"確かめから切り出した作業: {row['what']}", _work_text(issues, row, sorted_), context["since"])
        _drop_row(issues, number, body, text)
    else:
        _drop_row(issues, number, body, text)
    note = "".join(f" {v}" for v in (str(sorted_["reason"]).strip(), filed and f"→ {filed}") if v)
    add_result_line(issues, number, f"- {SORT_WORDS[sort]}: {text}（{context['at']}・NDF {context['version']}・仕分け）{note}")
    return {"sort": sort, "closed": _close_if_done(issues, number, text), "filed": filed}


def _goes_to_steps(row: Mapping[str, Any], body: str) -> bool:
    """作業の行 `row` を、起票せずに元の Issue（本文 `body`）の手順へ移すか（#7400）。"""
    return operation.HANDS_OVER and (design_only.is_settled(body) or _in_steps(row, body))


def _in_steps(row: Mapping[str, Any], body: str) -> bool:
    """`check:` の行 `row` の作業が、もう本文の `## 手順` にあるか（同じ Issue のほかの行と一緒に移した）。"""
    return str(row["what"]) in {step.text for step in operation.steps_of(body)}


def _move_to_steps(issues: Issues, number: int, body: str) -> None:
    """設計の承認の後に残った作業を、その Issue の `## 手順` へ移し、運用の Issue にする。別の Issue を起票すると、同じころに人が出した
    指示と食い違っても気づけない（#7400）。作業の結果を見る確かめが先に流れないよう、残る `check:` の行は順のまま全部移す。"""
    left = [c for c in start_conditions.read_conditions(body) if c["kind"] == start_conditions.CHECK and not c["checked"]]
    steps = [operation.Step(operation.AI, str(c["what"])) for c in left if not _in_steps(c, body)]
    issues.add_label(number, operation.LABEL)
    if steps:
        issues.put_steps(number, operation.steps_section([*operation.steps_of(body), *steps]))
    for c in left:
        _drop_row(issues, number, issues.body(number), str(c["text"]))


def _file_lacking(issues: Issues, row: Mapping[str, Any], since: str) -> str:
    """環境の「手段が足りない」の Issue に待つ行 `row` を足し、その URL を返す。開いていればそれを使い、無ければ起票する。起票の後に同じ題の
    開いた Issue を読み直し、ほかの計画が同時に起票していれば番号の最も小さい 1 件にまとめる（#6831。待つ行は、まとめた後に足す）。"""
    title = f"{LACKING_TITLE}{row['environment']}"
    filed = issues.file(title, _lacking_text(row), since, verify_plan.open_issue)
    found = _NUMBER.search(filed)
    if found is None:
        return filed
    groups = lacking_groups([row for row in issues.changed_rows(since) if issues.is_mine(row)])
    same = groups[title] if title in groups else []
    number = merge_lacking(issues, [int(found[1]), *same])
    add_result_line(issues, number, f"- {issues.link(int(row['issue']))}: {row['text']}", LACKING_ROWS)
    prune_lacking(issues, number)
    return issues.link(number)


def lacking_groups(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[int]]:
    """Issue の一覧の行 `rows` のうち、開いている「手段が足りない」の Issue の番号を題（環境）ごとに。"""
    out: dict[str, list[int]] = {}
    for found in rows:
        if verify_plan.open_issue(found) and str(found["title"]).startswith(LACKING_TITLE):
            out.setdefault(str(found["title"]), []).append(int(found["number"]))
    return out


def merge_lacking(issues: Issues, numbers: Sequence[int]) -> int:
    """同じ環境の「手段が足りない」の Issue `numbers` を、番号の最も小さい 1 件にまとめ、その番号を返す（#6831）。
    ほかの Issue の待つ行をその 1 件へ移して閉じる。どの計画が先にまとめても、同じ 1 件が残る。"""
    first, *rest = sorted(set(numbers))
    for number in rest:
        section = start_conditions.section_text(issues.body(number), LACKING_ROWS)
        for line in [] if section is None else section.splitlines():
            if line.strip():
                add_result_line(issues, first, line, LACKING_ROWS)
        issues.close(number, f"同じ環境の {issues.link(first)} と重なったので、待つ行をそちらへ移した")
    return first


def prune_lacking(issues: Issues, number: int) -> bool:
    """手段が足りない Issue `number` の待つ行から、元の Issue が閉じた行と、元の Issue で済んだ（`- [x]`）行を外す（#6572）。
    待つ行が 1 つも残らなければ、理由を書いて閉じる。閉じたか。"""
    section = start_conditions.section_text(issues.body(number), LACKING_ROWS)
    if section is None:
        return False
    lines = section.splitlines()
    kept = [line for line in lines if not _waiting_done(issues, line)]
    if kept != lines:
        issues.put_in_body(number, LACKING_ROWS, f"{LACKING_ROWS}\n\n" + "\n".join(kept) + "\n")
    if kept or issues.is_closed(number):
        return False
    issues.close(number, "手段を待つ行が無くなった（元の Issue が閉じたか、元の Issue で済んだ）")
    return True


def _waiting_done(issues: Issues, line: str) -> bool:
    """待つ行 `- <元の Issue>: <行の文>` の元の Issue が閉じたか、元の Issue でその行が済んだか。形の読めない行は外さない。"""
    link, _, text = line.removeprefix("- ").partition(": ")
    found = _NUMBER.search(link)
    if found is None or not text:
        return False
    source = int(found[1])
    if issues.is_closed(source):
        return True
    return any(c["checked"] and c["text"].startswith(text) for c in start_conditions.read_conditions(issues.body(source)))


def _lacking_text(row: Mapping[str, Any]) -> str:
    return (
        f"マージ後の確かめ（ndf verify）で、環境 `{row['environment']}` へ届く手段が無い。設定の `verify.environments` に環境と届く手段"
        "（`reach`）を書くと、下の行が確かめの Issue に集まる。環境がまだ無ければ、クラウドより先に、所有PC の中にローカル検証環境を作る"
        "（Skill `local-env`）。\n"
    )


def _work_text(issues: Issues, row: Mapping[str, Any], sorted_: Mapping[str, Any]) -> str:
    return (
        f"マージ後の確かめ（ndf verify）の仕分けで、確認でなく作業だった条件。\n\n- 元の Issue: {issues.link(int(row['issue']))}\n"
        f"- 条件: {row['text']}\n- 仕分けの根拠: {sorted_['reason']}\n"
    )


def is_watch(row: Mapping[str, Any]) -> bool:
    """Issue の一覧の 1 件が、検証困難から切り出した Issue（ラベル `ndf: watch`）か。検知だけを行い、`ndf run` では流さない。"""
    return any(label["name"] == WATCH_LABEL for label in row["labels"])


def without_watch(
    opened: Sequence[Mapping[str, Any]], progress: Sequence[Mapping[str, Any]]
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """開いている Issue の一覧 `opened` と `ndf run` の進み具合の行 `progress` から、検証困難から切り出した Issue を除いたもの。"""
    watched = {f"#{r['number']}" for r in opened if is_watch(r)}
    return [r for r in opened if not is_watch(r)], [r for r in progress if r["name"] not in watched]


def watch_queries(body: str) -> list[str]:
    """切り出した Issue の本文の、検知の検索（`## 着手の条件` と `## 期待と違ったことを見る行` の `count:`）。"""
    rows = [*start_conditions.read_conditions(body), *_failure_marks(body)]
    return list(dict.fromkeys(c["query"] for c in rows if c["kind"] == start_conditions.COUNT))


def _failure_marks(body: str) -> list[dict[str, Any]]:
    section = start_conditions.section_text(body, WATCH_FAILED)
    lines = [] if section is None else section.splitlines()
    return [c for c in (start_conditions.condition_of(line) for line in lines) if c is not None]


def watch_verdict(body: str, counts: Mapping[str, int]) -> Optional[str]:
    """切り出した Issue の検知の結果: 期待と違ったことを見る行が 1 つでも成り立てば `FAILED`、正しく終わったことの行が全部成り立てば
    `PASSED`、どちらでもなければ None（待ち続ける）。読めていない検索は成り立たないとする。"""

    def met(c: Mapping[str, Any]) -> bool:
        return c["kind"] == start_conditions.COUNT and c["query"] in counts and start_conditions.reached(c, counts[c["query"]])

    if any(met(c) for c in _failure_marks(body)):
        return FAILED
    passed = start_conditions.read_conditions(body)
    return PASSED if passed and all(met(c) for c in passed) else None
