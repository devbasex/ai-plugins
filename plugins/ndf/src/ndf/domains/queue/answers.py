"""`ndf supervisor` の承認の回答: 人の承認・却下を、承認の対象と先頭のコミットを持つ決まった形で受け、判断の AI を通さずに計画へ書く（#6399）。

    ndf supervisor --approve <Issue の番号か release> --head <先頭のコミット> [--by <回答した人の名前>]
    ndf supervisor --reject <Issue の番号か release> --head <先頭のコミット> --reason <理由> [--by <回答した人の名前>]

回答の対象は、承認を待つ Issue（計画の `approvals`）か、承認を待つ版上げの PR（`release_run`）である。回答した先頭が、問うた材料の先頭
（`approval.head`）と違えば、承認にせず理由を返す。先頭は 7 文字以上の前方一致で比べる。GitHub の上の承認かマージを待つもの（`on_github`）と、
まだ問うていないもの（`held`）は受けない。

承認を問うのは、PR の今の先頭が材料の先頭と同じで、必須のチェックが通り、マージ先と衝突していないときだけである（`ask_issue`・`ask_release`）。
版上げの PR を作らないリリースは、バージョンと固定したコミットを挙げて問う（#7133）。
揃わない間は理由を `held` に残して知らせず、周ごとに読み直す（`recheck`）。PR の先頭が材料の先頭から進んだ Issue は、回答を付けずに `ndf run` を
流し直し、承認の工程に新しい先頭の材料を作らせる。同じ先頭で流し直すのは 1 回だけにする（`_remake`。#6590）。
問うている間に版上げの PR が衝突したら、質問を取り下げて版上げに PR を作り直させる（`_remake_release`。#7754）。

コマンドは今の計画を読んで確かめてから回っている周へ送り、周は受け取るときにもう一度確かめて書く（送った後に待ちが変わっても、
違う先頭を承認にしない）。Issue への回答は `answers` に置き、周はその場で `ndf run <番号> --approve`（却下なら `--reject <理由>`）を起動する。
版上げの承認は承認した版上げにして `ndf run --release <幅> --approve` を起動し、版上げの却下は「まだ出さない」の止めにする。
却下の理由が `#<Issue>: <直す所>` の形で一部の Issue だけの変更要求を挙げていれば、直しの Issue が閉じるまでの止めにする（`release_fixes`。#7280）。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from ndf.adapters.git import Git
from ndf.core import tracker
from ndf.domains.ask import approval_proof, kids, window
from ndf.domains.queue import release_fixes
from ndf.domains.queue.shape import (
    AGAIN,
    ANSWERS,
    APPROVALS,
    APPROVED,
    APPROVED_HEAD,
    BUSY,
    FACTS,
    RELEASE_ANSWER,
    RELEASE_HELD,
    RELEASE_RUN,
    RELEASE_STOP,
    REMADE,
    RUNNING,
    TRACKER,
    WAITING,
    drop_row,
    held_here,
    issue_name,
    kept_approval,
    release_row,
    release_state,
    replace_row,
)
from ndf.domains.run import on_github, release_change
from ndf.domains.run.answered import ANSWERED_BY

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 回答のメッセージの種類と、版上げの PR を指す対象の名前（対象の名前と回答のコマンドの文は、人との窓口のアダプターが持つ）
ANSWER, RELEASE = "answer", window.RELEASE
# 回答のメッセージの、コマンドが受けなかった理由の項目（#7633）
REFUSED = "refused_why"
# 承認の行・版上げの項目の、承認をまだ問わない理由の項目（問えるなら None）
HELD = "held"
# 回答の先頭を前方一致で比べる最短の文字数
SHORTEST_HEAD = 7

Target = window.Target
how_to_answer = window.supervisor_answer


def shown_target(entry: Mapping[str, Any], target: Target) -> str:
    """回答の対象の、人が読む名前。Issue の番号は計画の項目 `entry` の管理先の書き方にする（`shape.issue_name`）。"""
    return window.target_name(target) if target == RELEASE else issue_name(entry, int(target))


def shown_target_in(main: str, entry: Optional[Mapping[str, Any]], target: Target) -> str:
    """`shown_target` と同じ名前。リポジトリ `main` が計画に無ければ（`entry` が None）、管理先を設定から読む。"""
    return shown_target({TRACKER: tracker.kind_of(Path(main))} if entry is None else entry, target)


def _unready(world: World, main: str, material: Mapping[str, Any]) -> Optional[str]:
    """承認をまだ問わない理由（PR の先頭が材料と違う・CI が通っていない・衝突）。問えるなら None。読めなければ、読めないことを理由にする。"""
    try:
        return world.approval_unready(main, material)
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、問わずに次の周で読み直す
        return f"PR の先頭・CI・衝突を読めない（{type(exc).__name__}: {exc}）"


def ask_issue(world: World, main: str, number: int, step: Optional[str]) -> dict[str, Any]:
    """承認を待つ `ndf run` の、承認の行（材料は `ndf run` の記録の `approval`）。"""
    material = world.approval(main, number)
    note = on_github.awaited_elsewhere(material)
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
    commit = window.pinned_commit(material)
    how = how_to_answer(RELEASE, material.get("head"), window.gate_audience(RELEASE, Path(main)) == kids.GUARDIAN)
    if commit is not None:
        question = f"コミット {commit} をバージョン {material['version']} として本番へ出すか（何を承認するかと材料は approval）。{how}"
    elif held:
        question = f"版上げの PR {material['pr']} の承認はまだ問わない（{held}）。揃えば問う"
    else:
        question = (
            f"バージョン {material['version']} を出し、版上げの PR {material['pr']} を本番へマージするか（何を承認するかと材料は approval）。"
            f"{how}"
        )
    return release_row(level, **{**got, "reason": question, HELD: held})


def resume_waiting(entry: dict[str, Any], number: int) -> None:
    """承認を待つ Issue の続きを、回答を付けずに起動させる（承認とはみなさない）。"""
    drop_row(entry, APPROVALS, number)
    entry["running"].append(number)
    entry[AGAIN].append(number)


def resume_played(world: World, main: str, entry: dict[str, Any]) -> None:
    """遊んで確かめる回答を待つ Issue のうち、回答が来たものの続きを起動させる（#6702）。"""
    for row in list(entry[APPROVALS]):
        played = row["approval"].get(on_github.PLAY)
        if played is not None and not world.play_waiting(main, played["question"]):
            resume_waiting(entry, row["issue"])


def _ended_outside(world: World, main: str, entry: Mapping[str, Any], row: Mapping[str, Any]) -> Optional[on_github.Ended]:
    """会話で回答を受ける承認待ちの、承認する PR が外でマージされたか閉じられたか、Issue が閉じたか。どれでもなければ None（#6390）。
    PR を先に読む。マージで一緒に閉じた Issue も、続きを流すためである（#7180）。"""
    material = row["approval"]
    for url in material["pulls"] if "pulls" in material else []:  # 記録の無い `ndf run` の材料は空
        ended = world.pull_ended(main, url)
        if ended is not None:
            return ended
    if any(f["issue"] == row["issue"] and f.get("closed") for f in entry[FACTS]):
        return on_github.Ended(False, f"Issue {issue_name(entry, row['issue'])} が閉じた")
    return None


def drop_ended(world: World, main: str, entry: dict[str, Any], row: Mapping[str, Any]) -> list[str]:
    """外で済んだ承認待ちを外し、判断へ渡す出来事を返す（済んでいなければ空）。人の承認（`answers`）とは記録しない（#6390）。
    PR がマージされていれば、デプロイの確認と片付けのために続きを起動する（#7180）。閉じただけなら起動しない。"""
    ended = _ended_outside(world, main, entry, row)
    if ended is None:
        return []
    if ended.merged:
        resume_waiting(entry, row["issue"])
    else:
        drop_row(entry, APPROVALS, row["issue"])
    return [f"{issue_name(entry, row['issue'])} の承認待ちを外した（{ended.said}。人の承認ではない）"]


def _remake(world: World, main: str, entry: dict[str, Any], row: Mapping[str, Any]) -> None:
    """PR の先頭が材料の先頭から進んでいれば、`ndf run` を承認の工程から流し直し、新しい先頭の材料で問わせる（#6590）。

    流し直しても材料が合わない（作業場所と PR が分かれている）ときに繰り返さないよう、同じ PR の先頭では 1 回だけ流し直す。"""
    try:
        head = world.moved_head(main, row["approval"])
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、保留のまま次の周で読み直す
        print(f"{issue_name(entry, row['issue'])} の PR の先頭を読めない: {exc}", file=sys.stderr, flush=True)
        return
    tried = {"issue": row["issue"], "head": head}
    if head is None or tried in entry[REMADE]:
        return
    replace_row(entry, REMADE, tried)
    resume_waiting(entry, row["issue"])


def _remake_release(world: World, main: str, entry: dict[str, Any]) -> bool:
    """承認を待つ版上げの PR がマージ先と衝突していれば、質問を取り下げて同じ幅で起動させ、真を返す（#7754）。起動した版上げが PR を
    作り直して、もう一度問う。PR を作らない版上げと、本番ブランチを戻す PR（バージョンを持たない）は対象にしない。"""
    run = entry[RELEASE_RUN]
    material = run["approval"]
    if not material.get("pr") or "version" not in material:
        return False
    try:
        if not world.release_conflicted(main, material):
            return False
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、質問を残して次の周で読み直す
        print(f"版上げの PR {material['pr']} が衝突しているかを読めない: {exc}", file=sys.stderr, flush=True)
        return False
    entry[RELEASE_RUN], entry[RELEASE_HELD] = None, None
    entry["release"] = entry[RELEASE_ANSWER] = run["level"]  # 起動する前の判断が、待たせたり別の種別に変えたりしない
    return True


def guard_release(world: World, main: str, entry: Mapping[str, Any]) -> None:
    """版上げの承認を受けたら、その PR と衝突する PR のマージを止める（#7754）。起動した版上げが止めを引き継ぐので、動いている間は触らず、
    終わったら外す。ロックが外れるのを待つ版上げ（`BUSY`）も、人の承認を持つ間は止めておく（#7740）。"""
    state = release_state(entry)
    if state == APPROVED or (state == BUSY and kept_approval(entry[RELEASE_RUN])):
        world.hold_for_release(main)
    elif state != RUNNING:
        world.lift_for_release(main)


def recheck(world: World, main: str, entry: dict[str, Any]) -> None:
    """承認をまだ問わない Issue と版上げを読み直し、揃ったものを問う。Issue は記録の材料も読み直し、先頭が進んでいれば作り直させる。"""
    remade = entry.setdefault(REMADE, [])  # 前の形の計画の途中の周には項目が無い
    entry[REMADE] = [r for r in remade if r["issue"] in held_here(entry)]
    for held in [r for r in entry[APPROVALS] if r.get(HELD)]:
        row = ask_issue(world, main, held["issue"], held["step"])
        replace_row(entry, APPROVALS, row)
        if row[HELD]:
            _remake(world, main, entry, row)
    if release_state(entry) == WAITING and _remake_release(world, main, entry):
        return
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
    row, name = _waiting_row(entry, target), shown_target(entry, target)
    if row is None:
        return f"{name} は承認を待っていない"
    material = row["approval"]
    if on_github.KEY in material:
        return f"{name} は GitHub の上の承認かマージを待つので、この回答では進めない（{material[on_github.KEY]['how']}）"
    if on_github.PLAY in material:
        return f"{name} は、この回答では進めない（{material[on_github.PLAY]['how']}）"
    if row.get(HELD):
        return f"{name} はまだ承認を問うていない（{row[HELD]}）"
    if "head" not in material:
        return f"{name} の承認の材料に先頭が無い"
    shown = str(material["head"])
    if len(head) < SHORTEST_HEAD or not shown.startswith(head):
        return f"回答した先頭 {head} は今の先頭 {shown[:12]} と違う"
    return None


def proof_refusal(main: Path, entry: Mapping[str, Any], target: Target) -> Optional[str]:
    """承認を待つ対象（`answer_refusal` を通ったもの）の承認に、本人の回答の証拠が無ければ、受けない理由（#7162）。"""
    row = _waiting_row(entry, target)
    if row is None or not approval_proof.demanded():
        return None
    repo, head = Git(main).remote_repo(), row["approval"].get("head")
    if target == RELEASE:
        return approval_proof.approval_refusal(repo, None, head, approval_proof.RELEASE_NAME)
    return approval_proof.approval_refusal(repo, int(target), head, issue_name(entry, int(target)))


def approve_release(entry: dict[str, Any], by: Optional[str] = None) -> None:
    """承認を待つ版上げを、`by` が承認した版上げにし、同じ幅で続きを起動させる。"""
    run = entry[RELEASE_RUN]
    approved = release_row(run["level"], APPROVED, **{APPROVED_HEAD: run["approval"].get("head"), ANSWERED_BY: by})
    entry[RELEASE_RUN], entry["release"], entry[RELEASE_HELD] = approved, run["level"], None


def release_again(entry: dict[str, Any], run: Mapping[str, Any]) -> None:
    """始められなかったか一時的な失敗で終わった版上げ `run` を、同じ幅でもう一度起動させる。人が承認していれば承認済みに戻す（#7740）。"""
    approval = kept_approval(run)
    entry[RELEASE_RUN], entry["release"] = None, run["level"]
    if approval:
        entry[RELEASE_RUN], entry[RELEASE_HELD] = release_row(run["level"], APPROVED, **approval), None


def record_answer(entry: dict[str, Any], message: Mapping[str, Any]) -> Optional[str]:
    """回答のメッセージを計画へ書く。受けなければ理由を返し、計画を変えない。"""
    target = message["target"]
    why = answer_refusal(entry, target, str(message["head"]))
    if why is not None:
        return why
    by = message.get("by")  # 前のバージョンのコマンドが送った回答には無い
    if target != RELEASE:
        row = {"issue": target, "approved": bool(message["approved"]), "reason": message["reason"], ANSWERED_BY: by}
        replace_row(entry, ANSWERS, row)
        drop_row(entry, APPROVALS, int(target))
    elif message["approved"]:
        approve_release(entry, by)
    elif changes := release_change.parse_changes(str(message["reason"])):
        release_fixes.hold_for_fixes(entry, changes, message["reason"])
        entry[RELEASE_STOP][ANSWERED_BY] = by
    else:  # PR は開いたまま残り、人が出すと回答するまで、もう一度問わず出さない
        entry[RELEASE_RUN], entry[RELEASE_ANSWER] = None, None
        entry[RELEASE_STOP] = {"until": None, "evidence": message["reason"], ANSWERED_BY: by}
    return None
