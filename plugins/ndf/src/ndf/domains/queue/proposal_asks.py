"""Vision への提案を人が選ぶ質問にし、「作る」で起票する Issue の文を組み、出した質問を読む（#7961）。

提案は、提案の回（`proposal_run`）の結果に残った 1 件の形で受ける。質問と Issue のどちらも、効く Vision の文・根拠・期待する変化・作る量・
代わりにやめるものを同じ文で持つ。起票する本文は質問と一緒に残し、提案の台帳には書かない。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ndf import identity
from ndf.adapters.git import GitError
from ndf.core import issue_sections, places
from ndf.domains.ask import brief, files, proposal_ask, store
from ndf.domains.ask.summary import HAPPENS_NEXT, PREMISE, PROBLEM, RECOMMENDATION, TO_DECIDE
from ndf.domains.queue import proposal_ledger, proposal_run
from ndf.domains.queue.proposal_ledger import State
from ndf.domains.queue.proposal_materials import METRICS
from ndf.domains.queue.proposal_run import REPLACES, SENTENCE
from ndf.domains.run import ref_notes, skill_files

# 提案の種類 → 人が読む名前（並びは提案の形の enum と同じ）
_KIND_NAMES = dict(zip(proposal_run.KINDS, ("足す", "変える", "減らす", "消す"), strict=True))
# 起票した Issue のラベルと、本文の末尾に残す提案の ID の目印（流し直しても 2 つ目を作らない）
LABEL = f"{identity.FIXED_WORDS['workflow_namespace']}: proposal"
MARK = "<!-- ndf-proposal id={ident} -->"
# 残した質問の、提案ごとの ID・提案の台帳に載せた時刻・起票する題と本文（`ask.schema.json` の `question`）
ABOUT = "about_proposals"
PUBLIC_NOTE = "このリポジトリは公開なので、「作らない」に添えた理由は、だれでも読める所に残る"


def _ground_text(ground: Mapping[str, str]) -> str:
    source = METRICS[ground["source"]] if ground["source"] in METRICS else ground["source"]
    return f"{source} = {ground['text']}" if ground["kind"] == "value" else ground["text"]


def _proposal_rows(got: Mapping[str, Any], sentence: str) -> dict[str, str]:
    """提案 1 件の中身（見出し → 文）。`sentence` は効く Vision の文。"""
    measure, change, size = got["measure"], got["expected_change"], got["size"]
    how = METRICS[measure["metric"]] if measure["metric"] is not None else f"{measure['environment']} で確かめる: {measure['how']}"
    removed = "減る行は数えていない" if size["removed"] is None else f"{size['removed']} 行減"  # スクリプトが組んだ消す提案（#7962）
    usd = "" if size["usd"] is None else f"・約 {size['usd']:g} USD"
    return {
        "効く Vision": f"{sentence}（{got['vision']['how']}）",
        "根拠": "・".join(map(_ground_text, got["grounds"])),
        "期待する変化": f"{change['now']} → {change['to']}（{how}。リリースから {proposal_run.measured_days()} 日後に測る）",
        "作る量": f"{size['added']} 行増・{removed}・Issue {size['issues']} 件{usd}",
        "代わりにやめるもの": "・".join(f"{r['what']}（{r['place']}）" for r in got[REPLACES]),
    }


def _sentence_of(turn: Mapping[str, Any], got: Mapping[str, Any]) -> str:
    """提案が効く Vision の文。スクリプトが組んだ消す提案の文が今の Vision に無いか、差の行を受けていなければ、提案の台帳に残る文の先頭。"""
    vision = got["vision"]
    return str(next((gap["text"] for gap in turn["gaps"] if gap[SENTENCE] == vision[SENTENCE]), vision["head"]))


def _shortages(turn: Mapping[str, Any]) -> list[str]:
    """質問に書き添える、調べられなかった Vision の文と、足りない材料。"""
    unexamined, missing = turn["unexamined"], turn["missing"]
    lacks = [f"{m['name']}（{m['setting'] + ': ' if m['setting'] else ''}{m['why']}）" for m in missing]
    return [
        *([f"調べられなかった Vision の文: {len(unexamined)} つ（{'・'.join(unexamined)}）"] if unexamined else []),
        *([f"足りない材料: {'・'.join(lacks)}"] if lacks else []),
    ]


def proposal_question(turn: Mapping[str, Any], public: bool) -> dict[str, Any]:
    """提案の回の結果 `turn` に残った提案を、1 つの質問にしたもの。`public` は公開リポジトリか。"""
    mvv, proposals = skill_files.mvv_file(), turn[proposal_run.KEY]
    sentences = [_sentence_of(turn, got) for got in proposals]
    make_all, _later, _reject = proposal_ask.WHOLE
    form = {
        PREMISE: f"目指す姿（{mvv} の Vision）と今の実績の差から、AI が作った提案の話。作ると選ぶまで、Issue も作らない",
        PROBLEM: "今の実績と目指す姿に差があり、何を足し何をやめるかが決まっていない。回答が済むまで、次の提案は出ない",
        TO_DECIDE: "提案ごとに、作るか、後でにするか、作らないかを決める。作ると選んだものだけが Issue になる",
        HAPPENS_NEXT: "作ると選んだ提案を Issue にし、いつもの設計と実装の流れに乗せる",
        "findings": [*_shortages(turn), *([PUBLIC_NOTE] if public else [])],
        "evidence": [brief.file_evidence(f"{mvv}:1", "効く Vision の文", "\n".join(sentences))],
        RECOMMENDATION: {
            "option": make_all,
            "reason": "根拠と重なりを、提案を作った AI とは別の AI が確かめた。必要の無いものは作らないを選ぶ",
        },
        brief.TARGET: {"kind": "inline", "place": str(mvv), "title": "目指す姿（Vision）の文"},
    }
    items = [
        proposal_ask.Item(
            f"{got['title']}（{_KIND_NAMES[got['kind']]}）", [f"{name}: {text}" for name, text in _proposal_rows(got, sentence).items()]
        )
        for got, sentence in zip(proposals, sentences, strict=True)
    ]
    return proposal_ask.with_items(form, items)


def proposal_issue(turn: Mapping[str, Any], got: Mapping[str, Any]) -> str:
    """「作る」と選ばれたときに起票する Issue の本文。受け入れ条件に、やめるものが無くなったことと、効き目の測り直しの行を入れる。"""
    rows = _proposal_rows(got, _sentence_of(turn, got))
    listed = "\n".join(f"- {name}: {text}" for name, text in rows.items())
    return (
        f"Vision に近づける提案から、人が「作る」と選んだもの。{got['vision']['how']}\n\n"
        f"{issue_sections.HEADING}\n\n"
        f"- [ ] 提案のとおりになっている: {got['title']}\n"
        f"- [ ] 代わりにやめるものが無くなっている: {rows['代わりにやめるもの']}\n"
        f"- [ ] {proposal_run.measure_row(got)}\n\n"
        f"## Vision への提案\n\n- 種類: {_KIND_NAMES[got['kind']]}\n{listed}\n- 確かめ: {got['check']}\n\n"
        f"{MARK.format(ident=got['id'])}\n"
    )


# --- 出した質問 ---


def asked_proposals(main: Path) -> list[dict[str, Any]]:
    """リポジトリ `main` から出した提案の質問のうち、回答を待つか、回答か取り下げをまだ反映していないもの。"""
    folder = places.resolve("ndf-ask", main)
    found = store.questions(folder, True) if folder.is_dir() else []
    mine = [q for q in found if ABOUT in q and q["repo"] == str(main)]
    return [q for q in mine if not files.question_file(folder, files.APPLIED, q["id"]).exists()]


def free_elsewhere(main: Path) -> None:
    """別のマシンに残った回答待ちの提案を「後で」に移す（人が `ndf discover --aspect vision` を打ったとき）。止まったマシンの質問が、次の提案を
    ずっと止めないためである。このマシンに質問のある提案は移さない。提案の台帳を読み書きできなければ移さず、続く提案の回が理由を返す。"""
    why = "別のマシンに残った回答待ちを、人がその場で提案を作らせたので後でにした"
    event = {"state": State.LATER, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "reason": why}
    try:
        ledger = proposal_ledger.read_ledger(main)
        here = {row["id"] for question in asked_proposals(main) for row in question[ABOUT]}
        left = {p.id for p in ledger.in_state(State.ASKED)} - here
        if left:
            proposal_ledger.write_ledger(main, ledger, [p.with_event(event) if p.id in left else p for p in ledger.proposals])
    except (GitError, ref_notes.NoteError) as exc:  # 外部コマンド: 提案の台帳を読めない理由は、続く提案の回が結果に返す
        print(f"別のマシンに残った回答待ちを後でにできない: {exc}", file=sys.stderr, flush=True)
