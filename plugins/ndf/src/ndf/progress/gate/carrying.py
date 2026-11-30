"""会話で受けた設計 PR の回答の引き継ぎ（#4795 の決定 4。`answering` から分けた）。

`ndf progress retry --carry` が工程の状態へ残した会話の回答を、流し直した設計承認ゲートが 6 つの値で照らし、そろえば
`answering.answer` と同じ書き込みで回答を記録する。合わなければ会話の回答を使わないと決めた記録を書いて外す。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Optional

from ndf.adapters.git import GitError
from ndf.adapters.github import GitHubError, Viewer
from ndf.core import actors
from ndf.progress import carry, model, run, stages, store
from ndf.progress.folding import CARRY_DROPPED
from ndf.progress.gate import rechecking
from ndf.progress.gate.answering import Answer, Observe, Outward, Post, answer
from ndf.progress.gate.asking import DESIGN_GATE, Question, gate_summary, judged_elsewhere

NOT_PUBLIC = "非公開"
# 照らす 6 つの値の名前（会話の回答と今のゲートが 1 つでも違えば引き継がない）
CARRY_VALUES = ("リポジトリ", "PR 番号", "マージ先", "HEAD", "質問の文", "提示資料")


@dataclass(frozen=True)
class Carry:
    """流し直したゲートが引き継ぐ、会話で受けた回答（`retry --carry` が工程の状態へ残したもの。以下「会話の回答」）。

    `taker`（読み込んだ主体の login と ID）はローカルの回答の記録にだけ置き、PR の証跡へは公開用の識別子だけを書く。"""

    value: str
    sha256: str
    seq: int
    data: dict[str, Any]
    taker: Optional[Viewer] = None
    taker_public: str = NOT_PUBLIC

    @property
    def public_actor(self) -> str:
        held = self.data.get("public_actor")
        return held if isinstance(held, str) and held else NOT_PUBLIC

    def record(self) -> dict[str, Any]:
        """回答の記録（事象 `answered` の payload の `carried`）。ローカルの記録なので login と ID・回答の原文を持つ。"""
        d = self.data
        if self.taker is not None and self.taker.account_id > 0:
            taker = f"@{self.taker.login}（ID {self.taker.account_id}。再開した会話のセッションのアカウント）"
        else:
            taker = "未確認（再開したセッションのアカウントを読めなかった）"
        return {
            "via": "会話の回答から引き継いだ",
            "actor": d["actor"],
            "actor_note": f"回答者: {d['actor']}（会話のセッションの申告。本人の確認はしていない）",
            "taker": taker,
            "route": d["route"],
            "text": d["text"],
            "received_at": d["received_at"],
            "sha256": self.sha256,
            "retry_seq": self.seq,
            "public_note": self.public_note(),
        }

    def public_note(self) -> str:
        """PR の証跡へ足す行。回答の原文・login・数値の ID は書かない（公開のリポジトリでは誰でも読める。Value 17）。"""
        return (
            f"回答者: {self.public_actor}（会話のセッションの申告）\n読み込んだ主体: {self.taker_public}\n"
            f"回答の経路: {self.data['route']}\n受け取った時刻: {self.data['received_at']}\n会話の回答の SHA-256: {self.sha256}\n"
        )


def live_carry(v: run.View, stage: str) -> Optional[tuple[dict[str, Any], str, int]]:
    """工程 `stage` で、今も引き継げる会話の回答（内容・SHA-256・読み込んだ `retry` の事象の番号）。無ければ None。

    最後の `retry` が会話の回答を持ち、その後に回答（会話の回答を使ったかによらない）も、使わないと決めた記録も無いときだけ返す。
    後から人が直接出した変更要求や却下を、古い承認で上書きしないためである。"""
    found: Optional[tuple[dict[str, Any], str, int]] = None
    for ev in v.row_events(stage):
        p = run.event_payload(ev)
        if ev.draft.kind == "retry":
            held = p.get("carry")
            ok = isinstance(held, dict) and isinstance(held.get("data"), dict) and isinstance(held.get("sha256"), str)
            found = (held["data"], held["sha256"], ev.seq) if ok else None
        elif ev.draft.kind == run.ANSWERED or (ev.draft.kind == run.STEP_EVENT and p.get("status") == CARRY_DROPPED):
            found = None
    return found


def carried_answer(v: run.View, q: Question, viewer: Optional[Viewer] = None, env: Optional[Mapping[str, str]] = None) -> Optional[Carry]:
    """流し直したゲートの質問 `q`（見る対象の 6 つの値を持つ）を、会話の回答の 6 つの値と照らす。そろえば `Carry`、無ければ None。

    1 つでも違う会話の回答は、使わないと決めた記録を書いて工程の状態から外し（古い会話の回答が後のゲートに当たらないため）、None を返す。
    回答者・回答の経路・原文・受け取った時刻のどれかが無い会話の回答は `retry --carry` が読み込まない。"""
    held = live_carry(v, q.stage)
    if held is None:
        return None
    data, sha, seq = held
    t = q.target
    now = {
        "リポジトリ": (data.get("repo"), t.repo),
        "PR 番号": (data.get("pr"), t.pr),
        "マージ先": (data.get("base"), t.base),
        "HEAD": (data.get("head"), t.head),
        "質問の文": (data.get("question"), gate_summary(q)),
        "提示資料": (data.get(model.MATERIAL_KEY), t.material),
    }
    if carry.errors(data) or any(then != cur or cur is None for then, cur in now.values()):
        return None
    mine = (env if env is not None else os.environ).get("NDF_PUBLIC_ACTOR")
    return Carry(str(data["answer"]), sha, seq, data, viewer, mine if mine and carry.one_line(mine) else NOT_PUBLIC)


def drop_carry(st: store.Store, machine_id: str, q: Question, why: str, rejudge: bool = False) -> None:
    """会話の回答を使わないと決めた記録を書く（以後のゲートが同じ会話の回答に当たらない）。

    `rejudge` なら、同じ書き込みで MVV 判定と読み手役のステップを未了に戻し、今の対象で打ち直させる。"""

    def build(now: run.View) -> list[model.EventDraft]:
        if live_carry(now, q.stage) is None:
            return []
        payload = {"step": q.step, "status": CARRY_DROPPED, "report": None, "reason": why}
        dropped = [run.step_event(now, q.stage, payload)]
        judge = now.snap.stage(q.stage).mvv_before(q.step) if rejudge else None
        if judge is None:
            return dropped
        generation = run.step_progress(now, q.stage).generation
        reset = rechecking.no_report_draft(now, q.stage, judge, stages.RESET, generation, why)
        return [*dropped, reset, *rechecking.reading_reset(now, q.stage, q.gate)]

    run.append(st, machine_id, build)


@dataclass(frozen=True)
class Taking:
    """会話の回答を引き継ぐときの口: 今の対象を見る口・証跡を書く口・再開した会話のセッションのアカウントを読む口と、環境変数。"""

    observe: Observe
    post: Post
    viewer: Callable[[], Optional[Viewer]]
    env: Optional[Mapping[str, str]] = None


def take_carry(st: store.Store, machine_id: str, q: Question, by: Taking) -> Optional[str]:
    """流し直した設計承認ゲート `q` が、会話で受けた回答を引き継いで回答を記録する。流れを続けるなら要約、待ちに入るなら None。

    残っている MVV 判定が今の対象と違えば、回答を使わず、判定のステップから打ち直す（要約を返して続きを流す）。
    会話の回答が無ければ何もしない。会話の回答の 6 つの値が今のゲートと 1 つでも違えば会話の回答を外して None（質問と資料を利用者に出し直す）。
    記録は `ndf plan next --answer <値> --by human` と同じ書き込み（`answer`）で、会話の回答の消去は回答と同じ事象の追記に含まれる
    （書けなければ会話の回答は残り、`ndf progress next` の再開で同じ会話の回答から書き直す）。"""
    v = run.read(st, machine_id)
    if q.gate != DESIGN_GATE or live_carry(v, q.stage) is None:
        return None
    if judged_elsewhere(v, q):
        why = "残っている MVV 判定が今の対象と違うので、会話の回答を使わず、判定を打ち直して質問し直す"
        drop_carry(st, machine_id, q, why, rejudge=True)
        return why
    try:
        who = by.viewer()
    except (GitHubError, GitError):
        who = None
    taken = carried_answer(v, q, who, by.env)
    if taken is None:
        drop_carry(st, machine_id, q, "会話の回答の 6 つの値が今のゲートと合わない")
        return None
    key = f"carry-{taken.sha256[:16]}-{q.id}"
    a = Answer(q.id, taken.value, "会話で受けた回答を引き継いだ", actors.HUMAN, key, seen=q.target, note=taken.public_note())
    got = answer(st, machine_id, a, by.observe, by.post, Outward(carried=taken.record()))
    return str(got["summary"])
