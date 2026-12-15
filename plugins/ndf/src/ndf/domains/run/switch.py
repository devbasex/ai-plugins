"""`ndf run` のモード（軸の値の組）を始めに決める工程（`choose_mode`）と、途中で見直す工程（`switch`。#5739・#6033）。

利用者はフェーズから、影響と仕様の変化は AI の判定から、説明責任は変えるファイルと設定の照らし合わせから決める。時期は、AI が定型の変更の
設定に当たると判定したら定型、ほかは事前にする。分からない値は `procedures.decided` が「分からないとき」の値にする。
見直すのは、差分で変わり得る影響・説明責任・仕様の変化の 3 つで、設計の後・実装の後・本番へのマージの前に AI が差分を読む。前の見直しから
差分が変わっていなければ AI を呼ばない。説明責任を「ある」から「ない」へ変えるのは人が決めるので、ここでは外さない。
影響と仕様の変化を軽い方へ変えるのは、工程の定義に `lower` のある見直し（設計の後）だけにする。実装の後に AI 1 回の判定で下げると、
検証ブランチでの確かめや人に残る手続きが本番の前に消えるためである。ほかの見直しでは、軽い値が返っても今の値を残す。
AI は読むだけの Tool で作業場所へ閉じ込めて起動する（`Outside.decide`）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.domains.run import destination, procedures
from ndf.domains.run.docs import staged_diff, staged_files
from ndf.domains.run.flow import Job, definition_file


def _declared_rows(rows: Sequence[str]) -> str:
    return "\n".join(f"- {r}" for r in rows) or "- 設定が無い"


def choose_mode(job: Job, step: Mapping[str, Any]) -> procedures.Mode:
    """始めのモード。初期開発のフェーズなら、どの影響でも同じ工程になるので AI に聞かない。"""
    phase = destination.base_phase(job)
    if phase == procedures.INITIAL:
        job.save(mode_reason="フェーズが初期開発なので、影響と仕様の変化は判定せず、分からないときの値にした")
        return procedures.decided(users=phase)
    project = destination.project(job)
    routine = {r["name"]: r["description"] for r in procedures.change_control(project, "routine_changes")}
    prompt = job.prompt(
        step,
        impact=procedures.axis_choices(procedures.IMPACT),
        spec_change=procedures.axis_choices(procedures.SPEC_CHANGE),
        routine=_declared_rows([f"{name}: {text}" for name, text in routine.items()]),
        accountability=_declared_rows(
            [f"{', '.join(r['paths'])}: {r['control']}" for r in procedures.change_control(project, "accountability")]
        ),
    )
    picked = job.outside.pick_mode(prompt, job.main, step, definition_file(step["schema"]))
    controls = procedures.touched_controls(project, picked.files)
    mode = procedures.decided(
        users=phase,
        impact=picked.impact,
        spec_change=picked.spec_change,
        accountability=procedures.APPLIES if controls else None,
        timing=procedures.ROUTINE if picked.routine in routine else None,
    )
    job.charge(picked.usd, picked.account, mode_reason=picked.reason, mode_files=picked.files, controls=controls)
    job.say(f"モード {procedures.mode_text(mode)}: {picked.reason}")
    return mode


def _reviewed_value(step: Mapping[str, Any], axis: str, now: str, given: str) -> str:
    """見直しで採る値。軽い方へ変えてよい見直し（`lower`）でなければ、今より軽い値は採らずに今の値を残す。"""
    return given if step.get("lower") else procedures.heavier_on_axis(axis, now, given)


def switch(job: Job, step: Mapping[str, Any], failure: Optional[str]) -> None:
    """宛て先からの差分で影響・説明責任・仕様の変化を決め直し、変わったら記録の `switch` に新しいモードと理由を残す。"""
    git = Git(job.tree)
    git.run("add", "-A")  # 新しいファイルも差分に載せる
    since = git.merge_base(f"{job.data['remote']}/{job.data['base']}", "HEAD")
    diff = staged_diff(git, since)
    digest = hashlib.sha256(diff.encode(errors="replace")).hexdigest()
    if job.data.get("mode_diff") == digest:
        return
    mode = job.data["mode"]
    prompt = job.prompt(
        step,
        worktree=job.tree,
        mode=procedures.mode_text(mode),
        reason=job.data.get("mode_reason"),
        label=step["label"],
        impact=procedures.axis_choices(procedures.IMPACT),
        impact_now=mode[procedures.IMPACT],
        spec_change=procedures.axis_choices(procedures.SPEC_CHANGE),
        spec_change_now=mode[procedures.SPEC_CHANGE],
        diff=diff,
    )
    answer, usd, account = job.outside.decide(prompt, job.tree, step["seconds"], definition_file(step["schema"]))
    found = procedures.touched_controls(destination.project(job), staged_files(git, since))
    controls = list(dict.fromkeys([*job.data["controls"], *found]))
    reason = answer["reason"]
    new = {**mode, **{axis: _reviewed_value(step, axis, mode[axis], answer[axis]) for axis in (procedures.IMPACT, procedures.SPEC_CHANGE)}}
    if any(new[axis] != answer[axis] for axis in (procedures.IMPACT, procedures.SPEC_CHANGE)):
        reason = f"{reason}。設計の後の見直しでないので、軽い方へは変えない"
    if found and mode[procedures.ACCOUNTABILITY] != procedures.APPLIES:
        new[procedures.ACCOUNTABILITY] = procedures.APPLIES
        reason = f"{reason}。説明責任のある所（{'、'.join(found)}）を変える"
    new = procedures.decided(**new)
    job.charge(usd, account, mode_diff=digest, controls=controls)
    if new == mode:
        job.say(f"モードのまま進む: {reason}")
        return
    job.save(switch={"mode": new, "reason": reason})
