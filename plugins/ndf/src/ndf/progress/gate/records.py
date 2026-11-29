"""承認ゲートの回答の記録を読む・写す（`ndf.progress.gate` の部品）。

回答の SSOT は事象 `answered` で、ここは読むか、サービスが読む `gate-rejections.jsonl`（表 ndf-files）へ写すだけである。
"""

from __future__ import annotations

import json
import os
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from ndf import identity
from ndf.contracts import facts
from ndf.progress import approval_decide, invoke, model, run
from ndf.progress.gate.asking import REJECTING, Answer, Question, Target, sprint_issues
from ndf.progress.run_view import AFTER_RELEASE, closes_only, read_accepted_head

# --- 変更要求の記録 ---------------------------------------------------------------------------------


def mvv_state_dir() -> Path:
    """MVV の記録とスナップショットの保存先（表 locations の mvv-state。環境変数があればその位置、無ければ状態の保存先）。"""
    var = facts.value("locations", "mvv-state", "env")
    # 環境変数があれば identity を読まない。状態の保存先を解けなければ IdentityError のまま
    return Path(os.environ[var]) if os.environ.get(var) else identity.load().state_dir / facts.value("locations", "mvv-state", "path")


def mvv_record_path(file_id: str) -> Path:
    """表 ndf-files の `file_id` の記録の保存先（`mvv_state_dir` の下）。"""
    return mvv_state_dir() / facts.value("ndf-files", file_id, "path")


def rejections_path() -> Path:
    """`gate-rejections.jsonl` の保存先。"""
    return mvv_record_path("gate-rejections")


def rejection_row(v: run.View, q: Question, a: Answer) -> dict[str, Any]:
    """`gate-rejections.jsonl` の 1 行（回答した時刻・区分・回答・理由・範囲・回答した者）。"""
    ctx = v.context()
    issues = sprint_issues(v)
    # 設計承認の PR は工程の終わりまで文脈に無いので、質問が持つ PR（待っている工程の済んだステップの出力）も載せる
    prs = sorted({n for n in (ctx.get("design_pr"), ctx.get("pr"), q.pr) if isinstance(n, int)})
    return {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "gate": q.gate if q.gate else "plan",
        "gate_id": q.id,
        "what": a.reason,
        "sprint": v.machine_id,
        "issues": issues,
        "prs": prs,
        "by": a.by,
        "outcome": "rejected" if a.value in REJECTING else a.value,
        "answer": a.value,
    }


def record_answer(v: run.View, q: Question, a: Answer, where: Callable[[], Path]) -> list[str]:
    """回答を `gate-rejections.jsonl` へ写す（承認も変更要求も）。写せなければ警告を返す（回答の SSOT は事象に書いてある）。"""
    try:
        path = where()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rejection_row(v, q, a), ensure_ascii=False) + "\n")
    except (OSError, identity.IdentityError) as exc:
        return [f"回答を gate-rejections へ写せなかった（回答はステートマシンに書いた）: {exc}"]
    return []


def rejections(events: Iterable[model.Event]) -> dict[str, int]:
    """承認しなかった回答（承認しない・変更要求）を承認ゲートの区分ごとに数える（gate-rejections の SSOT は事象）。"""
    answered = (run.event_payload(ev) for ev in events if ev.draft.kind == run.ANSWERED)
    unapproved = (p for p in answered if p.get("answer") in REJECTING and p.get("kind") == invoke.LISTEN)
    return dict(Counter(str(p["gate"]) if p.get("gate") else "plan" for p in unapproved))


def answers(v: run.View) -> list[dict[str, Any]]:
    """ステートマシンに書いた回答（古い順）。選択肢（`answer`）と変更要求の指摘（`notes`）を分け、理由・回答した者・時刻・質問を持つ。
    冪等のキー（`key`）と回答の時点で本番へ反映されるマージだったか（`production`）も持ち、証跡だけが欠けた承認を
    同じ引数で送り直すのに要る値をここから引ける（引継ぎ文書へ写さない。#4520）。

    conductor が回答を読む口（#2934・#3174）。回答の SSOT は事象 `answered` で、ここは読むだけである。
    """
    out = []
    for ev in v.events:
        if ev.draft.kind != run.ANSWERED:
            continue
        p = run.event_payload(ev)
        seen = Target.from_dict(p.get("seen"))
        out.append(
            {
                "seq": ev.seq,
                # 同じ回答を送り直す `ndf answer --key` の値（証跡だけが欠けたときに引継ぎ文書へ写さずに引く）
                "key": p.get("key"),
                "at": ev.at.isoformat(),
                "stage": ev.draft.row_key,
                "step": p.get("step"),
                "gate": p.get("gate"),
                "gate_id": p.get("gate_id"),
                "answer": p["answer"],
                "notes": p.get("notes"),
                "head": seen.head,
                # 回答の時点で本番へ反映されるマージだったか（None は承認の対象を持たない回答）
                "production": seen.production,
                "reason": ev.draft.reason,
                "by": p["by"] if "by" in p else ev.draft.actor,
                # 起きたリリースの追認は、事前の承認と取り違えないように示す（#4520）
                **({AFTER_RELEASE: True, "note": "追認"} if p.get(AFTER_RELEASE) is True else {}),
            }
        )
    return out


def approved_head(v: run.View, kind: str, root: Optional[Path] = None) -> Optional[str]:
    """区分 `kind` の承認ゲートで、最後に承認した回答が見た PR の head（無ければ None）。

    マージの側は、これを `--expect-head` へ渡し、承認の後に進んだ head をマージしない（#2147）。変更要求の後の承認だけを読む。
    承認の後に文書だけが加わって出し直さなかった（#3020）なら、そのときの head を返す（`root` は状態の保存先）。
    工程の直近の開き直し・手で終えた回答待ち・質問の出し直しより前の回答と、工程の今の対象と違う PR を見た回答は読まない
    （`approved_seen` と同じ境界と対象の確かめ）。
    最後の回答が工程を閉じるだけの確認（`closes_only`）でも None を返す。
    最後の回答の後に却下か変更要求の投稿を試みた記録があれば None（`counted_approval` と同じ失効条件）。
    最後の回答が数えない MVV 判定の回答（`model.mvv_answer_void`）なら、その前の回答へさかのぼらずに None を返す（#3959 の決定 3）。
    """
    answered = (ev for ev in v.events if ev.draft.kind == run.ANSWERED and run.event_payload(ev).get("gate") == kind)
    # 境界より前の承認は読まない（工程ごとの境界は 1 回だけ求める）
    cuts: dict[str, int] = {}
    got = []
    for ev in answered:
        stage = str(ev.draft.row_key)
        if stage not in cuts:
            rows = [e for e in v.events if e.draft.row_key == stage]
            cuts[stage] = approval_decide.approval_boundary(rows, str(run.event_payload(ev).get("step")))
        if ev.seq > cuts[stage]:
            got.append(ev)
    if not got:
        return None
    p = run.event_payload(got[-1])
    if closes_only(p) or model.mvv_answer_void(p, kind) or approval_decide.saw_another_pr(v, str(got[-1].draft.row_key), p):
        return None
    posted_on = [e for e in v.events if e.draft.row_key == got[-1].draft.row_key]
    if approval_decide.rejection_posted_after(posted_on, kind, got[-1].seq):
        return None
    last = next(a for a in answers(v) if a["seq"] == got[-1].seq)
    if last["answer"] != run.APPROVED:
        return None
    if root is not None and last["gate_id"]:
        carried = read_accepted_head(run.work_root(root, v.machine_id), str(last["gate_id"]))
        if carried is not None:
            return carried
    return str(last["head"]) if last["head"] else None
