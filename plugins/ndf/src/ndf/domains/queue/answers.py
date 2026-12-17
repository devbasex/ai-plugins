"""`ndf supervisor` の承認の回答: 人の承認・却下を、承認の対象と先頭のコミットを持つ決まった形で受け、判断の AI を通さずに計画へ書く（#6399）。

    ndf supervisor --approve <Issue の番号か release> --head <先頭のコミット>
    ndf supervisor --reject <Issue の番号か release> --head <先頭のコミット> --reason <理由>

回答の対象は、承認を待つ Issue（計画の `approvals`）か、承認を待つ版上げの PR（`release_run`）である。回答した先頭が、問うた材料の先頭
（`approval.head`）と違えば、承認にせず理由を返す。先頭は 7 文字以上の前方一致で比べる。GitHub の上の承認かマージを待つもの（`on_github`）と、
まだ問うていないもの（`held`）は受けない。

承認を問うのは、PR の今の先頭が材料の先頭と同じで、必須のチェックが通り、マージ先と衝突していないときだけである（`ask_issue`・`ask_release`）。
揃わない間は理由を `held` に残して知らせず、周ごとに読み直す（`recheck`）。

コマンドは今の計画を読んで確かめてから回っている周へ送り、周は受け取るときにもう一度確かめて書く（送った後に待ちが変わっても、
違う先頭を承認にしない）。Issue への回答は `answers` に置き、周はその場で `ndf run <番号> --approve`（却下なら `--reject <理由>`）を起動する。
版上げの承認は承認した版上げにして `ndf run --release <幅> --approve` を起動し、版上げの却下は「まだ出さない」の止めにする。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Optional, Union

from ndf.domains.queue.shape import (
    ANSWERS,
    APPROVALS,
    APPROVED,
    RELEASE_ANSWER,
    RELEASE_HELD,
    RELEASE_RUN,
    RELEASE_STOP,
    WAITING,
    drop_row,
    release_row,
    release_state,
    replace_row,
)
from ndf.domains.run import on_github

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 回答のメッセージの種類と、版上げの PR を指す対象の名前
ANSWER, RELEASE = "answer", "release"
# 承認の行・版上げの項目の、承認をまだ問わない理由の項目（問えるなら None）
HELD = "held"
# 回答の先頭を前方一致で比べる最短の文字数
SHORTEST_HEAD = 7

Target = Union[int, str]


def target_name(target: Target) -> str:
    return "版上げの PR" if target == RELEASE else f"#{target}"


def how_to_answer(target: Target, head: str) -> str:
    """承認の質問に添える、回答のコマンド。"""
    return (
        f"ndf supervisor --approve {target} --head {head} で承認し、"
        f"却下は ndf supervisor --reject {target} --head {head} --reason <理由> で回答する"
    )


def _unready(world: World, main: str, material: Mapping[str, Any]) -> Optional[str]:
    """承認をまだ問わない理由（PR の先頭が材料と違う・CI が通っていない・衝突）。問えるなら None。読めなければ、読めないことを理由にする。"""
    try:
        return world.approval_unready(main, material)
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、問わずに次の周で読み直す
        return f"PR の先頭・CI・衝突を読めない（{type(exc).__name__}: {exc}）"


def ask_issue(world: World, main: str, number: int, step: Optional[str]) -> dict[str, Any]:
    """承認を待つ `ndf run` の、承認の行（材料は `ndf run` の記録の `approval`）。"""
    material = world.approval(main, number)
    note = material.get(on_github.KEY)
    held = None if note is not None else _unready(world, main, material)
    if note is not None:
        question = f"{note['how']}。済むと、回答なしで続きを流す"
    elif held:
        question = f"承認はまだ問わない（{held}）。揃えば問う"
    else:
        question = f"本番へのマージを承認するか（何を承認するかと材料は approval）。{how_to_answer(number, material.get('head'))}"
    return {"issue": number, "step": step, "question": question, "approval": material, HELD: held}


def ask_release(world: World, main: str, level: str, got: Mapping[str, Any]) -> dict[str, Any]:
    """承認を待つ版上げの項目の値（`got` は `ndf run --release` の結果）。"""
    material = got["approval"]
    held = _unready(world, main, material)
    if held:
        question = f"版上げの PR {material['pr']} の承認はまだ問わない（{held}）。揃えば問う"
    else:
        question = (
            f"版上げの PR {material['pr']} を本番へマージするか（バージョン {material['version']}。何を承認するかと材料は approval）。"
            f"{how_to_answer(RELEASE, material['head'])}"
        )
    return release_row(level, **{**got, "reason": question, HELD: held})


def recheck(world: World, main: str, entry: dict[str, Any]) -> None:
    """承認をまだ問わない Issue と版上げを読み直し、揃ったものを問う。Issue は記録の材料も読み直す（先頭が進めば新しい材料で問う）。"""
    for row in [r for r in entry[APPROVALS] if r.get(HELD)]:
        replace_row(entry, APPROVALS, ask_issue(world, main, row["issue"], row["step"]))
    run = entry[RELEASE_RUN]
    if release_state(entry) == WAITING and run.get(HELD):
        entry[RELEASE_RUN] = ask_release(world, main, run["level"], {k: v for k, v in run.items() if k != "level"})


def _waiting_row(entry: Mapping[str, Any], target: Target) -> Optional[Mapping[str, Any]]:
    """回答の対象の、承認の材料（`approval`）を持つ待ちの行。承認を待っていなければ None。"""
    if target == RELEASE:
        return entry[RELEASE_RUN] if release_state(entry) == WAITING else None
    return next((a for a in entry[APPROVALS] if a["issue"] == target), None)


def answer_refusal(entry: Mapping[str, Any], target: Target, head: str) -> Optional[str]:
    """回答を受けない理由。受けるなら None。"""
    row, name = _waiting_row(entry, target), target_name(target)
    if row is None:
        return f"{name} は承認を待っていない"
    material = row["approval"]
    if on_github.KEY in material:
        return f"{name} は GitHub の上の承認かマージを待つので、この回答では進めない（{material[on_github.KEY]['how']}）"
    if row.get(HELD):
        return f"{name} はまだ承認を問うていない（{row[HELD]}）"
    if "head" not in material:
        return f"{name} の承認の材料に先頭が無い"
    shown = str(material["head"])
    if len(head) < SHORTEST_HEAD or not shown.startswith(head):
        return f"回答した先頭 {head} は今の先頭 {shown[:12]} と違う"
    return None


def approve_release(entry: dict[str, Any]) -> None:
    """承認を待つ版上げを承認した版上げにし、同じ幅で続きを起動させる。"""
    level = entry[RELEASE_RUN]["level"]
    entry[RELEASE_RUN], entry["release"], entry[RELEASE_HELD] = release_row(level, APPROVED), level, None


def record_answer(entry: dict[str, Any], message: Mapping[str, Any]) -> Optional[str]:
    """回答のメッセージを計画へ書く。受けなければ理由を返し、計画を変えない。"""
    target = message["target"]
    why = answer_refusal(entry, target, str(message["head"]))
    if why is not None:
        return why
    if target != RELEASE:
        replace_row(entry, ANSWERS, {"issue": target, "approved": bool(message["approved"]), "reason": message["reason"]})
        drop_row(entry, APPROVALS, int(target))
    elif message["approved"]:
        approve_release(entry)
    else:  # PR は開いたまま残り、人が出すと回答するまで、もう一度問わず出さない
        entry[RELEASE_RUN], entry[RELEASE_ANSWER] = None, None
        entry[RELEASE_STOP] = {"until": None, "evidence": message["reason"]}
    return None
