"""要求の承認で承認した受け入れ条件と「決めること」のスナップショットを Issue の本文に残し、承認の後に意味が変わったかを照らす（#7076）。

スナップショットは、承認を求めるときに本文の章 `HEADING` に書く。人に見せた中身を残すので、質問の後・回答の前の書き換えも見分けられる。
承認で決まったとおりに `ndf run` が条件を直したときと、人が自分で行を書いて承認した Issue では、作り始める前に書く。

照らすのは、着手のとき（`criteria_review`）とマージの直前（`steps.merge`）である。チェックの有無・確かめの記録・空白だけの違いは、AI を呼ばずに
同じとみなす。ほかの違いは、意味が変わったかを読むだけの AI が選ぶ。変わったときと決められないときは、承認の材料をまとめる見直しの工程へ戻り、
もう一度承認を求める。AI が失敗したら工程の失敗として止まり、照らさないまま先へ進まない。

ほかの人の書き換えのうち、取り入れたか本人が承認したもの（証跡）は、もう確かめてあるので、その差分だけを章へ移してから照らし、要求の承認を
取り直さない。移す前に止まっても、次に照らすときに証跡から移す（`features.issue_approval` が On のときだけ。#7681）。

どちらも、設計書か画面モックを先に作るかの判定で要求の承認を求めないと決めた Issue では行わない。スナップショットの無い Issue は止めない。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.core import issue_body
from ndf.domains.run import criteria_edits, criteria_marks, design_ahead, flow, issue_authorship, requirement_gate, start_conditions
from ndf.domains.run.flow import Edited, Job, definition_file

# スナップショットを書く章。`## ndf run` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
HEADING = "## ndf run が残した要求のスナップショット"
# 照らした結果を残す記録の項目: `digest`（照らした 2 つの文のハッシュ値）・`changed`（AI の回答）・`reason`
KEY = "requirement_change"
# 意味が変わったかを見分ける AI の指示・回答の形と、時間の上限の秒。着手とマージの 2 つの工程で同じものを使う
PROMPT, SCHEMA, SECONDS = "requirement_change.md", "requirement_change.schema.json", 600
# AI の回答のうち、承認を取り直さずに進むもの
SAME_MEANING = "same_meaning"
# 承認を取り直す工程の実装の名前と、今のモードにその工程が無いときに移るモード
REVIEW, REVIEWING_MODE = "review_criteria", "standard"
# その工程の結果を残す記録の項目（`criteria_review.KEY`）
REVIEW_KEPT = "criteria_review"
# 記録の項目: スナップショットの章へもう入っている、Issue の承認の証跡の名前（`issue_authorship.Taken.key`）
MOVED = "snapshot_trails"
_SAID = "|".join(
    ("確かめた", "確認した", "確かめ", "テスト", issue_body.APPROVE, issue_body.CHANGE, issue_body.DROP, issue_body.REFEREE_DECIDED)
)
# 条件の行の末尾の確かめの記録: `（確かめた: …）`・`（承認する: <回答者>・<時刻>）`・`（2026-01-02 に確かめた）`
_RECORD = re.compile(rf"\s*[（(](?:(?:{_SAID})[:：]|\d{{4}}-\d{{2}}-\d{{2}}[^（）()]*(?:確かめ|確認)).*[）)]\s*$")
# 条件の下に字下げして足した確かめの記録の行
_RECORD_ROW = re.compile(rf"^\s+(?:[-*]\s+)?(?:{_SAID})[:：]")


class RequirementChanged(Edited):
    """承認の後に要求の意味が変わった。承認を取り直すため、受け入れ条件の見直しの工程へ戻る。"""

    back_to = REVIEW

    def __reduce__(self) -> tuple[Any, ...]:
        return (RequirementChanged, (self.reason,))  # 工程の失敗として記録へ書き、回復で読み戻す


def snapshot_text(body: str) -> str:
    """本文の今の受け入れ条件と「決めること」を、スナップショットの章に書く形にした文。チェックの有無と確かめの記録は除く。"""
    sections = (start_conditions.section_text(body, h) for h in criteria_edits.HEADINGS)
    lines = [line for section in sections if section is not None for line in section.splitlines()]
    kept = [
        _RECORD.sub("", criteria_marks.CHECK_BOX.sub(r"\1", line)).rstrip()
        for line in lines
        if line.strip() and not _RECORD_ROW.match(line)
    ]
    return "\n".join([*kept, *requirement_gate.material_decisions(body)])


def snapshot_of(body: str) -> Optional[str]:
    """本文に残したスナップショット。無ければ None。"""
    return start_conditions.section_text(body, HEADING)


def keep_snapshot(job: Job) -> None:
    """Issue の今の本文のスナップショットを、本文に残す（前のものは置き換える）。"""
    body = job.outside.issue(job.number)["body"]
    job.outside.note_in_issue(job.number, HEADING, snapshot_text(body))
    gate = job.outside.gates.get(job.number)
    if gate is not None:
        job.save(**{MOVED: [t.key for t in gate.taken()]})


def _with_taken(job: Job, kept: str) -> str:
    """スナップショット `kept` の章へ、まだ移していない証跡の差分だけを移した文。本人が自分で変えた所は移さない。

    章へ書いた後、記録に残す前に止まっていれば、もう入っている差分を重ねて移さない。"""
    gate = job.outside.gates.get(job.number)
    if gate is None:
        return kept
    taken, moved = gate.taken(), job.data[MOVED] if MOVED in job.data else []
    pairs = [(snapshot_text(t.before[1]), snapshot_text(t.after[1])) for t in taken if t.key not in moved and t.before is not None]
    edits = [(before, after) for before, after in pairs if before != after]
    if not edits:
        return kept
    text = kept
    if not _has_edits(kept, edits):
        for before, after in edits:
            text = issue_authorship.carry_edit(text, before, after)
        job.outside.note_in_issue(job.number, HEADING, text)
    job.save(**{MOVED: [t.key for t in taken]})
    return text


def _has_edits(kept: str, edits: Sequence[tuple[str, str]]) -> bool:
    """続いた書き換え `edits`（前と後の文、古い順）で足した行と消した行が、`kept` にもう反映されているか。"""
    first, last, now = (set(text.split("\n")) for text in (edits[0][0], edits[-1][1], kept))
    return last - first <= now and not (first - last) & now


def changed_reason(job: Job, step: Mapping[str, Any], body: str) -> Optional[str]:
    """承認した要求の意味が本文 `body` で変わっていれば、その理由。変わっていない・承認されていない・スナップショットが無いなら None。
    AI の回答は記録に残し、同じ 2 つの文を照らすときは聞き直さない。"""
    kept, now = snapshot_of(body), snapshot_text(body)
    if kept is None or not requirement_gate.is_approved(body):
        return None
    kept = _with_taken(job, kept)
    if _squeezed(kept) == _squeezed(now):
        return None
    digest = hashlib.sha256(f"{_squeezed(kept)}\n{_squeezed(now)}".encode()).hexdigest()[:16]
    seen = job.data.get(KEY)
    if seen is None or seen["digest"] != digest:
        asks = {**step, "prompt": PROMPT, "seconds": SECONDS}
        prompt = job.prompt(asks, approved=kept, now=now)
        answer, spent, account = job.outside.decide(prompt, job.main, asks, definition_file(SCHEMA))
        job.charge(spent, account)
        seen = {"digest": digest, "changed": answer["changed"], "reason": answer["reason"]}
        job.save(**{KEY: seen})
        job.say(f"承認した要求と今の本文が違う（{seen['changed']}）: {seen['reason']}")
    return None if seen["changed"] == SAME_MEANING else str(seen["reason"])


def recheck_at_merge(job: Job, step: Mapping[str, Any]) -> bool:
    """マージの直前に照らし、意味が変わっていればマージせずに、承認を取り直す見直しの工程へ戻す（`RequirementChanged`）。
    今のモードに見直しの工程が無ければ（`light`・`hotfix`）、それを持つモードへ切り替えて真を返す。そのまま進めてよければ偽。"""
    if job.data.get(design_ahead.UNASKED):
        return False
    changed = changed_reason(job, step, job.outside.issue(job.number)["body"])
    if changed is None:
        return False
    review_again(job, RequirementChanged(f"要求の承認の後に、受け入れ条件か決めることの意味が変わった: {changed}"))
    return True


def review_again(job: Job, why: Edited) -> None:
    """承認を取り直すため、理由 `why` を持って受け入れ条件の見直しの工程へ戻す。今のモードにその工程があれば `why` を上げ、
    無ければ（`light`・`hotfix`）それを持つモードへの切り替えを記録に残して返る。返ったら、呼び手は工程を終える。"""
    if reviews(job.data["mode"]):
        raise why
    to = {"mode": REVIEWING_MODE, "step": _review_step(REVIEWING_MODE), "toward": "up", "reason": why.reason}
    job.save(switch=to, **flow.restart_build(job.data, why.reason))


def reviews(mode: str) -> bool:
    """モード `mode` に、受け入れ条件の見直しの工程があるか。"""
    return _review_step(mode) is not None


def _review_step(mode: str) -> Optional[str]:
    """モード `mode` の、受け入れ条件の見直しの工程。無ければ None。"""
    return next((s["id"] for s in flow.load(mode)["steps"] if s["run"] == REVIEW), None)


def _squeezed(text: str) -> str:
    return "".join(text.split())
