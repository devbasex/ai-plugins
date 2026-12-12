"""`ndf document-rebuild gate` が欠けで止まる前の、直しの保存（#5392 の決定 1 の手順 1〜6）。

順序はここだけが持ち、git の操作は `held_fix` が持つ。直しを作業場所の外（bundle）に残してから作業場所を進めるので、どこで止まっても
直しは失われない。import の向きは `gate` → このモジュールの一方向なので、引数の `run`（`gate.Run`）と `exc`（`gate.Incomplete`）の型は書かない。
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from ndf.contracts import result
from ndf.domains.docrebuild import drive, held_fix
from ndf.domains.records import reading

log = logging.getLogger(__name__)

Push = Callable[[Any, str], None]


def fix_message(run: Any) -> str:
    """直した文書のコミットの件名。"""
    return f"Docs: 読み手役の指摘で設計 PR の文書を直す（#{run.pr.number}）"


def write_review_pending(run: Any, commit: str, docs: Sequence[str]) -> None:
    """再レビュー待ちの行を書く。"""
    reading.append_doc({"kind": "review_pending", **run.base(), "commit": commit, "docs": list(docs)})


def gap_result(exc: Any, note: str = "") -> dict[str, Any]:
    """欠けの `incomplete` の結果。`note` は停止の理由に足す文。"""
    return result.stopped(drive.TOOL, exc.kind, f"{exc.detail}。{note}" if note else exc.detail, gaps=exc.gaps)


def _log_step(check: str, step: int) -> None:
    """決定 1 の手順 `step` を終えた。パスと本文は出さない。"""
    log.info("欠けの前の直しの保存が進んだ", extra={"check": check, "step": step})


def hold_fixes(run: Any, head_docs: dict[str, str], rec: held_fix.CheckRecord, exc: Any, push: Push) -> dict[str, Any]:
    """欠けで止まる前に、候補（`rec.candidates`）の直しを残して設計 PR へ送り、`incomplete` の結果を返す。

    `head_docs` は PR の head の文書（パス → blob）。CI は待たない。公開前の検査で保留にした直しは、作業場所にだけ残す。"""
    docs = rec.candidates
    rec = replace(rec, index=held_fix.index_lines(run.g, docs))
    held_fix.write_check_record(run.repo, rec)
    _log_step(rec.check, 1)
    if not docs:
        return gap_result(exc)
    with tempfile.TemporaryDirectory(prefix="hold-", dir=run.args.state_dir) as tmp:
        scratch = Path(tmp)
        known = held_fix.known_texts(run.g, rec.head, head_docs)
        blobs, hold = held_fix.public_check(run.g, scratch, docs, rec.head, known, run.publish_all)
        if hold is not None:
            held_fix.write_check_record(run.repo, replace(rec, hold=hold))
            where = "、".join(hold.paths)
            return gap_result(exc, f"直しは公開前の検査（{hold.kind}）で止め、コミットも push もせず作業場所に残した: {where}")
        _log_step(rec.check, 2)
        message = f"{fix_message(run)}\n\n{held_fix.CHECK_TRAILER}: {rec.check}\n"
        commit = held_fix.commit_blobs(run.g, scratch, rec.head, blobs, message)
        _log_step(rec.check, 3)
        scope = held_fix.HeldScope(run.repo, rec.gate, rec.pr)
        base_tip = run.g.rev_parse(f"refs/remotes/{run.remote}/{run.pr.base_ref}")
        held_fix.write_bundle(run.g, scratch, scope, rec.check, commit, base_tip)
        held_fix.advance(run.g, scratch, commit, rec, held_fix.lock_owner_path(run.args.state_dir, rec.check))
    _log_step(rec.check, 4)
    write_review_pending(run, commit, docs)
    _log_step(rec.check, 5)
    try:
        push(run, commit)
    except drive.Precondition as failed:
        return gap_result(exc, f"直した文書はコミット {commit} に残したが、送れていない。{failed.detail}")
    _log_step(rec.check, 6)
    return gap_result(exc, f"直した文書はコミット {commit} にして設計 PR へ送った")
