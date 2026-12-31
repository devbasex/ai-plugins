"""検証リクエスト: 人にしかできない確認を、決まった書式の手順で出し、人の回答を受ける（#6389）。

書式の SSOT は Skill `development-workflow` の `references/verification-request.md`、形は `contracts/schemas/ask.schema.json` の
`verification_input`（出す形）と `verification`（残した形）にある。出す・読む・待つ・取り下げるは質問と同じ口（`store`）を使い、
ここは回答の確かめと、人が読む形への書き出しを持つ。回答で対象の Issue を変えるのは `ndf supervisor`（`queue.verifications`）で、計画が
動いていなければ、`ndf ask answer` が子プロセスで同じ後処理を呼ぶ（`reflect`。#7247）。

リクエストが受け入れテストの行の ID（`TEST_ID`）を持っていても、オーガナイザーの受け付けには置かない（`window.Window.ask`）。

回答の記録は人だけが行う。AI のランタイムの中で動くコマンド（`window_kind.ai_session`）からは受けない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.core import tracker
from ndf.domains.ask.files import FIRST_READ, VERIFICATION, request_name
from ndf.domains.ask.summary import PURPOSE, SUBJECT, is_headed

KIND, SOURCE = VERIFICATION, "ndf-ask:verification"
AS_EXPECTED, DIFFERENT, CANNOT, LATER = "期待どおり", "期待と違う", "できない", "後で"
# リクエストの、運用の Issue の手順の番号の項目（#7175）
STEPS = "operation_steps"
# リクエストの、受け入れテストの行の ID の項目（`queue.acceptance` の行の `id`。#7247）
TEST_ID = "acceptance_test_id"
# 対象の項目: 渡す形の、別のリポジトリの Issue を対象にするときの依頼元の Issue と、残す形の、その対象（`other_target`。#7579）
FOR, OTHER = "for", "other"
# 回答の、必要な環境の代わりに別の環境で確かめたことの項目（#7247）
SUBSTITUTION = "substitution"
# 回答の選択肢。人も初見の AI も読み、書く側は直せないので、NDF の中の呼び名を使わない（#7827）
OPTIONS = (
    {
        "label": AS_EXPECTED,
        "changes": "確かめが済んだことを、回答した人と日時と一緒に Issue に記録する。ほかに残る確かめが無ければ Issue を閉じる",
    },
    {"label": DIFFERENT, "changes": "違った手順の番号と起きたことを添える。不具合として新しい Issue を作り、元の Issue へつなぐ"},
    {"label": CANNOT, "changes": "理由を添える（「後で」も選べる）。理由を Issue に残し、AI が手順を直せるなら直して出し直す"},
)
# 推す回答を持たないので、「推す回答と理由」の見出しに出す文（#7795）
NO_ADVICE = "推す回答は無い。試した結果のとおりに答える"
HUMAN_ONLY = "検証リクエストの回答は人だけが記録する。AI の中で動くコマンドからは受けない（人に回答の仕方を伝えて待つ）"


def is_request(given: Any) -> bool:
    """`ndf ask open` に渡された JSON が検証リクエストか（`kind` が `verification`）。"""
    return isinstance(given, Mapping) and given.get("kind") == KIND


def stored(given: Mapping[str, Any]) -> dict[str, Any]:
    """出す検証リクエストを、残す形（`ask.schema.json` の `verification` の、ID と状態の前まで）にする。初見の確かめの結果はリクエストの外に置く。"""
    request = {k: v for k, v in given.items() if k not in ("kind", FIRST_READ)}
    read = {FIRST_READ: given[FIRST_READ]} if FIRST_READ in given else {}
    return {**read, "kind": KIND, "source": SOURCE, "question": request_name(given["title"]), "request": request, "options": list(OPTIONS)}


def split_ref(ref: str) -> tuple[str, int]:
    """`<所有者>/<リポジトリ>#<番号>` の、リポジトリと番号。リポジトリの無い `#<番号>` なら空文字と番号。"""
    repo, _, number = ref.rpartition("#")
    return repo, int(number)


def other_issue(request: Mapping[str, Any]) -> Optional[tuple[str, int]]:
    """リクエスト `request` の対象が別のリポジトリの Issue か PR なら、そのリポジトリと番号。"""
    target = request["target"]
    return split_ref(target[OTHER]["ref"]) if OTHER in target else None


def target_issue(question: Mapping[str, Any]) -> int:
    """検証リクエストを出したリポジトリの Issue か PR の番号: 対象か、別のリポジトリを対象にしたときは依頼元の Issue。"""
    return int(question["request"]["target"]["ref"].lstrip("#"))


def shown_issue(question: Mapping[str, Any]) -> str:
    """検証リクエストの対象の番号を、人が読む文に書く形。回答は、出したリポジトリの管理先のこの番号を変えるので、管理先の書き方にする（#7219）。"""
    return tracker.shown_ref(question["repo"], target_issue(question))


def later_note(note: Optional[str]) -> str:
    """「できない」に `--later` を付けた回答の、残す理由。添えた文があれば後ろに残す。"""
    return LATER if note is None else f"{LATER}: {note}"


def is_later(answer: Mapping[str, Any]) -> bool:
    """「後で」の回答か（`later_note` の形。画面から「後で」とだけ書いた回答も当たる）。"""
    note = answer["note"]
    return answer["option"] == CANNOT and note is not None and (note.strip() == LATER or note.startswith(f"{LATER}:"))


def together_problem(given: Mapping[str, Any], waiting: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """同じ運用の Issue の作業のリクエストが、もう回答を待っているか。待っていれば断る理由（続けて行う作業を別々に頼まない。#7175）。
    `waiting` は同じリポジトリから出し、回答を待っている質問。"""
    for q in waiting:
        if STEPS in given and q.get("kind") == KIND and STEPS in q["request"] and q["request"]["target"]["ref"] == given["target"]["ref"]:
            return (
                f"{shown_issue(q)} の作業のリクエスト {q['id']} が回答を待っている。人が続けて行う作業は 1 件にまとめる。"
                f"足すことがあれば `ndf ask retract {q['id']} --reason まとめ直す` で取り下げ、まとめた 1 件を出し直す"
            )
    return None


def answer_guide(ident: str, only_choices: bool = False, guardian: bool = False) -> str:
    """回答の仕方の 1 文（会話と `ndf supervisor --status` に出す）。`only_choices` は、文を書かずに選ぶだけの利用者か（#6701）、
    `guardian` は見守る人宛てか（#7510）。"""
    to = f"{ident} --guardian" if guardian else ident
    if only_choices:
        labels = "・".join(o["label"] for o in OPTIONS)
        return f"`ndf ask show {ident}` で手順を読んで操作し、`ndf ask answer {to} --option <{labels}>` のどれかで回答する。理由は次の質問で選ぶ"
    return (
        f"`ndf ask show {ident}` で手順を読んで操作し、`ndf ask answer {to} --option {AS_EXPECTED}`"
        f"・`--option {DIFFERENT} --step <手順の番号> --note <起きたこと>`・`--option {CANNOT} --note <理由>`（後でなら `--later`）"
        "のどれかで回答する"
    )


def answer_problem(question: Mapping[str, Any], option: Optional[str], note: Optional[str], step: Optional[int]) -> Optional[str]:
    """回答の誤り（選択肢に無い・添えるものが無い）。受けるなら None。"""
    labels = [o["label"] for o in question["options"]]
    if option not in labels:
        return f"--option に回答を 1 つ渡す（{'・'.join(labels)}）"
    said = note is not None and bool(note.strip())
    count = len(question["request"]["steps"])
    if option == DIFFERENT and (step is None or not said):
        return f"{DIFFERENT} には、違った手順の番号（--step）と起きたこと（--note）を添える"
    if option == DIFFERENT and step is not None and not 1 <= step <= count:
        return f"手順の番号は 1〜{count} で渡す"
    if option == CANNOT and not said:
        return f"{CANNOT} には理由（--note。後でなら --later）を添える"
    if option != DIFFERENT and step is not None:
        return f"--step は {DIFFERENT} にだけ添える"
    return None


def target_text(question: Mapping[str, Any]) -> str:
    """検証リクエストの対象の番号・題・バージョン。別のリポジトリの対象には、依頼元の Issue を添える。"""
    target = question["request"]["target"]
    own = f"{shown_issue(question)}「{target['title']}」"
    return f"{f'{_other_named(target[OTHER])}（依頼元の Issue: {own}）' if OTHER in target else own}、{target['version']}"


def _other_named(other: Mapping[str, str]) -> str:
    """別のリポジトリの対象の番号と題。"""
    return f"{other['ref']}「{other['title']}」"


def front_target(target: Mapping[str, Any]) -> dict[str, Any]:
    """今のフロントが読む対象。フロントは番号と題だけを見せるので、別のリポジトリの対象は題の先頭に書く。"""
    if OTHER not in target:
        return dict(target)
    return {**target, "title": f"{_other_named(target[OTHER])}（依頼元の Issue: {target['title']}）"}


def request_text(question: Mapping[str, Any]) -> str:
    """検証リクエストを書式どおりの Markdown にする（起票する不具合の本文と、4 項目の無いリクエストを見せるときに使う）。"""
    return f"# 検証リクエスト: {question['request']['title']}\n\n{aim_text(question)}{work_text(question)}"


def aim_text(question: Mapping[str, Any]) -> str:
    """検証リクエストの対象と、目的（依頼の 6 見出しの形では 3 つの欄）の行。"""
    request = question["request"]
    names = SUBJECT if is_headed(request) else {PURPOSE: "目的"}
    return "".join([f"- 対象: {target_text(question)}\n", *(f"- {label}: {request[name]}\n" for name, label in names.items())])


def work_text(question: Mapping[str, Any]) -> str:
    """検証リクエストのうち、対象と目的より後（お願いする理由・準備・手順・戻し方）。"""
    return f"{_ask_lines(question)}\n## 手順\n\n{_steps_text(question)}"


def procedure_text(question: Mapping[str, Any]) -> str:
    """`work_text` と同じ中身を、1 つの見出し「手順」の下にまとめたもの。"""
    return f"## 手順\n\n{_ask_lines(question)}\n{_steps_text(question)}"


def _ask_lines(question: Mapping[str, Any]) -> str:
    """お願いする理由・かかる時間・準備の行。"""
    r = question["request"]
    return f"- あなたにお願いする理由: {r['why_you']}\n- かかる時間と影響: {r['cost']}\n- 準備: {r['preparation']}\n"


def _steps_text(question: Mapping[str, Any]) -> str:
    """手順の表と戻し方。"""
    r = question["request"]
    rows = "\n".join(f"| {i} | {s['open']} | {s['do']} | {s['expect']} |" for i, s in enumerate(r["steps"], 1))
    return f"| # | 開く所 | すること | こうなれば正しい |\n| --- | --- | --- | --- |\n{rows}\n\n- 戻し方: {r['rollback']}\n"
