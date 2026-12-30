"""`ndf supervisor` の検証リクエストの後処理: 人の回答で、対象の Issue を変える（#6389）。

回答は `ndf ask answer`（かフロント）が状態の保存先に残す。ここはサイクルごとにまだ Issue へ写していない回答を読み、次を行ってから
結果のファイル（`ask-applied`）を書く。書いた回答は読み直さない。計画が動いていなければ、同じ後処理を `ndf ask answer` が呼ぶ（`reflect_answers`。#7247）。

| 回答 | 対象の Issue に行うこと |
| --- | --- |
| 期待どおり | 着手の条件の行（リクエストの `condition`）にチェックと回答した人・日時を書く。条件がすべてチェック済みなら Issue を閉じる |
| 期待と違う | 不具合として起票し、結果の行に起票した Issue の URL と、条件の行とつなぐマーカー（`acceptance_rows`。#7246）を書く（起票した Issue の本文は元の Issue を指す） |
| できない | 結果の行に理由を書く |

リクエストに `operation_steps` があれば、運用の Issue（`run.operation`。#7175）の作業のリクエストとして扱う。期待どおりなら、挙げた手順に
済みと結果の 1 行を付ける。期待と違っても不具合は起票しない（次にすることはオーガナイザーが決める）。

別のリポジトリの Issue を対象にしたリクエスト（`target.other`。#7579）では、結果の行を対象の Issue に書き、条件のチェック・起票・Issue を閉じることは、
リクエストを出した側の Issue（依頼元の Issue）で行う。中身を書いてはいけない側には、回答の選択肢と短い ID だけを書く（`ask.other_target.contents`）。

どの回答も、本文の `## 検証リクエストの結果` に 1 行を足す。途中で失敗しても、同じ回答で始めからやり直すと同じ結果になる
（チェック済みの行・同じ結果の行・同じ題の起票を重ねない）。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Collection, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf import slot_pool
from ndf.core import places
from ndf.domains.ask import brief, files, store, verify
from ndf.domains.ask.other_target import Contents
from ndf.domains.queue import acceptance_rows
from ndf.domains.run import operation, start_conditions

RESULTS = "## 検証リクエストの結果"


class Issues(Protocol):
    """Issue の管理先（`run.trackers.Tracker`）のうち、ここが使う口。"""

    def link(self, number: int) -> str: ...

    def body(self, number: int) -> str: ...

    def file(self, title: str, text: str, after: str) -> str: ...

    def put_in_body(self, number: int, heading: str, section: str) -> None: ...

    def put_steps(self, number: int, section: str) -> None: ...

    def is_closed(self, number: int) -> bool: ...

    def close(self, number: int, note: str) -> None: ...


class Target(NamedTuple):
    """別のリポジトリの対象の Issue に書く口（#7579）。`contents` は、Issue を変える直前に読んだ公開範囲で中身を書いてよいか、
    `guard` は、対象の Issue に書く文から、公開してはいけない値を伏せる。"""

    issues: Issues
    number: int
    contents: Contents
    guard: Callable[[str], str]


def unapplied(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` から出し、回答が来て、まだ Issue を変えていない検証リクエスト（出した順）。"""
    return [q for q in _requests_from(main) if q["state"] == files.ANSWERED and q["issue"] is None]


def waiting_requests(main: str) -> dict[int, list[dict[str, Any]]]:
    """対象の Issue の番号 → リポジトリ `main` から出し、回答を待っている検証リクエスト（出した順）。"""
    found: dict[int, list[dict[str, Any]]] = {}
    for question in (q for q in _requests_from(main) if q["state"] == files.WAITING):
        found.setdefault(verify.target_issue(question), []).append(question)
    return found


def retract_requests(main: str, number: int, why: str, left: Collection[int] = ()) -> None:
    """Issue `number` の、回答を待つ検証リクエストを取り下げる。まだ済んでいない手順 `left` を頼んでいるものは残す。"""
    waiting = waiting_requests(main)
    for question in waiting[number] if number in waiting else ():
        request = question["request"]
        if not left or (verify.STEPS in request and not set(left) & set(request[verify.STEPS])):
            store.settle(places.resolve("ndf-ask", Path(main)), question["id"], store.RETRACTED, {"reason": why})


def _requests_from(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` から出した検証リクエスト（出した順）。"""
    folder = places.resolve("ndf-ask", Path(main))
    names = os.listdir(folder) if folder.is_dir() else []
    found = [q for n in names if (q := files.question_at(folder, n)) is not None]
    return sorted((q for q in found if q.get("kind") == verify.KIND and q["repo"] == main), key=lambda q: q["asked_at"])


def _bug_mark(question: Mapping[str, Any], body: str, filed: Optional[str]) -> Optional[str]:
    """本文 `body` の条件の行と、起票した不具合 `filed` をつなぐマーカー。条件か不具合が無ければ None。"""
    request = question["request"]
    return acceptance_rows.bug_mark(body, request["condition"], filed) if filed is not None and "condition" in request else None


def _short_line(question: Mapping[str, Any]) -> str:
    """中身を書かない結果の 1 行。"""
    return f"- {question['answer']['option']}: 依頼の ID {files.short_id(question['id'])}"


def _result_line(question: Mapping[str, Any], stamp: str, filed: Optional[str], mark: Optional[str]) -> str:
    """章 `RESULTS` に書く 1 行。`filed` は起票した不具合の URL、`mark` は条件の行とつなぐマーカー。"""
    answer, request = question["answer"], question["request"]
    extra = "".join(
        f" {v}"
        for v in (answer["note"], answer.get(verify.SUBSTITUTION), files.read_revision_note(question), filed and f"不具合: {filed}", mark)
        if v
    )
    return f"- {answer['option']}: {request['title']}（{stamp}）{extra}"


def _add_result(issues: Issues, number: int, body: str, line: str) -> None:
    """本文 `body` の章 `RESULTS` に結果の行を足す。同じ行があれば書かない。"""
    results = start_conditions.section_text(body, RESULTS)
    kept = [] if results is None else results.splitlines()
    if line not in kept:
        issues.put_in_body(number, RESULTS, f"{RESULTS}\n\n" + "\n".join([*kept, line]) + "\n")


def _add_results(
    question: Mapping[str, Any], issues: Issues, body: str, target: Optional[Target], stamp: str, filed: Optional[str]
) -> None:
    """対象の Issue に結果の行を足す。`body` は `issues` にある、リクエストの番号の Issue の本文。"""
    number, mark = verify.target_issue(question), _bug_mark(question, body, filed)
    if target is None:
        _add_result(issues, number, body, _result_line(question, stamp, filed, mark))
        return
    line = target.guard(_result_line(question, stamp, filed, None)) if target.contents.other else _short_line(question)
    _add_result(target.issues, target.number, target.issues.body(target.number), line)
    if mark is not None:  # 条件の行と不具合は、どちらもリクエストを出した側にある。つながないと、不具合が閉じる前に同じ確かめを出し直す
        _add_result(issues, number, body, f"{_short_line(question)} {mark}")


def change_issue(question: Mapping[str, Any], issues: Issues, target: Optional[Target] = None) -> dict[str, Any]:
    """回答で対象の Issue を変え、変えた結果（`ask.schema.json` の `applied`）を返す。`issues` はリクエストを出した側の管理先、
    `target` は、別のリポジトリの Issue を対象にしたときの、その書く口。"""
    answer, request = question["answer"], question["request"]
    number, work = verify.target_issue(question), verify.STEPS in request
    stamp = f"{answer['by'] or '回答した人の名前なし'}・{answer['at']}"
    is_whole = target is None or target.contents.own
    filed = _file_bug(question, issues, number, is_whole) if answer["option"] == verify.DIFFERENT and not work else None
    body, checked = issues.body(number), None
    if answer["option"] == verify.AS_EXPECTED:
        body, checked = _mark_expected(issues, number, body, request, f"{verify.AS_EXPECTED}: {stamp}")
    _add_results(question, issues, body, target, stamp, filed)
    closed = checked is not None and start_conditions.all_checked(checked) and not issues.is_closed(number)
    if closed:
        name = f"検証リクエスト「{request['title']}」" if is_whole else f"依頼の ID {files.short_id(question['id'])} "
        issues.close(number, f"{name}が期待どおりで、着手の条件がすべて済んだ")
    link = issues.link(number) if target is None else target.issues.link(target.number)
    return {"issue": link, "checked": checked is not None, "closed": closed, "filed": filed, "at": files.now()}


def _mark_expected(issues: Issues, number: int, body: str, request: Mapping[str, Any], result: str) -> tuple[str, Optional[str]]:
    """期待どおりの回答で、本文 `body` の条件の行にチェックを、リクエストが挙げた手順に済みを、`result` と共に付ける。
    付けた後の Issue の本文と、条件にチェックを付けた本文（条件の行が無ければ None）を返す。"""
    checked = start_conditions.check_condition(body, request["condition"], result) if "condition" in request else None
    if checked is not None and checked != body:
        issues.put_in_body(number, start_conditions.HEADING, _section_of(checked, start_conditions.HEADING))
        body = issues.body(number)
    if verify.STEPS in request:
        _finish_steps(issues, number, body, request, result)
        body = issues.body(number)
    return body, checked


def _finish_steps(issues: Issues, number: int, body: str, request: Mapping[str, Any], result: str) -> None:
    """運用の Issue の、リクエストが挙げた手順に済みと結果を付ける。今の本文に無い番号は飛ばす（本文が後で書き換わったとき）。"""
    count = len(operation.steps_of(body))
    section = operation.finished_steps(body, [n for n in request[verify.STEPS] if n <= count], result)
    if section is not None:
        issues.put_steps(number, section)


def keep_result(main: str, ident: str, applied: Mapping[str, Any]) -> None:
    """Issue を変えた結果を残す。以後のサイクルはこの回答を読まない。"""
    files.publish_record(files.question_file(places.resolve("ndf-ask", Path(main)), files.APPLIED, ident), applied)


def apply_once(
    main: str, question: Mapping[str, Any], change: Callable[[str, Mapping[str, Any]], Mapping[str, Any]]
) -> Optional[Mapping[str, Any]]:
    """回答した `question` で Issue を変える `change` を 1 回だけ行い、結果を残して返す。先に済んでいるか、ほかのプロセスが変えている間なら None。"""
    folder, ident = places.resolve("ndf-ask", Path(main)), question["id"]
    held = slot_pool.try_lock(files.question_file(folder, files.APPLYING, ident))
    if held is None:
        return None
    try:
        if files.question_file(folder, files.APPLIED, ident).exists():
            return None
        applied = change(main, question)
        keep_result(main, ident, applied)
        return applied
    finally:
        held.release()


def taken_tests(main: str, read_at: Optional[str]) -> set[str]:
    """受け入れテストの一覧から外す行の ID（#7247）: 行の ID を付けた検証リクエストが回答を待っているものと、回答で済みか不具合になったことを、
    計画がまだ本文から読んでいないもの。`read_at` は計画が一覧の材料を読んだ時刻（無ければ None）。"""
    return {q["request"][verify.TEST_ID] for q in _requests_from(main) if verify.TEST_ID in q["request"] and _takes_row(q, read_at)}


def _takes_row(question: Mapping[str, Any], read_at: Optional[str]) -> bool:
    if question["state"] == files.WAITING:
        return True
    # 「できない」の行と、着手の条件を持たないリクエスト（人の操作の後に AI が続ける）の行は残る
    if question["state"] != files.ANSWERED or question["answer"]["option"] == verify.CANNOT or "condition" not in question["request"]:
        return False
    applied = question["issue"]
    if applied is None:
        return True
    unread = read_at is None or datetime.fromisoformat(read_at) < datetime.fromisoformat(applied["at"])
    return unread and (applied["checked"] or applied["filed"] is not None)


def _file_bug(question: Mapping[str, Any], issues: Issues, number: int, is_whole: bool) -> str:
    """「期待と違う」を不具合として起票し、URL を返す。同じ題の Issue をリクエストの後に作っていれば、作らずにその URL。
    `is_whole` が偽なら、リクエストの中身を書かず、短い ID だけで指す。"""
    answer, request = question["answer"], question["request"]
    if not is_whole:
        ident = files.short_id(question["id"])
        said = f"依頼の ID {ident} の回答は「{answer['option']}」だった。リクエストを出した側で `ndf ask show {ident}` を打てば、全文を読める。\n"
        return issues.file(f"検証で期待と違った: 依頼の ID {ident}", said, question["asked_at"])
    replaced = f"- 代えた環境: {answer[verify.SUBSTITUTION]}\n" if verify.SUBSTITUTION in answer else ""
    read = files.read_revision_note(question)
    replaced += f"- 回答した人の{read}。違った手順が、下の手順と同じとは限らない\n" if read else ""
    text = (
        f"{_different_step(request, answer['step'], issues.link(number))}- 起きたこと: {answer['note']}\n{replaced}\n"
        f"{verify.request_text(question)}{_named_materials(question)}"
    )
    return issues.file(f"検証で期待と違った: {request['title']}", text, question["asked_at"])


def _named_materials(question: Mapping[str, Any]) -> str:
    """起票の本文に書く資料の章。Issue を読める人へ手元だけのファイルを出さないよう、全文は書かない。無ければ空。"""
    rows = "".join(f"- {name}\n" for name in brief.material_names(question))
    return f"\n## 資料\n\n{rows}" if rows else ""


def _different_step(request: Mapping[str, Any], number: Optional[int], link: str) -> str:
    """違った手順の説明。選ぶだけで回答した検証リクエストでは番号が無いことがある（#6701）。"""
    if number is None:
        return f"検証リクエストの結果が期待と違った。どの手順かは回答に無い。\n\n- 元の Issue: {link}\n"
    step = request["steps"][number - 1]
    head = f"検証リクエストの手順 {number} が期待と違った。\n\n- 元の Issue: {link}\n"
    return f"{head}- 開く所: {step['open']}\n- すること: {step['do']}\n- 期待: {step['expect']}\n"


def _section_of(body: str, heading: str) -> str:
    """本文の見出し `heading` の章を、見出しごと返す（`put_in_body` へ渡す形）。"""
    return f"{heading}\n\n{start_conditions.section_text(body, heading)}\n"
