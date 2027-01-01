"""人の回答が届いたことを、オーガナイザーへ 1 件につき 1 回だけ知らせる（#7633）。

計画の周ごとに、次の 5 つから事象（`events.HUMAN_ANSWERED`。`--wait` を終える）を作る。計画への反映は変えず、知らせるだけである。

| 回答の届く所 | 知らせる回答 |
| --- | --- |
| `ndf ask` の質問（決めること・検証リクエスト・棚卸し・遊んで確かめること） | 計画が出した質問と、前に窓口だった会話が出した質問。ほかの会話が出した質問は、その会話が自分で受け取る。決めた時間（`UNRECEIVED`）のあいだ受け取らなければ、今の窓口へ知らせる（#7729） |
| 終わった質問への回答（`ask-refused`） | 回答済みか取り下げ済みなので受けなかった回答 |
| 計画へのメッセージ（`--approve`・`--reject`・人の `--ask`） | 承認・却下（受けなかったものは理由も）と、計画の質問への回答の文 |
| GitHub の上（レビューの承認・マージ） | 待っていた承認かマージが済んだこと（PR が閉じられたことを含む。#7729） |
| ほかの計画が人へ聞いた質問 | この計画も待っていた `decide:` の行への、Issue に写った回答の全文（#7853） |

落とさず重ねないために、質問の回答は 2 つのマーカーを順に書く。受け取ったマーカー（`ask-received`。`by` が `ndf-supervisor`）は、会話の待ちと取り合って
先に書いた方だけが知らせる。知らせたマーカー（`ask-told`）は、事象の入った計画が残った後の周が書く。途中で落ちた周は、マーカーが
受け取っただけの回答をもう一度事象にする。
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core import issue_body, places, tracker
from ndf.domains.ask import choose, files, intake, play, setting_choice, store, verify, window
from ndf.domains.queue import elapsed, events, instructions, start_waits
from ndf.domains.queue.setting_patrol_drafts import REPAIR_SOURCE
from ndf.domains.queue.shape import (
    AGAIN,
    APPROVALS,
    RELEASE_ASK,
    WAITS,
    issue_name,
    open_asks,
    person_held,
    release_changes,
    waiting_issues,
)
from ndf.domains.queue.wish_runs import issue_numbers
from ndf.domains.relay.queue_window import FORMER
from ndf.domains.run.start_conditions import DECIDE

# 事象と `--wait` の項目が持つ、回答の中身
KEY = "reply"
# 計画に置く、まだ事象にしていないメッセージの回答（計画の項目）と、質問の ID ごとの反映できなかった理由（リポジトリの項目。周の中だけ）
PENDING, FAULTS = "replies", "reply_faults"
# この周に GitHub の上で済んだと読んだ承認かマージ（リポジトリの項目。周の中だけ。#7729）
ON_GITHUB = "github_replies"
# この周に見つけた、ほかの計画に届いて Issue に写っていた回答（リポジトリの項目。周の中だけ。#7853）
ELSEWHERE = "elsewhere_replies"
# 質問を出した会話が、届いた回答を自分で受け取るのを待つ上限
UNRECEIVED = "queue.reply-unreceived"
# 知らせ始めた時刻（リポジトリの項目）。初めての周は、それより前に反映まで済んだ回答を知らせない
SINCE = "replies_since"
ORGANIZER, WORKER, REFEREE = "オーガナイザー", "ワーカー", "レフェリー"
APPROVED, REJECTED = "承認する", "却下"


class Next(NamedTuple):
    """次に対応する役と、始まる作業か待つ理由。"""

    role: str
    follow: str


# --- 質問の回答 -----------------------------------------------------------------------------


def _ask_place(main: str) -> Path:
    return places.resolve("ndf-ask", Path(main))


def begin_cycle(state: Mapping[str, Any], main: str, entry: dict[str, Any]) -> None:
    """周の始めに、事象が計画に残った回答へ知らせたマーカーを書く。回答を反映する前に呼ぶ。"""
    entry[FAULTS], entry[ON_GITHUB] = {}, []
    folder = _ask_place(main)
    for event in events.events_of(state):
        if KEY in event and event["repo"] == main and event[KEY]["key"] is not None:
            _mark_told(folder, event[KEY]["key"])
    if entry.get(SINCE) is None:
        for question in _untold(main):
            if question["state"] == files.ANSWERED and not _unapplied(folder, question):
                _mark_told(folder, question["id"])
        entry[SINCE] = files.now()


@contextmanager
def keep_fault(entry: dict[str, Any], ident: str) -> Iterator[None]:
    """質問 `ident` の回答を反映できなかった理由を、この周の知らせのために計画へ置き、失敗はそのまま渡す。"""
    try:
        yield
    except Exception as exc:
        entry.setdefault(FAULTS, {})[ident] = f"{type(exc).__name__}: {exc}"
        raise


def _untold(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` から出し、終わって、まだ知らせたマーカーの無い質問。"""
    found = files.questions_without(_ask_place(main).parent, files.TOLD) if _ask_place(main).is_dir() else []
    return [q for q in found if q["repo"] == main and q["state"] != files.WAITING]


def _unapplied(folder: Path, question: Mapping[str, Any]) -> bool:
    """計画が Issue へ反映する回答のうち、まだ反映していないものか。"""
    reflected = DECIDE in question or question.get("kind") == verify.KIND
    return reflected and not files.question_file(folder, files.APPLIED, question["id"]).exists()


def _mark_told(folder: Path, key: str) -> None:
    """知らせたマーカーを書く。`key` は質問の ID か、受けなかった回答の `<ID>/<中身から作る短い ID>`。"""
    ident, _, mark = key.partition("/")
    path = files.numbered_file(folder, files.REFUSED_TOLD, ident, mark) if mark else files.question_file(folder, files.TOLD, ident)
    if path.parent.is_dir() and not path.exists():
        files.publish_record(path, {"at": files.now()})


def _take_reply(folder: Path, ident: str) -> bool:
    """回答をこの計画が受け取ったか。会話が先に受け取っていれば偽。"""
    return files.receive(folder, ident, files.PLAN) or files.received_by(folder, ident) == files.PLAN


def claimed(main: str, question: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """回答した質問をこの計画が受け取り、知らせの中身（`role` の前まで）を返す。会話が先に受け取っていれば None。"""
    folder = _ask_place(main)
    if not _take_reply(folder, question["id"]):
        return None
    now = store.present_question(folder, question["id"])
    return _question_row(main, now, now["answer"], now["delivered_at"], question["id"])


def _target_of(main: str, question: Mapping[str, Any]) -> tuple[Optional[int], str]:
    """質問の対象の番号（無ければ None）と、人が読む名前。"""
    number = files.target_number(question)
    return number, files.target_title(question) if number is None else tracker.shown_ref(main, number)


def _question_row(main: str, question: Mapping[str, Any], answer: Mapping[str, Any], received: str, key: str) -> dict[str, Any]:
    number, name = _target_of(main, question)
    return {
        "key": key, "id": question["id"], "question": files.asked_text(question), "issue": number, "target": name,
        "option": answer["option"], "note": answer["note"], "by": answer["by"], "answered_at": answer["at"], "received_at": received,
        "read": files.read_revision_note(question), "refused": None,
    }  # fmt: skip


def note_replies(state: dict[str, Any], main: str, entry: dict[str, Any], window: Optional[Mapping[str, Any]], resting: bool) -> None:
    """届いた回答のうち、まだ知らせていないものを事象にする。キューを並べた後に呼ぶ。`window` は窓口の記録（`last_window`）、`resting` は計画の中断中か。"""
    talk = None if window is None else window["session"]
    faults, folder = entry.pop(FAULTS), _ask_place(main)
    known = {e[KEY]["key"] for e in events.events_of(state) if KEY in e}
    for question in _untold(main):
        ident = question["id"]
        fault = faults.get(ident)
        if ident in known or (fault is None and _is_left_to_talk(question, window)):
            continue
        row = None if _is_quiet(question) else claimed(main, question)
        if row is None and fault is not None:  # 会話が先に受け取っていても、反映できなかったことは知らせる
            row = _question_row(main, question, question["answer"], question["delivered_at"], ident)
        if row is None:  # 知らせないか、会話が自分で受け取った
            _mark_told(folder, ident)
            continue
        after = Next(WORKER, "回答を Issue に反映できるまで始めない。次の周で反映をやり直す") if fault else _next_of(main, entry, question)
        add_reply(state, main, {**row, "refused": fault}, _rested(after, resting))
    _note_refused(state, main, folder, known)
    _note_messages(state, main, entry, talk, resting)
    _note_settled(state, main, entry, resting)
    _note_elsewhere(state, main, entry)


def _is_left_to_talk(question: Mapping[str, Any], window: Optional[Mapping[str, Any]]) -> bool:
    """質問を出した会話が、これから自分で回答を受け取るか。前に窓口だった会話の質問と、決めた時間のあいだ受け取られない回答（会話が
    終わっている。#7729）は、今の窓口へ知らせる。窓口の記録 `window` がまだ無ければ、知らせる先ができるまで残す。"""
    if question["session"] is None or question["delivered_at"] is not None or question["answer"] is None:
        return False
    if window is None:
        return True
    former = window[FORMER] if FORMER in window else ()
    return question["session"] not in former and elapsed.looked_lately(question["answer"], limits.seconds(UNRECEIVED))


def _is_quiet(question: Mapping[str, Any]) -> bool:
    """知らせない質問か: 取り下げたもの・オーガナイザーが回答したもの・理由を選ぶ質問（元の検証リクエストの回答に理由が入る）。"""
    return question["state"] == files.RETRACTED or question["answer"]["by"] == intake.ORGANIZER or choose.REASON_OF in question


def _note_refused(state: dict[str, Any], main: str, folder: Path, known: Collection[str]) -> None:
    for ident, mark, record in files.untold_refusals(folder) if folder.is_dir() else []:
        question, key = files.question_at(folder, ident), f"{ident}/{mark}"
        if question is None or question["repo"] != main or key in known:
            continue
        row = _question_row(main, question, record, files.now(), key)
        after = Next(ORGANIZER, "受けた回答はそのままで、新しく始まる作業は無い。中身を変えるなら、人に確かめて質問を出し直す")
        add_reply(state, main, {**row, "refused": record["why"]}, after)


def add_reply(state: dict[str, Any], main: str, row: Mapping[str, Any], after: Next) -> None:
    """知らせの事象を 1 件足す。"""
    events.add_event(state, events.HUMAN_ANSWERED, main, f"#{row['issue']}" if row["issue"] is not None else row["target"])
    put_reply(state, row, after)


def put_reply(state: dict[str, Any], row: Mapping[str, Any], after: Next) -> None:
    """最後に足した事象に、回答の中身と、人への報告に写せる文（`reason`）を付ける。"""
    full = {**row, **after._asdict()}
    state[events.EVENTS][-1].update({"reason": told_text(full), KEY: full})


def told_text(row: Mapping[str, Any]) -> str:
    """知らせの 1 件を、人への報告に写せる文にする。"""
    refused = f"反映できなかった（{row['refused']}）。" if row["refused"] else ""
    return f"{files.reply_text(row)}。{refused}次に対応する役は{row['role']}: {row['follow']}"


# --- 次に対応する役 ---------------------------------------------------------------------------


def _rested(after: Next, resting: bool) -> Next:
    return Next(after.role, f"計画を中断しているので再開を待つ。再開の後: {after.follow}") if resting and after.role != ORGANIZER else after


def _next_of(main: str, entry: Mapping[str, Any], question: Mapping[str, Any]) -> Next:
    """反映した回答の次の対応。"""
    option, number = question["answer"]["option"], _target_of(main, question)[0]
    if question["session"] is not None:
        return Next(ORGANIZER, "質問を出した会話から引き継ぎ、回答に従って続ける")
    if setting_choice.is_choice(question) or question["source"] == REPAIR_SOURCE:
        return Next(WORKER, "次の設定の調べが、回答から値を決めて Issue に載せる（PC と個人の設定は、そこで書く）")
    if question["source"] == play.SOURCE:
        return Next(WORKER, "回答に合わせて、ndf run の続き（次の工程か作り直し）を始める")
    if question.get("kind") == verify.KIND:
        return _after_verification(entry, question, option)
    if DECIDE not in question or number is None:
        return Next(WORKER, "棚卸しの続きで、回答を Issue に反映する")
    if option == issue_body.DROP:
        return Next(ORGANIZER, "Issue を閉じたので、始まる作業は無い")
    work = "作業を始める" if option == issue_body.APPROVE else "書かれた直す所を直す"
    return _start_time(entry, number, work)


def _after_verification(entry: Mapping[str, Any], question: Mapping[str, Any], option: str) -> Next:
    applied = question["issue"]
    if option == verify.DIFFERENT:
        filed = "" if applied is None or applied["filed"] is None else f"（{applied['filed']}）"
        return Next(REFEREE, f"起票した不具合{filed}を、いつ流すかを次の判断で決める")
    if option == verify.CANNOT:
        return Next(ORGANIZER, "理由を読み、確かめ方を決め直す。それまで Issue は確かめを待つ")
    if applied is not None and applied["closed"]:
        return Next(ORGANIZER, "確かめが済んで Issue を閉じたので、始まる作業は無い")
    return _start_time(entry, verify.target_issue(question), "残りを進める")


def _start_time(entry: Mapping[str, Any], number: int, work: str) -> Next:
    """Issue の作業 `work` がいつ始まるか。すぐ始まらなければ、何を待つか。"""
    if number in {*entry["running"], *entry[AGAIN]}:
        return Next(WORKER, f"流している ndf run が{work}")
    if number in person_held(entry):
        return Next(WORKER, f"人の保留が外れるのを待ってから、{work}")
    if number in entry["queue"]:
        return Next(WORKER, f"キューの {entry['queue'].index(number) + 1} 番目で、スロットが空きしだい{work}")
    if number in waiting_issues(entry):
        left = next(start_waits.wait_text(w) for w in entry[WAITS] if w["issue"] == number)
        return Next(WORKER, f"残りの着手の条件を待ってから、{work}: {left}")
    if number in entry["blocked"]:
        return Next(WORKER, f"blocked by の Issue が閉じるのを待ってから、{work}")
    return Next(REFEREE, "いつ流すかを次の判断で決める")


# --- 計画へのメッセージ ------------------------------------------------------------------------


def keep_message(state: dict[str, Any], message: Mapping[str, Any], refused: Optional[str]) -> None:
    """承認の回答（受けなければ理由 `refused`）を、次の周が事象にするまで計画に置く。"""
    target = message["target"]
    row = {
        "issue": None if target == window.RELEASE else int(target),
        "question": f"先頭 {str(message['head'])[:12]} の承認のリクエスト",
        "option": APPROVED if message["approved"] else REJECTED,
        "note": message["reason"],
        "refused": refused,
    }
    _leave_row(state, message, row)


def keep_wish(state: dict[str, Any], entry: Mapping[str, Any], message: Mapping[str, Any]) -> None:
    """人の要望が計画の質問か承認のリクエストに回答していれば、次の周が事象にするまで計画に置く。"""
    if message.get(instructions.SAID_BY) == instructions.ORGANIZER:
        return
    text, ask = str(message["text"]), entry[RELEASE_ASK]
    asked = {a["issue"]: a["question"] for a in [*open_asks(entry), *entry[APPROVALS]]}
    rows = [{"issue": n, "question": asked[n]} for n in issue_numbers(text) if n in asked]
    versions = ask["next_versions"].values() if ask is not None and "next_versions" in ask else ()
    if ask is not None and any(word in text for word in (ask["level"], *versions)):
        rows.append({"issue": None, "question": ask["question"]})
    for row in rows:
        _leave_row(state, message, {**row, "option": None, "note": text, "refused": None})


def _leave_row(state: dict[str, Any], message: Mapping[str, Any], row: Mapping[str, Any]) -> None:
    said = {"by": message.get("by"), "answered_at": message.get("at"), "session": message.get("session")}
    kept = {"key": None, "id": None, "read": None, "repo": str(message["repo"]), **said, **row}
    state[PENDING] = [*_left_messages(state), kept]


def _left_messages(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """計画に置いた、まだ事象にしていないメッセージの回答。"""
    return list(state[PENDING]) if PENDING in state else []


def _note_messages(state: dict[str, Any], main: str, entry: Mapping[str, Any], talk: Optional[str], resting: bool) -> None:
    """計画に置いたメッセージの回答を事象にする。窓口の会話 `talk` が自分で打ち、受けられた回答は、その会話が知っているので除く。"""
    pending = _left_messages(state)
    state[PENDING] = [r for r in pending if r["repo"] != main]
    for kept in (r for r in pending if r["repo"] == main):
        if kept["refused"] is None and kept["session"] is not None and kept["session"] == talk:
            continue
        name = _message_target(entry, kept["issue"])
        row = {**{k: v for k, v in kept.items() if k not in ("repo", "session")}, "target": name, "received_at": files.now()}
        # 同じ回答をもう一度送り、済んでいるので断られただけなら重ねない
        if row["refused"] is None or not _is_told(state, main, row):
            add_reply(state, main, row, _rested(_after_message(entry, row), resting))


def _message_target(entry: Mapping[str, Any], number: Optional[int]) -> str:
    """承認の対象の、人が読む名前。`number` が None なら版上げ。"""
    return window.target_name(window.RELEASE) if number is None else issue_name(entry, number)


def _is_told(state: Mapping[str, Any], main: str, row: Mapping[str, Any]) -> bool:
    """同じリクエストへの同じ回答を、もう知らせたか。"""
    same = ("issue", "question", "option", "note")
    told = [e[KEY] for e in events.events_of(state) if KEY in e and e["repo"] == main]
    return any(all(t[k] == row[k] for k in same) for t in told)


def _after_message(entry: Mapping[str, Any], row: Mapping[str, Any]) -> Next:
    if row["refused"]:
        return Next(ORGANIZER, "この回答では何も始まらない。今の承認のリクエストを読み、人にもう一度確かめる")
    if row["option"] is None:
        return Next(REFEREE, "次の判断で、回答の文を計画に反映する")
    if row["option"] == APPROVED:
        what = "版上げ" if row["issue"] is None else " ndf run "
        return Next(WORKER, f"すぐに{what}の続きを起動し、マージへ進める")
    if row["issue"] is not None:
        return Next(WORKER, "すぐに ndf run の続きを起動し、書かれた理由に沿って直す")
    if release_changes(entry):
        return Next(WORKER, "直す所を Issue にして直す。直し終わるまで版上げを待つ")
    return Next(ORGANIZER, "版上げを止めた。人が出すと回答するまで待つ")


# --- GitHub の上の承認とマージ --------------------------------------------------------------------


def keep_settled(entry: dict[str, Any], number: Optional[int], question: str, said: str) -> None:
    """GitHub の上で済んだ承認かマージ（済んだこと `said`）を、周の終わりに事象にするまで計画に置く。`number` は Issue の番号（版上げなら None）。"""
    entry.setdefault(ON_GITHUB, []).append({"issue": number, "question": question, "option": said})


def _note_settled(state: dict[str, Any], main: str, entry: dict[str, Any], resting: bool) -> None:
    """GitHub の上で済んだ承認かマージを事象にする。続きが同じ待ちへ戻って、もう一度済んだと読んだ分は重ねない。"""
    for kept in entry.pop(ON_GITHUB):
        number = kept["issue"]
        row = {
            "key": None, "id": None, "read": None, "note": None, "by": None, "answered_at": None, "refused": None, **kept,
            "target": _message_target(entry, number), "received_at": files.now(),
        }  # fmt: skip
        what = "版上げ" if number is None else " ndf run "
        if not _is_told(state, main, row):
            add_reply(state, main, row, _rested(Next(WORKER, f"すぐに{what}の続きを起動し、止まった工程から進める"), resting))


# --- ほかの計画に届いた回答 ----------------------------------------------------------------------


def keep_elsewhere(entry: dict[str, Any], number: int, condition: str, answer: Mapping[str, Any]) -> None:
    """ほかの計画に届き、Issue `number` に写っていた行 `condition` への回答を、周の終わりに事象にするまで計画に置く（#7853）。"""
    entry.setdefault(ELSEWHERE, []).append({"issue": number, "question": condition, **answer})


def _note_elsewhere(state: dict[str, Any], main: str, entry: dict[str, Any]) -> None:
    for kept in entry.pop(ELSEWHERE, []):
        row = {
            "key": None, "id": None, "read": None, "refused": None, **{k: kept[k] for k in ("issue", "question", "option", "note", "by")},
            "answered_at": kept["at"], "target": issue_name(entry, kept["issue"]), "received_at": files.now(),
        }  # fmt: skip
        after = Next(ORGANIZER, "ほかの計画が人から受け、Issue に写した回答である。人に同じことをもう一度聞かず、この回答に従って続ける")
        add_reply(state, main, row, after)
