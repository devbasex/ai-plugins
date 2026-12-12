"""前の起動が途中で残した修正の結果のマージ（`drive.py` から分けた。#4912）。`run` は駆動の 1 回の起動の値（`drive._Run`）。"""

from __future__ import annotations

from typing import Any

from ndf.core.converge import worktree
from ndf.domains.crossreview import fixer, fixgate_decide, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview.settings import DriveStopped


def ingest_pending(run: Any, synced: worktree.SyncResult) -> None:
    """前の起動が残した修正の結果ファイルを、修正の記録の無い最後のラウンドへマージする（#2770）。専用の作業場所では、範囲を
    保存した後に止まったテストの修正の結果もマージする（#4912）。書きかけで読めない結果は、修正担当の直後の読み込み（`fixer.run_fixer`）と同じく
    退避し、ラウンドを errored にして、修正担当をもう一度起動できるようにする。"""
    rounds = store.list_of(run.data, store.ROUNDS)
    last = store.last_round(run.data)
    pending = store.pending_fix_result(run.cfg.state_dir, run.ref)
    gate = fixgate_decide.require_fix_for_changes(len(rounds), last.get("verdict"), last.get("fix"), str(pending) if pending else None)
    if gate.kind == fixgate_decide.STOP and rd.LAST not in last and rd.KIND not in last:
        # この設計で回したか移したラウンド（`last` か `kind` を持つ）は、修正担当の途中で止まったものとして再開する（#4850 の決定 2・13）
        raise DriveStopped("work_stopped", str(gate.reason))
    interrupted = run.cfg.isolated and rd.FIX_RANGE in last
    if (gate.kind == fixgate_decide.INGEST or interrupted) and pending is not None:
        try:
            if run.cfg.isolated:
                fixer.take_interrupted(run, synced, pending, len(rounds))
            else:
                last["fix"] = fixer.take_fix(run, pending, len(rounds))
        except store.FixResultMismatch as exc:
            raise DriveStopped("invalid", f"前の起動が残した修正の結果を読み込めない: {exc}") from exc
        except store.StateBroken as exc:
            last.pop(rd.FIX_RANGE, None)
            last["verdict"] = fin.ERROR
            run.warnings.append(f"前の起動が残した round {len(rounds)} の修正の結果を読み込めないので、退避して続ける: {exc}")
            run.save()
            fixer.consume(pending, len(rounds), "mismatch-round")
            return
        if not run.cfg.isolated:
            fixer.check_advanced(run, last)
        run.save()
        fixer.consume(pending, len(rounds))


def last_fix(run: Any) -> Any:
    """最後のラウンドの、送り直す修正の記録。専用の作業場所では、テストの修正も送り直す（#4912）。"""
    record = store.last_round(run.data)
    if not run.cfg.isolated:
        return record.get("fix")
    fix = rd.latest_fix(record)
    if record.get("fix") == fix:
        record["fix"] = fix  # 両方に置いたテストの修正は読み直すと別の値になるので、片方だけが変わらないようそろえる
    return fix
