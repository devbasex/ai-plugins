"""人へ出した質問を、同じ ID のまま直す（#7578）。直せる範囲と出すときと同じ検査を確かめ、直しを追記し、直した経緯を文にする。

どこまで直せるかは質問の種類で決まる（`unrevisable` と `_revisable`。始めに当たった行を使う）。人が読んでいる間にも直しは入るので、
承認の対象と承認で起きることは、直す前に読んだ人の回答が別の中身への承認にならないよう変えさせない。

| 質問 | 直せる | 足すだけ |
| --- | --- | --- |
| 取り返しのつかない操作の許し・守りの質問・学ぶ問い・設定の選択・提案を選ぶ質問 | なし | なし |
| 検証リクエスト | 題・何を決めるかの 1 文・背景・理由・かかる時間・準備・手順の文・戻し方 | 資料 |
| Issue の承認（`issue_ask.SOURCE`。6 見出しの形だけ） | 推奨が変わる条件 | 分かったこと・根拠・資料 |
| ほかの承認の依頼と、NDF が組んだ質問 | 質問の文・何を決めるかの 1 文・背景・決めないと止まるもの・推奨が変わる条件 | 分かったこと・根拠・資料 |
| ほか | 対象・選択肢の名前と数のほか | — |

依頼の 6 見出しの形（`is_headed`）では、「背景」「決めないと止まるもの」の代わりに `premise` と `problem` を直せる。「決めたいこと」は「ほか」の質問だけで
直せる。前の形へは、「ほか」の質問だけが 3 つの欄をまとめて足せる（#7795）。題を直せるので、質問の対象を題から読まない（#7824）。

直しは `revised-<n>.json` に 1 回ずつ残し、上書きしない。重ねるのは `files.viewed` である。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.domains.ask import (
    approval_proof,
    beginner_exit,
    choose,
    evidence,
    files,
    intake,
    issue_ask,
    kids,
    materials,
    prepare,
    proposal_ask,
    setting_choice,
    shape,
    verify,
    window,
    wording,
)
from ndf.domains.ask.summary import (
    ASKS_FOR,
    BACKGROUND,
    BLOCKED,
    HEADLINE,
    MATERIALS,
    PREMISE,
    PROBLEM,
    REPLACED_BY,
    SUBJECT,
    TARGET,
    is_headed,
)

FIXED = "unchangeable"  # 誤りの種類: 直せない項目か、足すだけの項目の消し替え
_REASON = "--reason"
_ASK_AGAIN = "`ndf ask retract` で取り下げ、新しい質問を出し直す"
# 経緯に書かない、資料と根拠の長い中身（今の中身は全文の「資料」と「根拠」で読める）
_LONG = ("body", "excerpt", "clipped", evidence.REDACTED, "opened", "url")


class _Scope(NamedTuple):
    """直せる項目と、足すだけの項目。"""

    edits: frozenset[str]
    adds: frozenset[str]


_REQUEST = _Scope(
    frozenset(("title", HEADLINE, BACKGROUND, "why_you", "cost", "preparation", "steps", "rollback")), frozenset((MATERIALS,))
)
_FACTS = frozenset(("findings", "evidence", MATERIALS))
_ISSUE_APPROVAL = _Scope(frozenset(("changes_if",)), _FACTS)
_APPROVAL = _Scope(frozenset(("question", HEADLINE, BACKGROUND, BLOCKED, "changes_if")), _FACTS)
# どの質問でも直せない項目（選択肢の名前と数は `_changed_frame` が見る）
_NEVER = frozenset((ASKS_FOR, TARGET))


class Why(NamedTuple):
    """直す理由と、直した文の言語。"""

    reason: str
    language: str


class Checked(NamedTuple):
    """残す形の、変わる項目の新しい値・直す所・止めずに知らせる所。直す所があれば残さない。"""

    fields: dict[str, Any]
    problems: list[dict[str, str]]
    notices: list[dict[str, str]]


def unrevisable(question: Mapping[str, Any]) -> Optional[str]:
    """中身を見ずに断る理由。直してよい質問なら None。"""
    if question["state"] != files.WAITING:
        return "回答を待っている質問ではない"
    if question["source"] == issue_ask.SOURCE:
        # 承認の証拠では取り返しのつかない操作と同じに扱うが、6 見出しの形なら、承認する中身のほかの説明を直せる
        if not is_headed(question):
            return f"3 つの欄（{'・'.join(SUBJECT)}）の無い Issue の承認の質問は直せない。{_ASK_AGAIN}"
    elif approval_proof.asks_irreversible(question):
        return f"取り返しのつかない操作の許しを求める質問は、資料を足すだけでも直せない。{_ASK_AGAIN}"
    if files.is_learn(question):
        return f"学ぶ問いは直せない。{_ASK_AGAIN}"
    if setting_choice.is_choice(question):
        return f"設定の値を選ぶ質問は、読んだ人が選んだ値を変えないよう、直せない。{_ASK_AGAIN}"
    if proposal_ask.is_proposal(question):
        return f"提案を選ぶ質問は、読んだ人が選んだものを変えないよう、直せない。{_ASK_AGAIN}"
    if files.in_intake(question):
        return "オーガナイザーの受け付けにある質問は、`ndf ask forward` で形を直して人へ出す"
    return None


def _is_built_by_ndf(question: Mapping[str, Any]) -> bool:
    """`ndf supervisor` か `ndf run` が組んだ質問か。会話の外から出した質問は、誰が組んだか分からないので同じに扱う。"""
    return question["session"] is None or any(key in question for key in ("intake", "decide", choose.REASON_OF))


def _revisable(question: Mapping[str, Any]) -> _Scope:
    """直せる範囲。依頼の 6 見出しの形では、見せない前の形の欄の代わりに、`premise` と `problem` を直せる。"""
    scope = _scope_by_kind(question)
    if not is_headed(_revised_part(question)):
        return scope
    return scope._replace(edits=scope.edits - REPLACED_BY.keys() | {PREMISE, PROBLEM})


def _scope_by_kind(question: Mapping[str, Any]) -> _Scope:
    if question.get("kind") == verify.KIND:
        return _REQUEST
    if question["source"] == issue_ask.SOURCE:
        return _ISSUE_APPROVAL
    is_choice = question.get(ASKS_FOR) == "choice" and not approval_proof.is_human_only(question)
    if not is_choice or _is_built_by_ndf(question):
        return _APPROVAL
    return _Scope(frozenset((*intake.reshaped_fields(), BACKGROUND, BLOCKED)) - _NEVER, frozenset())


def checked(question: Mapping[str, Any], given: Any, why: Why, cwd: Path) -> Checked:
    """変える項目だけの JSON `given` を、直せる範囲と、出すときと同じ検査で確かめる。誤りはまとめて返す。"""
    if not isinstance(given, Mapping):
        return Checked({}, [_misgiven("(最上位)", "変える項目だけを持つ JSON のオブジェクトを渡す")], [])
    scope, now = _revisable(question), _revised_part(question)
    allowed = scope.edits | scope.adds
    refused = _unchangeable(given, allowed)
    fields = {name: value for name, value in given.items() if name in allowed}
    merged = {**_as_input(now), **fields}
    misshapen = _misshapen(merged, fields)
    if misshapen:
        # 形の崩れた項目は、今あるものとも実物とも比べられない
        stops, notices = _wording_rows(merged, fields, frozenset(), why, cwd)
        return Checked(_changed(now, fields), [*refused, *misshapen, *stops], notices)
    whole, as_is, lost = _with_kept_rows(now, fields, scope.adds)
    stops, notices = _wording_rows({**merged, **whole}, whole, as_is, why, cwd)
    ready, unopened = _prepared(now, whole, cwd, as_is)
    changed = _changed(now, ready)
    problems = [*refused, *_changed_frame(now, fields), *lost, *unopened, *stops]
    if not problems and not changed:
        problems = [_misgiven("(最上位)", "変わる項目が無い。変える項目の新しい値を渡す")]
    return Checked(changed, problems, notices)


def _unchangeable(given: Mapping[str, Any], allowed: frozenset[str]) -> list[dict[str, str]]:
    """この質問では直せない項目を渡している所。"""
    reason = f"この質問では直せない（直せる項目: {'・'.join(sorted(allowed))}）"
    return [_fixed(name, _in_one_line(value), reason) for name, value in given.items() if name not in allowed]


def _misshapen(merged: Mapping[str, Any], fields: Mapping[str, Any]) -> list[dict[str, str]]:
    """直しを重ねた中身 `merged` の形の誤りのうち、この直しの項目 `fields` のもの。"""
    form = shape.REQUEST if verify.is_request(merged) else shape.INPUT
    # 3 つの欄の無い前の形の質問は、出したときの形で見る。3 つの欄は一部だけでは出せないので、書かなかった欄も誤りにする
    adds_subject = any(name in fields for name in SUBJECT)
    is_old = not adds_subject and not is_headed(merged)
    mine = {*fields, *(SUBJECT if adds_subject else ())}
    return [row for row in shape.problems(merged, form, is_old) if _item_of(row) in mine]


def _wording_rows(
    merged: Mapping[str, Any], fields: Mapping[str, Any], as_is: frozenset[str], why: Why, cwd: Path
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """この直しで書いた文と理由の、言い方の直す所と、止めずに知らせる所。"""
    said = wording.check({**merged, _REASON: why.reason}, why.language, cwd)
    stops, notices = ([row for row in rows if _is_written(row, fields, as_is)] for rows in said)
    return stops, notices


def _changed(now: Mapping[str, Any], fields: Mapping[str, Any]) -> dict[str, Any]:
    """今の値と違う項目だけ。"""
    return {name: value for name, value in fields.items() if name not in now or value != now[name]}


def _revised_part(question: Mapping[str, Any]) -> dict[str, Any]:
    """直す項目を持つ所: 質問か、検証リクエストのリクエスト（渡す形と同じく `kind` を持つ）。"""
    if question.get("kind") == verify.KIND:
        return {"kind": verify.KIND, **question["request"]}
    return beginner_exit.original_question(question)


def _as_input(now: Mapping[str, Any]) -> dict[str, Any]:
    """今の中身を渡す形に戻す。根拠は渡す形で省けるので入れない。"""
    if verify.is_request(now):
        return {**now, **intake.completed({k: now[k] for k in (MATERIALS,) if k in now}, {})}
    kept = {**intake.with_kept(now, {"source": now["source"]}), **intake.completed(now, {})}
    return {name: value for name, value in kept.items() if name != "evidence"}


def _changed_frame(now: Mapping[str, Any], fields: Mapping[str, Any]) -> list[dict[str, str]]:
    """選択肢の名前か数、手順の数を変えている所。"""
    bad = []
    if "options" in fields:
        labels, given = ([o["label"] for o in rows["options"]] for rows in (now, fields))
        if sorted(labels) != sorted(given):
            bad.append(_fixed("options", "・".join(given), f"選択肢の名前と数は変えられない（{'・'.join(labels)}）"))
    if "steps" in fields and len(fields["steps"]) != len(now["steps"]):
        bad.append(_fixed("steps", f"{len(fields['steps'])} 件", f"手順の数は変えられない（{len(now['steps'])} 件）"))
    return bad


def _with_kept_rows(
    now: Mapping[str, Any], fields: Mapping[str, Any], adds: frozenset[str]
) -> tuple[dict[str, Any], frozenset[str], list[dict[str, str]]]:
    """足すだけの項目を、今あるものを残した形のまま前に置いた並びにする。ほかに、今あるものの場所と、消すか替えている所を返す。"""
    out, as_is, lost = dict(fields), [], []
    for name in sorted(adds & fields.keys()):
        kept, added = list(now[name]) if name in now else [], list(fields[name])
        for i, row in enumerate(kept):
            as_is.append(f"{name}/{i}")
            at = next((at for at, given in enumerate(added) if _is_same(row, given)), None)
            if at is None:
                lost.append(
                    _fixed(
                        f"{name}/{i}",
                        _in_one_line(row),
                        "今あるものを消すか替えている。足すことだけができる",
                        "この 1 件をそのまま並びに残し、後ろに足す",
                    )
                )
            else:
                del added[at]
        out[name] = [*kept, *added]
    return out, frozenset(as_is), lost


def _is_same(kept: Any, given: Any) -> bool:
    """渡した 1 件が、残した 1 件を指すか。確かめた結果とバージョンは、省いてもよい。"""
    if not isinstance(kept, Mapping):
        return bool(kept == given)
    return all(name in kept and kept[name] == value for name, value in given.items())


def _prepared(
    now: Mapping[str, Any], fields: Mapping[str, Any], cwd: Path, as_is: frozenset[str]
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """資料と根拠を実物で確かめ、残す形にした項目と、直す所。"""
    kind = {"kind": now["kind"]} if verify.is_request(now) else {}
    found = prepare.prepared({**kind, **fields}, cwd, now, as_is)
    # 触っていない文が挙げたものは、NDF が組んだ質問では確かめずに出しているので、この直しの誤りにしない
    bad = [row for row in found.problems if row["kind"] != prepare.UNLISTED or _item_of(row) in fields]
    return {name: found.question[name] for name in fields}, bad


def _is_written(row: Mapping[str, str], fields: Mapping[str, Any], as_is: frozenset[str]) -> bool:
    """この直しで書いた文か。今の質問から残した文は、出したときに見ているので除く。"""
    if "/".join(row["name"].split("/")[:2]) in as_is:
        return False
    return _item_of(row) in fields or _item_of(row) in (_REASON, "--language")


def _item_of(row: Mapping[str, str]) -> str:
    """誤りの場所の、一番上の項目の名前。"""
    return row["name"].split("/")[0]


def _misgiven(name: str, reason: str) -> dict[str, str]:
    return {"kind": shape.INVALID, "name": name, "reason": reason}


def _fixed(name: str, found: str, reason: str, rewrite: str = _ASK_AGAIN) -> dict[str, str]:
    return {"kind": FIXED, "name": name, "found": found, "reason": reason, "rewrite": rewrite}


def with_fields(question: Mapping[str, Any], fields: Mapping[str, Any]) -> dict[str, Any]:
    """残す前の直し `fields` を重ねた質問。初見の確かめが、直した後の全体を読むのに使う。"""
    return files.with_revision(question, {"fields": fields, files.PLAIN: None})


def append(
    folder: Path,
    question: Mapping[str, Any],
    fields: Mapping[str, Any],
    why: Why,
    first_read: Mapping[str, Any],
    env: Mapping[str, str],
) -> bool:
    """直しを、初見の確かめの結果 `first_read` と一緒に 1 回追記する。ほかの直しが先に同じ番号を書いていれば、何も書かずに偽。"""
    record = dict(
        by=window.asking_session(env),
        reason=materials.redacted(why.reason),
        language=why.language,
        fields=dict(fields),
        **{files.FIRST_READ: dict(first_read), files.PLAIN: None},
    )
    if not kids.is_for_guardian(question):
        revised = beginner_exit.original_question(files.with_revision(question, record))
        record[files.PLAIN] = beginner_exit.fixed_question(revised, "revise", Path.cwd(), env).get(files.PLAIN)
    number = question[files.REVISION] + 1
    return files.publish_record(files.revision_file(folder, question["id"], number), {"at": files.now(), **record})


def history(folder: Path, ident: str) -> list[str]:
    """直した経緯: 1 回ごとに、時刻・直した会話・理由と、直した項目の前と後の値（古い順）。前の値は、1 つ前まで重ねた質問から求める。"""
    row, out = files.as_sent(folder, files.kept_row(folder, ident)), []
    for number, record in enumerate(files.revision_records(folder, ident), 1):
        before = _revised_part(row)
        by = "" if record["by"] is None else f"、会話 {record['by']}"
        lines = [f"{number} 回目（{record['at']}{by}）: {record['reason']}"]
        for name, value in record["fields"].items():
            lines += [
                f"  - {name}（前）: {_in_one_line(before[name]) if name in before else '無し'}",
                f"  - {name}（後）: {_in_one_line(value)}",
            ]
        out.append("\n".join(lines))
        row = files.with_revision(row, record)
    return out


def with_revisions(folder: Path, question: Mapping[str, Any]) -> dict[str, Any]:
    """直した質問に、直した経緯（1 回ごとの時刻・理由・直した項目の名前。古い順）を足す。直していなければそのまま返す（#7907）。"""
    if not files.times_revised(question):
        return dict(question)
    records = files.revision_records(folder, question["id"])
    return {**question, "revisions": [{"at": r["at"], "reason": r["reason"], "fields": list(r["fields"])} for r in records]}


def _in_one_line(value: Any) -> str:
    """項目の値を 1 行にする。"""
    return " ".join(value.split()) if isinstance(value, str) else json.dumps(_without_long(value), ensure_ascii=False)


def _without_long(value: Any) -> Any:
    """資料と根拠の長い中身を除いた値。"""
    if isinstance(value, Mapping):
        return {k: _without_long(v) for k, v in value.items() if k not in _LONG}
    return [_without_long(v) for v in value] if isinstance(value, list) else value
