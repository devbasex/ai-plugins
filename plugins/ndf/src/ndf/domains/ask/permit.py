"""守りの質問（区分 `ndf-ask:guard`）: guard が止めた操作を 1 回だけ通してよいか、許す人に問う（#6703）。

質問・回答は `ndf ask` と同じ保存先に残し、回答は人だけが記録する（`ndf ask answer` が AI の中からの回答を断る）。許された質問は、
その操作を通すときに使用済みのマーカーを書き、2 回は通さない。hook から読むので、標準ライブラリだけを使う。
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import place_paths
from ndf.adapters import secret_lines
from ndf.domains.ask import files, kids

SOURCE = "ndf-ask:guard"
# 取り返しのつかない操作を表す語（操作の種類の名前と、決めることの行の文に含まれる）
IRREVERSIBLE = "取り返しのつかない"
ALLOW, REFUSE = "許す", "許さない"
HUMAN_ONLY = "守りの質問の回答は、許す人だけが記録する。AI の中で動くコマンドからは受けない（回答を待つ）"
# 質問の文に載せる操作の字数の上限。全文は根拠（evidence）に残す
_SHOWN = 200


class Operation(NamedTuple):
    """止めた操作。`kinds` は種類の名前、`text` は許す人に見せる文、`digest` は同じ操作かを比べる値。"""

    kinds: tuple[str, ...]
    text: str
    digest: str


def stopped_operation(kinds: tuple[str, ...], text: str, *identity: str) -> Operation:
    """`text` に秘密らしい値があれば伏せる。`identity` は同じ操作かを決める値（打った所・Tool・入力）。"""
    return Operation(kinds, secret_lines.redact(text), hashlib.sha256("\0".join(identity).encode()).hexdigest())


def unspent_question(folder: Path, op: Operation) -> Optional[dict[str, Any]]:
    """操作 `op` について最後に出した質問。無いか、取り下げたか、許しを使い終えていれば None。"""
    names = os.listdir(folder) if folder.is_dir() else []
    found = [
        q for n in names if (q := files.question_at(folder, n)) is not None and holds_operation(q) and q["operation"]["digest"] == op.digest
    ]
    last = max(found, key=lambda q: q[files.ASKED_AT], default=None)
    if last is None or last["state"] == files.RETRACTED or files.question_file(folder, files.SPENT, last["id"]).exists():
        return None
    return last


def is_permitted(question: Mapping[str, Any]) -> bool:
    return question["state"] == files.ANSWERED and question["answer"]["option"] == ALLOW


def holds_operation(question: Mapping[str, Any]) -> bool:
    """guard が止めた操作を持つ質問か。"""
    return "operation" in question


def is_irreversible(question: Mapping[str, Any]) -> bool:
    """守りの質問が、取り返しのつかない操作を通してよいかを問うものか。guard でなく `ndf ask open` で出した質問は操作を持たず、通す操作が無いので偽。"""
    return holds_operation(question) and any(IRREVERSIBLE in kind for kind in question["operation"]["kinds"])


def spend_permit(folder: Path, ident: str) -> bool:
    """許しを使う。1 つの質問につき、先に使った 1 回だけが真。"""
    return files.publish_record(files.question_file(folder, files.SPENT, ident), {"at": files.now()})


def open_permit_question(folder: Path, op: Operation, repo: Path, session: Optional[str], audience: Optional[str] = None) -> dict[str, Any]:
    """許す人への質問を残して返す。`audience` は子どものセッションの宛て先（`kids.audience_of`）。"""
    kinds = "・".join(op.kinds)
    shown = " ".join(op.text.split())
    shown = shown if len(shown) <= _SHOWN else f"{shown[:_SHOWN]}…"
    note = "外へ出した物や消した物は、元に戻せないことがある。中身を確かめて、よいと分かったときだけ許す"
    shown_as = dict(kind="output", ref="guard beginner-outbound", command=op.text, excerpt=op.text, clipped=False)
    question = dict(
        source=SOURCE,
        question=f"許す人への質問: 次の操作（{kinds}）を 1 回だけ通してよいか: {shown}",
        premise="AI が外へ出る操作をしようとしたので、利用者の段階の守りが止めた。守りは、元に戻せないことが許しなしに起きるのを防ぐ",
        problem="この操作だけが止まっている。ほかの作業は続けられる",
        to_decide="止めた操作を 1 回だけ通してよいか。許すと、AI がこの操作を 1 回だけ行える",
        findings=[f"利用者の段階の守りが、外へ出る操作（{kinds}）を既定で止めた", "許しは、同じ操作の 1 回にだけ効く"],
        evidence=[dict(shown_as, redacted=secret_lines.MASK in op.text)],
        options=[
            {"label": ALLOW, "changes": "この操作を 1 回だけ通す。同じ操作でも、次はまた問う"},
            {"label": REFUSE, "changes": "この操作をしない。AI は別の進め方を選ぶ"},
        ],
        recommendation={"option": REFUSE, "reason": note},
        asks_for="approval",
        target=dict(kind="inline", place=shown, title=f"止めた操作（{kinds}）"),
        happens_next="許すと、AI がこの操作を 1 回だけ行える",
        operation={"kinds": list(op.kinds), "digest": op.digest},
    )
    if audience is not None:
        question[kids.AUDIENCE] = audience
    schema = json.loads((place_paths.CONTRACTS_DIR / "schemas" / "ask.schema.json").read_text(encoding="utf-8"))
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return files.publish_question(folder, question, schema["$defs"]["question"]["properties"]["version"]["const"], repo, session)
