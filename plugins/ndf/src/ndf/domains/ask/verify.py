"""検証リクエスト: 人にしかできない確認を、決まった書式の手順で出し、人の回答を受ける（#6389）。

書式の SSOT は Skill `development-workflow` の `references/verification-request.md`、形は `contracts/schemas/ask.schema.json` の
`verification_input`（出す形）と `verification`（残した形）にある。出す・読む・待つ・取り下げるは質問と同じ口（`store`）を使い、
ここは回答の確かめと、人が読む形への書き出しを持つ。回答で対象の Issue を変えるのは `ndf supervisor`（`queue.verifications`）である。

回答の記録は人だけが行う。AI のランタイムの中で動くコマンド（環境変数 `AI_MARKERS` がある）からは受けない。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.ask.files import VERIFICATION

KIND, SOURCE = VERIFICATION, "ndf-ask:verification"
AS_EXPECTED, DIFFERENT, CANNOT, LATER = "期待どおり", "期待と違う", "できない", "後で"
OPTIONS = (
    {"label": AS_EXPECTED, "changes": "着手の条件の行にチェックを付け、回答した人と日時を書く。残りの条件が無ければ Issue を閉じる"},
    {"label": DIFFERENT, "changes": "違った手順の番号と起きたことを添える。不具合として起票し、元の Issue へつなぐ"},
    {"label": CANNOT, "changes": "理由を添える（「後で」も選べる）。理由を Issue に残し、AI が手順を直せるなら直して出し直す"},
)
# AI のランタイムの中で動いていることを示す環境変数（`contracts/domains/env.json`）
AI_MARKERS = ("CLAUDECODE",)
HUMAN_ONLY = "検証リクエストの回答は人だけが記録する。AI の中で動くコマンドからは受けない（人に回答の仕方を伝えて待つ）"


def is_request(given: Any) -> bool:
    """`ndf ask open` に渡された JSON が検証リクエストか（`kind` が `verification`）。"""
    return isinstance(given, Mapping) and given.get("kind") == KIND


def stored(given: Mapping[str, Any]) -> dict[str, Any]:
    """出す検証リクエストを、残す形（`ask.schema.json` の `verification` の、ID と状態の前まで）にする。"""
    request = {k: v for k, v in given.items() if k != "kind"}
    return {"kind": KIND, "source": SOURCE, "question": f"検証リクエスト: {given['title']}", "request": request, "options": list(OPTIONS)}


def answer_guide(ident: str) -> str:
    """回答の仕方の 1 文（会話と `ndf supervisor --status` に出す）。"""
    return (
        f"`ndf ask show {ident}` で手順を読んで操作し、`ndf ask answer {ident} --option {AS_EXPECTED}`"
        f"・`--option {DIFFERENT} --step <手順の番号> --note <起きたこと>`・`--option {CANNOT} --note <理由>`（後でなら `--later`）"
        "のどれかで回答する"
    )


def ai_session(env: Mapping[str, str]) -> bool:
    """AI のランタイムの中で動いているか。"""
    return any(env.get(name) for name in AI_MARKERS)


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


def request_text(question: Mapping[str, Any]) -> str:
    """検証リクエストを書式どおりの Markdown にする（会話と、起票する不具合の本文に使う）。"""
    r = question["request"]
    target = r["target"]
    rows = "\n".join(f"| {i} | {s['open']} | {s['do']} | {s['expect']} |" for i, s in enumerate(r["steps"], 1))
    return (
        f"# 検証リクエスト: {r['title']}\n\n"
        f"- 対象: {target['ref']}「{target['title']}」、{target['version']}\n"
        f"- 目的: {r['purpose']}\n- あなたにお願いする理由: {r['why_you']}\n"
        f"- かかる時間と影響: {r['cost']}\n- 準備: {r['preparation']}\n\n"
        f"## 手順\n\n| # | 開く所 | すること | こうなれば正しい |\n| --- | --- | --- | --- |\n{rows}\n\n"
        f"- 戻し方: {r['rollback']}\n"
    )
