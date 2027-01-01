"""`ndf supervisor` の決めるだけの条件: 本文の `## 着手の条件` に残る `decide:` の行のうち、レフェリーが指針と MVV で決められずに
オーガナイザーへ上げたもの（`referee`。#6488）を、`ndf ask` の質問で 1 回だけ聞き、回答で Issue を変える（#6437）。

設計の承認・方針の選択のような、決めれば進む条件を、人の作業待ち（`human:`）に埋もれさせず、質問として出すためである。
質問は行ごとに 1 つだけ出す。出したかは状態の保存先の質問（`decide` に Issue と行の文を持つ）から読むので、周の境と
バージョンの更新の後も重ねない。決まらないまま取り下げた質問は、行が残っていれば出し直す（#7639）。回答はサイクルの始めに Issue へ写し、写した結果のファイル（`ask-applied`）を書く。

| 回答 | 対象の Issue に行うこと |
| --- | --- |
| 承認する | 行にチェックと回答した人・日時を付け、回答を `## 進行` に書く。ほかの条件が揃っていれば、このサイクルで流れる |
| 変更要求（選択肢の無い文だけの回答も） | 上と同じに加え、直す所（回答の文）を本文の `## 直す所` に写す。流れた `ndf run` が本文から読む |
| 作らない | 行にチェックを付け、回答を `## 進行` に書き、Issue を閉じる |

チェックは、`## 着手の条件` の行と、`## 受け入れ条件` の同じ判断の `decide:` の行の両方に付ける（#6524）。受け入れ条件の行が
残ると、`ndf run` が満たされない条件と見て止まり、計画が同じ承認をもう一度問うためである。
設計の承認への「変更要求」では、受け入れ条件の行にチェックを付けない。設計がマージ済みなら、ほかの条件が残っていてもこのサイクルで流して
設計を直し（`start_waits`）、直した PR の承認を新しい質問として出す（#7192）。
要求の承認（`requirement_gate`）への「変更要求」も承認と読まない。流れた `ndf run` が要求を直し、次の回の行で新しい質問を出す（#7075）。

途中で落ちても、同じ回答で始めからやり直すと同じ結果になる（チェック済みの行・同じ行・閉じた Issue を重ねない）。
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional
from urllib.parse import quote

from ndf.core import design_settings, issue_body, issue_paths, issue_sections, places, tracker
from ndf.domains.ask import approval_proof, brief, files, intake, store, summary, window
from ndf.domains.ask.evidence import EvidenceError, collect_evidence
from ndf.domains.queue import ask_again, ask_overlap, design_papers, start_waits, verifications
from ndf.domains.run import (
    approved_design,
    criteria_marks,
    design_ahead,
    design_gate,
    design_only,
    leftover,
    requirement_gate,
    start_conditions,
)
from ndf.domains.run.start_conditions import DECIDE, HEADING

SOURCE = "ndf-ask:decision"
APPROVE, CHANGE, DROP = issue_body.APPROVE, issue_body.CHANGE, issue_body.DROP
# 選ぶと利用者に起きること（設計の承認・ほかの決めること）。本文の見出しとコマンドの引数は出さない（#6563）
OPTIONS = (
    {"label": APPROVE, "changes": "この設計で作り始める"},
    {"label": CHANGE, "changes": "書いた点を直した設計をもう一度出す"},
    {"label": DROP, "changes": "この Issue を閉じ、作らない"},
)
REQUIREMENT_OPTIONS = (
    {"label": APPROVE, "changes": "この要求と、決めることの推す案で作り始める"},
    {"label": CHANGE, "changes": "書いた点を直した要求をもう一度出す"},
    {"label": DROP, "changes": "この Issue を閉じ、作らない"},
)
OTHER_OPTIONS = (
    {"label": APPROVE, "changes": "この内容で作業を進める"},
    {"label": CHANGE, "changes": "書いた点を直してから作業を進める"},
    {"label": DROP, "changes": "この Issue を閉じ、作らない"},
)
# レフェリーが理由を残さずに上げたときの、推す理由の欄の文
NO_REASON = "推す理由は無い"
# 質問の「分かったこと」に出す要点の数の上限
POINTS = 5
FIXES = issue_body.FIXES
# 回答の項目の、行の文の名前（質問の `decide` と、判断の回答の `decide`・`to_check`）
CONDITION = approval_proof.CONDITION
# レフェリーが決めたことを本文の `## 進行` と行のチェックに残すときの頭（#6488）
DECIDED = issue_body.REFEREE_DECIDED
# 決めることの文の中の、ファイルらしい語（拡張子を持つパス）。リポジトリにあれば根拠に添える
_PATH = re.compile(r"[\w./-]+\.[A-Za-z0-9]+")
_URL = re.compile(r"https?://\S+")
# 要点を取らないセクション（条件の行と、回答・経過の記録）
_NOT_POINTS = (issue_sections.HEADING, HEADING, leftover.PROGRESS_SECTION, FIXES)
# 要点を取る見出し（なぜ変えたか・何が変わるか・何をしたいか）。どれも無ければ本文の全体から取る
_WANTED = ("なぜ", "変わ", "理由", "何をしたいか", "概要")
# 要点にしない行: PR の本文の Issue への参照・付記・署名・表・コメント
_SKIP = re.compile(r"^(Issue|Closes|Fixes|Resolves|Refs|Docs|Mode|Caused-by):|^🤖|^<!--|^\||^>")
_MARK = re.compile(r"^(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s+)?")

Key = tuple[int, str]


def _folder(main: str) -> Path:
    return places.resolve("ndf-ask", Path(main))


def asked(main: str) -> dict[Key, dict[str, Any]]:
    """リポジトリ `main` から出した決めることの質問（取り下げ・回答済みも含む。出した順）。（Issue の番号・行の文）→ 質問。
    行の文は `start_conditions.same_text` でそろえる。古い形（`ndf-gate:1`・`approve_design`）の設計の承認で出した質問を、
    新しい形の行の質問と読み、同じ承認をもう一度問わないためである（#6490）。"""
    return {row_of(q): q for q in _all_questions(main)}


def row_of(question: Mapping[str, Any]) -> Key:
    """決めることの質問 `question` の行（Issue の番号・そろえた行の文）。"""
    return question[DECIDE]["issue"], start_conditions.same_text(question[DECIDE][CONDITION])


def _all_questions(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` から出した決めることの質問のすべて（出した順）。同じ行に出し直した質問も、1 件ずつ持つ。"""
    folder = _folder(main)
    found = store.questions(folder, True) if folder.is_dir() else []
    return [q for q in found if q.get(DECIDE) is not None and q["repo"] == main]


def _retracted_open(question: Mapping[str, Any]) -> bool:
    """質問 `question` を、決まらないまま取り下げたか。承認が必要でなくなって取り下げたもの（`requirement_gate.WITHDRAWN`）は除く。"""
    return question["state"] == files.RETRACTED and requirement_gate.WITHDRAWN_MARK not in question[files.RETRACTED]["reason"]


def _question_of(done: Mapping[Key, Mapping[str, Any]], key: Key) -> Optional[Mapping[str, Any]]:
    """決めることの行 `key` に出した質問。まだ出していないか、決まらないまま取り下げたなら None（#7639）。"""
    found = done.get(key)
    return None if found is None or _retracted_open(found) else found


def to_ask(waits: Sequence[Mapping[str, Any]], done: Mapping[Key, Mapping[str, Any]]) -> list[Key]:
    """回答を待つ質問も回答も無い、決まっていない `decide:` の行（Issue の番号・行の文）。
    質問を取り下げても行が残っていれば、もう一度問う。問わないと、人だけが回答する承認が誰にも届かないまま止まるためである（#7639）。"""
    rows = [(w["issue"], c["text"]) for w in waits for c in start_waits.decisions_of(w)]
    return [key for key in rows if _question_of(done, key) is None]


def reaches_person(done: Mapping[Key, Mapping[str, Any]], key: Key) -> bool:
    """決めることの行 `key` の質問が、人へ出たか（オーガナイザーの受け付けにある間は偽）。"""
    question = _question_of(done, key)
    return question is not None and intake.shown(question)


class Design(NamedTuple):
    """承認する設計の PR。`files` は PR が変えて残っている（消していない）ファイル、`head` は PR の先頭のコミット。
    `settings` は設計書の章「移す先の設定」から読んだ、質問の `decide` に足す項目（章が無ければ空。`design_settings`）。"""

    url: str
    title: str
    body: str
    head: str
    files: tuple[str, ...]
    settings: Mapping[str, Any] = {}


class Facts(NamedTuple):
    """質問の文を組む材料。`title`・`body` は Issue の題と本文、`reason` はレフェリーが上げたときの理由、`design` は設計の PR
    （設計の承認でなければ・読めなければ None）、`unread` は設計の PR を読めなかった理由、`updated` は Issue が最後に変わった時刻、
    `issue_unread` は Issue の読めなかった項目と理由。読めなかったものは空か None で渡す。"""

    title: str = ""
    body: str = ""
    reason: Optional[str] = None
    design: Optional[Design] = None
    unread: str = ""
    updated: Optional[str] = None
    issue_unread: str = ""


def design_url(condition: str, link: str) -> Optional[str]:
    """決めることの行 `condition` が設計の承認（`decide: 設計の承認: <PR>`・古い形）なら、設計の PR の URL。ほかは None（#6490）。"""
    found = start_conditions.condition_of(f"- {condition}")
    return None if found is None or "design" not in found else design_gate.link_of(found["design"], link)


def decision_question(main: str, number: int, link: str, condition: str, facts: Facts = Facts()) -> dict[str, Any]:
    """Issue `number` の決めること `condition` を聞く質問（`ask.schema.json` の `question` の、ID と状態の前まで）。
    人が読んで判断できるよう、決めることは Issue の題で書き、URL と行の文はリンクと根拠へ回す。どの欄も同じ文を重ねない（#6563）。"""
    what = condition.split(":", 1)[1].strip()
    name = tracker.shown_ref(main, number)
    named = f"{name}『{facts.title}』" if facts.title else name
    pull = design_url(condition, link)
    links = [window.make_link("issue", link, f"Issue {name}")]
    evidence = [
        brief.issue_evidence(link, "決めることを書いた Issue", condition),
        *([] if pull is None else [brief.issue_evidence(pull, "承認する設計の PR", what)]),
        *_file_evidence(what, Path(main)),
    ]
    papers = _papers(facts, len(evidence))
    if pull is not None:
        deciding, problem, options = "設計を承認するか", f"承認するまで {name} は作り始めない", OPTIONS
        question = f"{named}の{deciding}"
        points = _design_points(facts)
        links += _design_links(pull, facts.design, papers.shown)
    elif requirement_gate.is_requirement(condition):
        deciding, problem, options = "要求を承認するか", f"承認するまで {name} は作り始めない", REQUIREMENT_OPTIONS
        question = f"{named}の{deciding}"
        points = requirement_gate.question_points(facts.body)
        links += _requirement_links(facts.body, link, points)
    else:
        deciding = " ".join(_URL.sub("", what).split()) or what
        question = f"{named}について決める: {deciding}"
        problem, options = f"決まるまで {name} は作業を始めない", OTHER_OPTIONS
        points = points_of(facts.body) or [f"{name} の本文に要点として読める文が無い"]
        links += [window.make_link(_link_kind(u), u, u.rsplit("/", 1)[-1] or u) for u in dict.fromkeys(_URL.findall(what))]
    decided = {"issue": number, CONDITION: condition, **_basis(condition, facts), **_settings(facts)}
    points = [*points, *design_settings.told_lines(decided)]
    if facts.issue_unread:
        points = [f"{name} を読めなかった: {facts.issue_unread}。リンクから開いて読む", *points]
    return {
        "source": SOURCE,
        "question": question,
        summary.PREMISE: _premise(name, facts),
        summary.PROBLEM: problem,
        summary.TO_DECIDE: f"{deciding}。決まると、{name} の作業が始まる",
        "findings": points,
        "evidence": evidence,
        "options": [dict(o) for o in options],
        "recommendation": {"option": APPROVE, "reason": facts.reason or NO_REASON},
        "links": links,
        brief.ASKS_FOR: "approval" if is_gate(condition) else "choice",
        **_target(name, link, pull, facts, papers),
        brief.HAPPENS_NEXT: options[0]["changes"],
        DECIDE: decided,
    }


def _basis(condition: str, facts: Facts) -> dict[str, Any]:
    """設計か要求の承認の、資料の元の値（重なった質問の資料を付け替えてよいかを決める。#7658）。ほかの行か、元を読めていなければ空。"""
    kind = ask_overlap.approval_kind(condition)
    if kind is None or facts.issue_unread or (kind == ask_overlap.DESIGN and facts.design is None):
        return {}
    return {ask_overlap.BASIS: ask_overlap.basis_of(facts.title, facts.body, None if facts.design is None else facts.design.head)}


def _settings(facts: Facts) -> Mapping[str, Any]:
    """承認すると移す先へ書ける設定の値（`design_settings`）。承認したコミットは資料の元の値に残すので、元を読めていなければ書ける値にしない。"""
    found = {} if facts.design is None else facts.design.settings
    return {design_settings.UNREAD: "Issue を読めなかった"} if found and facts.issue_unread else found


def _target(name: str, link: str, pull: Optional[str], facts: Facts, papers: design_papers.Papers) -> dict[str, Any]:
    """質問の対象（`target`）と読む資料（`materials`）。設計の承認なら設計の PR と先頭のコミットを対象、設計書を資料にし、ほかは Issue を対象にする。"""
    if pull is None:
        return {brief.TARGET: brief.issue_target(name, facts.title, link, facts.updated)}
    design = facts.design
    if design is None:
        return {brief.TARGET: {"kind": "github", "place": pull, "title": f"設計の PR{brief.NO_TITLE}", "version": brief.UNREAD}}
    target = {"kind": "github", "place": pull, "title": design.title or "設計の PR（題が無い）", "version": design.head[:12]}
    docs = [(link["url"], link["title"]) for link in _design_links(pull, design, papers.shown) if link["kind"] == "doc"]
    if papers.omitted:
        docs.append(
            (pull, f"載せていない画面モック {papers.omitted} 個（画面モックの全部は、設計の PR の変更したファイルの一覧で見られる）")
        )
    materials = [{"kind": "github", "place": place, "title": title, "version": design.head[:12]} for place, title in docs]
    return {brief.TARGET: target, **({brief.MATERIALS: materials} if materials else {})}


def _premise(name: str, facts: Facts) -> str:
    """質問の前提: Issue の題と、本文の要点の先頭。読めなかった・要点が無いなら、そう書く。"""
    told = brief.issue_named(name, facts.title)
    if points := points_of(facts.body):
        return f"{told}の話。{points[0]}"
    why = f"読めなかった項目がある: {facts.issue_unread}" if facts.issue_unread else "本文に要点として読める文が無い"
    return f"{told}の話。{why}"


def _link_kind(url: str) -> str:
    """決めることの文が挙げた URL のリンクの種類（PR・Issue・ほかは文書）。"""
    return "pr" if "/pull/" in url else "issue" if "/issues/" in url else "doc"


def _design_points(facts: Facts) -> list[str]:
    """設計の PR の本文の要点（`POINTS` つまで）と、設計を先に作った Issue なら承認の材料。PR を読めなければ・要点が無ければ、そう書いた 1 文。"""
    if facts.design is None:
        points = [f"設計の PR を読めなかった（{facts.unread or '理由は不明'}）。リンクから PR を開いて読む"]
    else:
        points = points_of(facts.design.body) or ["設計の PR の本文に要点として読める文が無い"]
    return points + (requirement_gate.question_points(facts.body, design_ahead.HEADING) if _has_material(facts.body) else [])


def _has_material(body: str) -> bool:
    """設計を先に作った Issue か（`ndf run` が設計の承認の材料を本文に残した。#7278）。"""
    return start_conditions.section_text(body, design_ahead.HEADING) is not None


def approved_section(design: Design) -> str:
    """承認した設計 `design` を本文に残す章（`approved_design`。#7278）。"""
    lines = approved_design.design_lines(approved_design.ApprovedDesign(design.url, design.head, design.files))
    return f"{approved_design.HEADING}\n\n{lines}\n"


def approves_ahead(body: str, answered: Mapping[str, Any]) -> bool:
    """回答 `answered` が、設計を先に作った Issue の設計の承認か。"""
    return answered["answer"]["option"] == APPROVE and names_design(answered[DECIDE][CONDITION]) and _has_material(body)


def _design_links(pull: str, design: Optional[Design], shown: Sequence[str]) -> list[dict[str, str]]:
    """設計の PR と、資料に載せるファイル `shown`（PR の先頭のコミットのもの）へのリンク。"""
    got = design_gate.pull_of(pull)
    title = "設計の PR" + (f" #{got[1]}" if got is not None else "") + (f" {design.title}" if design is not None and design.title else "")
    out = [window.make_link("pr", pull, title)]
    if design is None or got is None:
        return out
    base = f"https://github.com/{got[0]}/blob/{design.head}"
    return [*out, *(window.make_link("doc", f"{base}/{quote(p)}", p) for p in shown)]


def _papers(facts: Facts, evidence: int) -> design_papers.Papers:
    """設計の PR が変えて残っているファイルのうち、根拠 `evidence` 件と合わせて資料に載せるもの。画面モックは、設計を先に作った Issue だけで載せる。"""
    files = () if facts.design is None else facts.design.files
    mocks = [p for p in files if design_ahead.is_mock(p)] if _has_material(facts.body) else []
    return design_papers.fitted([p for p in files if _is_design_doc(p) or p in mocks], mocks, evidence)


def _requirement_links(body: str, link: str, points: Sequence[str]) -> list[dict[str, str]]:
    """要求の承認の、材料の設計の PR と、要点 `points` が挙げた URL へのリンク。"""
    material = criteria_marks.requirement_design(body)
    out = [] if material is None else [window.make_link("pr", design_gate.link_of(material, link), "材料の設計の PR")]
    return [*out, *(window.make_link(_link_kind(u), u, u) for u in dict.fromkeys(_URL.findall("\n".join(points))))]


def _is_design_doc(path: str) -> bool:
    """設計書か（`issues/<番号>/design*.md`・詳細設計書・`docs/` の下の Markdown）。"""
    return issue_paths.is_design_or_detail(path) or (path.startswith("docs/") and path.endswith(".md"))


def _point_sections(text: str) -> list[tuple[str, list[str]]]:
    """本文 `text` の見出しごとの、要点にできる行（箇条書きの記号は外す）。見出しの前の行は、空の見出しの下に置く。"""
    sections: list[tuple[str, list[str]]] = [("", [])]
    fenced = False
    for raw in text.replace("\r\n", "\n").splitlines():
        line = raw.strip()
        if line.startswith("```"):
            fenced = not fenced
        elif line.startswith("#") and not fenced:
            sections.append((line.lstrip("#").strip(), []))
        elif line and not fenced and _SKIP.search(line) is None:
            sections[-1][1].append(_MARK.sub("", line))
    return sections


def points_of(text: str) -> list[str]:
    """本文 `text` の要点（`POINTS` つまで・重ねない）。「なぜ」「変わる」などの見出しの下から取り、そうした見出しが無ければ本文の全体から取る。
    見出し・コードの囲み・表・Issue への参照・署名と、条件と経過のセクション（受け入れ条件・着手の条件・進行・直す所）は要点にしない。"""
    sections = _point_sections(text)
    chosen = [lines for heading, lines in sections if any(w in heading for w in _WANTED)]
    chosen = chosen or [lines for heading, lines in sections if f"## {heading}" not in _NOT_POINTS]
    return list(dict.fromkeys(line for lines in chosen for line in lines if line))[:POINTS]


def _file_evidence(text: str, main: Path) -> list[dict[str, Any]]:
    """決めることの文が挙げたファイルのうち、リポジトリにあって読めるものの始めの抜粋。"""
    return [e for p in dict.fromkeys(_PATH.findall(text)) if (main / p).is_file() for e in _file_excerpt(p, main)]


def _file_excerpt(path: str, main: Path) -> list[dict[str, Any]]:
    """ファイル `path` の始めの抜粋（読めなければ空）。"""
    try:
        count = max(1, len((main / path).read_text(encoding="utf-8", errors="replace").splitlines()))
        return [collect_evidence({"kind": "file", "ref": f"{path}:1-{count}", "note": "決める対象のファイル"}, main)]
    except (OSError, EvidenceError):  # ファイル: 読めないファイルは根拠に添えず、Issue の根拠だけで聞く
        return []


def names_design(condition: str) -> bool:
    """決めることの行が、設計の PR を指す設計の承認か。"""
    found = start_conditions.condition_of(f"- {condition}")
    return found is not None and "design" in found


def is_gate(condition: str) -> bool:
    """決めることの行が、人だけが回答する承認（設計の承認・要求の承認・リリースの承認・取り返しのつかない操作）か。"""
    return names_design(condition) or any(word in condition for word in approval_proof.GATE_WORDS)


def keep_decision(main: str, question: Mapping[str, Any], body: str) -> str:
    """質問を状態の保存先に残し、ID を返す。窓口がフロントなら、オーガナイザーの受け付けに置く（#6518）。
    行の文だけが書き直された同じ承認の質問が先にあれば、取り下げて 1 件にまとめる（`ask_overlap`。#7658）。`body` は Issue の今の本文。
    設計か要求の承認を取り直すなら、理由を `decide` の `reask` に入れる（`ask_again`。#7774）。"""
    decided = question[DECIDE]
    question = {**question, DECIDE: {**decided, **ask_again.reask_of(_all_questions(main), question, body)}}
    # 本文を読めなければ、先の行が残っているかも分からないので、まとめない
    earlier = [q for q in _waiting_decisions(main) if body and ask_overlap.is_same_approval(q, question, body)]
    reused = next((q for q in reversed(earlier) if _was_sent(q) and ask_overlap.is_reusable(q, question)), None)
    if earlier and reused is None:
        question = {**question, DECIDE: {**question[DECIDE], ask_overlap.REPLACES: earlier[-1]["id"]}}
    held = intake.entry(os.environ, decided["issue"], is_gate(decided[CONDITION]))
    kept = window.put_question(question, Path(main), Path(main), intake=held)
    if reused is not None and held is not None:
        intake.reuse_forwarded(_folder(main), kept, reused)
    for q in earlier:
        drop_decision(main, q["id"], f"同じ承認の行が書き直されたので、質問 {files.short_id(kept['id'])} にまとめた")
    return str(kept["id"])


def _was_sent(question: Mapping[str, Any]) -> bool:
    """受け付けで資料を作り、人へ出した質問か。"""
    held = question.get("intake")
    return held is not None and held["state"] == files.SENT_ON


def _waiting_decisions(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` から出し、回答を待っている決めることの質問（出した順）。"""
    return [q for q in asked(main).values() if q["state"] == files.WAITING]


def unlisted(main: str, waits: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """回答を待つ決めることの質問のうち、条件待ちの行 `waits` にもう無いもの。済んだかは Issue の実物を読んで決める（#7658）。"""
    rows = {(w["issue"], start_conditions.same_text(c["text"])) for w in waits for c in start_waits.decisions_of(w)}
    return [q for q in _waiting_decisions(main) if row_of(q) not in rows]


def drop_decision(main: str, ident: str, why: str) -> None:
    """スクリプトの判定で質問を取り下げる。オーガナイザーが取り下げたのではないので、Issue の `## 進行` には残さない（#7658）。"""
    retract_decision(main, ident, why)
    intake.keep_noted(_folder(main), ident)


def waiting_designs(main: str) -> dict[int, list[str]]:
    """Issue の番号 → リポジトリ `main` から出し、回答を待っている設計の承認の質問の ID（#7077）。"""
    return _waiting_questions(main, names_design)


def waiting_requirements(main: str) -> dict[int, list[str]]:
    """Issue の番号 → リポジトリ `main` から出し、回答を待っている要求の承認の質問の ID（#7278）。"""
    return _waiting_questions(main, requirement_gate.is_requirement)


def _waiting_questions(main: str, named: Callable[[str], bool]) -> dict[int, list[str]]:
    found: dict[int, list[str]] = {}
    for (number, condition), q in asked(main).items():
        if q["state"] == files.WAITING and named(condition):
            found.setdefault(number, []).append(q["id"])
    return found


def retract_decision(main: str, ident: str, why: str) -> None:
    """回答を待っている決めることの質問を取り下げる。先に回答が来ていれば何も変えない。"""
    store.settle(_folder(main), ident, files.RETRACTED, {"reason": why})


def decision_guide(ident: str) -> str:
    """回答の仕方の 1 文（`ndf supervisor --status` に出す）。"""
    return (
        f"`ndf ask show {ident}` で根拠を読み、`ndf ask answer {ident} --option {APPROVE}`"
        f"・`--option {CHANGE} --note <直す所>`・`--option {DROP}` のどれかで回答する"
    )


def decisions_text(row: Mapping[str, Any], done: Mapping[Key, Mapping[str, Any]]) -> str:
    """決まっていない `decide:` の行と、回答の仕方。質問をまだ出していなければ、次のサイクルで出すと書く。"""
    parts = []
    for c in start_waits.decisions_of(row):
        q = _question_of(done, (row["issue"], c["text"]))
        guide = (
            "次のサイクルで質問を出す" if q is None else decision_guide(q["id"]) if intake.shown(q) else "オーガナイザーの受け付けにある"
        )
        parts.append(f"{c['text']}（{guide}）")
    return " / ".join(parts)


def decision_ids(row: Mapping[str, Any], done: Mapping[Key, Mapping[str, Any]]) -> list[str]:
    """決まっていない `decide:` の行のうち、質問を出してフロントに出すものの `ndf ask` の ID（行の順。#6475）。
    オーガナイザーの受け付けにある質問はフロントに出さない（#6518）。"""
    found = (_question_of(done, (row["issue"], c["text"])) for c in start_waits.decisions_of(row))
    return [q["id"] for q in found if q is not None and intake.shown(q)]


def unsettled_issues(main: str) -> set[int]:
    """決めることの質問が回答を待つか、回答がまだ Issue に反映されていない Issue。"""
    waiting = _waiting_questions(main, lambda _condition: True)
    return {*waiting, *(q[DECIDE]["issue"] for q in unapplied_decisions(main))}


def unapplied_decisions(main: str) -> list[dict[str, Any]]:
    """回答が来て、まだ Issue を変えていない決めることの質問（出した順）。"""
    folder = _folder(main)
    return [
        q for q in asked(main).values() if q["state"] == files.ANSWERED and not files.question_file(folder, files.APPLIED, q["id"]).exists()
    ]


def unsettled_rows(waits: Sequence[Mapping[str, Any]], main: str) -> dict[Key, dict[str, Any]]:
    """条件待ちの行 `waits` のうち、回答を待つか、回答をまだ Issue に写していない質問のある行 → 質問。"""
    rows = {(w["issue"], c["text"]) for w in waits for c in start_waits.decisions_of(w)}
    found = [*_waiting_decisions(main), *unapplied_decisions(main)]
    return {key: q for q in found if (key := row_of(q)) in rows}


class _Reply(NamedTuple):
    """Issue `number` の決めること `condition` への回答。`stamp` は回答した人と日時。"""

    number: int
    condition: str
    option: str
    note: Optional[str]
    stamp: str

    @property
    def mark(self) -> str:
        """チェックを付けた行の末尾に書く、選択肢と回答した人・日時。"""
        return f"{self.option}: {self.stamp}"


def _reply_of(answered: Mapping[str, Any]) -> _Reply:
    answer, decided = answered["answer"], answered[DECIDE]
    stamp = f"{answer['by'] or '回答した人の名前なし'}・{answer['at']}"
    return _Reply(int(decided["issue"]), decided[CONDITION], answer["option"] or CHANGE, answer["note"], stamp)


def _mark_condition(issues: verifications.Issues, reply: _Reply, body: str) -> bool:
    """本文 `body` の `## 着手の条件` の行に回答を写す。その行があったかを返す。"""
    checked = start_conditions.check_condition(body, reply.condition, reply.mark)
    if checked is not None and checked != body:
        issues.put_in_body(reply.number, HEADING, f"{HEADING}\n\n{start_conditions.section_text(checked, HEADING)}\n")
    elif checked is None and reply.option == CHANGE and names_design(reply.condition) and not _has_design_row(body):
        # 作りを始めた後に着手の条件が書き直され、設計の承認の行が無い（#7602）
        start_conditions.add_line(issues, reply.number, HEADING, f"- [x] {reply.condition}（{reply.mark}）")
    return checked is not None


def _mark_criteria(issues: verifications.Issues, reply: _Reply) -> None:
    """`## 受け入れ条件` のうち、回答で済んだ行にチェックを付ける。"""
    design = names_design(reply.condition)
    # 直した設計と要求の承認はもう一度問うので、満たしたことにしない（#7192・#7075）
    if reply.option != CHANGE or not (design or requirement_gate.is_requirement(reply.condition)):
        _check_criteria(issues, reply.number, reply.condition, reply.mark)
    if reply.option == APPROVE and design:  # 承認だけを待っていた受け入れ条件を済みにする（#7400）
        _put_criteria(issues, reply.number, design_only.approved_body(issues.body(reply.number)))


def apply_answer(answered: Mapping[str, Any], issues: verifications.Issues) -> dict[str, Any]:
    """回答で対象の Issue を変え、変えた結果を返す。`before`・`after` は変える前と後の本文の `## 進行`、
    `earlier` はほかの所に先に届いて写っていた、別の回答（無ければ None。#7853）。"""
    reply = _reply_of(answered)
    number, condition, option, note, stamp = reply
    body = issues.body(number)
    before = leftover.progress_of(body)
    earlier = ask_overlap.answer_in(body, condition)
    checked = _mark_condition(issues, reply, body)
    _mark_criteria(issues, reply)
    said = issue_body.progress_line(option, f"{condition}（{stamp}）" + (f" {note}" if note else ""))
    start_conditions.add_line(issues, number, leftover.PROGRESS_SECTION, said)
    if option == CHANGE and note:
        start_conditions.add_line(issues, number, FIXES, f"- {note}（{stamp}）")
    closed = option == DROP and not issues.is_closed(number)
    if closed:
        issues.close(number, f"決めること「{condition}」に「{DROP}」と回答があった")
    return {
        "issue": issues.link(number),
        "number": number,
        "option": option,
        "checked": checked,
        "closed": closed,
        "earlier": None if earlier is None or f"{earlier['by']}・{earlier['at']}" == stamp else earlier,
        "before": before,
        "after": leftover.progress_of(issues.body(number)),
        "at": files.now(),
    }


def _has_design_row(body: str) -> bool:
    return any("design" in c for c in start_conditions.read_conditions(body))


def keep_applied(main: str, ident: str, applied: Mapping[str, Any]) -> None:
    """Issue を変えた結果を残す。以後のサイクルはこの回答を読まない。"""
    files.publish_record(files.question_file(_folder(main), files.APPLIED, ident), applied)


def decided_line(condition: str, choice: str, reason: str) -> str:
    """レフェリーが決めたことと理由の 1 行（本文の `## 進行` に足す）。人が後から覆せることを添える（#6488）。"""
    return issue_body.progress_line(DECIDED, f"{condition} → {choice}（理由: {reason}。覆すときは Issue のコメントで戻す）")


def decide_in_issue(issues: verifications.Issues, number: int, condition: str, choice: str, reason: str) -> bool:
    """Issue `number` の `decide:` の行 `condition` にチェックを付け、レフェリーが決めたことと理由を `## 進行` に 1 行残す（#6488）。
    行が無ければ偽で、何も変えない。同じ回答を 2 回写しても 1 回と同じになる。"""
    body = issues.body(number)
    checked = start_conditions.check_condition(body, condition, f"{DECIDED}: {choice}", (DECIDE,))
    if checked is None:
        return False
    if checked != body:
        issues.put_in_body(number, HEADING, f"{HEADING}\n\n{start_conditions.section_text(checked, HEADING)}\n")
    _check_criteria(issues, number, condition, f"{DECIDED}: {choice}")
    start_conditions.add_line(issues, number, leftover.PROGRESS_SECTION, decided_line(condition, choice, reason))
    return True


def _check_criteria(issues: verifications.Issues, number: int, condition: str, note: str) -> None:
    """Issue `number` の `## 受け入れ条件` の、`decide:` の行 `condition` と同じ判断の行にチェックと `note` を付ける（#6524）。"""
    _put_criteria(issues, number, criteria_marks.decided_body(issues.body(number), condition, note))


def _put_criteria(issues: verifications.Issues, number: int, changed: Optional[str]) -> None:
    """Issue `number` の `## 受け入れ条件` を、直した本文 `changed` の同じ章にする。None なら変えない。"""
    heading = issue_sections.HEADING
    if changed is not None:
        issues.put_in_body(number, heading, f"{heading}\n\n{start_conditions.section_text(changed, heading)}\n")
