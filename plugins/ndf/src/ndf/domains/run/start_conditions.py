"""Issue の本文の `## 着手の条件` と、条件待ちの目印のラベル `ndf: waiting`（#6154）。

`ndf run` が `partial` で終え、残りが確かめだけのとき、満たせなかった受け入れ条件をこの形で本文に書き、ラベルを付ける。
`ndf supervisor` はラベルの付いた Issue の条件を読み、揃うまで流さず、揃ったらラベルを外して流す（`queue.start_waits`）。
人もこの形で書き、ラベルを付ければ同じに扱われる。条件は 1 行に 1 つで、全部が揃ったら着手できる:

- `after: owner/repo#番号`（`#番号` なら同じリポジトリ。Redmine のチケットは `#R番号`・`redmine#番号`・`R#番号` も同じ。Issue の URL も可）: 名指しした Issue が閉じた。種類の名前を `closed` にしないのは、
  GitHub が PR の本文やコミットのメッセージの `closed: #番号` を Issue を閉じる指示（closing keywords）と読むため（#6229）
- `count: \\`検索\\` >= 件数`: GitHub の Issue の検索の件数がしきい値に達した（`repo:` などの絞りが無ければこのリポジトリに絞る）
- `human: 人がすること`: 人が行頭のチェックを付けた（`- [x] human: …`）か、`human:` の行が 1 つだけの本文の `## 進行` を書いた。`ndf run` が残す行は、
  手順と行える場所を同じ行に添える（`human_guide`。#7055）。棚卸しは、前提の無くなった行に、理由と根拠を添えてチェックを付ける
  （不要のマーカー。`queue.stocktake_unneeded`。#7066）
- `decide: 決めること（選択肢か、承認する対象のファイル・PR）`: レフェリー（`ndf supervisor`）が指針と MVV で決めたか（`queue.referee`。#6488）、
  決められずに上げた質問（`queue.decisions`）に回答があったか、行頭のチェックを付けた。設計の承認・方針の選択のような、決めれば進む条件である（#6437）
- `check: <環境の名前>: 確かめること`: AI が環境（設定の `verify.environments`）で確かめて、行頭のチェックを付けた（#6386）。
  人にしかできないことは `human:` に書き、AI が環境で確かめられることを `human:` にしない

形の読めない行は、人がすることの文として `human` にする。本文に条件があってラベルの無い Issue は、条件が揃った後なので、
残りが確かめだけの `partial` でも流す（`conditions_settled`）。
"""

from __future__ import annotations

import operator
import re
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any, Optional, Protocol

from ndf.core import issue_body, tracker
from ndf.core.issue_body import section_text
from ndf.domains.run import design_gate, human_guide

HEADING = issue_body.START_HEADING
# `ndf verify` が確かめの結果（日時・環境・見たもの）を書く見出し（#6386）
RESULTS_HEADING = "## 確かめの結果"
# 条件待ちの目印のラベル。`ndf run` と人が付け、条件が揃ったら `ndf supervisor` が外す
LABEL = issue_body.WAITING_LABEL
# 条件の種類: 名指しした Issue が閉じた・検索の件数が達した・人の作業が済んだ・人が決めた・AI が環境で確かめた
AFTER, COUNT, HUMAN, DECIDE, CHECK = "after", "count", "human", "decide", "check"
# 件数の比べ方
COMPARE: dict[str, Callable[[int, int], bool]] = {
    ">=": operator.ge,
    ">": operator.gt,
    "<=": operator.le,
    "<": operator.lt,
    "==": operator.eq,
}
# `check:` の行が名指しする環境の設定のキー（名前 → about・reach・parallel）
ENVIRONMENTS_KEY = "verify.environments"
# 検索の範囲をすでに絞っている修飾子。どれも無ければこのリポジトリに絞る
_SCOPED = re.compile(r"(?:^|\s)(?:repo|org|user):")
_KIND = re.compile(rf"^({AFTER}|{COUNT}|{HUMAN}|{DECIDE}|{CHECK}):\s*(.*)$")
_ENV = re.compile(r"^([\w.-]+):\s*(\S.*)$")
# 同じ趣旨の行を見分けるときに除く文字（空白と句読点）
_NOISE = re.compile(r"[\s、。，．,.・:：;；!！?？「」『』（）()]+")
_ISSUE = rf"(?:https://github\.com/([\w.-]+/[\w.-]+)/issues/|([\w.-]+/[\w.-]+)#|{tracker.TICKET_MARK_FORMS}|#)(\d+)"
_REF = re.compile(rf"^{_ISSUE}$")
# `after:` の行の頭の Issue（後ろに文が続いてもよい。#6670）
_AFTER_HEAD = re.compile(rf"^{AFTER}:\s*{_ISSUE}(?!\d)")
_COUNT = re.compile(rf"^`([^`]+)`\s*({'|'.join(re.escape(op) for op in sorted(COMPARE, key=len, reverse=True))})\s*(\d+)$")


def conditions_text(body: Optional[str]) -> Optional[str]:
    """本文の `## 着手の条件` の中身（次の `## ` の見出しまで）。見出しが無ければ None。"""
    return section_text(body, HEADING)


def _named_issue(rest: str) -> Optional[dict[str, Any]]:
    found = _REF.match(rest)
    return None if found is None else {"repo": found[1] or found[2], "number": int(found[3])}


def _search_count(rest: str) -> Optional[dict[str, Any]]:
    found = _COUNT.match(rest)
    return None if found is None else {"query": found[1].strip(), "op": found[2], "threshold": int(found[3])}


def _environment_check(rest: str) -> Optional[dict[str, Any]]:
    found = _ENV.match(rest)
    return None if found is None else {"environment": found[1], "what": found[2].strip()}


_READ: dict[str, Callable[[str], Optional[dict[str, Any]]]] = {
    AFTER: _named_issue,
    COUNT: _search_count,
    HUMAN: lambda rest: {},
    DECIDE: lambda rest: {},
    CHECK: _environment_check,
}


def condition_of(line: str) -> Optional[dict[str, Any]]:
    """条件の 1 行（`- ` か `* ` で始まる）を条件にする。箇条でなければ None。形の読めない行は、その文の `human` にする。

    どの条件も `kind`・`text`（チェックを除いた行の文）・`checked`（行頭のチェックが付いているか）を持ち、`after` は `repo`
    （同じリポジトリなら None）と `number`、`count` は `query`・`op`・`threshold`、`check` は `environment`（環境の名前）と
    `what`（確かめること）を足す。環境の名前の無い `check:` は形の読めない行として `human` にする。
    設計の承認（`design_gate`）は、古い形の行も `decide: 設計の承認: <PR>` の文で読み、`design`（設計の PR）を足す（#6490）。"""
    found = issue_body.CONDITION_ROW.match(line)
    if found is None:
        return None
    text, checked = found[2], found[1] in ("x", "X")
    kind = _KIND.match(text)
    design = design_gate.pr_of(None, text) if kind is None else design_gate.pr_of(kind[1], kind[2].strip())
    if design is not None:  # 設計の承認は、古い形で書いた行も 1 つの形で読む（#6490）
        return {"kind": DECIDE, "text": design_gate.condition(design), "checked": checked, "design": design}
    read = None if kind is None else _READ[kind[1]](kind[2].strip())
    if kind is None or read is None:
        return {"kind": HUMAN, "text": text, "checked": checked}
    return {"kind": kind[1], "text": text, "checked": checked, **read}


def read_conditions(body: Optional[str]) -> list[dict[str, Any]]:
    """本文の `## 着手の条件` の条件（`condition_of`）。見出しが無ければ空。
    同じ種類と文の行は 1 つにし、どれかにチェックがあれば済んだとする。古い形と新しい形で書いた同じ設計の承認を、
    2 つの承認として出さないためである（#6490）。"""
    section = conditions_text(body)
    if section is None:
        return []
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    for c in (condition_of(line) for line in section.splitlines()):
        if c is None:
            continue
        kept = rows.setdefault((c["kind"], c["text"]), c)
        kept["checked"] = kept["checked"] or c["checked"]
    return list(rows.values())


def unchecked_texts(body: Optional[str], kinds: Collection[str]) -> list[str]:
    """本文 `body` の着手の条件のうち、種類が `kinds` でチェックの付いていないものの文。"""
    return [c["text"] for c in read_conditions(body) if c["kind"] in kinds and not c["checked"]]


def same_text(text: str) -> str:
    """条件の文 `text`（行頭の `- ` を除く）を、`condition_of` が読む文にそろえる。古い形の設計の承認は新しい形の文になる（#6490）。"""
    found = condition_of(f"- {' '.join(text.split())}")
    return text if found is None else found["text"]


def conditions_settled(body: Optional[str], labels: Iterable[str]) -> bool:
    """本文に `## 着手の条件` があり、条件待ちのラベルが外れているか（`ndf supervisor` が揃ったと確かめた後）。"""
    return conditions_text(body) is not None and LABEL not in set(labels)


def conditions_section(unmet: Iterable[str]) -> str:
    """満たせなかった受け入れ条件 `unmet` を `## 着手の条件` の章にする。条件の形で書かれていない行は `human` にする。
    空白と句読点を除いた文が前の行と同じ行は足さない（同じ趣旨の行を重ねない。#6386）。手順を添えた行があれば、同じ文の
    手順の無い行も足さない（#7055）。"""
    rows: dict[str, str] = {}
    for item in unmet:
        row = rendered(item)
        rows.setdefault(same_point(row), row)
    guided = {same_point(human_guide.without_guide(row)) for row in rows.values() if human_guide.read_guide(row) is not None}
    return f"{HEADING}\n\n" + "\n".join(row for key, row in rows.items() if key not in guided) + "\n"


def same_point(text: str) -> str:
    """同じ趣旨の行を見分けるための、空白と句読点を除いた文。"""
    return _NOISE.sub("", text)


def typed(item: str) -> bool:
    """満たせなかった受け入れ条件の 1 行 `item` が、条件の形（`after:`・`count:`・`human:`・`decide:`・`check:`）で読めるか。"""
    text = " ".join(item.split())
    parsed = condition_of(f"- {text}")
    return parsed is not None and text.startswith(f"{parsed['kind']}:")


def with_design_pr(unmet: Iterable[str], pr: str) -> list[str]:
    """満たせなかった受け入れ条件 `unmet` のうち、設計の PR へのリンクの無い設計の承認の行（`<この設計の PR の URL>` の置き換え記号の
    ままの行など）を、設計の PR `pr` の 1 つの形の行にしたもの。ほかの行はそのまま（#6551）。リンクの無い行は `design_gate.pr_of` が
    設計の承認と読まず、承認の質問が出ないためである。埋めて同じになった行は 1 つにする（#7400）。"""
    filled = []
    for item in unmet:
        head, rest = _split_kind(item)
        linkless = design_gate.asks(head, rest) and design_gate.pr_of(head, rest) is None
        filled.append(design_gate.condition(pr) if linkless else item)
    return list(dict.fromkeys(filled))


def _split_kind(item: str) -> tuple[Optional[str], str]:
    """条件の 1 行 `item` の種類（読めなければ None）と、種類の後の文。"""
    text = " ".join(item.split())
    kind = _KIND.match(text)
    return (None, text) if kind is None else (kind[1], kind[2].strip())


def asking_design(unmet: Iterable[str]) -> list[str]:
    """設計を直した PR の残り `unmet` に、その PR の設計の承認の行（`design_gate.THIS_PR`）を必ず入れたもの（#7192）。
    AI が書いた設計の承認の行は除く。前の設計の PR を指す行のままだと、回答の済んだ質問と読んで新しい質問を出さないためである。"""
    return [design_gate.THIS_PR, *(u for u in unmet if not design_gate.asks(*_split_kind(u)))]


def without_own_design(unmet: Iterable[str]) -> list[str]:
    """満たせなかった受け入れ条件 `unmet` から、これから出す PR の設計の承認を求める行（設計の PR へのリンクの無い行）を除いたもの。"""
    return [u for u in unmet if not design_gate.asks(*_split_kind(u)) or design_gate.pr_of(*_split_kind(u)) is not None]


def waits_on_self(unmet: Iterable[str], repo: str, number: int) -> bool:
    """満たせなかった受け入れ条件 `unmet` に、リポジトリ `repo`（owner/name）の Issue `number` 自身を待つ `after:` の行があるか（#6670）。
    自身が閉じるのを待つ行は着手の条件にすると揃わないので、残りの作業として扱う。後ろに文が続く行
    （`after: owner/repo#番号 の設計の承認の後に…`）も当てる。"""
    for item in unmet:
        found = _AFTER_HEAD.match(" ".join(item.split()))
        named = None if found is None else (found[1] or found[2] or repo)
        if found is not None and int(found[3]) == number and named.lower() == repo.lower():
            return True
    return False


def design_approvals(unmet: Iterable[str]) -> list[str]:
    """満たせなかった受け入れ条件 `unmet` のうち、設計の承認の行（`decide: 設計の承認: <PR>` の 1 つの形。#6551）。"""
    found = (condition_of(f"- {' '.join(u.split())}") for u in unmet)
    return [c["text"] for c in found if c is not None and "design" in c]


def rendered(item: str) -> str:
    """条件の 1 行。種類の読めた行はそのまま、ほかは `human` の行にする。設計の承認は 1 つの形で書く（#6490）。"""
    text = " ".join(item.split())
    return f"- {same_text(text)}" if typed(text) else f"- {HUMAN}: {text}"


def put_section(body: str, section: str, heading: str = HEADING) -> str:
    """本文 `body` の見出し `heading`（既定は `## 着手の条件`）の章を `section` に置き換える。無ければ末尾に足す。"""
    found = issue_body.section_pattern(heading).search(body)
    if found is None:
        return f"{body.rstrip()}\n\n{section}" if body.strip() else section
    tail = body[found.end() :]
    return body[: found.start()] + section + (f"\n{tail}" if tail else "")


def after_refs(body: Optional[str], repo: Optional[str]) -> set[tuple[Optional[str], int]]:
    """本文の `## 着手の条件` の `after:` が名指しする Issue（リポジトリ・番号）。`#番号` だけの行は `repo` の Issue とする。
    リポジトリの名前は大文字と小文字を区別しないので、小文字にそろえる。"""
    named = ((c["repo"] or repo, c["number"]) for c in read_conditions(body) if c["kind"] == AFTER)
    return {(None if owner is None else owner.lower(), number) for owner, number in named}


class Sections(Protocol):
    """本文を読み、章を置き換えられる Issue の管理先（`trackers.Tracker`・`verifications.Issues`）。"""

    def body(self, number: int) -> str: ...

    def put_in_body(self, number: int, heading: str, section: str) -> None: ...


def add_line(issues: Sections, number: int, heading: str, line: str) -> None:
    """Issue `number` の本文の見出し `heading` の章の末尾に `line` を足す。同じ行があれば足さない。"""
    found = section_text(issues.body(number), heading)
    kept = [] if not found else found.splitlines()
    if line not in kept:
        issues.put_in_body(number, heading, f"{heading}\n\n" + "\n".join([*kept, line]) + "\n")


class _Labeled(Sections, Protocol):
    """`Sections` のうち、ラベルも足せるもの（`trackers.Tracker`）。"""

    def add_label(self, number: int, name: str) -> None: ...


def add_afters(issues: _Labeled, number: int, repo: Optional[str], afters: Iterable[str]) -> None:
    """Issue `number` の `## 着手の条件` に、`after:` の条件 `afters` のうちまだ待っていないものを足す（ほかの行は残す）。
    `repo` は `#番号` だけの行が指すリポジトリ。足すときは条件待ちのラベルを先に付ける（`wait_on` と同じ理由）。"""
    now = after_refs(issues.body(number), repo)
    missing = [line for line in map(rendered, afters) if not after_refs(f"{HEADING}\n\n{line}\n", repo) <= now]
    if missing:
        issues.add_label(number, LABEL)
    for line in missing:
        add_line(issues, number, HEADING, line)


def drop_section(body: str, heading: str) -> str:
    """本文 `body` から見出し `heading` の章を消す。無ければそのまま。"""
    found = issue_body.section_pattern(heading).search(body)
    return body if found is None else (body[: found.start()] + body[found.end() :]).rstrip() + "\n"


def condition_texts(text: str) -> tuple[str, ...]:
    """検証リクエストなどが挙げた条件の文 `text`（`human: ` を省いてもよい）が当たる、行の文の頭。"""
    return same_text(text), f"{HUMAN}: {' '.join(text.split())}"


def check_condition(body: str, text: str, note: str, kinds: tuple[str, ...] = (HUMAN, DECIDE)) -> Optional[str]:
    """本文の `## 着手の条件` の、種類が `kinds`（既定は人の回答で済む `human:`・`decide:`）で文が `text` の行（`human: ` を省いてもよい）の
    先頭を `- [x]` にし、末尾に `note` を足した本文。行が無ければ None。チェック済みの行は変えない（同じ回答を 2 回記録しても 1 回と同じ）。
    ただし設計の承認は、済んだ後に届いた新しい回答に書き換える（`_answers_anew`。#7602）。
    AI の確かめ（`ndf verify`）は `kinds` を `check:` だけにし、人にしかできない行にチェックを付けない（#6386）。"""
    found = issue_body.section_pattern(HEADING).search(body)
    if found is None:
        return None
    wanted = condition_texts(text)
    lines = found[1].split("\n")
    for i, line in enumerate(lines):
        parsed = condition_of(line)
        if parsed is not None and parsed["kind"] in kinds and parsed["text"].startswith(wanted):
            if not parsed["checked"] or ("design" in parsed and _answers_anew(line, note)):
                lines[i] = f"- [x] {parsed['text']}（{note}）"
            section = f"{HEADING}\n" + "\n".join(lines)
            return body[: found.start()] + section + body[found.end() :]
    return None


def _answers_anew(line: str, note: str) -> bool:
    """チェックの付いた行 `line` の回答を、回答 `note` に書き換えるか。新しい方を採り、前後が決まらなければ「変更要求」を採る（#7602）。
    人の回答でない行（要求の承認へ移した・取り下げた など）は変えない。"""
    kept, given = issue_body.TICKED_ANSWER.search(line), issue_body.TICKED_ANSWER.search(f"（{note}）")
    if kept is None or given is None:
        return False
    if given["option"] == issue_body.CHANGE:
        return not issue_body.answered_after(kept["at"], given["at"])
    return issue_body.answered_after(given["at"], kept["at"])


def tick_human(body: str, texts: Collection[str], note: str) -> Optional[str]:
    """本文の `## 着手の条件` の、文が `texts` のどれかと同じ `human:` の行にチェックと `note` を付けた章。付ける行が無ければ None（#7093）。"""
    section = conditions_text(body)
    if section is None:
        return None
    lines = section.split("\n")
    rows = [condition_of(line) for line in lines]
    ticked = [
        f"- [x] {c['text']}（{note}）" if c is not None and c["kind"] == HUMAN and not c["checked"] and c["text"] in texts else line
        for line, c in zip(lines, rows, strict=True)
    ]
    return None if ticked == lines else f"{HEADING}\n\n" + "\n".join(ticked) + "\n"


def human_to_check(body: str, text: str, environment: str) -> Optional[str]:
    """本文の `## 着手の条件` の、チェックの付いていない `human:` の行 `text` を `check: <environment>: <すること>` にした本文。
    行が無ければ None。レフェリーが、AI が環境で確かめられる人の作業を確かめに直す（#6488）。"""
    found = issue_body.section_pattern(HEADING).search(body)
    if found is None:
        return None
    lines = found[1].split("\n")
    for i, line in enumerate(lines):
        parsed = condition_of(line)
        if parsed is None or parsed["kind"] != HUMAN or parsed["checked"] or parsed["text"] != text:
            continue
        what = text.split(":", 1)[1].strip() if text.startswith(f"{HUMAN}:") else text
        lines[i] = f"- {CHECK}: {environment}: {what}"
        return body[: found.start()] + f"{HEADING}\n" + "\n".join(lines) + body[found.end() :]
    return None


def all_checked(body: Optional[str]) -> bool:
    """本文の `## 着手の条件` に条件があり、どれも行頭のチェックが付いているか（残りの条件が無い）。"""
    found = read_conditions(body)
    return bool(found) and all(c["checked"] for c in found)


def with_repo(query: str, repo: str) -> str:
    """検索 `query` を、範囲の絞りが無ければリポジトリ `repo`（owner/name）に絞る。"""
    return query if _SCOPED.search(query) else f"repo:{repo} {query}"


def reached(condition: Mapping[str, Any], found: int) -> bool:
    """`count` の条件が、検索の件数 `found` で揃ったか。"""
    return COMPARE[condition["op"]](found, condition["threshold"])
