"""取り入れた文のある Issue の変更が、守りのファイル（CI・権限・NDF とエージェントの設定）に触れていれば、マージの前に本人へ聞く（#7683）。

確かめの AI が危険な文を範囲の中と見誤っても、守りを外す変更がマージされないようにする。守りのファイルかどうかは、変えたファイルの一覧と
`contracts/data/guard-files.json` から機械で決め、AI に決めさせない。
承認は、守りのファイルの差分の識別値に対して効く。差分が変わらない限り 2 度聞かず、変われば、マージの前にもう一度聞く。
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters.git import END_OF_OPTIONS, FIXED_DIFF, Git
from ndf.domains.ask import brief, files, intake, issue_ask, shape, summary, window
from ndf.domains.run import gate_brief, issue_admission, issue_check
from ndf.domains.run.issue_admission import as_literal

FILES = "data/guard-files.json"
# 質問の根拠に載せる差分の長さの上限（文字数）。残りは PR で読む
_SHOWN = 20_000


class Change(NamedTuple):
    """守りのファイルの変更: 変えたパス・差分の識別値・人が読む差分。"""

    paths: tuple[str, ...]
    digest: str
    text: str


class Pull(NamedTuple):
    """マージする PR: URL・題（分からなければ空）・先頭のコミット。"""

    url: str
    title: str
    head: str


def guarded_paths(paths: Iterable[str]) -> list[str]:
    """`paths` のうち、守りのファイル。"""
    table = contracts.load_json(FILES)
    folders, names = ({name.casefold() for name in table[key]} for key in ("directories", "files"))

    def is_guarded(path: str) -> bool:
        parts = PurePosixPath(path.casefold()).parts
        # 最後の部分も見るのは、ディレクトリをシンボリックリンクかサブモジュールに替える変更も当てるため
        return parts[-1] in names or not folders.isdisjoint(parts)

    return [path for path in paths if is_guarded(path)]


def guarded_change(git: Git, base: str) -> Optional[Change]:
    """作業ブランチの先頭が、マージ先 `base` から分かれた後に変えた守りのファイル。触れていなければ None。"""
    paths = guarded_paths(git.changed_files(base, "HEAD", "--no-renames"))
    if not paths:
        return None
    since = git.merge_base(base, "HEAD")

    def diff(*options: str) -> str:
        return git.run("--literal-pathspecs", "diff", "--no-renames", *FIXED_DIFF, *options, END_OF_OPTIONS, since, "HEAD", "--", *paths)

    # 行番号と blob の行は除き、マージ先をマージして位置がずれただけの差分を同じとみなす。`--binary` は、文字でないファイルの中身も比べるため
    lines = [line for line in diff("-U0", "--binary").splitlines() if not line.startswith(("@@", "index "))]
    digest = hashlib.sha256("\n".join(lines).encode()).hexdigest()
    return Change(tuple(paths), f"sha256:{digest}", diff())


def guard_refusal(desk: issue_admission.Desk, number: int, change: Optional[Change], pull: Pull, writers: Sequence[str]) -> Optional[str]:
    """守りのファイルの変更 `change` を、本人の承認が無いためにマージしない理由。マージしてよければ None。聞いていなければ質問を 1 件出す。
    `writers` は、取り入れた文を書いた人の名前。"""
    if change is None:
        _withdraw_waiting(desk.main, number)
        return None
    for question in issue_admission.unwritten_answers(desk.main, number, issue_ask.GUARD):
        issue_admission.write_answer_trail(desk.issues, desk.main, question)
    asked = [q for q in issue_admission.questions_of(desk.main, number, issue_ask.GUARD) if q[issue_ask.GUARD]["content"] == change.digest]
    answered = [q for q in asked if q["state"] == files.ANSWERED]
    if answered:
        if answered[-1]["answer"]["option"] == issue_ask.APPROVE:
            return None
        return f"守りのファイルの変更のマージを本人が却下した。直すなら `ndf run {number} --reject <理由>` で、実装の工程からやり直す"
    if not any(q["state"] == files.WAITING for q in asked):
        _withdraw_waiting(desk.main, number)
        question = _guard_question(desk, number, change, pull, writers)
        window.put_question(question, desk.main, desk.main, intake=intake.entry(os.environ, None, gate=True))
    return f"取り入れた文のある Issue の変更が、守りのファイル（{'・'.join(change.paths)}）に触れているので、本人の承認を待っている"


def _withdraw_waiting(main: Path, number: int) -> None:
    why = "守りのファイルの差分が変わったか、承認が不要になったので、この質問は使わない"
    issue_admission.withdraw_questions(main, number, issue_ask.GUARD, why)


def _guard_question(desk: issue_admission.Desk, number: int, change: Change, pull: Pull, writers: Sequence[str]) -> Mapping[str, Any]:
    """本人への質問（`ask.schema.json` の `question` の、ID と状態の前まで）。AI の文は載せない。"""
    name = desk.issues.ref(number)
    facts = [
        f"承認を待たずに取り入れた文を書いた人: {'・'.join(map(as_literal, writers))}",
        f"変えた守りのファイル: {'・'.join(map(as_literal, change.paths))}",
        f"PR の先頭のコミット: {pull.head}",
        f"守りのファイルの差分の識別値: {change.digest}（この差分だけを承認する）",
    ]
    text = issue_check.shown_text(change.text)
    evidence = brief.issue_evidence(f"{pull.url}/files", "守りのファイルの差分", text[:_SHOWN] or "（文字の差分は無い）")
    return {
        "source": issue_ask.SOURCE,
        "question": f"Issue {name} の変更は、守りのファイル（CI・権限・NDF とエージェントの設定）に触れています。マージしてよいですか",
        summary.PREMISE: "この変更は、チームのメンバーが書いた文を、あなたの承認を待たずに取り入れて作った。守りに触れる変更だけは、あなたが決める",
        summary.PROBLEM: f"承認するまで、{name} の変更はマージされない",
        summary.TO_DECIDE: "守りのファイルの差分を、書かれた内容のままマージしてよいか。承認すると、止まった所から続き、マージする",
        "findings": facts,
        "evidence": [{**evidence, "clipped": len(text) > _SHOWN}],
        "options": [
            {"label": issue_ask.APPROVE, "changes": "止まった所から続き、この変更をマージする"},
            {"label": issue_ask.REJECT, "changes": "マージしない。PR は開いたまま残る"},
        ],
        shape.RECOMMENDATION: {
            "option": issue_ask.REJECT,
            "reason": "守りを外す変更がマージされると、次からの害がほかの守りも抜ける。差分を読み、必要な変更と分かったときだけ承認する",
        },
        brief.ASKS_FOR: "approval",
        brief.TARGET: gate_brief.pull_target(pull.url, as_literal(pull.title), pull.head),
        brief.HAPPENS_NEXT: "ndf run が止まった所から続き、マージする",
        issue_ask.GUARD: {"number": number, "content": change.digest, issue_ask.FACTS: facts},
    }
