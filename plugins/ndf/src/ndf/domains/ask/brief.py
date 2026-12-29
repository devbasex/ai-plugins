"""依頼の 4 項目（頼んでいること・対象・背景・すぐ起きること）の見出しと順番を持つただ 1 つの場所（#7572）。

質問と検証リクエストを人へ見せるときに、足した項目を今のフロントが読む項目へ写し（`projected`）、全文の Markdown を
組む（`full_text`）。写した形は保存しない。`ndf ask` に残さない承認の行などには、見出しと中身の並び（`rows`）を付ける。4 項目の無い前の形の質問には、ID の行だけを足す。
対象と資料は開けるかを確かめていないので、必ずそう書いて見せる。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Optional
from urllib.parse import urlsplit

from ndf.domains.ask import approval_proof, files, permit, shape, verify

ASKS_FOR, TARGET, BACKGROUND, HAPPENS_NEXT, MATERIALS = "asks_for", "target", "background", "happens_next", "materials"
_APPROVAL, _CHOICE, _WORK = "承認", "選択", "作業"
# 実物を読めなかったバージョンに書く文
UNREAD = "読めなかった"
# 題を読めなかった対象の名前の後ろに書く文
NO_TITLE = "（題を読めなかった）"
_UNOPENED = "開けるかを確かめていない資料"
_STATES = {files.WAITING: "回答を待っている", files.ANSWERED: "回答済み", files.RETRACTED: "取り下げ済み"}
_FENCE = re.compile("`{3,}")

# NDF が足す語（見出しなど）を、利用者の段階に合わせる関数
Say = Callable[[str], str]


def _is_request(question: Mapping[str, Any]) -> bool:
    return question.get("kind") == verify.KIND


def _is_briefed(question: Mapping[str, Any]) -> bool:
    """4 項目か資料を持つ形か。検証リクエストの対象とすぐ起きることは、前の形も持つので数えない。"""
    if _is_request(question):
        return BACKGROUND in question["request"] or MATERIALS in question["request"]
    return any(key in question for key in (ASKS_FOR, TARGET, BACKGROUND, HAPPENS_NEXT, MATERIALS))


def _is_approval(question: Mapping[str, Any]) -> bool:
    return question.get(ASKS_FOR) == "approval"


def _material_text(material: Mapping[str, Any]) -> str:
    version = f"（バージョン {material['version']}）" if "version" in material else ""
    return f"{material['title']}{version} {material['place']}"


def _four(question: Mapping[str, Any], say: Say) -> list[tuple[str, Optional[str]]]:
    """4 項目の見出しと中身。書かれていない項目の中身は None。"""
    if _is_request(question):
        request = question["request"]
        asks, target, background, following = say(_WORK), verify.target_text(question), request.get(BACKGROUND), request["purpose"]
    else:
        asks = say(_APPROVAL if _is_approval(question) else _CHOICE) if ASKS_FOR in question else None
        target = _material_text(question[TARGET]) if TARGET in question else None
        background, following = question.get(BACKGROUND), question.get(HAPPENS_NEXT)
    return [("頼んでいること", asks), ("対象", target), ("背景", background), ("すぐ起きること", following)]


def rows(given: Mapping[str, Any], say: Say = str) -> list[dict[str, str]]:
    """4 項目のキーを持つ `given`の、見出し `name` と中身 `text` の並び。書かれていない項目は入らない。"""
    return [{"name": say(name), "text": text} for name, text in _four(given, say) if text is not None]


def led(said: str, shown: Sequence[Mapping[str, str]]) -> str:
    """文 `said` の先頭に、4 項目 `shown`（`rows` の形）を 1 行ずつ置いた文。"""
    return "\n".join([*(f"{row['name']}: {row['text']}" for row in shown), said])


def issue_named(name: str, title: str) -> str:
    """Issue の番号 `name` と題。読めなかった題（空）は、そう書く。"""
    return f"{name}『{title}』" if title else f"{name}{NO_TITLE}"


def issue_target(name: str, title: str, link: str, updated: Optional[str]) -> dict[str, str]:
    """Issue（`name` は人が読む番号）を対象にする形。バージョンは最後に変わった時刻。読めなかった題（空）と時刻（None）は、そう書く。"""
    kind = "github" if urlsplit(link).hostname == "github.com" else "url"
    return {
        "kind": kind,
        "place": link,
        "title": f"Issue {issue_named(name, title)}",
        "version": f"{updated} に更新" if updated else UNREAD,
    }


def _head_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    """先頭に見せる行。残していない質問は ID を持たないので、ID の行も無い。"""
    lines = [f"{row['name']}: {row['text']}" for row in rows(question, say)] if _is_briefed(question) else []
    if "id" in question:
        lines.append(f"{say('依頼の ID')}: {shape.short_id(question['id'])}")
    return lines


def _unopened_lines(question: Mapping[str, Any], say: Say) -> list[str]:
    """開けるかを確かめていない対象と資料の行。守りの質問の対象は止めた操作で、開く物ではないので出さない。"""
    given = question["request"] if _is_request(question) else question
    target = [question[TARGET]] if TARGET in question and not permit.holds_operation(question) else []
    materials = given[MATERIALS] if MATERIALS in given else []
    return [f"{say(_UNOPENED)}: {_material_text(m)}" for m in (*target, *materials)]


def projected(question: Mapping[str, Any], say: Say = str) -> dict[str, Any]:
    """今のフロントが読む項目へ、4 項目と資料を写した質問。学ぶ問いは頼みごとではないので、短い ID だけを足す。"""
    out = {**question, "short_id": shape.short_id(question["id"])} if "id" in question else dict(question)
    if files.is_learn(question):
        return out
    head, unopened = _head_lines(question, say), _unopened_lines(question, say)
    if not _is_request(question):
        return {**out, "findings": [*head, *question["findings"], *unopened]}
    request = question["request"]
    # 4 項目があれば、目的は「すぐ起きること」の行に入っている
    purpose = head if _is_briefed(question) else [*head, request["purpose"]]
    preparation = "\n".join([request["preparation"], *unopened])
    return {**out, "request": {**request, "purpose": "\n".join(purpose), "preparation": preparation}}


def full_text(question: Mapping[str, Any]) -> str:
    """残した質問か検証リクエスト（写す前の形）の全文の Markdown。"""
    head = "\n".join(f"- {line}" for line in _head_lines(question, str))
    if _is_request(question):
        title = f"検証リクエスト: {question['request']['title']}"
        aim = "" if _is_briefed(question) else verify.aim_text(question)
        body = [f"{aim}{verify.work_text(question)}".strip()]
    else:
        title = f"{'承認の依頼' if _is_approval(question) else '質問'}: {question['question']}"
        body = [
            _bullet_section("分かったこと", question["findings"]),
            "\n\n".join(["## 根拠", *(_evidence_text(e) for e in question["evidence"])]),
            _bullet_section("選択肢", [_option_text(o) for o in question["options"]]),
            _bullet_section("推奨", _advice(question)),
        ]
    links = [f"{link['title']}: {link['url']}" for link in (question["links"] if "links" in question else [])]
    rest = [
        _bullet_section("資料", [*_unopened_lines(question, str), *links]),
        _bullet_section("出した理由", _reason_rows(question)),
        _bullet_section("状態", _state_rows(question)),
    ]
    return "\n\n".join([f"# {title}", head, *(part for part in (*body, *rest) if part)])


def _bullet_section(name: str, lines: list[str]) -> str:
    """見出しと箇条書き。中身が無ければ空。"""
    return "\n".join([f"## {name}", "", *(f"- {line}" for line in lines)]) if lines else ""


def _evidence_text(row: Mapping[str, Any]) -> str:
    """根拠 1 つの場所と抜粋。抜粋の中の囲みで切れないよう、それより長い囲みを使う。"""
    said = " ".join(str(row[key]) for key in ("ref", "url", "command", "note") if key in row)
    clipped = "（抜粋は一部）" if row["clipped"] else ""
    fence = "`" * max([3, *(len(found) + 1 for found in _FENCE.findall(row["excerpt"]))])
    return f"- {said}{clipped}\n\n{fence}\n{row['excerpt']}\n{fence}"


def _option_text(option: Mapping[str, Any]) -> str:
    compared = "".join(f"／{name}: {value}" for name, value in option["compare"].items()) if "compare" in option else ""
    name = option["shown" if "shown" in option else "label"]
    sample = f"\n  見本: {option['sample']}" if "sample" in option else ""
    return f"{name}: {option['changes']}{compared}{sample}"


def _advice(question: Mapping[str, Any]) -> list[str]:
    more = (("推奨が変わる条件", "changes_if"), ("後から変えられるか", "reversible"))
    return [shape.recommended_text(question), *(f"{name}: {question[key]}" for name, key in more if key in question)]


def _reason_rows(question: Mapping[str, Any]) -> list[str]:
    """出した理由: 区分・決めないと止まるもの・元の行・出した会話。"""
    rows = [f"区分: {question['source']}"]
    if "blocked" in question:
        rows.append(f"決めないと止まるもの: {question['blocked']}")
    if (decided := question.get("decide")) is not None:
        rows.append(f"元の行: Issue {decided['issue']} の `{decided[approval_proof.CONDITION]}`")
    session = question["session"]
    return [
        *rows,
        f"出した会話: {'不明（会話の外の工程が出したものを含む）' if session is None else session}（{question[files.ASKED_AT]}）",
    ]


def _state_rows(question: Mapping[str, Any]) -> list[str]:
    rows, answer, retracted = [_STATES[question["state"]]], question["answer"], question[files.RETRACTED]
    if answer is not None:
        by = "" if answer["by"] is None else f"（{answer['by']}）"
        step = f" 手順 {answer['step']}" if answer.get("step") is not None else ""
        rows.append(f"回答: {files.said(answer)}{step}{by} {answer['at']}")
        if verify.SUBSTITUTION in answer:
            rows.append(f"代わりに確かめた環境: {answer[verify.SUBSTITUTION]}")
    if retracted is not None:
        rows.append(f"取り下げた理由: {retracted['reason']} {retracted['at']}")
    return rows
