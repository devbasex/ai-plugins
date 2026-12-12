"""`ndf document-rebuild gate` が欠けで止まる前の、直しの保存（#5392 の決定 1 の手順 1〜6）。

順序はここだけが持ち、git の操作は `held_fix` が持つ。直しを作業場所の外（bundle）に残してから作業場所を進めるので、どこで止まっても
直しは失われない。import の向きは `gate` → このモジュールの一方向なので、引数の `run`（`gate.Run`）と `exc`（`gate.Incomplete`）の型は書かない。
"""

from __future__ import annotations

import logging
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git
from ndf.contracts import result
from ndf.domains.docrebuild import drive, held_fix
from ndf.domains.records import mvv, reading

log = logging.getLogger(__name__)

Push = Callable[[Any, str], None]


@dataclass
class DocState:
    """設計 PR の文書の、worker の前と後の中身。報告との突き合わせ・変更の検出・直しの保存が、同じ中身と同じ検査の結果を使う。

    文書を git に読ませると clean フィルタが動き、Git LFS では中身が別のストアへ写る。そのため、公開前の検査を通すまでは、
    変換しない中身（`held_fix.read_docs`）だけで比べる。`docs` はパスから固定した head の blob で、`fixable` は直してよい文書である。"""

    docs: Mapping[str, str] = field(default_factory=dict)
    fixable: tuple[str, ...] = ()
    dirty: Mapping[str, Optional[str]] = field(default_factory=dict)
    before: Mapping[str, held_fix.DocContent] = field(default_factory=dict)
    after: Mapping[str, held_fix.DocContent] = field(default_factory=dict)
    _checked: Optional[tuple[dict[str, str], Optional[held_fix.Hold]]] = None

    def changed(self) -> list[str]:
        """worker の前と中身（変換しないもの）が違う文書。"""
        return [path for path in self.docs if self.before[path] != self.after[path]]

    def current(self, path: str) -> bytes:
        """worker が終えた時点の中身。通常ファイルとして読めなければ `Precondition`。"""
        data = self.after[path]
        if isinstance(data, drive.Precondition):
            raise data
        return data

    def raw_id(self, path: str) -> str:
        """worker が終えた時点の中身を、変換せずに blob にしたときの id。"""
        return mvv.blob_id(self.current(path), len(self.docs[path]))

    def head_ids(self, path: str) -> dict[str, str]:
        """worker の前の中身を変換せずに求めた id から、固定した head の blob への読み替え。"""
        data = self.before[path]
        return {mvv.blob_id(data, len(self.docs[path])): self.docs[path]} if isinstance(data, bytes) else {}

    def checked(self, run: Any) -> tuple[dict[str, str], Optional[held_fix.Hold]]:
        """直した文書を公開前の検査に通した結果（`held_fix.public_check`）。1 回の確認で 1 度だけ検査する。"""
        if self._checked is None:
            raw = {path: self.current(path) for path in self.changed() if path in self.fixable}
            known = held_fix.known_texts(run.g, run.pr.head_sha, self.docs) if raw else []
            self._checked = held_fix.public_check(run.g, run.args.state_dir, raw, run.pr.head_sha, known, run.publish_all)
        return self._checked

    def matches(self, run: Any, path: str, claimed: str) -> bool:
        """worker が書いたハッシュ `claimed` が、文書 `path` の今の中身のものか。

        変換した中身のハッシュと比べるのは、変換しない中身と合わず、公開前の検査を通ったときだけである。"""
        if claimed == self.raw_id(path):
            return True
        if path not in self.changed():
            return claimed == self.docs[path]
        return path in self.fixable and self.checked(run)[0].get(path) == claimed


def status_without(g: Any, docs: Sequence[str]) -> list[str]:
    """文書 `docs` を除いた、未コミットの変更のパス。除いた文書の中身を git に読ませない（`DocState`）。"""
    if not docs:
        return g.status_paths()
    excluded = (f":(top,exclude,literal){path}" for path in docs)
    return git.parse_status_z(g.run("status", "--porcelain", "-z", "--untracked-files=all", "--", ":/", *excluded))


def _merge_target_tip(run: Any) -> str:
    """PR のマージ先の、リモートの先頭。追跡参照が手元に無ければ（対象のブランチだけを追跡する作業場所）取得する。"""
    ref = f"refs/remotes/{run.remote}/{run.pr.base_ref}"
    if run.g.commit_or_none(ref) is None:
        run.g.fetch_branch_or_raise(run.remote, run.pr.base_ref)
    return run.g.rev_parse(ref)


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


def hold_fixes(run: Any, seen: DocState, rec: held_fix.CheckRecord, exc: Any, push: Push) -> dict[str, Any]:
    """欠けで止まる前に、候補（`rec.candidates`）の直しを残して設計 PR へ送り、`incomplete` の結果を返す。

    CI は待たない。公開前の検査で保留にした直しは、作業場所にだけ残す。記録のインデックスの行は、固定した head の tree から組む。
    worker の前にインデックスが head と同じことを確かめてある（`same_tree`）ので、確認の間に利用者がステージした中身を基準にしない。"""
    docs = rec.candidates
    rec = replace(rec, index=held_fix.committed_lines(run.g, rec.head, docs))
    held_fix.write_check_record(run.repo, rec)
    _log_step(rec.check, 1)
    if not docs:
        return gap_result(exc)
    blobs, hold = seen.checked(run)
    if hold is not None:
        held_fix.write_check_record(run.repo, replace(rec, hold=hold))
        where = "、".join(hold.paths)
        return gap_result(exc, f"直しは公開前の検査（{hold.kind}）で止め、コミットも push もせず作業場所に残した: {where}")
    _log_step(rec.check, 2)
    blobs = {path: blob for path, blob in blobs.items() if blob != seen.docs[path]}  # 変換すると head と同じ文書は直しでない
    if tuple(blobs) != docs:
        docs = tuple(blobs)
        rec = replace(rec, candidates=docs, index=tuple(line for line in rec.index if line.partition("\t")[2] in blobs))
        held_fix.write_check_record(run.repo, rec)
        if not docs:
            return gap_result(exc)
    base_tip = _merge_target_tip(run)
    with tempfile.TemporaryDirectory(prefix="hold-", dir=run.args.state_dir) as tmp:
        scratch = Path(tmp)
        message = f"{fix_message(run)}\n\n{held_fix.CHECK_TRAILER}: {rec.check}\n"
        commit = held_fix.commit_blobs(run.g, scratch, rec.head, blobs, message)
        _log_step(rec.check, 3)
        scope = held_fix.HeldScope(run.repo, rec.gate, rec.pr)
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
