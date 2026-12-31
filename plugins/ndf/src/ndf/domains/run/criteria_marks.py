"""Issue の受け入れ条件の行のチェック（#6457）: 確かめたと回答した条件を本文の `- [x]` に写し、AI が何も変えなかった Issue を閉じてよいかを決める。

確かめた条件とテストは、コードを書く工程の回答の承認の材料の受け入れ条件（`material.answered_criteria` の `met`・`test`）から読む。
PR の本文の「確かめたこと」は、同じ回答が受け入れ条件ごとに書く。条件の文は、空白・句読点・末尾の括弧書きの違いを除いて照らす。
見るのは本文の `## 受け入れ条件` の章のチェックボックスの行だけで、ほかの章（`## 着手の条件` など）の行は変えない。

確かめた根拠（回答の `test`）は 3 種類（#6491）: テストの名前、ファイルの場所（パスと、`#セクション` か `の「セクション」` を添えたセクション）、Issue・PR の URL。
ファイルの場所は、そのファイルが既定のブランチにあると確かめたものだけを認める（`without_files`）。

`decide:` の行（設計の承認・方針の選択）は、人かレフェリーの承認で満たす（#6524）。承認の回答を Issue に書くときは、着手の条件の行と一緒に
受け入れ条件の同じ判断の行にも、回答者と時刻を添えてチェックを付ける（`decided_body`）。チェックの無い行も、同じ判断の決まった記録があれば
満たされたとする（`approved_decisions`）。決まった記録と読むのは、`## 着手の条件`・`## 受け入れ条件` のチェックの付いた行と、本文の `## 進行` か
`## ndf supervisor の追記` の、`ndf ask` の承認の回答を写した形（`- 承認する: decide: <判断>（<回答者>・<時刻>）`）の行だけである（#6597）。
人が手で書くときもこの形だけを読み、文に「承認」の語が何回出るかでは決めない。「承認の後に行う」のような、これからの承認を書いた文を
承認済みと読まないためである。どちらの形にも当たらない行は、承認されていない側へ倒す。
設計の承認は、文の書き方（`設計の承認: <PR>`・`設計の承認（オーナー）`）が違っても 1 つの Issue に 1 つの判断として照らす。
設計の承認への「変更要求」の回答は、チェックが付いていても決まった記録と読まない。設計を直した PR の承認を、もう一度問うためである（#7192）。
同じ設計への承認と「変更要求」が両方残っていれば、新しい方を採る。前後が決まらなければ「変更要求」を採り、実装を始めない（#7602）。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.core import issue_body
from ndf.core.issue_sections import HEADING
from ndf.domains.run import criteria_edits, design_gate, requirement_gate, start_conditions

# 行頭のチェックの有無
CHECK_BOX = re.compile(r"^(\s*(?:[-*]|\d+\.)\s+)\[[ xX]\]\s+")
# 受け入れ条件の章の、チェックの付いていない行（字下げなし）
_OPEN = re.compile(r"^- \[ \](?=\s)\s*(\S.*?)\s*$")
# 受け入れ条件の章の、チェックの付いた行（字下げなし）
_CHECKED = re.compile(r"^- \[[xX]\](?=\s)\s*(\S.*?)\s*$")
_BOX = re.compile(r"^\s*(?:[-*]\s+)?(?:\[[ xX]\]\s*)?")
# 照らすときに除く、末尾の括弧書き（「（単体テスト）」など）と、空白・記号
_TAIL = re.compile(r"\s*[（(][^（）()]*[）)]\s*$")
_NOISE = re.compile(r"[\s`*_、。，．,.・:：;；!！?？「」『』（）()]+")
# 根拠の種類（#6491）。Issue・PR の URL と、ファイルの場所（拡張子のあるパスに、セクションを `#セクション` か `の「セクション」` で添えてよい）。ほかはテストの名前
TEST, FILE, LINK = "テスト", "ファイル", "Issue・PR"
# `decide:` の行を満たした根拠の種類（#6524）。根拠の文はこの語で始める
RECORD = "承認の記録"
# `decide:` の行を承認で満たした記録を書く章の見出しの頭（`ndf supervisor` の判断の追記）
NOTES_HEADING = "## ndf supervisor の追記"
# `ndf ask` の回答のうち、承認を表す選択肢
APPROVE = issue_body.APPROVE
_DECIDE = f"{start_conditions.DECIDE}:"
# `ndf ask` の承認の回答を本文へ写した行（#6597）: `- 承認する: decide: <判断>（<回答者>・<時刻>）`。後ろに回答の補足が続いてよい
_ANSWERED = re.compile(rf"^[-*]\s+{APPROVE}:\s*(?P<judgement>{_DECIDE}.*?)（[^（）・]+・\d{{4}}-\d{{2}}-\d{{2}}[^（）]*）(?:\s.*)?$")
# 「変更要求」の回答でチェックの付いた行に、回答者と時刻の前に付く文（`queue.decisions.apply_answer` が書く。#7192）
CHANGED = f"（{issue_body.CHANGE}: "
# 1 つの Issue に 1 つの判断として照らし、「変更要求」の後にもう一度問う承認
_GATES = (design_gate.NAME, requirement_gate.NAME)
# `## 着手の条件`・`## 受け入れ条件` のチェックの付いた行
_TICKED = re.compile(r"^\s*[-*]\s+\[[xX]\]\s")
_LINK = re.compile(r"^<?https?://\S+/(?:issues|pull)/\d+\S*?>?$")
_FILE = re.compile(r"^`?(?P<path>[\w.-]+(?:/[\w.-]+)*\.\w+)`?(?:#\S.*|\s*の?\s*「[^」]+」.*)?$")


def _comparable(text: str) -> str:
    """条件の文を照らす形。行頭のチェックボックスと、末尾の括弧書き・空白・記号を除く。"""
    return _NOISE.sub("", _TAIL.sub("", _BOX.sub("", text.strip())))


def keyed(texts: Iterable[str]) -> dict[str, str]:
    """条件の文 `texts` の、照らす形 → 文。`checked_body` と同じ照らし方で、同じ条件かを見分ける。"""
    return {_comparable(text): text for text in texts}


def tested_criteria(rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """受け入れ条件ごとの可否 `rows`（`material.answered_criteria`）のうち、満たしたと回答して根拠（`kind`）のあるもの（照らす形 → 根拠）。"""
    return {_comparable(r["criterion"]): r["test"] for r in rows if r["met"] and r["test"]}


def kind(evidence: str) -> str:
    """根拠 `evidence` の種類（`TEST`・`FILE`・`LINK`）。"""
    text = evidence.strip()
    if text.startswith(RECORD):
        return RECORD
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


def _open_rows(lines: Sequence[str], row: re.Pattern[str] = _OPEN) -> list[tuple[int, str]]:
    """本文の行 `lines` のうち、`## 受け入れ条件` の章の `row` に当たる行（既定はチェックの付いていない行）の (添字, 文)。"""
    rows, inside = [], False
    for i, line in enumerate(lines):
        if line.startswith(("# ", "## ")):
            inside = line.strip() == HEADING
            continue
        found = row.match(line) if inside else None
        if found:
            rows.append((i, found[1]))
    return rows


def open_criteria(body: str) -> list[str]:
    """本文の `## 受け入れ条件` の章の、チェックの付いていない条件の文（上から）。"""
    return [text for _, text in _open_rows(body.split("\n"))]


def unchecked_criteria(body: str) -> list[str]:
    """`open_criteria` のうち、同じ文の行にどこでもチェックが付いていない条件。Redmine では人の文の行を書き換えられず、
    チェックの付いた行は NDF のまとまりの同じ章に足すためである（#7174）。"""
    lines = body.split("\n")
    checked = {_comparable(text) for _, text in _open_rows(lines, _CHECKED)}
    return [text for _, text in _open_rows(lines) if _comparable(text) not in checked]


def plain_criteria(body: str) -> list[str]:
    """`open_criteria` のうち、人の判断（`decide:`）を待つ行を除いたもの。"""
    return [text for text in open_criteria(body) if _judgement(text) is None]


def has_criteria(body: str) -> bool:
    """本文の `## 受け入れ条件` の章に、人の判断（`decide:`）でない条件の行があるか（チェックの有無によらない）。"""
    lines = body.split("\n")
    return any(_judgement(text) is None for row in (_OPEN, _CHECKED) for _, text in _open_rows(lines, row))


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


def _judgement(text: str) -> Optional[str]:
    """`decide:` で始まる文 `text` が指す判断の照らす形。設計の承認と要求の承認は書き方によらず 1 つずつ。当たらなければ None（#6524）。
    設計の承認かは、承認の質問を作る側と同じ `design_gate.asks` で見分ける（#6670）。"""
    text = _BOX.sub("", text.strip())
    if not text.startswith(_DECIDE):
        return None
    if requirement_gate.is_requirement(text):
        return requirement_gate.NAME
    rest = text[len(_DECIDE) :].strip()
    return design_gate.NAME if design_gate.asks(start_conditions.DECIDE, rest) else _comparable(rest)


def mentions_design(text: str) -> bool:
    """条件の行の文 `text` が、設計の PR へのリンクの有無によらず設計の承認か。"""
    return _judgement(text) == design_gate.NAME


def _same_judgement(want: str, text: str) -> bool:
    """判断の照らす形 `want` と、文 `text` が同じ判断を指すか。チェックの付いた行は後ろに回答者・時刻が続いてよい。"""
    got = _judgement(text)
    if got is None or not want:
        return False
    return got == want if want in _GATES else got.startswith(want)


def decided_body(body: str, condition: str, note: str) -> Optional[str]:
    """本文の受け入れ条件のうち、`decide:` の行 `condition` と同じ判断のチェックの無い行を `- [x]` にし、末尾に `note`（回答者と時刻）を
    足した本文。変える行が無ければ None（#6524）。"""
    want = _judgement(condition)
    if want is None:
        return None
    lines = body.split("\n")
    hits = [(i, text) for i, text in _open_rows(lines) if _judgement(text) is not None and _same_judgement(want, text)]
    for i, text in hits:
        lines[i] = f"- [x] {text}（{note}）"
    return "\n".join(lines) if hits else None


def _decision_records(lines: Sequence[str], headings: Sequence[str]) -> list[tuple[str, str]]:
    """決まった判断の記録の (判断の文, 記録の行)。`## 着手の条件`・`## 受け入れ条件` のチェックの付いた行と、見出しの頭が `headings` の章の
    `ndf ask` の承認の回答を写した行（`_ANSWERED`）だけを読む。ほかの行は「承認」の語を含んでも記録と読まない（#6597）。"""
    found, section = [], ""
    for line in lines:
        if line.startswith(("# ", "## ")):
            section = line.strip()
            continue
        answered = _ANSWERED.match(line.strip()) if section.startswith(tuple(headings)) else None
        if section in (start_conditions.HEADING, HEADING) and _TICKED.match(line):
            found.append((line.strip(), line.strip()))
        elif answered:
            found.append((answered["judgement"], line.strip()))
    return found


class _DesignAnswer(NamedTuple):
    """設計の承認への回答の 1 行。`pr` は設計の PR の番号（書いていなければ None）、`at` は時刻（書いていなければ空）。"""

    pr: Optional[str]
    at: str
    changes: bool


def _design_answer(line: str) -> Optional[_DesignAnswer]:
    """回答の行 `line`（チェックの付いた行か、`ndf ask` の回答を写した行）の回答した設計の承認。ほかの判断の行なら None。"""
    said = issue_body.SAID_ANSWER.match(line.strip())
    text = line if said is None else said["asked"]
    if _judgement(text) != design_gate.NAME:
        return None
    given = issue_body.TICKED_ANSWER.search(line) if said is None else said
    changes = asks_change(line) if said is None else said["option"] == issue_body.CHANGE
    return _DesignAnswer(pull_number(design_gate.pr_in(text)), "" if given is None else given["at"], changes)


def pull_number(pr: Optional[str]) -> Optional[str]:
    """設計の PR の番号。`#番号` と URL のどちらで書いた PR も、同じ番号なら同じ設計と読む。"""
    return None if pr is None else re.split(r"[/#]", pr)[-1]


def _design_answers(lines: Sequence[str]) -> list[_DesignAnswer]:
    """本文の行 `lines` に残る設計の承認への回答: 着手の条件・受け入れ条件のチェックの付いた行と、回答を写す章の回答の行。"""
    found, section = [], ""
    for line in lines:
        if line.startswith(("# ", "## ")):
            section = line.strip()
            continue
        ticked = section in (start_conditions.HEADING, HEADING) and _TICKED.match(line)
        said = section.startswith((issue_body.PROGRESS_HEADING, NOTES_HEADING)) and issue_body.SAID_ANSWER.match(line.strip())
        answer = _design_answer(line) if ticked or said else None
        if answer is not None:
            found.append(answer)
    return found


def _overturned(record: str, lines: Sequence[str]) -> bool:
    """設計の承認の記録の行 `record` が、本文の行 `lines` に残る同じ設計への「変更要求」で覆されたか（#7602）。
    承認の方が後と言い切れなければ、覆されたとする。設計の PR を書いていない回答は、どの設計への回答とも照らす。"""
    kept = _design_answer(record)
    if kept is None:
        return False
    changes = [a for a in _design_answers(lines) if a.changes and (None in (a.pr, kept.pr) or a.pr == kept.pr)]
    return any(not issue_body.answered_after(kept.at, a.at) for a in changes)


def _is_older(record: str, number: int) -> bool:
    """設計の承認の記録の行 `record` が、番号 `number` より前の設計の PR への承認か。PR を書いていない承認は、どの設計への承認とも読む。"""
    kept = _design_answer(record)
    return kept is not None and kept.pr is not None and int(kept.pr) < number


def _decided(want: str, lines: Sequence[str], headings: Sequence[str], design: int = 0) -> Optional[str]:
    """判断の照らす形 `want` の決まった記録の行（`_decision_records`）。記録と決められなければ None（承認されていない側へ倒す）。
    設計と要求の承認への「変更要求」は、直した後にもう一度問うので記録に数えない（#7192）。
    「変更要求」で覆された設計の承認（`_overturned`）と、番号 `design` より前の設計の PR への承認も数えない（#7871）。"""
    records = [record for text, record in _decision_records(lines, headings) if _same_judgement(want, text)]
    if want == design_gate.NAME:
        records = [r for r in records if not _overturned(r, lines) and not _is_older(r, design)]
    return next((r for r in records if want not in _GATES or not asks_change(r)), None)


def design_records(body: str, headings: Sequence[str]) -> list[str]:
    """設計の承認の、決まった記録の行（`_decision_records`）。「変更要求」の回答と、ほかの承認へ移したか取り下げた行も含む。
    「変更要求」で覆された承認は除く（`_overturned`）。"""
    lines = body.split("\n")
    records = [record for text, record in _decision_records(lines, headings) if _same_judgement(design_gate.NAME, text)]
    return [r for r in records if asks_change(r) or not _overturned(r, lines)]


def asks_change(line: str) -> bool:
    """チェックの付いた行 `line` の回答が「変更要求」か。"""
    return CHANGED in line


def _last_answered(designs: Sequence[tuple[dict[str, Any], str]]) -> tuple[dict[str, Any], str]:
    """設計の承認の (条件, 行) `designs`（1 つ以上）のうち、最後に回答したもの。時刻で前後が決まらなければ、下の行を採る（#7615）。"""
    last = designs[-1]
    for row in reversed(designs[:-1]):
        if issue_body.answered_after(_answered_at(row[1]), _answered_at(last[1])):
            last = row
    return last


def _answered_at(line: str) -> str:
    """チェックの付いた行 `line` の回答の時刻。書いていなければ空。"""
    given = issue_body.TICKED_ANSWER.search(line)
    return "" if given is None else given["at"]


def _answered_design(body: str) -> Optional[tuple[str, str]]:
    """`## 着手の条件` で最後に回答した設計の承認の (設計の PR, 行)。回答を待つ設計の承認の行があるか、設計の承認の行が無ければ None。"""
    section = start_conditions.conditions_text(body)
    if section is None or any("design" in c and not c["checked"] for c in start_conditions.read_conditions(body)):
        return None
    rows = [(start_conditions.condition_of(line), line) for line in section.splitlines()]
    designs = [(c, line) for c, line in rows if c is not None and "design" in c]
    if not designs:
        return None
    last, line = _last_answered(designs)
    return str(last["design"]), line


def _change_left(answers: Sequence[_DesignAnswer]) -> bool:
    """同じ設計への回答 `answers` に「変更要求」があり、そのすべてより後と言い切れる回答がほかに無いか。"""
    changes, others = [a for a in answers if a.changes], [a for a in answers if not a.changes]
    settled = any(all(issue_body.answered_after(a.at, c.at) for c in changes) for a in others)
    return bool(changes) and not settled


def asks_design_of(body: str, unmet: Sequence[str], pr: int) -> bool:
    """PR `pr` の設計の承認の行（回答の有無によらない）が、本文 `body` かマージ済みの PR の残り `unmet` にあるか。"""
    rows = [str(c["design"]) for c in start_conditions.read_conditions(body) if "design" in c]
    numbers = {pull_number(design_gate.pr_in(text)) for text in (*rows, *start_conditions.design_approvals(unmet))}
    return str(pr) in numbers | {a.pr for a in _design_answers(body.splitlines())}


def redesign_of(body: Optional[str]) -> Optional[str]:
    """「変更要求」と回答があり、まだ直していない設計の PR。無ければ None（#7192）。
    `## 着手の条件` に回答を待つ設計の承認の行があれば、行の並びによらず直した後と読む（#7615）。無ければ、最後に回答した行（`_last_answered`）と、
    `## 進行` に写した同じ設計への回答のうち、新しい方で決める（`_overturned`。#7602）。
    直した PR がマージされると、`ndf run` がその PR の承認を待つ行に書き換える。"""
    answered = None if body is None else _answered_design(body)
    if body is None or answered is None:
        return None
    design, line = answered
    # 要求の承認へ移した・取り下げた行は、もう設計の承認を問わない
    if requirement_gate.REPLACED in line or requirement_gate.WITHDRAWN_MARK in line:
        return None
    same = [a for a in _design_answers(body.splitlines()) if a.pr == pull_number(design)]
    return design if _change_left(same) else None


def redesigned_row(body: str, unmet: Iterable[str]) -> Optional[str]:
    """マージ済みの PR の残り `unmet` のうち、「変更要求」に沿って直した設計の承認の行。無ければ None（#7639）。
    直した設計がマージされても、その承認の行が本文 `body` に足されるまで、`redesign_of` は直す前の設計を返す。直した設計の PR は、
    直す前の PR より番号が大きい。"""
    rejected = pull_number(redesign_of(body))
    if rejected is None:
        return None
    rows = {text: pull_number(design_gate.pr_in(text)) for text in start_conditions.design_approvals(unmet)}
    return next((text for text, number in rows.items() if number is not None and int(number) > int(rejected)), None)


def approved_decisions(body: str, headings: Sequence[str]) -> dict[str, str]:
    """本文の受け入れ条件のチェックの無い `decide:` の行のうち、同じ判断の決まった記録（`_decision_records`）があるもの（照らす形 → 根拠）。
    `headings` は `ndf ask` の回答を写す章（`## 進行`・`## ndf supervisor の追記`）の見出しの頭（#6524・#6597）。"""
    lines = body.split("\n")
    done: dict[str, str] = {}
    for _, text in _open_rows(lines):
        want = _judgement(text)
        hit = None if want is None else _decided(want, lines, headings)
        if hit is not None:
            done[_comparable(text)] = f"{RECORD}: {hit}"
    return done


def design_pending(body: str, unmet: Sequence[str], headings: Sequence[str]) -> bool:
    """設計の承認が決まっていないか（#6551）。本文の受け入れ条件のチェックの無い行か、残り `unmet` に設計の承認があり、
    同じ判断の決まった記録（`approved_decisions` と同じ `_decision_records`。「変更要求」を除く。受け入れ条件は #6554）が無ければ真（#6597）。
    後から出した設計の PR は、前の設計の PR への承認では決まらない（#7871）。"""
    if has_requirement(body):  # 設計の承認は、要求の承認に置き換わった（#7077）
        return False
    lines = body.split("\n")
    asked = [*(text for _, text in _open_rows(lines)), *unmet]
    designs = [pull_number(design_gate.pr_in(text)) for text in asked if _judgement(text) == design_gate.NAME]
    if not designs:
        return False
    return _decided(design_gate.NAME, lines, headings, max((int(number) for number in designs if number is not None), default=0)) is None


def decision_pending(body: str, unmet: Sequence[str], headings: Sequence[str]) -> bool:
    """回答の無い `decide:` の判断（設計の承認・方針の選択）が残るか（#6779）。本文の受け入れ条件のチェックの無い行か、残り `unmet` の
    `decide:` の行のどれかに、同じ判断の決まった記録（`_decision_records`）が無ければ真。"""
    lines = body.split("\n")
    asked = [*(text for _, text in _open_rows(lines)), *unmet]
    return any((want := _judgement(text)) is not None and _decided(want, lines, headings) is None for text in asked)


def _requirement_criteria(body: str) -> list[str]:
    """本文の受け入れ条件の、要求の承認の行（チェックの有無によらない）。"""
    lines = body.split("\n")
    found = [text for row in (_OPEN, _CHECKED) for _, text in _open_rows(lines, row) if _judgement(text) == requirement_gate.NAME]
    return [text for text in found if requirement_gate.WITHDRAWN_MARK not in text]


def has_requirement(body: str) -> bool:
    """本文の受け入れ条件か `## 着手の条件` に、要求の承認の行があるか（チェックの有無によらない。#7077）。"""
    return requirement_gate.has_condition(body) or bool(_requirement_criteria(body))


def requirement_pending(body: str) -> bool:
    """本文に要求の承認の行があり、まだ承認されていないか（#7077）。`## 着手の条件` の行が無ければ、受け入れ条件の行のチェックで決める
    （マージの後に、残りの条件で着手の条件が書き直されるため）。"""
    if requirement_gate.has_condition(body):
        return not requirement_gate.is_approved(body)
    return any(_judgement(text) == requirement_gate.NAME for _, text in _open_rows(body.split("\n")))


def builds_next(body: str) -> bool:
    """要求の承認を待っているか、承認の後にまだ作っていないか（#7077）。着手の条件の要求の承認の行は、作った後の残りで書き直される。"""
    return requirement_gate.has_condition(body) or requirement_pending(body)


def requirement_named(body: str) -> bool:
    """人が、作る前の承認を受け入れ条件で求めているか。設計の承認から移し替えた行（材料の設計の PR を持つ）は、人が求めたと数えない（#7278）。"""
    rows = [text for _, text in _open_rows(body.split("\n")) if _judgement(text) == requirement_gate.NAME]
    return any(design_gate.pr_in(text) is None for text in rows)


def requirement_design(body: str) -> Optional[str]:
    """受け入れ条件の要求の承認の行が持つ、材料の設計の PR。無ければ None（#7077）。"""
    return next((pr for text in _requirement_criteria(body) if (pr := design_gate.pr_in(text)) is not None), None)


def with_requirement(body: str, criterion: str) -> str:
    """本文の受け入れ条件の、チェックの無い設計の承認の行を、要求の承認の行 `criterion` 1 つに置き換えた本文（#7077）。
    設計の承認の行が無ければ足す。要求の承認の行がもうあれば、設計の承認の行を消すだけにする。"""
    lines = body.split("\n")
    designs = [i for i, text in _open_rows(lines) if _judgement(text) == design_gate.NAME]
    row = f"- [ ] {criterion}"
    if not _requirement_criteria(body):
        if not designs:
            return criteria_edits.with_lines(body, HEADING, [row])
        lines[designs.pop(0)] = row
    return "\n".join(line for i, line in enumerate(lines) if i not in designs)


def has_design(body: str) -> bool:
    """本文の受け入れ条件か `## 着手の条件` に、設計の承認の行がもうあるか（チェックの有無によらない。#6587）。"""
    lines = body.split("\n")
    rows = [text for _, text in (*_open_rows(lines), *_open_rows(lines, _CHECKED))]
    return any(_judgement(text) == design_gate.NAME for text in rows) or any("design" in c for c in start_conditions.read_conditions(body))


def waiting_design(body: str, unmet: Sequence[str]) -> Optional[str]:
    """待っている設計の PR（#6554）。`## 着手の条件` の設計の承認の行、受け入れ条件のチェックの無い行、残り `unmet` の順に、
    設計の承認の文が持つ PR を探す。どれにも無ければ None。"""
    starts = [c["design"] for c in start_conditions.read_conditions(body) if "design" in c and not c["checked"]]
    texts = [*(text for _, text in _open_rows(body.split("\n"))), *unmet]
    found = (design_gate.pr_in(text) for text in texts if _judgement(text) == design_gate.NAME)
    return next(iter([*starts, *(pr for pr in found if pr is not None)]), None)
