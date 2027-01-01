"""質問のファイルを読み、受け取りを書く。待つ側（`store`）と hook が共有する（#6001）。

hook のエントリポイントは `ndf.contracts`（jsonschema を読む）を読めないので、ここは標準ライブラリと保存先の表だけを読む。
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from ndf import place_paths
from ndf.core.json_files import read_json
from ndf.safe_write import publish_new

WAITING, ANSWERED, RETRACTED, TIMEOUT = "waiting", "answered", "retracted", "timeout"
QUESTION, SETTLED, RECEIVED, APPLIED = "ask-question", "ask-settled", "ask-received", "ask-applied"
# オーガナイザーの受け付け（#6518）: 形を直して人へ出した質問・回答か取り下げを Issue に残したマーカー
FORWARDED, NOTED = "ask-forwarded", "ask-noted"
SPENT = "ask-spent"  # 守りの質問（`permit`）の許しか、設定の選択（`setting_choice`）を使ったマーカー（#6703・#7649）
# 設計の承認を 1 つのリポジトリの 1 つの設定に（`design_choice`。#7711）、複数の設定を選ぶ質問を 1 つのキーに（`setting_choice`。#7910）使ったマーカー
SPENT_SETTING = "ask-spent-setting"
APPLYING = "ask-applying-lock"  # 1 つの回答で Issue を変える間の排他（#7247）
REVISED = "ask-revised"  # 人へ出した後の直し 1 回（`revise`。#7578）
CHOSEN = "ask-chosen"  # 提案を 1 件ずつ選ぶ途中の、提案 1 件の回答（`proposal_ask`。#7895）
# 計画が回答を知らせたマーカー・終わった質問への受けなかった回答・それを知らせたマーカー（`queue.replies`。#7633）
TOLD, REFUSED, REFUSED_TOLD = "ask-told", "ask-refused", "ask-refused-told"
# 受け取ったマーカーの `by`: 計画が受け取り、窓口の会話へ知らせる
PLAN = "ndf-supervisor"
# 回答を知らされた会話がすること（#7633）
REPORT = (
    "すぐに、だれ（次に対応する役）が・いつ受け取り・何をするかを、会話で利用者へ報告する。"
    "すぐに始まらないなら、何を待っているかを書く。回答が複数なら 1 件ずつ書く"
)
REPLIED = "ask-replied"  # 学ぶ問い（`learn`）を終わらせない返事（#6736）
# 今の中身が何回目の直しの後か（0 から）・回答した人が読んだのは何回目の直しの後か（分からなければ null）
REVISION, ANSWERED_REVISION = "revision", "answered_revision"
BY_AI = "by_ai"  # 回答の項目: AI の中から記録したか（#7711）
FIRST_READ = "first_read"  # 人へ出す直前の、初見の確かめの結果（`first_read.kept_result`。#7827）
PLAIN = "plain"  # 利用者の段階に合わせて直した項目（`beginner_exit`）
# 質問を残した時刻の項目
ASKED_AT = "asked_at"
VERIFICATION = "verification"  # 検証リクエストの `kind`（#6389）
LEARN = "ndf-ask:learn"  # 学ぶ問いの区分（#6736）
SETTING = "ndf-ask:setting"  # 設定の値を選ぶ質問の区分（`setting_choice`。#7664）
HELD, SENT_ON = "held", "forwarded"  # 受け付け（`intake`）の状態: オーガナイザーが捌くのを待つ・人へ出した（#6518）
SHORT = 8  # 短い ID の長さ。人が書き写して指す（#7572）


def is_learn(question: Mapping[str, Any]) -> bool:
    """学ぶ問いか。回答が任意なので、回答待ちにも知らせにも数えない。"""
    return question.get("source") == LEARN


def in_intake(question: Mapping[str, Any]) -> bool:
    """受け付けにあり、まだ人へ出していないか。"""
    found = question.get("intake")
    return found is not None and found["state"] == HELD


def short_id(ident: str) -> str:
    """短い ID。"""
    return ident[:SHORT]


def question_file(folder: Path, row: str, ident: str) -> Path:
    return folder / place_paths.name_in_place(row).replace("<id>", ident)


def questions_folder(state_dir: Path) -> Path:
    """状態の保存先 `state_dir` の、質問を残すフォルダ。"""
    return state_dir / place_paths.rel("ndf-ask")


def publish_record(path: Path, value: Mapping[str, Any]) -> bool:
    return publish_new(path, json.dumps(value, ensure_ascii=False).encode())


def now() -> str:
    return datetime.now(UTC).isoformat()


def publish_question(folder: Path, question: Mapping[str, Any], version: int, repo: Path, session: Optional[str]) -> dict[str, Any]:
    """質問を残して返す。`version` は質問の形（`ask.schema.json`）のバージョン。"""
    ident = uuid.uuid4().hex
    row = {"version": version, "id": ident, **question, "repo": str(repo), "session": session, ASKED_AT: now()}
    path = question_file(folder, QUESTION, ident)
    path.parent.mkdir(mode=0o700)
    publish_record(path, row)
    return viewed(folder, row)


def _read(path: Path) -> dict[str, Any]:
    """ファイルの中身。まだ無ければ空。"""
    found = read_json(path)
    return {} if found is None else found


def as_sent(folder: Path, row: Mapping[str, Any]) -> dict[str, Any]:
    """人へ出したときの質問。オーガナイザーの受け付けから人へ出した質問は、形を直した項目で置き換え、受け付けの状態を
    `forwarded` にする（#6518）。"""
    if row.get("intake") is None or (forwarded := read_json(question_file(folder, FORWARDED, row["id"]))) is None:
        return dict(row)
    intake = {**row["intake"], "state": SENT_ON, "language": forwarded["language"], "forwarded_at": forwarded["at"]}
    return {**row, **forwarded["question"], **_first_read_in(forwarded), "intake": intake}


def _first_read_in(record: Mapping[str, Any]) -> dict[str, Any]:
    """出すか直した記録が持つ、初見の確かめの結果。確かめる前のバージョンが書いた記録には無い。"""
    return {k: record[k] for k in (FIRST_READ,) if k in record}


def revision_file(folder: Path, ident: str, number: int) -> Path:
    """`number` 回目（1 から）の直しのファイル。"""
    path = question_file(folder, REVISED, ident)
    return path.with_name(path.name.replace("<n>", str(number)))


def revision_records(folder: Path, ident: str) -> list[dict[str, Any]]:
    """効いている直し（古い順）。回答か取り下げより後に書かれた直しは、読まれていないので数えない（#7578）。"""
    settled = next(iter(_read(question_file(folder, SETTLED, ident)).values()), None)
    found: list[dict[str, Any]] = []
    while (record := read_json(revision_file(folder, ident, len(found) + 1))) is not None:
        if settled is not None and datetime.fromisoformat(record["at"]) > datetime.fromisoformat(settled["at"]):
            break
        found.append(record)
    return found


def request_name(title: str) -> str:
    """検証リクエストの題 `title` から作る、質問の 1 文。"""
    return f"検証リクエスト: {title}"


def with_revision(row: Mapping[str, Any], record: Mapping[str, Any]) -> dict[str, Any]:
    """質問 `row` に直し 1 回を重ねた質問。検証リクエストでは、リクエスト（`request`）の項目と、題から作る質問の文を直す。"""
    fields = record["fields"]
    if row.get("kind") == VERIFICATION:
        request = {**row["request"], **fields}
        fields = {"request": request, "question": request_name(request["title"])}
    return {**row, **fields, **_first_read_in(record), PLAIN: record[PLAIN]}


def _with_read_revision(answer: Mapping[str, Any], revision: int) -> dict[str, Any]:
    """回答した人が読んだ版を付けた回答。渡された番号をそのまま使い、渡されなければ、直していないときだけ 0 に決まる。"""
    kept = {k: v for k, v in answer.items() if k != REVISION}
    return {**kept, ANSWERED_REVISION: answer[REVISION] if REVISION in answer else (None if revision else 0)}


def times_revised(question: Mapping[str, Any]) -> int:
    """今の中身が何回目の直しの後か。残していない質問と学ぶ問いは直せないので 0。"""
    return int(question[REVISION]) if REVISION in question else 0


def read_revision_note(question: Mapping[str, Any]) -> str:
    """回答した人が読んだ版が、今の中身と同じと言えないときに添える文。同じなら空。"""
    answer, now = question["answer"], times_revised(question)
    read = 0 if answer is None or ANSWERED_REVISION not in answer else answer[ANSWERED_REVISION]
    if read is None:
        return f"読んだ版は不明（質問は {now} 回直している）"
    return f"読んだ版は古い（直し {read} 回目の後。今は {now} 回目の後）" if answer is not None and read < now else ""


def viewed(folder: Path, row: Mapping[str, Any]) -> dict[str, Any]:
    """残した質問に直しを重ね、今の状態（回答・取り下げ・受け取り）を足す。検証リクエストには、回答で対象の Issue を変えた結果（`issue`）も足す。"""
    row = as_sent(folder, row)
    settled = _read(question_file(folder, SETTLED, row["id"]))
    received = _read(question_file(folder, RECEIVED, row["id"]))
    state = next((s for s in (ANSWERED, RETRACTED) if s in settled), WAITING)
    answer = settled.get(ANSWERED)
    viewed = {**row, "state": state, "answer": answer, "retracted": settled.get(RETRACTED), "delivered_at": received.get("at")}
    if row.get("kind") == VERIFICATION:
        viewed["issue"] = read_json(question_file(folder, APPLIED, row["id"]))
    if is_learn(row):
        return {**viewed, "reply": read_json(question_file(folder, REPLIED, row["id"]))}
    records = revision_records(folder, row["id"])
    for record in records:
        viewed = with_revision(viewed, record)
    viewed[REVISION] = len(records)
    if answer is not None:
        viewed["answer"] = _with_read_revision(answer, len(records))
    return viewed


def kept_row(folder: Path, ident: str) -> dict[str, Any]:
    """出したときの質問（人へ出すときに直した項目で置き換える前）。在ると分かっている質問だけを渡す。"""
    return _read(question_file(folder, QUESTION, ident))


def question_at(folder: Path, name: str) -> Optional[dict[str, Any]]:
    """保存先の中のフォルダ `name` の質問と今の状態。質問が無ければ None。"""
    row = read_json(question_file(folder, QUESTION, name))
    return None if row is None else viewed(folder, row)


def receive(folder: Path, ident: str, by: Optional[str] = None) -> bool:
    """回答を受け取ったマーカーを書く。1 つの質問につき、先に書いた 1 回だけが真。`by` は会話でなく計画（`PLAN`）が受け取るときに渡す。"""
    return publish_record(question_file(folder, RECEIVED, ident), {"at": now(), **({} if by is None else {"by": by})})


def received_by(folder: Path, ident: str) -> Optional[str]:
    """回答を受け取ったのが計画なら `PLAN`。会話か、まだなら None。"""
    return _read(question_file(folder, RECEIVED, ident)).get("by")


def numbered_file(folder: Path, row: str, ident: str, mark: str) -> Path:
    """1 つの質問に何件も置く記録（`row`）のファイル。`mark` は記録の中身から作る短い ID。"""
    path = question_file(folder, row, ident)
    return path.with_name(path.name.replace("<n>", mark))


def keep_refused(folder: Path, ident: str, answer: Mapping[str, Any], why: str) -> None:
    """終わった質問への、受けなかった回答を理由 `why` と残す。同じ人の同じ回答は 1 件にする。"""
    kept = {k: answer[k] for k in ("option", "note", "by")}
    mark = hashlib.sha256(json.dumps(kept, ensure_ascii=False).encode()).hexdigest()[:12]
    publish_record(numbered_file(folder, REFUSED, ident, mark), {**kept, "why": why, "at": now()})


def refused_answers(folder: Path, ident: str) -> list[dict[str, Any]]:
    """質問 `ident` への、受けなかった回答。"""
    return [_read(path) for path in numbered_file(folder, REFUSED, ident, "x").parent.glob(numbered_file(folder, REFUSED, ident, "*").name)]


def untold_refusals(folder: Path) -> list[tuple[str, str, dict[str, Any]]]:
    """まだ知らせていない、受けなかった回答（質問の ID・中身から作る短い ID・記録）。古い順。"""
    head, tail = question_file(folder, REFUSED, "*").name.split("<n>")
    found = []
    for path in folder.glob(f"*/{head}*{tail}"):
        ident, mark = path.parent.name, path.name.removeprefix(head).removesuffix(tail)
        if not numbered_file(folder, REFUSED_TOLD, ident, mark).exists():
            found.append((ident, mark, _read(path)))
    return sorted(found, key=lambda row: row[2]["at"])


def said(answer: Mapping[str, Any]) -> str:
    """回答の選択肢の名前と文を 1 行にする。"""
    return " / ".join(v for v in (answer["option"], answer["note"]) if v is not None)


def said_with_read(question: Mapping[str, Any]) -> str:
    """回答の 1 行に、読んだ版が今の中身と同じと言えなければそのことを添える（#7578）。"""
    note = read_revision_note(question)
    return f"{said(question['answer'])}（{note}）" if note else said(question["answer"])


def asked_text(question: Mapping[str, Any]) -> str:
    """質問の 1 文。検証リクエストは題。"""
    return str(question["request"]["title"] if question.get("kind") == VERIFICATION else question["question"])


def target_number(question: Mapping[str, Any]) -> Optional[int]:
    """質問の対象の Issue か PR の番号。決まらなければ None。"""
    if "decide" in question:  # 決めることの質問が Issue と行の文を持つ項目（#6437）
        return int(question["decide"]["issue"])
    if question.get("kind") == VERIFICATION:
        return int(question["request"]["target"]["ref"].lstrip("#"))
    held = question.get("intake")
    return None if held is None or held["issue"] is None else int(held["issue"])


def target_title(question: Mapping[str, Any]) -> str:
    """番号の無い質問の対象の名前。"""
    target = question.get("target")
    return str(target["title"]) if isinstance(target, Mapping) else "Issue・PR の指定なし"


def reply_text(row: Mapping[str, Any]) -> str:
    """届いた回答 1 件の文: 質問・対象・回答の全文・回答した人と時刻・受け取った時刻。"""
    head = f"質問 {row['id']}" if row["id"] is not None else ""
    read = f"（{row['read']}）" if row["read"] else ""
    return (
        f"{head}「{row['question']}」（対象: {row['target']}）への回答: {said(row)}{read}。"
        f"回答した人: {row['by'] or '名前なし'}・回答した時刻: {row['answered_at'] or '不明'}・受け取った時刻: {row['received_at']}"
    )


def received_text(question: Mapping[str, Any]) -> str:
    """会話が受け取った回答 1 件の文。次に対応するのは、質問を出したその会話である。"""
    answer, number = question["answer"], target_number(question)
    target = target_title(question) if number is None else f"#{number}"
    row = {"id": question["id"], "question": asked_text(question), "target": target, "read": read_revision_note(question)}
    times = {"answered_at": answer["at"], "received_at": question["delivered_at"]}
    return f"{reply_text({**row, **answer, **times})}。次に対応する役はオーガナイザー（この会話）: 回答に従って続ける"


def names_without(folder: Path, marker: str) -> list[str]:
    """保存先の中で、`marker` のファイルをまだ持たない名前。有無だけを見て、質問の中身は読まない（#7968）。"""
    return [n for n in os.listdir(folder) if not question_file(folder, marker, n).exists()]


def questions_without(state_dir: Path, marker: str) -> list[dict[str, Any]]:
    """`marker` のファイルをまだ持たない質問（学ぶ問いを除く）を、出した順に並べる。"""
    folder = questions_folder(state_dir)
    names = names_without(folder, marker) if folder.is_dir() else []
    found = [q for n in names if (q := question_at(folder, n)) is not None]
    return sorted((q for q in found if not is_learn(q)), key=lambda q: q[ASKED_AT])


def waiting_questions(state_dir: Path, repo: Path) -> list[dict[str, Any]]:
    """メインディレクトリ `repo` のリポジトリから出し、回答を待っている質問（学ぶ問いを除く）を、出した順に並べる（#7576）。"""
    return [q for q in questions_without(state_dir, SETTLED) if q["repo"] == str(repo) and q["state"] == WAITING]


def unreceived_questions(state_dir: Path, session: str) -> list[dict[str, Any]]:
    """会話 `session` が出し、まだ回答を受け取っていない質問（取り下げたものと学ぶ問いを除く）を、出した順に並べる。"""
    return [q for q in questions_without(state_dir, RECEIVED) if q["session"] == session and q["state"] != RETRACTED]


def receive_answers(state_dir: Path, session: str) -> list[dict[str, Any]]:
    """会話 `session` がまだ受け取っていない回答を受け取り、その質問を返す。ほかが先に受け取ったものは返さない。"""
    folder = questions_folder(state_dir)
    taken = [q["id"] for q in unreceived_questions(state_dir, session) if q["state"] == ANSWERED and receive(folder, q["id"])]
    return [q for ident in taken if (q := question_at(folder, ident)) is not None]
