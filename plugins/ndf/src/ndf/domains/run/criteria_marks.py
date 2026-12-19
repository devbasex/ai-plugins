"""Issue の受け入れ条件の行のチェック（#6457）: 確かめたと回答した条件を本文の `- [x]` に写し、AI が何も変えなかった Issue を閉じてよいかを決める。

確かめた条件とテストは、コードを書く工程の回答の承認の材料の受け入れ条件（`material.answered_criteria` の `met`・`test`）から読む。
PR の本文の「確かめたこと」は、同じ回答が受け入れ条件ごとに書く。条件の文は、空白・句読点・末尾の括弧書きの違いを除いて照らす。
見るのは本文の `## 受け入れ条件` の章のチェックボックスの行だけで、ほかの章（`## 着手の条件` など）の行は変えない。

確かめた根拠（回答の `test`）は 3 種類（#6491）: テストの名前、ファイルの場所（パスと、`#セクション` か `の「セクション」` を添えたセクション）、Issue・PR の URL。
ファイルの場所は、そのファイルが既定のブランチにあると確かめたものだけを認める（`without_files`）。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Optional

from ndf.core.issue_sections import HEADING

# 受け入れ条件の章の、チェックの付いていない行（字下げなし）
_OPEN = re.compile(r"^- \[ \](?=\s)\s*(\S.*?)\s*$")
_BOX = re.compile(r"^\s*(?:[-*]\s+)?(?:\[[ xX]\]\s*)?")
# 照らすときに除く、末尾の括弧書き（「（単体テスト）」など）と、空白・記号
_TAIL = re.compile(r"\s*[（(][^（）()]*[）)]\s*$")
_NOISE = re.compile(r"[\s`*_、。，．,.・:：;；!！?？「」『』（）()]+")
# 根拠の種類（#6491）。Issue・PR の URL と、ファイルの場所（拡張子のあるパスに、セクションを `#セクション` か `の「セクション」` で添えてよい）。ほかはテストの名前
TEST, FILE, LINK = "テスト", "ファイル", "Issue・PR"
_LINK = re.compile(r"^<?https?://\S+/(?:issues|pull)/\d+\S*?>?$")
_FILE = re.compile(r"^`?(?P<path>[\w.-]+(?:/[\w.-]+)*\.\w+)`?(?:#\S.*|\s*の?\s*「[^」]+」.*)?$")


def _comparable(text: str) -> str:
    """条件の文を照らす形。行頭のチェックボックスと、末尾の括弧書き・空白・記号を除く。"""
    return _NOISE.sub("", _TAIL.sub("", _BOX.sub("", text.strip())))


def tested_criteria(rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """受け入れ条件ごとの可否 `rows`（`material.answered_criteria`）のうち、満たしたと回答して根拠（`kind`）のあるもの（照らす形 → 根拠）。"""
    return {_comparable(r["criterion"]): r["test"] for r in rows if r["met"] and r["test"]}


def kind(evidence: str) -> str:
    """根拠 `evidence` の種類（`TEST`・`FILE`・`LINK`）。"""
    text = evidence.strip()
    if _LINK.match(text):
        return LINK
    return FILE if _FILE.match(text) else TEST


def file_paths(done: Mapping[str, str]) -> dict[str, str]:
    """確かめた条件 `done` のうち、根拠がファイルの場所のもの（照らす形 → パス）。"""
    found = {key: _FILE.match(evidence.strip()) for key, evidence in done.items()}
    return {key: hit["path"] for key, hit in found.items() if hit}


def without_files(done: Mapping[str, str], missing: Collection[str]) -> dict[str, str]:
    """確かめた条件 `done` から、根拠のファイル（`file_paths`）が既定のブランチに無い `missing` ものを除いた条件。"""
    gone = {key for key, path in file_paths(done).items() if path in missing}
    return {key: evidence for key, evidence in done.items() if key not in gone}


def _open_rows(lines: Sequence[str]) -> list[tuple[int, str]]:
    """本文の行 `lines` のうち、`## 受け入れ条件` の章のチェックの付いていない行の (添字, 文)。"""
    rows, inside = [], False
    for i, line in enumerate(lines):
        if line.startswith(("# ", "## ")):
            inside = line.strip() == HEADING
            continue
        found = _OPEN.match(line) if inside else None
        if found:
            rows.append((i, found[1]))
    return rows


def open_criteria(body: str) -> list[str]:
    """本文の `## 受け入れ条件` の章の、チェックの付いていない条件の文（上から）。"""
    return [text for _, text in _open_rows(body.split("\n"))]


def checked_body(body: str, done: Mapping[str, str]) -> Optional[str]:
    """本文の受け入れ条件のうち、確かめた条件 `done`（`tested_criteria`）に当たる行の先頭を `- [x]` にした本文。変える行が無ければ None。"""
    lines = body.split("\n")
    hits = [i for i, text in _open_rows(lines) if _comparable(text) in done]
    for i in hits:
        lines[i] = lines[i].replace("- [ ]", "- [x]", 1)
    return "\n".join(lines) if hits else None


def left_criteria(body: str, done: Mapping[str, str], unmet: Sequence[str]) -> list[str]:
    """確かめた条件 `done` で満たされない条件: 本文のチェックの無い条件のうち `done` に無いものと、AI が満たせないと回答した `unmet`。"""
    return [*(text for text in open_criteria(body) if _comparable(text) not in done), *unmet]


def grounds(body: str, done: Mapping[str, str], pull: str) -> str:
    """AI が何も変えなかった Issue を閉じる根拠の章。マージ済みの PR `pull` と、チェックを付けた条件ごとの根拠とその種類（`kind`）。"""
    keys = [(text, done[_comparable(text)]) for text in open_criteria(body) if _comparable(text) in done]
    rows = "\n".join(f"- {text}: {evidence}（{kind(evidence)}）" for text, evidence in keys)
    return (
        "## ndf run が閉じた理由（受け入れ条件が実装と根拠で満たされている）\n\n"
        f"流し直した ndf run の AI は何も変えなかった。実装はマージ済みの {pull} にあり、"
        f"受け入れ条件は次の根拠（種類は {TEST}・{FILE}・{LINK}）で確かめた:\n\n{rows}"
    )
